"""规则矩形、空值、重复值及不可恢复表格的边界用例。"""
import pymupdf
import pytest
from pptx import Presentation
from pptx.util import Inches
from backend.config import settings
from backend.parsing import parse_document, chunk_pages
from backend.tables import eligible
from tests.test_source_spans import check_slices
from tests.test_parsing import fast_ocr
from tests.samples import scan_image, scanned_pdf

COMPARISON = [["项目", "甲协议", "乙协议"], ["连接", "不需要", "需要"], ["交付", "无保证", "有保证"]]
NUMBERS = [["类别", "地址范围", "主机数"], ["甲类", "A001", "128"], ["乙类", "B002", "256"]]
REPEAT = [["条件", "发送方", "接收方"], ["确认", "重复值", "重复值"], ["响应", "", "等待回复"]]


def slide_table(path, rows, merged=False):
    """制作含原生表格的演示文件，同时保留普通标题。"""
    slides = Presentation()
    slide = slides.slides.add_slide(slides.slide_layouts[5])
    slide.shapes.title.text = "计算机网络课程实验资料中的表格字段及使用说明"
    table = slide.shapes.add_table(len(rows), len(rows[0]), Inches(1), Inches(2), Inches(8), Inches(3)).table
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            table.cell(i, j).text = value
    if merged:
        table.cell(0, 0).merge(table.cell(0, 1))
    slides.save(path)
    return path


def pdf_table(path, rows, grid=True):
    """用原生线框和逐格文字构造表格，防止依赖外部素材。"""
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 90), "这段普通正文不属于表格，必须完整保留。", fontname="china-s", fontsize=13)
        if grid:
            for i in range(len(rows)+1):
                page.draw_line((40, 140+50*i), (40+150*len(rows[0]), 140+50*i))
            for j in range(len(rows[0])+1):
                page.draw_line((40+150*j, 140), (40+150*j, 140+50*len(rows)))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                if value:
                    page.insert_text((48+150*j, 170+50*i), value, fontname="china-s" if not value.isascii() else "helv", fontsize=12)
        doc.save(path)
    return path


@pytest.mark.parametrize("rows", [COMPARISON, NUMBERS, REPEAT])
@pytest.mark.parametrize("slides", [False, True])
def test_reliable_table(rows, slides, tmp_path, monkeypatch):
    """按行列逐个确认原始值，空位不可被补写，重复值必须各有出处。"""
    monkeypatch.setattr(settings, "table_index", True)
    file = slide_table(tmp_path/"table.pptx", rows) if slides else pdf_table(tmp_path/"table.pdf", rows)
    parsed = parse_document(file)
    page, = parsed.pages
    summary = parsed.details["tables"]
    assert summary["recovered"] == 1, summary
    expected = [" ｜ ".join((rows[0][0], cells[0], rows[0][j], cells[j]))
                for cells in rows[1:] for j in range(1,len(cells)) if cells[j]]
    facts = [b.text for b in page.index_blocks if b.spans[0]["kind"] == "table"]
    assert facts == expected and summary["values"] == len(expected)
    assert summary["empty"] == 4-len(expected)
    check_slices_for_table(page)
    assert " ｜ " not in chunk_pages([page], "fixed")[0]["text"]
    if not slides:
        assert "这段普通正文" in page.text


def check_slices_for_table(page):
    """逐个核对表头、行名和原值的独立位置，跳过合成分隔符。"""
    for c in chunk_pages([page], "structure"):
        for s in c["source_spans"]:
            assert c["text"][s["chunk_start"]:s["chunk_end"]] == page.text[s["page_start"]:s["page_end"]]


def test_table_fallbacks(tmp_path, monkeypatch):
    """无表头、合并和普通双栏正文不得强行配对。"""
    monkeypatch.setattr(settings, "table_index", True)
    for name, rows, merged in (("无表头", [["甲", "乙"], ["消息", "回复"]], False), ("合并", COMPARISON, True)):
        parsed = parse_document(slide_table(tmp_path/(name+".pptx"), rows, merged))
        assert parsed.details["tables"]["recovered"] == 0 and parsed.pages[0].text
    dual = parse_document(pdf_table(tmp_path/"dual.pdf", [["左边正文", "右边正文"]]*3, grid=False))
    assert "左边正文" in dual.pages[0].text and not dual.pages[0].index_blocks
    check_slices(chunk_pages(dual.pages, "structure"), dual.pages)


def test_borderless_columns_and_scan(tmp_path, monkeypatch, fast_ocr):
    """有明确多列对齐的文本与无文字层的图片分别处理。"""
    monkeypatch.setattr(settings, "table_index", True)
    document = parse_document(pdf_table(tmp_path/"aligned.pdf", COMPARISON, grid=False))
    assert document.details["tables"]["recovered"] == 1
    scan = parse_document(scanned_pdf(tmp_path/"scan.pdf", [scan_image()]))
    assert scan.pages[0].ocr and not scan.pages[0].index_blocks


def test_two_column_fact_list_is_not_a_header(tmp_path, monkeypatch):
    """第 178 页同类键值对的第一行是数据，不能作为后续各行的属性。"""
    monkeypatch.setattr(settings, "table_index", True)
    rows = [["提供的服务", "面向连接还是面向非连接"], ["协议", "多种协议"], ["编址", "两种编址方式"]]
    parsed = parse_document(slide_table(tmp_path/"两列.pptx", rows))
    assert not eligible(rows) and parsed.details["tables"]["recovered"] == 0
    assert not parsed.pages[0].index_blocks and "协议 | 多种协议" in parsed.pages[0].text
    assert eligible([["协议","功能"], ["甲","单播"], ["乙","广播"]])
    assert eligible([["地址类别","地 址"], ["甲类","值一"], ["乙类","值二"]])
