"""验证分项回答的有效性、增量语义、历史与异常边界。"""
import json
import httpx
import pytest
from backend.claims import AspectStream
from backend.config import settings
from tests.test_workflow import create_course, upload
from tests.test_streaming import parse_sse

REFS = {1: dict(text="窗口大小是10字节。", evidence=1), 2: dict(text="时限为5秒。", evidence=2)}


def packet(entries):
    """生成测试契约，每个元组包含文字和对应原句编号。"""
    return json.dumps(dict(items=[dict(aspect=i, statements=[dict(text=t, sentence_ids=ids) for t, ids in group])
                                  for i, group in enumerate(entries, 1)]))


def test_stream_removes_forged_references():
    """完整方面才展示，语法合法但不存在的引用与伪造角标都不展示。"""
    s = AspectStream(["速率", "范围", "延迟"], REFS)
    raw = packet([[('窗口"大小"是10字节。', [1])], [("伪造来源", [17]), ("伪造[2]", [1])], []])
    events = []
    for char in raw:
        events.extend(s.feed(char))
    final = s.finish()
    assert len(events) == 1 and "伪造" not in str(events)
    assert final["status"] == "partial" and list(final["sources"]) == ["1"]
    assert [i["status"] for i in final["items"]] == ["answered", "invalid", "missing"]
    s.feed("corrupted")
    assert s.finish()["status"] == "invalid"


@pytest.mark.parametrize("value,status", [
    (packet([[("数字为10秒", [1])]]), "invalid"), (packet([[("时限为5秒", [2])]]), "answered"),
    (packet([[("数值为空", [])]]), "invalid"), (packet([[]]), "insufficient"),
    ('{"items":[{"aspect":2,"statements":[]}]}', "invalid"),
    (packet([[], []]), "invalid"), (packet([[("计算得5+5=10", [1])]]), "answered"),
])
def test_aspect_boundaries(value, status):
    """区分数值单位、缺证据、越界方面与推导值。"""
    stream = AspectStream(["问题"], REFS)
    stream.feed(value)
    result = stream.finish()
    assert result["status"] == status
    if "5+5" in value:
        assert result["items"][0]["statements"][0]["needs_calculation"]


@pytest.fixture
def enhanced(client, teacher, monkeypatch):
    """课程内提供确定证据，模拟模型响应分块与连接中断。"""
    monkeypatch.setattr(settings, "enable_evidence_study", True)
    course = create_course(client, teacher)
    upload(client, teacher, course, "窗口的大小等于10字节。本课程讲解数据包的分组和重传机制。")
    state = dict(body=dict(course_id=course, question="窗口是多大？时限是多少？", evidence_mode="enhanced"),
                 raw=packet([[("窗口为10字节。", [1])], []]), done=True, calls=0)

    def respond(request):
        """同步与流式返回完全相同的内容。"""
        data = json.loads(request.content)
        state["calls"] += 1
        assert data["format"]["properties"]["items"]["maxItems"] == 2
        assert "第1页" in data["messages"][1]["content"]
        pieces = list(state["raw"]) if data["stream"] else [state["raw"]]
        return httpx.Response(200, text="\n".join(json.dumps(dict(message=dict(content=piece), done=state["done"] and i == len(pieces)-1,
                                                                  prompt_eval_count=120, eval_count=36)) for i, piece in enumerate(pieces)))
    models = client.app.state.knowledge.models
    models.client.close()
    models.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    return state


def test_numeric_identifier_is_not_a_permission_to_invent_values():
    """设备编号可从提问得到，同值单位、无算式的等号和未知编号仍需引用。"""
    for text, status in [("主机2的窗口是10B。", "answered"), ("窗口=2秒。", "invalid"),
                         ("主机3的窗口是10B。", "invalid"), ("主机2需等2秒。", "invalid")]:
        parser = AspectStream(["窗口"], REFS, "主机 2 的窗口多大")
        parser.feed(packet([[(text, [1])]]))
        assert parser.finish()["status"] == status


