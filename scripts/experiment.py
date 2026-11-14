"""通过运行中的系统执行实验，保存原始结果和人工评分表。"""
import argparse
import json
import time
from pathlib import Path
import httpx


def main():
    """登录本地教师账号，运行选定数据集并导出真实实验产物。"""
    parser = argparse.ArgumentParser(description="课程 RAG 四组对比实验")
    parser.add_argument("--base-url", default="http://127.0.0.1:8010")
    parser.add_argument("--username", default="teacher")
    parser.add_argument("--password", default="teacher123")
    parser.add_argument("--course-code", default="CS-NET-01")
    parser.add_argument("--split", choices=["dev", "test"], default="test")
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("reports/raw"))
    args = parser.parse_args()
    with httpx.Client(base_url=args.base_url, timeout=180, trust_env=False) as client:
        response = client.post("/api/auth/login", json={"username": args.username, "password": args.password})
        response.raise_for_status()
        client.headers["Authorization"] = "Bearer " + response.json()["token"]
        courses = client.get("/api/courses").json()
        course = next(item for item in courses if item["code"] == args.course_code)
        payload = dict(course_id=course["id"], split=args.split, generate_answers=args.generate)
        if args.dataset:
            payload["dataset"] = json.loads(args.dataset.read_text(encoding="utf-8"))
        response = client.post("/api/experiments", json=payload)
        response.raise_for_status()
        experiment_id = response.json()["id"]
        print(f"实验已启动：{experiment_id}", flush=True)
        while True:
            response = client.get("/api/experiments", params={"course_id": course["id"]})
            response.raise_for_status()
            experiment = next(item for item in response.json() if item["id"] == experiment_id)
            if experiment["status"] != "running":
                break
            time.sleep(3)
        if experiment["status"] == "failed":
            raise RuntimeError(experiment["error"])
        args.output.mkdir(parents=True, exist_ok=True)
        for format in ("json", "csv"):
            response = client.get(f"/api/experiments/{experiment_id}/export", params={"format": format})
            response.raise_for_status()
            (args.output / f"{experiment_id}.{format}").write_bytes(response.content)
        for group in experiment["result"]["groups"]:
            print(f"{group['label']}: Hit@5={group['hit_at_5']:.3f}, MRR={group['mrr']:.3f}, 检索={group['mean_retrieval_ms']:.2f}ms")
        client.post("/api/auth/logout")


if __name__ == "__main__":
    main()
