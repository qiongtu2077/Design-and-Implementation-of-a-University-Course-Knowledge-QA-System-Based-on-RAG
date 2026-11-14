"""验证原文标注、四组实验、资料外统计口径与导出。"""
from tests.test_workflow import create_course, upload


def test_experiment_metrics_exports_and_reference_validation(client, teacher):
    """资料外问题不进入命中率分母，找不到原文的标注不能运行。"""
    course = create_course(client, teacher)
    upload(client, teacher, course, "# TCP\nTCP提供可靠字节流，使用序号确认和重传机制。UDP不提供可靠交付。")
    dataset = {"name": "独立测试标注", "provenance": "自动化测试", "samples": [
        {"id": "A", "question": "TCP有什么作用", "split": "test", "category": "概念", "answerable": True, "reference_answer": "可靠字节流", "references": [{"document_name": "讲义.md", "page": 1, "quote": "TCP提供可靠字节流"}]},
        {"id": "B", "question": "明天考试时间是什么", "split": "test", "category": "资料外", "answerable": False, "reference_answer": "依据不足", "references": []},
    ]}
    response = client.post("/api/experiments", headers=teacher, json={"course_id": course, "dataset": dataset})
    assert response.status_code == 202, response.text
    experiment_id = response.json()["id"]
    experiment = client.get(f"/api/experiments?course_id={course}", headers=teacher).json()[0]
    assert experiment["status"] == "completed", experiment
    assert len(experiment["result"]["groups"]) == 4
    vector = experiment["result"]["groups"][0]
    assert vector["hit_at_5"] == 1 and vector["mrr"] == 1
    assert vector["answerable_count"] == 1 and vector["outside_count"] == 1
    assert client.get(f"/api/experiments/{experiment_id}/export", headers=teacher).json()["dataset"] == dataset["name"]
    csv = client.get(f"/api/experiments/{experiment_id}/export?format=csv", headers=teacher)
    assert "human_citation_support_0_1_2" in csv.text and "fixed_vector" in csv.text
    dataset["samples"][0]["references"][0]["quote"] = "资料中没有的原文"
    assert client.post("/api/experiments", headers=teacher, json={"course_id": course, "dataset": dataset}).status_code == 422
