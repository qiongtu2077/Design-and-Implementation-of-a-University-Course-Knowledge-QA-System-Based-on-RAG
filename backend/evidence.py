"""提问拆分、互补证据选择和可定位的正文打包，输入不含试题标注。"""
import re
import jieba
from .config import settings
from .study import STAGES

# -------------------- 问句拆分 -------------------- #
QUESTION = re.compile(r"[?？;；]+|[，,](?=(?:各自|分别|以及|其余|哪些))")
OBJECTS = re.compile(r"^([^，。？?；、]{1,25}?)(?:和|与|及|、)([^，。？?；、]{1,25}?)(?=在|各自|各有|分别|都|的区别|有何|有什么|之间|相比|有哪些|从)")
DIMENSION = re.compile(r"(?:在|从)([^。？?；，]{1,52}?)(?:这几个方面|这几方面|两方面|三个方面|方面|上有|上各|有何|有什么)")
ALIASES = (("寻址", "地址"), ("故障", "出故障", "崩溃"), ("状态", "状态信息"), ("位数", "多少位", "比特", "bit"),
           ("范围", "取值区间"), ("速率", "速度"), ("用途", "作用", "怎么用"), ("重传", "重发"))
FILLER = re.compile(r"^(?:请问|请|试|简述|比较|说明|分别|分析|对比|简要说明|解释|其中|以及|它们|它|各自|两者)+")
PROMPT_WORDS = re.compile(r"有什么区别|有哪些不同|分别是|是什么|有哪些|属于|什么|如何|怎样|为什么|的处理|上的区别|是多少|分别|几个|哪些|主要|各自")
SPLITS = re.compile(r"[、，,]|以及|与|和")
TABLE_LINE = "table"
OMIT = set("什么 如何 各有 为什么 哪些 怎样 发生 其中 方式 能够 进行 采用 使用 它们 这种 可以 什么样 以及 一个 多少 分别 之间 如何 过程 情况 是否 还有 问题 什么 区别 相同 不同 说明 各自 解释 为什么 通过 每个 两个".split())


def terms(label):
    """为一个方面生成字面词和有限的通用别名，不依赖答案标注。"""
    bare = PROMPT_WORDS.sub("", FILLER.sub("", label)).strip(" 的在上")
    words = [bare] if len(bare) > 1 else []
    for group in ALIASES:
        if any(term in label.lower() for term in group):
            words.extend(group)
    # 长问句转写后通常不逐字出现，保留其内容词，匹配时要求多词共现。
    if len(bare) > 5:
        words.extend(w for w in jieba.lcut(label.lower()) if len(w) > 1 and w not in OMIT and re.search(r"\w", w))
    return list(dict.fromkeys(words))


def question_parts(query):
    """只拆显式并列对象与分句，无法确认时保留原问题。"""
    text = query.strip().rstrip("？?。")
    parts = [s.strip() for s in QUESTION.split(text) if s.strip()]
    objects = []
    match = OBJECTS.search(text)
    if match:
        objects = [FILLER.sub("", name.strip()).strip() for name in match.groups()]
        objects[0] = objects[0].split("的")[-1]
        if any(not name or len(name) > 16 or re.search("怎么|怎样|如果|[和与及、]", name) for name in objects):
            objects = []
    dimensions = DIMENSION.search(text) if objects else None
    if dimensions:
        labels = [p.strip() for p in SPLITS.split(dimensions[1]) if p.strip()]
        labels.extend(parts[1:])
    else:
        labels = parts
    labels = list(dict.fromkeys(labels))
    if len(labels) > 3:
        return dict(objects=[], aspects=[text], targets=[], fallback="超过三个方面，沿用原问答")
    if (len(labels) < 2 and not objects) or re.fullmatch(r"(它|那个|这个|那么|那现在)(呢|怎样)?", text):
        return dict(objects=[], aspects=[text], targets=[], fallback="单一问题或对象不明确")
    goals = []
    for label in labels:
        # 在只有一个明确主题的多问中按方面覆盖；比较题按对象和属性的笛卡尔积覆盖。
        words = terms(label)
        if not words:
            continue
        subjects = objects if dimensions or label == labels[0] else []
        if objects and not dimensions and label == labels[0]:
            # 只有比较对象而未指明属性时，要求双方各有一条实质描述。
            for obj in objects:
                goals.append(dict(label=obj, subject=obj, terms=[obj], min_words=1))
            continue
        for obj in subjects or [""]:
            goals.append(dict(label=" · ".join(filter(None, [obj, label])), subject=obj, terms=words,
                              min_words=2 if len(label) > 9 and len(words) > 2 else 1))
    return dict(objects=objects, aspects=labels, targets=goals, fallback="" if len(goals) > 1 else "没有足够的明确方面")


