"""报告与数据集脚本测试：分块消融指标、论文图表、答辩 PPT、实验摘要与标注校验。输入均为合成数据，只检验脚本行为，不代表任何实验结果。"""
import json
import sys
import numpy as np
import pytest
from PIL import Image
from backend.retrieval import LuceneBM25, reciprocal_rank_fusion, tokenize
from backend.parsing import Block, Page
from backend.schemas import Dataset, Reference, Sample
from pptx import Presentation
from scripts import build_defense_deck, chunk_ablation, dataset_tools, experiment_summary, generate_charts

GROUPS = ["fixed_vector", "structure_bm25", "structure_hybrid"]


def sample(sample_id, answerable=True):
    """一道合成测试题；资料外问题没有原文标注。"""
    references = [Reference(document_name="网络.pdf", page=3, quote="拥塞窗口")] if answerable else []
    return Sample(id=sample_id, question="什么是拥塞窗口？", split="test", category="术语查询" if answerable else "资料外问题",
                  answerable=answerable, reference_answer="限制发送速率的窗口", references=references)


def chunk(chunk_id, text, page=3):
    """一个合成片段。"""
    return dict(id=chunk_id, text=text, page_start=page, page_end=page, document_name="网络.pdf")


def test_ablation_metrics_count_rank_context_and_noise():
    samples = [sample("a"), sample("b"), sample("c", answerable=False)]
    noise, hit = chunk("n", "滑动窗口用于流量控制，接收方据此通告窗口大小"), chunk("h", "拥塞窗口限制发送方速率")
    summary, ranks = chunk_ablation.evaluate(samples, {"a": [noise, hit], "b": [noise], "c": [hit]}, {item.id: item.references for item in samples})
    assert ranks == [2, 0]
    assert summary["answerable_count"] == 2
    assert summary["hit_at_5"] == 0.5
    assert summary["mrr"] == 0.25
    assert summary["mean_context_chars"] == (2 * len(noise["text"]) + len(hit["text"])) / 2
    assert summary["redundancy_rate"] == pytest.approx((len(noise["text"]) / (len(noise["text"]) + len(hit["text"])) + 1) / 2)


def test_ablation_rankings_follow_cosine_bm25_and_system_fusion():
    chunks = [chunk("c1", "拥塞窗口与慢启动"), chunk("c2", "路由选择算法"), chunk("c3", "拥塞控制")]
    matrix = np.array([[1, 0], [0, 1], [0.6, 0.8]], dtype=np.float32)
    bm25 = LuceneBM25([tokenize(item["text"]) for item in chunks])
    ranked = chunk_ablation.rankings("拥塞窗口", np.array([1, 0], dtype=np.float32), chunks, matrix, bm25)
    assert ranked["vector"] == ["c1", "c3", "c2"]
    assert ranked["bm25"][0] == "c1" and "c2" not in ranked["bm25"]
    assert ranked["hybrid"] == reciprocal_rank_fusion([ranked["bm25"], ranked["vector"]], k=60)[0]


def experiment(scored=True):
    """最小的完整实验导出结构（含逐题计时、生成耗时、评分汇总与直接问答基线）。"""
    def rows(key):
        return [dict(timing=dict(embed_ms=0 if key == "structure_bm25" else 30.0, bm25_ms=0 if key == "fixed_vector" else 0.5,
                                 vector_ms=0 if key == "structure_bm25" else 3.0, fusion_ms=0.05), generated=True, generation_ms=4000 + 250 * index) for index in range(4)]
    groups = [dict(key=key, label=key, answerable_count=4, hit_at_5=0.75, mrr=0.5 + 0.1 * index, correctness_rate=0.6, correctness_full_rate=0.5,
                   citation_support_rate=0.7, outside_refusal_rate=1.0, mean_retrieval_ms=33.0, rows=rows(key)) for index, key in enumerate(GROUPS)]
    categories = [dict(group=key, category=name, answerable_count=2, hit_at_5=0.5, mrr=0.5) for key in GROUPS for name in ("术语查询", "概念解释")]
    return dict(dataset="合成测试数据", dataset_sha256="0" * 64, split="test", generation_enabled=True, groups=groups, categories=categories,
                direct_summary=dict(correctness_rate=0.4, correctness_full_rate=0.2, outside_refusal_rate=0.0),
                direct_baseline=[dict(generated=True, generation_ms=3000.0)],
                scoring=dict(scored=12, gradable=12, provenance="测试评分") if scored else dict(scored=0, gradable=12))


