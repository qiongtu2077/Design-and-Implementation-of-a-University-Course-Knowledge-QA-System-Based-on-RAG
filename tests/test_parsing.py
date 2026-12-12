"""F1.2 解析增强：加密/损坏/模糊硬失败、局部告警、OCR 兜底、水印清洗、跨页分块与多格式提取。"""
import pytest
from backend.config import settings
from backend.parsing import CORRUPT, ENCRYPTED, DocumentError, Page, chunk_pages, page_list, parse_document
from tests import samples


@pytest.fixture
def fast_ocr(monkeypatch):
    """测试中以 150 DPI 渲染待识别页面，缩短 CPU OCR 耗时。"""
    monkeypatch.setattr(settings, "ocr_dpi", 150)
    monkeypatch.setattr(settings, "ocr_enabled", True)


def test_encrypted_and_copy_protected_pdfs_fail_with_reason(tmp_path):
    """需要密码或禁止复制文本的 PDF 均给出解除保护的提示。"""
    for path in samples.encrypted_pdfs(tmp_path):
        with pytest.raises(DocumentError, match=ENCRYPTED):
            parse_document(path)


def test_corrupt_or_fake_files_fail_with_reason(tmp_path):
    """文件头不合法、压缩包损坏或缺少核心部件时提示文件损坏。"""
    for path in samples.broken_files(tmp_path):
        with pytest.raises(DocumentError, match=CORRUPT):
            parse_document(path)


def test_scanned_page_ocr_and_blurred_scan_failure(tmp_path, fast_ocr):
    """清晰扫描页经 OCR 入库并标记；全篇严重模糊时给出 300 DPI 建议。"""
    clear = parse_document(samples.scanned_pdf(tmp_path / "清晰扫描.pdf", [samples.scan_image()]))
    assert clear.pages[0].ocr and clear.details["ocr_pages"] == [1]
    assert "可靠字节流" in clear.pages[0].text and clear.details["ocr_confidence"]["1"] >= settings.ocr_min_confidence
    with pytest.raises(DocumentError, match=r"未能从文档中识别出清晰可读文本（第 1 页图像过糊或纯插图）.*300 DPI"):
        parse_document(samples.scanned_pdf(tmp_path / "模糊扫描.pdf", [samples.scan_image(blur=8)]))


def test_nine_good_pages_and_one_blurred_page_is_ready_with_warning(tmp_path, fast_ocr):
    """9 页正常 + 1 页模糊：解析成功，告警准确指出第 10 页。"""
    parsed = parse_document(samples.mixed_pdf(tmp_path / "混合.pdf"))
    assert len(parsed.pages) == 10 and parsed.details["unreadable_pages"] == [10]
    assert parsed.warnings[0] == "共 10 页，已成功索引 9 页；第 10 页图像模糊或为纯插图，文本提取不完整，请核查原文"
    assert all("知识点" in page.text for page in parsed.pages[:9]) and not parsed.pages[9].text


def test_watermark_layers_headers_and_page_numbers_are_removed(tmp_path):
    """斜向水印、大号浅色水印、页眉来源与页码都不进入正文，并登记供人工核查。"""
    parsed = parse_document(samples.watermarked_pdf(tmp_path / "水印.pdf"))
    text = "\n".join(page.text for page in parsed.pages)
    for mark in ("仅供学习交流", "样本水印", "课程中心", "第 1 页"):
        assert mark not in text
    assert all(f"第{number}讲正文" in parsed.pages[number - 1].text for number in range(1, 7))
    reasons = {item["text"]: item["reason"] for item in parsed.details["watermarks"]}
    assert reasons["仅供学习交流"] == "斜向/旋转文字层" and reasons["样本水印"] == "大号浅色文字层"
    assert reasons["某某大学课程中心 内部学习资料"] == "页眉页脚"


