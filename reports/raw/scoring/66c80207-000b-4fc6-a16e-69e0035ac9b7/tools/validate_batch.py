"""Check one blind-scoring result file against its batch: same ids, required fields present, values in range.

Usage: python validate_batch.py <batch.md> <result.json>
"""
import json
import re
import sys

batch, result = sys.argv[1], sys.argv[2]
text = open(batch, encoding="utf-8").read()
needs = {}
for match in re.finditer(r"^### (Q\d+-\d+)\s*需要评：(.+)$", text, re.M):
    spec = match.group(2)
    needs[match.group(1)] = [field for field, word in (("correctness", "正确性"), ("citation_support", "引用支持"), ("direct_refused", "是否拒答")) if word in spec]
data = json.load(open(result, encoding="utf-8"))
errors = []
missing, extra = sorted(set(needs) - set(data)), sorted(set(data) - set(needs))
if missing:
    errors.append(f"缺少 {len(missing)} 条：{missing[:15]}")
if extra:
    errors.append(f"多出 {len(extra)} 条：{extra[:15]}")
for item, fields in needs.items():
    score = data.get(item)
    if score is None:
        continue
    if not isinstance(score, dict):
        errors.append(f"{item} 的结果不是对象")
        continue
    for field in fields:
        allowed = (0, 1) if field == "direct_refused" else (0, 1, 2)
        if score.get(field) not in allowed:
            errors.append(f"{item} 的 {field} 取值 {score.get(field)!r} 不合法（允许 {allowed}）")
print("OK" if not errors else "\n".join(errors[:60]))
print(f"批次待评 {len(needs)} 条，结果 {len(data)} 条")
