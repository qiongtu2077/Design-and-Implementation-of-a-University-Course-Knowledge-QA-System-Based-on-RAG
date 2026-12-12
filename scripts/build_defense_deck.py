"""生成毕业答辩 PPT（18 页，16:9），输出到 文档/答辩材料/知课-毕业答辩汇报.pptx。

- 第 13–16 页的数字与图表只读取系统导出的实验 JSON（含逐题 rows）与分块消融 JSON，图表为可在 PowerPoint 中编辑的原生图表；
  未提供导出文件或回答尚未评分时显示占位说明。脚本中不写入任何实验指标。
- 讲者备注取自《答辩PPT大纲与口播讲稿.md》各页的“讲稿”段落，讲稿修改后重新运行即可同步。
- 界面截图读取 reports/ui/ 下的 v2 截图，缺失时显示待采集占位框。

用法：
    python -m scripts.build_defense_deck --experiment reports/raw/<实验ID>.json --ablation reports/raw/chunk_ablation_<时间>.json
"""
import argparse
import json
import statistics
import uuid
from collections import Counter
from pathlib import Path
from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION, XL_TICK_MARK
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE, PP_PLACEHOLDER
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt
from backend.config import Settings

ROOT = Path(__file__).resolve().parents[1]
MATERIALS = ROOT / "文档" / "答辩材料"

# -------------------- 视觉规范：与系统界面同一套品牌色 -------------------- #
FONT = "Microsoft YaHei"
MONO = "Consolas"
GREEN, GREEN_DARK, MINT = "176B55", "15523F", "EAF3EE"
INK, MUTED, LINE, WHITE = "263B34", "6B7A73", "DDE3DC", "FFFFFF"
AMBER, SERIOUS, BASELINE = "C99A1A", "C8553D", "C7CFC3"
# 组别配色与前端、论文图表一致（已做色觉缺陷校验），颜色跟随组别而非排名。
GROUP_COLORS = {"fixed_vector": "3A78C2", "structure_vector": "E0782F", "structure_bm25": "1F9A7A",
                "structure_hybrid": "C99A1A", "structure_hybrid_rerank": "8B5FD0", "direct_baseline": "D0577F"}
SHORT_LABELS = {"fixed_vector": "固定分块+向量", "structure_vector": "结构分块+向量", "structure_bm25": "结构分块+BM25",
                "structure_hybrid": "结构分块+融合", "structure_hybrid_rerank": "融合+重排序", "direct_baseline": "直接问答基线"}
STAGE_COLORS = {"embed_ms": "5B7F95", "bm25_ms": "8FB08A", "vector_ms": "C9A46B", "fusion_ms": "B07A8C", "rerank_ms": "7C6AA8"}
STAGE_LABELS = {"embed_ms": "查询嵌入", "bm25_ms": "分词与 BM25", "vector_ms": "向量查询", "fusion_ms": "排序与融合", "rerank_ms": "重排序"}
CATEGORY_ORDER = ["术语查询", "概念解释", "知识比较", "综合分析", "资料外问题"]
SPLIT_NAMES = {"test": "测试集", "dev": "开发集"}

LEFT, RIGHT = 0.6, 12.733
CONTENT_W = RIGHT - LEFT
KICKERS = {1: "一  研究背景与内容", 2: "二  系统设计与实现", 3: "三  实验与分析", 4: "四  总结与展望"}


def rgb(value):
    """十六进制颜色转换为 RGBColor。"""
    return RGBColor.from_string(value)


def text_width(text, size):
    """按字号粗略估计单行文字宽度（英寸），用于排布标签胶囊。"""
    return sum(1.0 if ord(char) > 0x2E80 else 0.56 for char in text) * size / 72


# -------------------- 基础绘制 -------------------- #
def bullet(paragraph, color=GREEN, indent=0.24):
    """为段落设置项目符号（写入 buChar，而不是在文字里放圆点）。"""
    pPr = paragraph._p.get_or_add_pPr()
    pPr.set("marL", str(int(Inches(indent))))
    pPr.set("indent", str(-int(Inches(indent))))
    clr = etree.SubElement(pPr, qn("a:buClr"))
    etree.SubElement(clr, qn("a:srgbClr")).set("val", color)
    etree.SubElement(pPr, qn("a:buSzPct")).set("val", "100000")
    etree.SubElement(pPr, qn("a:buFont")).set("typeface", "Arial")
    etree.SubElement(pPr, qn("a:buChar")).set("char", "•")


def fill_text(frame, paragraphs, *, size=16, color=INK, bold=False, align=PP_ALIGN.LEFT, line=1.12, after=0, font=None):
    """写入多段文字。段落可以是字符串、(文字, 样式) 元组列表，或带 runs/bullet/size 等键的字典。"""
    if isinstance(paragraphs, str):
        paragraphs = [paragraphs]
    frame.clear()
    for index, spec in enumerate(paragraphs):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        if isinstance(spec, dict):
            options, runs = spec, spec.get("runs") or [(spec.get("text", ""), {})]
        elif isinstance(spec, str):
            options, runs = {}, [(spec, {})]
        else:
            options, runs = {}, spec
        paragraph.alignment = options.get("align", align)
        paragraph.line_spacing = options.get("line", line)
        paragraph.space_after = Pt(options.get("after", after))
        if options.get("before"):
            paragraph.space_before = Pt(options["before"])
        if options.get("bullet"):
            bullet(paragraph, options.get("bullet_color", GREEN))
        for text, style in runs:
            run = paragraph.add_run()
            run.text = text
            run.font._rPr.set("lang", "zh-CN")
            run.font._rPr.set("altLang", "en-US")
            run.font.size = Pt(style.get("size", options.get("size", size)))
            run.font.bold = style.get("bold", options.get("bold", bold))
            run.font.color.rgb = rgb(style.get("color", options.get("color", color)))
            name = style.get("font", options.get("font", font))
            if name:
                run.font.name = name


def text(slide, x, y, w, h, paragraphs, *, anchor=MSO_ANCHOR.TOP, margin=0.0, name=None, **style):
    """添加文本框（自动带 txBox 标记，读屏软件按文本朗读）。"""
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = shape.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = Inches(margin)
    frame.vertical_anchor = anchor
    fill_text(frame, paragraphs, **style)
    if name:
        shape.name = name
    return shape


def rect(slide, x, y, w, h, *, fill=None, line=None, line_w=1.0, radius=0.12, dash=False, name=None, kind=None):
    """圆角矩形（radius 为英寸）；去掉默认阴影，文字默认深色。"""
    kind = kind or (MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE)
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    if kind == MSO_SHAPE.ROUNDED_RECTANGLE and radius:
        shape.adjustments[0] = min(0.5, radius / min(w, h))
    if fill:
        shape.fill.solid()
        shape.fill.fore_color.rgb = rgb(fill)
    else:
        shape.fill.background()
    if line:
        shape.line.color.rgb = rgb(line)
        shape.line.width = Pt(line_w)
        if dash:
            shape.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    else:
        shape.line.fill.background()
    shape.shadow.inherit = False
    if name:
        shape.name = name
    return shape


def label(shape, paragraphs, *, anchor=MSO_ANCHOR.MIDDLE, margin=(0.12, 0.06), **style):
    """在形状内写字。margin 为（左右，上下）英寸。"""
    frame = shape.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.margin_left = frame.margin_right = Inches(margin[0])
    frame.margin_top = frame.margin_bottom = Inches(margin[1])
    frame.vertical_anchor = anchor
    fill_text(frame, paragraphs, **style)
    return shape


def circle(slide, cx, cy, d, content, *, fill=GREEN, color=WHITE, size=14, name=None):
    """以 (cx, cy) 为圆心的编号圆点，贯穿全稿的视觉母题。"""
    shape = rect(slide, cx - d / 2, cy - d / 2, d, d, fill=fill, radius=None, kind=MSO_SHAPE.OVAL, name=name)
    return label(shape, [{"text": content, "align": PP_ALIGN.CENTER}], margin=(0, 0), size=size, color=color, bold=True)


def arrow(slide, x1, y1, x2, y2, *, color=MUTED, width=1.5, dash=False):
    """带三角箭头的直线连接线。"""
    connector = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    connector.line.color.rgb = rgb(color)
    connector.line.width = Pt(width)
    if dash:
        connector.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    tail = etree.SubElement(connector.line._get_or_add_ln(), qn("a:tailEnd"))
    tail.set("type", "triangle")
    tail.set("w", "med")
    tail.set("len", "med")
    return connector


def chevron(slide, cx, cy, *, color=MUTED, size=0.16):
    """流程步骤之间的小三角。"""
    shape = rect(slide, cx - size / 2, cy - size / 2, size, size, fill=color, radius=None, kind=MSO_SHAPE.ISOSCELES_TRIANGLE)
    shape.rotation = 90
    return shape


