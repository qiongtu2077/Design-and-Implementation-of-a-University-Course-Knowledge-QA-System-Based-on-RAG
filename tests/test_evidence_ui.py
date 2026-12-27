"""真实浏览器走查生产构建；后端使用临时数据库和具名合成回答。"""
import json
import os
import re
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn

from backend.config import ROOT, settings
from backend.models import ModelService
from tests.test_scoring import DATASET, NOTES, REAL_GENERATE
from tests.test_workflow import create_course, upload

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def isolated_ui(client, teacher, monkeypatch):
    """临时服务仅监听本地随机端口，复用测试生命周期和隔离的向量库。"""
    if not (ROOT/"frontend/dist/index.html").exists():
        pytest.skip("先运行前端生产构建再验收")
    monkeypatch.setattr(settings, "enable_evidence_study", True)
    monkeypatch.setattr(ModelService, "generate", REAL_GENERATE)
    course = create_course(client, teacher, "计算机网络")
    upload(client, teacher, course, NOTES)
    calls = []

    def model_response(request):
        """后台任务与流式问答共用同一套有出处的固定回答，不计入实机指标。"""
        if request.url.path == "/api/tags":
            return httpx.Response(200, json=dict(models=[]))
        if request.url.path == "/api/ps":
            return httpx.Response(200, json=dict(models=[]))
        body = json.loads(request.content)
        calls.append(body["model"])
        props = body["format"]["properties"]
        if "items" in props:
            actual = re.search(r"\[(\d+)\] 第\d+页 [^\[]*可靠字节流", body["messages"][1]["content"])
            if actual is None:
                return httpx.Response(200, json={"done":True, "message":{"content":'{"items":[{"aspect":1,"statements":[]}]}'}})
            # 夹具向量完全相同，引用实际编号而不假设同分时的顺序。
            content = {"items": [{"aspect":1, "statements":[{"text":"TCP 提供可靠的字节流服务。", "sentence_ids":[int(actual[1])]}]}]}
        else:
            content = {"claims":[{"text":"TCP 提供可靠的字节流服务。", "citations":[1]}]}
        return httpx.Response(200, json={"message":{"content":json.dumps(content)}, "done":True,
                                        "prompt_eval_count":100,"eval_count":28})

    models = client.app.state.knowledge.models
    models.client.close()
    models.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(model_response))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(client.app, lifespan="off", log_level="error", ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}", calls
        finally:
            server.should_exit = True
            thread.join(5)
            assert not thread.is_alive()


