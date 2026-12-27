"""汇总正式实验摘要：只从系统导出的实验 JSON、分块消融 JSON 与图表清单复制数字，写入 reports/正式实验摘要.json。

摘要中的每个指标都能在输入文件中找到原值；输入文件自身的 SHA256 一并记录，便于复核摘要没有被改写。
运行环境（操作系统、处理器、显卡、Ollama 版本与模型摘要）在运行时实测，取不到的项记为 null。

用法：
    python -m scripts.experiment_summary --experiment reports/raw/<实验ID>.json --ablation reports/raw/chunk_ablation_<时间>.json
"""
import argparse
import hashlib
import json
import platform
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
RETRIEVAL_FIELDS = ("answerable_count", "hit_at_5", "mrr", "mean_retrieval_ms")
ANSWER_FIELDS = ("scored_count", "correctness_rate", "correctness_full_rate", "citation_scored", "citation_support_rate", "citation_full_rate",
                 "outside_refusal_rate", "answerable_refusal_rate", "mean_generation_ms", "mean_tokens",
                 "joint_full_count", "partial_count", "pending_count")


def sha256(path):
    """文件内容摘要。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relative(path):
    """仓库内文件记相对路径，避免摘要里出现本机绝对路径。"""
    path = path.resolve()
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name


def command(arguments):
    """执行只读查询命令，失败时返回 None。"""
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def environment(ollama_url):
    """实测运行环境；任何一项取不到都记为 null，不做推测。"""
    cpu = command(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"]) if platform.system() == "Windows" else None
    memory = command(["powershell", "-NoProfile", "-Command", "[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)"]) if platform.system() == "Windows" else None
    gpu = command(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"])
    info = dict(os=platform.platform(), python=platform.python_version(), cpu=cpu or platform.processor() or None,
                memory_gb=float(memory) if memory else None, gpu=gpu, ollama_version=None, models=[])
    try:
        with httpx.Client(base_url=ollama_url, timeout=10, trust_env=False) as client:
            info["ollama_version"] = client.get("/api/version").json().get("version")
            info["models"] = [dict(name=model["name"], digest=model["digest"], parameter_size=model["details"].get("parameter_size"),
                                   quantization=model["details"].get("quantization_level")) for model in client.get("/api/tags").json().get("models", [])]
    except httpx.HTTPError:
        pass
    return info


def pick(source, fields):
    """按字段名原样复制指标。"""
    return {field: source.get(field) for field in fields}


def refusals(group):
    """逐题计数各组拒答来源：guard（依据充分性门槛未通过）、insufficient（模型判定证据不足）、unverified（引用无法核验），
    区分可回答题与资料外问题；旧导出没有来源字段时记为 unknown。"""
    counts = {}
    for row in group.get("rows", []):
        if row.get("refused"):
            kind = "answerable" if (row.get("sample") or {}).get("answerable") else "outside"
            counts.setdefault(kind, Counter())[row.get("refusal_reason") or "unknown"] += 1
    return {kind: dict(sorted(counter.items())) for kind, counter in sorted(counts.items())}


def summarize(experiment, experiment_path, ablation=None, ablation_path=None, manifest=None, manifest_path=None, env=None, agreement=None, agreement_path=None):
    """组装摘要字典；数字全部来自输入，不做任何重算以外的加工。"""
    rows = experiment["groups"][0].get("rows", []) if experiment.get("groups") else []
    samples = [row["sample"] for row in rows if row.get("sample")]
    inputs = [dict(kind="experiment", path=relative(experiment_path), sha256=sha256(experiment_path))]
    if ablation_path:
        inputs.append(dict(kind="ablation", path=relative(ablation_path), sha256=sha256(ablation_path)))
    if manifest_path:
        inputs.append(dict(kind="charts_manifest", path=relative(manifest_path), sha256=sha256(manifest_path)))
    if agreement_path:
        inputs.append(dict(kind="scoring_agreement", path=relative(agreement_path), sha256=sha256(agreement_path)))
    direct = experiment.get("direct_summary")
    summary = dict(
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        generator="scripts/experiment_summary.py（数字均从输入文件复制）",
        inputs=inputs,
        dataset=dict(name=experiment.get("dataset"), provenance=experiment.get("provenance"), sha256=experiment.get("dataset_sha256"),
                     split=experiment.get("split"), count=experiment.get("count"), answerable=sum(1 for sample in samples if sample.get("answerable")),
                     outside=sum(1 for sample in samples if not sample.get("answerable")), categories=dict(Counter(sample.get("category") for sample in samples))),
        corpus=[dict(document_id=item[0], document=item[1], version=item[2], sha256=item[3]) for item in experiment.get("corpus", [])],
        config=experiment.get("config"),
        timing_definition=experiment.get("timing"),
        environment=env,
        retrieval=[dict(key=group["key"], label=group.get("label"), **pick(group, RETRIEVAL_FIELDS)) for group in experiment.get("groups", [])],
        answers=dict(generation_enabled=experiment.get("generation_enabled"),
                     groups=[dict(key=group["key"], label=group.get("label"), **pick(group, ANSWER_FIELDS), refusals=refusals(group)) for group in experiment.get("groups", [])],
                     direct_baseline=dict(label=direct.get("label"), **pick(direct, ANSWER_FIELDS + ("outside_judged",))) if direct else None),
        categories=[{key: value for key, value in row.items() if key != "label"} for row in experiment.get("categories", [])],
        scoring=experiment.get("scoring"),
    )
    if ablation:
        summary["ablation"] = dict(split=ablation.get("split"), dataset_sha256=ablation.get("dataset_sha256"), config=ablation.get("config"),
                                   definitions=ablation.get("definitions"), elapsed_s=ablation.get("elapsed_s"),
                                   results=[dict(chunk_size=result["chunk_size"], overlap=result.get("overlap"), chunks=result.get("chunks"),
                                                 groups=[{key: group.get(key) for key in ("key", "label", "answerable_count", "hit_at_5", "mrr", "mean_context_chars", "redundancy_rate")}
                                                         for group in result["groups"]]) for result in ablation["results"]])
    if manifest:
        summary["charts"] = manifest.get("charts")
    if agreement:
        # 双评一致性：同一批回答由两个独立评分者各评一次；只复制记录中的统计量与流程说明。
        summary["scoring_agreement"] = dict(scorer=agreement.get("scorer"), procedure=agreement.get("procedure"),
                                            metrics=agreement.get("agreement"), pairs=len(agreement.get("pairs", [])))
    return summary


def main():
    """读取导出文件并写出摘要。"""
    parser = argparse.ArgumentParser(description="从实验导出文件汇总正式实验摘要")
    parser.add_argument("--experiment", type=Path, required=True, help="系统导出的完整实验 JSON（含逐题 rows）")
    parser.add_argument("--ablation", type=Path, help="scripts.chunk_ablation 输出的消融 JSON")
    parser.add_argument("--manifest", type=Path, default=ROOT / "reports" / "charts" / "charts_manifest.json", help="图表清单（存在时记录）")
    parser.add_argument("--agreement", type=Path, help="评分一致性记录 JSON（含 scorer、procedure、agreement 与 pairs）")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "正式实验摘要.json")
    args = parser.parse_args()
    experiment = json.loads(args.experiment.read_text(encoding="utf-8"))
    ablation = json.loads(args.ablation.read_text(encoding="utf-8")) if args.ablation else None
    manifest_path = args.manifest if args.manifest and args.manifest.exists() else None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path else None
    agreement = json.loads(args.agreement.read_text(encoding="utf-8")) if args.agreement else None
    summary = summarize(experiment, args.experiment, ablation, args.ablation, manifest, manifest_path, environment(args.ollama_url), agreement, args.agreement)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写出 {relative(args.output)}（输入 {len(summary['inputs'])} 个文件）")


if __name__ == "__main__":
    main()
