"""FastAPI 应用与课程问答业务接口。"""
import csv
import hashlib
import io
import json
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from .auth import current_user, teacher, owned_course, hash_password, verify_password
from .config import ROOT, settings, save_model_settings
from .db import connect, dumps, initialize, now, uid
from .evaluation import demo_dataset, run_experiment, validate_dataset
from .models import ModelService
from .qa import answer_question
from .retrieval import KnowledgeService
from .schemas import CourseInput, ExperimentInput, FeedbackInput, Login, ModelSettingsInput, QuestionInput, Registration, ReviewInput


@asynccontextmanager
async def lifespan(app):
    """创建共享推理与索引服务，并在退出时释放资源。"""
    initialize()
    bootstrap_users()
    models = ModelService()
    app.state.knowledge = KnowledgeService(models)
    yield
    app.state.knowledge.close()
    models.close()


app = FastAPI(title="知课 · 课程知识问答", version="1.0.0", lifespan=lifespan)


def bootstrap_users():
    """首次启动创建本地演示教师与学生账号。"""
    with connect() as db:
        for username, name, role, password in [("teacher", "陈老师", "teacher", "teacher123"), ("student", "同学", "student", "student123")]:
            if not db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone():
                db.execute("INSERT INTO users VALUES(?,?,?,?,?)", (uid(), username, name, hash_password(password), role))


def knowledge(request: Request):
    """向请求提供当前应用的共享知识服务。"""
    return request.app.state.knowledge


@app.exception_handler(httpx.HTTPError)
async def model_error(request, error):
    """向前端明确报告实际模型服务错误。"""
    return JSONResponse(status_code=502, content={"detail": f"模型服务调用失败：{type(error).__name__}: {error}"})


@app.exception_handler(ValueError)
async def input_error(request, error):
    """将资料、标注或模型输出契约错误显示为可读信息。"""
    return JSONResponse(status_code=422, content={"detail": str(error)})


# -------------------- 登录与用户 -------------------- #
@app.post("/api/auth/login")
def login(body: Login):
    """验证密码并创建七天有效的随机会话。"""
    with connect() as db:
        user = db.execute("SELECT * FROM users WHERE username=?", (body.username,)).fetchone()
        if not user or not verify_password(body.password, user["password"]):
            raise HTTPException(401, "用户名或密码错误")
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions VALUES(?,?,?)", (token, user["id"], time.time() + 7 * 86400))
    return dict(token=token, user={key: user[key] for key in ("id", "username", "name", "role")})


@app.post("/api/auth/register", status_code=201)
def register(body: Registration):
    """注册学生账号，教师角色由系统初始化提供。"""
    try:
        with connect() as db:
            db.execute("INSERT INTO users VALUES(?,?,?,?,?)", (uid(), body.username, body.name, hash_password(body.password), "student"))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "用户名已存在")
    return login(Login(username=body.username, password=body.password))


@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    """读取当前登录身份。"""
    return user


@app.post("/api/auth/logout")
def logout(request: Request, user=Depends(current_user)):
    """立即撤销本次登录会话。"""
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE token=?", (request.headers["authorization"].split()[1],))
    return {"ok": True}


# -------------------- 课程与资料 -------------------- #
@app.get("/api/courses")
def courses(user=Depends(current_user)):
    """返回开放课程及已发布资料的统计。"""
    with connect() as db:
        rows = db.execute("""SELECT c.*,u.name teacher_name,
            (SELECT COUNT(*) FROM documents d WHERE d.course_id=c.id AND d.current_version>0) document_count,
            (SELECT COALESCE(SUM(v.chunks),0) FROM versions v JOIN documents d ON v.document_id=d.id WHERE d.course_id=c.id AND d.current_version=v.version AND v.status='ready') chunk_count
            FROM courses c JOIN users u ON u.id=c.teacher_id ORDER BY c.created_at""").fetchall()
    return [dict(row) for row in rows]


