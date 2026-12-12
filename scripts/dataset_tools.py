"""正式数据集标注辅助：用系统同一套解析器导出语料逐页文本，并按系统匹配规则离线校验数据集。

- dump：解析语料目录下的资料，按页写出文本（含章节标题、OCR 标记）供标注时查阅，同时缓存解析结果；
- check：校验数据集结构、原文短语是否出现在标注页、短语长度，以及短语在两种分块下是否完整落在某个片段内
  （被分块切断的短语在该策略下必然判为未命中，属于度量假象，需要人工处理并在数据集来源说明中登记），
  最后给出划分与题型分布。

校验通过只说明标注能按系统定义被匹配，不说明问题与参考答案本身正确；标注内容仍需人工复核。

用法：
    python -m scripts.dataset_tools dump --corpus samples/real_corpus --out reports/raw/corpus_pages
    python -m scripts.dataset_tools check --dataset samples/real_dataset.json --pages reports/raw/corpus_pages
"""
import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from backend.config import ROOT, settings
from backend.parsing import SUPPORTED, Block, Page, chunk_pages, parse_document
from backend.schemas import Dataset

CACHE = "pages.json"
STRATEGIES = ("fixed", "structure")
CATEGORY_ORDER = ["术语查询", "概念解释", "知识比较", "综合分析", "资料外问题"]


def compact(text):
    """与系统一致：比较前去掉全部空白。"""
    return "".join(text.split())


def dump(corpus, out):
    """解析语料并写出逐页文本与解析缓存。"""
    out.mkdir(parents=True, exist_ok=True)
    cache = {}
    files = sorted(path for path in corpus.iterdir() if path.suffix.lower() in SUPPORTED)
    if not files:
        raise SystemExit(f"{corpus} 中没有可解析的资料")
    for path in files:
        parsed = parse_document(path)
        cache[path.name] = dict(warnings=parsed.warnings, pages=[asdict(page) for page in parsed.pages])
        lines = []
        for page in parsed.pages:
            tags = ([f"标题：{page.heading}"] if page.heading else []) + (["OCR"] if page.ocr else [])
            lines += [f"===== 第 {page.number} 页 {' · '.join(tags)} =====", page.text]
        (out / f"{path.name}.txt").write_text("\n".join(lines), encoding="utf-8")
        print(f"{path.name}：{len(parsed.pages)} 页，告警 {len(parsed.warnings)} 条")
        for warning in parsed.warnings:
            print(f"  · {warning}")
    (out / CACHE).write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


def load_pages(out):
    """读取 dump 缓存并还原为解析器的 Page 对象。"""
    cache = json.loads((out / CACHE).read_text(encoding="utf-8"))
    return {name: [Page(number=page["number"], text=page["text"], heading=page["heading"], ocr=page["ocr"], blocks=[Block(**block) for block in page["blocks"]])
                   for page in item["pages"]] for name, item in cache.items()}


def check(dataset, documents, min_quote=6, max_quote=25):
    """返回（错误，提示，统计）；错误表示系统运行实验时会拒绝该数据集或标注必然失配。"""
    chunks = {(name, strategy): chunk_pages(pages, strategy, settings.chunk_size, settings.chunk_overlap) for name, pages in documents.items() for strategy in STRATEGIES}
    errors, notes, split = [], [], Counter()
    for sample in dataset.samples:
        for reference in sample.references:
            if reference.document_name not in documents:
                errors.append(f"{sample.id}：语料中没有文件 {reference.document_name}")
                continue
            pages = {page.number: page.text for page in documents[reference.document_name]}
            quote = compact(reference.quote)
            if quote not in compact(pages.get(reference.page, "")):
                errors.append(f"{sample.id}：第 {reference.page} 页找不到原文短语“{reference.quote}”")
                continue
            if not min_quote <= len(quote) <= max_quote:
                notes.append(f"{sample.id}：原文短语 {len(quote)} 字，建议 {min_quote}–{max_quote} 字")
            for strategy in STRATEGIES:
                if not any(chunk["page_start"] <= reference.page <= chunk["page_end"] and quote in compact(chunk["text"]) for chunk in chunks[(reference.document_name, strategy)]):
                    split[strategy] += 1
                    errors.append(f"{sample.id}：原文短语“{reference.quote}”在 {strategy} 分块下被切断，该策略必然判为未命中")
    duplicates = [question for question, count in Counter(sample.question.strip() for sample in dataset.samples).items() if count > 1]
    errors += [f"重复的问题：{question}" for question in duplicates]
    stats = dict(total=len(dataset.samples), splits=dict(Counter(sample.split for sample in dataset.samples)),
                 categories={split_name: dict(Counter(sample.category for sample in dataset.samples if sample.split == split_name)) for split_name in ("dev", "test")},
                 answerable=sum(sample.answerable for sample in dataset.samples), split_quotes=dict(split))
    return errors, notes, stats


def report(stats):
    """打印分布，并与 PRD 建议的比例对照（只提示，不改数据）。"""
    print(f"共 {stats['total']} 题：开发集 {stats['splits'].get('dev', 0)}，测试集 {stats['splits'].get('test', 0)}；可回答 {stats['answerable']}，资料外 {stats['total'] - stats['answerable']}")
    targets = {"术语查询": 0.25, "概念解释": 0.25, "知识比较": 0.20, "综合分析": 0.15, "资料外问题": 0.15}
    for split_name, counts in stats["categories"].items():
        total = sum(counts.values()) or 1
        parts = [f"{name} {counts.get(name, 0)}（{counts.get(name, 0) / total:.0%}，建议 {targets[name]:.0%}）" for name in CATEGORY_ORDER]
        extra = sorted(set(counts) - set(CATEGORY_ORDER))
        print(f"  {split_name}：" + "；".join(parts) + (f"；其他 {extra}" if extra else ""))


def main():
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="正式数据集标注辅助")
    commands = parser.add_subparsers(dest="command", required=True)
    dump_parser = commands.add_parser("dump", help="解析语料并导出逐页文本")
    dump_parser.add_argument("--corpus", type=Path, default=ROOT / "samples" / "real_corpus")
    dump_parser.add_argument("--out", type=Path, default=ROOT / "reports" / "raw" / "corpus_pages")
    check_parser = commands.add_parser("check", help="按系统匹配规则离线校验数据集")
    check_parser.add_argument("--dataset", type=Path, default=ROOT / "samples" / "real_dataset.json")
    check_parser.add_argument("--pages", type=Path, default=ROOT / "reports" / "raw" / "corpus_pages")
    args = parser.parse_args()
    if args.command == "dump":
        dump(args.corpus, args.out)
        return
    dataset = Dataset.model_validate_json(args.dataset.read_text(encoding="utf-8"))
    errors, notes, stats = check(dataset, load_pages(args.pages))
    report(stats)
    for note in notes:
        print(f"提示 {note}")
    for error in errors:
        print(f"错误 {error}")
    print("校验通过" if not errors else f"共 {len(errors)} 处错误")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
