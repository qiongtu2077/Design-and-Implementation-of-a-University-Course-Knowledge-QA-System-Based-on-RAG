"""资料解析、水印清洗、OCR 兜底、分级错误与可追溯分块。"""
import io
import math
import re
import shutil
import subprocess
import tempfile
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import pymupdf
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from .config import settings
from .tables import Grid, annotate_pdf, eligible, record, table_records

CORRUPT = "文件已损坏或并非有效的 PDF/PPTX/DOCX 文档，请检查原文件"
ENCRYPTED = "文档已加密或禁止文本提取，请解除密码/权限保护后重新上传"
NO_SOFFICE = "检测到旧版 .ppt 且系统未安装 LibreOffice，请先在 PowerPoint 中另存为 .pptx 后上传"
SUPPORTED = {".pdf", ".pptx", ".ppt", ".docx", ".txt", ".md"}
HEADING = re.compile(r"^(第[一二三四五六七八九十百零\d]+[章节篇部讲]|\d{1,2}(\.\d{1,2}){1,2}(?!\.?\d)\s*[^\d.\s]|[一二三四五六七八九十]+、|[（(][一二三四五六七八九十]+[)）])")
MARKDOWN_HEADING = re.compile(r"^#{1,6}\s+\S")
CLAUSE_END = ("。", "；", "，", "、", ",", ";", "！", "？", "!", "?")
SENTENCE_END = ("。", "！", "？", "；", "：", ".", "!", "?", ";", ":", "”", "）", ")")
LIST_MARK = re.compile(r"^([•·●○■□▪◆◇▶►\-–—*]|\d{1,2}[.)、]|[（(]\d{1,2}[)）]|[①-⑳])\s*")
PAGE_NUMBER = re.compile(r"^([-—–]?\s*\d{1,4}\s*[-—–]?|第\s*\d+\s*页(\s*/?\s*共\s*\d+\s*页)?|\d{1,4}\s*/\s*\d{1,4}|page\s*\d+(\s*of\s*\d+)?)$", re.I)
PAGE_COUNTER = re.compile(r"\d+\s*/\s*\d+|第\s*\d+\s*页|page\s*\d+|^\d+\s|\s\d+$", re.I)
WATERMARK_HINT = re.compile(r"仅供(学习|参考|交流)|版权所有|未经(授权|许可)|禁止(转载|商用|传播)|文库|课程中心|资料下载|扫码|公众号|QQ群|微信|www\.|https?://|\.(com|cn|net|org)\b", re.I)
MATH_FONT = re.compile(r"math|symbol|mt ?extra|cmsy|cmmi|cmex|euclid", re.I)
VALID_CHAR = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")
TEXT_FLAGS = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES


class DocumentError(ValueError):
    """面向教师展示的资料处理硬失败原因，版本标记 failed 且不覆盖旧版。"""


@dataclass
class Block:
    """页内段落、是否为章节标题，以及是否位于页眉页脚区域。"""
    text: str
    heading: bool = False
    zone: str = ""
    spans: list = field(default_factory=list)
    grid: Grid | None = None


@dataclass
class Page:
    """保留教材页码或幻灯片编号的文本页。"""
    number: int
    text: str
    heading: str = ""
    blocks: list = field(default_factory=list)
    ocr: bool = False
    index_blocks: list = field(default_factory=list)


@dataclass
class ParsedDocument:
    """解析结果：可索引页面、局部告警与供人工核查的处理明细。"""
    pages: list
    warnings: list
    details: dict


class Report:
    """记录水印、OCR、模糊页、图片页等处理过程，最终汇总为告警。"""

    def __init__(self, parser):
        """初始化各类页码集合。"""
        self.parser = parser
        self.watermarks = defaultdict(lambda: dict(pages=set(), reason=""))
        self.ocr_pages, self.unreadable, self.image_pages, self.formula_pages, self.picture_slides = [], [], [], [], []
        self.ocr_confidence = {}
        self.extra = {}
        self.notes_slides = 0

    def watermark(self, text, reason, page):
        """登记一条被过滤的水印/页眉页脚文本。"""
        entry = self.watermarks[text[:60]]
        entry["pages"].add(page)
        entry["reason"] = entry["reason"] or reason


def valid_chars(text):
    """统计中英文与数字等有效字符数，用于判断文本层质量。"""
    return len(VALID_CHAR.findall(text or ""))


