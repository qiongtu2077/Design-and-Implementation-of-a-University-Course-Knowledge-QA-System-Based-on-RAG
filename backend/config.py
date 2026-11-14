"""项目配置与固定路径。"""
from pathlib import Path
import threading
from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent
KeepAlive = Literal["30s", "1m", "5m", "10m"]
runtime_settings_lock = threading.Lock()


class Settings(BaseSettings):
    """从项目 .env 与 RAGQA_ 环境变量读取运行配置。"""
    model_config = SettingsConfigDict(env_prefix="RAGQA_", env_file=ROOT / ".env", extra="ignore")
    data_dir: Path = ROOT / "data"
    ollama_url: str = "http://127.0.0.1:11434"
    chat_model: str = "qwen2.5:3b"
    embed_model: str = "bge-m3"
    keep_alive: KeepAlive = "30s"
    vector_size: int = 1024
    chunk_size: int = 600
    chunk_overlap: int = 100
    context_budget: int = 3000
    min_similarity: float = 0.45


settings = Settings()


def save_model_settings(chat_model: str, keep_alive: KeepAlive):
    """保存模型与驻留时间到项目 .env，并更新当前进程配置。"""
    with runtime_settings_lock:
        path = Path(settings.model_config["env_file"])
        values = {"RAGQA_CHAT_MODEL": chat_model, "RAGQA_KEEP_ALIVE": keep_alive}
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        # 只替换这两个配置键，保留地址、注释和其他项目配置。
        for index, line in enumerate(lines):
            key = line.partition("=")[0].strip()
            if key in values:
                lines[index] = f"{key}={values.pop(key)}"
        lines.extend(f"{key}={value}" for key, value in values.items())
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        settings.chat_model = chat_model
        settings.keep_alive = keep_alive
