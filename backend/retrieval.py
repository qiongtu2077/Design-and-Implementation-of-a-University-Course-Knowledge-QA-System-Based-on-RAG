"""版本隔离的向量索引、BM25 检索、倒数排名融合、可选重排序与检索诊断。"""
import logging
import math
import re
import threading
import time
from collections import defaultdict
import jieba
from qdrant_client import QdrantClient, models
from rank_bm25 import BM25Okapi
from .config import settings
from .db import connect, dumps, uid
from .parsing import DocumentError, chunk_pages, index_text, parse_document

jieba.setLogLevel(logging.WARNING)
COLLECTION = "course_chunks"


def tokenize(text):
    """对中英文课程术语进行统一分词并去除纯标点。"""
    return [word.lower() for word in jieba.lcut(text) if re.search(r"[\w一-鿿]", word)]


def reciprocal_rank_fusion(rankings, k=60):
    """按 RRF 累加各排名贡献，不混用不同算法的原始分数。"""
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, item_id in enumerate(ranking, 1):
            scores[item_id] += 1 / (k + rank)
    return sorted(scores, key=lambda item_id: (-scores[item_id], item_id)), dict(scores)


class LuceneBM25(BM25Okapi):
    """BM25 采用 Lucene/Elasticsearch 的非负 IDF：log(1 + (N - n + 0.5) / (n + 0.5))。

    经典 Okapi IDF 在小语料（如仅 2 个片段）中会出现 0 或负值，使命中关键词的片段得分为 0 而被丢弃。
    """

    def _calc_idf(self, nd):
        """为每个词项计算非负 IDF。"""
        for word, frequency in nd.items():
            self.idf[word] = math.log(1 + (self.corpus_size - frequency + 0.5) / (frequency + 0.5))