def normalize(text):
    """压缩空白并去除不可见字符；行首的 Wingdings 等符号字体私有区字符（课件项目符号）统一为“•”，避免界面显示方框。"""
    text = re.sub(r"[ \t\u3000\xa0\u2000-\u200a\u202f\u205f]+", " ", (text or "").replace("\x00", "").replace("\v", " ")).strip()
    return re.sub(r"^[\ue000-\uf8ff](?= |$)", "•", text)


def is_heading_line(line):
    """纯文本行的标题判定：Markdown 标题、章节编号与多级序号，排除普通列表项与长句。"""
    line = line.strip()
    if MARKDOWN_HEADING.match(line):
        return len(line) <= 80
    return bool(HEADING.match(line)) and len(line) <= 40 and not line.endswith(CLAUSE_END)


def heading_text(line):
    """去除 Markdown 标记后的标题文本。"""
    return line.strip().lstrip("#").strip()


def blocks_of(page):
    """按页内确切顺序标记来源。纯文字页面也保留空行和前导空白的实际长度。"""
    if page.index_blocks:
        return page.index_blocks
    if not page.blocks:
        result = []
        for match in re.finditer(r"[^\r\n]+", page.text):
            text = match[0].strip()
            if text:
                start = match.start() + len(match[0]) - len(match[0].lstrip())
                result.append(Block(text, is_heading_line(text), spans=[origin(page.number, start, len(text))]))
        return result
    offset = 0
    for block in page.blocks:
        if not block.spans:
            block.spans = [origin(page.number, offset, len(block.text))]
        offset += len(block.text) + 1
    return page.blocks


def origin(page, start, length, chunk_start=0, **metadata):
    """创建原页与片段之间的码点区间，左闭右开。"""
    return dict(page=page, page_start=start, page_end=start+length, chunk_start=chunk_start,
                chunk_end=chunk_start+length, kind="text") | metadata


def slice_spans(spans, start, end, target=0):
    """同步裁剪片段和原页的对应区间，合成分隔符不计入原文。"""
    clipped = []
    for span in spans:
        left, right = max(span["chunk_start"], start), min(span["chunk_end"], end)
        if left >= right:
            continue
        page_start = span["page_start"] + left - span["chunk_start"]
        clipped.append(dict(span, chunk_start=target+left-start, chunk_end=target+right-start,
                            page_start=page_start, page_end=page_start+right-left))
    return clipped


def page_list(numbers, limit=12):
    """把页码列表格式化为“第 3、7、12 页”或“第 3–7 页”；超过 limit 组时只列前几组并注明总页数。"""
    numbers = sorted(set(numbers))
    groups, start = [], None
    for index, number in enumerate(numbers):
        if start is None:
            start = number
        if index + 1 == len(numbers) or numbers[index + 1] != number + 1:
            groups.append(f"{start}–{number}" if number - start >= 2 else "、".join(str(value) for value in range(start, number + 1)))
            start = None
    text = "第 " + "、".join(groups[:limit]) + " 页"
    return text + (f"等共 {len(numbers)} 页" if len(groups) > limit else "")


# -------------------- 格式识别与分发 -------------------- #
def check_signature(path, suffix):
    """依据文件头识别损坏或伪造扩展名的文件。"""
    with path.open("rb") as handle:
        head = handle.read(2048)
    if suffix == ".pdf" and b"%PDF" not in head[:1024]:
        raise DocumentError(CORRUPT)
    if suffix in {".pptx", ".docx"}:
        member = "ppt/presentation.xml" if suffix == ".pptx" else "word/document.xml"
        try:
            with zipfile.ZipFile(path) as archive:
                if member not in archive.namelist():
                    raise DocumentError(CORRUPT)
        except zipfile.BadZipFile as error:
            raise DocumentError(CORRUPT) from error
    if suffix == ".ppt" and not head.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise DocumentError(CORRUPT)


def parse_document(path, progress=None):
    """解析 PDF/PPTX/PPT/DOCX/Markdown/TXT，清洗水印并按页级质量触发 OCR，返回告警与明细。"""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED:
        raise DocumentError("仅支持 PDF、PPTX、PPT、DOCX、Markdown 与 TXT 资料")
    if path.stat().st_size == 0:
        raise DocumentError("文件为空，请检查原文件")
    check_signature(path, suffix)
    report = Report(suffix.lstrip("."))
    if suffix == ".pdf":
        pages = parse_pdf(path, report, progress)
    elif suffix == ".pptx":
        pages = parse_pptx(path, report, progress)
    elif suffix == ".ppt":
        pages = parse_ppt(path, report, progress)
    elif suffix == ".docx":
        pages = parse_docx(path, report)
    else:
        pages = parse_text(path, suffix)
    clean_pages(pages, report)
    return finalize(pages, report)


