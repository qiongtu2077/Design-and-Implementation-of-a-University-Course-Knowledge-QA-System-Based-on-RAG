"""固定语料版本的检索对比实验、逐题结果表、在线评分回写与多维统计。"""
import csv
import hashlib
import io
import json
import statistics
import time
from collections import Counter, defaultdict
from contextlib import nullcontext
from pydantic import ValidationError
from .config import ROOT, settings
from .db import connect, dumps, insert_experiment_item, now
from .qa import REFUSAL, UNVERIFIED, build_evidence, refusal_reason, sufficiency, validate_citations, study_answer
from .evidence import organize
from .models import answer_messages
from .claims import answer_input
from .schemas import Dataset, ScoreItem
from .study import ExperimentSnapshot, STAGES, SELECTORS, config_signature, selected_stage, signature

GROUPS = [("fixed_vector", "固定分块 + 向量", "fixed", "vector"), ("structure_vector", "结构分块 + 向量", "structure", "vector"), ("structure_bm25", "结构分块 + BM25", "structure", "bm25"), ("structure_hybrid", "结构分块 + 融合检索", "structure", "hybrid")]
RERANK_GROUP = ("structure_hybrid_rerank", "结构分块 + 融合检索 + 重排序", "structure", "hybrid")
DIRECT = "direct_baseline"
LABELS = {key: label for key, label, _, _ in GROUPS + [RERANK_GROUP]} | {DIRECT: "直接问答基线（无检索）"}
ORDER = [key for key, *_ in GROUPS] + [RERANK_GROUP[0]]
JSON_FIELDS = ("sample", "retrieved", "citations", "messages", "timing", "guard", "trace")
LABELS.update(STAGES)


def demo_dataset():
    """读取明确标注为自编演示材料的数据集。"""
    return Dataset.model_validate_json((ROOT / "samples" / "dataset.json").read_text(encoding="utf-8"))


def relevant(chunk, references):
    """以文件、原始页码和原文短语映射有效证据。"""
    return any(chunk["document_name"] == ref.document_name and chunk["page_start"] <= ref.page <= chunk["page_end"] and "".join(ref.quote.split()) in "".join(chunk["text"].split()) for ref in references)


def validate_dataset(dataset, course_id, connection=None):
    """在运行前逐条确认标注原文实际存在于当前课程资料。"""
    with (connect() if connection is None else nullcontext(connection)) as db:
        pages = db.execute("SELECT d.name,p.number,p.text FROM pages p JOIN versions v ON p.version_id=v.id JOIN documents d ON d.id=v.document_id WHERE d.course_id=? AND d.current_version=v.version AND v.status='ready'", (course_id,)).fetchall()
    sources = {(row["name"], row["number"]): row["text"] for row in pages}
    for sample in dataset.samples:
        for reference in sample.references:
            if "".join(reference.quote.split()) not in "".join(sources.get((reference.document_name, reference.page), "").split()):
                raise ValueError(f"标注 {sample.id} 无法匹配原文：{reference.document_name} 第{reference.page}页 / {reference.quote}")


def active_groups(knowledge):
    """四组固定对照；启用并加载重排模型时追加第五组。"""
    return GROUPS + ([RERANK_GROUP] if settings.enable_rerank and knowledge.reranker is not None else [])


def freeze_experiment(db, knowledge, course_id, dataset, profile, generate):
    """冻结两种分块、已校验的版本和有序组别，杜绝运行中混入新版本。"""
    validate_dataset(dataset, course_id, db)
    chunks = {kind: knowledge.current_chunks(course_id, kind, db) for kind in ("fixed", "structure")}
    versions = [dict(row) for row in db.execute("""SELECT d.name,v.id,v.version,v.sha256 FROM documents d
        JOIN versions v ON v.document_id=d.id AND v.version=d.current_version
        WHERE d.course_id=? AND v.status='ready' ORDER BY d.name""", (course_id,))]
    if any({row["version_id"] for row in group} != {v["id"] for v in versions} for group in chunks.values()):
        raise ValueError("课程索引不完整，请核对资料版本")
    groups = active_groups(knowledge)
    if profile != "legacy":
        candidate = selected_stage(corpus={v["name"]: v["sha256"] for v in versions})
        if profile == "confirmation":
            if not generate or not settings.evidence_plan_path:
                raise ValueError("确认实验需要已冻结方案且必须生成回答")
            groups = [GROUPS[2], GROUPS[3], (candidate, STAGES[candidate], "structure", "hybrid")]
        else:
            groups = [(key, STAGES[key], "structure", "hybrid") for key in (STAGES if generate else SELECTORS)]
    return ExperimentSnapshot(chunks, versions, tuple(groups), profile, config_signature(), signature(versions))


