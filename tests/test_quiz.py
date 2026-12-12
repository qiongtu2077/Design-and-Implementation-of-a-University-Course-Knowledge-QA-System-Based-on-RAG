"""F1.7 智能练习：知识点树、按题型配比分批出题与防超纲校验、答案保密、确定性判分、主观题批改、班级学情联动。"""
import json
import re
from types import SimpleNamespace
import httpx
import pytest
from backend.db import connect, initialize, now, uid
from backend.quiz import grade_subjective
from tests.test_management import make_teacher
from tests.test_workflow import create_course, upload

NOTES = "# 第二章 传输层\nTCP提供面向连接的可靠字节流服务，使用序号、确认与重传机制保证可靠交付。\n# 第三章 网络层\n路由器根据转发表转发分组，IP协议提供尽力而为的数据报服务。"
QUESTIONS = {
    "单选题": dict(prompt="关于TCP提供的服务，下列说法正确的是", options=["A. 面向连接的可靠字节流服务", "B. 无连接的数据报服务", "C. 只负责路由选择", "D. 提供物理层编码"], answer=["A"], scoring_points=[]),
    "多选题": dict(prompt="TCP保证可靠交付使用了哪些机制", options=["序号", "确认", "重传机制", "电路交换"], answer=["A", "B", "C"], scoring_points=[]),
    "简答题": dict(prompt="简述TCP保证可靠交付的机制", options=[], answer=["TCP使用序号、确认与重传机制保证可靠交付"], scoring_points=["使用序号", "确认与重传"]),
    "综合题": dict(prompt="比较TCP与IP提供的服务", options=[], answer=["TCP提供面向连接的可靠字节流服务，IP提供尽力而为的数据报服务"], scoring_points=["TCP面向连接可靠", "IP尽力而为", "两者层次不同"]),
}
UNGROUNDED = dict(evidence=1, prompt="下列哪项是TCP的发明年份", options=["量子纠缠通信", "星际中继协议", "光子隐形传态", "引力波调制"], answer=["A"], scoring_points=[], explanation="编造的题目")


@pytest.fixture
def tutor(client):
    """按出题提示中的题型与数量返回题目，按批改提示返回评分；可注入一次不合格题目以验证丢弃重试。"""
    state = dict(requests=[], inject_invalid=False, counter=0, empty=False,
                 grade=dict(hits=[dict(point=1, quote="TCP用序号")], analysis="还需说明确认与重传。"))

    def respond(request):
        """出题请求 format 含 questions，批改请求 format 含 hits。"""
        body = json.loads(request.content)
        state["requests"].append(body)
        prompt = body["messages"][1]["content"]
        if "questions" in body["format"]["properties"]:
            kind = re.search(r"题型：(\S+)", prompt).group(1)
            count = int(re.search(r"题目数量：(\d+)", prompt).group(1))
            questions = []
            if state["inject_invalid"]:
                state["inject_invalid"] = False
                questions.append(UNGROUNDED)
                count -= 1
            for _ in range(count):
                state["counter"] += 1
                template = QUESTIONS[kind]
                questions.append(dict(template, evidence=1, prompt=f"{template['prompt']}（第{state['counter']}题）", explanation="依据课件原文：TCP提供面向连接的可靠字节流服务。"))
            content = {"questions": [] if state["empty"] else questions}
        else:
            content = state["grade"]
        return httpx.Response(200, json={"message": {"content": json.dumps(content, ensure_ascii=False)}, "eval_count": 30, "prompt_eval_count": 50})

    models = client.app.state.knowledge.models
    models.client.close()
    models.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    return state


def generate(client, headers, course, **payload):
    """发起出题并返回练习详情（TestClient 会在返回前执行后台任务）。"""
    response = client.post("/api/quizzes/generate", headers=headers, json=dict(course_id=course, **payload))
    assert response.status_code == 202, response.text
    return client.get(f"/api/quizzes/{response.json()['id']}", headers=headers).json()