def chip(slide, x, y, content, *, size=14, fill=WHITE, line=LINE, color=INK, bold=False, h=0.42, pad=0.16):
    """按文字宽度排布的标签胶囊，返回右边界。"""
    w = text_width(content, size) + pad * 2
    label(rect(slide, x, y, w, h, fill=fill, line=line, radius=h / 2), [{"text": content, "align": PP_ALIGN.CENTER}],
          margin=(0.04, 0), size=size, color=color, bold=bold)
    return x + w


def chip_row(slide, x, y, w, h, items, *, sizes=(13, 12, 11), gap=0.14, pad=0.13):
    """一行模块胶囊：优先等宽排布，放不下时按文字比例分配，并自动选能放下的最大字号。"""
    for size in sizes:
        natural = [text_width(item, size) + pad * 2 for item in items]
        if sum(natural) + gap * (len(items) - 1) <= w:
            break
    uniform = (w - gap * (len(items) - 1)) / len(items)
    if all(width <= uniform for width in natural):
        widths = [uniform] * len(items)
    else:
        extra = (w - gap * (len(items) - 1) - sum(natural)) / len(items)
        widths = [width + extra for width in natural]
    for item, width in zip(items, widths):
        label(rect(slide, x, y, width, h, fill=WHITE, line=LINE, radius=0.1), [{"text": item, "align": PP_ALIGN.CENTER}],
              size=size, color=INK, margin=(0.02, 0))
        x += width + gap


def picture(slide, path, x, y, w, h, alt):
    """按比例缩放截图并居中放入框内，写入替代文字。"""
    with Image.open(path) as image:
        width, height = image.size
    scale = min(w / width, h / height)
    pw, ph = width * scale, height * scale
    shape = slide.shapes.add_picture(str(path), Inches(x + (w - pw) / 2), Inches(y + (h - ph) / 2), Inches(pw), Inches(ph))
    shape.line.color.rgb = rgb(LINE)
    shape.line.width = Pt(0.75)
    shape._element.nvPicPr.cNvPr.set("descr", alt)
    return shape


def pending(slide, x, y, w, h, title, detail):
    """数据或截图尚未生成时的占位框：明确写出将由哪个文件生成，不放任何示例数字。"""
    box = rect(slide, x, y, w, h, fill="F7FAF8", line="AAB5AE", dash=True, radius=0.12)
    label(box, [{"text": title, "align": PP_ALIGN.CENTER, "bold": True, "size": 16, "after": 6},
                {"text": detail, "align": PP_ALIGN.CENTER, "size": 12, "color": MUTED}], margin=(0.3, 0.2))
    return box


def screenshot(slide, ui_dir, name, x, y, w, h, caption):
    """放置 reports/ui 下的截图，缺失时放待采集占位框；下方附图注。"""
    path = ui_dir / name
    if path.exists():
        picture(slide, path, x, y, w, h - 0.38, caption)
    else:
        pending(slide, x, y, w, h - 0.38, "截图待采集", f"reports/ui/{name}")
    text(slide, x, y + h - 0.32, w, 0.3, [{"text": caption, "align": PP_ALIGN.CENTER}], size=12, color=MUTED)


def bar_chart(slide, x, y, w, h, categories, series, *, kind=XL_CHART_TYPE.COLUMN_CLUSTERED, fmt="0.00", axis_fmt=None,
              ymax=None, major=None, labels=True, title=None, legend=True, gap=70, overlap=-10, axis_title=None):
    """原生柱/条形图：细网格、隐藏数值轴线、统一字号；series 为 (名称, 数值列表, 颜色)。"""
    data = CategoryChartData(number_format=fmt)
    data.categories = categories
    for name, values, _ in series:
        data.add_series(name, values)
    chart = slide.shapes.add_chart(kind, Inches(x), Inches(y), Inches(w), Inches(h), data).chart
    chart.font.size = Pt(11)
    chart.font.color.rgb = rgb(INK)
    if title:
        chart.has_title = True
        frame = chart.chart_title.text_frame
        frame.text = title
        run = frame.paragraphs[0].runs[0]
        run.font.size = Pt(14)
        run.font.bold = True
        run.font.color.rgb = rgb(INK)
    else:
        chart.has_title = False
    chart.has_legend = legend
    if legend:
        chart.legend.position = XL_LEGEND_POSITION.TOP
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(11)
    plot = chart.plots[0]
    plot.gap_width = gap
    plot.overlap = overlap
    for plot_series, (_, _, color) in zip(plot.series, series):
        plot_series.format.fill.solid()
        plot_series.format.fill.fore_color.rgb = rgb(color)
        plot_series.invert_if_negative = False
    if labels:
        plot.has_data_labels = True
        data_labels = plot.data_labels
        data_labels.font.size = Pt(10)
        data_labels.font.color.rgb = rgb(INK)
        data_labels.number_format = fmt
        data_labels.number_format_is_linked = False
        data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
    value_axis = chart.value_axis
    value_axis.minimum_scale = 0
    if ymax is not None:
        value_axis.maximum_scale = ymax * (1.12 if labels else 1.0)
    if major:
        value_axis.major_unit = major
    value_axis.has_major_gridlines = True
    value_axis.major_gridlines.format.line.color.rgb = rgb("E8ECE6")
    value_axis.major_gridlines.format.line.width = Pt(0.75)
    value_axis.format.line.fill.background()
    value_axis.major_tick_mark = XL_TICK_MARK.NONE
    value_axis.tick_labels.font.size = Pt(10)
    value_axis.tick_labels.font.color.rgb = rgb(MUTED)
    value_axis.tick_labels.number_format = axis_fmt or fmt
    value_axis.tick_labels.number_format_is_linked = False
    if axis_title:
        value_axis.has_title = True
        value_axis.axis_title.text_frame.text = axis_title
        value_axis.axis_title.text_frame.paragraphs[0].runs[0].font.size = Pt(10)
        value_axis.axis_title.text_frame.paragraphs[0].runs[0].font.color.rgb = rgb(MUTED)
    category_axis = chart.category_axis
    category_axis.format.line.color.rgb = rgb(BASELINE)
    category_axis.major_tick_mark = XL_TICK_MARK.NONE
    category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    category_axis.tick_labels.font.size = Pt(11)
    category_axis.tick_labels.font.color.rgb = rgb(INK)
    return chart


# -------------------- 版式、主题与分节 -------------------- #
def apply_theme(prs):
    """把品牌色与中文字体写入主题，PowerPoint 中新增元素也沿用这套样式。"""
    part = prs.slide_master.part.part_related_by(RT.THEME)
    root = etree.fromstring(part.blob)
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    scheme = root.find(".//a:clrScheme", ns)
    scheme.set("name", "知课")
    colors = dict(dk1=INK, lt1=WHITE, dk2=GREEN_DARK, lt2=MINT, accent1=GREEN, accent2=AMBER, accent3="3A78C2",
                  accent4="E0782F", accent5="1F9A7A", accent6="8B5FD0", hlink=GREEN, folHlink=MUTED)
    for tag, value in colors.items():
        element = scheme.find(f"a:{tag}", ns)
        for child in list(element):
            element.remove(child)
        etree.SubElement(element, qn("a:srgbClr")).set("val", value)
    fonts = root.find(".//a:fontScheme", ns)
    fonts.set("name", "知课")
    for kind in ("majorFont", "minorFont"):
        group = fonts.find(f"a:{kind}", ns)
        group.find("a:latin", ns).set("typeface", FONT)
        group.find("a:ea", ns).set("typeface", FONT)
        for font in group.findall("a:font", ns):
            if font.get("script") == "Hans":
                font.set("typeface", FONT)
    part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def style_placeholder(placeholder, size, color, *, bold=True, align="l", anchor="b"):
    """把字号、颜色与对齐写入版式占位符的 lstStyle，幻灯片标题据此继承。"""
    body = placeholder._element.txBody
    body.find(qn("a:bodyPr")).set("anchor", anchor)
    style = body.find(qn("a:lstStyle"))
    if style is None:
        style = etree.Element(qn("a:lstStyle"))
        body.find(qn("a:bodyPr")).addnext(style)
    for child in list(style):
        style.remove(child)
    level = etree.SubElement(style, qn("a:lvl1pPr"))
    level.set("marL", "0")
    level.set("indent", "0")
    level.set("algn", align)
    etree.SubElement(etree.SubElement(level, qn("a:spcBef")), qn("a:spcPts")).set("val", "0")
    etree.SubElement(level, qn("a:buNone"))
    run = etree.SubElement(level, qn("a:defRPr"))
    run.set("sz", str(size * 100))
    run.set("b", "1" if bold else "0")
    etree.SubElement(etree.SubElement(run, qn("a:solidFill")), qn("a:srgbClr")).set("val", color)