def set_progress(experiment_id, stage, current, total):
    """记录实验当前阶段与进度。"""
    with connect() as db:
        db.execute("UPDATE experiments SET progress_stage=?,progress_current=?,progress_total=? WHERE id=?", (stage, current, total, experiment_id))


def mean(values):
    """空集合返回 None，避免把缺失数据当作 0。"""
    values = [value for value in values if value is not None]
    return statistics.mean(values) if values else None


# -------------------- 同一冻结候选池上的逐项对照 -------------------- #
def study_row(knowledge, sample, key, pool, timing, chat_model, generate_answers, cache=None):
    """使用线上选取、打包和生成代码，评测标注只参与事后核对。"""
    started = time.perf_counter()
    query = sample.question
    mode = "bm25" if key == "structure_bm25" else "hybrid"
    if mode == "bm25":
        candidates = [pool["items"][k] for k in pool["bm25"][:5]]
        evidence = build_evidence(candidates)
        trace = dict(actual_stage="legacy", chosen=[e["id"] for e in candidates], prepared=evidence, fallback="")
    else:
        evidence, trace = organize(pool, query, key)
        candidates = [pool["items"][k] for k in trace["chosen"]]
    timing = dict(timing, organize_ms=round((time.perf_counter()-started)*1000, 3))
    if mode == "bm25":
        timing.update(embed_ms=0, vector_ms=0, fusion_ms=0)
    latency = sum(timing.values())
    trace.update(stage=key, pool_key=signature([pool["strategy"], pool["hybrid"], query]),
                 candidates=pool["bm25"] if mode == "bm25" else pool["hybrid"], actual_input=[], citations=[])
    rank = next((i for i, c in enumerate(candidates, 1) if relevant(c, sample.references)), 0)
    row = dict(sample=sample.model_dump(), first_relevant_rank=rank, retrieval_ms=round(latency, 3), timing=timing,
               retrieved=candidates, trace=trace)
    if not generate_answers:
        return row
    # 只复用完全相同的输入及契约，同题的同一候选池之外不会共享生成结果。
    before = time.perf_counter()
    stage = trace["actual_stage"]
    check_schedule = stage != "legacy" and len(trace["parts"]["aspects"]) == 1
    passed, guard = sufficiency(evidence, mode, query, check_schedule=check_schedule)
    if stage in ("aspects", "sentences"):
        messages, _ = answer_input(query, evidence, trace["parts"]["aspects"], stage == "sentences")
        contract = stage
    else:
        messages = answer_messages(query, evidence)
        contract = "legacy"
    timing["guard_ms"] = round((time.perf_counter()-before)*1000, 3)
    trace["contract"] = contract
    trace["input_signature"] = signature([chat_model, messages, guard, contract, trace["pool_key"], trace["chosen"]])
    trace["body_signature"] = signature([(e["id"], e["text"]) for e in evidence])
    trace["prepared"] = evidence
    began = time.perf_counter()
    cached = cache.get(trace["input_signature"]) if cache is not None else None
    if cached is not None:
        trace["reused_from"], result = cached
        elapsed = 0
    else:
        result = study_answer(knowledge, query, evidence, chat_model, trace, mode)
        elapsed = round((time.perf_counter()-began)*1000, 3)
        if cache is not None:
            cache[trace["input_signature"]] = (key, result)
    if passed and result["messages"] != messages:
        raise ValueError("实际发送给模型的提示与冻结输入不一致")
    for e in evidence:
        e["cited"] = e["number"] in result["citations"]
    trace.update(actual_input=[e["id"] for e in evidence] if passed else [], citations=result["citations"],
                 answer_details=result["answer_details"], token_counts=result["token_counts"],
                 model_calls=int(passed and cached is None), generated_ms=elapsed)
    row.update({k: result[k] for k in ("answer", "refused", "citations", "messages", "tokens", "guard", "refusal_reason")})
    row["generation_ms"] = elapsed
    return row


