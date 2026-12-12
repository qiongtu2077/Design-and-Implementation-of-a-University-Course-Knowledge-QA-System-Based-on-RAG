"""F1.3–F1.5：分块预览、检索诊断、课程编辑删除、班级与师生匹配、修改密码、实验进度与摘要列表。"""
import pytest
from backend.auth import hash_password
from backend.bootstrap import bootstrap_demo_class
from backend.config import settings
from backend.db import connect, uid
from backend.models import ModelService
from tests.test_workflow import create_course, upload

NOTES = "# 第一章 网络体系结构\n" + "计算机网络采用分层体系结构，每一层通过接口为上一层提供服务。" * 8 + "\n# 第二章 传输层\nTCP提供面向连接的可靠字节流服务，使用序号、确认与重传机制保证可靠交付。UDP提供无连接的数据报服务。"


def login(client, username, password):
    """登录并返回认证请求头。"""
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


def make_teacher(client, username="teacher2"):
    """直接写库创建第二位教师（教师账号不开放注册）。"""
    with connect() as db:
        db.execute("INSERT INTO users(id,username,name,password,role) VALUES(?,?,?,?,?)", (uid(), username, "王老师", hash_password("teacher456"), "teacher"))
    return login(client, username, "teacher456")


def test_chunk_preview_compares_strategies_for_course_teacher_only(client, teacher, student):
    """教师可按策略预览分块（标题、页码、字数），学生与其他教师不可访问。"""
    course = create_course(client, teacher)
    version = upload(client, teacher, course, NOTES)["version_id"]
    fixed = client.get(f"/api/versions/{version}/chunks?strategy=fixed", headers=teacher).json()
    structure = client.get(f"/api/versions/{version}/chunks", headers=teacher).json()
    assert structure["strategy"] == "structure" and structure["count"] >= 2 and fixed["count"] >= 1
    assert {chunk["heading"] for chunk in structure["chunks"]} == {"第一章 网络体系结构", "第二章 传输层"}
    first = structure["chunks"][0]
    assert first["seq"] == 1 and first["char_len"] == len(first["text"]) and first["page_start"] == 1
    assert any(chunk["text"].startswith("# 第二章 传输层") for chunk in structure["chunks"])
    assert client.get(f"/api/versions/{version}/chunks", headers=student).status_code == 403
    assert client.get(f"/api/versions/{version}/chunks", headers=make_teacher(client)).status_code == 403
    assert client.get(f"/api/versions/{version}/chunks?strategy=bad", headers=teacher).status_code == 422


