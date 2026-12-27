"""验证课程事实切换、隔离进程、报告口径与盲评的人工边界。"""
import json
import re
import httpx
import pytest

from backend.config import settings
from backend.models import ModelService
from scripts import study_index, study_review
from scripts.study_io import write, read, write_csv, digest, Pending
from scripts.study_report import has_quote, point_coverage, group_summary
from scripts.study_verify import check_versions


def test_synthetic_version_matrix(tmp_path, monkeypatch):
    """替身只从本次实际输入读取提交日，随版本、课程和删除变化返回。"""
    monkeypatch.setattr(study_index, "RUNS", tmp_path)
    monkeypatch.setattr(settings, "data_dir", tmp_path/"database")
    monkeypatch.setattr(settings, "enable_evidence_study", True)
    real_init = ModelService.__init__

    def respond(request):
        """模拟上下文改写和结构化返回，不根据测试步骤选择答案。"""
        body = json.loads(request.content)
        prompt = body["messages"][1]["content"]
        if "query" in body["format"]["properties"]:
            result = {"query":"本课程实验报告每周什么时候提交？"}
        else:
            match = re.search(r"每周([一三五])提交", prompt)
            facts = [dict(text="每周"+match[1]+"提交。", sentence_ids=[1])] if match else []
            result = {"items":[dict(aspect=1,statements=facts)]}
        return httpx.Response(200, json=dict(message=dict(content=json.dumps(result)), done=True, prompt_eval_count=82, eval_count=12))

    def setup(self):
        """所有模型网络请求限定在模拟传输层。"""
        real_init(self)
        self.client.close()
        self.client = httpx.Client(base_url="http://fixture", transport=httpx.MockTransport(respond))

    monkeypatch.setattr(ModelService, "__init__", setup)
    monkeypatch.setattr(ModelService, "embed", lambda self, texts: [[1.0]+[0.0]*1023 for _ in texts])
    result = check_versions(tmp_path, tmp_path/"checks")
    assert result["passed"] == result["total"] == 10
    report = read(tmp_path/"checks/versions.json")
    assert report["version_order"] == [1,2,3] and report["deleted_page_status"] == 404
    assert report["snapshot_retained"] and report["empty_rejected"] and report["retry_preserved"]


def test_cover_all_positions_without_borrowing_previous_page():
    """完整替代集合才能支持要点，不能借相邻页、非连续区间或另一文档。"""
    source = dict(document_name="课件", text="位置甲。\n位置乙。", source_spans=[
        dict(page=1,page_start=2,page_end=6,chunk_start=0,chunk_end=4),
        dict(page=2,page_start=7,page_end=11,chunk_start=5,chunk_end=9)])
    one = dict(document_name="课件",page=1,quote="位置甲")
    two = dict(document_name="课件",page=2,quote="位置乙")
    missing = dict(two, page=1)
    assert has_quote([source],one) and not has_quote([source],missing)
    points = [dict(alternatives=[[one,two],[missing]]), dict(alternatives=[[two,missing]])]
    assert point_coverage([source],points) == 0.5
    assert point_coverage([],points) == 0
    assert point_coverage([],[]) is None
    with pytest.raises(ValueError):
        point_coverage([source],[dict(alternatives=[[]])])


def test_group_denominators():
    """门槛拦截计入误拒和正确性分母，未填评分不作为零分。"""
    row = dict(answerable=True,correct=2,support=2,refused=False,rank=1,refusal_reason=None,
               status="answered",fallback="",duplicate_slots=0,selected_count=3,tokens=50,generated_ms=110)
    for k in ("pool","selected","prepared","sent","cited"):
        row["quote_"+k] = True
        row["coverage_"+k] = 1.0
    rejected = dict(row,refused=True,correct=0,support=None,refusal_reason="guard",generated_ms=None)
    outside = dict(rejected,answerable=False,correct=None)
    stats = group_summary([row,rejected,outside])
    assert stats["joint"] == 1 and stats["correctness"] == 0.5
    assert stats["timed"] == 1 and stats["outside_refused"] == 1
    assert group_summary([row,dict(row,support=None)])["joint"] is None
    assert group_summary([row,dict(row,correct=None)])["correctness"] is None