def run_frozen_groups(knowledge, experiment_id, course_id, frozen, samples, vectors, embed_ms, generate):
    """同题一次召回后顺序运行对照组，逐题落盘并只保存一份完整候选。"""
    total = len(samples) * len(frozen.groups)
    for index, sample in enumerate(samples):
        timing = {"embed_ms": round(embed_ms[sample.id], 3)}
        pool = knowledge.candidate_pool(course_id, sample.question, snapshot=frozen.chunks["structure"],
                                        query_vector=vectors[sample.id], timings=timing)
        with connect() as db:
            db.execute("INSERT INTO experiment_candidates VALUES(?,?,?,?,?)",
                       (experiment_id, sample.id, "structure", frozen.digest, dumps(pool)))
        for offset, (key, label, _, _) in enumerate(frozen.groups):
            set_progress(experiment_id, label, index*len(frozen.groups)+offset, total)
            row = study_row(knowledge, sample, key, pool, timing, frozen.config["chat_model"], generate)
            with connect() as db:
                insert_experiment_item(db, experiment_id, key, index + 1, row)


# -------------------- 实验执行 -------------------- #
def run_experiment(knowledge, experiment_id, course_id, dataset, split, generate_answers, frozen):
    """在固定版本上记录逐题排名、Hit@5、MRR、耗时与可选生成结果，逐题写入结果表。"""
    # 一次实验固定回答模型，页面切换只影响之后创建的问答与实验。
    chat_model = frozen.config["chat_model"]
    try:
        samples = [sample for sample in dataset.samples if sample.split == split]
        if not samples:
            raise ValueError(f"数据集没有 {split} 样本")
        groups, snapshots = frozen.groups, frozen.chunks
        corpus = sorted({(chunk["document_id"], chunk["document_name"], chunk["version"], chunk["sha256"]) for chunk in snapshots["structure"]})
        direct_enabled = generate_answers and frozen.profile != "ablation"
        meta = dict(**frozen.header(), dataset=dataset.name, provenance=dataset.provenance, split=split, count=len(samples),
                    dataset_sha256=hashlib.sha256(dataset.model_dump_json().encode()).hexdigest(), corpus=corpus,
                    config=dict(embedding_model=settings.embed_model, chat_model=chat_model, chunk_size=settings.chunk_size,
                                chunk_overlap=settings.chunk_overlap, context_budget=settings.context_budget, top_k=5, rrf_k=60, seed=42, temperature=0,
                                min_similarity=settings.min_similarity, bm25_min_coverage=settings.bm25_min_coverage,
                                rerank=dict(enabled=RERANK_GROUP in groups, candidates=settings.rerank_candidates, model=getattr(knowledge.reranker, "name", None))),
                    timing="retrieval_ms 包含分词/查询嵌入/向量查询/融合（重排组含重排耗时）；使用预计算的同题查询向量时加回其实际生成耗时；不包含回答生成。"
                           "逐题 timing 记录分项：embed_ms 查询嵌入、bm25_ms 分词与 BM25 打分、vector_ms 向量查询、fusion_ms 排序与 RRF 融合、rerank_ms 交叉编码重排；"
                           "各组计时前已预热 BM25 索引，排除一次性建索引开销。",
                    generation_enabled=generate_answers, planned_groups=[label for _, label, _, _ in groups] + ([LABELS[DIRECT]] if direct_enabled else []),
                    groups=[], categories=[], direct_summary=None, scoring={})
        with connect() as db:
            db.execute("UPDATE experiments SET result=? WHERE id=?", (dumps(meta), experiment_id))
        # 同题共用查询向量控制变量；每个向量检索方案都计入同一次嵌入成本。
        vectors, embed_ms = {}, {}
        for index, sample in enumerate(samples):
            set_progress(experiment_id, "准备查询向量", index, len(samples))
            started = time.perf_counter()
            vectors[sample.id] = knowledge.models.embed([sample.question])[0]
            embed_ms[sample.id] = (time.perf_counter() - started) * 1000
        meta["config"].update(embedding_digest=knowledge.models.embedding_digest, chat_digest=knowledge.models.model_digests.get(chat_model, ""),
                              answer_contract="supported-claims-v1", num_ctx=8192, num_predict=700)
        with connect() as db:
            db.execute("UPDATE experiments SET result=? WHERE id=?", (dumps(meta), experiment_id))
        # 预热两种分块的 BM25 索引（结果缓存于服务内），使逐题计时只反映查询本身。
        for strategy in ("fixed", "structure"):
            knowledge.channel_scores(course_id, samples[0].question, strategy, keyword=True, semantic=False, snapshot=snapshots[strategy])
        if frozen.profile != "legacy":
            run_frozen_groups(knowledge, experiment_id, course_id, frozen, samples, vectors, embed_ms, generate_answers)
        for key, label, strategy, mode in (groups if frozen.profile == "legacy" else []):
            for index, sample in enumerate(samples):
                set_progress(experiment_id, label, index, len(samples))
                stages = {}
                hits, latency = knowledge.retrieve(course_id, sample.question, strategy, mode, query_vector=vectors[sample.id], snapshot=snapshots[strategy], rerank=key == RERANK_GROUP[0], timings=stages)
                rank = next((position for position, hit in enumerate(hits, 1) if relevant(hit, sample.references)), 0)
                timing = dict(embed_ms=round(embed_ms[sample.id], 3) if mode != "bm25" else 0, **{name: round(value, 3) for name, value in stages.items()})
                row = dict(sample=sample.model_dump(), first_relevant_rank=rank, retrieval_ms=round(latency + (embed_ms[sample.id] if mode != "bm25" else 0), 3), timing=timing,
                           retrieved=[dict(id=hit["id"], document_name=hit["document_name"], version=hit["version"], page_start=hit["page_start"], page_end=hit["page_end"],
                                           heading=hit["heading"], text=hit["text"], score=hit["score"], rerank_score=hit.get("rerank_score")) for hit in hits])
                if generate_answers:
                    evidence = build_evidence(hits)
                    started = time.perf_counter()
                    enough, guard = sufficiency(evidence, mode, sample.question)
                    answer, citations, refused, tokens, messages, reason = REFUSAL, [], True, 0, [], "guard"
                    if enough:
                        try:
                            generated, tokens, messages = knowledge.models.generate(sample.question, evidence, model=chat_model)
                            answer, citations, refused = validate_citations(generated, evidence)
                        except ValidationError:
                            answer = UNVERIFIED
                        reason = refusal_reason(answer, refused)
                    row.update(answer=answer, citations=citations, refused=refused, tokens=tokens, messages=messages, guard=guard, refusal_reason=reason,
                               generation_ms=round((time.perf_counter() - started) * 1000, 2))
                with connect() as db:
                    insert_experiment_item(db, experiment_id, key, index + 1, row)
            with connect() as db:
                db.execute("UPDATE experiments SET result=? WHERE id=?", (dumps(summarize(db, experiment_id)), experiment_id))
        if direct_enabled:
            for index, sample in enumerate(samples):
                set_progress(experiment_id, LABELS[DIRECT], index, len(samples))
                started = time.perf_counter()
                generated, tokens, messages = knowledge.models.generate(sample.question, [], direct=True, model=chat_model)
                row = dict(sample=sample.model_dump(), answer=generated.answer, refused=None, tokens=tokens, messages=messages, generation_ms=round((time.perf_counter() - started) * 1000, 2))
                with connect() as db:
                    insert_experiment_item(db, experiment_id, DIRECT, index + 1, row)
        with connect() as db:
            db.execute("UPDATE experiments SET status='completed',result=?,progress_stage='completed',progress_current=progress_total WHERE id=?", (dumps(summarize(db, experiment_id)), experiment_id))
    except Exception as error:
        with connect() as db:
            db.execute("UPDATE experiments SET status='failed',error=? WHERE id=?", (f"{type(error).__name__}: {error}", experiment_id))


