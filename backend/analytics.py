"""教师端课程教学概览与班级学情统计，全部由数据库实时聚合。"""
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from .db import connect
from .qa import content_terms


def rate(part, whole):
    """比例；分母为 0 时返回 None 表示暂无数据。"""
    return part / whole if whole else None


def item_stats(rows):
    """一组已批改题目的题量、得分率、完全正确率与错题率。"""
    count = len(rows)
    score, maximum = sum(row["score"] or 0 for row in rows), sum(row["max_score"] for row in rows)
    return dict(item_count=count, score=round(score, 2), max_score=round(maximum, 2), score_rate=rate(score, maximum),
                correct_rate=rate(sum(1 for row in rows if row["is_correct"] == 2), count),
                wrong_rate=rate(sum(1 for row in rows if row["is_correct"] == 0), count))


# -------------------- 班级学情 -------------------- #
def class_analytics(klass, weak_threshold=0.6):
    """按班级当前成员在该课程下已批改的练习聚合：汇总卡、知识点正确率、题型表现与学生明细。"""
    with connect() as db:
        members = [dict(row) for row in db.execute("""SELECT u.id student_id,u.username,u.name,m.joined_at FROM class_members m JOIN users u ON u.id=m.student_id
            WHERE m.class_id=? ORDER BY u.username""", (klass["id"],))]
        quizzes = [dict(row) for row in db.execute("""SELECT q.id,q.user_id,q.total_score,q.max_score,q.accuracy,q.submitted_at,q.question_count FROM quizzes q
            JOIN class_members m ON m.student_id=q.user_id AND m.class_id=? WHERE q.course_id=? AND q.status='graded' ORDER BY q.submitted_at""", (klass["id"], klass["course_id"]))]
        items = [dict(row) for row in db.execute("""SELECT i.quiz_id,i.question_type,i.knowledge_point,i.score,i.max_score,i.is_correct,q.user_id FROM quiz_items i
            JOIN quizzes q ON q.id=i.quiz_id JOIN class_members m ON m.student_id=q.user_id AND m.class_id=? WHERE q.course_id=? AND q.status='graded'""", (klass["id"], klass["course_id"]))]
        grading = db.execute("""SELECT COUNT(*) FROM quizzes q JOIN class_members m ON m.student_id=q.user_id AND m.class_id=?
            WHERE q.course_id=? AND q.status='grading'""", (klass["id"], klass["course_id"])).fetchone()[0]
    overall = item_stats(items)
    summary = dict(student_count=len(members), active_students=len({quiz["user_id"] for quiz in quizzes}), quiz_count=len(quizzes), grading_count=grading,
                   average_score=round(sum(quiz["total_score"] for quiz in quizzes) / len(quizzes), 2) if quizzes else None,
                   average_percent=round(sum(quiz["accuracy"] for quiz in quizzes) / len(quizzes) * 100, 1) if quizzes else None,
                   score_rate=overall["score_rate"], correct_rate=overall["correct_rate"], item_count=overall["item_count"])
    by_point, by_type = {}, {}
    for item in items:
        by_point.setdefault(item["knowledge_point"], []).append(item)
        by_type.setdefault(item["question_type"], []).append(item)
    points = [dict(knowledge_point=point, student_count=len({row["user_id"] for row in rows}), **item_stats(rows)) for point, rows in by_point.items()]
    for point in points:
        point["weak"] = point["score_rate"] is not None and point["score_rate"] < weak_threshold
    points.sort(key=lambda point: (point["score_rate"] if point["score_rate"] is not None else 2, -point["item_count"]))
    types = [dict(question_type=kind, **item_stats(rows)) for kind, rows in by_type.items()]
    students = []
    for member in members:
        own = [quiz for quiz in quizzes if quiz["user_id"] == member["student_id"]]
        own_items = [item for item in items if item["user_id"] == member["student_id"]]
        stats = item_stats(own_items)
        students.append(dict(member, quiz_count=len(own), last_practice=own[-1]["submitted_at"] if own else None,
                             average_percent=round(sum(quiz["accuracy"] for quiz in own) / len(own) * 100, 1) if own else None,
                             score_rate=stats["score_rate"], correct_rate=stats["correct_rate"], item_count=stats["item_count"]))
    students.sort(key=lambda row: (-(row["quiz_count"]), row["username"]))
    return dict(klass=dict(id=klass["id"], name=klass["name"], code=klass["code"], course_id=klass["course_id"], course_name=klass.get("course_name")),
                summary=summary, knowledge_points=points, question_types=types, students=students, weak_threshold=weak_threshold,
                scope="统计范围：班级当前成员在本课程下已完成批改的练习；分数由客观题确定性判分与主观题本地模型批改产生。")


