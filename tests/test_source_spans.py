"""按位置投影回原文，验证折行、重复、窗口重叠及发布失败行为。"""
import pytest
from backend.db import connect
from backend.parsing import Page, chunk_pages, slice_spans
from tests.test_workflow import create_course, upload


def check_slices(chunks, pages):
    """每处原文必须在原页同一位置，人工分隔换行除外。"""
    source = {p.number: p.text for p in pages}
    for item in chunks:
        marks = set()
        for s in item["source_spans"]:
            a, b = s["chunk_start"], s["chunk_end"]
            assert source[s["page"]][s["page_start"]:s["page_end"]] == item["text"][a:b]
            marks.update(range(a, b))
        assert all(i in marks or c.isspace() for i, c in enumerate(item["text"]))


@pytest.mark.parametrize("strategy", ["fixed", "structure"])
def test_repeated_text_and_overlap(strategy):
    """同句第二次出现保留第二处偏移，包括表情符号与空白行。"""
    pages = [Page(1, "# 标题🔥\n\n相同句子。\n相同句子。\n" + "甲乙丙丁" * 23), Page(2, "# 标题🔥\n下页内容。")]
    chunks = chunk_pages(pages, strategy, 24, 7)
    check_slices(chunks, pages)
    first = chunks[0]
    pos = first["text"].rindex("相同")
    clipped = slice_spans(first["source_spans"], pos, pos+2)
    assert clipped[0]["page_start"] == pages[0].text.rindex("相同")


def test_cross_page_and_title_continue():
    """续页去掉重复标题但保留真正的原文坐标。"""
    pages = [Page(1, "# 传输层\n可靠传输依赖"), Page(2, "# 传输层\n确认与重传。")]
    chunks = chunk_pages(pages, "structure")
    assert len(chunks) == 1 and chunks[0]["source_spans"][-1]["page_start"] == len("# 传输层\n")
    check_slices(chunks, pages)
    pages = [Page(1, "# 边界标题\n" + "段落" * 120)]
    check_slices(chunk_pages(pages, "structure", 30, 8), pages)


@pytest.mark.parametrize("kind", ["vectors", "transaction"])
def test_index_failure_does_not_replace_old_version(client, teacher, monkeypatch, kind):
    """向量半批写入和业务提交异常都必须撤回新版，重试后仅剩一份。"""
    service = client.app.state.knowledge
    course = create_course(client, teacher)
    old = upload(client, teacher, course, "第一版课程包含网络传输层、连接释放过程以及可靠交付机制。" * 3)
    original = service.vectors.upsert
    if kind == "vectors":
        def broken(*args, **kwargs):
            """模拟某批向量入库后应用故障。"""
            original(*args, **kwargs)
            raise RuntimeError("中断")
        monkeypatch.setattr(service.vectors, "upsert", broken)
    else:
        with connect() as db:
            db.execute("""CREATE TRIGGER reject_chunk BEFORE INSERT ON chunks
                          BEGIN SELECT RAISE(FAIL, '测试事务失败'); END""")
    doc = upload(client, teacher, course, "第二版包含了全新的网络协议和课程内容。" * 110, old["id"])
    assert {x["version"] for x in service.current_chunks(course, "structure")} == {1}
    with connect() as db:
        assert db.execute("SELECT status FROM versions WHERE id=?", (doc["version_id"],)).fetchone()[0] == "failed"
        assert db.execute("SELECT count(*) FROM pages WHERE version_id=?", (doc["version_id"],)).fetchone()[0] == 0
        db.execute("DROP TRIGGER IF EXISTS reject_chunk")
    monkeypatch.setattr(service.vectors, "upsert", original)
    assert client.post(f"/api/versions/{doc['version_id']}/retry", headers=teacher).status_code == 202
    assert {x["version"] for x in service.current_chunks(course, "structure")} == {2}
    with connect() as db:
        assert service.vectors.count("course_chunks").count == db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