# -------------------- 逐题结果与统计 -------------------- #
def parse_item(row, include_messages=True):
    """把逐题结果行还原为结构化字典。"""
    item = dict(row)
    trace = json.loads(item["trace"])
    item["answer_status"] = trace.get("answer_details", {}).get("status")
    for name in JSON_FIELDS:
        if name in ("messages", "trace") and not include_messages:
            item.pop(name, None)
            continue
        item[name] = trace if name == "trace" else json.loads(item[name])
    item["refused"] = None if item["refused"] is None else bool(item["refused"])
    item["generated"] = bool(item["generated"])
    item["hit"] = bool(item["rank"])
    item["reciprocal_rank"] = 1 / item["rank"] if item["rank"] else 0
    item["group"] = item.pop("group_key")
    item["review_pending"] = needs_scoring(item) and not fully_scored(item)
    return item


def is_bad(item):
    """失败案例：未命中、正确性或引用支持未满分、资料外问题未拒答。"""
    sample = item["sample"]
    if item["group"] == DIRECT:
        return (item["human_correctness"] is not None and item["human_correctness"] < 2) or (not sample["answerable"] and item["direct_refused"] == 0)
    if sample["answerable"] and not item["hit"]:
        return True
    if item["human_correctness"] is not None and item["human_correctness"] < 2:
        return True
    if item["human_citation_support"] is not None and item["human_citation_support"] < 2:
        return True
    return not sample["answerable"] and item["refused"] is False


