"""证据预算、模型引用校验、多轮查询改写、流式事件与问答快照。"""
import re
import time
from pydantic import ValidationError
from .config import settings
from .db import connect, dumps, now, uid
from .models import EMBED_OPTIONS
from .retrieval import tokenize

REFUSAL = "当前课程资料缺少足够依据，无法可靠回答这个问题。请补充相关课程资料，或换一个与已上传内容有关的问题。"
UNVERIFIED = "模型未提供可核验的有效引用，本次无法给出可靠答案。请重新提问或核对原文。"
CONTEXT_MARK = re.compile(r"它|其|这个|这种|这些|这两|那个|那种|那些|该|此|上述|前者|后者|两者|二者|前面|刚才|上面|上一|呢|还有|那么|另外|继续|相比|对比|区别|为什么|怎么")
STOPWORDS = set("的 了 是 在 和 与 及 或 吗 呢 吧 啊 呀 什么 怎么 怎样 如何 为什么 为何 哪些 哪个 哪种 有 有哪些 是否 请 请问 解释 说明 介绍 简述 概述 一下 一个 这个 那个 这些 那些 主要 作用 区别 关系 比较 对比 特点 含义 定义 概念 可以 能 会 中 里 上 下 对 把 被 由 从 到 等 及其 以及 之间 方面 内容 问题 什么样".split())


def validate_citations(generated, evidence):
    """校验证据编号、文内引用与模型声明，拒绝不存在的来源。"""
    allowed = {item["number"] for item in evidence}
    inline = {int(value) for value in re.findall(r"\[(\d+)\]", generated.answer)}
    declared = set(generated.citations)
    if generated.status == "insufficient":
        return REFUSAL, [], True
    if not declared or not declared <= allowed or not inline <= declared:
        return UNVERIFIED, [], True
    answer = generated.answer
    if not inline:
        answer += " " + " ".join(f"[{number}]" for number in sorted(declared))
    return answer, sorted(declared), False


def build_evidence(candidates, budget=None):
    """按上下文预算截取候选片段并统一编号。"""
    budget = budget or settings.context_budget
    evidence, used = [], 0
    for item in candidates:
        remaining = budget - used
        if remaining < 80:
            break
        text = item["text"][:remaining]
        evidence.append(dict(item, text=text, number=len(evidence) + 1))
        used += len(text)
    return evidence


def content_terms(text):
    """提取问题中的内容词：去停用词，保留多字中文词与英文术语。"""
    return {term for term in tokenize(text) if term not in STOPWORDS and (len(term) > 1 or term.isascii() and term.isalnum())}


def keyword_coverage(query, evidence):
    """问题内容词在证据中出现的比例，用于 BM25 模式防止低相关片段被强行回答。"""
    terms = content_terms(query)
    if not terms:
        return 1.0
    words = set(tokenize("\n".join(item["text"] for item in evidence)))
    return len(terms & words) / len(terms)


def sufficiency(evidence, mode, query):
    """向量/融合检索看最高语义相似度；纯 BM25 看问题内容词覆盖率，均低于门槛则拒答。返回是否放行与门槛记录（含 passed）。"""
    if not evidence:
        return False, dict(type="no_evidence", passed=False)
    if mode == "bm25":
        coverage = round(keyword_coverage(query, evidence), 4)
        passed = coverage >= settings.bm25_min_coverage
        return passed, dict(type="bm25_coverage", value=coverage, threshold=settings.bm25_min_coverage, passed=passed)
    best = round(max(item["semantic_score"] for item in evidence), 4)
    passed = best >= settings.min_similarity
    return passed, dict(type="semantic_similarity", value=best, threshold=settings.min_similarity, passed=passed)


def refusal_reason(answer, refused):
    """门槛放行后的拒答来源：模型判定证据不足（insufficient）或引用无法核验（unverified）。"""
    if not refused:
        return None
    return "unverified" if answer == UNVERIFIED else "insufficient"


# -------------------- 多轮对话 -------------------- #
def conversation_history(conversation_id, limit=None):
    """读取同一对话最近 N 轮的问题、答案与检索问句，按时间正序返回。"""
    with connect() as db:
        rows = db.execute("SELECT question,answer,refused,retrieval_query FROM questions WHERE conversation_id=? ORDER BY turn_index DESC LIMIT ?", (conversation_id, limit or settings.history_turns)).fetchall()
    return [dict(row) for row in reversed(rows)]


def create_conversation(user_id, course_id, title="新对话"):
    """新建课程对话。"""
    conversation = dict(id=uid(), user_id=user_id, course_id=course_id, title=title, created_at=now(), updated_at=now())
    with connect() as db:
        db.execute("INSERT INTO conversations(id,user_id,course_id,title,created_at,updated_at) VALUES(?,?,?,?,?,?)", tuple(conversation.values()))
    return conversation


