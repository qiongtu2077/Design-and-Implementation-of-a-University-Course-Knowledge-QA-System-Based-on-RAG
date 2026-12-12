"""验证重复文本不再触发嵌入模型推理。"""
import httpx
import json
from backend.models import ModelService
from backend.config import settings
from backend.db import initialize


def test_embedding_cache_deduplicates_batch_and_survives_client_restart(tmp_path, monkeypatch):
    """同一模型摘要下，批内重复和跨客户端重复均复用持久缓存。"""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "keep_alive", "30s")
    initialize()
    calls = []

    def respond(request):
        """记录明确的模型请求，返回符合 Ollama 契约的测试响应。"""
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "bge-m3:latest", "digest": "test-model-sha256"}]})
        calls.append(request.content)
        return httpx.Response(200, json={"embeddings": [[0.5, 0.25]]})

    first = ModelService()
    first.client.close()
    first.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    assert first.embed(["相同文本", "相同文本"]) == [[0.5, 0.25], [0.5, 0.25]]
    first.close()
    second = ModelService()
    second.client.close()
    second.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    assert second.embed(["相同文本"]) == [[0.5, 0.25]]
    assert len(calls) == 1
    body = json.loads(calls[0])
    assert body["keep_alive"] == "30s" and body["truncate"] is False
    # 嵌入模型须在一个物理批次内处理整条输入：批次不小于上下文，否则 Ollama 以 413 拒绝长片段。
    assert body["options"]["num_batch"] >= body["options"]["num_ctx"] == 2048
    second.close()


def test_ollama_error_reason_is_kept_in_exception(tmp_path, monkeypatch):
    """Ollama 返回错误时，异常信息带上服务端给出的原因，资料处理失败提示可直接定位。"""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    initialize()

    def respond(request):
        """模拟物理批次不足时 Ollama 的 413 响应。"""
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "bge-m3:latest", "digest": "test-model-sha256"}]})
        return httpx.Response(413, json={"error": "input (416 tokens) is too large to process. increase the physical batch size"})

    service = ModelService()
    service.client.close()
    service.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    try:
        service.embed(["一段较长的课程片段"])
    except httpx.HTTPStatusError as error:
        assert "413" in str(error) and "physical batch size" in str(error)
    else:
        raise AssertionError("应当抛出 HTTPStatusError")
    finally:
        service.close()
