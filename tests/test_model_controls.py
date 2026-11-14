"""验证模型切换、驻留时间、释放范围和生成记录的一致性。"""
import json
import httpx
import pytest
from backend.config import Settings, settings
from backend.db import connect
from backend.models import ModelService
from tests.test_workflow import create_course, upload

REAL_GENERATE = ModelService.generate


@pytest.fixture
def model_runtime(client, tmp_path, monkeypatch):
    """为模型控制提供隔离配置与符合 Ollama 契约的 HTTP 替身。"""
    monkeypatch.setattr(settings, "chat_model", settings.chat_model)
    monkeypatch.setattr(settings, "keep_alive", "30s")
    path = tmp_path / ".env"
    path.write_text("# 保留原有配置\nRAGQA_OLLAMA_URL=http://127.0.0.1:11434\n", encoding="utf-8")
    monkeypatch.setitem(settings.model_config, "env_file", path)
    names = list(dict.fromkeys([settings.chat_model, "qwen2.5:3b", "deepseek-r1:7b", "bge-m3:latest", "other-app:latest"]))
    loaded = {name: dict(name=name, size=1000, size_vram=1000, expires_at="2026-11-15T00:00:30+08:00")
              for name in (settings.chat_model, "bge-m3:latest", "other-app:latest")}
    state = dict(requests=[], loaded=loaded, path=path, switch_to=None)

    def respond(request):
        """记录模型选择和驻留参数，并模拟空请求卸载模型。"""
        body = json.loads(request.content) if request.content else {}
        state["requests"].append((request.url.path, body))
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [dict(name=name, digest=name + "-digest") for name in names]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["embedding"] if body["model"] == "bge-m3:latest" else ["completion"]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": list(loaded.values())})
        if request.url.path == "/api/generate":
            assert body["keep_alive"] == 0 and "prompt" not in body
            del loaded[body["model"]]
            return httpx.Response(200, json={"done": True})
        if request.url.path == "/api/chat":
            if state["switch_to"]:
                settings.chat_model = state["switch_to"]
            content = '{"answer":"TCP提供可靠字节流。"}' if "answer" in body["format"]["properties"] else '{"claims":[{"citations":[1],"text":"TCP提供可靠字节流。"}]}'
            return httpx.Response(200, json={"message": {"content": content}, "eval_count": 10, "prompt_eval_count": 20})
        raise AssertionError(f"未定义的测试模型接口：{request.url.path}")

    models = client.app.state.knowledge.models
    models.client.close()
    models.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    monkeypatch.setattr(ModelService, "generate", REAL_GENERATE)
    return state


def test_model_settings_persist_and_new_questions_use_selected_model(client, teacher, student, model_runtime):
    """只允许教师选取生成模型，配置可重载且新问答实际使用所选模型。"""
    status = client.get("/api/system", headers=teacher).json()
    assert "deepseek-r1:7b" in status["chat_models"]
    assert "bge-m3:latest" not in status["chat_models"]
    payload = dict(chat_model="deepseek-r1:7b", keep_alive="30s")
    assert client.patch("/api/system/model", json=payload).status_code == 401
    assert client.patch("/api/system/model", headers=student, json=payload).status_code == 403
    for invalid in [dict(chat_model="missing:latest", keep_alive="30s"), dict(chat_model="bge-m3:latest", keep_alive="30s"), dict(chat_model="deepseek-r1:7b", keep_alive="invalid")]:
        assert client.patch("/api/system/model", headers=teacher, json=invalid).status_code == 422
    assert not model_runtime["path"].read_text(encoding="utf-8").count("RAGQA_CHAT_MODEL")
    for name, keep_alive in [("qwen2.5:3b", "1m"), ("deepseek-r1:7b", "30s")]:
        response = client.patch("/api/system/model", headers=teacher, json=dict(chat_model=name, keep_alive=keep_alive))
        assert response.status_code == 200, response.text
        assert response.json()["chat_model"] == name and response.json()["keep_alive"] == keep_alive
    saved = model_runtime["path"].read_text(encoding="utf-8")
    assert saved.startswith("# 保留原有配置\n") and saved.count("RAGQA_CHAT_MODEL=") == 1
    restored = Settings(_env_file=model_runtime["path"])
    assert restored.chat_model == "deepseek-r1:7b" and restored.keep_alive == "30s"
    course = create_course(client, teacher)
    upload(client, teacher, course, "# TCP\nTCP提供可靠字节流，使用序号、确认与重传机制。")
    answer = client.post("/api/questions", headers=student, json=dict(course_id=course, question="TCP是什么服务")).json()
    request = next(body for path, body in model_runtime["requests"] if path == "/api/chat")
    assert request["model"] == "deepseek-r1:7b" and request["keep_alive"] == "30s"
    assert answer["config"]["chat_model"] == "deepseek-r1:7b" and not answer["refused"]