def test_revision_history_and_no_impersonation(tmp_path):
    """匿名初评不自动转人工，跨批次输入及重复回导不覆盖原修订。"""
    split="dev"
    folder=tmp_path / "review" / split
    matrix=tmp_path / "runs" / split / "matrix.json"
    write(matrix,[])
    card=dict(question="问题", answerable=True, cited=[{"text":"原文"}],refusal=False)
    write(folder/"cards.json", [dict(token="a", **card)])
    write(tmp_path/"private/dev-mapping.json",dict(matrix=digest(matrix),aliases={digest(card):"a"},links={"group/A.json":"a"},rules={}))
    rows=[{"匿名号":"a","回答分":1,"引用分":1,"评分来源":"Codex 初评"}]
    write_csv(folder/"initial.csv",rows,study_review.FIELDS)
    result=study_review.import_review(tmp_path,split,"initial.csv")
    assert result["pending"]==1
    assert study_review.import_review(tmp_path,split,"initial.csv")==result
    with pytest.raises(Pending):
        study_review.get_scores(tmp_path,split)
    write_csv(folder/"ratings.csv",[{"匿名号":"a","回答分":2,"引用分":2,"评分来源":"人工复核/测试人员"}],study_review.FIELDS)
    assert study_review.import_review(tmp_path,split)["pending"]==0
    assert study_review.get_scores(tmp_path,split,initial=True)[0]["group/A.json"]["correctness"]==1
    assert study_review.get_scores(tmp_path,split)[0]["group/A.json"]["correctness"]==2
    write_csv(folder/"ratings.csv",[{"匿名号":"不属本批"}],study_review.FIELDS,replace=True)
    with pytest.raises(ValueError):
        study_review.import_review(tmp_path,split)
    assert study_review.get_scores(tmp_path,split)[0]["group/A.json"]["correctness"]==2


# -------------------- 隔离终验流程 -------------------- #
def test_holdout_requires_review_and_tracks_changed_content(tmp_path):
    """只用临时合成资料验证独立题审核流程，不能用真实未审题做演练。"""
    import sqlite3
    from scripts.study_batch import dataset_for
    from scripts.study_review import seal_holdout
    plan = {"stage":"sentences","config":{"table_index":False}}
    write(tmp_path/"frozen.json",{"plan":plan,"sha256":digest(plan)})
    questions=[]
    for i in range(30):
        category = "比较或多问" if i<10 else "表格或跨页" if i<18 else "普通题" if i<24 else "资料外问题"
        questions.append(dict(id=f"MOCK{i}", split="test", category=category, answerable=i<24,
                              question=f"合成夹具第{i}项的编号是什么", reference_answer=f"夹具参考{i}",
                              references=[dict(document_name="fixture",page=i+1,quote=f"夹具参考{i}")] if i<24 else []))
    data = dict(name="隔离测试",provenance="仅用于临时接口测试",samples=questions)
    folder = tmp_path / "review/holdout"
    write(folder/"dataset.json",data)
    for parser in ("baseline","tables"):
        directory=tmp_path/"indexes"/parser/"data"
        directory.mkdir(parents=True)
        db=sqlite3.connect(directory/"ragqa.db")
        try:
            db.executescript("""CREATE TABLE documents(id,name,current_version);
                CREATE TABLE versions(id,document_id,version,status);
                CREATE TABLE pages(version_id,number,text);
                INSERT INTO documents VALUES(1,'fixture',1); INSERT INTO versions VALUES(1,1,1,'ready');""")
            db.executemany("INSERT INTO pages VALUES(1,?,?)",[(i+1,f"夹具参考{i}") for i in range(24)])
            db.commit()
        finally:
            db.close()
    with pytest.raises(Pending):
        seal_holdout(tmp_path)
    assert not (folder/"seal.json").exists()
    approval=read(folder/"approval.json")
    approval.update(confirmed=True,reviewer="模型初评")
    write(folder/"approval.json",approval,replace=True)
    with pytest.raises(Pending):
        seal_holdout(tmp_path)
    # 此处只模拟拟提交的结构，数据与签名均在 pytest 临时目录销毁。
    approval.update(reviewer="夹具角色",checked=[q["id"] for q in questions])
    write(folder/"approval.json",approval,replace=True)
    assert seal_holdout(tmp_path)["sealed"]==30
    assert len(dataset_for(tmp_path,"holdout")[1])==30
    questions[0]["question"]="替换题干后不能复用审定"
    write(folder/"dataset.json",data,replace=True)
    with pytest.raises(ValueError,match="封存"):
        dataset_for(tmp_path,"holdout")


def test_no_duplicate_or_leaked_grades_in_anonymous_pack():
    """盲评卡不含方案名、实际路径、内部 ID、候选池和旧评分。"""
    from backend.schemas import Sample
    from scripts.study_review import anonymous_detail
    question=Sample(id="MOCK",question="哪条是证据？",category="普通题",split="test",answerable=True,
                    reference_answer="样例",references=[dict(document_name="测试",page=1,quote="原句")])
    row=dict(answer="样例 [1]",citations=[1],refused=False,group="hidden-group",human_correctness=2,
             trace=dict(prepared=[dict(number=1,text="原句",id="hidden-id"),dict(number=2,text="未被引用",id="unused")]))
    result=json.dumps(anonymous_detail(question,row),ensure_ascii=False)
    assert "原句" in result
    assert not any(s in result for s in ["hidden-group","hidden-id","未被引用","human_correctness"])


