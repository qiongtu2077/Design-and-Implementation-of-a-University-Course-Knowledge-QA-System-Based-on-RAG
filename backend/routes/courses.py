"""课程列表、创建、编辑、删除与教学概览。"""
import sqlite3
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from ..analytics import course_overview
from ..auth import current_user, owned_course, teacher
from ..config import settings
from ..db import connect, now, uid
from ..schemas import CourseInput, CourseUpdate
from . import knowledge

router = APIRouter(prefix="/api", tags=["课程"])


@router.get("/courses")
def courses(user=Depends(current_user)):
    """返回开放课程、已发布资料统计；学生附带本人所在班级。"""
    with connect() as db:
        rows = [dict(row) for row in db.execute("""SELECT c.*,u.name teacher_name,
            (SELECT COUNT(*) FROM documents d WHERE d.course_id=c.id AND d.current_version>0) document_count,
            (SELECT COALESCE(SUM(v.chunks),0) FROM versions v JOIN documents d ON v.document_id=d.id WHERE d.course_id=c.id AND d.current_version=v.version AND v.status='ready') chunk_count,
            (SELECT COUNT(*) FROM classes cl WHERE cl.course_id=c.id) class_count
            FROM courses c JOIN users u ON u.id=c.teacher_id ORDER BY c.created_at""")]
        joined = {row["course_id"]: dict(row) for row in db.execute("""SELECT c.course_id,c.id class_id,c.name class_name,c.code class_code FROM class_members m
            JOIN classes c ON c.id=m.class_id WHERE m.student_id=?""", (user["id"],))}
    for row in rows:
        row["my_class"] = joined.get(row["id"])
    return rows


@router.post("/courses", status_code=201)
def create_course(body: CourseInput, user=Depends(teacher)):
    """为当前教师创建课程。"""
    course = dict(id=uid(), **body.model_dump(), teacher_id=user["id"], created_at=now())
    try:
        with connect() as db:
            db.execute("INSERT INTO courses(id,name,code,description,teacher_id,created_at) VALUES(:id,:name,:code,:description,:teacher_id,:created_at)", course)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "课程代码已存在") from None
    return course


@router.patch("/courses/{course_id}")
def update_course(course_id: str, body: CourseUpdate, user=Depends(teacher)):
    """修改课程名称与简介，课程代码保持不变。"""
    course = owned_course(course_id, user)
    changes = body.model_dump(exclude_none=True)
    if changes:
        with connect() as db:
            db.execute(f"UPDATE courses SET {','.join(f'{name}=?' for name in changes)} WHERE id=?", (*changes.values(), course_id))
        course.update(changes)
    return course


@router.delete("/courses/{course_id}")
def delete_course(course_id: str, confirm: str = "", user=Depends(teacher), service=Depends(knowledge)):
    """输入课程代码确认后删除课程：清理资料文件、向量、班级与实验，保留历史问答与练习的证据快照。"""
    course = owned_course(course_id, user)
    if confirm != course["code"]:
        raise HTTPException(422, f"请输入课程代码「{course['code']}」确认删除")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM versions v JOIN documents d ON d.id=v.document_id WHERE d.course_id=? AND v.status IN ('queued','processing')", (course_id,)).fetchone():
            raise HTTPException(409, "课程资料仍在处理中，完成后可删除")
        if db.execute("SELECT 1 FROM experiments WHERE course_id=? AND status='running'", (course_id,)).fetchone():
            raise HTTPException(409, "课程实验进行中，完成后可删除")
        if db.execute("SELECT 1 FROM quizzes WHERE course_id=? AND status IN ('generating','grading')", (course_id,)).fetchone():
            raise HTTPException(409, "有学生练习正在生成或批改，请稍后再删除")
        versions = db.execute("SELECT v.id,v.path FROM versions v JOIN documents d ON d.id=v.document_id WHERE d.course_id=?", (course_id,)).fetchall()
        counts = dict(documents=db.execute("SELECT COUNT(*) FROM documents WHERE course_id=?", (course_id,)).fetchone()[0], versions=len(versions),
                      classes=db.execute("SELECT COUNT(*) FROM classes WHERE course_id=?", (course_id,)).fetchone()[0],
                      experiments=db.execute("SELECT COUNT(*) FROM experiments WHERE course_id=?", (course_id,)).fetchone()[0])
        db.execute("DELETE FROM documents WHERE course_id=?", (course_id,))
        db.execute("DELETE FROM experiments WHERE course_id=?", (course_id,))
        db.execute("DELETE FROM classes WHERE course_id=?", (course_id,))
        db.execute("DELETE FROM courses WHERE id=?", (course_id,))
    # 业务数据先提交；向量按版本过滤检索，即使清理中断也不会再被引用。
    service.delete_vectors([version["id"] for version in versions])
    for version in versions:
        (settings.data_dir / Path(version["path"])).unlink(missing_ok=True)
    return dict(ok=True, deleted=counts, retained="历史问答、对话与练习记录保留当时的证据快照")


@router.get("/courses/{course_id}/overview")
def overview(course_id: str, user=Depends(teacher)):
    """教师课程教学概览：问答量、拒答占比、高频提问、待处理反馈与练习概况。"""
    owned_course(course_id, user)
    return course_overview(course_id)