def layout_text(layout, shape_id, name, x, y, w, h, content, *, align="l", field=False):
    """在版式上放置页脚或页码（页码为 slidenum 域，随页面自动编号）。"""
    A, P = "http://schemas.openxmlformats.org/drawingml/2006/main", "http://schemas.openxmlformats.org/presentationml/2006/main"
    run = (f'<a:fld id="{{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}}" type="slidenum"><a:rPr lang="zh-CN" sz="1000"><a:solidFill><a:srgbClr val="{MUTED}"/></a:solidFill></a:rPr><a:t>‹#›</a:t></a:fld>'
           if field else f'<a:r><a:rPr lang="zh-CN" sz="1000"><a:solidFill><a:srgbClr val="{MUTED}"/></a:solidFill></a:rPr><a:t>{content}</a:t></a:r>')
    xml = (f'<p:sp xmlns:a="{A}" xmlns:p="{P}"><p:nvSpPr><p:cNvPr id="{shape_id}" name="{name}"/><p:cNvSpPr txBox="1"/><p:nvPr userDrawn="1"/></p:nvSpPr>'
           f'<p:spPr><a:xfrm><a:off x="{int(Inches(x))}" y="{int(Inches(y))}"/><a:ext cx="{int(Inches(w))}" cy="{int(Inches(h))}"/></a:xfrm>'
           f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
           f'<p:txBody><a:bodyPr wrap="none" lIns="0" tIns="0" rIns="0" bIns="0" anchor="ctr"/><a:lstStyle/><a:p><a:pPr algn="{align}"/>{run}</a:p></p:txBody></p:sp>')
    layout.shapes._spTree.append(etree.fromstring(xml))


def setup_layouts(prs):
    """封面/致谢用深色“标题幻灯片”版式，内容页用“仅标题”版式；占位符按 16:9 重新定位。"""
    cover = prs.slide_layouts[0]
    cover.background.fill.solid()
    cover.background.fill.fore_color.rgb = rgb(GREEN_DARK)
    for placeholder in cover.placeholders:
        kind = placeholder.placeholder_format.type
        if kind == PP_PLACEHOLDER.CENTER_TITLE:
            placeholder.left, placeholder.top, placeholder.width, placeholder.height = Inches(0.8), Inches(1.75), Inches(7.1), Inches(2.0)
            style_placeholder(placeholder, 36, WHITE, anchor="b")
        elif kind == PP_PLACEHOLDER.SUBTITLE:
            placeholder.left, placeholder.top, placeholder.width, placeholder.height = Inches(0.8), Inches(3.95), Inches(7.1), Inches(0.6)
            style_placeholder(placeholder, 18, "BFE3D2", bold=False, anchor="t")
    content = prs.slide_layouts[5]
    for placeholder in content.placeholders:
        if placeholder.placeholder_format.type == PP_PLACEHOLDER.TITLE:
            placeholder.left, placeholder.top, placeholder.width, placeholder.height = Inches(LEFT), Inches(0.62), Inches(CONTENT_W), Inches(0.72)
            style_placeholder(placeholder, 30, INK)
    layout_text(content, 901, "Footer", LEFT, 7.02, 6.0, 0.25, "知课 · 基于检索增强生成的高校课程知识问答系统")
    layout_text(content, 902, "Slide Number", RIGHT - 1.0, 7.02, 1.0, 0.25, "", align="r", field=True)
    return cover, content


def add_sections(prs, sections):
    """写入 PowerPoint 分节（p14:sectionLst），在幻灯片浏览视图中按章节折叠。"""
    p14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
    presentation = prs.part._element
    ext_list = presentation.find(qn("p:extLst"))
    if ext_list is None:
        ext_list = etree.SubElement(presentation, qn("p:extLst"))
    ext = etree.Element(qn("p:ext"))
    ext.set("uri", "{521415D9-36F7-43E2-AB2F-B90AF26B5E84}")
    ext_list.insert(0, ext)
    section_list = etree.SubElement(ext, f"{{{p14}}}sectionLst", nsmap={"p14": p14})
    ids = [entry.get("id") for entry in prs.slides._sldIdLst]
    for name, numbers in sections:
        section = etree.SubElement(section_list, f"{{{p14}}}section")
        section.set("name", name)
        section.set("id", "{" + str(uuid.uuid5(uuid.NAMESPACE_URL, "zhike-defense/" + name)).upper() + "}")
        slide_ids = etree.SubElement(section, f"{{{p14}}}sldIdLst")
        for number in numbers:
            etree.SubElement(slide_ids, f"{{{p14}}}sldId").set("id", ids[number - 1])


def load_notes(path):
    """读取讲稿：每个“## 第N页”下“**讲稿**：”之后的段落作为该页讲者备注。"""
    notes, current, collecting = {}, None, False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## 第") and "页" in line:
            current = int(line[4:line.index("页")])
            collecting = False
        elif current and line.startswith("**讲稿**："):
            notes[current] = line.removeprefix("**讲稿**：").strip()
            collecting = True
        elif collecting and line.strip() and not line.startswith("**") and not line.startswith("#"):
            notes[current] += "\n" + line.strip()
        elif line.startswith("**"):
            collecting = False
    return notes


# -------------------- 实验数据读取（只读导出文件，不估计） -------------------- #
def short(group):
    """组别短名。"""
    return SHORT_LABELS.get(group["key"], group.get("label", group["key"]))


def leaders(groups, metric):
    """取指标最高的组；并列时写成“某组等 N 组并列”。"""
    best = max(group[metric] for group in groups)
    tied = [group for group in groups if abs(group[metric] - best) < 1e-9]
    return best, short(tied[0]) if len(tied) == 1 else f"{short(tied[0])}等 {len(tied)} 组并列"


def answer_scored(experiment):
    """回答已生成且至少有一条评分时才绘制回答质量。"""
    return bool(experiment and experiment.get("generation_enabled") and (experiment.get("scoring") or {}).get("scored"))


def source_line(experiment, path):
    """结果页底部的数据来源注记。"""
    parts = [f"数据来源：{path.name}"]
    if experiment.get("dataset_sha256"):
        parts.append(f"数据集 SHA256 {experiment['dataset_sha256'][:12]}…")
    if experiment.get("count"):
        split = experiment.get("split", "")
        parts.append(f"{SPLIT_NAMES.get(split, split + ' 集')} {experiment['count']} 题")
    return " · ".join(parts)


# -------------------- 各页 -------------------- #
def content_slide(prs, layout, title, kicker=None):
    """仅标题版式的内容页；章节提示写在标题上方。"""
    slide = prs.slides.add_slide(layout)
    slide.shapes.title.text = title
    if kicker:
        text(slide, LEFT, 0.3, 6.0, 0.3, kicker, size=12, color=GREEN, bold=True)
    return slide


def s01_cover(prs, cover, _):
    slide = prs.slides.add_slide(cover)
    slide.shapes.title.text = "基于检索增强生成的高校课程知识问答系统设计与实现"
    slide.placeholders[1].text = "知课 ZHIKE · 本科毕业设计答辩"
    text(slide, 0.9, 5.0, 7.0, 1.3, [
        [("学　　生：", {"color": "BFE3D2"}), ("陈锦昀", {})],
        [("指导教师：", {"color": "BFE3D2"}), ("胡振稳", {})],
        [("学　　院：", {"color": "BFE3D2"}), ("黄冈师范学院计算机学院", {})],
    ], size=15, color=WHITE, after=4)
    # 右侧示意：一次可溯源问答（证据卡先于回答，回答要点带编号）。
    x, w = 8.55, 4.2
    question = rect(slide, x, 1.45, w, 0.8, fill="1E6550", radius=0.14)
    label(question, [[("学生提问  ", {"color": "BFE3D2", "size": 12}), ("TCP 与 UDP 有什么区别？", {"bold": True})]], size=15, color=WHITE, margin=(0.25, 0.05))
    for index, (number, source) in enumerate([("1", "第 5 章 传输层 · 第 12 页"), ("2", "第 5 章 传输层 · 第 18 页")]):
        card = rect(slide, x + 0.35, 2.5 + index * 0.68, w - 0.35, 0.56, fill="EAF3EE", radius=0.1)
        label(card, [[(f"[{number}]  ", {"bold": True, "color": GREEN}), (source, {})]], size=13, color=INK, margin=(0.2, 0.03))
    answer = rect(slide, x, 3.98, w, 1.62, fill=WHITE, radius=0.14)
    label(answer, [{"runs": [("TCP 面向连接，提供可靠字节流 ", {}), ("[1]", {"bold": True, "color": GREEN})], "after": 6},
                   {"runs": [("UDP 无连接，尽最大努力交付 ", {}), ("[2]", {"bold": True, "color": GREEN})], "after": 6},
                   {"runs": [("每个要点都能打开原文核查", {"size": 12, "color": MUTED})]}],
          anchor=MSO_ANCHOR.MIDDLE, size=14, color=INK, margin=(0.25, 0.12))
    text(slide, x, 5.75, w, 0.3, [{"text": "示意：回答要点逐条绑定证据编号", "align": PP_ALIGN.RIGHT}], size=11, color="BFE3D2")
    return slide


