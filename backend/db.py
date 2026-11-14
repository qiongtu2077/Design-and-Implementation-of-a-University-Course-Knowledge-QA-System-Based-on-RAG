"""SQLite 业务数据与连接生命周期。"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
 id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
 password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('teacher','student')));
CREATE TABLE IF NOT EXISTS sessions (
 token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS courses (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, code TEXT UNIQUE NOT NULL, description TEXT NOT NULL,
 teacher_id TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents (
 id TEXT PRIMARY KEY, course_id TEXT NOT NULL REFERENCES courses(id), name TEXT NOT NULL,
 current_version INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS versions (
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 version INTEGER NOT NULL, filename TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL,
 status TEXT NOT NULL, error TEXT, pages INTEGER DEFAULT 0, chunks INTEGER DEFAULT 0,
 embedding_model TEXT NOT NULL, processing_ms REAL DEFAULT 0, created_at TEXT NOT NULL,
 UNIQUE(document_id,version));
CREATE TABLE IF NOT EXISTS pages (
 version_id TEXT NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
 number INTEGER NOT NULL, text TEXT NOT NULL, heading TEXT NOT NULL, PRIMARY KEY(version_id,number));
CREATE TABLE IF NOT EXISTS chunks (
 id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
 strategy TEXT NOT NULL, text TEXT NOT NULL, heading TEXT NOT NULL,
 page_start INTEGER NOT NULL, page_end INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS questions (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), course_id TEXT NOT NULL,
 question TEXT NOT NULL, answer TEXT NOT NULL, refused INTEGER NOT NULL, evidence TEXT NOT NULL,
 config TEXT NOT NULL, retrieval_ms REAL NOT NULL, generation_ms REAL NOT NULL,
 tokens INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feedback (
 id TEXT PRIMARY KEY, question_id TEXT NOT NULL REFERENCES questions(id), user_id TEXT NOT NULL REFERENCES users(id),
 rating INTEGER NOT NULL CHECK(rating IN (-1,1)), comment TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending', reply TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
 UNIQUE(question_id,user_id));
CREATE TABLE IF NOT EXISTS experiments (
 id TEXT PRIMARY KEY, course_id TEXT NOT NULL, user_id TEXT NOT NULL, name TEXT NOT NULL,
 status TEXT NOT NULL, result TEXT NOT NULL DEFAULT '{}', error TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS embedding_cache (
 cache_key TEXT PRIMARY KEY, model_digest TEXT NOT NULL, vector BLOB NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_chunks_version ON chunks(version_id,strategy);
CREATE INDEX IF NOT EXISTS idx_questions_user ON questions(user_id,created_at);
"""


def uid():
    """创建数据库主键与向量点共用的 UUID。"""
    return str(uuid4())


def now():
    """返回带时区的 UTC 时间，前端按用户时区显示。"""
    return datetime.now(timezone.utc).isoformat()


def dumps(value):
    """序列化中文业务快照。"""
    return json.dumps(value, ensure_ascii=False)


@contextmanager
def connect():
    """按请求提供事务连接，异常时回滚并始终关闭连接。"""
    connection = sqlite3.connect(settings.data_dir / "ragqa.db", timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize():
    """创建业务表并标记服务中断时尚未完成的任务。"""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "uploads").mkdir(exist_ok=True)
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        db.execute("UPDATE versions SET status='failed',error='服务在处理期间中断，请重新处理' WHERE status IN ('queued','processing')")
        db.execute("UPDATE experiments SET status='failed',error='服务在实验期间中断，请重新运行' WHERE status='running'")
