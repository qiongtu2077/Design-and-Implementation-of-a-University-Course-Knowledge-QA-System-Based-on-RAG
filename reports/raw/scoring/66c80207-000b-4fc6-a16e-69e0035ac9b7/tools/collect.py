"""Collect blind AI scores into import CSVs and measure agreement on the overlap questions.

Usage: python collect.py <scoring_dir>
Reads mapping.json and results/batch_XX.json; writes import_ai.csv, import_rule.csv and agreement.json.
Primary score of a question = the batch where it was assigned as `chosen`; the overlap copy is used only for agreement.
"""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

FIELDS = dict(correctness="human_correctness_0_1_2", citation_support="human_citation_support_0_1_2", direct_refused="direct_refused_0_1")
COLUMNS = ["group", "sample_id", "human_correctness_0_1_2", "human_citation_support_0_1_2", "direct_refused_0_1", "human_notes"]


def kappa(pairs, categories):
    """Cohen's kappa (unweighted) and quadratic-weighted kappa for ordinal scores."""
    if not pairs:
        return None, None
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    left, right = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    expected = sum(left[c] * right[c] for c in categories) / (n * n)
    plain = None if expected == 1 else (observed - expected) / (1 - expected)
    span = max(categories) - min(categories) or 1
    weight = lambda a, b: ((a - b) / span) ** 2
    obs_w = sum(weight(a, b) for a, b in pairs) / n
    exp_w = sum(left[a] * right[b] * weight(a, b) for a in categories for b in categories) / (n * n)
    weighted = None if exp_w == 0 else 1 - obs_w / exp_w
    return plain, weighted


def main(folder):
    folder = Path(folder)
    meta = json.loads((folder / "mapping.json").read_text(encoding="utf-8"))
    mapping, assignment = meta["mapping"], meta["assignment"]
    primary = {sample: batch for batch, parts in assignment.items() for sample in parts["chosen"]}
    results = {batch: json.loads((folder / "results" / f"{batch}.json").read_text(encoding="utf-8")) for batch in assignment}
    rows, pairs, missing, invalid = [], {name: [] for name in FIELDS}, [], []
    for item_id, info in mapping.items():
        batch = primary[info["sample_id"]]
        score = results[batch].get(item_id)
        if score is None:
            missing.append((batch, item_id))
            continue
        row = dict(group=info["group"], sample_id=info["sample_id"], human_notes=(score.get("note") or "").strip())
        for need in info["needs"]:
            value = score.get(need)
            allowed = (0, 1) if need == "direct_refused" else (0, 1, 2)
            if value not in allowed:
                invalid.append((batch, item_id, need, value))
                continue
            row[FIELDS[need]] = value
        rows.append(row)
        for other, parts in assignment.items():
            if other != batch and info["sample_id"] in parts["extra"]:
                second = results[other].get(item_id)
                if second:
                    for need in info["needs"]:
                        if score.get(need) is not None and second.get(need) is not None:
                            pairs[need].append((score[need], second[need]))
    extras = [(batch, key) for batch, scores in results.items() for key in scores if key not in mapping]
    if missing or invalid or extras:
        raise SystemExit(f"missing={missing[:10]} invalid={invalid[:10]} unknown={extras[:10]}")
    with (folder / "import_ai.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    with (folder / "import_rule.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, COLUMNS)
        writer.writeheader()
        writer.writerows(meta["rule_scores"])
    agreement = {}
    for need, values in pairs.items():
        categories = (0, 1) if need == "direct_refused" else (0, 1, 2)
        plain, weighted = kappa(values, categories)
        agreement[need] = dict(pairs=len(values), exact_agreement=round(sum(a == b for a, b in values) / len(values), 4) if values else None,
                               cohen_kappa=None if plain is None else round(plain, 4), quadratic_weighted_kappa=None if weighted is None else round(weighted, 4))
    (folder / "agreement.json").write_text(json.dumps(agreement, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"AI rows {len(rows)}, rule rows {len(meta['rule_scores'])}")
    print(json.dumps(agreement, ensure_ascii=False))
    for name, column in FIELDS.items():
        print(name, Counter(row.get(column) for row in rows if column in row))


if __name__ == "__main__":
    main(sys.argv[1])