def test_retrieve_debug_returns_three_channels_without_generation(client, teacher, student, monkeypatch):
    """检索诊断同时返回 BM25 / 向量 / RRF 三路排名与分数，不调用生成模型。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)

    def forbidden(*args, **kwargs):
        """诊断接口不得调用生成模型。"""
        raise AssertionError("检索诊断不应调用生成模型")

    monkeypatch.setattr(ModelService, "generate", forbidden)
    result = client.post(f"/api/courses/{course}/retrieve-debug", headers=teacher, json={"question": "TCP如何保证可靠交付", "top_k": 3}).json()
    assert set(result) >= {"bm25", "vector", "hybrid", "elapsed_ms", "chunk_count"}
    assert result["bm25"][0]["keyword_score"] > 0 and "第二章" in result["bm25"][0]["heading"]
    assert all(item["rank"] == index for index, item in enumerate(result["hybrid"], 1)) and len(result["hybrid"]) <= 3
    top = result["hybrid"][0]
    assert top["rrf_score"] > 0 and top["bm25_rank"] is not None and top["vector_rank"] is not None
    assert client.post(f"/api/courses/{course}/retrieve-debug", headers=student, json={"question": "TCP如何保证可靠交付"}).status_code == 403


def test_course_update_and_confirmed_deletion_keep_question_snapshots(client, teacher, student):
    """课程可改名；删除需输入课程代码确认，清理资料文件与班级，历史问答证据快照保留。"""
    course = create_course(client, teacher, "NET")
    assert client.patch(f"/api/courses/{course}", headers=student, json={"name": "越权"}).status_code == 403
    updated = client.patch(f"/api/courses/{course}", headers=teacher, json={"name": "计算机网络（2026 春）", "description": "新的简介"}).json()
    assert updated["name"] == "计算机网络（2026 春）" and updated["code"] == "NET"
    upload(client, teacher, course, NOTES)
    client.post(f"/api/courses/{course}/classes", headers=teacher, json={"name": "计科2302班"})
    answer = client.post("/api/questions", headers=student, json={"course_id": course, "question": "TCP提供什么服务"}).json()
    files = list((settings.data_dir / "uploads").iterdir())
    assert files
    assert client.delete(f"/api/courses/{course}", headers=teacher).status_code == 422
    deleted = client.delete(f"/api/courses/{course}?confirm=NET", headers=teacher).json()
    assert deleted["deleted"] == {"documents": 1, "versions": 1, "classes": 1, "experiments": 0}
    assert not any(path.exists() for path in files)
    assert all(item["id"] != course for item in client.get("/api/courses", headers=student).json())
    snapshot = client.get(f"/api/questions/{answer['id']}", headers=student).json()
    assert snapshot["evidence"] and "可靠字节流" in snapshot["evidence"][0]["text"]
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM classes").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0


def test_classes_join_rules_and_cross_teacher_isolation(client, teacher, student):
    """班级加入码入班、同课程只能加入一个班、注册时选填加入码、其他教师访问返回 403。"""
    course = create_course(client, teacher)
    first = client.post(f"/api/courses/{course}/classes", headers=teacher, json={"name": "计科2301班", "code": "net-a1"}).json()
    second = client.post(f"/api/courses/{course}/classes", headers=teacher, json={"name": "计科2302班"}).json()
    assert first["code"] == "NET-A1" and second["code"].startswith("NET") and len(second["code"]) == 7
    assert client.post(f"/api/courses/{course}/classes", headers=teacher, json={"name": "重复", "code": "NET-A1"}).status_code == 409
    assert client.post(f"/api/courses/{course}/classes", headers=student, json={"name": "越权"}).status_code == 403
    joined = client.post("/api/classes/join", headers=student, json={"code": "net-a1"}).json()
    assert joined["class_id"] == first["id"] and joined["joined"]
    assert client.post("/api/classes/join", headers=student, json={"code": "NET-A1"}).json()["joined"] is False
    conflict = client.post("/api/classes/join", headers=student, json={"code": second["code"]})
    assert conflict.status_code == 409 and "同一课程只能加入一个班级" in conflict.json()["detail"]
    assert client.post("/api/classes/join", headers=student, json={"code": "NOPE"}).status_code == 404
    assert client.post("/api/classes/join", headers=teacher, json={"code": "NET-A1"}).status_code == 403
    mine = client.get("/api/classes/my", headers=student).json()
    assert [(item["class_name"], item["course_id"]) for item in mine] == [("计科2301班", course)]
    assert client.get("/api/courses", headers=student).json()[0]["my_class"]["class_name"] == "计科2301班"
    assert client.post("/api/auth/register", json={"username": "lisi", "password": "lisi123", "name": "李四", "class_code": "WRONG"}).status_code == 422
    assert client.post("/api/auth/login", json={"username": "lisi", "password": "lisi123"}).status_code == 401
    registered = client.post("/api/auth/register", json={"username": "lisi", "password": "lisi123", "name": "李四", "class_code": second["code"].lower()}).json()
    lisi = {"Authorization": "Bearer " + registered["token"]}
    assert client.get("/api/classes/my", headers=lisi).json()[0]["class_id"] == second["id"]
    classes = {item["id"]: item for item in client.get(f"/api/courses/{course}/classes", headers=teacher).json()}
    assert classes[first["id"]]["member_count"] == 1 and classes[second["id"]]["member_count"] == 1
    other = make_teacher(client)
    for path in (f"/api/classes/{first['id']}/members", f"/api/classes/{first['id']}/analytics"):
        assert client.get(path, headers=other).status_code == 403
        assert client.get(path, headers=student).status_code == 403
    assert client.get(f"/api/courses/{course}/classes", headers=other).status_code == 403
    assert client.delete(f"/api/classes/{first['id']}", headers=other).status_code == 403
    members = client.get(f"/api/classes/{first['id']}/members", headers=teacher).json()
    assert [member["username"] for member in members] == ["student"]
    assert client.delete(f"/api/classes/{first['id']}/members/{members[0]['student_id']}", headers=teacher).status_code == 200
    assert client.post("/api/classes/join", headers=student, json={"code": second["code"]}).json()["joined"]
    assert client.delete(f"/api/classes/{second['id']}/membership", headers=student).status_code == 200
    assert client.delete(f"/api/classes/{second['id']}", headers=teacher).status_code == 200
    assert client.get("/api/classes/my", headers=lisi).json() == []


def test_demo_class_bootstrap_is_idempotent(client, teacher, student):
    """演示课程存在时自动创建“计科2301演示班”（CSNET2301）并绑定演示学生，重复执行不重复创建。"""
    assert bootstrap_demo_class() is None
    course = client.post("/api/courses", headers=teacher, json={"name": "计算机网络", "code": "CS-NET-01"}).json()["id"]
    class_id = bootstrap_demo_class()
    assert bootstrap_demo_class() == class_id
    classes = client.get(f"/api/courses/{course}/classes", headers=teacher).json()
    assert [(item["name"], item["code"], item["member_count"]) for item in classes] == [("计科2301演示班", "CSNET2301", 1)]
    assert client.get("/api/classes/my", headers=student).json()[0]["code"] == "CSNET2301"


def test_change_password_revokes_other_sessions(client, student):
    """修改密码需验证原密码，成功后其他会话失效、当前会话保留，新密码可登录。"""
    other = login(client, "student", "student123")
    assert client.post("/api/auth/change-password", headers=student, json={"old_password": "wrong-pass", "new_password": "newpass123"}).status_code == 400
    assert client.post("/api/auth/change-password", headers=student, json={"old_password": "student123", "new_password": "student123"}).status_code == 400
    assert client.post("/api/auth/change-password", headers=student, json={"old_password": "student123", "new_password": "123"}).status_code == 422
    assert client.post("/api/auth/change-password", headers=student, json={"old_password": "student123", "new_password": "newpass123"}).status_code == 200
    me = client.get("/api/auth/me", headers=student).json()
    assert me["username"] == "student" and "token" not in me
    assert client.get("/api/auth/me", headers=other).status_code == 401
    assert client.post("/api/auth/login", json={"username": "student", "password": "student123"}).status_code == 401
    login(client, "student", "newpass123")


def test_experiment_list_is_summary_and_detail_has_items_with_progress(client, teacher):
    """实验列表只含摘要与进度，逐题结果通过详情接口按组或失败案例筛选读取。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    dataset = {"name": "进度测试", "provenance": "自动化测试", "samples": [
        {"id": "A", "question": "TCP提供什么服务", "split": "test", "category": "概念解释", "answerable": True, "reference_answer": "可靠字节流", "references": [{"document_name": "讲义.md", "page": 1, "quote": "TCP提供面向连接的可靠字节流服务"}]},
        {"id": "B", "question": "期末考试在哪个教室", "split": "test", "category": "资料外问题", "answerable": False, "reference_answer": "依据不足", "references": []}]}
    response = client.post("/api/experiments", headers=teacher, json={"course_id": course, "dataset": dataset})
    assert response.status_code == 202 and response.json()["groups"] == 4
    listed = client.get(f"/api/experiments?course_id={course}", headers=teacher).json()[0]
    assert listed["status"] == "completed" and listed["progress_stage"] == "completed" and listed["progress_current"] == listed["progress_total"] == 2
    assert "items" not in listed and all("rows" not in group for group in listed["result"]["groups"])
    detail = client.get(f"/api/experiments/{listed['id']}", headers=teacher).json()
    assert len(detail["items"]) == 8 and {item["group"] for item in detail["items"]} == {"fixed_vector", "structure_vector", "structure_bm25", "structure_hybrid"}
    assert "messages" not in detail["items"][0]
    only = client.get(f"/api/experiments/{listed['id']}?group=structure_bm25", headers=teacher).json()["items"]
    assert [item["sample_id"] for item in only] == ["A", "B"]
    bad = client.get(f"/api/experiments/{listed['id']}?bad=true", headers=teacher).json()["items"]
    assert all(item["bad"] for item in bad)
    assert client.delete(f"/api/experiments/{listed['id']}", headers=teacher).status_code == 200
    assert client.get(f"/api/experiments?course_id={course}", headers=teacher).json() == []


@pytest.mark.parametrize("strategy", ["fixed", "structure"])
def test_source_page_for_both_strategies(client, teacher, strategy):
    """无论回答使用哪种分块策略，原文页接口都返回完整页面与翻页信息。"""
    course = create_course(client, teacher)
    version = upload(client, teacher, course, NOTES)["version_id"]
    answer = client.post("/api/questions", headers=teacher, json={"course_id": course, "question": "TCP提供什么服务", "strategy": strategy}).json()
    page = client.get(f"/api/sources/{version}/{answer['evidence'][0]['page_start']}", headers=teacher).json()
    assert page["total_pages"] == 1 and page["first_page"] == page["last_page"] == 1 and "TCP" in page["text"]