# -------------------- 分句、匹配与去重 -------------------- #
def units(chunk):
    """按句子、列表项、表格行划分区间，保留码点偏移，禁止拆开小数和地址。"""
    text = chunk["text"]
    table_ranges = {(part["chunk_start"], part["chunk_end"]) for part in chunk["source_spans"] if part["kind"] == TABLE_LINE}
    result = []
    for line in re.finditer(r"[^\n]+", text):
        table = any(line.start() <= a < line.end() for a, _ in table_ranges)
        # 表格一行不可再拆分，否则数字可能失去列名。
        pattern = r".+" if table else r"[^。！？!?；;]+[。！？!?；;]*"
        for sentence in re.finditer(pattern, line[0]):
            value = sentence[0].strip()
            if not value:
                continue
            start = line.start() + sentence.start() + len(sentence[0]) - len(sentence[0].lstrip())
            result.append(dict(text=value, start=start, end=start+len(value), table=table))
    return result


def matches(unit, heading, targets):
    """只计含实质描述的句子，纯目录、问句、标题不能充当属性值。"""
    text = unit["text"].strip(" •#-*").lower()
    if not text or text == heading.lower() or text.endswith(("?", "？")) or text.startswith(("目录", "本章目录")):
        return []
    found = []
    for target in targets:
        obj = target["subject"].lower()
        if obj and not (word_present(obj, text) or word_present(obj, heading.lower())):
            continue
        present = [w for w in target["terms"] if word_present(w.lower(), text)]
        if len(present) < target["min_words"]:
            continue
        # 仅并列提到两个名词与属性不构成描述。
        if not unit["table"] and not re.search(r"[0-9]|需要|支持|允许|必须|使用|可以|通过|采用|提供|保存|保留|为|是|不|会|由|包括|属于|表示|用于|能够|称为|负责|依靠|分别|进行|具有|限制|大于|小于", text):
            continue
        found.append(target["label"])
    return found


def word_present(word, text):
    """拉丁术语按边界匹配，避免短缩写误命中其他缩写。"""
    if word.isascii():
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text))
    return word in text


def duplicate_key(item):
    """按实际来源和原文严格相等合并，保留空位、章节、行列角色与数值差异。"""
    cells = tuple((s["role"], s["column"]) for s in item["source_spans"] if s["kind"] == TABLE_LINE)
    scope = item["heading"] or (item["page_start"], item["page_end"])
    return item["document_id"], item["version_id"], scope, item["text"], cells


def select(pool, query, stage, budget=None):
    """从融合前二十条按未覆盖组合贪心补选，平局沿用原融合顺序。"""
    if stage not in STAGES:
        raise ValueError("未知的证据选择方案")
    budget = settings.context_budget if budget is None else budget
    parts = question_parts(query)
    original = stage == "structure_hybrid" or parts["fallback"].startswith("超过")
    complement = not original and stage != "dedup" and not parts["fallback"]
    decisions, seen, remaining = [], {}, []
    for rank, key in enumerate(pool["hybrid"][:20], 1):
        item = pool["items"][key]
        if item["course_id"] != pool["course_id"] or item["strategy"] != pool["strategy"]:
            raise ValueError("候选不属于本课程和本次分块策略")
        decision = dict(id=key, rank=rank, selected=None, additions=[], units=[], reason="未入前五")
        decisions.append(decision)
        identity = duplicate_key(item)
        if not original and identity in seen:
            decision.update(reason="重复原文", duplicate_of=seen[identity])
            continue
        seen[identity] = key
        if complement:
            for unit in units(item):
                labels = matches(unit, item["heading"], parts["targets"])
                if labels:
                    decision["units"].append(dict(start=unit["start"], end=unit["end"], labels=labels))
        remaining.append(decision)
    covered, ordered, room = set(), [], budget
    while remaining and len(ordered) < 5:
        best, gains = remaining[0], set()
        for decision in remaining:
            contribution = {goal for u in decision["units"] if u["end"] <= room for goal in u["labels"]} - covered
            if decision is best or len(contribution) > len(gains):
                best, gains = decision, contribution
            if not ordered:
                break
        remaining.remove(best)
        hit = pool["items"][best["id"]]
        best.update(selected=len(ordered)+1, before=sorted(covered), additions=sorted(gains),
                    reason="保留首位" if not ordered else "补充未覆盖方面" if gains else "按原排名补位")
        ordered.append(hit)
        room = max(0, room - len(hit["text"]))
        covered.update(gains)
    return ordered, dict(stage=stage, parts=parts, decisions=decisions, estimated=sorted(covered),
                         chosen=[c["id"] for c in ordered], repeated=sum("duplicate_of" in d for d in decisions))