def ablation():
    """最小的分块消融输出结构。"""
    return dict(split="test", dataset_sha256="1" * 64, config={}, results=[
        dict(chunk_size=size, overlap=100, groups=[dict(key=key, answerable_count=4, hit_at_5=0.75, mrr=0.6, mean_context_chars=size * 4.0, redundancy_rate=0.5) for key in GROUPS])
        for size in (300, 600)])


def render(tmp_path, monkeypatch, data, with_ablation=True):
    """按命令行方式运行图表脚本，返回图表清单。"""
    source = tmp_path / "experiment.json"
    source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    argv = ["generate_charts", "--experiment", str(source), "--output", str(tmp_path / "charts")]
    if with_ablation:
        (tmp_path / "ablation.json").write_text(json.dumps(ablation()), encoding="utf-8")
        argv += ["--ablation", str(tmp_path / "ablation.json")]
    monkeypatch.setattr(sys, "argv", argv)
    generate_charts.main()
    return json.loads((tmp_path / "charts" / "charts_manifest.json").read_text(encoding="utf-8"))


def test_charts_render_five_figures_at_300_dpi_with_input_hashes(tmp_path, monkeypatch):
    manifest = render(tmp_path, monkeypatch, experiment())
    assert manifest["charts"] == ["fig1_retrieval_comparison.png", "fig2_category_breakdown.png", "fig3_rag_vs_direct.png",
                                  "fig4_latency_breakdown.png", "fig5_chunk_sensitivity.png"]
    for name in manifest["charts"]:
        with Image.open(tmp_path / "charts" / name) as image:
            assert round(image.info["dpi"][0]) == 300
    assert [len(item["sha256"]) for item in manifest["inputs"]] == [64, 64]
    assert manifest["inputs"][0]["scoring"]["provenance"] == "测试评分"


def test_answer_quality_chart_is_skipped_without_scores(tmp_path, monkeypatch):
    manifest = render(tmp_path, monkeypatch, experiment(scored=False), with_ablation=False)
    assert "fig3_rag_vs_direct.png" not in manifest["charts"]
    assert not (tmp_path / "charts" / "fig3_rag_vs_direct.png").exists()


