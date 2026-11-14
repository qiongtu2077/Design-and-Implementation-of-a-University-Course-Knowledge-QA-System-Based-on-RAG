"""验证分块来源、RRF 公式与引用契约。"""
from backend.models import GeneratedAnswer
from backend.parsing import Page, chunk_pages
from backend.qa import validate_citations
from backend.retrieval import reciprocal_rank_fusion


def test_fixed_chunks_keep_cross_page_spans():
    """固定窗口跨页时仍能准确定位起止页。"""
    pages = [Page(1, "甲" * 80), Page(2, "乙" * 80)]
    chunks = chunk_pages(pages, "fixed", size=100, overlap=20)
    assert chunks[0]["page_start"] == 1 and chunks[0]["page_end"] == 2
    assert all(len(chunk["text"]) <= 100 for chunk in chunks)
    assert chunks[-1]["page_end"] == 2


def test_structure_preserves_headings_and_bounded_paragraphs():
    """结构分块保持章节标题与对应页面，长段落仍受上限约束。"""
    pages = [Page(3, "# TCP\n" + "可靠传输" * 50 + "\n# UDP\n数据报服务不保留连接状态。")]
    chunks = chunk_pages(pages, "structure", size=80, overlap=10)
    assert all(len(chunk["text"]) <= 80 and chunk["page_start"] == 3 for chunk in chunks)
    assert chunks[-1]["heading"] == "UDP" and "数据报" in chunks[-1]["text"]


def test_rrf_combines_ranks_instead_of_raw_scores():
    """跨通道重复出现的证据获得两次倒数排名贡献。"""
    ranking, scores = reciprocal_rank_fusion([["a", "b"], ["c", "b"]])
    assert ranking[0] == "b"
    assert scores["b"] == 2 / 62


def test_invalid_inline_or_declared_citation_refuses_answer():
    """文内或声明中出现伪造编号时，答案不能被标记为可信回答。"""
    evidence = [{"number": 1}]
    for text, citations in [("没有出处", []), ("内容[99]", [1]), ("内容[1]", [1, 99])]:
        _, valid, refused = validate_citations(GeneratedAnswer(answer=text, citations=citations, status="answered"), evidence)
        assert refused and not valid
    text, valid, refused = validate_citations(GeneratedAnswer(answer="可靠内容[1]", citations=[1], status="answered"), evidence)
    assert not refused and valid == [1] and text == "可靠内容[1]"
