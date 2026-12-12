"""首次启动创建演示账号，并为演示课程创建默认演示班级。"""
from .auth import hash_password
from .db import connect, now, uid

DEMO_COURSE_CODE = "CS-NET-01"
DEMO_CLASS = ("计科2301演示班", "CSNET2301")


def bootstrap_users():
    """首次启动创建本地演示教师与学生账号。"""
    with connect() as db:
        for username, name, role, password in [("teacher", "陈老师", "teacher", "teacher123"), ("student", "同学", "student", "student123")]:
            if not db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone():
                db.execute("INSERT INTO users(id,username,name,password,role) VALUES(?,?,?,?,?)", (uid(), username, name, hash_password(password), role))


def bootstrap_demo_class():
    """演示课程存在时幂等创建“计科2301演示班”，并把演示学生绑定入班（已在本课程其他班级时不重复入班）。"""
    with connect() as db:
        course = db.execute("SELECT id,teacher_id FROM courses WHERE code=?", (DEMO_COURSE_CODE,)).fetchone()
        if not course:
            return None
        klass = db.execute("SELECT id FROM classes WHERE code=?", (DEMO_CLASS[1],)).fetchone()
        class_id = klass["id"] if klass else uid()
        if not klass:
            db.execute("INSERT INTO classes(id,name,code,course_id,teacher_id,created_at) VALUES(?,?,?,?,?,?)", (class_id, DEMO_CLASS[0], DEMO_CLASS[1], course["id"], course["teacher_id"], now()))
        student = db.execute("SELECT id FROM users WHERE username='student' AND role='student'").fetchone()
        if student and not db.execute("SELECT 1 FROM class_members m JOIN classes c ON c.id=m.class_id WHERE c.course_id=? AND m.student_id=?", (course["id"], student["id"])).fetchone():
            db.execute("INSERT INTO class_members(id,class_id,student_id,joined_at) VALUES(?,?,?,?)", (uid(), class_id, student["id"], now()))
        return class_id