def needs_scoring(item):
    """需要评分的结果：可回答题（被拒答时按规则记 0）、直接问答基线的资料外问题（判定是否拒答），
    以及未拒答且带引用的资料外回答（评引用支持）。已拒答的资料外问题没有可评的内容，不计入待评。"""
    if not item["generated"]:
        return False
    if item["sample"]["answerable"] or item["group"] == DIRECT:
        return True
    return item["refused"] is False and bool(item["citations"])


def fully_scored(row):
    """区分写过备注与真正评分齐全，直接组无需评引用。"""
    if row["sample"]["answerable"]:
        return row["human_correctness"] is not None and (row["group"] == DIRECT or row["refused"] or row["human_citation_support"] is not None)
    return row["direct_refused"] is not None if row["group"] == DIRECT else row["human_citation_support"] is not None


def metrics(rows, direct=False):
    """计算一组样本的检索、生成与人工评分指标。"""
    answerable = [row for row in rows if row["sample"]["answerable"]]
    outside = [row for row in rows if not row["sample"]["answerable"]]
    result = dict(count=len(rows), answerable_count=len(answerable), outside_count=len(outside))
    if not direct:
        result.update(hit_at_5=mean(row["hit"] for row in answerable), mrr=mean(row["reciprocal_rank"] for row in answerable), mean_retrieval_ms=mean(row["retrieval_ms"] for row in rows))
    generated = [row for row in rows if row["generated"]]
    if generated:
        result["partial_count"] = sum(r.get("answer_status") == "partial" for r in generated)
        result["pending_count"] = sum(needs_scoring(r) and not fully_scored(r) for r in generated)
        if not direct:
            complete = bool(answerable) and all(r["generated"] and fully_scored(r) for r in answerable)
            result["joint_full_count"] = sum(r["human_correctness"] == r["human_citation_support"] == 2 and not r["refused"]
                                              for r in answerable) if complete else None
        result.update(mean_generation_ms=mean(row["generation_ms"] for row in generated), mean_tokens=mean(row["tokens"] for row in generated))
        if not direct:
            result.update(outside_refusal_rate=mean(row["refused"] for row in outside if row["generated"]) if outside else None,
                          answerable_refusal_rate=mean(row["refused"] for row in answerable if row["generated"]) if answerable else None)
        else:
            judged = [row["direct_refused"] for row in outside if row["direct_refused"] is not None]
            result.update(outside_refusal_rate=mean(judged) if judged else None, outside_judged=len(judged))
    correctness = [row["human_correctness"] for row in answerable if row["human_correctness"] is not None]
    support = [row["human_citation_support"] for row in rows if row["human_citation_support"] is not None and row["refused"] is False]
    result.update(scored_count=len(correctness), correctness_mean=mean(correctness), correctness_rate=mean(correctness) / 2 if correctness else None,
                  correctness_full_rate=mean(value == 2 for value in correctness) if correctness else None,
                  citation_scored=len(support), citation_support_mean=mean(support), citation_support_rate=mean(support) / 2 if support else None,
                  citation_full_rate=mean(value == 2 for value in support) if support else None)
    return result


