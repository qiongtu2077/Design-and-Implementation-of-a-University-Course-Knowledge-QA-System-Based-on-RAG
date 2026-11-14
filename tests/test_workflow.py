"""验证课程隔离、版本切换、历史证据、角色权限与反馈闭环。"""
from backend.db import connect


def create_course(client, headers, code="NET"):
    """创建测试课程并返回主键。"""
    response = client.post("/api/courses", headers=headers, json={"name": code, "code": code, "description": "测试课程"})
    assert response.status_code == 201
    return response.json()["id"]


def upload(client, headers, course, text, document_id=None):
    """上传独立文本，等待 TestClient 执行后台索引任务。"""
    response = client.post(f"/api/courses/{course}/documents", params={"document_id": document_id} if document_id else {}, headers=headers,
                           files={"file": ("讲义.md", text.encode(), "text/markdown")})
    assert response.status_code == 202, response.text
    return response.json()


def test_versions_course_scope_history_and_deletion(client, teacher, student):
    """新版发布后只检索新版，删除索引后历史证据仍可回看。"""
    first = create_course(client, teacher, "FIRST")
    second = create_course(client, teacher, "SECOND")
    document = upload(client, teacher, first, "# TCP\nTCP通过序号、确认与重传实现可靠传输。这是第一版课程专用资料。")
    upload(client, teacher, second, "# 其他课程\n这份资料仅属于第二门课程，不得进入第一门课程的检索上下文。")
    payload = {"course_id": first, "question": "解释TCP可靠传输"}
    answer = client.post("/api/questions", headers=student, json=payload).json()
    assert not answer["refused"]
    assert all(item["course_id"] == first and item["version"] == 1 for item in answer["evidence"])
    assert client.get(f"/api/sources/{document['version_id']}/1", headers=student).status_code == 200
    upload(client, teacher, first, "# TCP更新\nTCP的第二版课程内容已经发布，原有知识片段不应继续出现在当前检索中。", document["id"])
    new_answer = client.post("/api/questions", headers=student, json=payload).json()
    assert all(item["version"] == 2 for item in new_answer["evidence"])
    historical = client.get(f"/api/questions/{answer['id']}", headers=student).json()
    assert historical["evidence"][0]["version"] == 1
    assert "第一版" in historical["evidence"][0]["text"]
    assert client.delete(f"/api/documents/{document['id']}", headers=student).status_code == 403
    assert client.delete(f"/api/documents/{document['id']}", headers=teacher).status_code == 200
    refused = client.post("/api/questions", headers=student, json=payload).json()
    assert refused["refused"] and not refused["evidence"]
    assert client.get(f"/api/questions/{answer['id']}", headers=student).json()["evidence"]


def test_failed_new_version_keeps_current_and_feedback_review(client, teacher, student):
    """失败更新不替换有效版本；教师审核反馈不自动改写知识。"""
    course = create_course(client, teacher)
    document = upload(client, teacher, course, "# UDP\nUDP提供无连接的数据报服务，不承诺可靠交付，应用可自行定义所需机制。")
    assert client.post(f"/api/courses/{course}/documents", headers=teacher, files={"file": ("空文件.txt", b"")}).status_code == 422
    # 空上传被接口拒绝；使用不可提取文本的合法扩展文件验证处理失败状态。
    invalid = client.post(f"/api/courses/{course}/documents?document_id={document['id']}", headers=teacher, files={"file": ("坏文件.pdf", b"invalid-pdf", "application/pdf")})
    assert invalid.status_code == 202
    item = client.get(f"/api/courses/{course}/documents", headers=student).json()[0]
    assert item["status"] == "failed" and item["current_version"] == 1
    answer = client.post("/api/questions", headers=student, json={"course_id": course, "question": "UDP是什么服务"}).json()
    assert answer["evidence"][0]["version"] == 1
    assert client.post(f"/api/questions/{answer['id']}/feedback", headers=student, json={"rating": -1, "comment": "希望补充例子"}).status_code == 200
    feedback = client.get(f"/api/feedback?course_id={course}", headers=teacher).json()[0]
    assert feedback["status"] == "pending"
    assert client.patch(f"/api/feedback/{feedback['id']}", headers=student, json={"status": "resolved", "reply": "越权"}).status_code == 403
    assert client.patch(f"/api/feedback/{feedback['id']}", headers=teacher, json={"status": "resolved", "reply": "已核对，将在新版资料补充。"}).status_code == 200
    assert client.get(f"/api/feedback?course_id={course}", headers=student).json()[0]["status"] == "resolved"
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM versions WHERE document_id=?", (document["id"],)).fetchone()[0] == 2


def test_auth_roles_history_privacy_and_logout(client, teacher, student):
    """学生无法管理资料、冒领教师身份或读取他人的私人问答。"""
    assert client.get("/api/courses").status_code == 401
    assert client.post("/api/courses", headers=student, json={"name": "越权", "code": "BAD"}).status_code == 403
    course = create_course(client, teacher)
    assert client.post(f"/api/courses/{course}/documents", headers=student, files={"file": ("a.txt", b"test")}).status_code == 403
    answer = client.post("/api/questions", headers=teacher, json={"course_id": course, "question": "课程资料在哪里"}).json()
    assert client.get(f"/api/questions/{answer['id']}", headers=student).status_code == 403
    registered = client.post("/api/auth/register", json={"username": "other", "password": "other123", "name": "另一同学", "role": "teacher"}).json()
    assert registered["user"]["role"] == "student"
    assert client.post("/api/auth/logout", headers=student).status_code == 200
    assert client.get("/api/auth/me", headers=student).status_code == 401
