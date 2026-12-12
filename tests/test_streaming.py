"""F1.1 流式问答与多轮对话：SSE 事件顺序、编号校验后才输出要点、追问改写、对话管理与错误事件。"""
import json
import httpx
import pytest
from backend.models import ClaimStream
from backend.qa import UNVERIFIED
from tests.test_workflow import create_course, upload

VALID = '{"claims":[{"citations":[1],"text":"TCP提供面向连接的\\"可靠\\"字节流。"},{"citations":[1],"text":"使用序号\\u3001确认与重传。"}]}'
FORGED = '{"claims":[{"citations":[1],"text":"TCP提供可靠字节流。"},{"citations":[9],"text":"伪造来源的结论"}]}'


def parse_sse(text):
    """把 text/event-stream 响应体解析为 (事件名, 数据) 列表。"""
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


@pytest.fixture
def ollama(client):
    """以 NDJSON 分片流式返回 AnswerPlan，并模拟多轮查询改写接口。"""
    state = dict(answer=VALID, rewrite="TCP和UDP在可靠性方面有什么区别", rewrite_fail=False, down=False, requests=[])

    def respond(request):
        """区分改写（format 含 query）与流式回答请求。"""
        body = json.loads(request.content)
        state["requests"].append(body)
        if state["down"]:
            raise httpx.ConnectError("Ollama 未启动")
        if "query" in body["format"]["properties"]:
            if state["rewrite_fail"]:
                return httpx.Response(500, json={"error": "rewrite failed"})
            return httpx.Response(200, json={"message": {"content": json.dumps({"query": state["rewrite"]}, ensure_ascii=False)}, "eval_count": 5, "prompt_eval_count": 5})
        assert body["stream"] is True
        content = state["answer"]
        lines = [json.dumps({"message": {"content": content[index:index + 5]}, "done": False}) + "\n" for index in range(0, len(content), 5)]
        lines.append(json.dumps({"message": {"content": ""}, "done": True, "eval_count": 30, "prompt_eval_count": 40}) + "\n")
        return httpx.Response(200, content=iter(line.encode() for line in lines))

    models = client.app.state.knowledge.models
    models.client.close()
    models.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    return state


def stream(client, headers, payload):
    """调用流式接口并解析全部事件。"""
    response = client.post("/api/questions/stream", headers=headers, json=payload)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
    return parse_sse(response.text)


def test_claim_stream_releases_text_only_after_valid_citations():
    """逐字符输入时，合法要点在编号闭合后输出（含转义），非法编号要点完全不输出。"""
    parser, texts = ClaimStream([1, 2]), {}
    for char in FORGED.replace("TCP提供可靠字节流。", "带\\n换行与\\u4e2d文"):
        for _, data in parser.feed(char):
            texts[data["claim"]] = texts.get(data["claim"], "") + data["text"]
    assert texts == {0: "带\n换行与中文"}
    assert parser.content.startswith('{"claims"')


def test_stream_events_order_deltas_and_snapshot(client, teacher, student, ollama):
    """首个事件即检索阶段；证据先于生成推送；要点增量拼接与最终答案一致并保存快照。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, "# TCP\nTCP提供面向连接的可靠字节流，使用序号、确认与重传。")
    events = stream(client, student, {"course_id": course, "question": "TCP提供什么服务"})
    names = [name for name, _ in events]
    assert names[:3] == ["status", "evidence", "status"] and names[-2:] == ["status", "done"]
    assert events[0][1] == {"stage": "retrieving"} and events[2][1] == {"stage": "generating"} and events[-2][1] == {"stage": "validating"}
    texts = {}
    for name, data in events:
        if name == "delta":
            texts[data["claim"]] = texts.get(data["claim"], "") + data["text"]
    assert texts == {0: 'TCP提供面向连接的"可靠"字节流。', 1: "使用序号、确认与重传。"}
    done = events[-1][1]
    assert not done["refused"] and done["answer"] == 'TCP提供面向连接的"可靠"字节流。 [1]\n\n使用序号、确认与重传。 [1]'
    assert done["config"]["stream"] is True and done["tokens"] == 70 and done["evidence"][0]["cited"]
    assert client.get(f"/api/questions/{done['id']}", headers=student).json()["answer"] == done["answer"]


def test_forged_citation_is_never_streamed_and_answer_refused(client, teacher, student, ollama):
    """模型引用不存在的证据编号时，该要点文字不会推送，整体按引用校验拒答，并记录门槛已放行、拒答来源为引用无法核验。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, "# TCP\nTCP提供面向连接的可靠字节流，通过序号、确认与超时重传保证数据可靠到达。")
    ollama["answer"] = FORGED
    events = stream(client, student, {"course_id": course, "question": "TCP提供什么服务"})
    assert all("伪造" not in data["text"] for name, data in events if name == "delta")
    assert events[-1][1]["refused"] and events[-1][1]["answer"] == UNVERIFIED
    assert events[-1][1]["config"]["guard"]["passed"] and events[-1][1]["config"]["refusal_reason"] == "unverified"