def test_structure_chunks_continue_paragraph_across_pages():
    """同一章节未结束的段落跨页合并并记录起止页；新页以标题开头或上页语义完整时切分。"""
    first = "计算机网络采用分层体系结构，" * 12 + "各层之间通过接口"
    pages = [Page(1, "# 第一章 网络体系结构\n" + first), Page(2, "向上层提供服务，下层为上层屏蔽实现细节。")]
    chunks = chunk_pages(pages, "structure", 600, 100)
    assert len(chunks) == 1
    assert chunks[0]["page_start"] == 1 and chunks[0]["page_end"] == 2 and chunks[0]["heading"] == "第一章 网络体系结构"
    assert "各层之间通过接口\n向上层提供服务" in chunks[0]["text"]
    headed = chunk_pages([pages[0], Page(2, "# 第二章 物理层\n物理层规定传输媒体的接口特性。")], "structure", 600, 100)
    assert [(chunk["page_start"], chunk["page_end"], chunk["heading"]) for chunk in headed] == [(1, 1, "第一章 网络体系结构"), (2, 2, "第二章 物理层")]
    finished = chunk_pages([Page(1, "# 第一章 概述\n" + "分组交换按存储转发方式传送分组。" * 20), Page(2, "电路交换在通信前建立专用物理通路。")], "structure", 600, 100)
    assert finished[-1]["page_start"] == 2 and finished[0]["page_end"] == 1


def test_slide_pdf_footer_short_points_and_repeated_titles(tmp_path):
    """课件 PDF：字符数多于正文、带逐页页码的小号页脚不左右正文字号判断并被清除；无标点的短要点不算标题；
    标题相同的续页并入同一片段且不重复标题；页码列表过长时只列前几组，不出现重复的“页”字。"""
    parsed = parse_document(samples.slide_pdf(tmp_path / "课件.pdf"))
    assert "课程讲义" not in chr(10).join(page.text for page in parsed.pages)
    headings = [block.text for page in parsed.pages for block in page.blocks if block.heading]
    assert headings == [title for title, _ in samples.SLIDES]
    chunks = chunk_pages(parsed.pages, "structure", 600, 100)
    assert [(chunk["heading"], chunk["page_start"], chunk["page_end"]) for chunk in chunks] == [
        ("传输层概述", 1, 1), ("TCP 拥塞控制", 2, 3), ("UDP 协议", 4, 4), ("端口与套接字", 5, 5), ("连接管理", 6, 6)]
    assert chunks[1]["text"].count("TCP 拥塞控制") == 1 and "慢开始" in chunks[1]["text"] and "线性增长" in chunks[1]["text"]
    assert page_list(range(1, 40, 2)) == "第 1、3、5、7、9、11、13、15、17、19、21、23 页等共 20 页"


def test_docx_headings_tables_and_page_breaks(tmp_path):
    """Word 标题样式识别为章节，表格逐行提取，分页符映射页码。"""
    parsed = parse_document(samples.docx_file(tmp_path / "讲义.docx"))
    assert [page.heading for page in parsed.pages] == ["第一章 传输层", "第二章 网络层"]
    assert "TCP | 面向连接、可靠" in parsed.pages[0].text and parsed.details["page_mapping"].startswith("分页符")
    chunks = chunk_pages(parsed.pages, "structure", 600, 100)
    assert chunks[0]["heading"] == "第一章 传输层" and chunks[-1]["heading"] == "第二章 网络层"


def test_pptx_nested_groups_tables_and_speaker_notes(tmp_path):
    """嵌套组合形状、表格与讲者备注全部纳入幻灯片正文。"""
    parsed = parse_document(samples.pptx_file(tmp_path / "课件.pptx"))
    page = parsed.pages[0]
    assert page.heading == "TCP 三次握手" and parsed.details["notes_slides"] == 1
    for text in ("第一次握手：客户端发送 SYN 报文段", "第二次握手：服务器返回 SYN 与 ACK", "第三次握手 | ACK", "讲者备注：强调握手的目的在于同步双方初始序号", "并防止已失效的连接请求"):
        assert text in page.text


def test_text_encodings_and_markdown_code_fences(tmp_path):
    """GBK 文本可解码；Markdown 代码块中的 # 注释不被当作标题。"""
    gbk = tmp_path / "讲义.txt"
    gbk.write_bytes("第一章 概述\n计算机网络是互连的自治计算机集合。".encode("gbk"))
    assert parse_document(gbk).pages[0].heading == "第一章 概述"
    markdown = tmp_path / "代码.md"
    markdown.write_text("# 套接字编程\n示例代码如下：\n```python\n# 创建套接字\nsock = socket.socket()\n```\n", encoding="utf-8")
    parsed = parse_document(markdown)
    assert parsed.pages[0].heading == "套接字编程"
    assert [block.text for block in parsed.pages[0].blocks if block.heading] == ["# 套接字编程"]