def summarize(db, experiment_id):
    """从逐题结果表重算全部聚合指标：分组、分题型、直接问答基线与评分来源。"""
    meta = json.loads(db.execute("SELECT result FROM experiments WHERE id=?", (experiment_id,)).fetchone()["result"] or "{}")
    rows = [parse_item(row, include_messages=False) for row in db.execute("SELECT * FROM experiment_items WHERE experiment_id=? ORDER BY seq", (experiment_id,))]
    by_group = defaultdict(list)
    for row in rows:
        by_group[row["group"]].append(row)
    labels = {g["key"]: g["label"] for g in meta["group_plan"]} if "group_plan" in meta else {key: LABELS[key] for key in ORDER}
    groups = [dict(key=key, label=labels[key], **metrics(by_group[key])) for key in labels if key in by_group]
    categories = []
    for key in [key for key in labels if key in by_group] + ([DIRECT] if DIRECT in by_group else []):
        per_category = defaultdict(list)
        for row in by_group[key]:
            per_category[row["sample"]["category"]].append(row)
        for category, members in per_category.items():
            categories.append(dict(group=key, label=LABELS[DIRECT] if key == DIRECT else labels[key], category=category, **metrics(members, direct=key == DIRECT)))
    scorers = Counter(row["scored_by"] for row in rows if row["scored_at"])
    gradable = [row for row in rows if needs_scoring(row)]
    meta.update(groups=groups, categories=categories, direct_summary=dict(key=DIRECT, label=LABELS[DIRECT], **metrics(by_group[DIRECT], direct=True)) if DIRECT in by_group else None,
                scoring=dict(gradable=len(gradable), scored=sum(1 for row in gradable if fully_scored(row)), scorers=dict(scorers),
                             provenance="；".join(f"{name or '未署名'}：{count} 条" for name, count in scorers.items()) or "尚无评分"))
    return meta


def experiment_items(experiment_id, group=None, bad=False, include_messages=False, sample_id=None):
    """按需读取单次实验逐题结果，可按组别过滤或只看失败案例。"""
    query, parameters = "SELECT * FROM experiment_items WHERE experiment_id=?", [experiment_id]
    if group:
        query += " AND group_key=?"
        parameters.append(group)
    if sample_id:
        query += " AND sample_id=?"
        parameters.append(sample_id)
    with connect() as db:
        rows = [parse_item(row, include_messages) for row in db.execute(query + " ORDER BY seq,group_key", parameters)]
        meta = json.loads(db.execute("SELECT result FROM experiments WHERE id=?", (experiment_id,)).fetchone()["result"])
    order = [g["key"] for g in meta["group_plan"]] if "group_plan" in meta else ORDER
    rank = {key: index for index, key in enumerate(order + [DIRECT])}
    rows.sort(key=lambda row: (rank.get(row["group"], 99), row["seq"]))
    for row in rows:
        row["bad"] = is_bad(row)
    return [row for row in rows if row["bad"]] if bad else rows


def full_export(experiment_id):
    """导出完整 JSON：摘要 + 每组逐题 rows + 直接问答基线 rows（兼容 v1 结构）。"""
    with connect() as db:
        meta = summarize(db, experiment_id)
        if meta.get("profile", "legacy") != "legacy":
            meta["pools"] = {r["sample_id"]: json.loads(r["pool"]) for r in db.execute(
                "SELECT sample_id,pool FROM experiment_candidates WHERE experiment_id=?", (experiment_id,))}
        meta["score_revisions"] = [dict(r) for r in db.execute(
            "SELECT * FROM experiment_score_history WHERE experiment_id=? ORDER BY id", (experiment_id,))]
    rows = experiment_items(experiment_id, include_messages=True)
    for group in meta["groups"]:
        group["rows"] = [row for row in rows if row["group"] == group["key"]]
    direct = [row for row in rows if row["group"] == DIRECT]
    if direct:
        meta["direct_baseline"] = direct
    return meta


CSV_COLUMNS = ["group", "sample_id", "split", "category", "question", "answerable", "reference_answer", "rank", "retrieval_ms", "answer", "refused",
               "human_correctness_0_1_2", "human_citation_support_0_1_2", "direct_refused_0_1", "human_notes", "scored_by"]


def export_csv(experiment_id):
    """导出带评分栏的 CSV；已有评分一并写出，便于离线修改后回导。"""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(CSV_COLUMNS)
    for row in experiment_items(experiment_id):
        sample = row["sample"]
        writer.writerow([row["group"], sample["id"], sample["split"], sample["category"], sample["question"], sample["answerable"], sample["reference_answer"],
                         row["rank"] if row["group"] != DIRECT else "", row["retrieval_ms"] if row["group"] != DIRECT else "", row["answer"],
                         "" if row["refused"] is None else row["refused"], "" if row["human_correctness"] is None else row["human_correctness"],
                         "" if row["human_citation_support"] is None else row["human_citation_support"], "" if row["direct_refused"] is None else row["direct_refused"],
                         row["human_notes"], row["scored_by"]])
    return "﻿" + output.getvalue()


