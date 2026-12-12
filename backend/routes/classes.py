"""授课班级、学生入班与班级学情看板。"""
import re
import secrets
from fastapi import APIRouter, Depends, HTTPException
from ..analytics import class_analytics, student_quizzes
from ..auth import current_user, owned_class, owned_course, student, teacher
from ..db import connect, now, uid
from ..schemas import ClassInput, JoinClassInput

router = APIRouter(prefix="/api", tags=["班级"])


def find_class(code):
    """按加入码（不区分大小写）查找班级。"""
    with connect() as db:
        row = db.execute("""SELECT c.*,co.name course_name,co.code course_code FROM classes c JOIN courses co ON co.id=c.course_id
            WHERE c.code=?""", (code.strip().upper(),)).fetchone()
    return dict(row) if row else None


def join_class(klass, student_id):
    """学生入班：同一课程只能加入一个班级，重复加入同一班级视为成功。"""
    with connect() as db:
        current = db.execute("""SELECT c.id,c.name FROM class_members m JOIN classes c ON c.id=m.class_id
            WHERE c.course_id=? AND m.student_id=?""", (klass["course_id"], student_id)).fetchone()
        if current and current["id"] == klass["id"]:
            return False
        if current:
            raise HTTPException(409, f"你已加入本课程的「{current['name']}」，同一课程只能加入一个班级")
        db.execute("INSERT INTO class_members(id,class_id,student_id,joined_at) VALUES(?,?,?,?)", (uid(), klass["id"], student_id, now()))
    return True


def new_code(db, course_code):
    """以课程代码字母数字前缀 + 4 位随机数生成唯一加入码。"""
    prefix = re.sub(r"[^A-Za-z0-9]", "", course_code).upper()[:8] or "CLASS"
    for _ in range(50):
        code = f"{prefix}{secrets.randbelow(9000) + 1000}"
        if not db.execute("SELECT 1 FROM classes WHERE code=?", (code,)).fetchone():
            return code
    raise HTTPException(409, "未能生成唯一的班级加入码，请手动指定")


# -------------------- 学生端 -------------------- #
@router.post("/classes/join")
def join(body: JoinClassInput, user=Depends(student)):
    """学生凭班级加入码入班。"""
    klass = find_class(body.code)
    if not klass:
        raise HTTPException(404, "班级加入码不存在，请向任课教师确认")
    joined = join_class(klass, user["id"])
    return dict(class_id=klass["id"], class_name=klass["name"], code=klass["code"], course_id=klass["course_id"], course_name=klass["course_name"], joined=joined)


@router.get("/classes/my")
def my_classes(user=Depends(current_user)):
    """学生查看本人已加入的课程与对应班级；教师返回空列表。"""
    if user["role"] != "student":
        return []
    with connect() as db:
        rows = db.execute("""SELECT c.id class_id,c.name class_name,c.code,c.course_id,co.name course_name,co.code course_code,u.name teacher_name,m.joined_at
            FROM class_members m JOIN classes c ON c.id=m.class_id JOIN courses co ON co.id=c.course_id JOIN users u ON u.id=c.teacher_id
            WHERE m.student_id=? ORDER BY m.joined_at""", (user["id"],)).fetchall()
    return [dict(row) for row in rows]


@router.delete("/classes/{class_id}/membership")
def leave(class_id: str, user=Depends(student)):
    """学生退出班级（加错班时使用），历史练习记录保留。"""
    with connect() as db:
        if not db.execute("DELETE FROM class_members WHERE class_id=? AND student_id=?", (class_id, user["id"])).rowcount:
            raise HTTPException(404, "你不在该班级中")
    return {"ok": True}


# -------------------- 教师端 -------------------- #
@router.get("/courses/{course_id}/classes")
def course_classes(course_id: str, user=Depends(teacher)):
    """列出本人课程下的授课班级、人数与已批改练习数。"""
    owned_course(course_id, user)
    with connect() as db:
        rows = db.execute("""SELECT c.*,(SELECT COUNT(*) FROM class_members m WHERE m.class_id=c.id) member_count,
            (SELECT COUNT(*) FROM quizzes q JOIN class_members m ON m.student_id=q.user_id AND m.class_id=c.id WHERE q.course_id=c.course_id AND q.status='graded') quiz_count
            FROM classes c WHERE c.course_id=? ORDER BY c.created_at""", (course_id,)).fetchall()
    return [dict(row) for row in rows]


@router.post("/courses/{course_id}/classes", status_code=201)
def create_class(course_id: str, body: ClassInput, user=Depends(teacher)):
    """创建授课班级，加入码可自定义或自动生成（统一转为大写）。"""
    course = owned_course(course_id, user)
    with connect() as db:
        code = body.code.upper() if body.code else new_code(db, course["code"])
        if db.execute("SELECT 1 FROM classes WHERE code=?", (code,)).fetchone():
            raise HTTPException(409, "班级加入码已被使用，请更换")
        klass = dict(id=uid(), name=body.name.strip(), code=code, course_id=course_id, teacher_id=user["id"], created_at=now())
        db.execute("INSERT INTO classes(id,name,code,course_id,teacher_id,created_at) VALUES(:id,:name,:code,:course_id,:teacher_id,:created_at)", klass)
    return dict(klass, member_count=0, quiz_count=0)


@router.delete("/classes/{class_id}")
def delete_class(class_id: str, user=Depends(teacher)):
    """删除班级与成员关系，学生的历史练习记录保留。"""
    owned_class(class_id, user)
    with connect() as db:
        db.execute("DELETE FROM classes WHERE id=?", (class_id,))
    return {"ok": True}


@router.get("/classes/{class_id}/members")
def members(class_id: str, user=Depends(teacher)):
    """查看班级成员。"""
    owned_class(class_id, user)
    with connect() as db:
        rows = db.execute("""SELECT u.id student_id,u.username,u.name,m.joined_at FROM class_members m JOIN users u ON u.id=m.student_id
            WHERE m.class_id=? ORDER BY u.username""", (class_id,)).fetchall()
    return [dict(row) for row in rows]


@router.delete("/classes/{class_id}/members/{student_id}")
def remove_member(class_id: str, student_id: str, user=Depends(teacher)):
    """将学生移出班级。"""
    owned_class(class_id, user)
    with connect() as db:
        if not db.execute("DELETE FROM class_members WHERE class_id=? AND student_id=?", (class_id, student_id)).rowcount:
            raise HTTPException(404, "该学生不在班级中")
    return {"ok": True}


@router.get("/classes/{class_id}/analytics")
def analytics(class_id: str, user=Depends(teacher)):
    """班级学情看板：仅限本人名下班级，其他教师访问返回 403。"""
    return class_analytics(owned_class(class_id, user))


@router.get("/classes/{class_id}/students/{student_id}")
def student_detail(class_id: str, student_id: str, user=Depends(teacher)):
    """下钻查看班内学生的练习记录与薄弱知识点。"""
    result = student_quizzes(owned_class(class_id, user), student_id)
    if result is None:
        raise HTTPException(404, "该学生不在班级中")
    return result
