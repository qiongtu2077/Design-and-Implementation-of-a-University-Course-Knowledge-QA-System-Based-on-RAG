"""证据预算、模型引用校验与问答快照。"""
import re
import time
from .config import settings
from .db import connect, uid, now, dumps

REFUSAL = "当前课程资料缺少足够依据，无法可靠回答这个问题。请补充相关课程资料，或换一个与已上传内容有关的问题。"


def validate_citations(generated, evidence):
    """校验证据编号、文内引用与模型声明，拒绝不存在的来源。"""
    allowed = {item["number"] for item in evidence}
    inline = {int(value) for value in re.findall(r"\[(\d+)\]", generated.answer)}
    declared = set(generated.citations)
    if generated.status == "insufficient":
        return REFUSAL, [], True
    if not declared or not declared <= allowed or not inline <= declared:
        return "模型未提供可核验的有效引用，本次无法给出可靠答案。请重新提问或核对原文。", [], True
    answer = generated.answer
    if not inline:
        answer += " " + " ".join(f"[{number}]" for number in sorted(declared))
    return answer, sorted(declared), False


def answer_question(knowledge, user, course_id, question, strategy, mode):
    """检索证据、调用真实模型并保存复现所需的完整上下文。"""
    chat_model = settings.chat_model
    candidates, retrieval_ms = knowledge.retrieve(course_id, question, strategy, mode)
    evidence, used = [], 0
    for item in candidates:
        remaining = settings.context_budget - used
        if remaining < 80:
            break
        text = item["text"][:remaining]
        evidence.append(dict(item, text=text, number=len(evidence) + 1))
        used += len(text)
    started = time.perf_counter()
    messages, tokens, citations = [], 0, []
    enough = bool(evidence) and (mode == "bm25" or max(item["semantic_score"] for item in evidence) >= settings.min_similarity)
    if enough:
        generated, tokens, messages = knowledge.models.generate(question, evidence, model=chat_model)
        answer, citations, refused = validate_citations(generated, evidence)
    else:
        answer, refused = REFUSAL, True
    for item in evidence:
        item["cited"] = item["number"] in citations
    config = dict(strategy=strategy, mode=mode, chat_model=chat_model, embedding_model=settings.embed_model,
                  chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap, context_budget=settings.context_budget,
                  min_similarity=settings.min_similarity, temperature=0, seed=42, rrf_k=60, top_k=5, candidate_k=20,
                  num_ctx=8192, num_predict=700, embedding_num_ctx=2048, embedding_num_batch=64, answer_contract="supported-claims-v1",
                  embedding_digest=knowledge.models.embedding_digest, chat_digest=knowledge.models.model_digests.get(chat_model, ""), messages=messages)
    result = dict(id=uid(), course_id=course_id, question=question, answer=answer, refused=refused, evidence=evidence,
                  config=config, retrieval_ms=round(retrieval_ms, 2), generation_ms=round((time.perf_counter() - started) * 1000, 2), tokens=tokens, created_at=now())
    with connect() as db:
        db.execute("INSERT INTO questions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (result["id"], user["id"], course_id, question, answer, int(refused), dumps(evidence), dumps(config), result["retrieval_ms"], result["generation_ms"], tokens, result["created_at"]))
    return result