def test_knowledge_point_tree_from_published_headings(client, teacher, student):
    """知识点树按资料聚合当前发布版本的结构分块章节标题。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    tree = client.get(f"/api/courses/{course}/knowledge-points", headers=student).json()
    assert [(group["document_name"], [point["heading"] for point in group["points"]]) for group in tree] == [("讲义.md", ["第二章 传输层", "第三章 网络层"])]


def test_single_type_quiz_hides_answers_and_grades_objectively(client, teacher, student, tutor):
    """只选单选题：题目绑定课件证据、提交前不泄露答案；单选完全匹配满分，答错 0 分。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    tutor["inject_invalid"] = True
    quiz = generate(client, student, course, knowledge_points=["第二章 传输层"], question_types=["single_choice"], count=2)
    assert quiz["status"] == "in_progress" and quiz["question_count"] == 2 and quiz["max_score"] == 10
    assert all("量子" not in item["prompt"] for item in quiz["items"]) and len(tutor["requests"]) == 2
    first = quiz["items"][0]
    assert first["options"][0] == "面向连接的可靠字节流服务" and "correct_answer" not in first and "explanation" not in first and "score" not in first
    assert first["source_evidence"] == {"document_name": "讲义.md", "heading": "第二章 传输层"}
    assert quiz["config"]["seed"] and quiz["config"]["notes"] == []
    answers = [{"item_id": quiz["items"][0]["id"], "answer": ["A"]}, {"item_id": quiz["items"][1]["id"], "answer": ["B"]}]
    assert client.post(f"/api/quizzes/{quiz['id']}/submit", headers=student, json={"answers": answers}).json()["status"] == "graded"
    graded = client.get(f"/api/quizzes/{quiz['id']}", headers=student).json()
    assert [(item["score"], item["is_correct"]) for item in graded["items"]] == [(5, 2), (0, 0)]
    assert graded["total_score"] == 5 and graded["accuracy"] == 0.5 and graded["items"][0]["correct_answer"] == ["A"]
    source = graded["items"][0]["source_evidence"]
    assert source["page_start"] == 1 and "可靠字节流" in source["text"] and source["version"] == 1
    assert client.post(f"/api/quizzes/{quiz['id']}/submit", headers=student, json={"answers": answers}).status_code == 409


