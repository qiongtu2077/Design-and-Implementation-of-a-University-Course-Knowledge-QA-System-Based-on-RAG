"""F1.6 / F2.1：在线评分与 CSV 回导、评分来源、分层统计与失败案例、可选重排序第五组、BM25 防误答、课程教学概览。"""
import json
import httpx
import pytest
from backend.config import settings
from backend.models import ModelService
from backend.qa import REFUSAL
from tests.test_workflow import create_course, upload

REAL_GENERATE = ModelService.generate
NOTES = "# 第二章 传输层\nTCP提供面向连接的可靠字节流服务，使用序号、确认与重传机制保证可靠交付。\n# 第三章 网络层\n路由器根据转发表转发分组，IP协议提供尽力而为的数据报服务。"
DATASET = {"name": "评分测试集", "provenance": "自动化测试构造", "samples": [
    {"id": "A", "question": "TCP提供什么服务", "split": "test", "category": "概念解释", "answerable": True, "reference_answer": "面向连接的可靠字节流", "references": [{"document_name": "讲义.md", "page": 1, "quote": "TCP提供面向连接的可靠字节流服务"}]},
    {"id": "B", "question": "IP协议提供什么服务", "split": "test", "category": "术语查询", "answerable": True, "reference_answer": "尽力而为的数据报服务", "references": [{"document_name": "讲义.md", "page": 1, "quote": "IP协议提供尽力而为的数据报服务"}]},
    {"id": "C", "question": "期末考试在哪个教室", "split": "test", "category": "资料外问题", "answerable": False, "reference_answer": "依据不足", "references": []}]}


@pytest.fixture
def generating(client, monkeypatch):
    """真实 generate 实现 + 符合 Ollama 契约的回答替身（要点格式与直接问答格式）。"""
    def respond(request):
        """按输出格式返回要点或直接答案。"""
        body = json.loads(request.content)
        content = '{"answer":"不清楚具体安排。"}' if "answer" in body["format"]["properties"] else '{"claims":[{"citations":[1],"text":"依据资料作答。"}]}'
        return httpx.Response(200, json={"message": {"content": content}, "eval_count": 10, "prompt_eval_count": 20})

    models = client.app.state.knowledge.models
    models.client.close()
    models.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    monkeypatch.setattr(ModelService, "generate", REAL_GENERATE)


def run(client, headers, course, generate=True):
    """运行实验并返回实验摘要。"""
    response = client.post("/api/experiments", headers=headers, json={"course_id": course, "dataset": DATASET, "generate_answers": generate})
    assert response.status_code == 202, response.text
    experiment = client.get(f"/api/experiments?course_id={course}", headers=headers).json()[0]
    assert experiment["status"] == "completed", experiment["error"]
    return experiment


def group(result, key):
    """按组别键读取聚合指标。"""
    return next(item for item in result["groups"] if item["key"] == key)


