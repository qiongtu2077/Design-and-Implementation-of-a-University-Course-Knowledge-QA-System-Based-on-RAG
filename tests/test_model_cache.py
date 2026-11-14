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
    assert json.loads(calls[0])["keep_alive"] == "30s"
    second.close()
