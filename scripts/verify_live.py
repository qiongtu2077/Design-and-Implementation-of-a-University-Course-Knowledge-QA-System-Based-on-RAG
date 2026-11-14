"""使用真实 GPU 模型验收回答、拒答、来源、反馈与向量缓存。"""
import json
import time
import httpx
from backend.config import ROOT
from backend.models import ModelService


def main():
    """执行本地演示课程关键链路，并保存可复查的实际响应。"""
    output = ROOT / "reports" / "raw"
    output.mkdir(parents=True, exist_ok=True)
    with httpx.Client(base_url="http://127.0.0.1:8010/api", timeout=180, trust_env=False) as client:
        login = client.post("/auth/login", json={"username": "student", "password": "student123"})
        login.raise_for_status()
        client.headers["Authorization"] = "Bearer " + login.json()["token"]
        course = next(item for item in client.get("/courses").json() if item["code"] == "CS-NET-01")
        answers = []
        for question in ["TCP 和 UDP 有什么区别？", "本学期计算机网络考试的具体日期是什么？"]:
            response = client.post("/questions", json={"course_id": course["id"], "question": question})
            response.raise_for_status()
            answer = response.json()
            answers.append(answer)
            print(f"{question} 拒答={answer['refused']} 检索={answer['retrieval_ms']}ms 生成={answer['generation_ms']}ms\n{answer['answer']}", flush=True)
        assert not answers[0]["refused"], "课程内问题没有得到带有效引用的回答"
        assert answers[1]["refused"], "资料外问题没有明确拒答"
        evidence = next(item for item in answers[0]["evidence"] if item["cited"])
        source = client.get(f"/sources/{evidence['version_id']}/{evidence['page_start']}")
        source.raise_for_status()
        download = client.get(f"/versions/{evidence['version_id']}/download")
        download.raise_for_status()
        feedback = client.post(f"/questions/{answers[0]['id']}/feedback", json={"rating": 1, "comment": "实机验收：回答含可核查课程引用，原文与原文件均可打开。"})
        feedback.raise_for_status()
        client.post("/auth/logout")
        login = client.post("/auth/login", json={"username": "teacher", "password": "teacher123"})
        login.raise_for_status()
        client.headers["Authorization"] = "Bearer " + login.json()["token"]
        feedback = next(item for item in client.get("/feedback", params={"course_id": course["id"]}).json() if item["question_id"] == answers[0]["id"])
        review = client.patch(f"/feedback/{feedback['id']}", json={"status": "resolved", "reply": "已核查本次课程来源与原文定位，验收通过。"})
        review.raise_for_status()
        status = client.get("/system").json()
        assert status["gpu_active"], status
        client.post("/auth/logout")
    model = ModelService()
    times = []
    for _ in range(2):
        started = time.perf_counter()
        vector = model.embed(["GPU缓存验收：相同资料文本只计算一次。"])[0]
        times.append(round((time.perf_counter() - started) * 1000, 2))
        assert len(vector) == 1024
    model.close()
    result = dict(answers=answers, source=source.json(), source_download_bytes=len(download.content), system=status, cache_first_ms=times[0], cache_repeat_ms=times[1], feedback_reviewed=True)
    (output / "live-verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"真实 GPU 验收通过；向量缓存首次/重复：{times}ms", flush=True)


if __name__ == "__main__":
    main()
