"""使用隔离的应用实例建立两套索引，校验原始语料并保存真实候选池。"""
import json
import secrets
import sqlite3
from contextlib import contextmanager
from fastapi.testclient import TestClient
from backend.auth import hash_password
from backend.config import settings
from backend.db import connect, uid
from backend.main import app
from backend.study import config_signature
from .study_io import ROOT, RUNS, digest, read, write


@contextmanager
def local_course(application=None):
    """仅在独立批次库中注册实验教师，通过真实接口登录、建课及上传。"""
    if not settings.data_dir.resolve().is_relative_to(RUNS.resolve()):
        raise ValueError("实验应用必须在隔离目录启动")
    with TestClient(application or app) as client:
        password = secrets.token_hex(20)
        with connect() as db:
            # 该账号仅供独立批次自动化使用，凭据每次重新生成且不落入输出清单。
            db.execute("""INSERT INTO users(id,username,password,name,role) VALUES(?,'evidence_lab',?,'本地实验','teacher')
                          ON CONFLICT(username) DO UPDATE SET password=excluded.password""", (uid(), hash_password(password)))
        auth = client.post("/api/auth/login", json=dict(username="evidence_lab", password=password))
        auth.raise_for_status()
        client.headers["Authorization"] = "Bearer " + auth.json()["token"]
        try:
            course = next((c for c in client.get("/api/courses").json() if c["code"] == "STUDY-01"), None)
            if not course:
                created = client.post("/api/courses", json=dict(name="计算机网络 · 隔离实验", code="STUDY-01", description="独立复验"))
                created.raise_for_status()
                course = created.json()
            yield client, course["id"], app.state.knowledge
        finally:
            client.post("/api/auth/logout")


def fingerprint(db, course_code):
    """按原始来源、页码、策略及逐字正文计算分块签名，忽略随机主键。"""
    return [tuple(r) for r in db.execute("""SELECT d.name,v.sha256,c.strategy,c.page_start,c.page_end,c.heading,c.text
        FROM courses s JOIN documents d ON d.course_id=s.id JOIN versions v ON v.document_id=d.id
        JOIN chunks c ON c.version_id=v.id WHERE s.code=? AND v.version=d.current_version AND v.status='ready'
        ORDER BY d.name,c.strategy,c.rowid""", (course_code,))]


def prepare_index(run, parser, dataset, inputs):
    """从原课件幂等建库，分目录校验两种分块及所有已发布的向量点。"""
    from backend.evaluation import validate_dataset
    folder = run / "indexes" / parser
    with local_course() as (client, course, knowledge):
        model = knowledge.models
        model.status()
        digest_now = model.model_digests.get(settings.embed_model + ":latest") or model.model_digests.get(settings.embed_model)
        if digest_now != inputs["models"]["embedding_digest"]:
            raise ValueError("嵌入模型与原实验不匹配")
        write(folder / "inputs.json", dict(config=config_signature(), inputs=inputs, parser=parser))
        url = f"/api/courses/{course}/documents"
        existing = {d["name"]: d for d in client.get(url).json()}
        if set(existing) - inputs["corpus"].keys():
            raise ValueError("本批次包含额外资料")
        for name, sha in inputs["corpus"].items():
            path = ROOT / "samples/real_corpus" / name
            doc = existing.get(name)
            if doc and doc["status"] == "ready":
                continue
            if doc and doc["status"] == "failed":
                response = client.post(f"/api/versions/{doc['version_id']}/retry")
            else:
                with path.open("rb") as stream:
                    response = client.post(url, files={"file": (name, stream)})
            response.raise_for_status()
            # 测试客户端会等后台入库结束，但仍显式核对发布状态和文件摘要。
            with connect() as db:
                row = db.execute("SELECT * FROM versions WHERE id=?", (response.json()["version_id"],)).fetchone()
            if not row or row["status"] != "ready" or row["sha256"] != sha:
                raise RuntimeError(f"{name} 未正确发布：{row['error'] if row else '缺少记录'}")
            print(name, row["pages"], row["chunks"], flush=True)
        validate_dataset(dataset, course)
        snapshots = {k: knowledge.current_chunks(course, k) for k in ("structure", "fixed")}
        for chunks in snapshots.values():
            if {v["document_name"]: v["sha256"] for v in chunks} != inputs["corpus"]:
                raise RuntimeError("课程文件版本不一致")
            for start in range(0, len(chunks), 100):
                batch = chunks[start:start+100]
                expected = {v["id"]: (v["version_id"], v["strategy"]) for v in batch}
                hits = knowledge.vectors.retrieve("course_chunks", list(expected), with_payload=True, with_vectors=False)
                if {h.id: (h.payload["version_id"], h.payload["strategy"]) for h in hits} != expected:
                    raise RuntimeError("向量与分块对应关系异常")
        with connect() as db:
            actual = fingerprint(db, "STUDY-01")
            documents = [dict(r, details=json.loads(r["details"])) for r in db.execute("""SELECT d.name,v.id,v.pages,v.version,v.sha256,v.details
                FROM documents d JOIN versions v ON v.document_id=d.id AND d.current_version=v.version WHERE d.course_id=? ORDER BY d.name""", (course,))]
        summary = dict(course=course, documents=documents, fingerprint=digest(actual), **{k: len(v) for k, v in snapshots.items()})
        if parser == "baseline":
            # 首轮业务库仅用于一次可选的只读比对，不复制用户问答、账号或向量缓存。
            first = ROOT / "data/ragqa.db"
            if first.exists():
                db = sqlite3.connect(first.as_uri() + "?mode=ro", uri=True)
                try:
                    reference = fingerprint(db, "CN-REAL")
                finally:
                    db.close()
                if reference and {r[0]: r[1] for r in reference} == inputs["corpus"]:
                    summary["original_chunks"] = len(reference)
                    summary["same_as_original"] = reference == actual
                    if reference != actual:
                        raise ValueError(f"重建后与原始课件片段不同：{len(reference)} / {len(actual)}")
        write(folder / "index.json", summary)
        return dict(parser=parser, corpus=len(documents), structure=summary["structure"], fixed=summary["fixed"],
                    original_match=summary.get("same_as_original"))


