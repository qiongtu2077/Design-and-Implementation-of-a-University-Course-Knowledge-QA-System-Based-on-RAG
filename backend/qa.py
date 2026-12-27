"""证据预算、模型引用校验、多轮查询改写、流式事件与问答快照。"""
import json
import re
import time
from pydantic import ValidationError
from .config import settings
from .db import connect, dumps, now, uid
from .models import EMBED_OPTIONS
from .claims import render_item, schedule_question, has_schedule
from .evidence import build_evidence, organize
from .study import selected_stage, request_stage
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


def sufficiency(evidence, mode, query, *, check_schedule=False):
    """向量/融合检索看最高语义相似度；纯 BM25 看问题内容词覆盖率，均低于门槛则拒答。返回是否放行与门槛记录（含 passed）。"""
    if not evidence:
        return False, dict(type="no_evidence", passed=False)
    if check_schedule and schedule_question(query) and not any(has_schedule(e["text"]) for e in evidence):
        return False, dict(type="no_schedule", passed=False)
    if mode == "bm25":
        coverage = round(keyword_coverage(query, evidence), 4)
        passed = coverage >= settings.bm25_min_coverage
        return passed, dict(type="bm25_coverage", value=coverage, threshold=settings.bm25_min_coverage, passed=passed)
    available = [item["semantic_score"] for item in evidence if item["semantic_score"] is not None]
    if not available:
        return False, dict(type="no_semantic_hit", threshold=settings.min_similarity, passed=False)
    best = round(max(available), 4)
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
        rows = db.execute("""SELECT question,answer,refused,retrieval_query,answer_details,evidence FROM questions
            WHERE conversation_id=? ORDER BY turn_index DESC LIMIT ?""", (conversation_id, limit or settings.history_turns)).fetchall()
        current = {v[0] for v in db.execute("""SELECT v.id FROM conversations c JOIN documents d ON d.course_id=c.course_id
            JOIN versions v ON v.document_id=d.id AND v.version=d.current_version
            WHERE c.id=? AND v.status='ready'""", (conversation_id,))}
    history = []
    for row in reversed(rows):
        turn = dict(row)
        details = json.loads(turn.pop("answer_details"))
        previous = json.loads(turn.pop("evidence"))
        turn["outdated"] = any(e["version_id"] not in current for e in previous)
        # 失效版本只保留学生原问题，防止模型把旧答案写进新的检索问句。
        if turn["outdated"]:
            turn.update(answer="", retrieval_query=turn["question"])
        elif details.get("status") == "partial":
            turn["answer"] = " ".join(s["text"] for item in details["items"] for s in item["statements"])
        history.append(turn)
    return history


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
    if history[-1].get("outdated") and re.fullmatch(r"(?:那|那么)?(?:现在|目前|如今|更新后|新版|最新)(?:呢|怎么样)?[？?。]*", question.strip()):
        return history[-1]["question"], None
    try:
        query, messages = knowledge.models.contextualize(question, history, model=model)
        return query or question, messages
    except Exception:
        previous = history[-1]["retrieval_query"] or history[-1]["question"]
        return f"{previous} {question}", None


# -------------------- 实验、同步及流式共用回答路径 -------------------- #
def answer_events(knowledge, query, evidence, mode, chat_model, trace, stream):
    """只用实际打包后的证据判定门槛，统一生成、引用校验、部分回答和失败原因。"""
    details, messages, counts, tokens, citations = {}, [], {}, 0, []
    stage = trace["actual_stage"]
    # 多问中只有部分缺少时间依据时，由分项检查保留其余可回答内容。
    check_schedule = stage != "legacy" and len(trace["parts"]["aspects"]) == 1
    enough, guard = sufficiency(evidence, mode, query, check_schedule=check_schedule)
    if not enough:
        answer, refused, reason = REFUSAL, True, "guard"
        details = dict(status="guard", items=[])
    else:
        yield "status", dict(stage="generating")
        if stage in ("aspects", "sentences"):
            details, tokens, messages, counts = yield from knowledge.models.generate_aspects(
                query, evidence, trace["parts"]["aspects"], model=chat_model, sentence_level=stage == "sentences", stream=stream)
            yield "status", dict(stage="validating")
            refused = details["status"] in ("invalid", "insufficient")
            if refused:
                answer = UNVERIFIED if details["status"] == "invalid" else REFUSAL
            else:
                citations = sorted({n for item in details["items"] for c in item["statements"] for n in c["citations"]})
                answer = "\n\n".join(render_item(item) for item in details["items"])
        else:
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
                counts = generated.usage
        reason = refusal_reason(answer, refused)
    for item in evidence:
        item["cited"] = item["number"] in citations
    return dict(answer=answer, refused=refused, refusal_reason=reason, citations=citations, messages=messages,
                tokens=tokens, token_counts=counts, answer_details=details, guard=guard)