class KnowledgeService:
    """管理持久化 Qdrant 索引和可复现的检索流程。"""

    def __init__(self, model_service, vector_path=None, reranker=None):
        """初始化本地向量库，使用锁串行访问同一客户端。"""
        self.models = model_service
        self.reranker = reranker
        self.lock = threading.RLock()
        self.bm25_indexes = {}
        self.progress_at = {}
        self.vectors = QdrantClient(path=str(vector_path or settings.data_dir / "vectors"), force_disable_check_same_thread=True)
        if not self.vectors.collection_exists(COLLECTION):
            self.vectors.create_collection(COLLECTION, vectors_config=models.VectorParams(size=settings.vector_size, distance=models.Distance.COSINE))

    # -------------------- 资料解析与索引生命周期 -------------------- #
    def set_progress(self, version_id, stage, current, total, force=False):
        """节流写入处理进度，供前端展示进度条。"""
        moment = time.perf_counter()
        if not force and moment - self.progress_at.get(version_id, 0) < 0.4 and current < total:
            return
        self.progress_at[version_id] = moment
        with connect() as db:
            db.execute("UPDATE versions SET progress_stage=?,progress_current=?,progress_total=? WHERE id=?", (stage, current, total, version_id))

    def process(self, version_id):
        """解析并构建两种分块索引；全部成功后原子切换当前资料版本，失败不影响旧版。"""
        started = time.perf_counter()
        with connect() as db:
            version = db.execute("SELECT * FROM versions WHERE id=?", (version_id,)).fetchone()
            db.execute("UPDATE versions SET status='processing',error=NULL,warnings='[]',details='{}',progress_stage='parsing',progress_current=0,progress_total=0 WHERE id=?", (version_id,))
        try:
            # 新版本以 data_dir 相对路径保存，兼容 v1 记录的绝对路径。
            parsed = parse_document(settings.data_dir / version["path"], progress=lambda current, total: self.set_progress(version_id, "parsing", current, total))
            pages = parsed.pages
            chunks = []
            for strategy in ("fixed", "structure"):
                chunks.extend(dict(chunk, id=uid(), strategy=strategy) for chunk in chunk_pages(pages, strategy, settings.chunk_size, settings.chunk_overlap))
            self.set_progress(version_id, "embedding", 0, len(chunks), force=True)
            # 每批 4 个片段单独加锁调用嵌入接口，长文档建索引期间前台提问可在批次间插入执行。
            for start in range(0, len(chunks), 4):
                batch = chunks[start:start + 4]
                embeddings = self.models.embed([index_text(chunk, chunk["strategy"]) for chunk in batch])
                points = [models.PointStruct(id=chunk["id"], vector=vector, payload={"version_id": version_id, "strategy": chunk["strategy"]}) for chunk, vector in zip(batch, embeddings, strict=True)]
                with self.lock:
                    self.vectors.upsert(COLLECTION, points=points, wait=True)
                self.set_progress(version_id, "embedding", min(start + 4, len(chunks)), len(chunks))
            # SQL 中的 current_version 是发布开关，部分完成的向量永远不参与检索。
            with connect() as db:
                db.execute("DELETE FROM pages WHERE version_id=?", (version_id,))
                db.execute("DELETE FROM chunks WHERE version_id=?", (version_id,))
                db.executemany("INSERT INTO pages(version_id,number,text,heading,ocr) VALUES(?,?,?,?,?)", [(version_id, page.number, page.text, page.heading, int(page.ocr)) for page in pages])
                db.executemany("INSERT INTO chunks(id,version_id,strategy,text,heading,page_start,page_end) VALUES(?,?,?,?,?,?,?)", [(chunk["id"], version_id, chunk["strategy"], chunk["text"], chunk["heading"], chunk["page_start"], chunk["page_end"]) for chunk in chunks])
                db.execute("UPDATE versions SET status='ready',pages=?,chunks=?,processing_ms=?,warnings=?,details=?,progress_stage='done',progress_current=progress_total WHERE id=?",
                           (len(pages), len(chunks), (time.perf_counter() - started) * 1000, dumps(parsed.warnings), dumps(parsed.details), version_id))
                db.execute("UPDATE documents SET current_version=? WHERE id=?", (version["version"], version["document_id"]))
            with self.lock:
                self.bm25_indexes.clear()
        except Exception as error:
            self.delete_vectors([version_id])
            message = str(error) if isinstance(error, DocumentError) else f"资料处理失败：{type(error).__name__}: {error}"
            with connect() as db:
                db.execute("UPDATE versions SET status='failed',error=?,processing_ms=?,progress_stage='' WHERE id=?", (message, (time.perf_counter() - started) * 1000, version_id))
            if not isinstance(error, DocumentError):
                logging.exception("资料处理失败 version=%s", version_id)

    def delete_vectors(self, version_ids):
        """按资料版本删除向量，用于失败重试、资料与课程删除。"""
        if not version_ids:
            return
        with self.lock:
            self.bm25_indexes.clear()
            self.vectors.delete(COLLECTION, points_selector=models.FilterSelector(filter=models.Filter(must=[models.FieldCondition(key="version_id", match=models.MatchAny(any=version_ids))])), wait=True)

    # -------------------- 课程范围检索与排名 -------------------- #
    def current_chunks(self, course_id, strategy):
        """只读取选定课程当前已就绪版本的知识片段。"""
        with connect() as db:
            rows = db.execute("""SELECT c.*,d.id document_id,d.name document_name,d.course_id,v.version,v.sha256,v.filename,v.embedding_model
                FROM chunks c JOIN versions v ON v.id=c.version_id JOIN documents d ON d.id=v.document_id
                WHERE d.course_id=? AND d.current_version=v.version AND v.status='ready' AND c.strategy=?""", (course_id, strategy)).fetchall()
        return [dict(row) for row in rows]

    def channel_scores(self, course_id, question, strategy, keyword=True, semantic=True, query_vector=None, snapshot=None, timings=None):
        """分别计算 BM25 与向量两路得分（各取前 20），供检索、融合与诊断复用；传入 timings 时记录两路耗时（毫秒）。"""
        chunks = self.current_chunks(course_id, strategy) if snapshot is None else snapshot
        by_id = {chunk["id"]: chunk for chunk in chunks}
        keyword_scores, semantic_scores = {}, {}
        if not chunks:
            return by_id, keyword_scores, semantic_scores
        if keyword:
            started = time.perf_counter()
            index_key = (course_id, strategy, tuple(chunk["id"] for chunk in chunks))
            with self.lock:
                if index_key not in self.bm25_indexes:
                    self.bm25_indexes[index_key] = LuceneBM25([tokenize(index_text(chunk, strategy)) for chunk in chunks])
                index = self.bm25_indexes[index_key]
            scores = index.get_scores(tokenize(question))
            keyword_scores = {chunk["id"]: float(score) for chunk, score in zip(chunks, scores) if score > 0}
            if timings is not None:
                timings["bm25_ms"] = (time.perf_counter() - started) * 1000
        if semantic:
            if any(chunk["embedding_model"] != settings.embed_model for chunk in chunks):
                raise ValueError("嵌入模型与当前索引不一致，请重新处理课程资料")
            started = time.perf_counter()
            vector = query_vector if query_vector is not None else self.models.embed([question])[0]
            query_filter = models.Filter(must=[models.FieldCondition(key="version_id", match=models.MatchAny(any=list({chunk["version_id"] for chunk in chunks}))), models.FieldCondition(key="strategy", match=models.MatchValue(value=strategy))])
            with self.lock:
                hits = self.vectors.query_points(COLLECTION, query=vector, query_filter=query_filter, limit=20).points
            semantic_scores = {str(hit.id): float(hit.score) for hit in hits if str(hit.id) in by_id}
            if timings is not None:
                # 未提供预计算向量时，这里包含查询嵌入时间。
                timings["vector_ms"] = (time.perf_counter() - started) * 1000
        return by_id, keyword_scores, semantic_scores

    def retrieve(self, course_id, question, strategy="structure", mode="hybrid", limit=5, query_vector=None, snapshot=None, rerank=False, timings=None):
        """在同一有效语料内比较关键词、语义或 RRF 融合检索；rerank 时对融合前 20 名做交叉编码重排。

        传入 timings（字典）时写入分项耗时：bm25_ms、vector_ms、fusion_ms 与 rerank_ms（毫秒）。
        """
        started = time.perf_counter()
        by_id, keyword, semantic = self.channel_scores(course_id, question, strategy, mode in ("bm25", "hybrid"), mode in ("vector", "hybrid"), query_vector, snapshot, timings)
        if not by_id:
            return [], (time.perf_counter() - started) * 1000
        fusion_started = time.perf_counter()
        keyword_rank = sorted(keyword, key=lambda key: (-keyword[key], key))[:20]
        semantic_rank = list(semantic)
        fused = {}
        if mode == "hybrid":
            ranking, scores = reciprocal_rank_fusion([keyword_rank, semantic_rank])
            fused = scores
        elif mode == "bm25":
            ranking, scores = keyword_rank, keyword
        else:
            ranking, scores = semantic_rank, semantic
        if timings is not None:
            timings["fusion_ms"] = (time.perf_counter() - fusion_started) * 1000
        rerank_scores = {}
        if rerank and self.reranker is not None and ranking:
            rerank_started = time.perf_counter()
            pool = ranking[:settings.rerank_candidates]
            rerank_scores = dict(zip(pool, self.reranker.score(question, [index_text(by_id[key], strategy) for key in pool])))
            ranking = sorted(pool, key=lambda key: (-rerank_scores[key], key))
            scores = rerank_scores
            if timings is not None:
                timings["rerank_ms"] = (time.perf_counter() - rerank_started) * 1000
        results = [dict(by_id[key], score=scores[key], semantic_score=semantic.get(key, 0), keyword_score=keyword.get(key, 0), rrf_score=fused.get(key, 0), rerank_score=rerank_scores.get(key)) for key in ranking[:limit]]
        return results, (time.perf_counter() - started) * 1000

    def debug_rankings(self, course_id, question, strategy="structure", limit=5):
        """检索诊断：一次计算 BM25、向量与 RRF 三路前 N 名及其各通道得分与名次，不调用生成模型。"""
        started = time.perf_counter()
        by_id, keyword, semantic = self.channel_scores(course_id, question, strategy)
        keyword_rank = sorted(keyword, key=lambda key: (-keyword[key], key))[:20]
        semantic_rank = list(semantic)
        fused_rank, fused = reciprocal_rank_fusion([keyword_rank, semantic_rank])
        positions = {name: {key: index for index, key in enumerate(ranking, 1)} for name, ranking in (("bm25", keyword_rank), ("vector", semantic_rank), ("hybrid", fused_rank))}

        def describe(key, rank):
            """输出一个候选片段的三路得分明细。"""
            chunk = by_id[key]
            return dict(id=key, rank=rank, document_name=chunk["document_name"], version=chunk["version"], version_id=chunk["version_id"], heading=chunk["heading"],
                        page_start=chunk["page_start"], page_end=chunk["page_end"], text=chunk["text"], keyword_score=round(keyword.get(key, 0), 4),
                        semantic_score=round(semantic.get(key, 0), 4), rrf_score=round(fused.get(key, 0), 6),
                        bm25_rank=positions["bm25"].get(key), vector_rank=positions["vector"].get(key), hybrid_rank=positions["hybrid"].get(key))

        result = {name: [describe(key, rank) for rank, key in enumerate(ranking[:limit], 1)] for name, ranking in (("bm25", keyword_rank), ("vector", semantic_rank), ("hybrid", fused_rank))}
        return dict(question=question, strategy=strategy, chunk_count=len(by_id), elapsed_ms=round((time.perf_counter() - started) * 1000, 2), **result)

    def close(self):
        """释放本地向量库的文件锁。"""
        self.vectors.close()