def test_follow_up_question_is_rewritten_with_history(client, teacher, student, ollama):
    """追问含代词时结合最近对话改写为独立检索问句，轮次递增，对话标题取首问。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, "# TCP\nTCP提供可靠字节流。\n# UDP\nUDP提供无连接的数据报服务，不保证可靠交付。")
    conversation = client.post("/api/conversations", headers=student, json={"course_id": course}).json()
    payload = {"course_id": course, "question": "TCP提供什么服务", "conversation_id": conversation["id"]}
    first = stream(client, student, payload)[-1][1]
    assert first["turn_index"] == 1 and not first["config"]["rewritten"]
    events = stream(client, student, dict(payload, question="它和UDP相比呢？"))
    context = next(data for name, data in events if name == "context")
    assert context == {"query": ollama["rewrite"], "history_turns": 1}
    done = events[-1][1]
    assert done["turn_index"] == 2 and done["retrieval_query"] == ollama["rewrite"] and done["config"]["rewritten"]
    rewrite = next(body for body in ollama["requests"] if "query" in body["format"]["properties"])
    assert "TCP提供什么服务" in rewrite["messages"][1]["content"] and "它和UDP相比呢？" in rewrite["messages"][1]["content"]
    listed = client.get(f"/api/conversations?course_id={course}", headers=student).json()[0]
    assert listed["title"] == "TCP提供什么服务" and listed["turns"] == 2 and listed["last_question"] == "它和UDP相比呢？"
    detail = client.get(f"/api/conversations/{conversation['id']}", headers=student).json()
    assert [item["turn_index"] for item in detail["turns"]] == [1, 2] and detail["turns"][1]["evidence"]


def test_rewrite_failure_falls_back_to_previous_query(client, teacher, student, ollama):
    """改写模型不可用时回退为“上一检索问句 + 本问”，不中断问答。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, "# TCP\nTCP提供面向连接的可靠字节流，通过序号、确认与超时重传保证数据可靠到达。")
    conversation = client.post("/api/conversations", headers=student, json={"course_id": course}).json()
    payload = {"course_id": course, "question": "TCP提供什么服务", "conversation_id": conversation["id"]}
    stream(client, student, payload)
    ollama["rewrite_fail"] = True
    done = stream(client, student, dict(payload, question="那它呢"))[-1][1]
    assert done["retrieval_query"] == "TCP提供什么服务 那它呢" and done["config"]["rewrite_messages"] is None


def test_conversation_privacy_scope_rename_and_delete(client, teacher, student, ollama):
    """他人对话不可见，跨课程对话不可用；删除对话后问答记录仍保留在历史中。"""
    course = create_course(client, teacher, "NET")
    other = create_course(client, teacher, "OS")
    upload(client, teacher, course, "# TCP\nTCP提供面向连接的可靠字节流，通过序号、确认与超时重传保证数据可靠到达。")
    conversation = client.post("/api/conversations", headers=student, json={"course_id": course}).json()
    assert client.get(f"/api/conversations/{conversation['id']}", headers=teacher).status_code == 404
    assert client.post("/api/questions/stream", headers=teacher, json={"course_id": course, "question": "TCP是什么", "conversation_id": conversation["id"]}).status_code == 404
    assert client.post("/api/questions/stream", headers=student, json={"course_id": other, "question": "TCP是什么", "conversation_id": conversation["id"]}).status_code == 422
    answer = client.post("/api/questions", headers=student, json={"course_id": course, "question": "TCP是什么", "conversation_id": conversation["id"]}).json()
    assert answer["conversation_id"] == conversation["id"] and answer["turn_index"] == 1
    assert client.patch(f"/api/conversations/{conversation['id']}", headers=student, json={"title": "传输层复习"}).json()["title"] == "传输层复习"
    assert client.delete(f"/api/conversations/{conversation['id']}", headers=student).status_code == 200
    history = client.get(f"/api/questions?course_id={course}", headers=student).json()
    assert history[0]["id"] == answer["id"] and history[0]["conversation_id"] is None


def test_model_outage_is_reported_as_error_event(client, teacher, student, ollama):
    """模型服务不可用时以 error 事件给出明确原因，而不是中断连接。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, "# TCP\nTCP提供面向连接的可靠字节流，通过序号、确认与超时重传保证数据可靠到达。")
    ollama["down"] = True
    events = stream(client, student, {"course_id": course, "question": "TCP提供什么服务"})
    assert [name for name, _ in events][:2] == ["status", "evidence"]
    assert events[-1][0] == "error" and events[-1][1]["detail"].startswith("模型服务调用失败：ConnectError")