# -------------------- PDF：字号标题、旋转/浅色水印、页级 OCR -------------------- #
def light(color):
    """判断文字颜色是否为浅灰/近白，常见于半透明水印层。"""
    red, green, blue = (color >> 16) & 255, (color >> 8) & 255, color & 255
    return (0.299 * red + 0.587 * green + 0.114 * blue) / 255 > 0.8


def body_style(document):
    """正文字号与加粗区分度：前 40 页按字符数加权取众数字号；跨页重复的行（数字归一后出现在过半页面，
    如带页码的页眉页脚）不参与统计，以免把页脚字号当成正文字号。正文字号文字中加粗占比达到 30%
    （课件常见整体加粗）时，加粗不再作为标题信号。"""
    sample = min(40, document.page_count)
    lines, seen = [], Counter()
    for index in range(sample):
        keys = set()
        for block in document[index].get_text("dict", flags=TEXT_FLAGS)["blocks"]:
            for line in block.get("lines", []):
                spans = [span for span in line["spans"] if span["text"].strip()]
                if spans:
                    key = digits_key(normalize("".join(span["text"] for span in spans)))
                    keys.add(key)
                    lines.append((key, spans))
        seen.update(keys)
    repeat_at = max(3, math.ceil(sample * 0.5)) if sample >= 4 else None
    sizes, bold, fallback = Counter(), Counter(), Counter()
    for key, spans in lines:
        repeated = repeat_at and seen[key] >= repeat_at
        for span in spans:
            size, count = round(span["size"], 1), len(span["text"].strip())
            fallback[size] += count
            if not repeated:
                sizes[size] += count
                bold[size] += count if span["flags"] & 16 else 0
    if not sizes:
        return dict(size=fallback.most_common(1)[0][0] if fallback else 11.0, bold=True)
    body = sizes.most_common(1)[0][0]
    return dict(size=body, bold=bold[body] < sizes[body] * 0.3)


def join_lines(left, right):
    """合并同一段落的折行：中文直接相连，英文补空格并处理连字符。"""
    if left.endswith("-") and right[:1].islower():
        return left[:-1] + right
    if left[-1:].isascii() and left[-1:].isalnum() and right[:1].isascii() and right[:1].isalnum():
        return f"{left} {right}"
    return left + right


def pdf_blocks(page, style, report, number):
    """提取页面段落：剔除旋转与大号浅色水印层，按字号/加粗/编号识别标题，记录页眉页脚区域。

    折行合并：上一行排满（右端距本页同字号文字的最右边界不足一个字宽）、字号相同且未在句末断开时，
    下一行视为续行并入同一段落，可跨越 PDF 文本块，也不论两行加粗是否一致；其余情况仅在同一文本块内、
    字号与加粗一致且上一段不是标题时合并（含同一行相邻的表格单元；同一行相距超过 6 个字宽的文字，
    如页脚两端的网址与页码，不合并）。续行必须位于上一行下方。标题字号以“全文正文字号”与“本页正文字号”中较大者为基准，
    避免课件中正文字号逐页不同时把整页要点都当成标题。"""
    height = page.rect.height or 1
    lines, math_font = [], False
    for index, block in enumerate(page.get_text("dict", sort=True, flags=TEXT_FLAGS)["blocks"]):
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            spans = [span for span in line["spans"] if span["text"].strip()]
            if not spans:
                continue
            text = normalize("".join(span["text"] for span in line["spans"]))
            size = max(span["size"] for span in spans)
            if abs(line["dir"][1]) > 0.2:
                report.watermark(text, "斜向/旋转文字层", number)
                continue
            if size >= style["size"] * 1.6 and all(light(span["color"]) for span in spans):
                report.watermark(text, "大号浅色文字层", number)
                continue
            math_font = math_font or any(MATH_FONT.search(span["font"]) for span in spans)
            y0, y1 = line["bbox"][1], line["bbox"][3]
            zone = "top" if y1 < height * 0.08 else "bottom" if y0 > height * 0.92 else ""
            lines.append(dict(text=text, size=size, bold=any(span["flags"] & 16 for span in spans), zone=zone, left=line["bbox"][0], right=line["bbox"][2], top=y0, bottom=y1, block=index))
    if settings.table_index:
        annotate_pdf(page, lines, report, number, normalize)
    sizes, edges = Counter(), {}
    for line in lines:
        if not line["zone"]:
            sizes[round(line["size"], 1)] += len(line["text"])
            edges[round(line["size"])] = max(edges.get(round(line["size"]), 0), line["right"])
    local = dict(style, size=max(style["size"], sizes.most_common(1)[0][0] if sizes else 0))
    paragraphs, previous = [], None
    for line in lines:
        text, size = line["text"], line["size"]
        full = line["right"] >= edges.get(round(size), line["right"]) - size
        joinable = previous and not line["zone"] and not previous["zone"] and abs(previous["size"] - size) < 0.6 and not LIST_MARK.match(text)
        below = joinable and line["top"] >= previous["bottom"] - size * 0.3
        near = below or (joinable and line["left"] - previous["right"] <= size * 6)
        wrapped = below and previous["full"] and not previous["text"].endswith(SENTENCE_END)
        same = near and previous["block"] == line["block"] and previous["bold"] == line["bold"] and not classify(previous, local)
        if (wrapped or same) and previous.get("grid") is line.get("grid"):
            previous.update(text=join_lines(previous["text"], text), full=full, block=line["block"], right=line["right"], bottom=line["bottom"])
        else:
            previous = dict(line, full=full)
            paragraphs.append(previous)
    blocks = [Block(item["text"], classify(item, local) and not item["zone"], item["zone"], grid=item.get("grid"))
              for item in paragraphs]
    return blocks, math_font


