"""读取 reports/raw 下的真实实验产物，生成 5 张 300 DPI 论文 / 答辩图表到 reports/charts。

图表只读取系统导出的实验 JSON 与消融 JSON 中的实测数值，不做任何补值：
缺少评分时第 3 张图会跳过并说明原因；每张图底部标注数据来源，另写 charts_manifest.json 记录输入文件 SHA256。

用法：
    uv run python -m scripts.generate_charts --experiment reports/raw/<实验ID>.json --ablation reports/raw/chunk_ablation_<时间>.json
"""
import argparse
import hashlib
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DPI = 300
# 与前端图表一致、已通过色觉缺陷校验的组别配色；颜色跟随组别，不随排名变化。
GROUP_COLORS = {
    "fixed_vector": "#3a78c2",
    "structure_vector": "#e0782f",
    "structure_bm25": "#1f9a7a",
    "structure_hybrid": "#c99a1a",
    "structure_hybrid_rerank": "#8b5fd0",
    "direct_baseline": "#d0577f",
}
SHORT_LABELS = {
    "fixed_vector": "固定分块+向量",
    "structure_vector": "结构分块+向量",
    "structure_bm25": "结构分块+BM25",
    "structure_hybrid": "结构分块+融合",
    "structure_hybrid_rerank": "融合+重排序",
    "direct_baseline": "直接问答基线",
}
# 检索阶段配色（与组别配色区分开的一组低饱和色）。
STAGE_COLORS = {"embed_ms": "#5b7f95", "bm25_ms": "#8fb08a", "vector_ms": "#c9a46b", "fusion_ms": "#b07a8c", "rerank_ms": "#7c6aa8"}
STAGE_LABELS = {"embed_ms": "查询嵌入", "bm25_ms": "分词与 BM25", "vector_ms": "向量查询", "fusion_ms": "排序与 RRF 融合", "rerank_ms": "交叉编码重排"}
INK, MUTED, GRID, BASELINE = "#263b34", "#7d8a83", "#e8ece6", "#c7cfc3"
CATEGORY_ORDER = ["术语查询", "概念解释", "知识比较", "综合分析", "资料外问题"]


def setup_style():
    """中文字体、细网格与克制的坐标轴。"""
    plt.rcParams.update({
        "font.sans-serif": ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC", "Arial Unicode MS"],
        "axes.unicode_minus": False, "font.size": 9, "axes.titlesize": 11, "axes.titleweight": "bold", "axes.labelsize": 9,
        "axes.edgecolor": BASELINE, "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": MUTED, "text.color": INK,
        "axes.spines.top": False, "axes.spines.right": False, "legend.frameon": False, "legend.fontsize": 8.5,
        "savefig.dpi": DPI, "figure.dpi": 100,
    })


def sha256(path):
    """输入文件的 SHA256，写入图表清单。"""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def grid(axis, percent=False):
    """只保留横向发丝网格；百分比坐标显示为 0–100%。"""
    axis.grid(axis="y", color=GRID, linewidth=0.8)
    axis.set_axisbelow(True)
    if percent:
        axis.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value * 100:.0f}%"))


def header(figure, title, handles=(), labels=(), ncol=None):
    """标题与图例做成一个整体放在绘图区上方：粗体标题在上、图例条目紧贴其下。
    整块由 constrained 布局统一留白，不会与绘图区或彼此重叠；单序列图没有图例，只放标题。"""
    if not handles:
        figure.suptitle(title, x=0.01, ha="left", fontsize=11, fontweight="bold")
        return
    figure.legend(handles, labels, ncol=ncol or len(labels), loc="outside upper left", title=title, alignment="left",
                  title_fontproperties={"size": 11, "weight": "bold"}, handlelength=1.6, columnspacing=1.4, borderaxespad=0.3)


