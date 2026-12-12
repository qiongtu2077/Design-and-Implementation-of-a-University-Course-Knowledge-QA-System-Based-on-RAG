"""上传接口：大小上限流式拒收不留残留文件、硬失败不覆盖旧版、局部告警可见、旧版 PPT 提示。"""
import asyncio
import pytest
from fastapi import HTTPException
from backend.config import settings
from backend.main import UploadLimitMiddleware
from backend.parsing import ENCRYPTED, NO_SOFFICE
from tests import samples
from tests.test_workflow import create_course, upload


def uploads(directory):
    """当前上传目录中的文件名集合。"""
    return {path.name for path in (directory / "uploads").iterdir()}


def test_oversized_uploads_rejected_without_leftover_files(client, teacher, monkeypatch):
    """超过上限：有长度头时在读取请求体前拒收；长度头在余量内时由路由流式计数中断，均删除临时文件。"""
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    course = create_course(client, teacher)
    before = uploads(settings.data_dir)
    for size in (3 * 1024 * 1024, 1024 * 1024 + 300 * 1024):
        response = client.post(f"/api/courses/{course}/documents", headers=teacher, files={"file": ("超大讲义.txt", b"a" * size, "text/plain")})
        assert response.status_code == 413 and response.json()["detail"] == "文件大小超过 1 MB 上限，请压缩或拆分后上传"
    assert uploads(settings.data_dir) == before
    assert client.get(f"/api/courses/{course}/documents", headers=teacher).json() == []
    accepted = upload(client, teacher, course, "# 小文件\n大小在上限以内的资料可以正常上传。")
    assert accepted["status"] == "queued" and accepted["size"] > 0


def test_middleware_interrupts_streamed_body_without_length_header():
    """无 Content-Length 的分块请求在累计超限时立即中断。"""
    received = []

    async def downstream(scope, receive, send):
        """模拟逐块读取请求体的下游应用。"""
        while True:
            event = await receive()
            received.append(len(event.get("body", b"")))
            if not event.get("more_body"):
                break

    async def body():
        """持续发送 1 MB 数据块。"""
        return {"type": "http.request", "body": b"x" * 1024 * 1024, "more_body": True}

    scope = {"type": "http", "method": "POST", "path": "/api/courses/abc/documents", "headers": []}
    original = settings.max_upload_mb
    settings.max_upload_mb = 2
    try:
        with pytest.raises(HTTPException) as error:
            asyncio.run(UploadLimitMiddleware(downstream)(scope, body, None))
    finally:
        settings.max_upload_mb = original
    assert error.value.status_code == 413 and len(received) == 3


def test_encrypted_update_fails_and_keeps_current_version(client, teacher, student, tmp_path):
    """加密 PDF 作为新版本上传：状态 failed 并给出原因，学生仍检索到第 1 版。"""
    course = create_course(client, teacher)
    document = upload(client, teacher, course, "# TCP\nTCP通过序号、确认与重传实现可靠传输。")
    password, _ = samples.encrypted_pdfs(tmp_path)
    response = client.post(f"/api/courses/{course}/documents", params={"document_id": document["id"]}, headers=teacher,
                           files={"file": ("讲义.pdf", password.read_bytes(), "application/pdf")})
    assert response.status_code == 202
    item = client.get(f"/api/courses/{course}/documents", headers=teacher).json()[0]
    assert item["status"] == "failed" and item["error"] == ENCRYPTED and item["current_version"] == 1
    answer = client.post("/api/questions", headers=student, json={"course_id": course, "question": "TCP如何实现可靠传输"}).json()
    assert answer["evidence"] and all(evidence["version"] == 1 for evidence in answer["evidence"])


def test_mixed_scan_is_ready_with_page_warning_and_source_paging(client, teacher, tmp_path, monkeypatch):
    """9 页正常 + 1 页模糊：资料发布为 ready，告警与处理明细可见；原文页返回总页数与前后页。"""
    monkeypatch.setattr(settings, "ocr_dpi", 150)
    course = create_course(client, teacher)
    path = samples.mixed_pdf(tmp_path / "混合讲义.pdf")
    response = client.post(f"/api/courses/{course}/documents", headers=teacher, files={"file": (path.name, path.read_bytes(), "application/pdf")})
    assert response.status_code == 202, response.text
    item = client.get(f"/api/courses/{course}/documents", headers=teacher).json()[0]
    assert item["status"] == "ready" and item["progress_stage"] == "done" and item["progress_current"] == item["progress_total"] > 0
    assert item["warnings"] == ["共 10 页，已成功索引 9 页；第 10 页图像模糊或为纯插图，文本提取不完整，请核查原文"]
    assert item["details"]["unreadable_pages"] == [10]
    source = client.get(f"/api/sources/{item['version_id']}/1", headers=teacher).json()
    assert source["total_pages"] == 10 and source["prev_page"] is None and source["next_page"] == 2 and source["ocr"] is False
    assert client.get(f"/api/sources/{item['version_id']}/10", headers=teacher).json()["next_page"] is None


def test_legacy_ppt_without_libreoffice_is_rejected_with_hint(client, teacher, monkeypatch):
    """未安装 LibreOffice 时旧版 .ppt 直接给出另存为 .pptx 的提示。"""
    monkeypatch.setattr("backend.routes.documents.find_soffice", lambda: None)
    course = create_course(client, teacher)
    response = client.post(f"/api/courses/{course}/documents", headers=teacher, files={"file": ("旧课件.ppt", bytes.fromhex("D0CF11E0A1B11AE1") + b"0" * 64)})
    assert response.status_code == 422 and response.json()["detail"] == NO_SOFFICE