def classify(paragraph, style):
    """依据相对正文的字号、加粗与章节编号判定标题。句子、图中零散标注（有效字符少于 2 个）不算标题；
    以项目符号或序号开头的列表条目只有符合章节编号格式时才算标题；加粗仅在全文少见时才作为标题信号。"""
    text, body = paragraph["text"], style["size"]
    if len(text) > 50 or text.endswith(CLAUSE_END) or valid_chars(text) < 2:
        return False
    numbered = bool(HEADING.match(text)) and paragraph["size"] >= body * 0.98 and len(text) <= 40
    if LIST_MARK.match(text):
        return numbered
    big = paragraph["size"] >= body * 1.18
    bold = style["bold"] and paragraph["bold"] and paragraph["size"] >= body * 0.98 and len(text) <= 30
    return big or bold or numbered


def image_coverage(page):
    """估算图片覆盖的页面比例，用于识别扫描页与大图页。"""
    area = page.rect.width * page.rect.height or 1
    covered = 0.0
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"]) & page.rect
        if not rect.is_empty:
            covered += rect.width * rect.height
    return min(covered / area, 1.0)


def ocr_pdf_page(page):
    """按配置 DPI 渲染页面（最长边不超过 3000 像素）后执行 OCR。"""
    from .ocr import pixmap_image, recognize
    longest = max(page.rect.width, page.rect.height) or 1
    zoom = min(settings.ocr_dpi / 72, 3000 / longest)
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return recognize(pixmap_image(pixmap))


def apply_ocr(result, report, number):
    """OCR 结果达到字数与置信度门槛才采用，否则登记为模糊/纯插图页。"""
    report.ocr_confidence[number] = result["confidence"]
    if result["chars"] >= settings.ocr_min_chars and result["confidence"] >= settings.ocr_min_confidence:
        report.ocr_pages.append(number)
        return [Block(normalize(line), is_heading_line(line)) for line in result["lines"] if normalize(line)]
    report.unreadable.append(number)
    return None


def parse_pdf(path, report, progress):
    """逐页解析 PDF；加密/禁止复制直接失败，文本层过少且含大图的页面触发 OCR。"""
    try:
        document = pymupdf.open(path)
    except Exception as error:
        raise DocumentError(CORRUPT) from error
    with document:
        if document.needs_pass or not document.permissions & pymupdf.PDF_PERM_COPY:
            raise DocumentError(ENCRYPTED)
        if document.page_count == 0:
            raise DocumentError(CORRUPT)
        style = body_style(document)
        pages = []
        for index, page in enumerate(document):
            number = index + 1
            try:
                blocks, math_font = pdf_blocks(page, style, report, number)
            except Exception:
                blocks, math_font = [], False
            chars = sum(valid_chars(block.text) for block in blocks if not block.zone)
            coverage = image_coverage(page)
            parsed = Page(number, "", blocks=blocks)
            if chars < settings.ocr_min_chars and coverage >= 0.2:
                recognized = apply_ocr(ocr_pdf_page(page), report, number) if settings.ocr_enabled else report.unreadable.append(number)
                if recognized:
                    parsed.blocks, parsed.ocr = recognized, True
            elif coverage >= 0.6 and chars < 200:
                report.image_pages.append(number)
            if math_font:
                report.formula_pages.append(number)
            pages.append(parsed)
            if progress:
                progress(number, document.page_count)
        return pages


