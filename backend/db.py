"""SQLite 业务数据、幂等迁移与连接生命周期。"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4
from .config import settings

# v1.0.0 原始表结构保持不变，v2.0.0 新增列由 migrate() 幂等补齐，保证新库与升级库结构一致。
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

-- -------------------- v2.0.0 新增表 -------------------- --
CREATE TABLE IF NOT EXISTS conversations (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL, course_id TEXT NOT NULL, title TEXT NOT NULL,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id,course_id,updated_at);
CREATE TABLE IF NOT EXISTS classes (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, code TEXT UNIQUE NOT NULL,
 course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
 teacher_id TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS class_members (
 id TEXT PRIMARY KEY, class_id TEXT NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
 student_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, joined_at TEXT NOT NULL,
 UNIQUE(class_id,student_id));
CREATE TABLE IF NOT EXISTS experiment_items (
 id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
 group_key TEXT NOT NULL, seq INTEGER NOT NULL, sample_id TEXT NOT NULL, sample TEXT NOT NULL,
 rank INTEGER NOT NULL DEFAULT 0, retrieval_ms REAL NOT NULL DEFAULT 0, retrieved TEXT NOT NULL DEFAULT '[]',
 generated INTEGER NOT NULL DEFAULT 0, answer TEXT NOT NULL DEFAULT '', citations TEXT NOT NULL DEFAULT '[]',
 refused INTEGER, tokens INTEGER NOT NULL DEFAULT 0, generation_ms REAL NOT NULL DEFAULT 0,
 messages TEXT NOT NULL DEFAULT '[]',
 human_correctness INTEGER CHECK(human_correctness IN (0,1,2)),
 human_citation_support INTEGER CHECK(human_citation_support IN (0,1,2)),
 direct_refused INTEGER CHECK(direct_refused IN (0,1)),
 human_notes TEXT NOT NULL DEFAULT '', scored_by TEXT NOT NULL DEFAULT '', scored_at TEXT,
 UNIQUE(experiment_id,group_key,sample_id));
CREATE INDEX IF NOT EXISTS idx_experiment_items ON experiment_items(experiment_id,group_key,seq);
CREATE TABLE IF NOT EXISTS experiment_candidates (
 experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
 sample_id TEXT NOT NULL, strategy TEXT NOT NULL, corpus_digest TEXT NOT NULL,
 pool TEXT NOT NULL, PRIMARY KEY(experiment_id,sample_id,strategy,corpus_digest));
CREATE TABLE IF NOT EXISTS experiment_score_history (
 id INTEGER PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
 group_key TEXT NOT NULL, sample_id TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
 scorer TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS quizzes (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), course_id TEXT NOT NULL, class_id TEXT,
 topic TEXT NOT NULL, knowledge_points TEXT NOT NULL, question_types TEXT NOT NULL, question_count INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('generating','in_progress','grading','graded','failed')),
 total_score REAL DEFAULT 0, max_score REAL DEFAULT 0, accuracy REAL DEFAULT 0,
 progress_current INTEGER NOT NULL DEFAULT 0, progress_total INTEGER NOT NULL DEFAULT 0, error TEXT,
 config TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, submitted_at TEXT);
CREATE INDEX IF NOT EXISTS idx_quizzes_user ON quizzes(user_id,course_id,created_at);
CREATE TABLE IF NOT EXISTS quiz_items (
 id TEXT PRIMARY KEY, quiz_id TEXT NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE, seq INTEGER NOT NULL,
 question_type TEXT NOT NULL CHECK(question_type IN ('single_choice','multiple_choice','short_answer','essay')),
 knowledge_point TEXT NOT NULL, prompt TEXT NOT NULL, options TEXT NOT NULL DEFAULT '[]',
 correct_answer TEXT NOT NULL, explanation TEXT NOT NULL, source_evidence TEXT NOT NULL,
 student_answer TEXT, score REAL DEFAULT 0, max_score REAL NOT NULL, is_correct INTEGER,
 ai_feedback TEXT NOT NULL DEFAULT '', scoring_points TEXT NOT NULL DEFAULT '[]');
CREATE INDEX IF NOT EXISTS idx_quiz_items_quiz ON quiz_items(quiz_id,seq);
"""