def s02_outline(prs, layout, _):
    slide = content_slide(prs, layout, "汇报提纲")
    items = [("01", "研究背景与内容", "课程答疑的痛点、研究现状与本文切入点"),
             ("02", "系统设计与实现", "总体架构、资料处理、分块与混合检索、可溯源问答、刷题与学情"),
             ("03", "实验与分析", "四组检索方案、直接问答基线与分块长度消融"),
             ("04", "总结与展望", "完成的工作、不足与改进方向")]
    w, gap = 2.81, 0.3
    for index, (number, title, detail) in enumerate(items):
        x = LEFT + index * (w + gap)
        rect(slide, x, 2.3, w, 3.3, fill=MINT, radius=0.16)
        text(slide, x + 0.35, 2.6, w - 0.7, 0.8, number, size=40, color=GREEN, bold=True)
        text(slide, x + 0.35, 3.6, w - 0.7, 0.5, title, size=20, bold=True)
        text(slide, x + 0.35, 4.25, w - 0.7, 1.2, detail, size=14, line=1.3)
    return slide


def s03_background(prs, layout, _):
    slide = content_slide(prs, layout, "研究背景与问题", KICKERS[1])
    cards = [("资料分散", "教材、课件、实验指导分散在多个文件中，同一知识点要反复查找、自行整合"),
             ("回答无出处", "通用大模型不了解本课程的讲授范围，可能给出貌似合理却无从核查的答案"),
             ("教学反馈难", "教师重复解答相似问题，难以及时掌握班级的薄弱知识点")]
    w, gap = 3.85, 0.29
    for index, (title, detail) in enumerate(cards):
        x = LEFT + index * (w + gap)
        rect(slide, x, 1.7, w, 3.4, fill=WHITE, line=LINE, radius=0.16)
        circle(slide, x + 0.75, 2.45, 0.7, f"{index + 1:02d}", size=16)
        text(slide, x + 0.4, 3.1, w - 0.8, 0.5, title, size=20, bold=True)
        text(slide, x + 0.4, 3.7, w - 0.8, 1.3, detail, size=15, line=1.3)
    banner = rect(slide, LEFT, 5.45, CONTENT_W, 1.05, fill=GREEN_DARK, radius=0.16)
    label(banner, [[("目标  ", {"color": "BFE3D2", "size": 16}), ("回答有出处 · 资料外明确拒答 · 问答—练习—学情闭环的课程助手", {"bold": True})]],
          size=20, color=WHITE, margin=(0.4, 0.05))
    return slide


def s04_status(prs, layout, _):
    slide = content_slide(prs, layout, "研究现状与切入点", KICKERS[1])
    text(slide, LEFT, 1.65, 6.2, 0.45, "已有研究", size=20, bold=True, color=GREEN)
    rows = [("[1][2]", "RAG 框架与综述：效果取决于全流程"),
            ("[3][4][21]", "检索：稠密检索、BM25 与倒数排名融合"),
            ("[5][6][7]", "分块：策略需与文档结构和任务匹配"),
            ("[8]–[16]", "课程与校园问答系统的工程实践"),
            ("[17][18][19]", "引用质量、长上下文与 RAG 评价")]
    for index, (refs, detail) in enumerate(rows):
        y = 2.3 + index * 0.82
        chip(slide, LEFT, y, refs, size=13, fill=MINT, line=None, color=GREEN, bold=True)
        text(slide, LEFT + 1.75, y, 4.6, 0.42, detail, size=15, anchor=MSO_ANCHOR.MIDDLE)
    rect(slide, 7.2, 1.65, RIGHT - 7.2, 4.95, fill=GREEN_DARK, radius=0.18)
    text(slide, 7.6, 1.95, 4.7, 0.5, "本文切入点", size=20, bold=True, color=WHITE)
    points = ["适配带水印、扫描页的真实公开课件", "流式多轮问答下的严格引用校验", "从问答扩展到练习、批改与班级学情", "固定条件下用真实资料做对比实验"]
    for index, point in enumerate(points):
        y = 2.75 + index * 0.92
        circle(slide, 7.95, y + 0.25, 0.5, str(index + 1), fill=AMBER, color=INK, size=14)
        text(slide, 8.45, y, 4.0, 0.5, point, size=16, color=WHITE, anchor=MSO_ANCHOR.MIDDLE)
    return slide


def s05_route(prs, layout, _):
    slide = content_slide(prs, layout, "研究内容与技术路线", KICKERS[1])
    steps = [("课程资料", "PDF · PPTX · DOCX"), ("解析清洗", "水印过滤 · OCR"), ("双策略分块", "固定 · 结构感知"),
             ("混合检索", "BM25 · 向量 · RRF"), ("可溯源生成", "要点 + 编号校验"), ("学习应用", "问答 · 刷题 · 学情")]
    w, gap = 1.78, 0.29
    for index, (title, detail) in enumerate(steps):
        x = LEFT + index * (w + gap)
        highlight = index in (2, 3, 4)
        box = rect(slide, x, 1.8, w, 1.55, fill=GREEN if highlight else MINT, radius=0.14)
        label(box, [{"text": title, "align": PP_ALIGN.CENTER, "bold": True, "size": 17, "after": 4},
                    {"text": detail, "align": PP_ALIGN.CENTER, "size": 12}], color=WHITE if highlight else INK, margin=(0.08, 0.08))
        if index < len(steps) - 1:
            chevron(slide, x + w + gap / 2, 2.575, color="9AA79F")
    span_x = LEFT + 2 * (w + gap)
    experiment = rect(slide, span_x, 3.6, 3 * w + 2 * gap, 0.55, fill=None, line=GREEN, dash=True, radius=0.12)
    label(experiment, [{"text": "对比实验：4 组检索方案 · 直接问答基线 · 分块长度消融", "align": PP_ALIGN.CENTER}], size=14, color=GREEN, bold=True)
    text(slide, LEFT, 4.7, 1.2, 0.42, "技术栈", size=14, color=MUTED, bold=True, anchor=MSO_ANCHOR.MIDDLE)
    x = LEFT + 1.0
    for name in ["Vue 3 + Vite", "FastAPI", "SQLite（WAL）", "Qdrant Local", "Ollama", "BGE-M3", "Qwen2.5:3b", "uv"]:
        x = chip(slide, x, 4.7, name, size=14) + 0.14
    note = rect(slide, LEFT, 5.55, CONTENT_W, 0.9, fill=MINT, radius=0.14)
    label(note, [[("本地部署  ", {"bold": True, "color": GREEN}), ("全部模型在本机运行，一台 8 GB 显存笔记本即可完成全部流程；课程资料与学生数据不离开本机", {})]],
          size=15, color=INK, margin=(0.35, 0.05))
    return slide


def s06_architecture(prs, layout, _):
    slide = content_slide(prs, layout, "系统总体架构", KICKERS[2])
    layers = [("表示层", ["Vue 3 课程工作台", "流式问答", "原文抽屉", "学情图表"]),
              ("接口层", ["账号", "课程", "资料", "问答", "练习", "班级", "实验", "系统"]),
              ("业务层", ["解析与 OCR", "分块检索", "可溯源问答", "出题批改", "学情统计", "对比实验"]),
              ("数据层", ["SQLite 业务库（17 张表）", "Qdrant Local（1024 维）", "原文件 · 嵌入缓存"]),
              ("模型层", ["Ollama · BGE-M3", "Ollama · Qwen2.5:3b", "RapidOCR", "交叉编码器（可选）"])]
    row_h, gap, top, diagram_w = 0.86, 0.14, 1.62, 8.35
    for index, (name, modules) in enumerate(layers):
        y = top + index * (row_h + gap)
        label(rect(slide, LEFT, y, 1.25, row_h, fill=GREEN, radius=0.12), [{"text": name, "align": PP_ALIGN.CENTER}], size=15, color=WHITE, bold=True)
        rect(slide, LEFT + 1.4, y, diagram_w - 1.4, row_h, fill=MINT, radius=0.12)
        chip_row(slide, LEFT + 1.55, y + 0.2, diagram_w - 1.7, row_h - 0.4, modules)
    points = [("单进程多线程", "推理锁串行进入 Ollama，避免多个请求争抢显存"),
              ("零运维存储", "SQLite 与 Qdrant Local 都无需单独部署服务"),
              ("平滑升级", "结构变更幂等迁移，已有数据库无需重建")]
    x = LEFT + diagram_w + 0.35
    for index, (title, detail) in enumerate(points):
        y = top + index * 1.62
        rect(slide, x, y, RIGHT - x, 1.42, fill=WHITE, line=LINE, radius=0.14)
        text(slide, x + 0.25, y + 0.18, RIGHT - x - 0.5, 0.4, title, size=16, bold=True, color=GREEN)
        text(slide, x + 0.25, y + 0.62, RIGHT - x - 0.5, 0.75, detail, size=14, line=1.2)
    return slide