def test_mixed_types_partial_credit_and_subjective_grading(client, teacher, student, tutor):
    """组合题型按配比分批生成；多选漏选得部分分、错选 0 分；主观题由模型逐条判定采分点，得分按命中比例计算并按 0.5 取整。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    types = ["single_choice", "multiple_choice", "short_answer", "essay"]
    quiz = generate(client, student, course, knowledge_points=["第二章 传输层"], custom_topic="TCP与IP服务的区别", question_types=types,
                    count=5, type_counts={"single_choice": 1, "multiple_choice": 2, "short_answer": 1, "essay": 1})
    kinds = [item["question_type"] for item in quiz["items"]]
    assert sorted(kinds) == sorted(["single_choice", "multiple_choice", "multiple_choice", "short_answer", "essay"])
    assert quiz["max_score"] == 5 + 5 + 5 + 10 + 15 and {item["knowledge_point"] for item in quiz["items"]} == {"第二章 传输层", "TCP与IP服务的区别"}
    by_kind = {}
    for item in quiz["items"]:
        by_kind.setdefault(item["question_type"], []).append(item["id"])
    answers = [{"item_id": by_kind["single_choice"][0], "answer": ["A"]}, {"item_id": by_kind["multiple_choice"][0], "answer": ["A", "B"]},
               {"item_id": by_kind["multiple_choice"][1], "answer": ["A", "D"]}, {"item_id": by_kind["short_answer"][0], "answer": "TCP用序号保证可靠"},
               {"item_id": by_kind["essay"][0], "answer": ""}]
    assert client.post(f"/api/quizzes/{quiz['id']}/submit", headers=student, json={"answers": answers}).json()["status"] == "grading"
    graded = client.get(f"/api/quizzes/{quiz['id']}", headers=student).json()
    scores = {item["id"]: item for item in graded["items"]}
    assert (scores[by_kind["multiple_choice"][0]]["score"], scores[by_kind["multiple_choice"][0]]["is_correct"]) == (2.5, 1)
    assert scores[by_kind["multiple_choice"][1]]["score"] == 0
    short = scores[by_kind["short_answer"][0]]
    assert (short["score"], short["is_correct"]) == (5, 1) and short["scoring_points"] == ["使用序号", "确认与重传"]
    assert short["ai_feedback"]["hit_points"] == ["使用序号"] and short["ai_feedback"]["missing_points"] == ["确认与重传"]
    assert [(item["point"], item["hit"]) for item in short["ai_feedback"]["judgements"]] == [(1, True), (2, False)]
    essay = scores[by_kind["essay"][0]]
    assert essay["score"] == 0 and essay["ai_feedback"]["analysis"].startswith("未作答。参考答案：")
    assert graded["status"] == "graded" and graded["total_score"] == 5 + 2.5 + 0 + 5 + 0 and abs(graded["accuracy"] - 12.5 / 40) < 1e-9
    grading = [body for body in tutor["requests"] if "hits" in body["format"]["properties"]]
    assert len(grading) == 1 and "学生答案：TCP用序号保证可靠" in grading[0]["messages"][1]["content"] and "采分点" in grading[0]["messages"][1]["content"]
    assert grading[0]["format"]["properties"]["hits"]["maxItems"] == 2 and "minItems" not in grading[0]["format"]["properties"]["hits"]
    # 只列出答出的采分点：每条都必须带编号和学生原话，没有逐条的 hit 布尔值
    entry = grading[0]["format"]["$defs"]["PointHit"]
    assert list(entry["properties"]) == ["point", "quote"] and entry["required"] == ["point", "quote"]


def test_subjective_grading_counts_only_quoted_points():
    """列出答出的采分点：须有出自学生答案的原话才计分；越界编号、无原话或编造的原话不计；得分按答出比例确定性计算。"""
    calls = []

    class FakeModels:
        def chat_json(self, messages, schema, model=None, options=None):
            calls.append(schema)
            return dict(hits=[dict(point=1, quote="用序号保证可靠"), dict(point=2, quote="使用确认与重传机制"),
                              dict(point=2, quote=""), dict(point=9, quote="TCP")], analysis="还需说明确认、重传与超时。"), 0

    item = dict(prompt="简述TCP可靠传输", max_score=10, scoring_points=json.dumps(["使用序号", "确认与重传", "超时重传"], ensure_ascii=False),
                correct_answer=json.dumps("TCP使用序号、确认与超时重传保证可靠交付", ensure_ascii=False),
                source_evidence=json.dumps(dict(document_name="讲义.md", page_start=1, text=NOTES), ensure_ascii=False))
    score, level, feedback = grade_subjective(SimpleNamespace(models=FakeModels()), item, "TCP用序号保证可靠")
    assert (score, level) == (3.5, 1) and feedback["hit_points"] == ["使用序号"] and feedback["missing_points"] == ["确认与重传", "超时重传"]
    assert [item["hit"] for item in feedback["judgements"]] == [True, False, False] and calls[0]["properties"]["hits"]["maxItems"] == 3
    assert [item["quote"] for item in feedback["judgements"]] == ["用序号保证可靠", "", ""]


def test_quiz_access_validation_and_failures(client, teacher, student, tutor):
    """他人不可查看练习，课程教师可下钻；无资料、空主题、配比不符与模型无合格题目均给出明确结果。"""
    course = create_course(client, teacher)
    empty = create_course(client, teacher, "EMPTY")
    assert client.post("/api/quizzes/generate", headers=student, json={"course_id": empty, "knowledge_points": ["x"], "question_types": ["essay"]}).status_code == 409
    upload(client, teacher, course, NOTES)
    for invalid in ({"question_types": ["essay"]}, {"knowledge_points": ["第二章 传输层"], "question_types": []},
                    {"knowledge_points": ["第二章 传输层"], "question_types": ["essay"], "count": 3, "type_counts": {"essay": 2}},
                    {"knowledge_points": ["第二章 传输层"], "question_types": ["essay"], "count": 2, "type_counts": {"essay": 1, "single_choice": 1}},
                    {"knowledge_points": ["第二章 传输层"], "question_types": ["essay"], "count": 21}):
        assert client.post("/api/quizzes/generate", headers=student, json=dict(course_id=course, **invalid)).status_code == 422
    quiz = generate(client, student, course, knowledge_points=["第三章 网络层"], question_types=["short_answer"], count=1)
    registered = client.post("/api/auth/register", json={"username": "wangwu", "password": "wangwu123", "name": "王五"}).json()
    other_student = {"Authorization": "Bearer " + registered["token"]}
    assert client.get(f"/api/quizzes/{quiz['id']}", headers=other_student).status_code == 404
    assert client.post(f"/api/quizzes/{quiz['id']}/submit", headers=other_student, json={"answers": []}).status_code == 404
    assert client.get(f"/api/quizzes/{quiz['id']}", headers=make_teacher(client)).status_code == 403
    teacher_view = client.get(f"/api/quizzes/{quiz['id']}", headers=teacher).json()
    assert teacher_view["items"][0]["correct_answer"] and teacher_view["student_name"] == "同学"
    assert client.post(f"/api/quizzes/{quiz['id']}/submit", headers=student, json={"answers": [{"item_id": "missing", "answer": "x"}]}).status_code == 422
    assert client.get(f"/api/quizzes/{quiz['id']}", headers=student).json()["status"] == "in_progress"
    tutor["empty"] = True
    failed = generate(client, student, course, knowledge_points=["第三章 网络层"], question_types=["essay"], count=1)
    assert failed["status"] == "failed" and "未能基于课件生成通过校验的题目" in failed["error"]
    listed = client.get(f"/api/quizzes?course_id={course}", headers=student).json()
    assert [item["status"] for item in listed] == ["failed", "in_progress"] and listed[1]["knowledge_points"] == ["第三章 网络层"]
    assert client.delete(f"/api/quizzes/{failed['id']}", headers=student).status_code == 200
    with connect() as db:
        db.execute("UPDATE quizzes SET status='generating' WHERE id=?", (quiz["id"],))
    busy = client.post("/api/quizzes/generate", headers=student, json={"course_id": course, "knowledge_points": ["第三章 网络层"], "question_types": ["essay"]})
    assert busy.status_code == 409 and "正在生成" in busy.json()["detail"]
    assert client.delete(f"/api/quizzes/{quiz['id']}", headers=student).status_code == 409


def test_interrupted_quiz_tasks_are_recovered_on_startup(client, student):
    """服务重启时：出题中的练习标记失败，批改中的练习退回可重新提交。"""
    with connect() as db:
        user = db.execute("SELECT id FROM users WHERE username='student'").fetchone()["id"]
        for quiz_id, status in (("q-generating", "generating"), ("q-grading", "grading")):
            db.execute("""INSERT INTO quizzes(id,user_id,course_id,topic,knowledge_points,question_types,question_count,status,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""", (quiz_id, user, "c", "主题", "[]", "[]", 1, status, now()))
    initialize()
    with connect() as db:
        rows = dict(db.execute("SELECT id,status FROM quizzes").fetchall())
    assert rows == {"q-generating": "failed", "q-grading": "in_progress"}


def test_class_analytics_updates_after_each_graded_quiz(client, teacher, student, tutor):
    """学生在班级完成练习后，教师看板的作答次数、成绩与知识点正确率实时更新；其他教师 403。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    klass = client.post(f"/api/courses/{course}/classes", headers=teacher, json={"name": "计科2301演示班", "code": "CSNET2301"}).json()
    client.post("/api/classes/join", headers=student, json={"code": "CSNET2301"})
    empty = client.get(f"/api/classes/{klass['id']}/analytics", headers=teacher).json()
    assert empty["summary"]["student_count"] == 1 and empty["summary"]["quiz_count"] == 0 and empty["summary"]["average_percent"] is None
    quiz = generate(client, student, course, knowledge_points=["第二章 传输层"], question_types=["single_choice"], count=2)
    assert quiz["class_id"] == klass["id"]
    client.post(f"/api/quizzes/{quiz['id']}/submit", headers=student, json={"answers": [{"item_id": quiz["items"][0]["id"], "answer": ["A"]}]})
    analytics = client.get(f"/api/classes/{klass['id']}/analytics", headers=teacher).json()
    assert analytics["summary"]["quiz_count"] == 1 and analytics["summary"]["average_percent"] == 50.0 and analytics["summary"]["score_rate"] == 0.5
    point = analytics["knowledge_points"][0]
    assert point["knowledge_point"] == "第二章 传输层" and point["item_count"] == 2 and point["score_rate"] == 0.5 and point["weak"] and point["wrong_rate"] == 0.5
    row = analytics["students"][0]
    assert row["username"] == "student" and row["quiz_count"] == 1 and row["last_practice"]
    second = generate(client, student, course, knowledge_points=["第三章 网络层"], question_types=["single_choice"], count=1)
    client.post(f"/api/quizzes/{second['id']}/submit", headers=student, json={"answers": [{"item_id": second["items"][0]["id"], "answer": ["A"]}]})
    updated = client.get(f"/api/classes/{klass['id']}/analytics", headers=teacher).json()
    assert updated["summary"]["quiz_count"] == 2 and updated["students"][0]["quiz_count"] == 2
    assert {item["knowledge_point"]: item["score_rate"] for item in updated["knowledge_points"]} == {"第二章 传输层": 0.5, "第三章 网络层": 1.0}
    drill = client.get(f"/api/classes/{klass['id']}/students/{row['student_id']}", headers=teacher).json()
    assert len(drill["quizzes"]) == 2 and drill["weak_points"] == [{"knowledge_point": "第二章 传输层", "count": 1}]
    assert client.get(f"/api/classes/{klass['id']}/students/{uid()}", headers=teacher).status_code == 404
    assert client.get(f"/api/classes/{klass['id']}/analytics", headers=make_teacher(client)).status_code == 403
