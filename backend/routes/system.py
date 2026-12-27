"""服务状态、模型切换与显存释放。"""
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from ..auth import current_user, teacher
from ..config import VERSION, save_model_settings, settings
from ..parsing import find_soffice
from ..schemas import ModelSettingsInput
from ..study import capabilities
from . import knowledge

router = APIRouter(prefix="/api", tags=["系统"])


@router.get("/health")
def health():
    """提供启动脚本与部署探针的轻量存活状态。"""
    return {"status": "ok", "version": VERSION}


def status_payload(request, service):
    """汇总模型服务、检索配置、解析能力与重排序器状态。"""
    try:
        installed = service.models.status()
        chat_models = service.models.chat_models(installed)
        running = service.models.running()
        names = [item["name"] for item in installed]
        ready = all(name in names or name + ":latest" in names for name in (settings.chat_model, settings.embed_model))
        error = "" if ready else "所需模型未安装，请运行 scripts/Setup.ps1"
    except httpx.HTTPError as exception:
        ready, names, chat_models, running, error = False, [], [], [], f"Ollama 服务不可用：{exception}"
    reranker = service.reranker
    return dict(ready=ready, error=error, version=VERSION, installed=names, running=running, evidence_study=capabilities(),
                gpu_active=bool(running) and all(item["gpu_percent"] == 100 for item in running),
                chat_model=settings.chat_model, embedding_model=settings.embed_model, vector_database="Qdrant Local", business_database="SQLite",
                chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap, context_budget=settings.context_budget, min_similarity=settings.min_similarity,
                bm25_min_coverage=settings.bm25_min_coverage, history_turns=settings.history_turns, chat_models=chat_models, keep_alive=settings.keep_alive,
                max_upload_mb=settings.max_upload_mb, ocr_enabled=settings.ocr_enabled, libreoffice=bool(find_soffice()),
                rerank=dict(enabled=settings.enable_rerank, loaded=reranker is not None, model=getattr(reranker, "name", None), candidates=settings.rerank_candidates,
                            error=getattr(request.app.state, "rerank_error", "")))


@router.get("/system")
def system_status(request: Request, user=Depends(current_user), service=Depends(knowledge)):
    """显示真实模型服务、配置及模型安装状态。"""
    return status_payload(request, service)


@router.patch("/system/model")
def update_model_settings(request: Request, body: ModelSettingsInput, user=Depends(teacher), service=Depends(knowledge)):
    """切换已安装的回答模型和驻留时间，写入本地配置并立即生效。"""
    names = service.models.chat_models(service.models.status())
    if body.chat_model not in names:
        raise HTTPException(422, "请选择 Ollama 中已安装且支持回答生成的模型")
    save_model_settings(body.chat_model, body.keep_alive)
    return status_payload(request, service)


@router.post("/system/release")
def release_models(request: Request, user=Depends(teacher), service=Depends(knowledge)):
    """立即卸载本系统的驻留模型，保留资料、索引与嵌入缓存。"""
    released = service.models.release()
    return dict(released=released, system=status_payload(request, service))
