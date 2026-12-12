"""测试用边界样本生成器：全部由代码即时生成，仅用于功能测试，不进入任何实验评测集。"""
import io
import zipfile
import pymupdf
from docx import Document
from PIL import Image, ImageFilter
from pptx import Presentation
from pptx.util import Inches, Pt

SCAN_LINES = ["传输控制协议提供面向连接的可靠字节流服务", "通过序号、确认应答与超时重传保证数据可靠到达", "滑动窗口用于流量控制，拥塞窗口用于拥塞控制", "三次握手建立连接，四次挥手释放连接"]


def text_pdf(path, pages, **save_options):
    """每个元素为一页正文的文本版 PDF。"""
    with pymupdf.open() as document:
        for text in pages:
            page = document.new_page(width=595, height=842)
            page.insert_textbox(pymupdf.Rect(60, 90, 535, 760), text, fontname="china-s", fontsize=12, lineheight=1.8)
        document.save(path, **save_options)
    return path


def scan_image(blur=0, lines=SCAN_LINES):
    """渲染一张 150 DPI 的“扫描页”图像，blur>0 时模拟严重模糊。"""
    with pymupdf.open() as document:
        page = document.new_page(width=595, height=842)
        page.insert_textbox(pymupdf.Rect(50, 60, 545, 800), "\n".join(lines * 2), fontname="china-s", fontsize=16, lineheight=1.8)
        pixmap = page.get_pixmap(dpi=150)
        image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    return image.filter(ImageFilter.GaussianBlur(blur)) if blur else image


def add_image_page(document, image):
    """插入一张整页图片（无文本层），模拟扫描件页面。"""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    page = document.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=buffer.getvalue())


def scanned_pdf(path, images):
    """由若干整页图片组成的扫描版 PDF。"""
    with pymupdf.open() as document:
        for image in images:
            add_image_page(document, image)
        document.save(path)
    return path


def mixed_pdf(path, good=9, blurred_at=10):
    """good 页文本版正文 + 第 blurred_at 页严重模糊的扫描图。"""
    with pymupdf.open() as document:
        for number in range(1, good + 2):
            if number == blurred_at:
                add_image_page(document, scan_image(blur=8))
                continue
            page = document.new_page(width=595, height=842)
            page.insert_textbox(pymupdf.Rect(60, 90, 535, 760), f"第{number}节 网络协议要点\n本页讲解第{number}个知识点：分层模型中每一层通过接口为上层提供服务，协议规定了对等实体之间交换报文的格式与规则。",
                                fontname="china-s", fontsize=12, lineheight=1.8)
        document.save(path)
    return path


def watermarked_pdf(path, pages=6):
    """每页含：页眉来源水印、页脚页码、45° 斜向水印与大号浅色水印，正文各不相同。"""
    with pymupdf.open() as document:
        for number in range(1, pages + 1):
            page = document.new_page(width=595, height=842)
            page.insert_text((60, 40), "某某大学课程中心 内部学习资料", fontname="china-s", fontsize=9)
            page.insert_textbox(pymupdf.Rect(60, 90, 535, 700), f"第{number}讲正文：路由器依据转发表把分组从输入端口交换到输出端口，第{number}讲重点讨论最长前缀匹配。",
                                fontname="china-s", fontsize=12, lineheight=1.8)
            center = pymupdf.Point(170, 520)
            page.insert_text(center, "仅供学习交流", fontname="china-s", fontsize=34, color=(0.55, 0.55, 0.55), morph=(center, pymupdf.Matrix(-45)))
            page.insert_text((150, 300), "样本水印", fontname="china-s", fontsize=40, color=(0.88, 0.88, 0.88))
            page.insert_text((280, 815), f"第 {number} 页", fontname="china-s", fontsize=9)
        document.save(path)
    return path