def build_deck(tmp_path, monkeypatch, data=None, with_ablation=True):
    """按命令行方式生成答辩 PPT 并重新打开；截图目录不存在时使用占位框。"""
    argv = ["build_defense_deck", "--ui", str(tmp_path / "ui"), "--output", str(tmp_path / "deck.pptx")]
    if data is not None:
        (tmp_path / "experiment.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        argv += ["--experiment", str(tmp_path / "experiment.json")]
    if with_ablation:
        (tmp_path / "ablation.json").write_text(json.dumps(ablation()), encoding="utf-8")
        argv += ["--ablation", str(tmp_path / "ablation.json")]
    monkeypatch.setattr(sys, "argv", argv)
    build_defense_deck.main()
    return Presentation(tmp_path / "deck.pptx")


def charts(slide):
    """一页中的原生图表。"""
    return [shape.chart for shape in slide.shapes if shape.has_chart]


def slide_text(slide):
    """一页中全部文字。"""
    return "".join(shape.text_frame.text for shape in slide.shapes if shape.has_text_frame)


def test_defense_deck_result_slides_read_native_charts_from_exports(tmp_path, monkeypatch):
    deck = build_deck(tmp_path, monkeypatch, experiment())
    slides = list(deck.slides)
    assert len(slides) == 18
    retrieval = charts(slides[13])[0]
    assert [series.name for series in retrieval.plots[0].series] == [build_defense_deck.SHORT_LABELS[key] for key in GROUPS]
    assert [tuple(series.values) for series in retrieval.plots[0].series] == [(0.75, 0.5), (0.75, pytest.approx(0.6)), (0.75, pytest.approx(0.7))]
    quality = charts(slides[14])[0]
    direct = quality.plots[0].series[-1]
    assert direct.name == "直接问答基线" and tuple(direct.values) == (0.4, None, 0.0)
    assert "评分来源：测试评分" in slide_text(slides[14])
    assert len(charts(slides[15])) == 2
    assert slides[2].notes_slide.notes_text_frame.text


def test_defense_deck_shows_placeholders_without_exports(tmp_path, monkeypatch):
    deck = build_deck(tmp_path, monkeypatch, with_ablation=False)
    slides = list(deck.slides)
    assert not any(charts(slide) for slide in slides)
    assert "待正式实验完成后自动生成" in slide_text(slides[13])
    assert "截图待采集" in slide_text(slides[11])
    unscored = build_deck(tmp_path, monkeypatch, experiment(scored=False), with_ablation=False)
    assert not charts(list(unscored.slides)[14]) and charts(list(unscored.slides)[13])


def test_experiment_summary_copies_metrics_and_hashes_inputs(tmp_path):
    data = experiment()
    data["groups"][0]["rows"][0]["sample"] = dict(id="t1", category="术语查询", answerable=True)
    data["groups"][0]["rows"][1].update(sample=dict(id="t2", category="资料外问题", answerable=False), refused=True, refusal_reason="guard")
    data["groups"][0]["rows"][2].update(sample=dict(id="t3", category="概念解释", answerable=True), refused=True, refusal_reason="insufficient")
    source, extra = tmp_path / "experiment.json", tmp_path / "ablation.json"
    source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    extra.write_text(json.dumps(ablation()), encoding="utf-8")
    summary = experiment_summary.summarize(data, source, ablation(), extra)
    assert [item["kind"] for item in summary["inputs"]] == ["experiment", "ablation"]
    assert all(len(item["sha256"]) == 64 for item in summary["inputs"])
    assert [group["mrr"] for group in summary["retrieval"]] == [group["mrr"] for group in data["groups"]]
    assert summary["answers"]["direct_baseline"]["correctness_rate"] == 0.4
    assert summary["dataset"]["categories"] == {"术语查询": 1, "资料外问题": 1, "概念解释": 1}
    assert summary["answers"]["groups"][0]["refusals"] == {"answerable": {"insufficient": 1}, "outside": {"guard": 1}}
    assert summary["scoring"]["provenance"] == "测试评分"
    assert [result["chunk_size"] for result in summary["ablation"]["results"]] == [300, 600]
    record = dict(scorer="测试评分", procedure="重叠题双评", agreement=dict(correctness=dict(pairs=2, cohen_kappa=1.0)),
                  pairs=[dict(field="correctness", primary=2, second=2), dict(field="correctness", primary=1, second=1)])
    agreed = tmp_path / "agreement.json"
    agreed.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    summary = experiment_summary.summarize(data, source, agreement=record, agreement_path=agreed)
    assert [item["kind"] for item in summary["inputs"]] == ["experiment", "scoring_agreement"]
    assert summary["scoring_agreement"] == dict(scorer="测试评分", procedure="重叠题双评", metrics=record["agreement"], pairs=2)


def test_dataset_check_flags_missing_quotes_and_chunk_boundary_splits():
    body1, body2 = "甲" * 580 + "拥塞窗口", "限制发送方速率" + "乙" * 50
    blocks = [Block("1.1 拥塞控制", heading=True), Block(body1), Block(body2)]
    page = Page(number=1, text=chr(10).join(block.text for block in blocks), heading="1.1 拥塞控制", blocks=blocks)

    def item(sample_id, quote):
        return Sample(id=sample_id, question=f"问题 {sample_id}", split="test", category="术语查询", answerable=True, reference_answer="答",
                      references=[Reference(document_name="网络.pdf", page=1, quote=quote)])

    dataset = Dataset(name="合成", provenance="测试", samples=[item("ok", "甲甲甲拥塞窗口"), item("missing", "慢启动门限"), item("split", "拥塞窗口限制发送方速率")])
    errors, notes, stats = dataset_tools.check(dataset, {"网络.pdf": [page]})
    assert any(error.startswith("missing") and "找不到" in error for error in errors)
    assert any(error.startswith("split") and "structure" in error for error in errors)
    assert not any(error.startswith("split") and "fixed" in error for error in errors)
    assert not any(error.startswith("ok") for error in errors) and not notes
    assert stats["split_quotes"] == {"structure": 1} and stats["splits"] == {"test": 3}
