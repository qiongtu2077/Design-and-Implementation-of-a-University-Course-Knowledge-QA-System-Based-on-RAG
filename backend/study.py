"""冻结证据实验的方案、课程版本与启用条件。"""
import hashlib
import json
from dataclasses import dataclass
from .config import ROOT, settings

# 六组仅改变当前步骤，顺序同时用于执行、展示和导出。
STAGES = {
    "structure_hybrid": "结构分块 + 融合检索",
    "dedup": "去重补位",
    "complement": "互补选取",
    "units": "完整单元",
    "aspects": "分项生成",
    "sentences": "原句引用",
}
SELECTORS = tuple(STAGES)[:3]
ENHANCED = tuple(STAGES)[1:]


def signature(data):
    """计算稳定的结构化摘要，用于验证同一输入。"""
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def config_signature():
    """固化影响检索结果、证据预算及推理的运行参数。"""
    return {name: getattr(settings, name) for name in (
        "embed_model", "chat_model", "vector_size", "chunk_size", "chunk_overlap", "context_budget",
        "min_similarity", "bm25_min_coverage", "history_turns", "table_index")}


def selected_stage(*, corpus=None):
    """只允许白名单阶段，加载封存文件时同时核对配置和语料。"""
    if not settings.enable_evidence_study:
        raise ValueError("本地服务未开启增强问答")
    if not settings.evidence_plan_path:
        return "sentences"
    path = ROOT / settings.evidence_plan_path
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        plan = record["plan"]
        if signature(plan) != record["sha256"] or plan["stage"] not in ENHANCED:
            raise ValueError("冻结方案摘要或阶段错误")
        if plan["config"] != config_signature():
            raise ValueError("冻结参数与当前配置不符")
        if corpus is not None and plan["corpus"] != corpus:
            raise ValueError("课程资料与冻结方案不一致")
        return plan["stage"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("无法加载冻结方案，请检查服务端配置") from error


def capabilities():
    """仅公开可用性和支持范围，避免泄露服务端清单路径。"""
    try:
        stage = selected_stage()
    except ValueError as error:
        return dict(enabled=False, error=str(error), stage=None)
    return dict(enabled=True, stage=stage, strategy="structure", mode="hybrid", stages=STAGES,
                frozen=bool(settings.evidence_plan_path), table_index=settings.table_index)


def request_stage(mode, strategy, channel):
    """在流式响应创建前拒绝不支持的策略组合。"""
    if mode == "legacy":
        return "structure_hybrid"
    if (strategy, channel) != ("structure", "hybrid"):
        raise ValueError("增强问答仅支持结构分块与融合检索")
    return selected_stage()


@dataclass(frozen=True)
class ExperimentSnapshot:
    """同一读写事务内确定的资料、模型、分组与数据集范围。"""
    chunks: dict
    versions: list
    groups: tuple
    profile: str
    config: dict
    digest: str

    def header(self):
        """供后台和实验摘要共用，不在列表传输原文及候选。"""
        return dict(profile=self.profile, group_plan=[dict(key=key, label=label, strategy=strategy, mode=mode)
                                                     for key, label, strategy, mode in self.groups],
                    versions=self.versions, corpus_digest=self.digest, parameters=self.config)
