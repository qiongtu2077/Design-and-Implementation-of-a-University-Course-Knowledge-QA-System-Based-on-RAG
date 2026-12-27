"""同题候选冻结、分阶段对照与断点恢复。批次内一题一份候选，每组独立结果。"""
import re
import subprocess
import sys
import time
from .study_io import ROOT, Pending, read, digest, write

BASE = "structure_hybrid"
KEYWORD = "structure_bm25"
DIRECT = "direct_baseline"


# -------------------- 输入与组别 -------------------- #
def locked_plan(run):
    """读取已封存的开发选型，任何摘要错配都阻止复验。"""
    record = read(run / "frozen.json")
    if digest(record["plan"]) != record["sha256"]:
        raise ValueError("选型文件摘要不符")
    return record["plan"]


def dataset_for(run, split):
    """严格区分原开发、已知回归和独立新题，拒绝路径型题号。"""
    from backend.schemas import Dataset
    if split == "holdout":
        seal = read(run / "review/holdout/seal.json")
        data = read(run / "review/holdout/dataset.json")
        if digest(data) != seal["dataset"] or seal["plan"] != digest(locked_plan(run)):
            raise ValueError("独立题或选型在封存后发生变化")
    else:
        data = read(ROOT / "samples/real_dataset.json")
    dataset = Dataset.model_validate(data)
    part = "dev" if split == "dev" else "test"
    samples = [s for s in dataset.samples if s.split == part]
    expected = {"dev": (26, 22), "regression": (104, 89), "holdout": (30, 24)}
    if (len(samples), sum(s.answerable for s in samples)) != expected[split]:
        raise ValueError("样本总数或资料内外题数不匹配")
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", s.id) for s in samples):
        raise ValueError("题号须为可用于本地文件名的字母数字标识")
    return dataset, samples


def design(split, choice):
    """构建有序的逻辑记录表，解析与整体比较复用完全一致的源行。"""
    from backend.study import STAGES
    sections = {}
    if split != "holdout":
        sections["ablation"] = {stage: ("baseline", stage) for stage in STAGES}
        sections["parser"] = {parser: (parser, BASE) for parser in ("baseline", "tables")}
    if split != "dev":
        sections["overall"] = {key: ("baseline", key) for key in (KEYWORD, BASE, DIRECT)}
        sections["overall"]["candidate"] = ("tables" if choice["config"]["table_index"] else "baseline", choice["stage"])
    return sections


def expected_inputs(run, parser, samples):
    """固化会影响内容的规则、语料、模型及输入题，允许界面和报告工具独立修改。"""
    from backend.study import config_signature
    from backend.models import ANSWER_OPTIONS, ANSWER_SYSTEM, DIRECT_SYSTEM
    from backend.claims import SUPPORTED_SYSTEM
    index = read(run / "indexes" / parser / "index.json")
    original = read(run / "audit/inputs.json")
    return dict(parser=parser, fingerprint=index["fingerprint"], params=config_signature(),
                versions=[(d["name"], d["id"], d["sha256"]) for d in index["documents"]],
                chat_digest=original["models"]["chat_digest"], embedding_digest=original["models"]["embedding_digest"],
                samples=digest([s.model_dump() for s in samples]), model_options=ANSWER_OPTIONS,
                prompts=digest([ANSWER_SYSTEM, DIRECT_SYSTEM, SUPPORTED_SYSTEM]),
                code={name: digest(ROOT / "backend" / name) for name in
                      ("evidence.py", "claims.py", "models.py", "qa.py", "retrieval.py", "parsing.py", "tables.py", "evaluation.py", "study.py")})


def validate_frozen_inputs(plan, inputs):
    """推理前核对实际语料与参数，解析对照只准切换约定的表格开关。"""
    if plan["prompts"] != inputs["prompts"] or plan["code"] != inputs["code"]:
        raise ValueError("冻结后生成或检索代码已变更")
    expected = dict(plan["config"], table_index=inputs["parser"] == "tables")
    if expected != inputs["params"]:
        raise ValueError("运行参数与冻结方案不符，请恢复候选配置")
    if plan["models"] != [inputs["chat_digest"], inputs["embedding_digest"]]:
        raise ValueError("回答或嵌入模型与冻结方案不符")
    files = {name: sha for name, _, sha in inputs["versions"]}
    if len(files) != len(inputs["versions"]) or files != plan["corpus"]:
        raise ValueError("课程文件与冻结方案不符")


def checked_record(path, inputs):
    """校验单项结果和上下游输入，避免跳过损坏或不同版本的文件。"""
    saved = read(path)
    if saved["inputs"] != inputs or saved["sha256"] != digest(saved["record"]):
        raise ValueError(f"输入或历史结果发生变化：{path}")
    return saved["record"]


def save_record(path, inputs, row):
    """原子保存一个完整记录，旧文件只读。"""
    write(path, dict(inputs=inputs, record=row, sha256=digest(row)))


# -------------------- 单索引任务 -------------------- #
def direct_row(service, question, model):
    """调用原始无检索基线，保持回答格式和计时口径。"""
    before = time.perf_counter()
    generated, tokens, messages = service.models.generate(question, [], direct=True, model=model)
    return dict(answer=generated.answer, tokens=tokens, messages=messages, citations=[], retrieved=[], refused=None,
                trace=dict(model_calls=1, contract="direct", input_signature=digest(messages), token_counts=generated.usage),
                generation_ms=round((time.perf_counter()-before)*1000, 3))


