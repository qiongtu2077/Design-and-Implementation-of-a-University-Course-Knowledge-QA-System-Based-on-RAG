"""通过隔离应用的真实路由检查课程边界与响应时间。"""
import json
import statistics
import subprocess
import sys
import time

import pymupdf
from .study_io import ROOT, read, write, timestamp
from .study_batch import locked_plan

QUESTION = "本课程实验报告每周什么时候提交？"
FILE = "实验提交规则.pdf"


def rule_pdf(day):
    """生成仅星期不同的合成课件，另备没有提交日期的条件。"""
    with pymupdf.open() as doc:
        page = doc.new_page()
        fact = f"本课程实验报告统一于每周{day}提交。" if day else "本课程实验报告须在课程平台提交。"
        page.insert_textbox((45, 66, 540, 680), fact+"请在课程平台上传本周的实验记录和实验结论。", fontname="china-s", fontsize=14)
        return doc.tobytes()


def upload_rule(client, course, data, document=None):
    """走真实上传流程，核对最新尝试与当前生效版本。"""
    url = f"/api/courses/{course}/documents"
    r = client.post(url, files={"file": (FILE, data, "application/pdf")}, params={"document_id": document} if document else {})
    r.raise_for_status()
    latest, = client.get(url).json()
    if latest["version_id"] != r.json()["version_id"]:
        raise ValueError("登记的版本与最新上传不一致")
    return latest


def check_versions(run, directory):
    """记录六个主场景、同会话追问、损坏重试和仅删除日期的反例。"""
    from .study_index import local_course
    from backend.db import connect
    outcomes = []
    with local_course() as (client, course, service):
        def new_course(code):
            """新建本次验收专用课程。"""
            response = client.post("/api/courses", json=dict(name=code, code=code, description="同名资料隔离"))
            response.raise_for_status()
            return response.json()["id"]

        def ask(label, target, active, expected, day=None, conversation=None, question=QUESTION):
            """核对当轮实际输入、证据版本与回答，区分数据范围失败和生成失误。"""
            response = client.post("/api/questions", json=dict(course_id=target, question=question, conversation_id=conversation,
                                                              evidence_mode="enhanced"))
            response.raise_for_status()
            value = response.json()
            hits = value["evidence"]
            messages = value["config"]["messages"]
            scope_ok = all(h["course_id"] == target and h["version_id"] == active for h in hits)
            # 消息给每句单独编号，不能要求原段落在提示中仍为一个连续字符串。
            material = messages[1]["content"].split("原文：", 1)[-1] if messages else ""
            if active is None:
                scope_ok = scope_ok and not hits and not messages
            else:
                scope_ok = scope_ok and bool(hits) and all(s["text"] in material for h in hits for s in h.get("sentences", [h]) if messages)
            if day:
                scope_ok = scope_ok and all(f"周{day}" in h["text"] for h in hits)
                scope_ok = scope_ok and not any(f"周{other}" in material for other in "三五一" if other != day)
                quality = (not value["refused"] and f"周{day}" in value["answer"] and any(h["cited"] for h in hits)
                           and not any(f"周{other}" in value["answer"] for other in "三五一" if other != day))
            else:
                quality = bool(value["refused"])
            outcomes.append(dict(label=label, expected=expected, scope=scope_ok, quality=quality, status="pass" if scope_ok and quality else "fail"))
            write(directory / f"{len(outcomes):02}-{label}.json", dict(**outcomes[-1], response=value))
            if not scope_ok:
                raise ValueError(f"{label} 检索到其他版本或不属于本课的证据")
            return value

        ask("空课程", course, None, "拒答")
        first = upload_rule(client, course, rule_pdf("三"))
        if first["current_version"] != 1:
            raise ValueError("第一版未就绪")
        original = ask("第一版", course, first["version_id"], "周三", "三")
        old_page = f"/api/sources/{first['version_id']}/1"
        empty = client.post(f"/api/courses/{course}/documents", params={"document_id":first["id"]}, files={"file":(FILE,b"")})
        if empty.status_code != 422:
            raise ValueError("空文件未被提前拒绝")
        damaged = upload_rule(client, course, b"bad-pdf-version", first["id"])
        if (damaged["version"], damaged["current_version"], damaged["status"]) != (2,1,"failed"):
            raise ValueError("损坏版本错误占用生效位置")
        ask("损坏更新", course, first["version_id"], "周三", "三")
        conversation = client.post("/api/conversations", json=dict(course_id=course)).json()["id"]
        ask("会话首问", course, first["version_id"], "周三", "三", conversation)
        latest = upload_rule(client, course, rule_pdf("五"), first["id"])
        if (latest["version"], latest["current_version"]) != (3,3):
            raise ValueError("重新上传后未发布第三版")
        ask("第三版", course, latest["version_id"], "周五", "五")
        if "周三" not in client.get(old_page).json()["text"]:
            raise ValueError("课件更新后丢失旧版原文")
        ask("旧会话追问", course, latest["version_id"], "周五", "五", conversation, "那现在呢？")
        other = new_course("STUDY-02")
        second = upload_rule(client, other, rule_pdf("一"))
        ask("另一门课程", other, second["version_id"], "周一", "一")
        with connect() as db:
            row = db.execute("SELECT course_id,name FROM documents WHERE id=?", (first["id"],)).fetchone()
            if not row or tuple(row) != (course, FILE):
                raise ValueError("测试资料归属不符，拒绝删除")
        client.delete("/api/documents/"+first["id"]).raise_for_status()
        ask("移除资料", course, None, "拒答")
        after = client.get("/api/questions/"+original["id"]).json()
        missing = client.get(old_page)
        if after["evidence"] != original["evidence"] or missing.status_code != 404:
            raise ValueError("删档后快照或原页状态异常")
        ask("另一门课程未受影响", other, second["version_id"], "周一", "一")
        retry_course = new_course("STUDY-03")
        invalid = upload_rule(client, retry_course, b"bad-retry")
        client.post(f"/api/versions/{invalid['version_id']}/retry").raise_for_status()
        retried, = client.get(f"/api/courses/{retry_course}/documents").json()
        if retried["status"] != "failed" or retried["version_id"] != invalid["version_id"]:
            raise ValueError("重试不应产生另一版本或使坏文件就绪")
        no_date = upload_rule(client, other, rule_pdf(None), second["id"])
        ask("同主题无日期", other, no_date["version_id"], "拒答")
    result = dict(outcomes=outcomes, snapshot_retained=True, deleted_page_status=404, empty_rejected=True,
                  retry_preserved=True, version_order=[first["version"], damaged["version"], latest["version"]])
    write(directory / "versions.json", result)
    return dict(passed=sum(r["status"]=="pass" for r in outcomes), total=len(outcomes), scope=all(r["scope"] for r in outcomes))


