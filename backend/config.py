"""项目配置与固定路径。"""
from pathlib import Path
import threading
from typing import Literal
from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent
VERSION = "2.0.0"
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
    # 向量/融合模式拒答门槛：在真实课程语料开发集（26 题）上按可回答题与资料外题的最高相似度分界标定
    min_similarity: float = 0.54
    # 实验入口默认关闭，表格恢复只作用于新建索引。
    enable_evidence_study: bool = False
    table_index: bool = False
    evidence_plan_path: Path | None = None
    # -------------------- v2.0.0 上传、解析与 OCR -------------------- #
    max_upload_mb: int = Field(default=500, ge=1, validation_alias=AliasChoices("RAGQA_MAX_UPLOAD_MB", "MAX_UPLOAD_MB"))
    ocr_enabled: bool = True
    ocr_min_chars: int = 30
    ocr_min_confidence: float = 0.6
    ocr_dpi: int = 200
    ocr_threads: int = 4
    # -------------------- 多轮对话、检索增强与练习 -------------------- #
    history_turns: int = 3
    bm25_min_coverage: float = 0.5
    enable_rerank: bool = False
    rerank_model_dir: Path = ROOT / "data" / "models" / "bge-reranker-base"
    rerank_candidates: int = 20
    # 重排序推理线程数：混合架构 CPU 上用满全部物理核会把能效核拉进来，反而更慢
    rerank_threads: int = Field(default=8, ge=1)
    quiz_batch_size: int = 3
    quiz_multi_partial: float = 0.5

    @field_validator("data_dir", "rerank_model_dir")
    @classmethod
    def project_relative(cls, value):
        """相对路径一律相对仓库根目录解析，避免依赖启动时的工作目录。"""
        return value if value.is_absolute() else ROOT / value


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