def run_index(run, split, parser):
    """每个进程只读写一个索引。同题各组共享候选和等价输入，系统错误留待补跑。"""
    from .study_index import local_course, fingerprint
    from backend.db import connect
    from backend.evaluation import study_row, validate_dataset
    from backend.config import settings
    from backend.study import config_signature
    dataset, samples = dataset_for(run, split)
    choice = locked_plan(run) if split != "dev" else None
    sections = design(split, choice)
    keys = list(dict.fromkeys(key for groups in sections.values() for source, key in groups.values() if source == parser))
    if not keys:
        return dict(skipped="此解析方式不参与当前方案")
    folder = run / "runs" / split / parser
    inputs = expected_inputs(run, parser, samples)
    if choice:
        validate_frozen_inputs(choice, inputs)
    write(folder / "inputs.json", inputs)
    frozen = digest(inputs)
    progress = dict(completed=0, skipped=0, reused=0, calls=0)
    with local_course() as (client, course, service):
        models = service.models
        models.status()
        if (models.model_digests.get(settings.chat_model) != inputs["chat_digest"] or
            (models.model_digests.get(settings.embed_model) or models.model_digests.get(settings.embed_model+":latest")) != inputs["embedding_digest"]):
            raise Pending("实际模型与首轮摘要不同，无法合并本批次")
        with connect() as db:
            db.execute("BEGIN")
            validate_dataset(dataset, course, db)
            chunks = service.current_chunks(course, "structure", db)
            if digest(fingerprint(db, "STUDY-01")) != inputs["fingerprint"]:
                raise ValueError("隔离库与冻结清单不符")
        # 将原始问题全部向量化并结束嵌入阶段，避免在显存中逐题切换两套模型。
        for sample in samples:
            path = folder / "pools" / (sample.id+".json")
            if path.exists():
                checked_record(path, frozen)
                continue
            started = time.perf_counter()
            vector = models.embed([sample.question])[0]
            timing = dict(embed_ms=round((time.perf_counter()-started)*1000, 3))
            pool = service.candidate_pool(course, sample.question, snapshot=chunks, query_vector=vector, timings=timing, stable=True)
            save_record(path, frozen, dict(pool=pool, timing=timing))
        for seq, sample in enumerate(samples, 1):
            source = checked_record(folder / "pools" / (sample.id+".json"), frozen)
            cache = {}
            for key in keys:
                path = folder / key / (sample.id+".json")
                if path.exists():
                    checked_record(path, frozen)
                    progress["skipped"] += 1
                    continue
                if key == DIRECT:
                    row = direct_row(service, sample.question, settings.chat_model)
                else:
                    row = study_row(service, sample, key, source["pool"], source["timing"], settings.chat_model, True, cache)
                row.pop("sample", None)
                row.update(sample_id=sample.id, stage=key, parser=parser)
                if config_signature() != inputs["params"]:
                    raise ValueError("运行期间参数发生变化")
                save_record(path, frozen, row)
                progress["completed"] += 1
                progress["calls"] += row["trace"]["model_calls"]
                progress["reused"] += int("reused_from" in row["trace"])
            print(split, parser, seq, "/", len(samples), sample.id, progress, flush=True)
    return progress


# -------------------- 组间合并与对照 -------------------- #
def collect(run, split):
    """按用途、方案、题号引用独立结果，逐项核验，避免复用记录重复计费。"""
    _, samples = dataset_for(run, split)
    sections = design(split, locked_plan(run) if split != "dev" else None)
    root = run / "runs" / split
    inputs, paths, logical = {}, {}, []
    for section, groups in sections.items():
        for label, (parser, key) in groups.items():
            if parser not in inputs:
                inputs[parser] = read(root / parser / "inputs.json")
            sha = digest(inputs[parser])
            for sample in samples:
                path = root / parser / key / (sample.id+".json")
                name = path.relative_to(root).as_posix()
                if name not in paths:
                    row = checked_record(path, sha)
                    if (row["parser"], row["stage"], row["sample_id"]) != (parser, key, sample.id):
                        raise ValueError(f"结果标识不符 {name}")
                    paths[name] = row
                logical.append(dict(section=section, group=label, sample_id=sample.id, path=name, sha256=digest(paths[name])))
    if len(inputs) > 1:
        a, b = inputs.values()
        for key in ("samples", "chat_digest", "embedding_digest", "prompts", "model_options", "code"):
            if a[key] != b[key]:
                raise ValueError(f"跨库运行输入不一致：{key}")
        if {d[0]: d[2] for d in a["versions"]} != {d[0]: d[2] for d in b["versions"]}:
            raise ValueError("两套资料的原始文件不一致")
        if dict(a["params"], table_index=False) != dict(b["params"], table_index=False):
            raise ValueError("解析对照改变了表格开关以外的参数")
    expected = {"dev": 208, "regression": 1248, "holdout": 120}[split]
    if len(logical) != expected or len({(r["section"], r["group"], r["sample_id"]) for r in logical}) != expected:
        raise ValueError("逐组逐题记录不完整")
    write(root / "matrix.json", logical)
    return dict(split=split, records=len(logical), unique=len(paths), model_calls=sum(r["trace"]["model_calls"] for r in paths.values()),
                guard=sum(r.get("refusal_reason") == "guard" for r in paths.values()))


def compare(run, split):
    """顺序切换独立子进程，确保两套本地索引不会共享服务或数据库句柄。"""
    for parser in ("baseline", "tables"):
        cmd = [sys.executable, "-m", "scripts.evidence_study", "worker", "--run", str(run), "--split", split, "--parser", parser]
        rc = subprocess.run(cmd, cwd=ROOT).returncode
        if rc == 3:
            raise Pending(f"{parser} 等待输入")
        if rc != 0:
            raise RuntimeError(f"{parser} 失败，保留已完成的题组，重复本命令可恢复")
    return collect(run, split)
