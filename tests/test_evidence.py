"""使用明确分数、版本和排位而非模型替身判断证据选取策略。"""
import pytest
from backend.config import settings
from backend.evidence import question_parts, select
from backend.qa import sufficiency
from tests.test_workflow import create_course, upload

QUESTION = "甲协议和乙协议在确认、重传两方面有什么不同？"
TEXTS = ["甲协议需要确认，乙协议不需要确认。", "甲协议需要确认，乙协议不需要确认。", "目录：甲协议、乙协议",
         "甲协议需要确认。", "本章介绍协议背景。", "乙协议不重传。", "甲协议会重传，乙协议不重传。"]


def fixed_pool(texts=TEXTS):
    """用固定有序候选生成带真实坐标和分数的测试数据。"""
    items = {}
    for n, text in enumerate(texts, 1):
        spans = [dict(chunk_start=0, chunk_end=len(text), page=n, page_start=0, page_end=len(text), kind="text")]
        items[str(n)] = dict(id=str(n), course_id="A", strategy="structure", document_id="doc", version_id="v", version=1,
                             document_name="讲义", text=text, page_start=n, page_end=n, heading="协议", semantic_score=0.9-n*0.02,
                             source_spans=spans)
    return dict(items=items, hybrid=list(items), course_id="A", strategy="structure")


def test_three_selections_and_no_oracle():
    """三个对照的顺序与增量完全确定。"""
    pool = fixed_pool()
    for stage, order in [("structure_hybrid", "12345"), ("dedup", "13456"), ("complement", "17345")]:
        selected, trace = select(pool, QUESTION, stage)
        assert "".join(x["id"] for x in selected) == order
        assert trace["chosen"] == list(order)
    assert trace["repeated"] == 1 and len(trace["estimated"]) == 4
    assert trace["decisions"][1]["duplicate_of"] == "1" and len(trace["decisions"][6]["additions"]) == 2
    assert select(pool, "甲协议是什么？", "complement")[1]["chosen"] == list("13456")
    assert question_parts("甲？乙？丙？丁？")["fallback"].startswith("超过")
    assert not select(fixed_pool([]), QUESTION, "complement")[0]


def test_strict_matching_scope_and_negative_numbers():
    """不合并不同数值、作用域和否定关系，不将重复条目的高分带给保留项。"""
    pool = fixed_pool(["10 秒", "1 0 秒", "不重传", "重传", "重传", "重传"])
    pool["items"]["5"]["document_id"] = "other"
    pool["items"]["6"]["heading"] = "其他章节"
    assert select(pool, QUESTION, "dedup")[1]["repeated"] == 0
    pool["items"]["4"]["course_id"] = "B"
    with pytest.raises(ValueError, match="课程"):
        select(pool, QUESTION, "complement")
    pool = fixed_pool(["相同", "相同"])
    pool["items"]["1"]["semantic_score"] = 0.53
    selected, _ = select(pool, QUESTION, "dedup")
    assert not sufficiency(selected, "hybrid", QUESTION)[0]
    assert not sufficiency([{"semantic_score": None}], "hybrid", QUESTION)[0]
    assert sufficiency([{"semantic_score": 0.54}], "hybrid", QUESTION)[0]


def test_enhanced_diagnostics_teacher_only(client, teacher, student, monkeypatch):
    """增强预览遵守开关与教师归属，不调用生成。"""
    monkeypatch.setattr(settings, "enable_evidence_study", True)
    course = create_course(client, teacher)
    upload(client, teacher, course, "# 协议\n" + "\n".join(TEXTS))
    url = f"/api/courses/{course}/retrieve-debug"
    payload = dict(question=QUESTION, evidence_mode="enhanced")
    assert client.post(url, headers=student, json=payload).status_code == 403
    assert client.post(url, headers=teacher, json=dict(payload, strategy="fixed")).status_code == 422
    result = client.post(url, headers=teacher, json=payload).json()
    assert result["selection"]["chosen"][0] == result["hybrid"][0]["id"]
    assert result["selection"]["budget"] == 3000


# -------------------- 整句预算与回退 -------------------- #
def test_pack_budget_mapping_and_v1_fallback():
    """相同预算不截开数字、连续引用、准确切片和无映射回退。"""
    from backend.evidence import organize
    text = "速率是10 Mbps。重传窗口为20秒。"
    pool = fixed_pool([text, "数据已发送。"])
    single, trace = organize(pool, "速率是多少？", "sentences", len("速率是10 Mbps。"))
    assert len(single) == 1 and single[0]["text"] == "速率是10 Mbps。"
    assert trace["skipped"] and trace["characters"] == len(single[0]["text"])
    none, _ = organize(fixed_pool([text]), "速率是多少？", "units", 3)
    assert none == []
    all_items, _ = organize(pool, "速率是多少？", "sentences", 3000)
    assert [s["number"] for item in all_items for s in item["sentences"]] == [1, 2, 3]
    assert all_items[0]["sentences"][1]["source_spans"][0]["page_start"] == len("速率是10 Mbps。")
    pool["items"]["1"]["source_spans"] = []
    original, trace = organize(pool, "速率是多少？", "sentences")
    assert trace["actual_stage"] == "structure_hybrid" and original[0]["text"] == text


def test_reject_unavailable_or_unsupported_requests(client, teacher, student, monkeypatch):
    """默认关闭，在流式响应创建以前拒绝非法组合。"""
    course = create_course(client, teacher)
    body = dict(course_id=course, question=QUESTION, evidence_mode="enhanced")
    assert client.post("/api/questions/stream", headers=student, json=body).status_code == 422
    monkeypatch.setattr(settings, "enable_evidence_study", True)
    for option in (dict(mode="vector"), dict(strategy="fixed")):
        assert client.post("/api/questions/stream", headers=student, json=body | option).status_code == 422