# -------------------- PPTX / PPT：组合形状、表格、讲者备注、图片 OCR -------------------- #
def parse_pptx(path, report, progress=None):
    """递归遍历组合形状，提取标题、正文、表格与讲者备注；纯图片页尝试识别图片文字。"""
    try:
        presentation = Presentation(path)
    except Exception as error:
        raise DocumentError(CORRUPT) from error
    pages, slides = [], list(presentation.slides)
    for index, slide in enumerate(slides, 1):
        title_shape = slide.shapes.title
        title = normalize(title_shape.text_frame.text) if title_shape is not None and title_shape.has_text_frame else ""
        blocks = [Block(title, True)] if title else []
        pictures = []

        def walk(shapes):
            """深度优先遍历形状树，GroupShape 内的文字同样纳入。"""
            for shape in shapes:
                if title_shape is not None and shape.shape_id == title_shape.shape_id:
                    continue
                if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                    walk(shape.shapes)
                elif shape.has_text_frame:
                    blocks.extend(Block(normalize(paragraph.text)) for paragraph in shape.text_frame.paragraphs if normalize(paragraph.text))
                elif shape.has_table:
                    rows = [[normalize(cell.text) for cell in row.cells] for row in shape.table.rows]
                    grid = None
                    if settings.table_index:
                        merged = any(cell.is_merge_origin or cell.is_spanned for row in shape.table.rows for cell in row.cells)
                        if not merged and eligible(rows) and not any("|" in cell for row in rows for cell in row):
                            grid = Grid(rows, "pptx")
                        else:
                            record(report, index, "合并单元格或无可靠表头，保留原行")
                    for row in rows:
                        cells = row if settings.table_index else list(dict.fromkeys(cell for cell in row if cell))
                        if any(cells):
                            blocks.append(Block(" | ".join(cells), grid=grid))
                elif picture(shape):
                    pictures.append(shape)

        walk(slide.shapes)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = [normalize(line) for line in slide.notes_slide.notes_text_frame.text.splitlines() if normalize(line)]
            if notes:
                report.notes_slides += 1
                blocks.append(Block("讲者备注：" + notes[0]))
                blocks.extend(Block(line) for line in notes[1:])
        parsed = Page(index, "", blocks=blocks)
        body_chars = sum(valid_chars(block.text) for block in blocks if not block.heading)
        if pictures and body_chars < settings.ocr_min_chars:
            recognized = ocr_pictures(pictures, report, index) if settings.ocr_enabled else None
            if recognized:
                parsed.blocks, parsed.ocr = blocks + recognized, True
            else:
                report.picture_slides.append(index)
        pages.append(parsed)
        if progress:
            progress(index, len(slides))
    return pages


def picture(shape):
    """判断形状是否带有可读取的位图（含已插入图片的占位符）。"""
    try:
        return shape.image is not None
    except Exception:
        return False


def ocr_pictures(pictures, report, number):
    """识别幻灯片中面积最大的至多 3 张位图，矢量图元文件跳过。"""
    from PIL import Image
    from .ocr import recognize
    lines, confidences = [], []
    for shape in sorted(pictures, key=lambda item: (item.width or 0) * (item.height or 0), reverse=True)[:3]:
        try:
            if shape.image.ext.lower() in {"wmf", "emf"}:
                continue
            image = Image.open(io.BytesIO(shape.image.blob))
            if image.width < 120 or image.height < 40:
                continue
            result = recognize(image)
        except Exception:
            continue
        lines.extend(result["lines"])
        confidences.append(result["confidence"])
    result = dict(lines=lines, confidence=max(confidences, default=0.0), chars=sum(len(line) for line in lines))
    if not confidences:
        return None
    blocks = apply_ocr(result, report, number)
    if blocks is None:
        report.unreadable.remove(number)
    return blocks


def find_soffice():
    """查找 LibreOffice 无头转换程序。"""
    found = shutil.which("soffice") or shutil.which("soffice.exe")
    if found:
        return found
    for candidate in (Path("C:/Program Files/LibreOffice/program/soffice.exe"), Path("C:/Program Files (x86)/LibreOffice/program/soffice.exe")):
        if candidate.exists():
            return str(candidate)
    return None