# 已有业务库平滑升级：只追加带默认值的新列，不删除、不重建任何历史数据表。
COLUMNS = {
    "questions": [("conversation_id", "TEXT"), ("turn_index", "INTEGER NOT NULL DEFAULT 1"), ("retrieval_query", "TEXT NOT NULL DEFAULT ''"),
                  ("answer_details", "TEXT NOT NULL DEFAULT '{}'")],
    "chunks": [("source_spans", "TEXT NOT NULL DEFAULT '[]'")],
    "versions": [("progress_current", "INTEGER NOT NULL DEFAULT 0"), ("progress_total", "INTEGER NOT NULL DEFAULT 0"),
                 ("progress_stage", "TEXT NOT NULL DEFAULT ''"), ("warnings", "TEXT NOT NULL DEFAULT '[]'"), ("details", "TEXT NOT NULL DEFAULT '{}'")],
    "experiments": [("progress_current", "INTEGER NOT NULL DEFAULT 0"), ("progress_total", "INTEGER NOT NULL DEFAULT 0"), ("progress_stage", "TEXT NOT NULL DEFAULT ''")],
    "pages": [("ocr", "INTEGER NOT NULL DEFAULT 0")],
    # 逐题检索分阶段耗时（查询嵌入 / BM25 / 向量查询 / 融合 / 重排），旧实验为空对象；
    # 依据充分性门槛记录（度量、实际值、门槛、是否放行）与拒答来源（guard / insufficient / unverified），旧实验为空。
    "experiment_items": [("timing", "TEXT NOT NULL DEFAULT '{}'"), ("guard", "TEXT NOT NULL DEFAULT '{}'"), ("refusal_reason", "TEXT NOT NULL DEFAULT ''"),
                         ("trace", "TEXT NOT NULL DEFAULT '{}'")],
}
ITEM_FIELDS = ("rank", "retrieval_ms", "retrieved", "generated", "answer", "citations", "refused", "tokens", "generation_ms",
               "messages", "human_correctness", "human_citation_support", "direct_refused", "human_notes", "scored_by", "scored_at", "timing",
               "guard", "refusal_reason", "trace")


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


def table_columns(db, table):
    """读取表的现有列名，用于判断迁移是否已经执行。"""
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}


def insert_experiment_item(db, experiment_id, group_key, seq, row):
    """保存一条逐题实验结果；同组同题重复写入时覆盖为最新结果。"""
    sample = row["sample"]
    values = dict(rank=row.get("first_relevant_rank", 0) or 0, retrieval_ms=row.get("retrieval_ms", 0) or 0, retrieved=dumps(row.get("retrieved", [])),
                  generated=int("answer" in row), answer=row.get("answer") or "", citations=dumps(row.get("citations", [])),
                  refused=None if row.get("refused") is None else int(bool(row["refused"])), tokens=row.get("tokens", 0) or 0,
                  generation_ms=row.get("generation_ms", 0) or 0, messages=dumps(row.get("messages", [])),
                  human_correctness=row.get("human_correctness"), human_citation_support=row.get("human_citation_support"),
                  direct_refused=row.get("direct_refused"), human_notes=row.get("human_notes") or "", scored_by=row.get("scored_by") or "", scored_at=row.get("scored_at"),
                  timing=dumps(row.get("timing") or {}), guard=dumps(row.get("guard") or {}), refusal_reason=row.get("refusal_reason") or "",
                  trace=dumps(row.get("trace") or {}))
    db.execute(f"""INSERT INTO experiment_items(id,experiment_id,group_key,seq,sample_id,sample,{",".join(ITEM_FIELDS)})
        VALUES(?,?,?,?,?,?,{",".join("?" * len(ITEM_FIELDS))})
        ON CONFLICT(experiment_id,group_key,sample_id) DO UPDATE SET {",".join(f"{name}=excluded.{name}" for name in ITEM_FIELDS)}""",
               (uid(), experiment_id, group_key, seq, sample["id"], dumps(sample), *(values[name] for name in ITEM_FIELDS)))


def migrate_experiment_rows(db):
    """将 v1 实验 JSON 内嵌的逐题结果拆入 experiment_items，摘要仍保留在 result。"""
    for experiment in db.execute("SELECT id,result FROM experiments WHERE result LIKE '%\"rows\"%' OR result LIKE '%\"direct_baseline\": [%' OR result LIKE '%\"direct_baseline\":[%'").fetchall():
        result = json.loads(experiment["result"])
        for group in result.get("groups", []):
            for seq, row in enumerate(group.pop("rows", None) or [], 1):
                insert_experiment_item(db, experiment["id"], group["key"], seq, row)
        direct = result.get("direct_baseline")
        if isinstance(direct, list):
            for seq, row in enumerate(direct, 1):
                insert_experiment_item(db, experiment["id"], "direct_baseline", seq, row)
            result.pop("direct_baseline")
        db.execute("UPDATE experiments SET result=? WHERE id=?", (dumps(result), experiment["id"]))


def migrate(db):
    """按 PRAGMA table_info 幂等补齐新增列，并迁移旧版实验明细。"""
    for table, columns in COLUMNS.items():
        existing = table_columns(db, table)
        for name, definition in columns:
            if name not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    db.execute("CREATE INDEX IF NOT EXISTS idx_questions_conversation ON questions(conversation_id,turn_index)")
    migrate_experiment_rows(db)


def initialize():
    """创建业务表、执行平滑迁移，并标记服务中断时尚未完成的任务。"""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "uploads").mkdir(exist_ok=True)
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        migrate(db)
        db.execute("UPDATE versions SET status='failed',error='服务在处理期间中断，请重新处理',progress_stage='' WHERE status IN ('queued','processing')")
        db.execute("UPDATE experiments SET status='failed',error='服务在实验期间中断，请重新运行' WHERE status='running'")
        db.execute("UPDATE quizzes SET status='failed',error='服务在出题期间中断，请重新生成' WHERE status='generating'")
        db.execute("UPDATE quizzes SET status='in_progress',error='服务在批改期间中断，答案已保存，请重新提交' WHERE status='grading'")
