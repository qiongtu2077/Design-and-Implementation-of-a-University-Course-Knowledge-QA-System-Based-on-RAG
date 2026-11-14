"""项目配置与固定路径。"""
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """从项目 .env 与 RAGQA_ 环境变量读取运行配置。"""
    model_config = SettingsConfigDict(env_prefix="RAGQA_", env_file=ROOT / ".env", extra="ignore")
    data_dir: Path = ROOT / "data"
    ollama_url: str = "http://127.0.0.1:11434"
    chat_model: str = "qwen2.5:3b"
    embed_model: str = "bge-m3"
    vector_size: int = 1024
    chunk_size: int = 600
    chunk_overlap: int = 100
    context_budget: int = 3000
    min_similarity: float = 0.45


settings = Settings()
