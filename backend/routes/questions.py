"""课程问答（同步与 SSE 流式）、多轮对话、历史记录与反馈。"""
import json
import logging
import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from ..auth import current_user, existing_course, owned_course, teacher
from ..db import connect, now, uid
from ..qa import answer_question, ask_events, create_conversation
from ..schemas import ConversationInput, ConversationUpdate, FeedbackInput, QuestionInput, ReviewInput
from ..study import request_stage
from . import knowledge

router = APIRouter(prefix="/api", tags=["问答"])


def sse(event, data):
    """按 text/event-stream 格式编码一个事件，数据为单行 JSON。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def owned_conversation(conversation_id, user):
    """读取本人对话，他人或不存在的对话一律返回 404。"""
    with connect() as db:
        row = db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
    if not row or row["user_id"] != user["id"]:
        raise HTTPException(404, "对话不存在")
    return dict(row)


def prepare(body, user):
    """提问前校验课程与对话归属，返回对话或 None。"""
    existing_course(body.course_id)
    request_stage(body.evidence_mode, body.strategy, body.mode)
    if not body.conversation_id:
        return None
    conversation = owned_conversation(body.conversation_id, user)
    if conversation["course_id"] != body.course_id:
        raise HTTPException(422, "该对话不属于当前课程")
    return conversation


def turn(row):
    """历史问答行还原证据与配置快照。"""
    result = dict(row)
    result.update(evidence=json.loads(result["evidence"]), config=json.loads(result["config"]),
                  answer_details=json.loads(result["answer_details"]), refused=bool(result["refused"]))
    return result


# -------------------- 问答 -------------------- #
@router.post("/questions")
def ask(body: QuestionInput, user=Depends(current_user), service=Depends(knowledge)):
    """同步问答：检索并生成带有效来源的回答，供自动化测试与实验脚本调用。"""
    return answer_question(service, user, body.course_id, body.question, body.strategy, body.mode, prepare(body, user), body.evidence_mode)


@router.post("/questions/stream")
def ask_stream(body: QuestionInput, user=Depends(current_user), service=Depends(knowledge)):
    """SSE 流式问答：status → context → evidence → delta… → done，异常以 error 事件返回。"""
    conversation = prepare(body, user)

    def events():
        """把问答流程事件编码为 SSE，模型或输入错误转换为可读的 error 事件。"""
        try:
            for event, data in ask_events(service, user, body.course_id, body.question, body.strategy, body.mode, conversation, stream=True, evidence_mode=body.evidence_mode):
                yield sse(event, data)
        except httpx.HTTPError as error:
            yield sse("error", dict(detail=f"模型服务调用失败：{type(error).__name__}: {error}"))
        except ValueError as error:
            yield sse("error", dict(detail=str(error)))
        except Exception as error:
            logging.exception("流式问答失败")
            yield sse("error", dict(detail=f"问答处理失败：{type(error).__name__}: {error}"))

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/questions")
def history(course_id: str, user=Depends(current_user)):
    """按课程列出本人历史问答及已有反馈。"""
    with connect() as db:
        rows = db.execute("""SELECT q.id,q.question,q.answer,q.refused,q.retrieval_ms,q.generation_ms,q.created_at,q.conversation_id,q.turn_index,q.retrieval_query,
            f.rating,f.status feedback_status FROM questions q LEFT JOIN feedback f ON f.question_id=q.id AND f.user_id=q.user_id
            WHERE q.user_id=? AND q.course_id=? ORDER BY q.created_at DESC LIMIT 200""", (user["id"], course_id)).fetchall()
    return [dict(row) for row in rows]


@router.get("/questions/{question_id}")
def question_detail(question_id: str, user=Depends(current_user)):
    """返回历史答案及当时版本的检索证据与模型参数（本人或课程教师可见）。"""
    with connect() as db:
        row = db.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
    if not row:
        raise HTTPException(404, "问答不存在")
    if row["user_id"] != user["id"]:
        owned_course(row["course_id"], user)
    return turn(row)


# -------------------- 多轮对话 -------------------- #
@router.get("/conversations")
def conversations(course_id: str, user=Depends(current_user)):
    """列出本人在该课程的对话，按最近活动排序。"""
    with connect() as db:
        rows = db.execute("""SELECT c.*,COUNT(q.id) turns,(SELECT q2.question FROM questions q2 WHERE q2.conversation_id=c.id ORDER BY q2.turn_index DESC LIMIT 1) last_question
            FROM conversations c LEFT JOIN questions q ON q.conversation_id=c.id WHERE c.user_id=? AND c.course_id=?
            GROUP BY c.id ORDER BY c.updated_at DESC LIMIT 100""", (user["id"], course_id)).fetchall()
    return [dict(row) for row in rows]


@router.post("/conversations", status_code=201)
def new_conversation(body: ConversationInput, user=Depends(current_user)):
    """新建课程对话。"""
    existing_course(body.course_id)
    return dict(create_conversation(user["id"], body.course_id, body.title), turns=0, last_question=None)


@router.get("/conversations/{conversation_id}")
def conversation_detail(conversation_id: str, user=Depends(current_user)):
    """读取对话全部轮次，每轮附带其证据快照与反馈状态。"""
    conversation = owned_conversation(conversation_id, user)
    with connect() as db:
        rows = db.execute("""SELECT q.*,f.rating,f.status feedback_status FROM questions q LEFT JOIN feedback f ON f.question_id=q.id AND f.user_id=q.user_id
            WHERE q.conversation_id=? ORDER BY q.turn_index""", (conversation_id,)).fetchall()
    return dict(conversation, turns=[turn(row) for row in rows])


@router.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, body: ConversationUpdate, user=Depends(current_user)):
    """重命名对话。"""
    owned_conversation(conversation_id, user)
    with connect() as db:
        db.execute("UPDATE conversations SET title=?,updated_at=? WHERE id=?", (body.title.strip(), now(), conversation_id))
    return owned_conversation(conversation_id, user)


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, user=Depends(current_user)):
    """删除对话分组；其中的问答记录与证据快照保留为单轮历史。"""
    owned_conversation(conversation_id, user)
    with connect() as db:
        db.execute("UPDATE questions SET conversation_id=NULL WHERE conversation_id=?", (conversation_id,))
        db.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))
    return {"ok": True}


# -------------------- 反馈与审核 -------------------- #
@router.post("/questions/{question_id}/feedback")
def submit_feedback(question_id: str, body: FeedbackInput, user=Depends(current_user)):
    """保存本人问答评价，重新评价时回到待审核状态。"""
    with connect() as db:
        if not db.execute("SELECT 1 FROM questions WHERE id=? AND user_id=?", (question_id, user["id"])).fetchone():
            raise HTTPException(404, "只能评价本人的问答")
        db.execute("""INSERT INTO feedback(id,question_id,user_id,rating,comment,status,reply,created_at) VALUES(?,?,?,?,?,'pending','',?)
            ON CONFLICT(question_id,user_id) DO UPDATE SET rating=excluded.rating,comment=excluded.comment,status='pending',reply='',created_at=excluded.created_at""",
                   (uid(), question_id, user["id"], body.rating, body.comment, now()))
    return {"ok": True}


@router.get("/feedback")
def feedback(course_id: str, user=Depends(current_user)):
    """教师查看本人课程反馈，学生查看本人反馈处理结果。"""
    where, parameters = ("c.teacher_id=?", (user["id"], course_id)) if user["role"] == "teacher" else ("f.user_id=?", (user["id"], course_id))
    with connect() as db:
        rows = db.execute(f"""SELECT f.*,q.question,q.answer,u.name user_name FROM feedback f JOIN questions q ON q.id=f.question_id
            JOIN courses c ON c.id=q.course_id JOIN users u ON u.id=f.user_id WHERE {where} AND c.id=? ORDER BY f.created_at DESC""", parameters).fetchall()
    return [dict(row) for row in rows]


@router.patch("/feedback/{feedback_id}")
def review_feedback(feedback_id: str, body: ReviewInput, user=Depends(teacher)):
    """审核反馈并留下处理说明，知识库内容需由教师独立更新。"""
    with connect() as db:
        row = db.execute("SELECT q.course_id FROM feedback f JOIN questions q ON q.id=f.question_id WHERE f.id=?", (feedback_id,)).fetchone()
        if not row:
            raise HTTPException(404, "反馈不存在")
        owned_course(row["course_id"], user)
        db.execute("UPDATE feedback SET status=?,reply=? WHERE id=?", (body.status, body.reply, feedback_id))
    return {"ok": True}