def selection_probe(run, dataset, parser):
    """复用实际课程的冻结候选，记录开发题的各步变化和未触发原因。"""
    from backend.evaluation import relevant
    from backend.evidence import select
    from backend.study import SELECTORS
    index = read(run / "indexes" / parser / "index.json")
    folder = run / "runs" / ("probe-" + parser)
    rows = []
    with local_course() as (_, course, knowledge):
        if index["course"] != course:
            raise ValueError("实验索引不属于当前课程")
        snapshot = knowledge.current_chunks(course, "structure")
        for sample in dataset.samples:
            if sample.split != "dev":
                continue
            path = folder / f"{sample.id}.json"
            if path.exists():
                record = read(path)
                if record["query"] != sample.question or record["index"] != index["fingerprint"] or digest(record["pool"]) != record["digest"]:
                    raise ValueError(f"历史候选不匹配 {sample.id}")
                pool = record["pool"]
            else:
                pool = knowledge.candidate_pool(course, sample.question, snapshot=snapshot, stable=True)
                write(path, dict(query=sample.question, index=index["fingerprint"], digest=digest(pool), pool=pool))
            # 选择器只能收到候选和独立问题；标注在选择结束后单独匹配。
            for stage in SELECTORS:
                selected, trace = select(pool, sample.question, stage)
                rank = next((n for n, item in enumerate(selected, 1) if relevant(item, sample.references)), 0)
                rows.append(dict(id=sample.id, answerable=sample.answerable, rank=rank, **trace))
    # 不同版本的选择规则各存一份，原始候选与初版结果均保留。
    revision = digest(ROOT / "backend/evidence.py")[:12]
    folder = folder / revision
    write(folder / "selections.json", rows)
    summary = {}
    for key in SELECTORS:
        group = [r for r in rows if r["stage"] == key]
        summary[key] = dict(count=len(group), hit=sum(r["rank"] > 0 for r in group if r["answerable"]),
                            repeated=sum(r["repeated"] for r in group), covered=sum(bool(r["estimated"]) for r in group),
                            changed=sum(r["chosen"] != next(o["chosen"] for o in rows if o["id"] == r["id"]) for r in group),
                            vs_dedup=sum(r["chosen"] != next(o["chosen"] for o in rows if o["id"] == r["id"] and o["stage"] == "dedup") for r in group))
    write(folder / "summary.json", summary)
    return summary
