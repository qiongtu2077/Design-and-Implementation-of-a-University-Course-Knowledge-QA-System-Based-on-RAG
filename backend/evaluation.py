"""固定语料版本的四组检索实验与人工评分导出。"""
import hashlib
import json
import statistics
import time
from .config import ROOT, settings
from .db import connect, dumps
from .qa import validate_citations, REFUSAL
from .schemas import Dataset

GROUPS = [("fixed_vector", "固定分块 + 向量", "fixed", "vector"), ("structure_vector", "结构分块 + 向量", "structure", "vector"), ("structure_bm25", "结构分块 + BM25", "structure", "bm25"), ("structure_hybrid", "结构分块 + 融合检索", "structure", "hybrid")]


def demo_dataset():
    """读取明确标注为自编演示材料的数据集。"""
    return Dataset.model_validate_json((ROOT / "samples" / "dataset.json").read_text(encoding="utf-8"))


def relevant(chunk, references):
    """以文件、原始页码和原文短语映射有效证据。"""
    return any(chunk["document_name"] == ref.document_name and chunk["page_start"] <= ref.page <= chunk["page_end"] and "".join(ref.quote.split()) in "".join(chunk["text"].split()) for ref in references)


def validate_dataset(dataset, course_id):
    """在运行前逐条确认标注原文实际存在于当前课程资料。"""
    with connect() as db:
        pages = db.execute("SELECT d.name,p.number,p.text FROM pages p JOIN versions v ON p.version_id=v.id JOIN documents d ON d.id=v.document_id WHERE d.course_id=? AND d.current_version=v.version AND v.status='ready'", (course_id,)).fetchall()
    sources = {(row["name"], row["number"]): row["text"] for row in pages}
    for sample in dataset.samples:
        for reference in sample.references:
            if "".join(reference.quote.split()) not in "".join(sources.get((reference.document_name, reference.page), "").split()):
                raise ValueError(f"标注 {sample.id} 无法匹配原文：{reference.document_name} 第{reference.page}页 / {reference.quote}")


def run_experiment(knowledge, experiment_id, course_id, dataset, split, generate_answers):
    """在固定版本上记录逐题排名、Hit@5、MRR、耗时与可选生成结果。"""
    # 一次实验固定回答模型，页面切换只影响之后创建的问答与实验。
    chat_model = settings.chat_model
    try:
        samples = [sample for sample in dataset.samples if sample.split == split]
        if not samples:
            raise ValueError(f"数据集没有 {split} 样本")
        snapshots = {strategy: knowledge.current_chunks(course_id, strategy) for strategy in ("fixed", "structure")}
        corpus = sorted({(chunk["document_id"], chunk["document_name"], chunk["version"], chunk["sha256"]) for chunk in snapshots["structure"]})
        result = dict(dataset=dataset.name, provenance=dataset.provenance, split=split, count=len(samples),
                      dataset_sha256=hashlib.sha256(dataset.model_dump_json().encode()).hexdigest(), corpus=corpus,
                      config=dict(embedding_model=settings.embed_model, chat_model=chat_model, chunk_size=settings.chunk_size,
                                  chunk_overlap=settings.chunk_overlap, context_budget=settings.context_budget, top_k=5, rrf_k=60, seed=42, temperature=0),
                      timing="retrieval_ms 包含分词/查询嵌入/向量查询/融合；使用预计算的同题查询向量时加回其实际生成耗时；不包含回答生成。", groups=[], generation_enabled=generate_answers)
        # 同题共用查询向量控制变量；每个向量检索方案都计入同一次嵌入成本。
        vectors, embed_ms = {}, {}
        for sample in samples:
            started = time.perf_counter()
            vectors[sample.id] = knowledge.models.embed([sample.question])[0]
            embed_ms[sample.id] = (time.perf_counter() - started) * 1000
        result["config"].update(embedding_digest=knowledge.models.embedding_digest,
                                 chat_digest=knowledge.models.model_digests.get(chat_model, ""),
                                 answer_contract="supported-claims-v1", num_ctx=8192, num_predict=700)
        for key, label, strategy, mode in GROUPS:
            rows = []
            for sample in samples:
                hits, latency = knowledge.retrieve(course_id, sample.question, strategy, mode, query_vector=vectors[sample.id], snapshot=snapshots[strategy])
                rank = next((index for index, hit in enumerate(hits, 1) if relevant(hit, sample.references)), 0)
                row = dict(sample=sample.model_dump(), first_relevant_rank=rank, hit=bool(rank), reciprocal_rank=1 / rank if rank else 0,
                           retrieval_ms=round(latency + (embed_ms[sample.id] if mode != "bm25" else 0), 3),
                           retrieved=[dict(id=hit["id"], document_name=hit["document_name"], version=hit["version"], page_start=hit["page_start"], page_end=hit["page_end"], text=hit["text"], score=hit["score"]) for hit in hits],
                           human_correctness=None, human_citation_support=None, human_notes="")
                if generate_answers:
                    evidence, used = [], 0
                    for hit in hits:
                        if settings.context_budget - used < 80:
                            break
                        text = hit["text"][:settings.context_budget - used]
                        evidence.append(dict(hit, text=text, number=len(evidence) + 1))
                        used += len(text)
                    started = time.perf_counter()
                    if evidence and (mode == "bm25" or max(hit["semantic_score"] for hit in evidence) >= settings.min_similarity):
                        generated, tokens, messages = knowledge.models.generate(sample.question, evidence, model=chat_model)
                        answer, citations, refused = validate_citations(generated, evidence)
                    else:
                        answer, citations, refused, tokens, messages = REFUSAL, [], True, 0, []
                    row.update(answer=answer, citations=citations, refused=refused, tokens=tokens, messages=messages, generation_ms=round((time.perf_counter() - started) * 1000, 2))
                rows.append(row)
            answerable = [row for row in rows if row["sample"]["answerable"]]
            outside = [row for row in rows if not row["sample"]["answerable"]]
            summary = dict(key=key, label=label, hit_at_5=statistics.mean(row["hit"] for row in answerable) if answerable else None,
                           mrr=statistics.mean(row["reciprocal_rank"] for row in answerable) if answerable else None,
                           mean_retrieval_ms=statistics.mean(row["retrieval_ms"] for row in rows), answerable_count=len(answerable), outside_count=len(outside), rows=rows)
            if generate_answers:
                summary["outside_refusal_rate"] = statistics.mean(row["refused"] for row in outside) if outside else None
            result["groups"].append(summary)
            with connect() as db:
                db.execute("UPDATE experiments SET result=? WHERE id=?", (dumps(result), experiment_id))
        if generate_answers:
            direct = []
            for sample in samples:
                started = time.perf_counter()
                generated, tokens, messages = knowledge.models.generate(sample.question, [], direct=True, model=chat_model)
                direct.append(dict(sample=sample.model_dump(), answer=generated.answer, refused=None, tokens=tokens, messages=messages,
                                   generation_ms=round((time.perf_counter() - started) * 1000, 2), human_correctness=None, human_citation_support=None, human_notes=""))
            result["direct_baseline"] = direct
        with connect() as db:
            db.execute("UPDATE experiments SET status='completed',result=? WHERE id=?", (dumps(result), experiment_id))
    except Exception as error:
        with connect() as db:
            db.execute("UPDATE experiments SET status='failed',error=? WHERE id=?", (f"{type(error).__name__}: {error}", experiment_id))