# -------------------- 评分回写 -------------------- #
def update_scores(experiment_id, items, scorer):
    """逐题写回评分（未出现字段保持原值），记录评分来源并重算聚合指标。"""
    keys = [(item.group, item.sample_id) for item in items]
    if len(set(keys)) != len(keys):
        raise ValueError("同批评分中存在重复组别和题号")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        for item in items:
            row = db.execute("""SELECT id,generated,group_key,human_correctness,human_citation_support,direct_refused,human_notes,scored_by
                                FROM experiment_items WHERE experiment_id=? AND group_key=? AND sample_id=?""",
                             (experiment_id, item.group, item.sample_id)).fetchone()
            if not row:
                raise ValueError(f"评分对应的样本不存在：{item.group} / {item.sample_id}")
            fields = {name: getattr(item, name) for name in item.model_fields_set - {"group", "sample_id"}}
            if not fields:
                continue
            if not row["generated"]:
                raise ValueError("该实验未生成回答，只能统计检索指标，无法进行回答评分")
            if row["group_key"] == DIRECT and fields.get("human_citation_support") is not None:
                raise ValueError("直接问答基线没有引用，不能评定引用支持")
            if row["group_key"] != DIRECT and fields.get("direct_refused") is not None:
                raise ValueError("direct_refused 仅用于直接问答基线")
            if "human_notes" in fields and fields["human_notes"] is None:
                fields["human_notes"] = ""
            previous = {name: row[name] for name in ("human_correctness", "human_citation_support", "direct_refused", "human_notes", "scored_by")}
            updated = dict(previous, **fields, scored_by=scorer or "")
            if previous == updated:
                continue
            fields.update(scored_by=scorer or "", scored_at=now())
            db.execute("""INSERT INTO experiment_score_history(experiment_id,group_key,sample_id,before_json,after_json,scorer,reason,created_at)
                          VALUES(?,?,?,?,?,?,?,?)""", (experiment_id, item.group, item.sample_id, dumps(previous), dumps(updated),
                                                      fields["scored_by"], fields.get("human_notes") or "更新评分", fields["scored_at"]))
            db.execute(f"UPDATE experiment_items SET {','.join(f'{name}=?' for name in fields)} WHERE id=?", (*fields.values(), row["id"]))
        result = summarize(db, experiment_id)
        db.execute("UPDATE experiments SET result=? WHERE id=?", (dumps(result), experiment_id))
    return result


def parse_score(value, allowed, line, name):
    """解析评分单元格：空白表示不修改，数值须在允许范围内。"""
    value = (value or "").strip()
    if not value:
        return None, False
    try:
        number = int(float(value))
    except (ValueError, OverflowError):
        raise ValueError(f"第 {line} 行 {name} 不是有效数字：{value}") from None
    if number not in allowed or float(value) != number:
        raise ValueError(f"第 {line} 行 {name} 只能为 {'/'.join(map(str, allowed))}：{value}")
    return number, True


def import_scores(experiment_id, content, scorer):
    """回导离线评分 CSV（支持 UTF-8/GBK），按 group + sample_id 校验并回写。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("评分 CSV 需为 UTF-8 或 GBK 编码")
    reader = csv.DictReader(io.StringIO(text))
    columns = set(reader.fieldnames or [])
    if not {"group", "sample_id"} <= columns:
        raise ValueError("评分 CSV 缺少 group 或 sample_id 列，请使用系统导出的评分表")
    names = dict(human_correctness=("human_correctness_0_1_2", "human_correctness"), human_citation_support=("human_citation_support_0_1_2", "human_citation_support"),
                 direct_refused=("direct_refused_0_1", "direct_refused"))
    items = []
    for line, record in enumerate(reader, 2):
        values = {}
        for field, candidates in names.items():
            column = next((name for name in candidates if name in columns), None)
            if column:
                number, present = parse_score(record.get(column), (0, 1) if field == "direct_refused" else (0, 1, 2), line, column)
                if present:
                    values[field] = number
        if (record.get("human_notes") or "").strip():
            values["human_notes"] = record["human_notes"].strip()
        if values:
            items.append(ScoreItem(group=record["group"], sample_id=record["sample_id"], **values))
    if not items:
        raise ValueError("CSV 中没有填写任何评分")
    return update_scores(experiment_id, items, scorer), len(items)
