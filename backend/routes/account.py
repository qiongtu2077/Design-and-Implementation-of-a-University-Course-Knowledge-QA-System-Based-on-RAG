"""登录、注册（可选班级加入码）、身份、退出与修改密码。"""
import secrets
import sqlite3
import time
from fastapi import APIRouter, Depends, HTTPException
from ..auth import current_user, hash_password, verify_password
from ..db import connect, uid
from ..schemas import Login, PasswordChangeInput, Registration
from .classes import find_class, join_class

router = APIRouter(prefix="/api/auth", tags=["账号"])
SESSION_SECONDS = 7 * 86400
PUBLIC = ("id", "username", "name", "role")


def public(user):
    """只返回用户公开字段，不泄露会话令牌与密码摘要。"""
    return {key: user[key] for key in PUBLIC}


@router.post("/login")
def login(body: Login):
    """验证密码并创建七天有效的随机会话，同时清理过期会话。"""
    with connect() as db:
        user = db.execute("SELECT * FROM users WHERE username=?", (body.username,)).fetchone()
        if not user or not verify_password(body.password, user["password"]):
            raise HTTPException(401, "用户名或密码错误")
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
        db.execute("INSERT INTO sessions(token,user_id,expires) VALUES(?,?,?)", (token, user["id"], time.time() + SESSION_SECONDS))
    return dict(token=token, user=public(user))


@router.post("/register", status_code=201)
def register(body: Registration):
    """注册学生账号（教师由系统初始化），可选填写班级加入码直接入班。"""
    code = (body.class_code or "").strip()
    klass = find_class(code) if code else None
    if code and not klass:
        raise HTTPException(422, "班级加入码不存在，请向任课教师确认")
    user_id = uid()
    try:
        with connect() as db:
            db.execute("INSERT INTO users(id,username,name,password,role) VALUES(?,?,?,?,?)", (user_id, body.username, body.name, hash_password(body.password), "student"))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "用户名已存在") from None
    if klass:
        join_class(klass, user_id)
    return login(Login(username=body.username, password=body.password))


@router.get("/me")
def me(user=Depends(current_user)):
    """读取当前登录身份。"""
    return public(user)


@router.post("/logout")
def logout(user=Depends(current_user)):
    """立即撤销本次登录会话。"""
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE token=?", (user["token"],))
    return {"ok": True}


@router.post("/change-password")
def change_password(body: PasswordChangeInput, user=Depends(current_user)):
    """验证原密码后修改密码，并注销该用户的其他登录会话。"""
    with connect() as db:
        stored = db.execute("SELECT password FROM users WHERE id=?", (user["id"],)).fetchone()["password"]
        if not verify_password(body.old_password, stored):
            raise HTTPException(400, "原密码不正确")
        if body.old_password == body.new_password:
            raise HTTPException(400, "新密码不能与原密码相同")
        db.execute("UPDATE users SET password=? WHERE id=?", (hash_password(body.new_password), user["id"]))
        db.execute("DELETE FROM sessions WHERE user_id=? AND token<>?", (user["id"], user["token"]))
    return {"ok": True}
