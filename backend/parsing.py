"""资料解析、页级清理和可追溯分块。"""
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import pymupdf
from pptx import Presentation


@dataclass
class Page:
    """保留教材页码或幻灯片编号的文本页。"""
    number: int
    text: str
    heading: str = ""


def parse_document(path):
    """解析 PDF、PPTX、Markdown 与 UTF-8 文本，不执行 OCR。"""
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        with pymupdf.open(path) as pdf:
            pages = [Page(index + 1, page.get_text(sort=True)) for index, page in enumerate(pdf)]
    elif suffix == ".pptx":
        pages = []
        for index, slide in enumerate(Presentation(path).slides):
            texts = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    texts.append(shape.text)
                elif shape.has_table:
                    texts.extend(" | ".join(cell.text for cell in row.cells) for row in shape.table.rows)
            pages.append(Page(index + 1, "\n\n".join(texts), slide.shapes.title.text if slide.shapes.title else ""))
    else:
        pages = [Page(index + 1, text) for index, text in enumerate(Path(path).read_text(encoding="utf-8-sig").split("\f"))]
    # 页边重复行仅在至少三页且覆盖大多数页面时删除，避免删掉正常知识点。
    edges = Counter(line.strip() for page in pages for line in set(page.text.splitlines()[:1] + page.text.splitlines()[-1:]) if line.strip())
    repeated = {line for line, count in edges.items() if len(pages) >= 3 and count >= max(3, len(pages) * 0.7)}
    for page in pages:
        lines = [re.sub(r"[ \t\u3000]+", " ", line).strip() for line in page.text.replace("\x00", "").splitlines()]
        page.text = "\n".join(line for line in lines if line and line not in repeated and not re.fullmatch(r"[-—]?\s*\d+\s*[-—]?", line))
        page.heading = page.heading or next((line.lstrip("# ") for line in page.text.splitlines() if re.match(r"^(#{1,6}\s|第.+[章节]|\d+[.、]\s*|[一二三四五六七八九十]+、)", line)), "")
    if sum(len(page.text) for page in pages) < 20:
        raise ValueError("未提取到有效文本：扫描件或图片课件请先完成 OCR 后再上传")
    return pages


def chunk_pages(pages, strategy, size=600, overlap=100):
    """按固定窗口或章节段落切分，同时保留准确的起止页面。"""
    chunks = []
    if strategy == "fixed":
        text = "\n".join(page.text for page in pages)
        spans, offset = [], 0
        for page in pages:
            spans.append((offset, offset + len(page.text), page))
            offset += len(page.text) + 1
        for start in range(0, len(text), size - overlap):
            end = min(start + size, len(text))
            covered = [page for left, right, page in spans if left < end and right > start]
            if covered and text[start:end].strip():
                chunks.append(dict(text=text[start:end], heading=covered[0].heading, page_start=covered[0].number, page_end=covered[-1].number))
            if end == len(text):
                break
    else:
        for page in pages:
            current, heading = "", page.heading
            for paragraph in page.text.splitlines():
                is_heading = bool(re.match(r"^(#{1,6}\s|第.+[章节]|\d+[.、]\s*|[一二三四五六七八九十]+、)", paragraph))
                if current and (is_heading or len(current) + len(paragraph) + 1 > size):
                    chunks.append(dict(text=current, heading=heading, page_start=page.number, page_end=page.number))
                    current = ""
                if is_heading:
                    heading = paragraph.lstrip("# ")
                # 过长单段仍受长度上限约束，局部窗口重叠保持上下文。
                while len(paragraph) > size:
                    chunks.append(dict(text=paragraph[:size], heading=heading, page_start=page.number, page_end=page.number))
                    paragraph = paragraph[size - overlap:]
                current = f"{current}\n{paragraph}".strip()
            if current:
                chunks.append(dict(text=current, heading=heading, page_start=page.number, page_end=page.number))
    return chunks
