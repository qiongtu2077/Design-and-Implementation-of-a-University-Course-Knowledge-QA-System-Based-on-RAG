"""分块长度消融：同一课程资料与数据集上，以不同 chunk_size 重新分块，评测四组检索的 Hit@5、MRR 与上下文冗余度。

不改动线上知识库：重新解析当前已发布版本的原始文件，在内存中分块、嵌入（复用持久嵌入缓存）并检索；
向量检索用与 Qdrant 相同的余弦相似度精确计算，BM25 与 RRF 直接调用系统实现。
运行前会校验：按系统当前参数（默认 600/100）重新分块的结果必须与知识库中已索引的片段完全一致，
以保证消融对照与正式实验使用同一套分块算法。

用法：
    uv run python -m scripts.chunk_ablation --course-code CN-REAL --dataset samples/real_dataset.json --split test
"""
import argparse
import hashlib
import json
import statistics
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from backend.config import ROOT, settings
from backend.db import connect, initialize
from backend.evaluation import GROUPS, relevant, validate_dataset
from backend.models import ModelService
from backend.parsing import chunk_pages, index_text, parse_document
from backend.retrieval import LuceneBM25, reciprocal_rank_fusion, tokenize
from backend.schemas import Dataset

TOP_K, CANDIDATES, RRF_K = 5, 20, 60


def load_course(code):
    """读取课程及其当前已发布的资料版本。"""
    with connect() as db:
        course = db.execute("SELECT id,name,code FROM courses WHERE code=?", (code,)).fetchone()
        if not course:
            raise SystemExit(f"找不到课程代码 {code}")
        versions = db.execute("""SELECT v.id,v.path,v.sha256,v.version,d.id document_id,d.name document_name FROM versions v JOIN documents d ON d.id=v.document_id
            WHERE d.course_id=? AND d.current_version=v.version AND v.status='ready' ORDER BY d.created_at""", (course["id"],)).fetchall()
        stored = db.execute("""SELECT c.id,c.strategy,c.text,c.page_start,c.page_end,d.name document_name FROM chunks c JOIN versions v ON v.id=c.version_id
            JOIN documents d ON d.id=v.document_id WHERE d.course_id=? AND d.current_version=v.version AND v.status='ready'""", (course["id"],)).fetchall()
    if not versions:
        raise SystemExit("课程没有已发布的资料")
    return dict(course), [dict(row) for row in versions], [dict(row) for row in stored]


def signature(chunk, strategy):
    """片段身份：资料、策略、页码范围与正文。"""
    return (chunk["document_name"], strategy, chunk["page_start"], chunk["page_end"], chunk["text"])


def build_chunks(parsed, strategy, size, overlap, stored_ids):
    """按给定长度为全部资料分块；与已索引片段一致时沿用其 ID（同分时的排序与系统一致）。"""
    chunks = []
    for document_name, pages in parsed:
        for index, chunk in enumerate(chunk_pages(pages, strategy, size, overlap)):
            chunk = dict(chunk, document_name=document_name, strategy=strategy)
            key = signature(chunk, strategy)
            chunk["id"] = stored_ids.get(key) or hashlib.sha1(f"{size}|{overlap}|{key}".encode()).hexdigest()
            chunks.append(chunk)
    return chunks


def embed_all(models, texts, batch=8):
    """批量嵌入（命中缓存的文本不再推理），返回按行单位化的矩阵。"""
    vectors = []
    for start in range(0, len(texts), batch):
        vectors.extend(models.embed(texts[start:start + batch]))
    matrix = np.asarray(vectors, dtype=np.float32)
    return matrix / np.linalg.norm(matrix, axis=1, keepdims=True)


def rankings(question, query, chunks, matrix, bm25):
    """计算一题的向量、BM25 与 RRF 三种排名（各取前 20，与系统检索参数一致）。"""
    ids = [chunk["id"] for chunk in chunks]
    cosine = matrix @ query
    order = sorted(range(len(ids)), key=lambda index: (-float(cosine[index]), ids[index]))[:CANDIDATES]
    vector_rank = [ids[index] for index in order]
    scores = bm25.get_scores(tokenize(question))
    keyword = {ids[index]: float(score) for index, score in enumerate(scores) if score > 0}
    keyword_rank = sorted(keyword, key=lambda key: (-keyword[key], key))[:CANDIDATES]
    hybrid_rank, _ = reciprocal_rank_fusion([keyword_rank, vector_rank], k=RRF_K)
    return dict(vector=vector_rank, bm25=keyword_rank, hybrid=hybrid_rank)


def evaluate(samples, top, references):
    """命中率、MRR、Top-5 上下文长度与冗余度（非相关片段字符占比）。"""
    answerable = [sample for sample in samples if sample.answerable]
    ranks, context, redundancy = [], [], []
    for sample in answerable:
        hits = top[sample.id]
        flags = [relevant(hit, references[sample.id]) for hit in hits]
        ranks.append(next((position for position, flag in enumerate(flags, 1) if flag), 0))
        total = sum(len(hit["text"]) for hit in hits)
        noise = sum(len(hit["text"]) for hit, flag in zip(hits, flags) if not flag)
        context.append(total)
        redundancy.append(noise / total if total else 0)
    return dict(answerable_count=len(answerable), hit_at_5=statistics.mean(rank > 0 for rank in ranks), mrr=statistics.mean(1 / rank if rank else 0 for rank in ranks),
                mean_context_chars=statistics.mean(context), redundancy_rate=statistics.mean(redundancy)), ranks