@app.post("/api/courses", status_code=201)
def create_course(body: CourseInput, user=Depends(teacher)):
    """为当前教师创建课程。"""
    course = dict(id=uid(), **body.model_dump(), teacher_id=user["id"], created_at=now())
    try:
        with connect() as db:
            db.execute("INSERT INTO courses VALUES(?,?,?,?,?,?)", tuple(course[key] for key in ("id", "name", "code", "description", "teacher_id", "created_at")))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "课程代码已存在")
    return course


@app.get("/api/courses/{course_id}/documents")
def documents(course_id: str, user=Depends(current_user)):
    """返回每份资料最新处理状态与当前可检索版本。"""
    with connect() as db:
        rows = db.execute("""SELECT d.*,v.id version_id,v.version,v.filename,v.status,v.error,v.pages,v.chunks,v.processing_ms,v.created_at updated_at
            FROM documents d JOIN versions v ON v.document_id=d.id
            WHERE d.course_id=? AND v.version=(SELECT MAX(v2.version) FROM versions v2 WHERE v2.document_id=d.id) ORDER BY d.created_at DESC""", (course_id,)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/courses/{course_id}/documents", status_code=202)
async def upload_document(course_id: str, background: BackgroundTasks, file: UploadFile = File(...), document_id: str | None = None, user=Depends(teacher), service=Depends(knowledge)):
    """保存新资料或新版本，并排队执行解析与两类索引构建。"""
    owned_course(course_id, user)
    filename = Path(file.filename).name
    suffix = Path(filename).suffix.lower()
    if suffix not in {".pdf", ".pptx", ".txt", ".md"}:
        raise HTTPException(422, "支持 PDF、PPTX、Markdown、UTF-8 TXT；旧版 PPT 请另存为 PPTX")
    content = await file.read(25 * 1024 * 1024 + 1)
    if not content or len(content) > 25 * 1024 * 1024:
        raise HTTPException(422, "请选择非空且不超过 25 MB 的资料")
    version_id = uid()
    path = settings.data_dir / "uploads" / f"{version_id}{suffix}"
    with connect() as db:
        if document_id:
            document = db.execute("SELECT * FROM documents WHERE id=? AND course_id=?", (document_id, course_id)).fetchone()
            if not document:
                raise HTTPException(404, "资料不存在")
            if db.execute("SELECT 1 FROM versions WHERE document_id=? AND status IN ('queued','processing')", (document_id,)).fetchone():
                raise HTTPException(409, "该资料仍在处理中")
            version = db.execute("SELECT MAX(version)+1 FROM versions WHERE document_id=?", (document_id,)).fetchone()[0]
        else:
            if db.execute("SELECT 1 FROM documents WHERE course_id=? AND name=?", (course_id, filename)).fetchone():
                raise HTTPException(409, "同名资料已存在，请使用更新版本")
            document_id, version = uid(), 1
            db.execute("INSERT INTO documents VALUES(?,?,?,?,?)", (document_id, course_id, filename, 0, now()))
        path.write_bytes(content)
        db.execute("INSERT INTO versions(id,document_id,version,filename,path,sha256,status,embedding_model,created_at) VALUES(?,?,?,?,?,?,?,?,?)", (version_id, document_id, version, filename, str(path), hashlib.sha256(content).hexdigest(), "queued", settings.embed_model, now()))
    background.add_task(service.process, version_id)
    return dict(id=document_id, version_id=version_id, version=version, status="queued")


@app.get("/api/documents/{document_id}/versions")
def document_versions(document_id: str, user=Depends(current_user)):
    """读取资料版本、处理记录与索引配置。"""
    with connect() as db:
        rows = db.execute("SELECT id,version,filename,status,error,pages,chunks,sha256,embedding_model,processing_ms,created_at FROM versions WHERE document_id=? ORDER BY version DESC", (document_id,)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/versions/{version_id}/retry", status_code=202)
def retry_document(version_id: str, background: BackgroundTasks, user=Depends(teacher), service=Depends(knowledge)):
    """重试最新的失败版本，成功前保留旧版索引。"""
    with connect() as db:
        version = db.execute("SELECT v.*,d.course_id FROM versions v JOIN documents d ON d.id=v.document_id WHERE v.id=?", (version_id,)).fetchone()
        if not version:
            raise HTTPException(404, "资料版本不存在")
        owned_course(version["course_id"], user)
        latest = db.execute("SELECT MAX(version) FROM versions WHERE document_id=?", (version["document_id"],)).fetchone()[0]
        if version["status"] != "failed" or version["version"] != latest:
            raise HTTPException(409, "仅可重试最新的失败版本")
        db.execute("UPDATE versions SET status='queued',error=NULL,embedding_model=? WHERE id=?", (settings.embed_model, version_id))
    background.add_task(service.process, version_id)
    return {"status": "queued"}


@app.delete("/api/documents/{document_id}")
def delete_document(document_id: str, user=Depends(teacher), service=Depends(knowledge)):
    """删除资料、原文件与所有版本向量，保留历史问答证据快照。"""
    with connect() as db:
        document = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if not document:
            raise HTTPException(404, "资料不存在")
        owned_course(document["course_id"], user)
        versions = db.execute("SELECT id,path,status FROM versions WHERE document_id=?", (document_id,)).fetchall()
        if any(version["status"] in {"queued", "processing"} for version in versions):
            raise HTTPException(409, "资料仍在处理中，完成后可删除")
        if db.execute("SELECT 1 FROM experiments WHERE course_id=? AND status='running'", (document["course_id"],)).fetchone():
            raise HTTPException(409, "课程实验进行中，完成后可删除资料")
        service.delete_vectors([version["id"] for version in versions])
        db.execute("DELETE FROM documents WHERE id=?", (document_id,))
    for version in versions:
        Path(version["path"]).unlink(missing_ok=True)
    return {"ok": True}


@app.get("/api/sources/{version_id}/{page}")
def source_page(version_id: str, page: int, user=Depends(current_user)):
    """按实际资料版本读取完整原文页。"""
    with connect() as db:
        source = db.execute("SELECT p.*,d.name document_name,v.version,v.filename FROM pages p JOIN versions v ON v.id=p.version_id JOIN documents d ON d.id=v.document_id WHERE p.version_id=? AND p.number=?", (version_id, page)).fetchone()
    if not source:
        raise HTTPException(404, "原文已删除或该页不存在；历史答案保留当时的证据片段")
    return dict(source)


@app.get("/api/versions/{version_id}/download")
def download_document(version_id: str, user=Depends(current_user)):
    """下载对应版本的原始课程资料。"""
    with connect() as db:
        version = db.execute("SELECT path,filename FROM versions WHERE id=?", (version_id,)).fetchone()
    if not version:
        raise HTTPException(404, "原资料已删除")
    return FileResponse(version["path"], filename=version["filename"])


# -------------------- 问答记录与反馈 -------------------- #
@app.post("/api/questions")
def ask(body: QuestionInput, user=Depends(current_user), service=Depends(knowledge)):
    """在选定课程中检索并生成带有效来源的回答。"""
    with connect() as db:
        if not db.execute("SELECT 1 FROM courses WHERE id=?", (body.course_id,)).fetchone():
            raise HTTPException(404, "课程不存在")
    return answer_question(service, user, body.course_id, body.question, body.strategy, body.mode)


@app.get("/api/questions")
def history(course_id: str, user=Depends(current_user)):
    """按课程列出本人历史问答及已有反馈。"""
    with connect() as db:
        rows = db.execute("SELECT q.id,q.question,q.answer,q.refused,q.retrieval_ms,q.generation_ms,q.created_at,f.rating,f.status feedback_status FROM questions q LEFT JOIN feedback f ON f.question_id=q.id AND f.user_id=q.user_id WHERE q.user_id=? AND q.course_id=? ORDER BY q.created_at DESC LIMIT 200", (user["id"], course_id)).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/questions/{question_id}")
def question_detail(question_id: str, user=Depends(current_user)):
    """返回历史答案及当时版本的检索证据与模型参数。"""
    with connect() as db:
        row = db.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
    if not row:
        raise HTTPException(404, "问答不存在")
    if row["user_id"] != user["id"]:
        owned_course(row["course_id"], user)
    result = dict(row)
    result.update(evidence=json.loads(result["evidence"]), config=json.loads(result["config"]))
    return result


@app.post("/api/questions/{question_id}/feedback")
def submit_feedback(question_id: str, body: FeedbackInput, user=Depends(current_user)):
    """保存本人问答评价，重新评价时回到待审核状态。"""
    with connect() as db:
        if not db.execute("SELECT 1 FROM questions WHERE id=? AND user_id=?", (question_id, user["id"])).fetchone():
            raise HTTPException(404, "只能评价本人的问答")
        db.execute("INSERT INTO feedback VALUES(?,?,?,?,?,'pending','',?) ON CONFLICT(question_id,user_id) DO UPDATE SET rating=excluded.rating,comment=excluded.comment,status='pending',reply='',created_at=excluded.created_at", (uid(), question_id, user["id"], body.rating, body.comment, now()))
    return {"ok": True}


@app.get("/api/feedback")
def feedback(course_id: str, user=Depends(current_user)):
    """教师查看本人课程反馈，学生查看本人反馈处理结果。"""
    where, parameters = ("c.teacher_id=?", (user["id"], course_id)) if user["role"] == "teacher" else ("f.user_id=?", (user["id"], course_id))
    with connect() as db:
        rows = db.execute(f"SELECT f.*,q.question,q.answer,u.name user_name FROM feedback f JOIN questions q ON q.id=f.question_id JOIN courses c ON c.id=q.course_id JOIN users u ON u.id=f.user_id WHERE {where} AND c.id=? ORDER BY f.created_at DESC", parameters).fetchall()
    return [dict(row) for row in rows]


@app.patch("/api/feedback/{feedback_id}")
def review_feedback(feedback_id: str, body: ReviewInput, user=Depends(teacher)):
    """审核反馈并留下处理说明，知识库内容需由教师独立更新。"""
    with connect() as db:
        row = db.execute("SELECT q.course_id FROM feedback f JOIN questions q ON q.id=f.question_id WHERE f.id=?", (feedback_id,)).fetchone()
        if not row:
            raise HTTPException(404, "反馈不存在")
        owned_course(row["course_id"], user)
        db.execute("UPDATE feedback SET status=?,reply=? WHERE id=?", (body.status, body.reply, feedback_id))
    return {"ok": True}


# -------------------- 对比实验与服务状态 -------------------- #
@app.get("/api/dataset/demo")
def get_demo_dataset(user=Depends(current_user)):
    """导出演示标注，供真实课程标注时参考格式。"""
    return demo_dataset().model_dump()


@app.post("/api/experiments", status_code=202)
def create_experiment(body: ExperimentInput, background: BackgroundTasks, user=Depends(teacher), service=Depends(knowledge)):
    """验证全部原文标注后启动后台四组实验。"""
    owned_course(body.course_id, user)
    dataset = body.dataset or demo_dataset()
    validate_dataset(dataset, body.course_id)
    experiment_id = uid()
    with connect() as db:
        if db.execute("SELECT 1 FROM versions v JOIN documents d ON d.id=v.document_id WHERE d.course_id=? AND v.status IN ('queued','processing')", (body.course_id,)).fetchone():
            raise HTTPException(409, "请等待课程资料处理完成后再运行实验")
        db.execute("INSERT INTO experiments(id,course_id,user_id,name,status,created_at) VALUES(?,?,?,?,?,?)", (experiment_id, body.course_id, user["id"], dataset.name, "running", now()))
    background.add_task(run_experiment, service, experiment_id, body.course_id, dataset, body.split, body.generate_answers)
    return {"id": experiment_id, "status": "running"}


@app.get("/api/experiments")
def experiments(course_id: str, user=Depends(teacher)):
    """查看本人课程实验状态与已完成组别摘要。"""
    owned_course(course_id, user)
    with connect() as db:
        rows = db.execute("SELECT * FROM experiments WHERE course_id=? ORDER BY created_at DESC", (course_id,)).fetchall()
    return [dict(row, result=json.loads(row["result"])) for row in rows]


@app.get("/api/experiments/{experiment_id}/export")
def export_experiment(experiment_id: str, format: str = "json", user=Depends(teacher)):
    """导出完整 JSON 或带人工正确性/引用支持评分栏的 CSV。"""
    with connect() as db:
        row = db.execute("SELECT * FROM experiments WHERE id=?", (experiment_id,)).fetchone()
    if not row:
        raise HTTPException(404, "实验不存在")
    owned_course(row["course_id"], user)
    if format == "json":
        return Response(row["result"], media_type="application/json", headers={"Content-Disposition": f'attachment; filename="experiment-{experiment_id}.json"'})
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["group", "sample_id", "split", "category", "question", "answerable", "reference_answer", "rank", "retrieval_ms", "answer", "refused", "human_correctness_0_1_2", "human_citation_support_0_1_2", "human_notes"])
    result = json.loads(row["result"])
    groups = [(group["key"], group["rows"]) for group in result.get("groups", [])]
    if "direct_baseline" in result:
        groups.append(("direct_baseline", result["direct_baseline"]))
    for key, rows in groups:
        for item in rows:
            sample = item["sample"]
            writer.writerow([key, sample["id"], sample["split"], sample["category"], sample["question"], sample["answerable"], sample["reference_answer"], item.get("first_relevant_rank", ""), item.get("retrieval_ms", ""), item.get("answer", ""), item.get("refused", ""), "", "", ""])
    return Response("\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="scores-{experiment_id}.csv"'})


# -------------------- 服务状态与模型控制 -------------------- #
@app.get("/api/health")
def health():
    """提供启动脚本与部署探针的轻量存活状态。"""
    return {"status": "ok", "version": "1.0.0"}


@app.get("/api/system")
def system_status(user=Depends(current_user), service=Depends(knowledge)):
    """显示真实模型服务、配置及模型安装状态。"""
    try:
        installed = service.models.status()
        chat_models = service.models.chat_models(installed)
        running = service.models.running()
        names = [item["name"] for item in installed]
        ready = all(name in names or name + ":latest" in names for name in (settings.chat_model, settings.embed_model))
        error = "" if ready else "所需模型未安装，请运行 scripts/Setup.ps1"
    except httpx.HTTPError as exception:
        ready, names, chat_models, running, error = False, [], [], [], f"Ollama 服务不可用：{exception}"
    return dict(ready=ready, error=error, installed=names, running=running, gpu_active=bool(running) and all(item["gpu_percent"] == 100 for item in running), chat_model=settings.chat_model, embedding_model=settings.embed_model,
                vector_database="Qdrant Local", business_database="SQLite", chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap,
                context_budget=settings.context_budget, min_similarity=settings.min_similarity, chat_models=chat_models, keep_alive=settings.keep_alive)


@app.patch("/api/system/model")
def update_model_settings(body: ModelSettingsInput, user=Depends(teacher), service=Depends(knowledge)):
    """切换已安装的回答模型和驻留时间，写入本地配置并立即生效。"""
    names = service.models.chat_models(service.models.status())
    if body.chat_model not in names:
        raise HTTPException(422, "请选择 Ollama 中已安装且支持回答生成的模型")
    save_model_settings(body.chat_model, body.keep_alive)
    return system_status(user, service)


@app.post("/api/system/release")
def release_models(user=Depends(teacher), service=Depends(knowledge)):
    """立即卸载本系统的驻留模型，保留资料、索引与嵌入缓存。"""
    released = service.models.release()
    return dict(released=released, system=system_status(user, service))


# -------------------- 构建产物服务 -------------------- #
DIST = ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/")
def frontend():
    """在单个服务端口提供 Vue 生产构建。"""
    if not (DIST / "index.html").exists():
        return {"message": "请在 frontend 运行 npm install 与 npm run build，然后重启服务；开发界面位于 5173 端口", "docs": "/docs"}
    return FileResponse(DIST / "index.html")
