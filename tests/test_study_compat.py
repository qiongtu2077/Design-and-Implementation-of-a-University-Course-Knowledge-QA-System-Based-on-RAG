"""保护历史问答和实验评分，验证实验持久化与新开关。"""
import json
import sqlite3
import pytest
from backend.config import settings
from backend.db import connect, initialize, SCHEMA, now
from backend.study import selected_stage, signature, config_signature
from tests.test_scoring import DATASET, NOTES, generating, run
from tests.test_workflow import create_course, upload


def test_legacy_migration_is_idempotent(tmp_path, monkeypatch):
    """模拟没有明细列的旧库，升级两遍后文本、版本和已有评分都不变。"""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with sqlite3.connect(tmp_path / "ragqa.db") as old:
        old.executescript(SCHEMA)
        old.execute("""INSERT INTO questions(id,user_id,course_id,question,answer,refused,evidence,config,retrieval_ms,generation_ms,created_at)
                       VALUES('Q','u','c','原问题','保留',0,'[]','{}',1,2,'today')""")
        old.execute("INSERT INTO chunks VALUES('c','v','structure','原段落','标题',2,3)")
        old.execute("""INSERT INTO experiment_items(id,experiment_id,group_key,seq,sample_id,sample,human_correctness)
                       VALUES('i','e','structure_vector',1,'A','{}',2)""")
    initialize()
    initialize()
    with connect() as db:
        assert tuple(db.execute("SELECT answer,answer_details FROM questions").fetchone()) == ("保留", "{}")
        assert tuple(db.execute("SELECT version_id,text,source_spans FROM chunks").fetchone()) == ("v", "原段落", "[]")
        assert tuple(db.execute("SELECT human_correctness,trace FROM experiment_items").fetchone()) == (2, "{}")


def test_snapshot_blocks_competing_updates(client, teacher):
    """同课存在运行中任务时上传、重试和删除均被阻止，其他课程独立。"""
    course = create_course(client, teacher)
    doc = upload(client, teacher, course, NOTES)
    failed = upload(client, teacher, course, "短文", doc["id"])
    with connect() as db:
        db.execute("INSERT INTO experiments(id,course_id,user_id,name,status,created_at) SELECT 'e',id,teacher_id,'实验','running',? FROM courses WHERE id=?", (now(), course))
    post = client.post(f"/api/courses/{course}/documents", headers=teacher, files={"file": ("新.md", NOTES.encode())})
    assert post.status_code == 409
    assert client.post(f"/api/versions/{failed['version_id']}/retry", headers=teacher).status_code == 409
    assert client.delete(f"/api/documents/{doc['id']}", headers=teacher).status_code == 409
    upload(client, teacher, create_course(client, teacher, "OTHER"), NOTES)


def test_score_history_is_atomic(client, teacher, generating):
    """重复组号、半批错误和重复导入不应污染已写评分。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    result = run(client, teacher, course)
    url = f"/api/experiments/{result['id']}/scores"
    item = {"group": "structure_hybrid", "sample_id": "A", "human_correctness": 1}
    for batch, expected in (([item], 200), ([item], 200), ([item, item], 422),
                            ([dict(item, human_correctness=2), dict(item, sample_id="missing")], 422)):
        assert client.patch(url, headers=teacher, json={"items": batch}).status_code == expected
    with connect() as db:
        record, = db.execute("SELECT before_json,after_json FROM experiment_score_history").fetchall()
        assert json.loads(record[0])["human_correctness"] is None
        assert json.loads(record[1])["human_correctness"] == 1
        assert db.execute("SELECT human_correctness FROM experiment_items WHERE sample_id='A' AND group_key='structure_hybrid'").fetchone()[0] == 1


def test_explicit_enable_and_plan_validation(client, teacher, monkeypatch, tmp_path):
    """新方案显式启用并校验配置、语料和摘要。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    body = dict(course_id=course, dataset=DATASET, study_profile="ablation")
    assert client.post("/api/experiments", headers=teacher, json=body).status_code == 422
    monkeypatch.setattr(settings, "enable_evidence_study", True)
    monkeypatch.setattr(settings, "evidence_plan_path", tmp_path / "plan.json")
    plan = dict(stage="dedup", config=config_signature(), corpus={"a": "b"})
    settings.evidence_plan_path.write_text(json.dumps(dict(plan=plan, sha256=signature(plan))), encoding="utf8")
    assert selected_stage(corpus={"a": "b"}) == "dedup"
    with pytest.raises(ValueError, match="资料"):
        selected_stage(corpus={"a": "other"})
    settings.evidence_plan_path.write_text(json.dumps(dict(plan=plan, sha256="invalid")), encoding="utf8")
    with pytest.raises(ValueError, match="摘要"):
        selected_stage()


