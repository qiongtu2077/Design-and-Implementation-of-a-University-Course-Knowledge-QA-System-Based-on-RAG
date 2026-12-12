"""隔离业务库与向量库的接口测试夹具。"""
import pytest
from fastapi.testclient import TestClient
from backend.config import Settings, settings
from backend.main import app
from backend.models import GeneratedAnswer, ModelService


@pytest.fixture(autouse=True)
def default_settings(monkeypatch):
    """每个测试都从代码默认配置开始，不受开发者本地 .env 或 RAGQA_ 环境变量影响。"""
    for name, field in Settings.model_fields.items():
        monkeypatch.setattr(settings, name, field.default)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """使用临时数据库与明确的测试模型替身，不依赖网络服务。"""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(ModelService, "embed", lambda self, texts: [[1.0] + [0.0] * (settings.vector_size - 1) for text in texts])
    monkeypatch.setattr(ModelService, "generate", lambda self, question, evidence, direct=False, model=None: (GeneratedAnswer(answer=f"{evidence[0]['text']} [1]", citations=[1], status="answered"), 20, [{"role": "user", "content": question}]))
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def teacher(client):
    """登录初始化教师，返回认证请求头。"""
    result = client.post("/api/auth/login", json={"username": "teacher", "password": "teacher123"})
    return {"Authorization": "Bearer " + result.json()["token"]}


@pytest.fixture
def student(client):
    """登录初始化学生，返回认证请求头。"""
    result = client.post("/api/auth/login", json={"username": "student", "password": "student123"})
    return {"Authorization": "Bearer " + result.json()["token"]}