def test_online_scores_recompute_metrics_and_record_provenance(client, teacher, generating):
    """逐题评分写回后重算正确性/引用支持/拒答指标，记录评分来源；字段缺省保持原值，显式 null 清除；逐题保存门槛记录与拒答来源。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    experiment = run(client, teacher, course)
    url = f"/api/experiments/{experiment['id']}/scores"
    result = client.patch(url, headers=teacher, json={"items": [
        {"group": "structure_hybrid", "sample_id": "A", "human_correctness": 2, "human_citation_support": 2},
        {"group": "structure_hybrid", "sample_id": "B", "human_correctness": 1, "human_citation_support": 1, "human_notes": "遗漏尽力而为"}]}).json()
    hybrid = group(result, "structure_hybrid")
    assert hybrid["correctness_mean"] == 1.5 and hybrid["correctness_rate"] == 0.75 and hybrid["correctness_full_rate"] == 0.5
    assert hybrid["citation_support_rate"] == 0.75 and hybrid["scored_count"] == 2
    assert result["scoring"]["scorers"] == {"人工评分（陈老师）": 2}
    # 待评条数：5 组 × 3 题共 15 条结果，已拒答的资料外问题没有可评内容，不计入。
    every = client.get(f"/api/experiments/{experiment['id']}", headers=teacher).json()["items"]
    refused_outside = [item for item in every if item["group"] != "direct_baseline" and not item["sample"]["answerable"] and item["refused"]]
    assert len(every) == 15 and refused_outside and result["scoring"]["gradable"] == 15 - len(refused_outside)
    result = client.patch(url, headers=teacher, json={"scorer": "AI 辅助评分（Claude Opus 5.5，待人工复核）", "items": [
        {"group": "direct_baseline", "sample_id": "C", "direct_refused": 0, "human_correctness": 0},
        {"group": "structure_hybrid", "sample_id": "B", "human_notes": "补充说明"}]}).json()
    assert result["direct_summary"]["outside_refusal_rate"] == 0 and result["direct_summary"]["outside_judged"] == 1
    assert group(result, "structure_hybrid")["correctness_mean"] == 1.5
    assert "AI 辅助评分（Claude Opus 5.5，待人工复核）：2 条" in result["scoring"]["provenance"]
    cleared = client.patch(url, headers=teacher, json={"items": [{"group": "structure_hybrid", "sample_id": "B", "human_correctness": None}]}).json()
    assert group(cleared, "structure_hybrid")["correctness_mean"] == 2
    items = {item["sample_id"]: item for item in client.get(f"/api/experiments/{experiment['id']}?group=structure_hybrid", headers=teacher).json()["items"]}
    assert items["B"]["human_notes"] == "补充说明" and items["B"]["human_citation_support"] == 1 and items["B"]["bad"]
    assert items["A"]["guard"]["type"] == "semantic_similarity" and items["A"]["guard"]["passed"] is True and not items["A"]["refused"] and items["A"]["refusal_reason"] == ""
    for invalid in ({"group": "direct_baseline", "sample_id": "A", "human_citation_support": 2}, {"group": "structure_bm25", "sample_id": "A", "direct_refused": 1},
                    {"group": "structure_hybrid", "sample_id": "Z", "human_correctness": 1}, {"group": "structure_hybrid", "sample_id": "A", "human_correctness": 3}):
        assert client.patch(url, headers=teacher, json={"items": [invalid]}).status_code == 422
    categories = {(item["group"], item["category"]) for item in cleared["categories"]}
    assert ("structure_hybrid", "资料外问题") in categories and ("direct_baseline", "概念解释") in categories


def test_csv_round_trip_utf8_and_gbk_with_line_errors(client, teacher, generating):
    """导出的评分表填写后可回导（UTF-8 BOM 与 GBK），错误单元格给出行号且不写入。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    experiment = run(client, teacher, course)
    exported = client.get(f"/api/experiments/{experiment['id']}/export?format=csv", headers=teacher).content.decode("utf-8-sig")
    header, *rows = exported.splitlines()
    columns = header.split(",")
    assert columns[-3:] == ["direct_refused_0_1", "human_notes", "scored_by"]
    filled = [header]
    for row in rows:
        cells = row.split(",")
        if cells[0] == "structure_vector":
            cells[columns.index("human_correctness_0_1_2")] = "2"
            cells[columns.index("human_citation_support_0_1_2")] = "1"
            cells[columns.index("human_notes")] = "离线复核"
        filled.append(",".join(cells))
    url = f"/api/experiments/{experiment['id']}/import-scores"
    response = client.post(url, headers=teacher, files={"file": ("scores.csv", ("﻿" + "\n".join(filled)).encode("utf-8"))}, data={"scorer": "人工评分（离线 CSV）"})
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 3 and group(response.json()["result"], "structure_vector")["correctness_rate"] == 1
    gbk = "\n".join(line.replace("离线复核", "国标编码复核") for line in filled).encode("gbk")
    assert client.post(url, headers=teacher, files={"file": ("scores.csv", gbk)}).json()["updated"] == 3
    target = next(line for line in filled if line.startswith("structure_vector,"))
    error = client.post(url, headers=teacher, files={"file": ("scores.csv", (header + "\n" + target.replace(",2,1,", ",5,1,", 1)).encode("utf-8"))})
    assert error.status_code == 422 and "第 2 行" in error.json()["detail"]
    assert client.post(url, headers=teacher, files={"file": ("scores.csv", "a,b\n1,2".encode())}).status_code == 422
    assert client.post(url, headers=teacher, files={"file": ("scores.csv", header.encode())}).status_code == 422
    items = client.get(f"/api/experiments/{experiment['id']}?group=structure_vector", headers=teacher).json()["items"]
    assert {item["human_notes"] for item in items} == {"国标编码复核"} and {item["scored_by"] for item in items} == {"人工评分（陈老师）"}


