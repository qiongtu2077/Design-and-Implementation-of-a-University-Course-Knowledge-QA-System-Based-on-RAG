"""主观题批改复核：用当前批改逻辑重新批改指定练习中已提交的简答题与综合题，并以交错配对的答案作负对照。

用法：python -m scripts.quiz_grading_check <练习ID或前缀> [...]

每道题批改两次：一次用学生本人的答案，一次用同批另一道题的答案（第 i 题配第 i + n//2 题，n 为题数）。
负对照的答案不是针对本题写的，理想情况下不应得分。结果写入 reports/raw/quiz_grading_check_<时间>.json，
附批改代码的 SHA256 与模型摘要，便于复核；脚本只读数据库，不改动练习成绩。
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from backend.config import settings
from backend.db import connect
from backend.models import ModelService
from backend.quiz import grade_subjective

ROOT = Path(__file__).resolve().parents[1]


def student_answer(raw):
    """主观题答案以 JSON 字符串入库。"""
    return json.loads(raw) if raw and raw.startswith('"') else (raw or "")


def credited(feedback):
    return [judgement["point"] for judgement in feedback.get("judgements", []) if judgement["hit"]]


def main():
    parser = argparse.ArgumentParser(description="主观题批改复核（本人答案与交错答案）")
    parser.add_argument("quiz_ids", nargs="+", help="练习 ID 或其前缀")
    args = parser.parse_args()
    with connect() as db:
        items = [dict(row) for quiz_id in args.quiz_ids for row in db.execute(
            "SELECT * FROM quiz_items WHERE quiz_id LIKE ? AND question_type IN ('short_answer', 'essay') AND student_answer IS NOT NULL ORDER BY quiz_id, seq",
            (quiz_id + "%",))]
    if len(items) < 2:
        raise SystemExit("至少需要 2 道已作答的主观题才能构造交错对照")
    models = ModelService()
    models.status()
    knowledge = SimpleNamespace(models=models)
    shift = len(items) // 2
    results = []
    for index, item in enumerate(items):
        other = items[(index + shift) % len(items)]
        points = json.loads(item["scoring_points"])
        own_score, _, own = grade_subjective(knowledge, item, student_answer(item["student_answer"]))
        swap_score, _, swap = grade_subjective(knowledge, item, student_answer(other["student_answer"]))
        results.append(dict(item_id=item["id"], quiz_id=item["quiz_id"], question_type=item["question_type"], prompt=item["prompt"], scoring_points=points,
                            max_score=item["max_score"], recorded_score=item["score"],
                            own=dict(score=own_score, credited=credited(own), judgements=own.get("judgements", []), analysis=own.get("analysis", "")),
                            swapped=dict(answer_from=other["id"], score=swap_score, credited=credited(swap), judgements=swap.get("judgements", []))))
        print(f"{item['prompt'][:20]:22s} 本人答案 {len(credited(own))}/{len(points)} 点 {own_score:g} 分；交错答案 {len(credited(swap))}/{len(points)} 点 {swap_score:g} 分")
    record = dict(
        created_at=datetime.now(timezone.utc).isoformat(),
        purpose="复核主观题批改：同一批答案用当前批改逻辑重批，并用交错配对的答案作负对照",
        data_source="数据库中已提交练习的主观题答案；练习 ID 见 quiz_ids。答案来源须在引用时说明（演示账号的答案由开发者撰写，不是真实学生作答）",
        quiz_ids=args.quiz_ids,
        code_sha256={"backend/quiz.py": hashlib.sha256((ROOT / "backend" / "quiz.py").read_bytes()).hexdigest()},
        model=dict(name=settings.chat_model, digest=models.model_digests.get(settings.chat_model, "")),
        items=results,
        summary=dict(items=len(results), points_total=sum(len(item["scoring_points"]) for item in results),
                     own_credited=sum(len(item["own"]["credited"]) for item in results),
                     own_full_score=sum(item["own"]["score"] >= item["max_score"] for item in results),
                     own_zero=sum(item["own"]["score"] <= 0 for item in results),
                     swapped_credited=sum(len(item["swapped"]["credited"]) for item in results),
                     swapped_nonzero=sum(item["swapped"]["score"] > 0 for item in results)))
    path = ROOT / "reports" / "raw" / f"quiz_grading_check_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(record["summary"], ensure_ascii=False), "→", path.relative_to(ROOT))


if __name__ == "__main__":
    main()