# -------------------- 实验分组与权限 -------------------- #
def test_ablation_groups_and_teacher_drilldown(client, teacher, student, monkeypatch):
    """所有消融组使用同一候选，生成类组不进入纯检索任务。"""
    import httpx
    from tests.test_management import make_teacher
    from backend.models import ModelService
    from tests.test_scoring import REAL_GENERATE
    from backend.study import STAGES

    def fake_model(request):
        """覆盖两种输出格式，并且只接收问题、系统提示及课程正文。"""
        body = json.loads(request.content)
        assert "reference_answer" not in str(body)
        text = {"citations": [1], "text": "基于真实片段。"}
        content = {"claims": [text]}
        if "items" in body["format"]["properties"]:
            content = {"items": [{"aspect": 1, "statements": [{"text": "基于原句。", "sentence_ids": [1]}]}]}
        if "answer" in body["format"]["properties"]:
            content = {"answer": "直接回答。"}
        return httpx.Response(200, json={"done": True, "message": {"content": json.dumps(content)}, "eval_count": 20})

    models = client.app.state.knowledge.models
    models.client.close()
    models.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(fake_model))
    monkeypatch.setattr(ModelService, "generate", REAL_GENERATE)
    monkeypatch.setattr(settings, "enable_evidence_study", True)
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    other = make_teacher(client)
    for generate, count in [(True, 6), (False, 3)]:
        body = dict(course_id=course, dataset=DATASET, study_profile="ablation", generate_answers=generate)
        start = client.post("/api/experiments", headers=teacher, json=body).json()
        assert start["groups"] == count
        base = "/api/experiments/" + start["id"]
        info = client.get(base, headers=teacher).json()
        assert info["status"] == "completed", info["error"]
        assert len(info["items"]) == count*3
        assert all("trace" not in row and "messages" not in row for row in info["items"])
        single = base + "/comparison?sample_id=A"
        for headers in (student, other):
            assert client.get(single, headers=headers).status_code == 403
        sample = client.get(single, headers=teacher).json()
        assert [row["group"] for row in sample["groups"]] == list(STAGES)[:count]
        assert len({row["trace"]["pool_key"] for row in sample["groups"]}) == 1
        assert sample["pool"]["hybrid"]
        full = client.get(base + "/export", headers=teacher).json()
        assert set(full["pools"]) == {"A", "B", "C"} and len(full["groups"]) == count
        assert "direct_baseline" not in full
        if generate:
            assert len({row["trace"]["body_signature"] for row in sample["groups"][-3:]}) == 1
            assert sample["groups"][-1]["messages"][1]["content"]
            assert sample["groups"][-1]["trace"]["answer_details"]["status"] == "answered"
            # 只有备注的题目保持待评，不能仅靠评分时间通过验收。
            updated = client.patch(base+"/scores", headers=teacher, json={"items": [
                {"group": "sentences", "sample_id": "A", "human_notes": "待复核"}]}).json()
            assert updated["scoring"]["scored"] == 0
            assert updated["groups"][-1]["joint_full_count"] is None


def test_confirmation_profile(client, teacher, generating, monkeypatch, tmp_path):
    """确认组必须按冻结方案运行，不自动打开重排或更换资料。"""
    monkeypatch.setattr(settings, "enable_evidence_study", True)
    course = create_course(client, teacher)
    doc = upload(client, teacher, course, NOTES)
    body = dict(course_id=course, dataset=DATASET, study_profile="confirmation", generate_answers=True)
    assert client.post("/api/experiments", headers=teacher, json=body).status_code == 422
    snapshot = client.app.state.knowledge.current_chunks(course, "structure")[0]
    plan = dict(stage="dedup", config=config_signature(), corpus={snapshot["document_name"]: snapshot["sha256"]})
    path = tmp_path / "frozen.json"
    path.write_text(json.dumps(dict(plan=plan, sha256=signature(plan))), encoding="utf8")
    monkeypatch.setattr(settings, "evidence_plan_path", path)
    start = client.post("/api/experiments", headers=teacher, json=body).json()
    run_result = client.get(f"/api/experiments/{start['id']}", headers=teacher).json()
    assert run_result["status"] == "completed", run_result["error"]
    assert len(run_result["items"]) == 12
    upload(client, teacher, course, NOTES + "\n更新题。", doc["id"])
    assert client.post("/api/experiments", headers=teacher, json=body).status_code == 422