def test_sync_and_stream_snapshots(client, student, enhanced):
    """同一输出共用检查，历史来源与当时输入一致，查不到教师候选明细。"""
    body = enhanced["body"]
    sync = client.post("/api/questions", headers=student, json=body).json()
    events = parse_sse(client.post("/api/questions/stream", headers=student, json=body).text)
    assert [event for event, _ in events].count("delta") == 1
    done = events[-1][1]
    assert not done["refused"] and done["answer_details"]["status"] == "partial"
    assert done["answer_details"] == sync["answer_details"] and done["answer"] == sync["answer"]
    recorded = client.get("/api/questions/" + done["id"], headers=student).json()
    assert recorded["answer_details"] == done["answer_details"]
    assert "decisions" not in str(recorded)
    assert "时限" not in recorded["answer_details"]["sources"]["1"]["text"]


def test_connection_and_invalid_export(client, student, enhanced):
    """连接未完成不得落库，错误引用不得产生有效正文。"""
    enhanced["done"] = False
    body = enhanced["body"]
    events = parse_sse(client.post("/api/questions/stream", headers=student, json=body).text)
    assert events[-1][0] == "error"
    assert not client.get("/api/questions", params={"course_id": body["course_id"]}, headers=student).json()
    enhanced.update(done=True, raw=packet([[("伪造", [200])], []]))
    events = parse_sse(client.post("/api/questions/stream", headers=student, json=body).text)
    assert not any(e == "delta" for e, _ in events)
    assert events[-1][1]["config"]["refusal_reason"] == "unverified"


def test_repeated_question_and_wrong_weekday_are_not_answers():
    """编号正确也不能照抄问句或引用另一个星期。"""
    question = "实验报告周几提交？"
    refs = {1:dict(text="报告每周五提交。", evidence=1)}
    for text in ("实验报告周几提交", "周三提交。", "报告在平台提交。"):
        stream = AspectStream([question], refs, question)
        assert not stream.feed(packet([[(text, [1])]]))
        assert stream.finish()["status"] == "invalid"
    stream = AspectStream([question], refs, question)
    stream.feed(packet([[("请在周五提交。", [1])]]))
    assert stream.finish()["status"] == "answered"
    swapped = AspectStream(["有几类", "如何使用"], REFS, "有几类？如何使用？")
    assert swapped.feed(packet([[("如何使用？", [1])], [("有几类", [2])]])) == []
    assert swapped.finish()["status"] == "invalid"


def test_course_schedule_gate_distinguishes_method_and_time():
    """同主题没有日期应提前拒答，保留协议机制类和只问方式的正常问题。"""
    from backend.qa import sufficiency
    context = [dict(text="实验报告通过课程平台提交。", semantic_score=0.8)]
    for question in ("实验报告几号提交", "实验报告每周什么时候提交？"):
        enough, guard = sufficiency(context, "hybrid", question, check_schedule=True)
        assert not enough and guard["type"] == "no_schedule"
    assert sufficiency(context, "hybrid", "什么时候切换到拥塞避免？", check_schedule=True)[0]
    assert sufficiency(context, "hybrid", "实验报告怎样提交？", check_schedule=True)[0]


# -------------------- 用户取消和关闭增强入口 -------------------- #
def test_cancel_releases_inference_and_does_not_save(client, student, enhanced):
    """在首个要点后关闭事件迭代器，推理锁应释放且不提交残缺问答。"""
    from backend.qa import ask_events
    from backend.db import connect
    service = client.app.state.knowledge
    body = enhanced["body"]
    stream = ask_events(service, dict(id="test-cancel"), body["course_id"], body["question"], evidence_mode="enhanced")
    for event, _ in stream:
        if event == "delta":
            break
    assert event == "delta"
    stream.close()
    assert not service.models.inference_lock.locked()
    with connect() as db:
        assert db.execute("SELECT count(*) FROM questions WHERE course_id=?", (body["course_id"],)).fetchone()[0] == 0
    assert client.post("/api/questions", headers=student, json=body).status_code == 200


def test_turn_off_enhanced_keeps_snapshot(client, student, enhanced, monkeypatch):
    """关闭增强入口后旧引用可读，普通问答仍按原契约生成。"""
    body = enhanced["body"]
    saved = client.post("/api/questions", headers=student, json=body).json()
    monkeypatch.setattr(settings, "enable_evidence_study", False)
    assert client.post("/api/questions", headers=student, json=body).status_code == 422
    readback = client.get("/api/questions/"+saved["id"], headers=student).json()
    assert saved["answer_details"] == readback["answer_details"]
    result = client.post("/api/questions", headers=student, json=dict(body,evidence_mode="legacy")).json()
    assert not result["refused"] and result["config"]["answer_contract"]=="supported-claims-v1"
