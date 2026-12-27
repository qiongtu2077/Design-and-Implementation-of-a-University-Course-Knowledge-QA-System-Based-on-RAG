"""本地课程证据实验。按子命令执行，任何阶段都不改写首轮实验。"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import httpx

from .study_io import ROOT, Pending, configure, digest, journal, read, safe_run, write, write_csv

KEYWORD = "structure_bm25"
FUSION = "structure_hybrid"


# -------------------- 首轮数据和历史输入 -------------------- #
def source_files():
    """核对逐题文件、原始课程语料与规范化题集摘要。"""
    from backend.schemas import Dataset
    import hashlib
    summary = read(ROOT / "reports/正式实验摘要.json")
    entry, = [item for item in summary["inputs"] if item["kind"] == "experiment"]
    scored = ROOT / entry["path"]
    if not scored.is_file() or digest(scored) != entry["sha256"]:
        raise Pending(f"缺失或不匹配的原始结果：{scored}")
    corpus = {}
    for doc in summary["corpus"]:
        file = ROOT / "samples/real_corpus" / doc["document"]
        if not file.is_file() or digest(file) != doc["sha256"]:
            raise Pending(f"请检查原始课件 {file}")
        corpus[doc["document"]] = doc["sha256"]
    data = Dataset.model_validate(read(ROOT / "samples/real_dataset.json"))
    original = read(scored)
    sha = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    if len(corpus) != 10 or sha != summary["dataset"]["sha256"] or sha != original["dataset_sha256"]:
        raise ValueError("原始题集或语料与首轮摘要不符")
    return original, data, dict(dataset=sha, corpus=corpus, scored=entry["sha256"], models=original["config"])


def groups(original):
    """按题号对齐两个原始组，禁止通过行号合并或覆盖重复键。"""
    rows = {}
    for key in (KEYWORD, FUSION):
        group, = [group for group in original["groups"] if group["key"] == key]
        rows[key] = {item["sample_id"]: item for item in group["rows"]}
        if len(rows[key]) != len(group["rows"]):
            raise ValueError(f"组 {key} 有重复题号")
    if rows[KEYWORD].keys() != rows[FUSION].keys():
        raise ValueError("两组题号不同")
    return rows[KEYWORD], rows[FUSION]


def audit(run):
    """输出完整配对清单、初评与待复核项，保留人工意见独立文件。"""
    original, dataset, inputs = source_files()
    keyword, fused = groups(original)
    test = {s.id: s.model_dump() for s in dataset.samples if s.split == "test"}
    if test.keys() != keyword.keys():
        raise ValueError("测试集题号与导出不一致")
    pairs, issues = [], []
    counts = dict(total=len(fused), answerable=0, different=0, same_first=0, both_full=0,
                  repeated=0, repeated_slots=0, cross_page=0)
    for sid, right in fused.items():
        left = keyword[sid]
        if test[sid] != left["sample"] or test[sid] != right["sample"]:
            raise ValueError(f"原始题目不一致 {sid}")
        pairs.append(dict(sample_id=sid, keyword=left, fusion=right))
        if not right["sample"]["answerable"]:
            continue
        counts["answerable"] += 1
        counts["both_full"] += right["human_correctness"] == right["human_citation_support"] == 2
        evidence = right["retrieved"]
        repeated = len(evidence) - len({(e["document_name"], e["version"], e["heading"], e["text"]) for e in evidence})
        counts["repeated"] += repeated > 0
        counts["repeated_slots"] += repeated
        counts["cross_page"] += any(evidence[n-1]["page_start"] != evidence[n-1]["page_end"] for n in right["citations"])
        if left["human_correctness"] == right["human_correctness"]:
            continue
        counts["different"] += 1
        first = left["retrieved"][0]["id"] == right["retrieved"][0]["id"]
        counts["same_first"] += first
        issues.append(dict(sample_id=sid, question=right["sample"]["question"], same_first=first,
                           keyword_score=left["human_correctness"], fusion_score=right["human_correctness"],
                           keyword_answer=left["answer"], fusion_answer=right["answer"]))
    out = run / "audit"
    write(out / "inputs.json", inputs)
    write(out / "pairs.json", pairs)
    write(out / "summary.json", counts)
    if not (out / "review.csv").exists():
        write_csv(out / "review.csv", issues, [*issues[0], "error_stage", "source_quote", "opinion", "reviewer"])
    return counts


def replay_requests(keyword, fused):
    """核验两题四条原请求后，按实验约定生成六个冻结请求。"""
    from backend.models import answer_messages
    requests = {}
    for sid in ("Q110", "Q021"):
        a, b = keyword[sid], fused[sid]
        if a["sample"] != b["sample"] or a["messages"][0] != b["messages"][0] or not (a["guard"]["passed"] and b["guard"]["passed"]):
            raise ValueError(f"{sid} 历史门槛、题目或提示不一致")
        q = a["sample"]["question"]
        x, y = a["retrieved"], b["retrieved"]
        if len(x) != 5 or len(y) != 5:
            raise ValueError("候选条目缺失")
        if sid == "Q110":
            if any(x[i] != y[j] and (x[i]["id"], x[i]["text"]) != (y[j]["id"], y[j]["text"])
                   for i, j in [(0, 0), (1, 1), (3, 2), (4, 4)]):
                raise ValueError("交叉回放的共同证据不一致")
            orders = [x, [x[0], x[1], x[3], x[2], x[4]], [y[0], y[1], y[3], y[2], y[4]], y]
        else:
            if [(x[i]["id"], x[i]["text"]) for i in (0, 3, 1, 2, 4)] != [(e["id"], e["text"]) for e in y]:
                raise ValueError("纯顺序对照的证据发生变化")
            orders = [x, y]
        for pos, order in enumerate(orders, 1):
            evidence = [dict(e, number=n) for n, e in enumerate(order, 1)]
            messages = answer_messages(q, evidence)
            if pos in (1, len(orders)) and messages != (a if pos == 1 else b)["messages"]:
                raise ValueError(f"{sid} 消息构造器与历史原文不同，停止自动回放")
            requests[f"{sid}-{pos}"] = dict(question=q, messages=messages, evidence=evidence)
    return requests


# -------------------- 真实生成，不执行检索 -------------------- #
def replay(run, live):
    """逐次写入带来源的回答，校验请求和结果摘要后从未完成的轮次继续。"""
    from backend.models import ANSWER_OPTIONS, AnswerPlan, ModelService, ensure_ok, plan_answer
    from backend.qa import validate_citations
    original, _, inputs = source_files()
    if read(run / "audit/inputs.json") != inputs:
        raise ValueError("历史核对与本次输入不一致")
    requests = replay_requests(*groups(original))
    folder = run / "replay"
    config = original["config"]
    if any(config[key] != value for key, value in ANSWER_OPTIONS.items()):
        raise ValueError("原回答参数有变更")
    write(folder / "requests.json", requests)
    if not live:
        return dict(rebuilt=4, combinations=len(requests))
    model = ModelService()
    try:
        model.status()
        actual = model.model_digests.get(config["chat_model"])
        if not actual:
            raise Pending("本机未安装原回答模型")
        if actual != config["chat_digest"]:
            raise Pending("回答模型摘要有变化，无法按原环境重放")
        records, skipped = [], 0
        for sid, size in (("Q110", 4), ("Q021", 2)):
            for turn in range(3):
                for offset in range(size):
                    key = f"{sid}-{(offset + turn) % size + 1}"
                    request = requests[key]
                    payload = dict(model=config["chat_model"], stream=False, format=AnswerPlan.model_json_schema(),
                                   messages=request["messages"], options=ANSWER_OPTIONS, keep_alive="30s")
                    signature = digest([payload, actual, request["evidence"]])
                    name = f"{key}-{turn+1}"
                    path = folder / f"{name}.json"
                    if path.exists():
                        item = read(path)
                        if item["input"] != signature or digest(item["result"]) != item["sha256"]:
                            raise ValueError(f"{name} 结果不匹配")
                        records.append(item["result"])
                        skipped += 1
                        continue
                    started = time.perf_counter()
                    response = model.client.post("/api/chat", json=payload)
                    ensure_ok(response)
                    result = response.json()
                    if not result["done"] or result.get("done_reason") == "length":
                        raise RuntimeError(f"{name} 生成未完成")
                    generated = plan_answer(result["message"]["content"])
                    answer, citations, refused = validate_citations(generated, request["evidence"])
                    row = dict(name=name, combination=key, turn=turn+1, digest=actual, elapsed_ms=round((time.perf_counter()-started)*1000, 2),
                               response=result, answer=answer, refused=refused, citations=citations,
                               cited_ids=[request["evidence"][n-1]["id"] for n in citations])
                    write(path, dict(input=signature, sha256=digest(row), result=row))
                    records.append(row)
                    print(name, "拒答" if refused else "已回答", row["elapsed_ms"], flush=True)
        summary = {}
        for key in requests:
            rows = [row for row in records if row["combination"] == key]
            summary[key] = dict(count=len(rows), refused=sum(r["refused"] for r in rows),
                                unique_answers=list(dict.fromkeys(r["answer"] for r in rows)))
        write(folder / "results.json", summary)
        return dict(records=len(records), skipped=skipped, refused=sum(r["refused"] for r in records))
    finally:
        model.close()


# -------------------- 命令调度 -------------------- #
def main():
    """单次执行一个阶段并在批次清单写下状态和恢复依据。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["audit", "replay", "prepare", "probe", "compare", "worker", "review", "freeze", "verify", "check", "report", "sources"])
    parser.add_argument("--case", choices=["versions", "timing"])
    parser.add_argument("--batch")
    parser.add_argument("--action", choices=["prepare", "import", "seal"], default="prepare")
    parser.add_argument("--initial", action="store_true", help="独立保存模型初评，仅用于工程回归")
    parser.add_argument("--split", choices=["dev", "regression", "holdout"], default="dev")
    parser.add_argument("--parser", choices=["baseline", "tables"], default="baseline")
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    run = safe_run(args.run)
    directory = f"indexes/{args.parser}/data" if args.command in ("prepare", "probe", "worker") else "data"
    if args.command == "check":
        if not args.case or not re.fullmatch(r"\d{8}-\d{6}", args.batch or ""):
            parser.error("实机检查必须使用本轮独立时间标识和场景")
        if args.case == "versions":
            directory = f"checks/{args.batch}/data"
        else:
            from .study_batch import locked_plan
            args.parser = "tables" if locked_plan(run)["config"]["table_index"] else "baseline"
            directory = f"indexes/{args.parser}/data"
    configure(run, directory, tables=args.parser == "tables")
    action = " ".join(sys.argv[1:])
    try:
        if args.command == "sources":
            from .study_sources import source_report
            result = source_report(run)
        elif args.command == "report":
            from .study_report import report
            result = report(run)
        elif args.command in ("verify", "check"):
            from .study_verify import verify, check_versions, measure_stream
            if args.command == "verify":
                result = verify(run)
            else:
                task = check_versions if args.case == "versions" else measure_stream
                result = task(run, run / "checks" / args.batch)
        elif args.command == "review":
            from .study_review import prepare_review, import_review, seal_holdout
            if args.action == "seal":
                if args.split != "holdout":
                    raise ValueError("只能封存独立题")
                result = seal_holdout(run)
            elif args.action == "prepare":
                result = prepare_review(run, args.split)
            else:
                result = import_review(run, args.split, "initial.csv" if args.initial else "ratings.csv")
        elif args.command == "freeze":
            from .study_review import freeze
            result = freeze(run, args.initial)
        elif args.command in ("compare", "worker"):
            from .study_batch import compare, run_index
            result = compare(run, args.split) if args.command == "compare" else run_index(run, args.split, args.parser)
        elif args.command in ("prepare", "probe"):
            from .study_index import prepare_index, selection_probe
            _, dataset, inputs = source_files()
            result = prepare_index(run, args.parser, dataset, inputs) if args.command == "prepare" else selection_probe(run, dataset, args.parser)
        else:
            result = audit(run) if args.command == "audit" else replay(run, args.live)
    except (Pending, httpx.HTTPError, ValueError, RuntimeError) as exc:
        code = 3 if isinstance(exc, (Pending, httpx.HTTPError)) else 2 if isinstance(exc, ValueError) else 1
        journal(run, action, "pending" if code == 3 else "failed", {"reason": str(exc)})
        print(f"{run} | {exc}", file=sys.stderr)
        return code
    journal(run, action, "done", result)
    print(run, json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
