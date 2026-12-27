"""资料上传（流式落盘）、版本、分块预览、原文页与检索诊断。"""
import hashlib
import json
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from ..auth import current_user, owned_course, teacher
from ..config import settings
from ..db import connect, now, uid
from ..parsing import NO_SOFFICE, SUPPORTED, find_soffice
from ..schemas import RetrieveDebugInput
from ..study import request_stage
from . import knowledge

router = APIRouter(prefix="/api", tags=["课程资料"])
CHUNK = 1024 * 1024
VERSION_FIELDS = "v.id version_id,v.version,v.filename,v.status,v.error,v.pages,v.chunks,v.processing_ms,v.created_at updated_at,v.progress_stage,v.progress_current,v.progress_total,v.warnings,v.details"


def too_large():
    """统一的超限提示。"""
    return f"文件大小超过 {settings.max_upload_mb} MB 上限，请压缩或拆分后上传"


def stored_path(path):
    """版本文件路径：新记录相对 data_dir 保存，兼容 v1 的绝对路径。"""
    return settings.data_dir / Path(path)


def with_json(row):
    """把版本告警与处理明细从 JSON 文本还原。"""
    result = dict(row)
    result["warnings"] = json.loads(result.get("warnings") or "[]")
    result["details"] = json.loads(result.get("details") or "{}")
    return result


def upload_target(db, course_id, filename, document_id):
    """确定新资料或新版本的目标，返回 (资料 ID, 版本号, 是否新资料)。"""
    ensure_writable(db, course_id)
    if document_id:
        document = db.execute("SELECT * FROM documents WHERE id=? AND course_id=?", (document_id, course_id)).fetchone()
        if not document:
            raise HTTPException(404, "资料不存在")
        if db.execute("SELECT 1 FROM versions WHERE document_id=? AND status IN ('queued','processing')", (document_id,)).fetchone():
            raise HTTPException(409, "该资料仍在处理中")
        return document_id, db.execute("SELECT MAX(version)+1 FROM versions WHERE document_id=?", (document_id,)).fetchone()[0], False
    if db.execute("SELECT 1 FROM documents WHERE course_id=? AND name=?", (course_id, filename)).fetchone():
        raise HTTPException(409, "同名资料已存在，请使用更新版本")
    return uid(), 1, True


def ensure_writable(db, course_id):
    """保护已冻结的实验语料，上传落盘前和登记时都检查。"""
    if db.execute("SELECT 1 FROM experiments WHERE course_id=? AND status='running'", (course_id,)).fetchone():
        raise HTTPException(409, "课程实验进行中，请等待完成后再修改资料")


@router.get("/courses/{course_id}/documents")
def documents(course_id: str, user=Depends(current_user)):
    """返回每份资料最新处理状态、进度、告警与当前可检索版本。"""
    with connect() as db:
        rows = db.execute(f"""SELECT d.*,{VERSION_FIELDS} FROM documents d JOIN versions v ON v.document_id=d.id
            WHERE d.course_id=? AND v.version=(SELECT MAX(v2.version) FROM versions v2 WHERE v2.document_id=d.id) ORDER BY d.created_at DESC""", (course_id,)).fetchall()
    return [with_json(row) for row in rows]