SLIDES = [("传输层概述", ["端到端的通信", "传输层向应用进程提供逻辑通信"]),
          ("TCP 拥塞控制", ["拥塞窗口", "慢开始阶段拥塞窗口按指数增长"]),
          ("TCP 拥塞控制", ["拥塞避免", "拥塞避免阶段拥塞窗口线性增长"]),
          ("UDP 协议", ["无连接", "首部只有八个字节因而开销很小"]),
          ("端口与套接字", ["端口号", "套接字由主机地址与端口号组成"]),
          ("连接管理", ["三次握手", "建立连接需要三次握手而释放需要四次"])]


def slide_pdf(path):
    """模拟课件导出的横版 PDF：大号标题、无标点的短要点，以及字符数多于正文、带逐页页码的小号页脚
    （位于页面下部但不在底边 8% 区域内）；第 2、3 页标题相同，为同一主题的续页。"""
    with pymupdf.open() as document:
        for number, (title, points) in enumerate(SLIDES, 1):
            page = document.new_page(width=720, height=540)
            page.insert_text((60, 70), title, fontname="china-s", fontsize=32)
            for row, point in enumerate(points):
                page.insert_text((80, 140 + row * 40), point, fontname="china-s", fontsize=20)
            page.insert_text((60, 480), f"计算机网络课程讲义（第6章 传输层）第 {number} 页 / 共 {len(SLIDES)} 页 课堂使用", fontname="china-s", fontsize=12)
        document.save(path)
    return path


def encrypted_pdfs(directory):
    """需要密码的 PDF 与“无密码但禁止复制”的 PDF。"""
    password = text_pdf(directory / "需要密码.pdf", ["加密资料正文内容，用于验证加密检测。"], encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")
    restricted = text_pdf(directory / "禁止复制.pdf", ["受权限保护的资料正文内容，用于验证禁止复制检测。"], encryption=pymupdf.PDF_ENCRYPT_AES_256,
                          owner_pw="owner", user_pw="", permissions=pymupdf.PDF_PERM_PRINT)
    return password, restricted


def docx_file(path):
    """两章 Word 讲义：标题样式、表格与分页符。"""
    document = Document()
    document.add_heading("第一章 传输层", level=1)
    document.add_paragraph("传输层为应用进程之间提供端到端的逻辑通信。")
    table = document.add_table(rows=2, cols=2)
    for (row, column), text in {(0, 0): "协议", (0, 1): "特点", (1, 0): "TCP", (1, 1): "面向连接、可靠"}.items():
        table.cell(row, column).text = text
    document.add_page_break()
    document.add_heading("第二章 网络层", level=1)
    document.add_paragraph("网络层负责分组转发与路由选择。")
    document.save(path)
    return path


def pptx_file(path):
    """含嵌套组合形状、表格与讲者备注的幻灯片。"""
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "TCP 三次握手"
    group = slide.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(1), Inches(2), Inches(4), Inches(1)).text_frame.text = "第一次握手：客户端发送 SYN 报文段"
    inner = group.shapes.add_group_shape()
    inner.shapes.add_textbox(Inches(1), Inches(3), Inches(4), Inches(1)).text_frame.text = "第二次握手：服务器返回 SYN 与 ACK"
    table = slide.shapes.add_table(2, 2, Inches(5.5), Inches(2), Inches(4), Inches(1)).table
    for (row, column), text in {(0, 0): "报文", (0, 1): "标志位", (1, 0): "第三次握手", (1, 1): "ACK"}.items():
        table.cell(row, column).text = text
        table.cell(row, column).text_frame.paragraphs[0].font.size = Pt(14)
    slide.notes_slide.notes_text_frame.text = "强调握手的目的在于同步双方初始序号\n并防止已失效的连接请求"
    presentation.save(path)
    return path


def broken_files(directory):
    """伪造扩展名或内容损坏的文件。"""
    (directory / "坏文件.pdf").write_bytes(b"invalid-pdf")
    (directory / "坏文档.docx").write_bytes(b"PK\x03\x04broken")
    with zipfile.ZipFile(directory / "空壳.pptx", "w") as archive:
        archive.writestr("readme.txt", "not a presentation")
    return [directory / "坏文件.pdf", directory / "坏文档.docx", directory / "空壳.pptx"]