def source_note(figure, text):
    """布局完成后测量全部元素的外接框，把数据来源注记放在最下方，保证不压住图例与坐标轴标签。"""
    figure.canvas.draw()
    box = figure.get_tightbbox(figure.canvas.get_renderer())
    figure.text(box.x0 / figure.get_figwidth(), (box.y0 - 0.08) / figure.get_figheight(), text,
                fontsize=6.5, color=MUTED, ha="left", va="top", linespacing=1.6)


def save(figure, path):
    """以 300 DPI 白底导出。"""
    figure.savefig(path, dpi=DPI, facecolor="white", bbox_inches="tight", pad_inches=0.12)
    plt.close(figure)
    print(f"已生成 {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")


def decimal(value):
    """0–1 指标保留两位小数。"""
    return f"{value:.2f}"


def percent(value):
    """比率显示为百分数。"""
    return f"{value * 100:.0f}%"


def grouped_bars(axis, categories, series, value, fmt=decimal, ymax=1.0):
    """分组柱：类别沿横轴、序列并列；None 不画柱并标“–”，数值为 0 时标出“0”。
    每个类别只标注最高值（并列最高的相邻柱共用一个居中标签），避免满屏数字；完整数值见论文表格与前端悬停。"""
    count = len(series)
    width = min(0.72 / max(count, 1), 0.14)
    placed = [[None] * count for _ in categories]
    for index, (key, label) in enumerate(series):
        offsets = [position + (index - (count - 1) / 2) * (width + 0.012) for position in range(len(categories))]
        values = [value(category, key) for category in categories]
        axis.bar(offsets, [0 if item is None else item for item in values], width=width, color=GROUP_COLORS.get(key, MUTED),
                 label=label, zorder=3, linewidth=0)
        for position, (offset, item) in enumerate(zip(offsets, values)):
            placed[position][index] = (offset, item)
            if item is None:
                axis.text(offset, 0.01 * ymax, "–", ha="center", va="bottom", fontsize=7, color=MUTED)
            elif item == 0:
                # 真实的 0（如直接问答基线的资料外拒答率）没有柱高，标出数值以免被误读为缺失。
                axis.text(offset, 0.01 * ymax, fmt(0), ha="center", va="bottom", fontsize=7, color=INK)
    for row in placed:
        known = [item for _, item in row if item is not None]
        if not known:
            continue
        best = max(known)
        first = next(index for index, (_, item) in enumerate(row) if item is not None and abs(item - best) < 1e-9)
        last = first
        while last + 1 < count and row[last + 1][1] is not None and abs(row[last + 1][1] - best) < 1e-9:
            last += 1
        axis.text((row[first][0] + row[last][0]) / 2, best + 0.02 * ymax, fmt(best), ha="center", va="bottom", fontsize=7, color=INK, zorder=4)
    axis.set_xticks(range(len(categories)))
    axis.set_ylim(0, ymax * 1.12)


# -------------------- 五张图 -------------------- #
def fig1_retrieval(experiment, out, note):
    """各组 Hit@5 与 MRR。"""
    groups = experiment["groups"]
    figure, axis = plt.subplots(figsize=(7.2, 3.8), layout="constrained")
    metrics = [("hit_at_5", "Hit@5"), ("mrr", "MRR")]
    by_key = {group["key"]: group for group in groups}
    grouped_bars(axis, [name for name, _ in metrics], [(group["key"], SHORT_LABELS.get(group["key"], group["label"])) for group in groups],
                 lambda metric, key: by_key[key].get(metric))
    axis.set_xticklabels([label for _, label in metrics])
    grid(axis)
    axis.set_ylabel("指标值（0–1）")
    header(figure, f"检索方案对比（{experiment.get('split', 'test')} 集，可回答 {groups[0]['answerable_count']} 题）", *axis.get_legend_handles_labels())
    source_note(figure, note)
    save(figure, out / "fig1_retrieval_comparison.png")