def contextualize(knowledge, question, history, model):
    """存在历史且追问含指代或省略时改写为独立检索问句；模型不可用时回退为“上一检索问句 + 本问”。"""
    if not history or (len(question) > 40 and not CONTEXT_MARK.search(question)):
        return question, None
    try:
        query, messages = knowledge.models.contextualize(question, history, model=model)
        return query or question, messages
    except Exception:
        previous = history[-1]["retrieval_query"] or history[-1]["question"]
        return f"{previous} {question}", None


# -------------------- 问答主流程 -------------------- #
def ask_events(knowledge, user, course_id, question, strategy="structure", mode="hybrid", conversation=None, stream=True):
    """查询改写 → 检索 → 推送证据 → 生成（可流式）→ 引用校验 → 保存快照，逐步产出 (事件名, 数据)。"""
    chat_model = settings.chat_model
    yield "status", dict(stage="retrieving")
    history = conversation_history(conversation["id"]) if conversation else []
    query, rewrite_messages = contextualize(knowledge, question, history, chat_model)
    if query != question:
        yield "context", dict(query=query, history_turns=len(history))
    candidates, retrieval_ms = knowledge.retrieve(course_id, query, strategy, mode)
    evidence = build_evidence(candidates)
    yield "evidence", dict(evidence=evidence, retrieval_ms=round(retrieval_ms, 2), query=query)
    started = time.perf_counter()
    messages, tokens, citations = [], 0, []
    enough, guard = sufficiency(evidence, mode, query)
    if enough:
        yield "status", dict(stage="generating")
        try:
            if stream:
                generated, tokens, messages = yield from knowledge.models.generate_stream(query, evidence, model=chat_model)
            else:
                generated, tokens, messages = knowledge.models.generate(query, evidence, model=chat_model)
        except ValidationError:
            generated = None
        yield "status", dict(stage="validating")
        if generated is None:
            answer, refused = UNVERIFIED, True
        else:
            answer, citations, refused = validate_citations(generated, evidence)
        reason = refusal_reason(answer, refused)
    else:
        answer, refused, reason = REFUSAL, True, "guard"
    for item in evidence:
        item["cited"] = item["number"] in citations
    config = dict(strategy=strategy, mode=mode, chat_model=chat_model, embedding_model=settings.embed_model,
                  chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap, context_budget=settings.context_budget,
                  min_similarity=settings.min_similarity, bm25_min_coverage=settings.bm25_min_coverage, temperature=0, seed=42, rrf_k=60, top_k=5, candidate_k=20,
                  num_ctx=8192, num_predict=700, embedding_num_ctx=EMBED_OPTIONS["num_ctx"], embedding_num_batch=EMBED_OPTIONS["num_batch"], answer_contract="supported-claims-v1",
                  embedding_digest=knowledge.models.embedding_digest, chat_digest=knowledge.models.model_digests.get(chat_model, ""), messages=messages,
                  stream=stream, guard=guard, refusal_reason=reason, retrieval_query=query, rewritten=query != question, history_turns=len(history), rewrite_messages=rewrite_messages)
    result = dict(id=uid(), course_id=course_id, question=question, answer=answer, refused=refused, evidence=evidence, config=config,
                  retrieval_ms=round(retrieval_ms, 2), generation_ms=round((time.perf_counter() - started) * 1000, 2), tokens=tokens, created_at=now(),
                  conversation_id=conversation["id"] if conversation else None, turn_index=1, retrieval_query=query)
    with connect() as db:
        if conversation:
            result["turn_index"] = db.execute("SELECT COALESCE(MAX(turn_index),0)+1 FROM questions WHERE conversation_id=?", (conversation["id"],)).fetchone()[0]
            db.execute("UPDATE conversations SET updated_at=?,title=CASE WHEN title='新对话' THEN ? ELSE title END WHERE id=?", (result["created_at"], question[:30], conversation["id"]))
        db.execute("""INSERT INTO questions(id,user_id,course_id,question,answer,refused,evidence,config,retrieval_ms,generation_ms,tokens,created_at,conversation_id,turn_index,retrieval_query)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (result["id"], user["id"], course_id, question, answer, int(refused), dumps(evidence), dumps(config), result["retrieval_ms"],
                                                        result["generation_ms"], tokens, result["created_at"], result["conversation_id"], result["turn_index"], query))
    yield "done", result


def answer_question(knowledge, user, course_id, question, strategy="structure", mode="hybrid", conversation=None):
    """同步问答：执行同一流程（非流式生成）并返回最终结果，供接口测试与实验脚本调用。"""
    result = None
    for event, data in ask_events(knowledge, user, course_id, question, strategy, mode, conversation, stream=False):
        if event == "done":
            result = data
    return result