# -------------------- 预算与原句映射 -------------------- #
def build_evidence(candidates, budget=None):
    """原方案按字符裁剪并编号，保留原有不足 80 字即停的规则。"""
    from .parsing import slice_spans
    budget = settings.context_budget if budget is None else budget
    evidence, used = [], 0
    for item in candidates:
        remaining = budget - used
        if remaining < 80:
            break
        text = item["text"][:remaining]
        record = dict(item, text=text, number=len(evidence)+1)
        if item.get("source_spans"):
            record["source_spans"] = slice_spans(item["source_spans"], 0, len(text))
        evidence.append(record)
        used += len(text)
    return evidence


def whole_units(chosen, trace, budget):
    """先保留每段的贡献句，再按原文顺序填入相邻陈述，单元必须完整可定位。"""
    from .parsing import slice_spans
    parts = trace["parts"]
    proposed, accepted, skipped = [], [], []
    for item in chosen:
        candidates = units(item)
        for u in candidates:
            u["labels"] = matches(u, item["heading"], parts["targets"])
            u["origins"] = slice_spans(item["source_spans"], u["start"], u["end"])
        proposed.append(candidates)
        accepted.append([])
    # 第一轮跨片段分配。第二轮从贡献句的邻近位置扩展。所合成的换行也计入预算。
    remaining = budget
    for primary in (True, False):
        for index, group in enumerate(proposed):
            ordered = sorted(group, key=lambda u: -len(u["labels"]))
            if not primary and accepted[index]:
                center = accepted[index][0]["start"]
                ordered = sorted(group, key=lambda u: abs(u["start"] - center))
            for u in ordered:
                if u in accepted[index]:
                    continue
                reason = ""
                cost = len(u["text"]) + int(remaining < budget)
                if not u["origins"] or not re.search(r"\w", u["text"]):
                    reason = "无原文或只有标点"
                elif cost > remaining:
                    reason = "完整单元超出剩余预算"
                elif any(other["text"] == u["text"] for other in accepted[index]):
                    reason = "同段重复句"
                if reason:
                    if not primary:
                        skipped.append(dict(id=chosen[index]["id"], start=u["start"], reason=reason))
                    continue
                accepted[index].append(u)
                remaining -= cost
                if primary:
                    break

    evidence, sent_coverage, sequence = [], set(), 0
    for item, selected in zip(chosen, accepted, strict=True):
        if not selected:
            continue
        spans, statements, lines = [], [], []
        number = len(evidence)+1
        offset = 0
        for u in sorted(selected, key=lambda part: part["start"]):
            sequence += 1
            for span in u["origins"]:
                spans.append(dict(span, chunk_start=offset+span["chunk_start"], chunk_end=offset+span["chunk_end"]))
            statements.append(dict(number=sequence, text=u["text"], source_spans=u["origins"]))
            sent_coverage.update(u["labels"])
            lines.append(u["text"])
            offset += len(u["text"]) + 1
        evidence.append(dict(item, text="\n".join(lines), number=number, sentences=statements, source_spans=spans,
                             page_start=min(s["page"] for s in spans), page_end=max(s["page"] for s in spans)))
    trace.update(skipped=skipped, covered=sorted(sent_coverage), lost=sorted(set(trace["estimated"]) - sent_coverage),
                 characters=budget-remaining)
    return evidence


def organize(pool, query, stage, budget=None):
    """统一线上、诊断和离线实验的选取、回退及预算结果。"""
    budget = settings.context_budget if budget is None else budget
    chosen, trace = select(pool, query, stage, budget)
    actual, fallback = stage, ""
    if trace["parts"]["fallback"].startswith("超过"):
        actual, fallback = "structure_hybrid", "超过三个方面"
    if stage in ("units", "aspects", "sentences") and any(not c["source_spans"] for c in chosen):
        # 历史资料无法可靠回溯页内位置，整轮退回片段级回答。
        actual, fallback = "structure_hybrid", "历史分块缺少原页映射"
        chosen = [pool["items"][key] for key in pool["hybrid"][:5]]
        trace["chosen"] = [c["id"] for c in chosen]
        _, original = select(pool, query, actual)
        trace.update(decisions=original["decisions"], estimated=[])
    trace.update(actual_stage=actual, fallback=fallback, budget=budget)
    if actual in ("units", "aspects", "sentences"):
        evidence = whole_units(chosen, trace, budget)
    else:
        evidence = build_evidence(chosen, budget)
        trace["characters"] = sum(len(item["text"]) for item in evidence)
    trace["prepared"] = [dict(id=c["id"], number=c["number"], text=c["text"], page_start=c["page_start"], page_end=c["page_end"])
                         for c in evidence]
    return evidence, trace