def test_release_keeps_course_data_and_other_app_models(client, teacher, student, model_runtime):
    """释放本系统模型，不影响其他应用模型、资料与持久化缓存。"""
    models = client.app.state.knowledge.models
    course = create_course(client, teacher)
    upload(client, teacher, course, "# TCP\nTCP提供可靠字节流，使用序号和确认机制。")
    with connect() as db:
        db.execute("INSERT INTO embedding_cache VALUES(?,?,?,?)", ("retained", "digest", b"cached-vector", "2026-11-14"))
    expected = set(model_runtime["loaded"]) - {"other-app:latest"}
    assert client.post("/api/system/release", headers=student).status_code == 403
    with models.inference_lock:
        busy = client.post("/api/system/release", headers=teacher)
        assert busy.status_code == 422 and "正在处理请求" in busy.json()["detail"]
    assert set(model_runtime["loaded"]) == expected | {"other-app:latest"}
    response = client.post("/api/system/release", headers=teacher)
    assert response.status_code == 200, response.text
    assert set(response.json()["released"]) == expected
    assert set(model_runtime["loaded"]) == {"other-app:latest"}
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM documents WHERE course_id=?", (course,)).fetchone()[0] == 1
        assert db.execute("SELECT vector FROM embedding_cache WHERE cache_key='retained'").fetchone()[0] == b"cached-vector"


def test_switch_during_generation_keeps_question_and_experiment_snapshots(client, teacher, model_runtime):
    """全局默认值在推理途中变更时，已开始的问答与实验仍固定原模型。"""
    original = settings.chat_model
    model_runtime["switch_to"] = "qwen2.5:3b" if original != "qwen2.5:3b" else "deepseek-r1:7b"
    course = create_course(client, teacher)
    upload(client, teacher, course, "# TCP\nTCP提供可靠字节流，使用序号、确认与重传机制。")
    answer = client.post("/api/questions", headers=teacher, json=dict(course_id=course, question="TCP是什么服务")).json()
    assert settings.chat_model == model_runtime["switch_to"]
    assert answer["config"]["chat_model"] == original
    settings.chat_model = original
    model_runtime["requests"].clear()
    dataset = dict(name="模型固定测试", provenance="自动化测试", samples=[dict(id="A", question="TCP是什么服务", split="test", category="概念", answerable=True, reference_answer="可靠字节流", references=[dict(document_name="讲义.md", page=1, quote="TCP提供可靠字节流")])])
    response = client.post("/api/experiments", headers=teacher, json=dict(course_id=course, dataset=dataset, generate_answers=True))
    assert response.status_code == 202, response.text
    experiment = client.get(f"/api/experiments?course_id={course}", headers=teacher).json()[0]
    assert experiment["status"] == "completed", experiment["error"]
    assert experiment["result"]["config"]["chat_model"] == original
    assert len(experiment["result"]["groups"]) == 4
    calls = [body for path, body in model_runtime["requests"] if path == "/api/chat"]
    assert len(calls) >= 2 and all(body["model"] == original for body in calls)
    assert "claims" in calls[0]["format"]["properties"] and "answer" in calls[-1]["format"]["properties"]