def fig2_categories(experiment, out, note):
    """分题型 Hit@5 与 MRR（资料外问题不计检索命中，不在此图）。"""
    rows = [row for row in experiment["categories"] if row["group"] != "direct_baseline" and row.get("answerable_count")]
    categories = [name for name in CATEGORY_ORDER if any(row["category"] == name for row in rows)] + sorted({row["category"] for row in rows} - set(CATEGORY_ORDER))
    keys = [group["key"] for group in experiment["groups"]]
    lookup = {(row["category"], row["group"]): row for row in rows}
    counts = {name: max(row["answerable_count"] for row in rows if row["category"] == name) for name in categories}
    figure, axes = plt.subplots(2, 1, figsize=(7.6, 5.6), sharex=True, layout="constrained")
    for axis, (metric, label) in zip(axes, [("hit_at_5", "Hit@5"), ("mrr", "MRR")]):
        grouped_bars(axis, categories, [(key, SHORT_LABELS.get(key, key)) for key in keys], lambda category, key: lookup.get((category, key), {}).get(metric))
        grid(axis)
        axis.set_ylabel(label)
    axes[1].set_xticklabels([f"{name}\n（{counts[name]} 题）" for name in categories])
    header(figure, f"不同题型上的检索表现（{experiment.get('split', 'test')} 集可回答题）", *axes[0].get_legend_handles_labels())
    source_note(figure, note)
    save(figure, out / "fig2_category_breakdown.png")


def fig3_rag_vs_direct(experiment, out, note):
    """RAG 各组与直接问答基线：回答正确率、引用支持率、资料外拒答率（均来自评分与实测）。"""
    scoring = experiment.get("scoring") or {}
    direct = experiment.get("direct_summary")
    if not experiment.get("generation_enabled") or not direct:
        print("跳过 fig3：该实验未运行回答生成或缺少直接问答基线")
        return False
    if not scoring.get("scored"):
        print("跳过 fig3：尚无回答评分，不能绘制正确率与引用支持率")
        return False
    series = [(group["key"], SHORT_LABELS.get(group["key"], group["label"])) for group in experiment["groups"]] + [("direct_baseline", SHORT_LABELS["direct_baseline"])]
    by_key = {group["key"]: group for group in experiment["groups"]} | {"direct_baseline": direct}
    metrics = [("correctness_rate", "回答正确率\n（均分/2）"), ("correctness_full_rate", "完全正确率\n（2 分占比）"), ("citation_support_rate", "引用支持率\n（均分/2）"), ("outside_refusal_rate", "资料外拒答率")]
    figure, axis = plt.subplots(figsize=(8.2, 4.0), layout="constrained")
    grouped_bars(axis, [name for name, _ in metrics], series,
                 lambda metric, key: None if (key == "direct_baseline" and metric == "citation_support_rate") else by_key[key].get(metric), fmt=percent)
    axis.set_xticklabels([label for _, label in metrics])
    grid(axis, percent=True)
    handles, labels = axis.get_legend_handles_labels()
    header(figure, f"RAG 与直接问答基线的回答质量（已评分 {scoring.get('scored')} / {scoring.get('gradable')} 条）", handles, labels, ncol=3 if len(labels) > 5 else None)
    scorers = scoring.get("provenance") or "未署名"
    source_note(figure, f"{note}\n评分来源：{scorers}；直接问答基线不检索资料、不给引用，引用支持率不适用（–）")
    save(figure, out / "fig3_rag_vs_direct.png")
    return True