def parse_ppt(path, report, progress=None):
    """旧版 .ppt 经 LibreOffice 无头转换为 .pptx 后解析；未安装时给出可操作提示。"""
    soffice = find_soffice()
    if not soffice:
        raise DocumentError(NO_SOFFICE)
    with tempfile.TemporaryDirectory() as directory:
        try:
            subprocess.run([soffice, "--headless", "--convert-to", "pptx", "--outdir", directory, str(path)], capture_output=True, timeout=300, check=True)
        except (subprocess.SubprocessError, OSError) as error:
            raise DocumentError("旧版 .ppt 自动转换失败，请在 PowerPoint 中另存为 .pptx 后上传") from error
        converted = Path(directory) / f"{path.stem}.pptx"
        if not converted.exists():
            raise DocumentError("旧版 .ppt 自动转换失败，请在 PowerPoint 中另存为 .pptx 后上传")
        report.extra["converted_from"] = "ppt（LibreOffice 自动转换）"
        return parse_pptx(converted, report, progress)


# -------------------- DOCX：标题样式、表格与分页映射 -------------------- #
def parse_docx(path, report):
    """按正文顺序解析段落与表格；优先采用 Word 渲染分页，否则以分页符和字符预算映射页码。"""
    try:
        from docx import Document
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        document = Document(path)
    except Exception as error:
        raise DocumentError(CORRUPT) from error
    body = document.element.body
    rendered = next(body.iter(qn("w:lastRenderedPageBreak")), None) is not None
    report.extra["page_mapping"] = "Word 渲染分页" if rendered else "分页符 + 每页约 1800 字预算"
    pages, blocks, chars = [], [], 0

    def new_page():
        """结束当前页。"""
        nonlocal blocks, chars
        if blocks:
            pages.append(Page(len(pages) + 1, "", blocks=blocks))
        blocks, chars = [], 0

    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            text = normalize(paragraph.text)
            if rendered and next(child.iter(qn("w:lastRenderedPageBreak")), None) is not None and blocks:
                new_page()
            if not rendered and chars >= 1800 and text:
                new_page()
            if text:
                style = paragraph.style.name if paragraph.style is not None else ""
                heading = bool(re.match(r"^(heading|标题)\s*\d", style, re.I)) or style.lower() in {"title", "标题"} or (is_heading_line(text) and len(text) <= 30)
                blocks.append(Block(text, heading))
                chars += len(text)
            if not rendered and any(br.get(qn("w:type")) == "page" for br in child.iter(qn("w:br"))):
                new_page()
        elif child.tag == qn("w:tbl"):
            for row in Table(child, document).rows:
                cells = list(dict.fromkeys(normalize(cell.text) for cell in row.cells if normalize(cell.text)))
                if cells:
                    blocks.append(Block(" | ".join(cells)))
                    chars += sum(len(cell) for cell in cells)
    new_page()
    return pages


# -------------------- Markdown / TXT -------------------- #
def parse_text(path, suffix):
    """解码 UTF-8 或 GBK 文本；按换页符分页，过长无换页符时按 2000 字预算分页。"""
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise DocumentError("文本资料需为 UTF-8 或 GBK 编码，请转换后重新上传")
    parts = text.split("\f")
    if len(parts) == 1 and len(text) > 2000:
        parts, current = [], []
        for line in text.splitlines():
            current.append(line)
            if sum(len(item) + 1 for item in current) >= 2000:
                parts.append("\n".join(current))
                current = []
        if current:
            parts.append("\n".join(current))
    pages, fenced = [], False
    for index, part in enumerate(parts, 1):
        blocks = []
        for line in part.splitlines():
            if suffix == ".md" and line.strip().startswith("```"):
                fenced = not fenced
            if line.strip():
                blocks.append(Block(normalize(line), not fenced and is_heading_line(line)))
        pages.append(Page(index, "", blocks=blocks))
    return pages


# -------------------- 跨页清洗与汇总 -------------------- #
def digits_key(text):
    """含页码样式（“N / M”“第 N 页”“page N”或行首、行尾的独立数字）的行把数字归一并去掉空白，用于识别仅页码不同
    （含“41 / 110”与“100 /110”这类排版差异）的页眉页脚；
    其余行保持原文，避免把正文中数字不同的相似行（如示例输出）误判为重复。"""
    return re.sub(r"\d+", "#", re.sub(r"\s+", "", text)) if PAGE_COUNTER.search(text) else text