# -------------------- 合成独立题全流程 -------------------- #
def test_holdout_pipeline_in_temporary_databases(tmp_path, monkeypatch):
    """用独立生成的夹具走通四组、续跑、匿名导出、评价和归档前一致性检查。"""
    from backend.db import connect
    from backend.study import config_signature
    from scripts import study_batch, study_report

    monkeypatch.setattr(study_index, "RUNS", tmp_path)
    monkeypatch.setattr(settings, "enable_evidence_study", True)
    choices = ["比较或多问"] * 10 + ["表格或跨页"] * 8 + ["普通题"] * 6 + ["资料外问题"] * 6
    questions = [
        dict(id=f"FIX{i:02}", question=f"临时课程第{i}项是什么？", split="test", category=kind,
             answerable=i < 24, reference_answer=f"保密的判分标记{i}",
             references=[dict(document_name="夹具.md", page=1, quote=f"临时事实{i}。")] if i < 24 else [])
        for i, kind in enumerate(choices)
    ]
    folder = tmp_path / "review/holdout"
    write(folder / "dataset.json", dict(name="临时题集", provenance="仅用于验证，不进入真实批次", samples=questions))
    write(tmp_path / "audit/inputs.json", dict(models=dict(chat_digest="chat", embedding_digest="embedding")))
    basic_init = ModelService.__init__
    requests = []

    def respond(request):
        """只接受模型 API 的既定输入，参考答案和评分数据不能进入推理。"""
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [
                dict(name=settings.chat_model, digest="chat"), dict(name=settings.embed_model, digest="embedding")]})
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[1.0] + [0.0] * (settings.vector_size-1)
                                                           for _ in json.loads(request.content)["input"]]})
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        assert "保密的判分标记" not in str(body["messages"])
        requests.append(body["messages"])
        direct = "answer" in body["format"]["properties"]
        result = {"answer": "没有资料。"} if direct else {"claims": [{"citations": [1], "text": "夹具测试。"}]}
        return httpx.Response(200, json={"message": {"content": json.dumps(result)}, "done": True})

    def setup(service):
        """隔离模型推理，仅真实调用本地应用、数据库、向量查询及报表代码。"""
        basic_init(service)
        service.client.close()
        service.client = httpx.Client(base_url="http://fixture", transport=httpx.MockTransport(respond))

    monkeypatch.setattr(ModelService, "__init__", setup)
    for parser in ("tables", "baseline"):
        base = tmp_path / "indexes" / parser
        monkeypatch.setattr(settings, "data_dir", base / "data")
        monkeypatch.setattr(settings, "table_index", parser == "tables")
        with study_index.local_course() as (client, course, service):
            text = "".join(f"临时事实{i}。" for i in range(24))
            response = client.post(f"/api/courses/{course}/documents", files={"file": ("夹具.md", text.encode())})
            response.raise_for_status()
            source = service.current_chunks(course, "structure")[0]
            with connect() as db:
                snapshot = digest(study_index.fingerprint(db, "STUDY-01"))
            write(base / "index.json", dict(fingerprint=snapshot, documents=[
                dict(id=source["version_id"], name="夹具.md", sha256=source["sha256"])]))
    inputs = study_batch.expected_inputs(tmp_path, "baseline", [])
    plan = dict(stage="dedup", config=config_signature(), corpus={"夹具.md": source["sha256"]},
                prompts=inputs["prompts"], code=inputs["code"], models=["chat", "embedding"])
    write(tmp_path / "frozen.json", {"plan":plan, "sha256":digest(plan)})
    with pytest.raises(Pending):
        study_review.seal_holdout(tmp_path)
    assert not requests
    # 合成审批仅属于本次临时夹具。正式批次没有本测试的题目、签名或分数。
    approval = read(folder / "approval.json")
    approval.update(confirmed=True, reviewer="夹具角色", checked=[q["id"] for q in questions])
    write(folder / "approval.json", approval, replace=True)
    study_review.seal_holdout(tmp_path)
    with monkeypatch.context() as changed:
        changed.setattr(settings, "context_budget", 600)
        with pytest.raises(ValueError, match="参数"):
            study_batch.run_index(tmp_path, "holdout", "baseline")
    assert not requests
    stats = study_batch.run_index(tmp_path, "holdout", "baseline")
    assert stats["completed"] == 120 and stats["calls"] == len(requests) > 0
    repeated = study_batch.run_index(tmp_path, "holdout", "baseline")
    assert repeated["skipped"] == 120 and len(requests) == stats["calls"]
    assert study_batch.collect(tmp_path, "holdout")["records"] == 120
    study_review.prepare_review(tmp_path, "holdout")
    assert study_review.import_review(tmp_path, "holdout")["pending"] > 0
    summary = study_report.summarize_split(tmp_path, "holdout")
    assert summary["count"] == 120 and len(summary["groups"]) == 4
    assert summary["groups"]["overall/candidate"]["joint"] is None
    matrix_file = tmp_path / "runs/holdout/matrix.json"
    matrix = read(matrix_file)
    matrix[0]["path"] = matrix[30]["path"]
    write(matrix_file, matrix, replace=True)
    with pytest.raises(ValueError, match="分组不符"):
        list(study_review.matrix_rows(tmp_path, "holdout"))
    write(matrix_file, matrix[:-1], replace=True)
    with pytest.raises(ValueError, match="矩阵行数"):
        list(study_review.matrix_rows(tmp_path, "holdout"))