@router.post("/courses/{course_id}/documents", status_code=202)
def upload_document(course_id: str, background: BackgroundTasks, file: UploadFile = File(...), document_id: str | None = None, user=Depends(teacher), service=Depends(knowledge)):
    """按 1 MB 分块流式落盘并计算 SHA256，超限立即中断删除；保存后排队解析与双策略索引。"""
    owned_course(course_id, user)
    filename = Path(file.filename or "").name
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED:
        raise HTTPException(422, "支持 PDF、PPTX、PPT、DOCX、Markdown 与 TXT 资料")
    if suffix == ".ppt" and not find_soffice():
        raise HTTPException(422, NO_SOFFICE)
    with connect() as db:
        upload_target(db, course_id, filename, document_id)
    version_id = uid()
    relative = Path("uploads") / f"{version_id}{suffix}"
    path, limit, digest, size = settings.data_dir / relative, settings.max_upload_mb * CHUNK, hashlib.sha256(), 0
    try:
        with path.open("wb") as target:
            while chunk := file.file.read(CHUNK):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, too_large())
                digest.update(chunk)
                target.write(chunk)
        if not size:
            raise HTTPException(422, "请选择非空的资料文件")
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            document_id, version, new = upload_target(db, course_id, filename, document_id)
            if new:
                db.execute("INSERT INTO documents(id,course_id,name,current_version,created_at) VALUES(?,?,?,?,?)", (document_id, course_id, filename, 0, now()))
            db.execute("INSERT INTO versions(id,document_id,version,filename,path,sha256,status,embedding_model,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                       (version_id, document_id, version, filename, relative.as_posix(), digest.hexdigest(), "queued", settings.embed_model, now()))
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    background.add_task(service.process, version_id)
    return dict(id=document_id, version_id=version_id, version=version, status="queued", size=size)


@router.get("/documents/{document_id}/versions")
def document_versions(document_id: str, user=Depends(current_user)):
    """读取资料版本、处理记录、告警与索引配置。"""
    with connect() as db:
        rows = db.execute("""SELECT id,version,filename,status,error,pages,chunks,sha256,embedding_model,processing_ms,created_at,progress_stage,progress_current,progress_total,warnings,details
            FROM versions WHERE document_id=? ORDER BY version DESC""", (document_id,)).fetchall()
    return [with_json(row) for row in rows]


@router.post("/versions/{version_id}/retry", status_code=202)
def retry_document(version_id: str, background: BackgroundTasks, user=Depends(teacher), service=Depends(knowledge)):
    """重试最新的失败版本，成功前保留旧版索引。"""
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("SELECT v.*,d.course_id FROM versions v JOIN documents d ON d.id=v.document_id WHERE v.id=?", (version_id,)).fetchone()
        if not version:
            raise HTTPException(404, "资料版本不存在")
        owned_course(version["course_id"], user)
        ensure_writable(db, version["course_id"])
        latest = db.execute("SELECT MAX(version) FROM versions WHERE document_id=?", (version["document_id"],)).fetchone()[0]
        if version["status"] != "failed" or version["version"] != latest:
            raise HTTPException(409, "仅可重试最新的失败版本")
        db.execute("UPDATE versions SET status='queued',error=NULL,embedding_model=?,progress_stage='',progress_current=0,progress_total=0 WHERE id=?", (settings.embed_model, version_id))
    background.add_task(service.process, version_id)
    return {"status": "queued"}


@router.delete("/documents/{document_id}")
def delete_document(document_id: str, user=Depends(teacher), service=Depends(knowledge)):
    """删除资料、原文件与所有版本向量，保留历史问答证据快照。"""
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        document = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if not document:
            raise HTTPException(404, "资料不存在")
        owned_course(document["course_id"], user)
        versions = db.execute("SELECT id,path,status FROM versions WHERE document_id=?", (document_id,)).fetchall()
        if any(version["status"] in {"queued", "processing"} for version in versions):
            raise HTTPException(409, "资料仍在处理中，完成后可删除")
        if db.execute("SELECT 1 FROM experiments WHERE course_id=? AND status='running'", (document["course_id"],)).fetchone():
            raise HTTPException(409, "课程实验进行中，完成后可删除资料")
        db.execute("DELETE FROM documents WHERE id=?", (document_id,))
    # 先撤销发布，向量清理不能与长写锁互相等待。
    service.delete_vectors([version["id"] for version in versions])
    for version in versions:
        stored_path(version["path"]).unlink(missing_ok=True)
    return {"ok": True}


@router.get("/versions/{version_id}/chunks")
def version_chunks(version_id: str, strategy: str = "structure", user=Depends(teacher)):
    """分块预览：按切分顺序返回该版本某一策略的全部片段（仅课程教师）。"""
    if strategy not in ("fixed", "structure"):
        raise HTTPException(422, "strategy 只能为 fixed 或 structure")
    with connect() as db:
        version = db.execute("SELECT v.id,v.version,v.status,v.filename,d.course_id,d.name document_name FROM versions v JOIN documents d ON d.id=v.document_id WHERE v.id=?", (version_id,)).fetchone()
        if not version:
            raise HTTPException(404, "资料版本不存在")
        owned_course(version["course_id"], user)
        rows = db.execute("SELECT id,heading,page_start,page_end,text,source_spans FROM chunks WHERE version_id=? AND strategy=? ORDER BY rowid", (version_id, strategy)).fetchall()
    chunks = [dict(row, seq=index, char_len=len(row["text"]), source_spans=json.loads(row["source_spans"])) for index, row in enumerate(rows, 1)]
    lengths = [chunk["char_len"] for chunk in chunks]
    return dict(version_id=version_id, version=version["version"], document_name=version["document_name"], strategy=strategy, count=len(chunks),
                cross_page=sum(1 for chunk in chunks if chunk["page_end"] > chunk["page_start"]), with_heading=sum(1 for chunk in chunks if chunk["heading"]),
                mean_length=round(sum(lengths) / len(lengths), 1) if lengths else 0, chunks=chunks)


@router.get("/sources/{version_id}/{page}")
def source_page(version_id: str, page: int, user=Depends(current_user)):
    """按实际资料版本读取完整原文页，附总页数与前后页码用于翻页。"""
    with connect() as db:
        source = db.execute("""SELECT p.*,d.name document_name,v.version,v.filename,v.pages total_pages FROM pages p JOIN versions v ON v.id=p.version_id
            JOIN documents d ON d.id=v.document_id WHERE p.version_id=? AND p.number=?""", (version_id, page)).fetchone()
        if source:
            around = db.execute("""SELECT (SELECT MAX(number) FROM pages WHERE version_id=:v AND number<:p) prev_page,(SELECT MIN(number) FROM pages WHERE version_id=:v AND number>:p) next_page,
                (SELECT MIN(number) FROM pages WHERE version_id=:v) first_page,(SELECT MAX(number) FROM pages WHERE version_id=:v) last_page""", dict(v=version_id, p=page)).fetchone()
    if not source:
        raise HTTPException(404, "原文已删除或该页不存在；历史答案保留当时的证据片段")
    return dict(source, ocr=bool(source["ocr"]), **dict(around))


@router.get("/versions/{version_id}/download")
def download_document(version_id: str, user=Depends(current_user)):
    """下载对应版本的原始课程资料。"""
    with connect() as db:
        version = db.execute("SELECT path,filename FROM versions WHERE id=?", (version_id,)).fetchone()
    if not version or not stored_path(version["path"]).exists():
        raise HTTPException(404, "原资料已删除")
    return FileResponse(stored_path(version["path"]), filename=version["filename"])


@router.post("/courses/{course_id}/retrieve-debug")
def retrieve_debug(course_id: str, body: RetrieveDebugInput, user=Depends(teacher), service=Depends(knowledge)):
    """检索诊断：同一问题 BM25 / 向量 / RRF 三路前 N 名的分数明细，不调用生成模型。"""
    owned_course(course_id, user)
    request_stage(body.evidence_mode, body.strategy, "hybrid")
    return service.debug_rankings(course_id, body.question, body.strategy, body.top_k, enhanced=body.evidence_mode == "enhanced")