def student_quizzes(klass, student_id):
    """教师下钻查看班内某位学生在本课程的全部练习记录。"""
    with connect() as db:
        member = db.execute("SELECT u.id,u.name,u.username FROM class_members m JOIN users u ON u.id=m.student_id WHERE m.class_id=? AND m.student_id=?", (klass["id"], student_id)).fetchone()
        if not member:
            return None
        rows = db.execute("""SELECT id,topic,status,question_count,total_score,max_score,accuracy,created_at,submitted_at FROM quizzes
            WHERE user_id=? AND course_id=? ORDER BY created_at DESC""", (student_id, klass["course_id"])).fetchall()
        wrong = db.execute("""SELECT i.knowledge_point,COUNT(*) count FROM quiz_items i JOIN quizzes q ON q.id=i.quiz_id
            WHERE q.user_id=? AND q.course_id=? AND q.status='graded' AND i.is_correct<2 GROUP BY i.knowledge_point ORDER BY count DESC LIMIT 10""", (student_id, klass["course_id"])).fetchall()
    return dict(student=dict(member), quizzes=[dict(row) for row in rows], weak_points=[dict(row) for row in wrong])


# -------------------- 课程教学概览 -------------------- #
def normalize_question(text):
    """归并高频问题：去除空白与句末标点。"""
    return re.sub(r"[\s？?。！!，,、]+$", "", re.sub(r"\s+", "", text))


def course_overview(course_id, days=14):
    """累计问答量、拒答占比、近 14 日趋势、高频提问词与问题、反馈与练习概况。"""
    with connect() as db:
        questions = db.execute("SELECT question,refused,created_at,user_id,conversation_id FROM questions WHERE course_id=?", (course_id,)).fetchall()
        feedback = db.execute("""SELECT f.status,f.rating,COUNT(*) count FROM feedback f JOIN questions q ON q.id=f.question_id
            WHERE q.course_id=? GROUP BY f.status,f.rating""", (course_id,)).fetchall()
        documents = db.execute("""SELECT COUNT(*) documents,COALESCE(SUM(v.pages),0) pages,COALESCE(SUM(v.chunks),0) chunks FROM documents d
            JOIN versions v ON v.document_id=d.id AND v.version=d.current_version WHERE d.course_id=? AND v.status='ready'""", (course_id,)).fetchone()
        quizzes = db.execute("SELECT COUNT(*) count,AVG(accuracy) accuracy FROM quizzes WHERE course_id=? AND status='graded'", (course_id,)).fetchone()
        classes = db.execute("""SELECT COUNT(DISTINCT c.id) classes,COUNT(m.id) students FROM classes c LEFT JOIN class_members m ON m.class_id=c.id
            WHERE c.course_id=?""", (course_id,)).fetchone()
    total = len(questions)
    refused = sum(1 for row in questions if row["refused"])
    today = datetime.now(timezone.utc).date()
    trend = Counter()
    for row in questions:
        day = datetime.fromisoformat(row["created_at"]).astimezone(timezone.utc).date()
        if (today - day).days < days:
            trend[day.isoformat()] += 1
    words = Counter(term for row in questions for term in content_terms(row["question"]) if not term.isdigit())
    asked = Counter(normalize_question(row["question"]) for row in questions)
    pending = sum(row["count"] for row in feedback if row["status"] == "pending")
    return dict(question_count=total, refused_count=refused, refusal_rate=rate(refused, total), asker_count=len({row["user_id"] for row in questions}),
                conversation_count=len({row["conversation_id"] for row in questions if row["conversation_id"]}),
                trend=[dict(date=(today - timedelta(days=offset)).isoformat(), count=trend[(today - timedelta(days=offset)).isoformat()]) for offset in range(days - 1, -1, -1)],
                top_terms=[dict(term=term, count=count) for term, count in words.most_common(20)],
                top_questions=[dict(question=question, count=count) for question, count in asked.most_common(10) if count > 1] or
                [dict(question=question, count=count) for question, count in asked.most_common(5)],
                feedback=dict(pending=pending, total=sum(row["count"] for row in feedback), positive=sum(row["count"] for row in feedback if row["rating"] == 1),
                              negative=sum(row["count"] for row in feedback if row["rating"] == -1)),
                documents=dict(documents), quizzes=dict(count=quizzes["count"], average_accuracy=quizzes["accuracy"]), classes=dict(classes))
