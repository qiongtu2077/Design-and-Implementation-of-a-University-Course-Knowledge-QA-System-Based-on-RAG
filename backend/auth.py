"""密码摘要、会话认证与课程/班级权限。"""
import hashlib
import hmac
import secrets
import time
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from .db import connect

bearer = HTTPBearer(auto_error=False)


def hash_password(password, salt=None):
    """使用独立随机盐与 PBKDF2 保存密码。"""
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260_000).hex()
    return f"{salt}:{digest}"


def verify_password(password, stored):
    """以常量时间比较密码摘要。"""
    return hmac.compare_digest(hash_password(password, stored.split(":")[0]), stored)


def current_user(credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    """验证未过期的 Bearer 会话并读取用户公开字段。"""
    if not credentials:
        raise HTTPException(401, "请先登录")
    with connect() as db:
        user = db.execute("SELECT u.id,u.username,u.name,u.role FROM users u JOIN sessions s ON s.user_id=u.id WHERE s.token=? AND s.expires>?", (credentials.credentials, time.time())).fetchone()
    if not user:
        raise HTTPException(401, "登录已过期，请重新登录")
    return dict(user, token=credentials.credentials)


def teacher(user=Depends(current_user)):
    """要求当前用户具有教师角色。"""
    if user["role"] != "teacher":
        raise HTTPException(403, "该操作仅限教师")
    return user


def student(user=Depends(current_user)):
    """要求当前用户具有学生角色。"""
    if user["role"] != "student":
        raise HTTPException(403, "该操作仅限学生")
    return user


def owned_course(course_id, user):
    """校验课程存在且归当前教师管理。"""
    with connect() as db:
        course = db.execute("SELECT * FROM courses WHERE id=?", (course_id,)).fetchone()
    if not course:
        raise HTTPException(404, "课程不存在")
    if course["teacher_id"] != user["id"]:
        raise HTTPException(403, "只能管理本人课程")
    return dict(course)


def existing_course(course_id):
    """读取课程，不存在时返回 404。"""
    with connect() as db:
        course = db.execute("SELECT * FROM courses WHERE id=?", (course_id,)).fetchone()
    if not course:
        raise HTTPException(404, "课程不存在")
    return dict(course)


def owned_class(class_id, user):
    """校验班级存在且由当前教师管理，跨教师访问返回 403。"""
    with connect() as db:
        row = db.execute("SELECT c.*,co.name course_name FROM classes c JOIN courses co ON co.id=c.course_id WHERE c.id=?", (class_id,)).fetchone()
    if not row:
        raise HTTPException(404, "班级不存在")
    if user["role"] != "teacher" or row["teacher_id"] != user["id"]:
        raise HTTPException(403, "只能查看本人管理的班级")
    return dict(row)