def s07_ingestion(prs, layout, _):
    slide = content_slide(prs, layout, "资料处理与原子发布", KICKERS[2])
    steps = ["流式上传", "格式识别", "按页解析", "噪声清洗", "OCR 兜底", "双策略分块", "分批嵌入", "事务发布"]
    w, gap = 1.3, 0.24
    for index, step in enumerate(steps):
        x = LEFT + index * (w + gap)
        last = index == len(steps) - 1
        label(rect(slide, x, 1.65, w, 0.72, fill=GREEN if last else MINT, radius=0.12), [{"text": step, "align": PP_ALIGN.CENTER}],
              size=14, bold=True, color=WHITE if last else INK, margin=(0.04, 0))
        if not last:
            chevron(slide, x + w + gap / 2, 2.01, color="9AA79F", size=0.14)
    half = (CONTENT_W - 0.33) / 2
    rect(slide, LEFT, 2.7, half, 2.95, fill=WHITE, line=LINE, radius=0.14)
    text(slide, LEFT + 0.3, 2.88, half - 0.6, 0.45, "五类噪声清洗", size=18, bold=True, color=GREEN)
    text(slide, LEFT + 0.3, 3.4, half - 0.6, 2.2, [
        {"text": "旋转文字与浅色大字水印", "bullet": True, "after": 5},
        {"text": "上下 8% 区域重复出现的页眉页脚", "bullet": True, "after": 5},
        {"text": "跨页高频重复文本（≥ 50% 页面）", "bullet": True, "after": 5},
        {"text": "含版权、网址特征的来源声明", "bullet": True, "after": 5},
        {"text": "纯页码行；过滤内容写入处理明细供核查", "bullet": True}], size=15)
    x = LEFT + half + 0.33
    rect(slide, x, 2.7, half, 2.95, fill=WHITE, line=LINE, radius=0.14)
    text(slide, x + 0.3, 2.88, half - 0.6, 0.45, "分级处理结果", size=18, bold=True, color=GREEN)
    chip(slide, x + 0.3, 3.45, "硬失败", size=13, fill=SERIOUS, line=None, color=WHITE, bold=True, h=0.38)
    text(slide, x + 1.45, 3.4, half - 1.75, 0.5, "加密、损坏、全篇无有效文本 → 版本失败，旧版继续服务", size=14, anchor=MSO_ANCHOR.MIDDLE)
    chip(slide, x + 0.3, 4.15, "告　警", size=13, fill=AMBER, line=None, color=INK, bold=True, h=0.38)
    text(slide, x + 1.45, 4.1, half - 1.75, 0.5, "模糊页、纯图片页、公式页 → 照常发布并提示页码", size=14, anchor=MSO_ANCHOR.MIDDLE)
    example = rect(slide, x + 0.3, 4.75, half - 0.6, 0.7, fill=MINT, radius=0.1)
    label(example, [[("示例  ", {"bold": True, "color": GREEN}), ("共 120 页，已成功索引 117 页；第 15、48、92 页图像模糊或为纯插图", {})]],
          size=12, color=INK, margin=(0.15, 0.04))
    banner = rect(slide, LEFT, 5.9, CONTENT_W, 0.85, fill=GREEN_DARK, radius=0.14)
    label(banner, [[("原子发布  ", {"bold": True, "color": "BFE3D2"}), ("全部片段嵌入后，在一个数据库事务中写入片段并切换版本；任一步失败即回滚，旧版本照常服务", {})]],
          size=15, color=WHITE, margin=(0.35, 0.04))
    return slide


def strip(slide, x, y, lines, chunks, chunk_colors, caption):
    """分块示意：左侧为按行排列的文字（标题行加深），右侧括号表示片段范围。"""
    text(slide, x, y - 0.5, 3.6, 0.4, caption, size=16, bold=True)
    row, gap, width = 0.3, 0.1, 2.75
    positions = []
    cursor = y
    for kind, content in lines:
        if kind == "break":
            arrow_y = cursor + 0.12
            connector = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x), Inches(arrow_y), Inches(x + width), Inches(arrow_y))
            connector.line.color.rgb = rgb("9AA79F")
            connector.line.dash_style = MSO_LINE_DASH_STYLE.DASH
            connector.line.width = Pt(1)
            tag = rect(slide, x + width / 2 - 0.6, arrow_y - 0.13, 1.2, 0.26, fill=WHITE, radius=None)
            label(tag, [{"text": content, "align": PP_ALIGN.CENTER}], size=10, color=MUTED, margin=(0, 0))
            cursor += 0.3
            positions.append(None)
            continue
        if kind == "heading":
            label(rect(slide, x, cursor, width, row, fill="CFE3D8", radius=0.05), [content], size=11, bold=True, color=INK, margin=(0.08, 0))
        else:
            rect(slide, x, cursor + 0.08, width * (0.9 if content == "short" else 1.0), row - 0.16, fill="D9DEDA", radius=0.04)
        positions.append((cursor, cursor + row))
        cursor += row + gap
    for (start, end, name), color in zip(chunks, chunk_colors):
        top, bottom = positions[start][0], positions[end][1]
        rect(slide, x + width + 0.12, top, 0.09, bottom - top, fill=color, radius=None)
        text(slide, x + width + 0.3, top + (bottom - top) / 2 - 0.45, 1.3, 0.9, name.split("\n"), size=12, color=INK, anchor=MSO_ANCHOR.MIDDLE)


def s08_chunking(prs, layout, _):
    slide = content_slide(prs, layout, "跨页结构感知分块", KICKERS[2])
    lines = [("heading", "5.1 TCP 报文段"), ("body", ""), ("body", ""), ("body", "short"), ("heading", "5.2 TCP 连接管理"),
             ("break", "翻页 12 → 13"), ("body", ""), ("body", ""), ("body", ""), ("body", "short")]
    strip(slide, LEFT, 2.25, lines, [(0, 4, "片段 1\n标题落在末尾"), (6, 9, "片段 2\n缺少标题")], [SERIOUS, SERIOUS], "固定分块（600 字窗口）")
    strip(slide, LEFT + 4.3, 2.25, lines, [(0, 3, "片段 1\n一节一块"), (4, 9, "片段 2\n标题 + 正文\n跨页续接")], [GREEN, GREEN], "结构感知分块")
    x = 9.35
    rect(slide, x, 1.7, RIGHT - x, 4.95, fill=MINT, radius=0.16)
    text(slide, x + 0.3, 1.95, RIGHT - x - 0.6, 0.45, "切分规则", size=18, bold=True, color=GREEN)
    rules = ["遇标题切分；标题与后续正文合并，不单独成块", "同一章节跨页续接，记录真实起止页", "用“标题 + 正文”建索引，返回原文"]
    for index, rule in enumerate(rules):
        y = 2.6 + index * 1.05
        circle(slide, x + 0.5, y + 0.25, 0.46, str(index + 1), size=13)
        text(slide, x + 0.9, y, RIGHT - x - 1.15, 0.9, rule, size=14, line=1.2)
    text(slide, x + 0.3, 5.75, RIGHT - x - 0.6, 0.7, "两种分块同时保存，可在检索诊断页并排对比", size=12, color=MUTED, line=1.2)
    return slide


def s09_retrieval(prs, layout, _):
    slide = content_slide(prs, layout, "混合检索与 RRF 融合", KICKERS[2])
    label(rect(slide, LEFT, 3.35, 1.5, 0.9, fill=GREEN_DARK, radius=0.14), [{"text": "学生问题", "align": PP_ALIGN.CENTER}], size=16, color=WHITE, bold=True)
    branches = [(1.85, "BM25 关键词检索", ["jieba 分词 · Lucene 非负 IDF", "k1 = 1.5，b = 0.75 · 取前 20"]),
                (4.25, "BGE-M3 向量检索", ["1024 维 · 余弦相似度", "按版本与策略过滤 · 取前 20"])]
    for y, title, details in branches:
        box = rect(slide, 2.7, y, 3.25, 1.55, fill=WHITE, line=LINE, radius=0.14)
        label(box, [{"text": title, "bold": True, "size": 16, "color": GREEN, "after": 6}] + [{"text": item, "size": 13, "after": 2} for item in details],
              anchor=MSO_ANCHOR.MIDDLE, margin=(0.25, 0.1))
        arrow(slide, LEFT + 1.5, 3.8, 2.7, y + 0.78)
        arrow(slide, 5.95, y + 0.78, 6.6, 3.8)
    fusion = rect(slide, 6.6, 2.85, 3.15, 1.9, fill=MINT, radius=0.14)
    label(fusion, [{"text": "RRF 倒数排名融合", "bold": True, "size": 16, "color": GREEN, "after": 8},
                   {"text": "score(d)=Σ 1/(60+rank)", "size": 14, "font": MONO, "after": 8},
                   {"text": "只用名次，不混用原始分数", "size": 13}], anchor=MSO_ANCHOR.MIDDLE, margin=(0.25, 0.1))
    label(rect(slide, 10.35, 3.3, RIGHT - 10.35, 1.0, fill=GREEN, radius=0.14), [{"text": "前 5 个证据", "align": PP_ALIGN.CENTER}], size=16, color=WHITE, bold=True)
    arrow(slide, 9.75, 3.8, 10.35, 3.8)
    rerank = rect(slide, 10.35, 4.65, RIGHT - 10.35, 1.0, fill=None, line=MUTED, dash=True, radius=0.14)
    label(rerank, [{"text": "可选：交叉编码器", "align": PP_ALIGN.CENTER, "size": 13, "bold": True}, {"text": "重排前 20 名（第五组）", "align": PP_ALIGN.CENTER, "size": 12}],
          color=INK, margin=(0.05, 0.05))
    arrow(slide, 9.75, 4.45, 10.35, 5.15, dash=True)
    arrow(slide, 11.54, 4.65, 11.54, 4.3, dash=True)
    example = rect(slide, LEFT, 6.05, 9.15, 0.6, fill=WHITE, line=LINE, radius=0.1)
    label(example, [[("示例  ", {"bold": True, "color": GREEN}), ("BM25 [c3, c1, c7]，向量 [c1, c5, c3] → 融合 c1 0.0325 > c3 0.0323 > c5 0.0161 > c7 0.0159", {})]],
          size=12, color=INK, margin=(0.2, 0.03))
    return slide