def clean_pages(pages, report):
    """删除页码、跨页高频重复文本、页眉页脚与含来源特征的水印行，生成页面文本与首个标题。
    重复判定先把数字归一（如“第5章 网络层 47 / 290”），带页码的页脚也能识别，并按首次出现的原文合并登记；
    数字逐页变化而其余文字不变的短行（至少 3 种写法）出现在 1/4 以上页面即视为带页码的页眉页脚。"""
    total = len(pages)
    counts, margins, first, variants = Counter(), Counter(), {}, defaultdict(set)
    for page in pages:
        page.blocks = [Block(normalize(block.text), block.heading, block.zone, grid=block.grid)
                       for block in page.blocks if normalize(block.text)]
        counts.update({digits_key(block.text) for block in page.blocks})
        margins.update({digits_key(block.text) for block in page.blocks if block.zone})
        for block in page.blocks:
            first.setdefault(digits_key(block.text), block.text)
            variants[digits_key(block.text)].add(block.text)
    repeat_at = max(3, math.ceil(total * (0.5 if total >= 8 else 0.7))) if total >= 4 else None
    numbered_at = max(3, math.ceil(total * 0.25)) if total >= 8 else None
    keyword_at = max(2, math.ceil(total * 0.2)) if total >= 2 else None
    for page in pages:
        kept = []
        for block in page.blocks:
            text, key = block.text, digits_key(block.text)
            if block.grid is not None:
                # 表格中的数值和列名不是页码或水印。
                kept.append(block)
                continue
            if PAGE_NUMBER.fullmatch(text):
                continue
            if (block.zone and margins[key] >= 3) or (numbered_at and 4 <= len(text) <= 40 and counts[key] >= numbered_at and len(variants[key]) >= 3):
                report.watermark(first[key], "页眉页脚", page.number)
                continue
            if repeat_at and 4 <= len(text) <= 40 and counts[key] >= repeat_at:
                report.watermark(first[key], "跨页高频重复", page.number)
                continue
            if keyword_at and len(text) <= 60 and counts[key] >= keyword_at and WATERMARK_HINT.search(text):
                report.watermark(first[key], "来源/版权水印", page.number)
                continue
            kept.append(block)
        page.blocks = kept
        page.text = "\n".join(block.text for block in kept)
        # 页面文本在此处定稿，后续跨页、切分与重叠只变换片段侧坐标。
        blocks_of(page)
        if settings.table_index:
            index_tables(page, report)
        page.heading = next((heading_text(block.text) for block in kept if block.heading), "")


def index_tables(page, report):
    """仅替换结构索引的可信表区。原页及固定分块始终使用页面文字。"""
    grouped = defaultdict(list)
    for block in page.blocks:
        if block.grid is not None:
            grouped[block.grid].append(block)
    if not grouped:
        return
    records = {}
    for grid, members in grouped.items():
        values = table_records(grid, members, page.text, page.number, settings.chunk_size)
        if values:
            records[grid] = [Block(text, spans=spans) for text, spans in values]
            record(report, page.number, "已恢复", grid)
        else:
            record(report, page.number, "单元格无法逐字对齐或超出片段长度，保留正文")
    for block in page.blocks:
        if block.grid not in records:
            page.index_blocks.append(block)
        elif block is grouped[block.grid][0]:
            page.index_blocks.extend(records[block.grid])


def finalize(pages, report):
    """全篇无有效文本时硬失败；部分页异常写入告警，处理明细供人工核查。"""
    total = len(pages)
    unreadable = sorted(set(report.unreadable))
    if sum(valid_chars(page.text) for page in pages) < 20:
        if unreadable:
            span = f"第 {unreadable[0]}–{unreadable[-1]} 页" if len(unreadable) > 1 else f"第 {unreadable[0]} 页"
            raise DocumentError(f"未能从文档中识别出清晰可读文本（{span}图像过糊或纯插图），建议使用 300 DPI 以上清晰扫描件或文本版 PDF")
        raise DocumentError("未提取到有效文本：文档可能为空白、纯图片或扫描件，请提供文本版资料或 300 DPI 以上清晰扫描件")
    warnings = []
    if unreadable:
        warnings.append(f"共 {total} 页，已成功索引 {total - len(unreadable)} 页；{page_list(unreadable)}图像模糊或为纯插图，文本提取不完整，请核查原文")
    if report.picture_slides:
        warnings.append(f"{page_list(report.picture_slides)}仅含图片且未识别出文字，请核查原文")
    if report.image_pages:
        warnings.append(f"{page_list(report.image_pages)}含大面积图片，图中内容未纳入索引")
    if report.formula_pages:
        warnings.append(f"{page_list(report.formula_pages)}含公式字体，公式文本可能不完整，请核查原文")
    watermarks = sorted(({"text": text, "pages": len(entry["pages"]), "reason": entry["reason"]} for text, entry in report.watermarks.items()), key=lambda item: -item["pages"])
    details = dict(parser=report.parser, pages=total, ocr_pages=sorted(report.ocr_pages), unreadable_pages=unreadable,
                   ocr_confidence={str(key): value for key, value in sorted(report.ocr_confidence.items())},
                   watermarks=watermarks[:30], watermark_count=len(watermarks), notes_slides=report.notes_slides, **report.extra)
    return ParsedDocument(pages, warnings, details)


