"""Build blind scoring batches from a full experiment export.

Usage: python prepare.py <export.json> <out_dir> [batches=8] [overlap=2]

- Answers of all groups for one question are shown together, shuffled, under opaque ids (Q012-3); the group is hidden.
- Refused answers to answerable questions get a rule score (correctness 0) and are not sent to the AI scorer.
- Refused answers to out-of-scope questions need no score (refusal is recorded automatically).
- Cited passages are reconstructed exactly as the model saw them (same context budget truncation as build_evidence).
- Consecutive batches share `overlap` questions so agreement between two AI scorers can be measured.
"""
import json
import random
import sys
from pathlib import Path

DIRECT = "direct_baseline"


def evidence(retrieved, budget):
    """Same truncation and numbering as backend.qa.build_evidence."""
    items, used = {}, 0
    for index, hit in enumerate(retrieved, 1):
        remaining = budget - used
        if remaining < 80:
            break
        text = hit["text"][:remaining]
        items[index] = dict(hit, text=text)
        used += len(text)
    return items


def main(export_path, out_dir, batches=8, overlap=2):
    export = json.loads(Path(export_path).read_text(encoding="utf-8"))
    budget = export["config"]["context_budget"]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = {}
    for group in export["groups"]:
        for row in group["rows"]:
            rows.setdefault(row["sample"]["id"], []).append((group["key"], row))
    for row in export.get("direct_baseline", []):
        rows.setdefault(row["sample"]["id"], []).append((DIRECT, row))
    rng = random.Random(20261209)
    mapping, rule_scores, blocks = {}, [], []
    for sample_id in sorted(rows):
        entries = rows[sample_id]
        sample = entries[0][1]["sample"]
        answerable = sample["answerable"]
        todo = []
        for key, row in entries:
            if key == DIRECT:
                todo.append((key, row, ["correctness"] if answerable else ["direct_refused"]))
            elif row["refused"]:
                if answerable:
                    rule_scores.append(dict(group=key, sample_id=sample_id, human_correctness_0_1_2=0, human_notes="规则判定：可回答问题被拒答，正确性记 0"))
            else:
                todo.append((key, row, ["correctness", "citation_support"] if answerable else ["citation_support"]))
        if not todo:
            continue
        rng.shuffle(todo)
        passages, lines = {}, []
        kind = "可回答" if answerable else "资料外"
        lines.append(f"## {sample_id}（{kind}｜{sample['category']}）")
        lines.append(f"问题：{sample['question']}")
        lines.append(f"参考答案：{sample['reference_answer']}")
        if sample["references"]:
            lines.append("标注证据：" + "；".join(f"[{ref['document_name']} 第{ref['page']}页]“{ref['quote']}”" for ref in sample["references"]))
        answer_lines = []
        for position, (key, row, needs) in enumerate(todo, 1):
            item_id = f"{sample_id}-{position}"
            mapping[item_id] = dict(group=key, sample_id=sample_id, needs=needs)
            answer_lines.append(f"### {item_id}　需要评：{'、'.join(dict(correctness='正确性(0/1/2)', citation_support='引用支持(0/1/2)', direct_refused='是否拒答(0/1)')[need] for need in needs)}")
            answer_lines.append(f"回答：{row['answer'].strip()}")
            if "citation_support" in needs:
                shown = evidence(row["retrieved"], budget)
                cited = []
                for number in row["citations"]:
                    hit = shown[number]
                    key_text = (hit["document_name"], hit["page_start"], hit["page_end"], hit["text"])
                    if key_text not in passages:
                        passages[key_text] = f"P{len(passages) + 1}"
                    cited.append(f"[{number}]→{passages[key_text]}")
                answer_lines.append("该回答的编号与片段对应：" + "，".join(cited))
        for (document, start, end, text), label in sorted(passages.items(), key=lambda item: int(item[1][1:])):
            pages = f"第{start}页" if start == end else f"第{start}–{end}页"
            lines.append(f"片段 {label}（{document} {pages}）：{text.strip()}")
        blocks.append((sample_id, "\n".join(lines + answer_lines)))
    size = -(-len(blocks) // batches)
    assignment = {}
    for index in range(batches):
        chosen = blocks[index * size:(index + 1) * size]
        if not chosen:
            continue
        extra = blocks[(index + 1) * size:(index + 1) * size + overlap] if index < batches - 1 else blocks[:overlap]
        assignment[f"batch_{index + 1:02d}"] = dict(chosen=[sample_id for sample_id, _ in chosen], extra=[sample_id for sample_id, _ in extra])
        text = "\n\n".join(block for _, block in chosen + extra)
        (out / f"batch_{index + 1:02d}.md").write_text(text + "\n", encoding="utf-8")
    (out / "mapping.json").write_text(json.dumps(dict(mapping=mapping, assignment=assignment, rule_scores=rule_scores,
                                                      export=str(export_path)), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"questions with items: {len(blocks)}, AI items: {len(mapping)}, rule scores: {len(rule_scores)}, batches: {len(assignment)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], *(int(value) for value in sys.argv[3:5]))
