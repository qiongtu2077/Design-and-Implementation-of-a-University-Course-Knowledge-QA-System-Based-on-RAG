"""版本隔离的向量索引、BM25 检索与倒数排名融合。"""
import logging
import re
import threading
import time
from collections import defaultdict
import jieba
from qdrant_client import QdrantClient, models
from rank_bm25 import BM25Okapi
from .config import settings
from .db import connect, uid
from .parsing import parse_document, chunk_pages

jieba.setLogLevel(logging.WARNING)
COLLECTION = "course_chunks"


def tokenize(text):
    """对中英文课程术语进行统一分词并去除纯标点。"""
    return [word.lower() for word in jieba.lcut(text) if re.search(r"[\w\u4e00-\u9fff]", word)]


def reciprocal_rank_fusion(rankings, k=60):
    """按 RRF 累加各排名贡献，不混用不同算法的原始分数。"""
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, item_id in enumerate(ranking, 1):
            scores[item_id] += 1 / (k + rank)
    return sorted(scores, key=lambda item_id: (-scores[item_id], item_id)), dict(scores)


class KnowledgeService:
    """管理持久化 Qdrant 索引和可复现的检索流程。"""

    def __init__(self, model_service, vector_path=None):
        """初始化本地向量库，使用锁串行访问同一客户端。"""
        self.models = model_service
        self.lock = threading.RLock()
        self.bm25_indexes = {}
        self.vectors = QdrantClient(path=str(vector_path or settings.data_dir / "vectors"), force_disable_check_same_thread=True)
        if not self.vectors.collection_exists(COLLECTION):
            self.vectors.create_collection(COLLECTION, vectors_config=models.VectorParams(size=settings.vector_size, distance=models.Distance.COSINE))

    # -------------------- 资料解析与索引生命周期 -------------------- #
    def process(self, version_id):
        """构建两种分块索引；全部成功后原子切换当前资料版本。"""
        started = time.perf_counter()
        with connect() as db:
            version = db.execute("SELECT * FROM versions WHERE id=?", (version_id,)).fetchone()
            db.execute("UPDATE versions SET status='processing',error=NULL WHERE id=?", (version_id,))
        try:
            pages = parse_document(version["path"])
            chunks = []
            for strategy in ("fixed", "structure"):
                chunks.extend(dict(chunk, id=uid(), strategy=strategy) for chunk in chunk_pages(pages, strategy, settings.chunk_size, settings.chunk_overlap))
            for start in range(0, len(chunks), 4):
                batch = chunks[start:start + 4]
                embeddings = self.models.embed([chunk["text"] for chunk in batch])
                points = [models.PointStruct(id=chunk["id"], vector=vector, payload={"version_id": version_id, "strategy": chunk["strategy"]}) for chunk, vector in zip(batch, embeddings, strict=True)]
                with self.lock:
                    self.vectors.upsert(COLLECTION, points=points, wait=True)
            # SQL 中的 current_version 是发布开关，部分完成的向量永远不参与检索。
            with connect() as db:
                db.execute("DELETE FROM pages WHERE version_id=?", (version_id,))
                db.execute("DELETE FROM chunks WHERE version_id=?", (version_id,))
                db.executemany("INSERT INTO pages VALUES(?,?,?,?)", [(version_id, page.number, page.text, page.heading) for page in pages])
                db.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)", [(chunk["id"], version_id, chunk["strategy"], chunk["text"], chunk["heading"], chunk["page_start"], chunk["page_end"]) for chunk in chunks])
                db.execute("UPDATE versions SET status='ready',pages=?,chunks=?,processing_ms=? WHERE id=?", (len(pages), len(chunks), (time.perf_counter() - started) * 1000, version_id))
                db.execute("UPDATE documents SET current_version=? WHERE id=?", (version["version"], version["document_id"]))
            with self.lock:
                self.bm25_indexes.clear()
        except Exception as error:
            self.delete_vectors([version_id])
            with connect() as db:
                db.execute("UPDATE versions SET status='failed',error=?,processing_ms=? WHERE id=?", (f"资料处理失败：{type(error).__name__}: {error}", (time.perf_counter() - started) * 1000, version_id))
            logging.exception("资料处理失败 version=%s", version_id)

    def delete_vectors(self, version_ids):
        """按资料版本删除向量，用于失败重试与资料删除。"""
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

    def retrieve(self, course_id, question, strategy="structure", mode="hybrid", limit=5, query_vector=None, snapshot=None):
        """在同一有效语料内比较关键词、语义或 RRF 融合检索。"""
        started = time.perf_counter()
        chunks = self.current_chunks(course_id, strategy) if snapshot is None else snapshot
        if not chunks:
            return [], (time.perf_counter() - started) * 1000
        by_id = {chunk["id"]: chunk for chunk in chunks}
        keyword, semantic = {}, {}
        if mode in ("bm25", "hybrid"):
            index_key = (course_id, strategy, tuple(chunk["id"] for chunk in chunks))
            with self.lock:
                if index_key not in self.bm25_indexes:
                    self.bm25_indexes[index_key] = BM25Okapi([tokenize(chunk["text"]) for chunk in chunks])
                index = self.bm25_indexes[index_key]
            scores = index.get_scores(tokenize(question))
            keyword = {chunk["id"]: float(score) for chunk, score in zip(chunks, scores) if score > 0}
        if mode in ("vector", "hybrid"):
            if any(chunk["embedding_model"] != settings.embed_model for chunk in chunks):
                raise ValueError("嵌入模型与当前索引不一致，请重新处理课程资料")
            vector = query_vector if query_vector is not None else self.models.embed([question])[0]
            query_filter = models.Filter(must=[models.FieldCondition(key="version_id", match=models.MatchAny(any=list({chunk["version_id"] for chunk in chunks}))), models.FieldCondition(key="strategy", match=models.MatchValue(value=strategy))])
            with self.lock:
                hits = self.vectors.query_points(COLLECTION, query=vector, query_filter=query_filter, limit=20).points
            semantic = {str(hit.id): float(hit.score) for hit in hits}
        keyword_rank = sorted(keyword, key=lambda key: (-keyword[key], key))[:20]
        semantic_rank = list(semantic)
        if mode == "hybrid":
            ranking, scores = reciprocal_rank_fusion([keyword_rank, semantic_rank])
        elif mode == "bm25":
            ranking, scores = keyword_rank, keyword
        else:
            ranking, scores = semantic_rank, semantic
        results = [dict(by_id[key], score=scores[key], semantic_score=semantic.get(key, 0), keyword_score=keyword.get(key, 0)) for key in ranking[:limit]]
        return results, (time.perf_counter() - started) * 1000

    def close(self):
        """释放本地向量库的文件锁。"""
        self.vectors.close()