# -------------------- 分块：固定窗口（对照组，算法保持 v1 不变）与跨页结构感知 -------------------- #
def chunk_pages(pages, strategy, size=600, overlap=100):
    """按固定窗口或章节段落切分，同时保留准确的起止页面。"""
    chunks = []
    if size <= 0 or not 0 <= overlap < size:
        raise ValueError("分块长度必须为正且重叠必须小于分块长度")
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
                ranges = [origin(page.number, max(left, start)-left, min(right, end)-max(left, start), max(left, start)-start)
                          for left, right, page in spans if max(left, start) < min(right, end)]
                chunks.append(dict(text=text[start:end], heading=covered[0].heading, page_start=covered[0].number,
                                   page_end=covered[-1].number, source_spans=ranges))
            if end == len(text):
                break
        return chunks
    return structure_chunks(pages, size, overlap)


def structure_chunks(pages, size, overlap):
    """章节标题处切分并跨页续接同一章节（含重复上一页标题的幻灯片续页）；标题与其后正文合并，过长段落按窗口重叠切分。"""
    chunks, heading = [], ""
    state = dict(text="", heading="", start=None, end=None, headings_only=False, spans=[])

    def emit(text, start, end, chunk_heading, spans):
        """输出一个片段。"""
        if text.strip():
            chunks.append(dict(text=text, heading=chunk_heading, page_start=start, page_end=end, source_spans=spans))

    def flush():
        """输出当前缓存并清空。"""
        emit(state["text"], state["start"], state["end"], state["heading"], state["spans"])
        state.update(text="", start=None, end=None, headings_only=False, spans=[])

    def append(text, number, only_heading, spans):
        """把段落追加到当前缓存，记录起止页。"""
        target = len(state["text"]) + int(bool(state["text"]))
        state["spans"].extend(slice_spans(spans, 0, len(text), target))
        if not state["text"]:
            state.update(text=text, start=number, headings_only=only_heading)
        else:
            state.update(text=f"{state['text']}\n{text}", headings_only=state["headings_only"] and only_heading)
        state.update(end=number, heading=heading)

    for page in pages:
        blocks = blocks_of(page)
        if not blocks:
            continue
        if state["text"] and blocks[0].heading and heading_text(blocks[0].text) == heading:
            # 幻灯片续页常重复上一页标题：视为同一章节续接，去掉重复的标题行。
            blocks = blocks[1:]
        # 页边界：新页以标题开头，或上一页语义已完整且片段已过半时切分；否则同一章节跨页续接。
        elif state["text"] and not state["headings_only"]:
            if blocks[0].heading or (state["text"].rstrip().endswith(SENTENCE_END) and len(state["text"]) >= size // 2):
                flush()
        for block in blocks:
            text = block.text
            offset = 0
            if block.heading:
                if state["text"] and (not state["headings_only"] or len(state["text"]) + len(text) + 1 > size):
                    flush()
                heading = heading_text(text)
                if len(text) > size:
                    text = text[:size]
                append(text, page.number, True, block.spans)
                continue
            if state["text"] and len(state["text"]) + len(text) + 1 > size:
                if state["headings_only"] and len(state["text"]) + 1 < size and block.spans[0]["kind"] != "table":
                    # 标题不单独成块：与正文开头合并后再按窗口切分剩余部分。
                    room = size - len(state["text"]) - 1
                    mapped = state["spans"] + slice_spans(block.spans, 0, room, size-room)
                    emit(state["text"] + "\n" + text[:room], state["start"], page.number, heading, mapped)
                    offset = max(room - overlap, room // 2, 1)
                    state.update(text="", start=None, end=None, headings_only=False, spans=[])
                else:
                    flush()
            while len(text) - offset > size:
                emit(text[offset:offset+size], page.number, page.number, heading, slice_spans(block.spans, offset, offset+size))
                offset += size - overlap
            append(text[offset:], page.number, False, slice_spans(block.spans, offset, len(text)))
    flush()
    return chunks


def index_text(chunk, strategy):
    """结构分块以“章节标题 + 正文”参与 BM25 与向量索引；固定分块保持原文本。"""
    heading, text = chunk.get("heading") or "", chunk["text"]
    if strategy != "structure" or not heading or heading in text[: len(heading) + 8]:
        return text
    return f"{heading}\n{text}"