def s10_citations(prs, layout, context):
    slide = content_slide(prs, layout, "可溯源问答与引用校验", KICKERS[2])
    config, fields = (context["experiment"] or {}).get("config", {}), Settings.model_fields
    similarity = config.get("min_similarity", fields["min_similarity"].default)
    coverage = config.get("bm25_min_coverage", fields["bm25_min_coverage"].default)
    gates = [("依据充分性", f"向量/融合看相似度 ≥ {similarity:g}，纯 BM25 看关键词覆盖率 ≥ {coverage:g}，否则直接拒答"),
             ("结构化输出", "JSON Schema 只允许“要点 + 证据编号”，答案与引用同源"),
             ("流式逐条放行", "某条要点的编号闭合且合法后，才推送它的文字"),
             ("最终校验", "编号须属于本轮证据；文档名与页码由后端渲染")]
    for index, (title, detail) in enumerate(gates):
        y = 1.7 + index * 1.22
        circle(slide, LEFT + 0.35, y + 0.4, 0.62, str(index + 1), size=16)
        text(slide, LEFT + 0.9, y, 5.6, 0.42, title, size=17, bold=True)
        text(slide, LEFT + 0.9, y + 0.45, 5.6, 0.65, detail, size=14, line=1.15)
    x = 7.25
    code = rect(slide, x, 1.7, RIGHT - x, 2.35, fill="1F2D28", radius=0.14)
    label(code, [{"text": '{"claims": [', "after": 2},
                 {"text": '  {"citations": [1], "text": "TCP提供可靠传输"},', "after": 2},
                 {"text": '  {"citations": [9], "text": "伪造来源的结论"}', "after": 2},
                 {"text": "]}"}], anchor=MSO_ANCHOR.MIDDLE, size=12, color="DDEFE6", font=MONO, margin=(0.3, 0.15))
    rows = [("放行", GREEN, WHITE, "[1] 属于本轮证据 → 推送这条要点"), ("拦截", SERIOUS, WHITE, "[9] 不在证据中 → 文字不显示，最终拒答")]
    for index, (tag, fill, color, detail) in enumerate(rows):
        y = 4.3 + index * 0.62
        chip(slide, x, y, tag, size=13, fill=fill, line=None, color=color, bold=True, h=0.42)
        text(slide, x + 1.05, y, RIGHT - x - 1.05, 0.42, detail, size=14, anchor=MSO_ANCHOR.MIDDLE)
    note = rect(slide, x, 5.65, RIGHT - x, 0.95, fill=MINT, radius=0.12)
    label(note, [[("注意  ", {"bold": True, "color": GREEN}), ("引用合法只证明来源存在，不等于来源支持结论，实验中另评引用支持率", {})]],
          size=14, color=INK, margin=(0.25, 0.05))
    return slide


def s11_quiz(prs, layout, _):
    slide = content_slide(prs, layout, "智能刷题与班级学情", KICKERS[2])
    steps = ["选择知识点", "分批检索证据", "结构化出题", "结构 · 编号 · 出处校验", "绑定原文出处"]
    x = LEFT
    for index, step in enumerate(steps):
        w = text_width(step, 15) + 0.6
        highlight = index == 3
        label(rect(slide, x, 1.65, w, 0.62, fill=GREEN if highlight else MINT, radius=0.12), [{"text": step, "align": PP_ALIGN.CENTER}],
              size=15, bold=True, color=WHITE if highlight else INK, margin=(0.05, 0))
        if index == 3:
            text(slide, x, 2.32, w, 0.3, [{"text": "不合格丢弃重试，至多 3 次", "align": PP_ALIGN.CENTER}], size=11, color=MUTED)
        if index < len(steps) - 1:
            chevron(slide, x + w + 0.2, 1.96, color="9AA79F", size=0.14)
        x += w + 0.4
    rows = [("题型", "判分方式", "分值"), ("单选题", "代码判分，完全匹配得分", "5"), ("多选题", "全对满分；有错选 0 分；只漏选得一半", "5"),
            ("简答题", "列出答出的采分点，须附学生原话佐证", "10"), ("综合题", "按答出采分点比例计分，取整到 0.5 分", "15")]
    table_w = 7.3
    shape = slide.shapes.add_table(len(rows), 3, Inches(LEFT), Inches(2.95), Inches(table_w), Inches(3.4))
    table = shape.table
    table.first_row = True
    table.horz_banding = False
    for column, width in enumerate((1.3, 5.0, 1.0)):
        table.columns[column].width = Inches(width)
    for r, row in enumerate(rows):
        table.rows[r].height = Inches(0.62 if r else 0.56)
        for c, value in enumerate(row):
            cell = table.cell(r, c)
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(GREEN if r == 0 else (MINT if r % 2 == 0 else WHITE))
            cell.margin_left = cell.margin_right = Inches(0.15)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            fill_text(cell.text_frame, [{"text": value, "align": PP_ALIGN.CENTER if c == 2 else PP_ALIGN.LEFT}],
                      size=14, bold=r == 0, color=WHITE if r == 0 else INK)
    x = LEFT + table_w + 0.4
    rect(slide, x, 2.95, RIGHT - x, 3.4, fill=WHITE, line=LINE, radius=0.14)
    text(slide, x + 0.3, 3.15, RIGHT - x - 0.6, 0.45, "班级学情", size=18, bold=True, color=GREEN)
    text(slide, x + 0.3, 3.7, RIGHT - x - 0.6, 2.5, [
        {"text": "加入码入班，同一课程限一个班", "bullet": True, "after": 6},
        {"text": "知识点得分率与题型正确率", "bullet": True, "after": 6},
        {"text": "学生明细，下钻查看只读答卷", "bullet": True, "after": 6},
        {"text": "数据库实时聚合，不预存任何数值", "bullet": True}], size=15)
    return slide


def s12_demo(prs, layout, context):
    slide = content_slide(prs, layout, "系统演示", KICKERS[2])
    ui = context["ui"]
    screenshot(slide, ui, "ask-stream-desktop.png", LEFT, 1.6, 7.3, 4.5, "流式问答：证据卡先于回答显示")
    screenshot(slide, ui, "source-highlight-desktop.png", 8.3, 1.6, RIGHT - 8.3, 2.25, "原文核查与命中高亮")
    screenshot(slide, ui, "documents-warnings-desktop.png", 8.3, 3.85, RIGHT - 8.3, 2.25, "资料处理告警")
    flow = rect(slide, LEFT, 6.25, CONTENT_W, 0.55, fill=MINT, radius=0.12)
    label(flow, [[("现场演示  ", {"bold": True, "color": GREEN}), ("提问 → 证据卡 → 打开原文高亮 → 多轮追问 → 资料外问题拒答", {})]], size=14, color=INK, margin=(0.3, 0.02))
    return slide