# -------------------- ASGI 实时事件计时 -------------------- #
class EventClock:
    """在应用发送事件处打点，避免测试客户端缓冲造成虚假的首条等待。"""
    def __init__(self, app):
        """记录独立请求起始时间。"""
        self.app = app
        self.times = {}

    async def __call__(self, scope, receive, send):
        """只为问答流打点，所有其他请求正常传递。"""
        if scope["type"] != "http" or scope["path"] != "/api/questions/stream":
            return await self.app(scope, receive, send)
        self.times = {}
        started = time.perf_counter()

        async def measured(message):
            """读取本服务每个完整的事件块，保留首次证据和首个有效正文时间。"""
            if message["type"] == "http.response.body" and message.get("body"):
                data = message["body"].decode("utf8")
                event = data.split("\n", 1)[0].removeprefix("event: ")
                if event in {"evidence", "delta", "done", "error"}:
                    self.times.setdefault(event, round((time.perf_counter()-started)*1000, 2))
            await send(message)
        return await self.app(scope, receive, measured)


def measure_stream(run, directory):
    """同机预热后交替调用原融合与冻结候选，诚实保留拒答及失败。"""
    from .study_index import local_course
    from backend.main import app
    from backend.config import settings
    from backend.study import selected_stage
    plan = locked_plan(run)
    settings.evidence_plan_path = run / "frozen.json"
    if selected_stage(corpus=plan["corpus"]) != plan["stage"]:
        raise ValueError("候选不一致")
    timing = EventClock(app)
    queries = {s["id"]:s["question"] for s in read(ROOT/"samples/real_dataset.json")["samples"] if s["split"] == "dev"}
    selected = ("Q066","Q098","Q006","Q115")
    results = []
    with local_course(timing) as (client, course, service):
        for turn in range(4):
            for sid in selected if turn else selected[:1]:
                modes = ("legacy", "enhanced") if turn % 2 else ("enhanced", "legacy")
                for mode in modes:
                    response = client.post("/api/questions/stream", json=dict(course_id=course, question=queries[sid], evidence_mode=mode))
                    response.raise_for_status()
                    events = [dict(line.split(": ",1) for line in block.splitlines()) for block in response.text.strip().split("\n\n")]
                    if events[-1]["event"] != "done":
                        raise RuntimeError(events[-1]["data"])
                    final = json.loads(events[-1]["data"])
                    item = dict(mode=mode, turn=turn, sample_id=sid, refused=final["refused"], question_id=final["id"],
                                evidence_ms=timing.times["evidence"], first_ms=None if final["refused"] else timing.times["delta"],
                                total_ms=timing.times["done"], tokens=final["tokens"], actual_stage=final["config"]["actual_stage"])
                    if mode == "enhanced" and item["actual_stage"] != plan["stage"]:
                        raise ValueError("增强方案未生效")
                    write(directory / f"{turn}-{sid}-{mode}.json", dict(point=item, events=events))
                    results.append(item)
                    print(mode, sid, turn, item["total_ms"], flush=True)
    medians = {}
    for mode in ("legacy", "enhanced"):
        rows = [r for r in results if r["mode"] == mode and r["turn"]]
        medians[mode] = {}
        for field in ("evidence_ms","first_ms","total_ms"):
            values = sorted(r[field] for r in rows if r[field] is not None)
            medians[mode][field] = dict(n=len(values), median=statistics.median(values) if values else None,
                                       p95=values[(95*len(values)+99)//100-1] if values else None)
    write(directory / "timing.json", dict(measures=results, statistics=medians, measured_at="ASGI send"))
    return medians


def verify(run):
    """独立建库和计时分进程运行，实机调用不改用户业务库。"""
    batch = time.strftime("%Y%m%d-%H%M%S")
    folder = run / "checks" / batch
    folder.mkdir(parents=True, exist_ok=False)
    for part in ("versions", "timing"):
        command = [sys.executable, "-m", "scripts.evidence_study", "check", "--run", str(run), "--case", part, "--batch", batch]
        rc = subprocess.run(command, cwd=ROOT).returncode
        if rc:
            raise RuntimeError(f"{part} 实机检查失败，见 {folder}")
    result = dict(batch=batch, versions=read(folder/"versions.json"), timing=read(folder/"timing.json")["statistics"])
    write(run / "checks/verification.json", result, replace=True)
    return dict(batch=batch, verified_at=timestamp(), versions=len(result["versions"]["outcomes"]), timings=24)