def fig4_latency(experiment, out, note):
    """左：各组检索分阶段平均耗时（堆叠条，条尾标注合计）；右：回答生成耗时分布（箱线图）。"""
    groups = experiment["groups"]
    stage_means = {}
    for group in groups:
        rows = [row for row in group.get("rows", []) if row.get("timing")]
        if rows:
            stage_means[group["key"]] = {stage: statistics.mean(row["timing"].get(stage, 0) for row in rows) for stage in STAGE_LABELS}
    generation = {group["key"]: [row["generation_ms"] / 1000 for row in group.get("rows", []) if row.get("generated")] for group in groups}
    generation["direct_baseline"] = [row["generation_ms"] / 1000 for row in experiment.get("direct_baseline") or [] if row.get("generated")]
    generation = {key: values for key, values in generation.items() if values}
    panels = 2 if generation else 1
    figure, axes = plt.subplots(1, panels, figsize=(9.2 if panels == 2 else 6.6, 3.8), layout="constrained",
                                gridspec_kw={"width_ratios": [1.25, 1] if panels == 2 else [1]})
    axes = axes if panels == 2 else [axes]
    axis = axes[0]
    labels = [SHORT_LABELS.get(group["key"], group["label"]) for group in groups]
    if stage_means:
        totals = [0.0] * len(groups)
        for stage, stage_label in STAGE_LABELS.items():
            widths = [stage_means.get(group["key"], {}).get(stage, 0) for group in groups]
            if not any(widths):
                continue
            axis.barh(range(len(groups)), widths, left=totals, height=0.5, color=STAGE_COLORS[stage], label=stage_label, zorder=3, edgecolor="white", linewidth=0.8)
            totals = [a + b for a, b in zip(totals, widths)]
    else:
        # 旧实验没有分阶段计时，只画各组平均检索耗时。
        totals = [group.get("mean_retrieval_ms") or 0 for group in groups]
        axis.barh(range(len(groups)), totals, height=0.5, color=[GROUP_COLORS.get(group["key"], MUTED) for group in groups], zorder=3)
    # 条尾都标注合计耗时：极短的条（如 BM25 不到 1 毫秒）也能读出数值。
    for index, total in enumerate(totals):
        axis.text(total, index, f"  {total:.1f} ms" if total >= 0.05 else "  <0.1 ms", va="center", ha="left", fontsize=7, color=INK)
    axis.set_xlim(0, max(max(totals), 1) * 1.2)
    axis.set_yticks(range(len(groups)))
    axis.set_yticklabels(labels)
    axis.invert_yaxis()
    axis.grid(axis="x", color=GRID, linewidth=0.8)
    axis.set_axisbelow(True)
    axis.set_xlabel("平均检索耗时（毫秒）")
    retrieval_title = "检索耗时（分阶段平均）" if stage_means else "各组平均检索耗时"
    if panels == 2:
        axis.set_title(retrieval_title, loc="left", fontsize=10)
    if panels == 2:
        axis = axes[1]
        keys = list(generation)
        box = axis.boxplot([generation[key] for key in keys], patch_artist=True, widths=0.5, showfliers=True,
                           medianprops=dict(color=INK, linewidth=1.2), whiskerprops=dict(color=MUTED), capprops=dict(color=MUTED), flierprops=dict(marker="o", markersize=2.5, markerfacecolor=MUTED, markeredgecolor="none"))
        for patch, key in zip(box["boxes"], keys):
            patch.set(facecolor=GROUP_COLORS.get(key, MUTED), alpha=0.55, edgecolor=GROUP_COLORS.get(key, MUTED))
        axis.set_xticks(range(1, len(keys) + 1))
        axis.set_xticklabels([SHORT_LABELS.get(key, key) for key in keys], rotation=30, ha="right")
        axis.grid(axis="y", color=GRID, linewidth=0.8)
        axis.set_axisbelow(True)
        axis.set_ylabel("回答生成耗时（秒）")
        axis.set_title("回答生成耗时分布", loc="left", fontsize=10)
    handles, legend_labels = axes[0].get_legend_handles_labels()
    header(figure, "检索与回答生成耗时" if panels == 2 else retrieval_title, handles, legend_labels)
    source_note(figure, note)
    save(figure, out / "fig4_latency_breakdown.png")