def s13_design(prs, layout, context):
    slide = content_slide(prs, layout, "实验设计", KICKERS[3])
    experiment = context["experiment"]
    rect(slide, LEFT, 1.65, 4.0, 4.95, fill=MINT, radius=0.16)
    text(slide, LEFT + 0.3, 1.85, 3.4, 0.45, "语料与数据集", size=18, bold=True, color=GREEN)
    if experiment:
        documents = [item[1] for item in experiment.get("corpus", [])]
        rows = experiment["groups"][0].get("rows", []) if experiment.get("groups") else []
        distribution = Counter(row["sample"]["category"] for row in rows if row.get("sample"))
        order = [name for name in CATEGORY_ORDER if name in distribution] + sorted(set(distribution) - set(CATEGORY_ORDER))
        config = experiment.get("config", {})
        lines = [{"runs": [("语料  ", {"bold": True}), (f"{len(documents)} 份公开课程资料", {})], "after": 4},
                 {"text": "、".join(documents[:3]) + ("等" if len(documents) > 3 else ""), "size": 12, "after": 10},
                 {"runs": [("数据集  ", {"bold": True}), (f"{experiment.get('count', len(rows))} 题（{SPLIT_NAMES.get(experiment.get('split', ''), experiment.get('split', '') + ' 集')}）", {})], "after": 4},
                 {"text": " · ".join(f"{name} {distribution[name]}" for name in order), "size": 12, "after": 10},
                 {"runs": [("模型  ", {"bold": True}), (f"{config.get('embedding_model', '')} / {config.get('chat_model', '')}", {})], "after": 4},
                 {"runs": [("SHA256  ", {"bold": True}), (str(experiment.get("dataset_sha256", ""))[:16] + "…", {"font": MONO})], "size": 12}]
        text(slide, LEFT + 0.3, 2.45, 3.4, 4.0, lines, size=14, line=1.15)
    else:
        pending(slide, LEFT + 0.3, 2.45, 3.4, 3.9, "待正式实验", "语料清单、题量分布与数据集 SHA256 由实验导出 JSON 自动填写")
    x = LEFT + 4.3
    groups = [("A", "固定分块", "向量检索"), ("B", "结构感知分块", "向量检索"), ("C", "结构感知分块", "BM25"), ("D", "结构感知分块", "RRF 融合检索")]
    if not experiment or any(group["key"] == "structure_hybrid_rerank" for group in experiment.get("groups", [])):
        groups.append(("E", "结构感知分块", "融合+重排" + ("" if experiment else "（可选）")))
    groups.append(("基线", "不检索", "直接问答"))
    shape = slide.shapes.add_table(len(groups) + 1, 3, Inches(x), Inches(1.65), Inches(4.5), Inches(0.5 * (len(groups) + 1)))
    table = shape.table
    table.horz_banding = False
    for column, width in enumerate((0.8, 1.7, 2.0)):
        table.columns[column].width = Inches(width)
    for r, row in enumerate([("组别", "分块", "检索")] + groups):
        table.rows[r].height = Inches(0.5)
        for c, value in enumerate(row):
            cell = table.cell(r, c)
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(GREEN if r == 0 else (MINT if r % 2 == 0 else WHITE))
            cell.margin_left = cell.margin_right = Inches(0.12)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            fill_text(cell.text_frame, [{"text": value, "align": PP_ALIGN.CENTER if c == 0 else PP_ALIGN.LEFT}], size=14, bold=r == 0 or c == 0,
                      color=WHITE if r == 0 else INK)
    text(slide, x, 1.65 + 0.5 * (len(groups) + 1) + 0.2, 4.5, 0.8, "各组共用同一语料快照，每题查询向量只计算一次", size=12, color=MUTED, line=1.2)
    x = x + 4.8
    rect(slide, x, 1.65, RIGHT - x, 4.95, fill=WHITE, line=LINE, radius=0.16)
    text(slide, x + 0.3, 1.85, RIGHT - x - 0.6, 0.45, "评价指标", size=18, bold=True, color=GREEN)
    metrics = ["Hit@5 与 MRR", "回答正确率（0/1/2 分）", "引用支持率（0/1/2 分）", "资料外拒答率", "检索与生成耗时"]
    text(slide, x + 0.3, 2.45, RIGHT - x - 0.6, 2.6, [{"text": item, "bullet": True, "after": 6} for item in metrics], size=14)
    provenance = (experiment.get("scoring") or {}).get("provenance") if experiment else None
    text(slide, x + 0.3, 5.1, RIGHT - x - 0.6, 1.4, [{"runs": [("评分来源  ", {"bold": True, "color": GREEN}), (provenance or "待评分后自动填写", {})]}], size=12, line=1.2)
    return slide


def s14_retrieval_results(prs, layout, context):
    slide = content_slide(prs, layout, "检索效果对比", KICKERS[3])
    experiment = context["experiment"]
    if not experiment:
        pending(slide, LEFT, 1.65, CONTENT_W, 4.9, "待正式实验完成后自动生成", "读取实验导出 JSON：各组 Hit@5 与 MRR、分题型 Hit@5（原生图表）")
        return slide
    groups = experiment["groups"]
    bar_chart(slide, LEFT, 1.6, 6.3, 4.65, ["Hit@5", "MRR"], [(short(group), [group["hit_at_5"], group["mrr"]], GROUP_COLORS[group["key"]]) for group in groups],
              ymax=1.0, major=0.2, title="各组 Hit@5 与 MRR", gap=60)
    rows = [row for row in experiment.get("categories", []) if row["group"] != "direct_baseline" and row.get("answerable_count")]
    categories = [name for name in CATEGORY_ORDER if any(row["category"] == name for row in rows)]
    lookup = {(row["category"], row["group"]): row for row in rows}
    bar_chart(slide, 7.15, 1.6, RIGHT - 7.15, 4.65, categories,
              [(short(group), [lookup.get((name, group["key"]), {}).get("hit_at_5") for name in categories], GROUP_COLORS[group["key"]]) for group in groups],
              ymax=1.0, major=0.2, labels=False, axis_fmt="0%", title="分题型 Hit@5（可回答题）", gap=50, overlap=0)
    best_hit, hit_leader = leaders(groups, "hit_at_5")
    best_mrr, mrr_leader = leaders(groups, "mrr")
    by_key = {group["key"]: group for group in groups}
    facts = [f"Hit@5 最高：{hit_leader} {best_hit:.2f}", f"MRR 最高：{mrr_leader} {best_mrr:.2f}"]
    if "fixed_vector" in by_key and "structure_vector" in by_key:
        facts.append(f"向量检索下分块策略：固定 {by_key['fixed_vector']['hit_at_5']:.2f} → 结构 {by_key['structure_vector']['hit_at_5']:.2f}")
    text(slide, LEFT, 6.32, CONTENT_W, 0.32, "　｜　".join(facts), size=13, bold=True, color=GREEN)
    text(slide, LEFT, 6.68, CONTENT_W, 0.28, source_line(experiment, context["experiment_path"]), size=10, color=MUTED)
    return slide


def stat(slide, x, y, w, value, caption):
    """大号数字 + 小号说明的统计卡。"""
    rect(slide, x, y, w, 1.3, fill=MINT, radius=0.14)
    text(slide, x + 0.25, y + 0.06, w - 0.5, 0.6, value, size=30, bold=True, color=GREEN)
    text(slide, x + 0.25, y + 0.68, w - 0.5, 0.58, caption, size=12, color=INK, line=1.1)


def s15_answer_results(prs, layout, context):
    slide = content_slide(prs, layout, "回答质量与拒答", KICKERS[3])
    experiment = context["experiment"]
    if not answer_scored(experiment):
        pending(slide, LEFT, 1.65, CONTENT_W, 4.9, "待回答生成与评分完成后自动生成", "读取实验导出 JSON：各组回答正确率、引用支持率、资料外拒答率与直接问答基线")
        return slide
    groups, direct = experiment["groups"], experiment.get("direct_summary")
    names = ["回答正确率", "引用支持率", "资料外拒答率"]
    series = [(short(group), [group.get("correctness_rate"), group.get("citation_support_rate"), group.get("outside_refusal_rate")], GROUP_COLORS[group["key"]]) for group in groups]
    if direct:
        series.append((SHORT_LABELS["direct_baseline"], [direct.get("correctness_rate"), None, direct.get("outside_refusal_rate")], GROUP_COLORS["direct_baseline"]))
    bar_chart(slide, LEFT, 1.6, 8.1, 4.65, names, series, fmt="0%", ymax=1.0, major=0.2, title="回答质量（直接问答不给引用，引用支持率不适用）", gap=55)
    x = LEFT + 8.4
    scored = [group for group in groups if group.get("correctness_rate") is not None]
    if scored:
        best, leader = leaders(scored, "correctness_rate")
        stat(slide, x, 1.75, RIGHT - x, f"{best * 100:.0f}%", ["回答正确率最高", leader])
    if direct and direct.get("correctness_rate") is not None:
        stat(slide, x, 3.2, RIGHT - x, f"{direct['correctness_rate'] * 100:.0f}%", "直接问答基线回答正确率")
    if direct and direct.get("outside_refusal_rate") is not None:
        stat(slide, x, 4.65, RIGHT - x, f"{direct['outside_refusal_rate'] * 100:.0f}%", "直接问答基线资料外拒答率")
    provenance = (experiment.get("scoring") or {}).get("provenance", "")
    text(slide, LEFT, 6.32, CONTENT_W, 0.32, f"评分来源：{provenance}", size=12, color=INK)
    text(slide, LEFT, 6.68, CONTENT_W, 0.28, source_line(experiment, context["experiment_path"]), size=10, color=MUTED)
    return slide


