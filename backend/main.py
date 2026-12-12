"""FastAPI 应用装配：生命周期、上传限流中间件、异常处理、业务路由与前端构建产物。"""
import re
from contextlib import asynccontextmanager
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from .bootstrap import bootstrap_demo_class, bootstrap_users
from .config import ROOT, VERSION, settings
from .db import initialize
from .models import ModelService
from .rerank import load_reranker
from .retrieval import KnowledgeService
from .routes import account, classes, courses, documents, experiments, questions, quizzes, system

__all__ = ["app", "bootstrap_users", "bootstrap_demo_class"]
MB = 1024 * 1024
# multipart 边界与表单头的额外字节余量，文件本身的上限在路由中精确校验。
MULTIPART_ALLOWANCE = MB
UPLOAD_LIMITS = [(re.compile(r"^/api/courses/[^/]+/documents/?$"), lambda: settings.max_upload_mb * MB, lambda: f"文件大小超过 {settings.max_upload_mb} MB 上限，请压缩或拆分后上传"),
                 (re.compile(r"^/api/experiments/[^/]+/import-scores/?$"), lambda: 10 * MB, lambda: "评分 CSV 不能超过 10 MB")]


@asynccontextmanager
async def lifespan(app):
    """初始化数据库与演示数据，创建共享推理、索引与可选重排序服务，退出时释放资源。"""
    initialize()
    bootstrap_users()
    bootstrap_demo_class()
    models = ModelService()
    reranker, app.state.rerank_error = load_reranker()
    app.state.knowledge = KnowledgeService(models, reranker=reranker)
    yield
    app.state.knowledge.close()
    models.close()


class UploadLimitMiddleware:
    """上传限流：有 Content-Length 时在读取请求体前直接拒收；否则边接收边计数，超限立即中断，内存与磁盘都不会被超大文件占满。"""

    def __init__(self, app):
        """包装下游 ASGI 应用。"""
        self.app = app

    async def __call__(self, scope, receive, send):
        """仅拦截上传类 POST 请求。"""
        rule = next((rule for rule in UPLOAD_LIMITS if scope["type"] == "http" and scope["method"] == "POST" and rule[0].match(scope["path"])), None)
        if rule is None:
            await self.app(scope, receive, send)
            return
        limit, message = rule[1]() + MULTIPART_ALLOWANCE, rule[2]()
        length = next((value for name, value in scope["headers"] if name == b"content-length"), b"")
        if length.isdigit() and int(length) > limit:
            await JSONResponse({"detail": message}, status_code=413, headers={"Connection": "close"})(scope, receive, send)
            return
        received = 0

        async def counted():
            """累计请求体字节数，超过上限时抛出 413，由 FastAPI 中止表单解析。"""
            nonlocal received
            event = await receive()
            if event["type"] == "http.request":
                received += len(event.get("body", b""))
                if received > limit:
                    raise HTTPException(413, message)
            return event

        await self.app(scope, counted, send)


app = FastAPI(title="知课 · 课程知识问答", version=VERSION, lifespan=lifespan)
app.add_middleware(UploadLimitMiddleware)
for module in (account, courses, documents, questions, classes, quizzes, experiments, system):
    app.include_router(module.router)


@app.exception_handler(httpx.HTTPError)
async def model_error(request, error):
    """向前端明确报告实际模型服务错误。"""
    return JSONResponse(status_code=502, content={"detail": f"模型服务调用失败：{type(error).__name__}: {error}"})


@app.exception_handler(ValueError)
async def input_error(request, error):
    """将资料、标注或模型输出契约错误显示为可读信息。"""
    return JSONResponse(status_code=422, content={"detail": str(error)})


# -------------------- 构建产物服务 -------------------- #
DIST = ROOT / "frontend" / "dist"
if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def frontend():
    """在单个服务端口提供 Vue 生产构建。"""
    if not (DIST / "index.html").exists():
        return {"message": "请在 frontend 运行 npm install 与 npm run build，然后重启服务；开发界面位于 5173 端口", "docs": "/docs"}
    return FileResponse(DIST / "index.html")