def test_retrieval_only_experiment_cannot_be_scored(client, teacher):
    """未生成回答的实验只有检索指标，拒绝回答评分。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    experiment = run(client, teacher, course, generate=False)
    response = client.patch(f"/api/experiments/{experiment['id']}/scores", headers=teacher, json={"items": [{"group": "structure_hybrid", "sample_id": "A", "human_correctness": 2}]})
    assert response.status_code == 422 and "未生成回答" in response.json()["detail"]


class KeywordReranker:
    """测试用重排序器：按片段包含的问题字符数打分（仅验证第五组接线，不代表真实模型效果）。"""
    name = "keyword-test-reranker"

    def __init__(self):
        """记录调用次数。"""
        self.calls = 0

    def score(self, query, texts):
        """返回每个片段的打分。"""
        self.calls += 1
        return [float(sum(1 for char in set(query) if char in text)) for text in texts]


def test_rerank_adds_fifth_group_when_enabled(client, teacher, monkeypatch):
    """启用重排序并加载模型后，实验追加“结构分块 + 融合检索 + 重排序”组，且仅该组调用重排序器。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    reranker = KeywordReranker()
    monkeypatch.setattr(settings, "enable_rerank", True)
    monkeypatch.setattr(client.app.state.knowledge, "reranker", reranker)
    result = run(client, teacher, course, generate=False)["result"]
    assert [item["key"] for item in result["groups"]][-1] == "structure_hybrid_rerank"
    assert result["config"]["rerank"] == {"enabled": True, "candidates": 20, "model": "keyword-test-reranker"}
    assert reranker.calls == 3
    items = client.get(f"/api/experiments/{client.get(f'/api/experiments?course_id={course}', headers=teacher).json()[0]['id']}?group=structure_hybrid_rerank", headers=teacher).json()["items"]
    assert all(hit["rerank_score"] is not None for item in items for hit in item["retrieved"])
    status = client.get("/api/system", headers=teacher).json()["rerank"]
    assert status["enabled"] and status["loaded"] and status["model"] == "keyword-test-reranker"


def test_bm25_guard_refuses_low_coverage_without_calling_model(client, teacher, student, monkeypatch):
    """纯 BM25 模式下问题内容词覆盖率低于门槛时直接拒答，不把低相关片段交给模型。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    calls = []
    original = ModelService.generate
    monkeypatch.setattr(ModelService, "generate", lambda self, *args, **kwargs: calls.append(args) or original(self, *args, **kwargs))
    outside = client.post("/api/questions", headers=student, json={"course_id": course, "question": "期末考试服务在哪个教室", "mode": "bm25"}).json()
    assert outside["refused"] and outside["answer"] == REFUSAL and not calls
    assert outside["config"]["guard"]["type"] == "bm25_coverage" and outside["config"]["guard"]["value"] < settings.bm25_min_coverage
    assert outside["config"]["guard"]["passed"] is False and outside["config"]["refusal_reason"] == "guard"
    inside = client.post("/api/questions", headers=student, json={"course_id": course, "question": "TCP使用哪些机制保证可靠交付", "mode": "bm25"}).json()
    assert not inside["refused"] and calls and inside["config"]["guard"]["value"] >= settings.bm25_min_coverage
    assert inside["config"]["guard"]["passed"] is True and inside["config"]["refusal_reason"] is None


def test_course_overview_counts_questions_refusals_terms_and_feedback(client, teacher, student):
    """教学概览统计累计问答、拒答占比、高频提问词与问题、待处理反馈。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, NOTES)
    for question in ("TCP提供什么服务", "TCP提供什么服务？", "期末考试在哪个教室进行"):
        mode = "bm25" if "期末" in question else "hybrid"
        answer = client.post("/api/questions", headers=student, json={"course_id": course, "question": question, "mode": mode}).json()
    client.post(f"/api/questions/{answer['id']}/feedback", headers=student, json={"rating": -1, "comment": "没有答案"})
    overview = client.get(f"/api/courses/{course}/overview", headers=teacher).json()
    assert overview["question_count"] == 3 and overview["refused_count"] == 1 and abs(overview["refusal_rate"] - 1 / 3) < 1e-9
    assert overview["top_questions"][0] == {"question": "TCP提供什么服务", "count": 2}
    assert {"term": "tcp", "count": 2} in overview["top_terms"]
    assert overview["feedback"] == {"pending": 1, "total": 1, "positive": 0, "negative": 1}
    assert overview["documents"]["documents"] == 1 and len(overview["trend"]) == 14 and overview["trend"][-1]["count"] == 3
    assert client.get(f"/api/courses/{course}/overview", headers=student).status_code == 403