def s16_ablation_timing(prs, layout, context):
    slide = content_slide(prs, layout, "分块消融与耗时", KICKERS[3])
    experiment, ablation = context["experiment"], context["ablation"]
    if ablation:
        sizes = [result["chunk_size"] for result in ablation["results"]]
        keys = [group["key"] for group in ablation["results"][0]["groups"]]
        value = {(result["chunk_size"], group["key"]): group for result in ablation["results"] for group in result["groups"]}
        bar_chart(slide, LEFT, 1.6, 6.3, 4.65, [f"{size} 字" for size in sizes],
                  [(SHORT_LABELS.get(key, key), [value[(size, key)]["hit_at_5"] for size in sizes], GROUP_COLORS.get(key, MUTED)) for key in keys],
                  fmt="0%", ymax=1.0, major=0.2, title="不同分块长度下的 Hit@5", gap=50, overlap=0)
    else:
        pending(slide, LEFT, 1.6, 6.3, 4.65, "待分块消融完成", "读取 scripts/chunk_ablation.py 输出的 JSON")
    x = 7.15
    if experiment:
        groups = experiment["groups"]
        stages = [stage for stage in STAGE_LABELS if any(row.get("timing", {}).get(stage) for group in groups for row in group.get("rows", []))]
        means = {}
        for group in groups:
            timed = [row for row in group.get("rows", []) if row.get("timing")]
            means[group["key"]] = {stage: statistics.mean(row["timing"].get(stage, 0) for row in timed) if timed else 0 for stage in stages}
        ordered = list(reversed(groups))
        bar_chart(slide, x, 1.6, RIGHT - x, 3.7, [short(group) for group in ordered],
                  [(STAGE_LABELS[stage], [means[group["key"]][stage] for group in ordered], STAGE_COLORS[stage]) for stage in stages],
                  kind=XL_CHART_TYPE.BAR_STACKED, fmt="0.0", labels=False, title="平均检索耗时（分阶段，毫秒）", gap=60, overlap=100)
        generated = [group for group in groups if group.get("mean_generation_ms")]
        if generated:
            # 重排序组的检索耗时比生成还长，单独标出，不并入“检索”区间，避免得出“主要耗时在生成”的错误结论。
            plain = [group for group in groups if not means[group["key"]].get("rerank_ms")] or groups
            fastest = min(plain, key=lambda group: group.get("mean_retrieval_ms") or 0)
            slowest = max(plain, key=lambda group: group.get("mean_retrieval_ms") or 0)
            generation = statistics.mean(group["mean_generation_ms"] for group in generated) / 1000
            reranked = [means[group["key"]]["rerank_ms"] for group in groups if means[group["key"]].get("rerank_ms")]
            tail = [("　重排另需 ", {}), (f"{max(reranked) / 1000:.1f} s", {"bold": True, "color": GREEN})] if reranked else [("　主要耗时在生成", {})]
            rect(slide, x, 5.45, RIGHT - x, 0.8, fill=MINT, radius=0.12)
            text(slide, x + 0.25, 5.45, RIGHT - x - 0.5, 0.8,
                 [[("检索 ", {}), (f"{fastest['mean_retrieval_ms']:.1f}–{slowest['mean_retrieval_ms']:.1f} ms", {"bold": True, "color": GREEN}),
                   ("　生成平均 ", {}), (f"{generation:.1f} s", {"bold": True, "color": GREEN})] + tail],
                 size=14, anchor=MSO_ANCHOR.MIDDLE)
        text(slide, LEFT, 6.68, CONTENT_W, 0.28, source_line(experiment, context["experiment_path"]) + " · RTX 4060 Laptop 8 GB", size=10, color=MUTED)
    else:
        pending(slide, x, 1.6, RIGHT - x, 4.65, "待正式实验完成", "读取实验导出 JSON 的逐题分阶段耗时与生成耗时")
    return slide


def s17_summary(prs, layout, _):
    slide = content_slide(prs, layout, "总结与不足", KICKERS[4])
    half = (CONTENT_W - 0.4) / 2
    columns = [(LEFT, MINT, None, "完成的工作", GREEN, ["真实课件处理：水印清洗、扫描页 OCR、分级告警与原子发布", "混合检索 + 严格引用校验的可溯源问答",
                                                    "问答、练习、批改与班级学情的学习闭环", "固定语料与参数、记录来源的可复核实验"]),
               (LEFT + half + 0.4, WHITE, LINE, "不足与展望", MUTED, ["3B 模型是主要瓶颈：证据充分仍拒答，证据无关时借题作答", "OCR 不理解图表、公式与拓扑图，可引入多模态模型",
                                                                  "实验只覆盖一门课程，数据集与评分由 AI 完成、待人工复核", "单机部署，规模扩大需迁移向量服务与任务队列"])]
    for x, fill, line, title, number_fill, items in columns:
        rect(slide, x, 1.65, half, 4.95, fill=fill, line=line, radius=0.16)
        text(slide, x + 0.35, 1.9, half - 0.7, 0.5, title, size=20, bold=True, color=GREEN if fill == MINT else INK)
        for index, item in enumerate(items):
            y = 2.65 + index * 0.95
            circle(slide, x + 0.6, y + 0.3, 0.5, str(index + 1), fill=number_fill, size=14)
            text(slide, x + 1.05, y, half - 1.4, 0.65, item, size=15, anchor=MSO_ANCHOR.MIDDLE, line=1.15)
    return slide


def s18_thanks(prs, cover, _):
    slide = prs.slides.add_slide(cover)
    slide.shapes.title.text = "感谢各位老师聆听"
    slide.placeholders[1].text = "感谢胡振稳老师的悉心指导，恳请各位老师批评指正！"
    text(slide, 0.9, 5.0, 7.0, 0.4, "陈锦昀 · 黄冈师范学院计算机学院", size=15, color="BFE3D2")
    mark = rect(slide, 8.95, 1.75, 3.3, 3.3, fill="1E6550", radius=None, kind=MSO_SHAPE.OVAL)
    label(mark, [{"text": "知课", "align": PP_ALIGN.CENTER, "size": 54, "bold": True, "after": 2},
                 {"text": "ZHIKE", "align": PP_ALIGN.CENTER, "size": 16, "color": "BFE3D2"}], color=WHITE, margin=(0, 0))
    return slide


SLIDES = [s01_cover, s02_outline, s03_background, s04_status, s05_route, s06_architecture, s07_ingestion, s08_chunking, s09_retrieval,
          s10_citations, s11_quiz, s12_demo, s13_design, s14_retrieval_results, s15_answer_results, s16_ablation_timing, s17_summary, s18_thanks]
SECTIONS = [("封面与提纲", [1, 2]), ("研究背景与内容", [3, 4, 5]), ("系统设计与实现", [6, 7, 8, 9, 10, 11, 12]), ("实验与分析", [13, 14, 15, 16]), ("总结与致谢", [17, 18])]


def load_json(path, kind):
    """读取导出文件；给了路径但文件不存在时直接报错，避免静默生成占位稿。"""
    if not path:
        return None
    if not path.exists():
        raise SystemExit(f"{kind}文件不存在：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    """按命令行参数生成答辩 PPT。"""
    parser = argparse.ArgumentParser(description="生成毕业答辩 PPT（结果页数据只读取导出文件）")
    parser.add_argument("--experiment", type=Path, help="系统导出的完整实验 JSON（含逐题 rows）")
    parser.add_argument("--ablation", type=Path, help="scripts/chunk_ablation.py 输出的消融 JSON")
    parser.add_argument("--ui", type=Path, default=ROOT / "reports" / "ui", help="v2 界面截图目录")
    parser.add_argument("--notes", type=Path, default=MATERIALS / "答辩PPT大纲与口播讲稿.md", help="讲稿 Markdown")
    parser.add_argument("--output", type=Path, default=MATERIALS / "知课-毕业答辩汇报.pptx")
    args = parser.parse_args()
    context = dict(experiment=load_json(args.experiment, "实验导出"), ablation=load_json(args.ablation, "消融结果"), ui=args.ui, experiment_path=args.experiment)
    notes = load_notes(args.notes) if args.notes.exists() else {}
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)
    apply_theme(prs)
    cover, content = setup_layouts(prs)
    for number, build in enumerate(SLIDES, 1):
        slide = build(prs, cover if build in (s01_cover, s18_thanks) else content, context)
        if notes.get(number):
            slide.notes_slide.notes_text_frame.text = notes[number]
    add_sections(prs, SECTIONS)
    properties = prs.core_properties
    properties.title = "基于检索增强生成的高校课程知识问答系统设计与实现"
    properties.author = properties.last_modified_by = "陈锦昀"
    properties.subject = "本科毕业设计答辩"
    properties.comments = "由 scripts/build_defense_deck.py 生成；结果页数据来自实验导出文件"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    prs.save(args.output)
    filled = "实验结果已填入" if context["experiment"] else "结果页为占位（未提供实验导出）"
    print(f"已生成 {args.output.relative_to(ROOT) if args.output.is_relative_to(ROOT) else args.output}（{len(SLIDES)} 页，{filled}）")


if __name__ == "__main__":
    main()