def test_teacher_study_journey(isolated_ui, tmp_path):
    """双宽度走查登录、增强问答、原句、诊断、同题输入和历史回看。"""
    url, calls = isolated_ui
    artifacts = Path(os.environ.get("EVIDENCE_UI_ARTIFACTS", tmp_path))
    artifacts.mkdir(parents=True, exist_ok=True)
    failures = []
    with playwright.sync_playwright() as pw:
        # 无需修改个人浏览器配置，使用临时用户目录和已安装的桌面浏览器。
        browser = pw.chromium.launch(headless=True, channel=os.environ.get("EVIDENCE_BROWSER_CHANNEL", "chrome"),
                                     args=["--disable-gpu", "--disable-background-networking"])
        try:
            for width in (1366, 375):
                page = browser.new_page(viewport={"width":width,"height":850}, locale="zh-CN")
                page.set_default_timeout(10000)
                page.on("pageerror", lambda error: failures.append(str(error)))
                try:
                    page.goto(url)
                    page.get_by_role("button", name="进入学习空间").click()
                    page.locator(".retrieval-select").click()
                    page.get_by_label("证据组织", exact=True).select_option(label="增强问答 · 原句引用")
                    page.get_by_label("输入课程问题").fill("TCP提供什么服务？")
                    page.get_by_label("发送问题", exact=True).click()
                    page.locator(".source-jump").click()
                    assert "可靠" in page.locator(".source-full-text mark").inner_text()
                    page.screenshot(path=artifacts/f"source-{width}.png")
                    page.get_by_label("关闭详情", exact=True).click()
                    assert page.evaluate("document.documentElement.scrollWidth") <= width+1
                    page.get_by_role("button",name="检索诊断",exact=True).click()
                    page.get_by_label("诊断问题").fill("TCP提供什么服务？")
                    page.get_by_label("同时预览证据筛选过程").check()
                    count = len(calls)
                    page.get_by_role("button",name="诊断",exact=True).click()
                    page.get_by_text("证据筛选",exact=True).wait_for()
                    assert count == len(calls)
                    page.locator(".selection-review").scroll_into_view_if_needed()
                    page.screenshot(path=artifacts/f"diagnostic-{width}.png")
                    assert page.evaluate("document.documentElement.scrollWidth") <= width+1
                    page.get_by_role("button",name="对比实验",exact=True).click()
                    page.get_by_label("实验方案",exact=True).select_option("ablation")
                    with page.expect_file_chooser() as chooser:
                        page.get_by_role("button",name="导入 JSON").click()
                    chooser.value.set_files({"name":"fixture.json","mimeType":"application/json",
                                             "buffer":json.dumps(DATASET,ensure_ascii=False).encode()})
                    with page.expect_response(lambda r: r.url.endswith("/api/experiments") and r.request.method == "POST") as result:
                        page.get_by_role("button",name="运行实验",exact=True).click()
                    assert result.value.status == 202
                    page.get_by_role("button",name="对照各组回答与模型输入").click()
                    group = page.locator(".sample-comparison details").filter(has_text="原句引用")
                    group.locator("summary").click()
                    group.get_by_text("模型输入",exact=True).wait_for()
                    assert "原文" in group.inner_text()
                    page.screenshot(path=artifacts/f"experiment-{width}.png")
                    assert page.evaluate("document.documentElement.scrollWidth") <= width+1
                    page.get_by_role("button", name="课程问答",exact=True).click()
                    page.locator(".source-jump").wait_for()
                finally:
                    page.screenshot(path=artifacts/f"last-{width}.png")
                    page.close()
            assert not failures, failures
        finally:
            browser.close()


# -------------------- 本地盲评材料 -------------------- #
def test_local_review_export(tmp_path):
    """匿名评审页对合成记录导出评分，并确认独立题需逐条勾选才能导出。"""
    from scripts.study_review import read_ratings
    cards = [dict(token="a", question="测试材料是否有依据？", reference="合成文本", answerable=True,
                  answer="有依据 [1]", cited=[dict(number=1,text="合成依据")],refusal=False)]
    template = (ROOT/"scripts/review_form.html").read_text(encoding="utf8")
    page_file = tmp_path/"form.html"
    page_file.write_text(template.replace("/*CARDS*/[]",json.dumps(cards)), encoding="utf8")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, channel=os.environ.get("EVIDENCE_BROWSER_CHANNEL","chrome"),
                                     args=["--disable-gpu","--disable-background-networking"])
        try:
            page = browser.new_page(viewport={"width":375,"height":860})
            page.set_default_timeout(6000)
            page.goto(page_file.as_uri())
            page.get_by_placeholder("填写真实署名").fill("仅用于自动化测试")
            page.get_by_label("2 正确且完整").check()
            page.locator("summary").click()
            page.get_by_label("1 部分支持").check()
            with page.expect_download() as exported:
                page.get_by_role("button",name="导出评分表").click()
            file = tmp_path/"ratings.csv"
            exported.value.save_as(file)
            # 此处仅在临时目录中验证序列化，不写入实际研究评分。
            fields = read_ratings(file, {"a":cards[0]})["a"]
            assert fields["correctness"] == 2 and fields["support"] == 1
            template = (ROOT/"scripts/holdout_form.html").read_text(encoding="utf8")
            contents = dict(digest="test-only",questions=[dict(id="TEST",question="合成问题",category="测试",references=[],reference_answer="样例")])
            target = tmp_path / "check.html"
            target.write_text(template.replace("/*REVIEW*/{}",json.dumps(contents)), encoding="utf8")
            page.goto(target.as_uri())
            page.get_by_placeholder("真实署名").fill("仅用于自动化测试")
            page.locator("#agree").check()
            assert page.get_by_text("导出审定文件").is_disabled()
            page.get_by_label("已核对这一题").check()
            assert page.get_by_text("导出审定文件").is_enabled()
            assert page.evaluate("document.documentElement.scrollWidth")<=375
        finally:
            browser.close()
