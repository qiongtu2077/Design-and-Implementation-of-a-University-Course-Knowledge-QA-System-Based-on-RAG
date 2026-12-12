"""课程知识点、智能出题、作答提交与练习记录。"""
import json
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from ..auth import current_user, existing_course, owned_course
from ..db import connect, dumps, now, uid
from ..quiz import generate_quiz, grade_quiz, knowledge_points, quiz_detail, save_answers
from ..schemas import QuizGenerateInput, QuizSubmitInput
from . import knowledge

router = APIRouter(prefix="/api", tags=["智能练习"])
SUMMARY = "id,course_id,class_id,topic,knowledge_points,question_types,question_count,status,total_score,max_score,accuracy,progress_current,progress_total,error,created_at,submitted_at"


def summary(row):
    """练习列表行还原 JSON 字段。"""
    result = dict(row)
    result["knowledge_points"] = json.loads(result["knowledge_points"])
    result["question_types"] = json.loads(result["question_types"])
    return result


def own_quiz(quiz_id, user):
    """读取本人练习，他人或不存在的练习返回 404。"""
    with connect() as db:
        row = db.execute("SELECT id,user_id,course_id,status FROM quizzes WHERE id=?", (quiz_id,)).fetchone()
    if not row or row["user_id"] != user["id"]:
        raise HTTPException(404, "练习不存在")
    return dict(row)


@router.get("/courses/{course_id}/knowledge-points")
def course_knowledge_points(course_id: str, user=Depends(current_user)):
    """按资料聚合当前发布版本的章节标题，作为可勾选的知识点树。"""
    existing_course(course_id)
    return knowledge_points(course_id)


@router.post("/quizzes/generate", status_code=202)
def generate(body: QuizGenerateInput, background: BackgroundTasks, user=Depends(current_user), service=Depends(knowledge)):
    """创建练习并在后台基于课件分批出题，前端轮询生成进度。"""
    existing_course(body.course_id)
    with connect() as db:
        if not db.execute("""SELECT 1 FROM documents d JOIN versions v ON v.document_id=d.id AND v.version=d.current_version
                WHERE d.course_id=? AND v.status='ready'""", (body.course_id,)).fetchone():
            raise HTTPException(409, "课程暂无已发布的资料，无法出题")
        if db.execute("SELECT 1 FROM quizzes WHERE user_id=? AND status='generating'", (user["id"],)).fetchone():
            raise HTTPException(409, "已有练习正在生成，请稍候完成后再出题")
        klass = db.execute("SELECT c.id FROM class_members m JOIN classes c ON c.id=m.class_id WHERE m.student_id=? AND c.course_id=?", (user["id"], body.course_id)).fetchone()
        points = body.knowledge_points + ([body.custom_topic] if body.custom_topic else [])
        quiz = dict(id=uid(), user_id=user["id"], course_id=body.course_id, class_id=klass["id"] if klass else None, topic="、".join(points)[:200],
                    knowledge_points=dumps(points), question_types=dumps(body.question_types), question_count=body.count, status="generating", progress_total=body.count,
                    config=dumps(dict(count=body.count, type_counts=body.type_counts, custom_topic=body.custom_topic, selected_points=body.knowledge_points)), created_at=now())
        db.execute("""INSERT INTO quizzes(id,user_id,course_id,class_id,topic,knowledge_points,question_types,question_count,status,progress_total,config,created_at)
            VALUES(:id,:user_id,:course_id,:class_id,:topic,:knowledge_points,:question_types,:question_count,:status,:progress_total,:config,:created_at)""", quiz)
    background.add_task(generate_quiz, service, quiz["id"], body)
    return dict(id=quiz["id"], status="generating")


@router.get("/quizzes")
def quizzes(course_id: str | None = None, user=Depends(current_user)):
    """本人练习记录，可按课程过滤。"""
    query, parameters = f"SELECT {SUMMARY} FROM quizzes WHERE user_id=?", [user["id"]]
    if course_id:
        query += " AND course_id=?"
        parameters.append(course_id)
    with connect() as db:
        rows = db.execute(query + " ORDER BY created_at DESC LIMIT 200", parameters).fetchall()
    return [summary(row) for row in rows]


@router.get("/quizzes/{quiz_id}")
def quiz(quiz_id: str, user=Depends(current_user)):
    """读取练习：学生批改完成后才可见答案与解析；课程教师可下钻查看学生答卷。"""
    with connect() as db:
        row = db.execute("SELECT user_id,course_id,status FROM quizzes WHERE id=?", (quiz_id,)).fetchone()
    if not row:
        raise HTTPException(404, "练习不存在")
    if row["user_id"] == user["id"]:
        reveal = row["status"] == "graded"
    elif user["role"] == "teacher":
        owned_course(row["course_id"], user)
        reveal = True
    else:
        raise HTTPException(404, "练习不存在")
    return quiz_detail(quiz_id, reveal)


@router.post("/quizzes/{quiz_id}/submit")
def submit(quiz_id: str, body: QuizSubmitInput, background: BackgroundTasks, user=Depends(current_user), service=Depends(knowledge)):
    """提交作答：客观题立即确定性判分，主观题转入后台本地模型批改。"""
    if own_quiz(quiz_id, user)["status"] != "in_progress":
        raise HTTPException(409, "该练习已提交或尚未生成完成")
    subjective = save_answers(quiz_id, body.answers)
    if subjective:
        background.add_task(grade_quiz, service, quiz_id)
    return dict(id=quiz_id, status="grading" if subjective else "graded")


@router.delete("/quizzes/{quiz_id}")
def delete_quiz(quiz_id: str, user=Depends(current_user)):
    """删除本人练习（生成或批改中不可删除）。"""
    if own_quiz(quiz_id, user)["status"] in ("generating", "grading"):
        raise HTTPException(409, "练习正在生成或批改，完成后可删除")
    with connect() as db:
        db.execute("DELETE FROM quizzes WHERE id=?", (quiz_id,))
    return {"ok": True}