def main():
    """运行消融并写出带来源信息的 JSON 结果。"""
    parser = argparse.ArgumentParser(description="分块长度消融实验")
    parser.add_argument("--course-code", required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--split", choices=["dev", "test", "all"], default="test")
    parser.add_argument("--sizes", type=int, nargs="+", default=[300, 600, 1000])
    parser.add_argument("--overlap", type=int, default=settings.chunk_overlap, help="各长度共用的重叠字符数（单变量对照）")
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "raw")
    args = parser.parse_args()

    initialize()
    dataset = Dataset.model_validate_json(args.dataset.read_text(encoding="utf-8"))
    course, versions, stored = load_course(args.course_code)
    validate_dataset(dataset, course["id"])
    samples = [sample for sample in dataset.samples if args.split == "all" or sample.split == args.split]
    references = {sample.id: sample.references for sample in samples}
    print(f"课程 {course['name']}（{course['code']}）· {len(versions)} 份资料 · {len(samples)} 题（{args.split}）", flush=True)

    started = time.perf_counter()
    parsed = [(version["document_name"], parse_document(settings.data_dir / version["path"]).pages) for version in versions]
    stored_ids = {signature(chunk, chunk["strategy"]): chunk["id"] for chunk in stored}
    # 复现校验：系统当前参数下重新分块须与已索引片段逐条一致。
    reproduced = {}
    for strategy in ("fixed", "structure"):
        rebuilt = Counter(signature(chunk, strategy) for chunk in build_chunks(parsed, strategy, settings.chunk_size, settings.chunk_overlap, stored_ids))
        indexed = Counter(signature(chunk, strategy) for chunk in stored if chunk["strategy"] == strategy)
        reproduced[strategy] = rebuilt == indexed
    if not all(reproduced.values()):
        raise SystemExit(f"重新分块与已索引片段不一致：{reproduced}，请确认资料未在解析后更新、且使用当前代码重新处理过")
    print(f"复现校验通过：chunk_size={settings.chunk_size}/overlap={settings.chunk_overlap} 下与知识库片段一致", flush=True)

    models = ModelService()
    try:
        queries = embed_all(models, [sample.question for sample in samples])
        query_of = {sample.id: queries[index] for index, sample in enumerate(samples)}
        results, per_sample = [], {}
        for size in args.sizes:
            print(f"chunk_size={size}：分块与嵌入…", flush=True)
            strategies = {}
            for strategy in ("fixed", "structure"):
                chunks = build_chunks(parsed, strategy, size, args.overlap, stored_ids)
                texts = [index_text(chunk, strategy) for chunk in chunks]
                strategies[strategy] = dict(chunks=chunks, matrix=embed_all(models, texts), bm25=LuceneBM25([tokenize(text) for text in texts]),
                                            stats=dict(count=len(chunks), mean_chars=statistics.mean(len(chunk["text"]) for chunk in chunks),
                                                       cross_page=sum(chunk["page_end"] > chunk["page_start"] for chunk in chunks)))
            groups = []
            for key, label, strategy, mode in GROUPS:
                data = strategies[strategy]
                by_id = {chunk["id"]: chunk for chunk in data["chunks"]}
                top = {sample.id: [by_id[item] for item in rankings(sample.question, query_of[sample.id], data["chunks"], data["matrix"], data["bm25"])[mode][:TOP_K]] for sample in samples}
                summary, ranks = evaluate(samples, top, references)
                groups.append(dict(key=key, label=label, **summary))
                per_sample[f"{size}/{key}"] = dict(zip([sample.id for sample in samples if sample.answerable], ranks))
                print(f"  {label}: Hit@5={summary['hit_at_5']:.3f} MRR={summary['mrr']:.3f} 上下文={summary['mean_context_chars']:.0f} 字 冗余={summary['redundancy_rate']:.3f}", flush=True)
            results.append(dict(chunk_size=size, overlap=args.overlap, chunks={strategy: data["stats"] for strategy, data in strategies.items()}, groups=groups))
        output = dict(
            kind="chunk_size_ablation", created_at=datetime.now(timezone.utc).isoformat(), course=dict(name=course["name"], code=course["code"]),
            dataset=dataset.name, provenance=dataset.provenance, split=args.split, count=len(samples),
            dataset_sha256=hashlib.sha256(dataset.model_dump_json().encode()).hexdigest(),
            corpus=[dict(document_name=version["document_name"], version=version["version"], sha256=version["sha256"]) for version in versions],
            config=dict(embedding_model=settings.embed_model, embedding_digest=models.embedding_digest, sizes=args.sizes, overlap=args.overlap, top_k=TOP_K,
                        candidates=CANDIDATES, rrf_k=RRF_K, reproduced_at=dict(chunk_size=settings.chunk_size, overlap=settings.chunk_overlap, **reproduced)),
            definitions=dict(hit_at_5="可回答问题中，前 5 个片段含标注原文（文件、页码与原文短语均匹配）的比例",
                             mrr="首个相关片段名次的倒数均值，未命中计 0",
                             mean_context_chars="前 5 个片段的总字符数（送入生成前、未按上下文预算截断）",
                             redundancy_rate="前 5 个片段中不含标注原文的片段字符占比，越低表示上下文越精炼"),
            note="标注原文须完整落在单个片段内才算命中；较短分块可能把长原文切开，判定偏严，论文中需说明。",
            elapsed_s=round(time.perf_counter() - started, 1), results=results, per_sample_rank=per_sample)
        args.output.mkdir(parents=True, exist_ok=True)
        path = args.output / f"chunk_ablation_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写出 {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}", flush=True)
    finally:
        models.close()


if __name__ == "__main__":
    main()