def fig5_chunk_sensitivity(ablation, out, note):
    """分块长度对 Hit@5、MRR、上下文长度与冗余度的影响。
    chunk_size 只有少数几个取值，用分组柱（横轴为长度、颜色为组别）而非折线：数值接近的组不会互相遮挡。"""
    sizes = [result["chunk_size"] for result in ablation["results"]]
    keys = [group["key"] for group in ablation["results"][0]["groups"]]
    value = {(result["chunk_size"], group["key"]): group for result in ablation["results"] for group in result["groups"]}
    series = [(key, SHORT_LABELS.get(key, key)) for key in keys]
    figure, axes = plt.subplots(2, 2, figsize=(8.4, 6.2), layout="constrained")
    longest = max(group["mean_context_chars"] for group in value.values())
    panels = [("hit_at_5", "Hit@5", percent, 1.0), ("mrr", "MRR", decimal, 1.0),
              ("mean_context_chars", "Top-5 上下文字符数", lambda item: f"{item:.0f}", longest),
              ("redundancy_rate", "上下文冗余度（非相关字符占比）", percent, 1.0)]
    for axis, (metric, title, fmt, ymax) in zip(axes.flat, panels):
        grouped_bars(axis, sizes, series, lambda size, key: value[(size, key)][metric], fmt=fmt, ymax=ymax)
        axis.set_xticklabels([str(size) for size in sizes])
        axis.set_xlabel("chunk_size（字符）")
        axis.set_title(title, loc="left", fontsize=10)
        grid(axis, percent=fmt is percent)
    first = ablation["results"][0]
    header(figure, f"分块长度敏感性（重叠 {first['overlap']} 字符，{ablation['split']} 集 {first['groups'][0]['answerable_count']} 道可回答题）",
           *axes[0, 0].get_legend_handles_labels())
    source_note(figure, note)
    save(figure, out / "fig5_chunk_sensitivity.png")


def main():
    """读取实验产物并输出图表与清单。"""
    parser = argparse.ArgumentParser(description="生成论文 / 答辩图表（300 DPI）")
    parser.add_argument("--experiment", type=Path, required=True, help="系统导出的完整实验 JSON（含逐题 rows）")
    parser.add_argument("--ablation", type=Path, help="scripts.chunk_ablation 输出的消融 JSON")
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "charts")
    args = parser.parse_args()
    setup_style()
    args.output.mkdir(parents=True, exist_ok=True)
    experiment = json.loads(args.experiment.read_text(encoding="utf-8"))
    note = f"数据来源：{args.experiment.name}（数据集 SHA256 {experiment.get('dataset_sha256', '')[:12]}…）· {experiment.get('dataset', '')}"
    fig1_retrieval(experiment, args.output, note)
    fig2_categories(experiment, args.output, note)
    made_fig3 = fig3_rag_vs_direct(experiment, args.output, note)
    fig4_latency(experiment, args.output, note)
    manifest = dict(created_at=datetime.now(timezone.utc).isoformat(), dpi=DPI,
                    inputs=[dict(path=str(args.experiment), sha256=sha256(args.experiment), dataset=experiment.get("dataset"), dataset_sha256=experiment.get("dataset_sha256"),
                                 corpus=experiment.get("corpus"), split=experiment.get("split"), scoring=experiment.get("scoring"))],
                    charts=["fig1_retrieval_comparison.png", "fig2_category_breakdown.png"] + (["fig3_rag_vs_direct.png"] if made_fig3 else []) + ["fig4_latency_breakdown.png"])
    if args.ablation:
        ablation = json.loads(args.ablation.read_text(encoding="utf-8"))
        fig5_chunk_sensitivity(ablation, args.output, f"数据来源：{args.ablation.name}（数据集 SHA256 {ablation.get('dataset_sha256', '')[:12]}…）")
        manifest["inputs"].append(dict(path=str(args.ablation), sha256=sha256(args.ablation), dataset_sha256=ablation.get("dataset_sha256"), config=ablation.get("config")))
        manifest["charts"].append("fig5_chunk_sensitivity.png")
    (args.output / "charts_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"图表清单：{len(manifest['charts'])} 张")


if __name__ == "__main__":
    main()