def study_answer(knowledge, query, evidence, chat_model, trace, mode="hybrid"):
    """实验复用同步生成流程，取回与线上问答相同的最终结构。"""
    events = answer_events(knowledge, query, evidence, mode, chat_model, trace, False)
    while True:
        try:
            next(events)
        except StopIteration as done:
            return done.value


# -------------------- 问答主流程 -------------------- #
def ask_events(knowledge, user, course_id, question, strategy="structure", mode="hybrid", conversation=None, stream=True, evidence_mode="legacy"):
    """查询改写 → 检索 → 推送证据 → 生成（可流式）→ 引用校验 → 保存快照，逐步产出 (事件名, 数据)。"""
    chat_model = settings.chat_model
    yield "status", dict(stage="retrieving")
    history = conversation_history(conversation["id"]) if conversation else []
    query, rewrite_messages = contextualize(knowledge, question, history, chat_model)
    if query != question:
        yield "context", dict(query=query, history_turns=len(history))
    request_stage(evidence_mode, strategy, mode)
    if evidence_mode == "enhanced":
        started = time.perf_counter()
        snapshot = knowledge.current_chunks(course_id, strategy)
        stage = selected_stage(corpus={c["document_name"]: c["sha256"] for c in snapshot})
        pool = knowledge.candidate_pool(course_id, query, strategy, snapshot=snapshot)
        evidence, trace = organize(pool, query, stage)
        retrieval_ms = (time.perf_counter()-started)*1000
    else:
        candidates, retrieval_ms = knowledge.retrieve(course_id, query, strategy, mode)
        evidence = build_evidence(candidates)
        trace = dict(actual_stage="legacy", fallback="")
    yield "evidence", dict(evidence=evidence, retrieval_ms=round(retrieval_ms, 2), query=query)
    started = time.perf_counter()
    generated = yield from answer_events(knowledge, query, evidence, mode, chat_model, trace, stream)
    answer, refused, tokens = generated["answer"], generated["refused"], generated["tokens"]
    contract = "aspects-v1" if trace["actual_stage"] in ("aspects", "sentences") else "supported-claims-v1"
    config = dict(strategy=strategy, mode=mode, chat_model=chat_model, embedding_model=settings.embed_model,
                  chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap, context_budget=settings.context_budget,
                  min_similarity=settings.min_similarity, bm25_min_coverage=settings.bm25_min_coverage, temperature=0, seed=42, rrf_k=60, top_k=5, candidate_k=20,
                  num_ctx=8192, num_predict=700, embedding_num_ctx=EMBED_OPTIONS["num_ctx"], embedding_num_batch=EMBED_OPTIONS["num_batch"], answer_contract=contract,
                  embedding_digest=knowledge.models.embedding_digest, chat_digest=knowledge.models.model_digests.get(chat_model, ""), messages=generated["messages"],
                  evidence_mode=evidence_mode, actual_stage=trace["actual_stage"], fallback=trace["fallback"], token_counts=generated["token_counts"],
                  outdated_turns=sum(t["outdated"] for t in history),
                  stream=stream, guard=generated["guard"], refusal_reason=generated["refusal_reason"], retrieval_query=query, rewritten=query != question,
                  history_turns=len(history), rewrite_messages=rewrite_messages)
    result = dict(id=uid(), course_id=course_id, question=question, answer=answer, refused=refused, evidence=evidence, config=config,
                  retrieval_ms=round(retrieval_ms, 2), generation_ms=round((time.perf_counter() - started) * 1000, 2), tokens=tokens, created_at=now(),
                  conversation_id=conversation["id"] if conversation else None, turn_index=1, retrieval_query=query, answer_details=generated["answer_details"])
    with connect() as db:
        if conversation:
            result["turn_index"] = db.execute("SELECT COALESCE(MAX(turn_index),0)+1 FROM questions WHERE conversation_id=?", (conversation["id"],)).fetchone()[0]
            db.execute("UPDATE conversations SET updated_at=?,title=CASE WHEN title='新对话' THEN ? ELSE title END WHERE id=?", (result["created_at"], question[:30], conversation["id"]))
        db.execute("""INSERT INTO questions(id,user_id,course_id,question,answer,refused,evidence,config,retrieval_ms,generation_ms,tokens,created_at,conversation_id,turn_index,retrieval_query,answer_details)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (result["id"], user["id"], course_id, question, answer, int(refused), dumps(evidence), dumps(config), result["retrieval_ms"],
                                                          result["generation_ms"], tokens, result["created_at"], result["conversation_id"], result["turn_index"], query, dumps(result["answer_details"])))
    yield "done", result


def answer_question(knowledge, user, course_id, question, strategy="structure", mode="hybrid", conversation=None, evidence_mode="legacy"):
    """同步问答：执行同一流程（非流式生成）并返回最终结果，供接口测试与实验脚本调用。"""
    result = None
    for event, data in ask_events(knowledge, user, course_id, question, strategy, mode, conversation, stream=False, evidence_mode=evidence_mode):
        if event == "done":
            result = data
    return result
