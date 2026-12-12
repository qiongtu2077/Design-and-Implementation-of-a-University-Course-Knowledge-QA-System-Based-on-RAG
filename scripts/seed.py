"""生成自编 PDF/PPTX 与 120 题标注，并建立演示知识库。"""
import hashlib
import json
import shutil
import pymupdf
from pptx import Presentation
from pptx.util import Inches, Pt
from backend.config import ROOT, settings
from backend.db import connect, dumps, initialize, now, uid
from backend.bootstrap import bootstrap_demo_class, bootstrap_users
from backend.models import ModelService
from backend.retrieval import KnowledgeService

PDF_NAME = "计算机网络·课程讲义.pdf"
PPT_NAME = "计算机网络·实验指导.pptx"


def build_samples():
    """从可审阅源数据生成教材、课件与原文位置标注。"""
    directory = ROOT / "samples"
    course = json.loads((directory / "course.json").read_text(encoding="utf-8"))
    pdf_path, ppt_path = directory / PDF_NAME, directory / PPT_NAME
    with pymupdf.open() as pdf:
        for index, topic in enumerate(course["topics"][:20], 1):
            page = pdf.new_page(width=595, height=842)
            page.insert_text((48, 65), "计算机网络 / 自编演示讲义", fontname="china-s", fontsize=13, color=(0.1, 0.4, 0.34))
            page.insert_text((48, 113), f"第{index}章 {topic['title']}", fontname="china-s", fontsize=19)
            result = page.insert_textbox(pymupdf.Rect(48, 155, 548, 700), topic["text"], fontname="china-s", fontsize=12, lineheight=1.9)
            if result < 0:
                raise ValueError(f"样例 PDF 第 {index} 页文字超出页面")
            page.insert_text((48, 790), f"{index}", fontsize=10)
        pdf.save(pdf_path)
    presentation = Presentation()
    presentation.slide_width, presentation.slide_height = Inches(12.8), Inches(7.2)
    for index, topic in enumerate(course["topics"][20:], 1):
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = f"{index}. {topic['title']}"
        frame = slide.placeholders[1].text_frame
        frame.text = topic["text"]
        for paragraph in frame.paragraphs:
            paragraph.font.size = Pt(24)
    presentation.save(ppt_path)
    samples = []
    categories = ["概念解释", "术语查询", "知识比较", "综合分析"]
    for index, topic in enumerate(course["topics"]):
        quote = topic["text"].split("。")[0]
        for kind, question in enumerate(topic["questions"]):
            ordinal = len(samples) + 1
            samples.append(dict(id=f"NET-{ordinal:03d}", question=question, split="dev" if ordinal % 5 == 0 else "test", category=categories[kind], answerable=True,
                                reference_answer=topic["text"], references=[dict(document_name=PDF_NAME if index < 20 else PPT_NAME, page=index + 1 if index < 20 else index - 19, quote=quote)]))
    for question in course["outside"]:
        ordinal = len(samples) + 1
        samples.append(dict(id=f"NET-{ordinal:03d}", question=question, split="dev" if ordinal % 5 == 0 else "test", category="资料外问题", answerable=False,
                            reference_answer="所给课程资料未提供相关信息，应说明依据不足。", references=[]))
    (directory / "dataset.json").write_text(dumps(dict(name="计算机网络演示问答集（120题）", provenance=course["provenance"], samples=samples)), encoding="utf-8")
    return [pdf_path, ppt_path]


def seed():
    """幂等初始化演示课程，使用真实嵌入模型完成资料索引。"""
    files = build_samples()
    initialize()
    bootstrap_users()
    with connect() as db:
        owner = db.execute("SELECT id FROM users WHERE username='teacher'").fetchone()[0]
        course = db.execute("SELECT id FROM courses WHERE code='CS-NET-01'").fetchone()
        course_id = course[0] if course else uid()
        if not course:
            db.execute("INSERT INTO courses VALUES(?,?,?,?,?,?)", (course_id, "计算机网络", "CS-NET-01", "从网络分层到应用协议，结合教材与实验资料，理解网络通信的工作原理。", owner, now()))
    # 演示班级“计科2301演示班”（加入码 CSNET2301），演示学生自动入班。
    bootstrap_demo_class()
    model = ModelService()
    knowledge = KnowledgeService(model)
    try:
        for path in files:
            with connect() as db:
                existing = db.execute("SELECT d.id,v.id version_id,v.status FROM documents d JOIN versions v ON v.document_id=d.id WHERE d.course_id=? AND d.name=? ORDER BY v.version DESC LIMIT 1", (course_id, path.name)).fetchone()
                if existing and existing["status"] == "ready":
                    print(f"保留已有演示资料：{path.name}")
                    continue
                if existing:
                    version_id = existing["version_id"]
                else:
                    document_id, version_id = uid(), uid()
                    relative = f"uploads/{version_id}{path.suffix}"
                    destination = settings.data_dir / relative
                    shutil.copyfile(path, destination)
                    db.execute("INSERT INTO documents VALUES(?,?,?,?,?)", (document_id, course_id, path.name, 0, now()))
                    db.execute("INSERT INTO versions(id,document_id,version,filename,path,sha256,status,embedding_model,created_at) VALUES(?,?,?,?,?,?,?,?,?)", (version_id, document_id, 1, path.name, relative, hashlib.sha256(path.read_bytes()).hexdigest(), "queued", settings.embed_model, now()))
            knowledge.process(version_id)
            with connect() as db:
                version = db.execute("SELECT status,error,chunks FROM versions WHERE id=?", (version_id,)).fetchone()
            if version["status"] != "ready":
                raise RuntimeError(version["error"])
            print(f"已入库：{path.name}，{version['chunks']} 个双策略片段")
    finally:
        knowledge.close()
        model.close()


if __name__ == "__main__":
    seed()
