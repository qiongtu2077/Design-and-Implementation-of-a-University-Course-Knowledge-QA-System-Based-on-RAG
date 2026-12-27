"""用合成题目验证实验回放、批次边界和评分完整性。"""
from copy import deepcopy
import pytest
from backend.models import answer_messages
from scripts import study_io
from scripts.evidence_study import groups, replay_requests


def sample_row(sid, order):
    """创建保留原文和编号的历史输入。"""
    retrieved = [dict(id=n, document_name="课件", text=f"段落{n}", page_start=n) for n in order]
    messages = answer_messages(sid, [dict(hit, number=i) for i, hit in enumerate(retrieved, 1)])
    return dict(sample_id=sid, sample={"question": sid}, retrieved=retrieved, messages=messages, guard={"passed": True})


def test_replay_orders_and_identity():
    """逐字复原历史消息，拒绝替换纯顺序组的文字。"""
    x = {sid: sample_row(sid, [1, 2, 3, 4, 5]) for sid in ("Q110", "Q021")}
    y = {"Q110": sample_row("Q110", [1, 2, 4, 6, 5]), "Q021": sample_row("Q021", [1, 4, 2, 3, 5])}
    before = deepcopy(x)
    requests = replay_requests(x, y)
    assert len(requests) == 6 and x == before
    assert [row["id"] for row in requests["Q110-3"]["evidence"]] == [1, 2, 6, 4, 5]
    y["Q021"]["retrieved"][0]["text"] = "不是相同原文"
    with pytest.raises(ValueError, match="顺序"):
        replay_requests(x, y)


def test_historical_duplicate_rejected():
    """重复题号不能在构造映射时丢掉一条记录。"""
    with pytest.raises(ValueError, match="重复"):
        groups({"groups": [{"key": "structure_bm25", "rows": [{"sample_id": "1"}]*2}]})


def test_study_isolated_and_atomic(tmp_path, monkeypatch):
    """只允许独立批次，并拒绝原文件被不同内容覆盖。"""
    root = tmp_path / "runs"
    monkeypatch.setattr(study_io, "RUNS", root)
    with pytest.raises(ValueError):
        study_io.safe_run(tmp_path / "data")
    path = study_io.safe_run(root / "batch") / "test.json"
    study_io.write(path, {"answer": "一"})
    study_io.write(path, {"answer": "一"})
    with pytest.raises(ValueError):
        study_io.write(path, {"answer": "二"})
    assert study_io.read(path)["answer"] == "一"


# -------------------- 配对组别与评分材料 -------------------- #
def test_split_design_counts_and_controls():
    """三个阶段分别是 208、1248、120 个逻辑位置。"""
    from scripts.study_batch import design
    choice = dict(stage="sentences", config={"table_index": False})
    for split, count, total in [("dev",26,208),("regression",104,1248),("holdout",30,120)]:
        sections = design(split, choice)
        assert sum(map(len,sections.values()))*count == total
        if split == "holdout":
            assert list(sections) == ["overall"]
    choice["config"]["table_index"] = True
    assert design("regression",choice)["overall"]["candidate"] == ("tables","sentences")


def test_score_import_integrity(tmp_path):
    """盲评不接受跨批次匿名号、无来源的数字或小数；未填分不是零分。"""
    from scripts.study_review import read_ratings, FIELDS
    cards = {"a":dict(answerable=True, cited=[{"number":1}])}
    file = tmp_path / "scores.csv"
    cases = [
        [{"匿名号":"a","回答分":"1.5","评分来源":"人工复核/测试"}],
        [{"匿名号":"b"}],
        [{"匿名号":"a"},{"匿名号":"a"}],
        [{"匿名号":"a","引用分":"2"}],
    ]
    for rows in cases:
        study_io.write_csv(file,rows,FIELDS,replace=True)
        with pytest.raises(ValueError):
            read_ratings(file,cards)
    study_io.write_csv(file,[{"匿名号":"a","复核意见":"还需要复核"}],FIELDS,replace=True)
    assert read_ratings(file,cards)["a"]["correctness"] is None
    study_io.write_csv(file,[{"匿名号":"a","回答分":0,"引用分":2,"评分来源":"模型初评"}],FIELDS,replace=True)
    parsed=read_ratings(file,cards)["a"]
    assert parsed["correctness"] == 0 and parsed["kind"] == "initial"


def test_restore_tamper_check(tmp_path):
    """输入摘要和单项计算结果同时校验，支持准确识别中断。"""
    from scripts.study_batch import checked_record, save_record
    saved = tmp_path / "one.json"
    save_record(saved,"a",{"answer":1})
    assert checked_record(saved,"a") == {"answer":1}
    with pytest.raises(ValueError):
        checked_record(saved,"b")
    modified = study_io.read(saved)
    modified["record"]["answer"] = 2
    study_io.write(saved,modified,replace=True)
    with pytest.raises(ValueError):
        checked_record(saved,"a")
