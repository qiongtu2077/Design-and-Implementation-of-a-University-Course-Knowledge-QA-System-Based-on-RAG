"""从实际批次逐题回算阶段损失、退化项和人工评分缺口。"""
from collections import defaultdict, Counter
from statistics import mean, median
from .study_io import read, write, write_csv, write_bytes, digest
from .study_batch import BASE, DIRECT, checked_record, dataset_for
from .study_review import get_scores, matrix_rows, EXTERNAL
from backend.study import STAGES

PHASES = ("pool", "selected", "prepared", "sent", "cited")


# -------------------- 原文定位与要点度量 -------------------- #
def material_chain(run, split, sample, row, pool_cache):
    """按真实入模记录还原五个阶段的证据，缺失的输入不能由召回材料补齐。"""
    if row["stage"] == DIRECT:
        return {}
    parser = row["parser"]
    key = (parser, sample.id)
    if key not in pool_cache:
        path = run / "runs" / split / parser
        sha = digest(read(path/"inputs.json"))
        pool_cache[key] = checked_record(path/"pools"/(sample.id+".json"), sha)["pool"]
    pool = pool_cache[key]
    trace = row["trace"]
    candidates = [pool["items"][k] for k in trace["candidates"]]
    selected = row["retrieved"]
    prepared = trace["prepared"]
    sent = [e for e in prepared if e["id"] in trace["actual_input"]]
    if bool(sent) != bool(row["messages"]):
        raise ValueError(f"实际消息与明细不一致 {sample.id}")
    if [c["id"] for c in selected] != trace["chosen"]:
        raise ValueError("选中顺序无法还原")
    if row["messages"]:
        text = row["messages"][1]["content"]
        if any(unit["text"] not in text for e in sent for unit in e.get("sentences", [e])):
            raise ValueError(f"证据与模型收到的文本不一致 {sample.id}")
    refs = trace["answer_details"].get("sources")
    if refs:
        cited = [dict(sent[ref["evidence"]-1], text=ref["text"], source_spans=ref["source_spans"]) for ref in refs.values()]
    else:
        cited = [item for item in sent if item["number"] in row["citations"]]
    return dict(pool=candidates, selected=selected, prepared=prepared, sent=sent, cited=cited)


def has_quote(evidence, reference):
    """只在同一文件同一页的真实文字内找标注，不允许借跨页范围误命中。"""
    target = "".join(reference["quote"].split())
    for item in evidence:
        if item["document_name"] != reference["document_name"]:
            continue
        intervals = sorted((s for s in item["source_spans"] if s["page"] == reference["page"]),
                           key=lambda span: span["page_start"])
        if not intervals:
            continue
        text, previous = "", None
        for span in intervals:
            start, end = span["page_start"], span["page_end"]
            if previous is not None and (start < previous or start > previous+1):
                text = ""
            text += "".join(item["text"][span["chunk_start"]:span["chunk_end"]].split())
            if target in text:
                return True
            previous = end
    return False


def point_coverage(evidence, points):
    """按必答要点对多套替代依据取或，同一套内多个引用位置全部命中才算覆盖。"""
    if not points:
        return None
    matched = 0
    for point in points:
        options = point["alternatives"]
        if not options or not all(options):
            raise ValueError("必答要点不能使用空证据组合")
        matched += any(all(has_quote(evidence, ref) for ref in group) for group in options)
    return matched / len(points)


def points_for(run, split, samples):
    """标注绑定同一题集，草案只能独立观察，不能替代正式要点。"""
    path = run / "review" / split / "keypoints.json"
    if not path.exists():
        return {}, {}
    doc = read(path)
    if doc["dataset"] != digest([s.model_dump() for s in samples]):
        raise ValueError("必答要点属于另一题集")
    reviewed, drafts = {}, {}
    valid = {s.id: s for s in samples if s.answerable}
    if doc["questions"].keys() != valid.keys():
        raise ValueError("要点标注缺题或混入资料外题")
    for sid, item in doc["questions"].items():
        if not item["points"]:
            continue
        if item["question"] != valid[sid].question:
            raise ValueError("要点标注题干不符")
        for point in item["points"]:
            if not point["alternatives"] or not all(point["alternatives"]):
                raise ValueError("要点缺少完整证据组合")
            for refs in point["alternatives"]:
                if any(not r["quote"].strip() or r["page"] < 1 for r in refs):
                    raise ValueError("要点引用缺少原文或页码")
        reviewer = item.get("reviewer", "").strip()
        if item["review_status"] == "已复核" and reviewer and not EXTERNAL.search(reviewer):
            reviewed[sid] = item["points"]
        else:
            drafts[sid] = item["points"]
    return reviewed, drafts


# -------------------- 逐题表与评分统计 -------------------- #
def summarize_split(run, split):
    """复核矩阵键、摘要、引用及计分分母，输出可逐题追溯的原始统计。"""
    _, samples = dataset_for(run, split)
    points, drafts = points_for(run, split, samples)
    folder = run / "private" / split
    revision, scores = "未评分", {}
    for filename, initial in (("current.json", False), ("initial.json", True)):
        if (folder / filename).exists():
            scores, pointer = get_scores(run, split, initial=initial)
            revision = "模型初评，未人工复核" if initial else "已完成复核" if pointer["pending"] == 0 else "回导未齐"
            break
    cache, groups, controls, details = {}, defaultdict(list), defaultdict(dict), []
    calls, unique = 0, set()
    for entry, sample, row in matrix_rows(run, split):
        stages = material_chain(run, split, sample, row, cache)
        ref = [r.model_dump() for r in sample.references]
        score = scores.get(entry["path"], {})
        if entry["path"] not in unique:
            calls += row["trace"]["model_calls"]
            unique.add(entry["path"])
        out = dict(section=entry["section"], group=entry["group"], sample=sample.id, category=sample.category,
                   answerable=sample.answerable, rank=row.get("first_relevant_rank"), refused=row["refused"],
                   refusal_reason=row.get("refusal_reason"), status=row["trace"].get("answer_details", {}).get("status"),
                   correct=score.get("correctness"), support=score.get("support"), reviewer=score.get("reviewer"),
                   actual_stage=row["trace"].get("actual_stage"), fallback=row["trace"].get("fallback") or "",
                   input_digest=row["trace"]["input_signature"], used_cache=bool(row["trace"].get("reused_from")),
                   generated_ms=row["generation_ms"] if row["trace"]["model_calls"] else None,
                   retrieval_ms=row.get("retrieval_ms"), tokens=row["tokens"], path=entry["path"])
        counts = row["trace"].get("token_counts", {})
        out.update(input_tokens=counts.get("prompt"), output_tokens=counts.get("output"))
        if row["stage"] == DIRECT:
            out["refused"] = score.get("refused") if not sample.answerable else None
        if stages:
            pre = stages["selected"]
            out["duplicate_slots"] = len(pre) - len({(e["document_name"], e["version_id"], e["heading"], e["text"]) for e in pre})
            out["selected_count"] = len(pre)
            out["first_hit"] = row["first_relevant_rank"] if sample.answerable else None
            out["sent_chars"] = sum(len(e["text"]) for e in stages["sent"])
            for kind, evidence in stages.items():
                out["quote_"+kind] = any(has_quote(evidence, r) for r in ref) if sample.answerable else None
                out["coverage_"+kind] = point_coverage(evidence, points.get(sample.id, [])) if sample.answerable else None
                out["draft_"+kind] = point_coverage(evidence, drafts.get(sample.id, [])) if sample.answerable else None
        if entry["section"] == "ablation":
            controls[sample.id][entry["group"]] = row["trace"]
        details.append(out)
        groups[entry["section"]+"/"+entry["group"]].append(out)
    changes = {}
    for previous, current in zip(list(STAGES), list(STAGES)[1:]):
        for traces in controls.values():
            old, new = traces[previous], traces[current]
            if old["pool_key"] != new["pool_key"]:
                raise ValueError("消融未共用候选")
            if current in ("units", "aspects", "sentences") and old["chosen"] != new["chosen"]:
                raise ValueError("消融意外改变了前五条")
            if current in ("aspects","sentences") and old["body_signature"] != new["body_signature"]:
                raise ValueError("提示对照改变了证据正文")
        if controls:
            changes[current] = sum(t[previous]["input_signature"] != t[current]["input_signature"] for t in controls.values())
    outdir = run / "report" / split
    write_csv(outdir / "per_question.csv", details, list(dict.fromkeys(k for row in details for k in row)), replace=True)
    result = dict(count=len(details), unique=len(unique), calls=calls, scores=revision, changes=changes, draft_count=len(drafts),
                  points_reviewed=len(points), groups={key: group_summary(rows) for key, rows in groups.items()})
    result["categories"] = {key: {topic: group_summary([r for r in rows if r["category"] == topic])
                                 for topic in sorted({r["category"] for r in rows})} for key,rows in groups.items()}
    if "overall/candidate" in groups:
        paired = []
        for name in (BASE,"structure_bm25",DIRECT):
            before = {r["sample"]: r for r in groups["overall/"+name]}
            for after in groups["overall/candidate"]:
                first = before[after["sample"]]
                delta = None if first["correct"] is None or after["correct"] is None else after["correct"]-first["correct"]
                paired.append(dict(sample=after["sample"], against=name, delta=delta, first=first["path"], second=after["path"],
                                   old_refused=first["refused"], new_refused=after["refused"], same_request=first["input_digest"] == after["input_digest"]))
        result["pairs"] = {name: dict(Counter("未评" if r["delta"] is None else "改善" if r["delta"] > 0 else
                              "退化" if r["delta"] < 0 else "相同" for r in paired if r["against"] == name
                              and next(s.answerable for s in samples if s.id == r["sample"]))) for name in (BASE,"structure_bm25",DIRECT)}
        write_csv(outdir / "paired.csv", paired, list(paired[0]), replace=True)
    write(outdir / "summary.json", result, replace=True)
    return result


def group_summary(rows):
    """回答和引用分别按适用人群计分；任何缺失评审都不能自动当作零分。"""
    valid = [r for r in rows if r["answerable"]]
    outside = [r for r in rows if not r["answerable"]]
    retrieval = rows[0]["rank"] is not None
    complete = valid and all(r["correct"] is not None for r in valid)
    full = complete and retrieval and all(r["refused"] or r["support"] is not None for r in valid)
    times = sorted(r["generated_ms"] for r in rows if r["generated_ms"] is not None)
    result = dict(count=len(rows), answerable=len(valid), outside=len(outside),
                  correctness=sum(r["correct"] for r in valid)/(2*len(valid)) if complete else None,
                  joint=sum(r["correct"] == r["support"] == 2 and not r["refused"] for r in valid) if full else None,
                  outside_refused=sum(bool(r["refused"]) for r in outside) if all(r["refused"] is not None for r in outside) else None,
                  answerable_refused=sum(bool(r["refused"]) for r in valid) if retrieval else None,
                  refusal_causes=dict(Counter(r["refusal_reason"] for r in rows if r["refusal_reason"])),
                  timed=len(times), median_ms=median(times) if times else None,
                  p95_ms=times[(95*len(times)+99)//100-1] if times else None, mean_tokens=mean(r["tokens"] for r in rows))
    if retrieval:
        result.update(hits=sum(r["rank"] > 0 for r in valid),
                      mrr=mean(1/r["rank"] if r["rank"] else 0 for r in valid) if valid else None,
                      repeated=sum(r["duplicate_slots"] for r in valid), slots=sum(r["selected_count"] for r in valid),
                      partial=sum(r["status"]=="partial" for r in rows), fallbacks=sum(bool(r["fallback"]) for r in rows))
        result["stage_quotes"] = {p:sum(r["quote_"+p] for r in valid) for p in PHASES}
        result["stage_points"] = {p:mean(r["coverage_"+p] for r in valid)
                                  if valid and all(r["coverage_"+p] is not None for r in valid) else None for p in PHASES}
        result["draft_points"] = {p:mean(r["draft_"+p] for r in valid)
                                  if valid and all(r.get("draft_"+p) is not None for r in valid) else None for p in PHASES}
        with_sources = [r for r in rows if r["refused"] is False]
        complete_citations = with_sources and all(r["support"] is not None for r in with_sources)
        result.update(cited_count=len(with_sources), support_rate=mean(r["support"] for r in with_sources)/2 if complete_citations else None)
    return result


# -------------------- 交付清单 -------------------- #
def report(run):
    """仅从已核验文件出报告，明确实测、规则、模型初评及人工复核的边界。"""
    parts, pending = {}, []
    names = dict(STAGES, baseline="原文索引", tables="表格索引", structure_bm25="关键词",
                 direct_baseline="直接问答", candidate="冻结候选")
    sections = dict(ablation="逐项", parser="解析", overall="整体")
    lines = ["# 知课课程证据实验记录", "", "每一组的逐题原文、编号、候选及请求均可按批次目录回查。"
             "同一输入的复用结果不计为额外推理，未完整评分的指标显示待评。"]
    for split, label in (("dev","开发"),("regression","固定回归"),("holdout","独立题")):
        if not (run / "runs" / split / "matrix.json").exists():
            pending.append(label+"尚无完整矩阵")
            continue
        stats = summarize_split(run, split)
        parts[split] = stats
        if stats["scores"] != "已完成复核":
            pending.append(label+"待人工复核")
        if stats["points_reviewed"] != {"dev":22,"regression":89,"holdout":24}[split]:
            pending.append(label+"未完成必答要点核对")
        lines.extend(["", "## "+label, "", f"逻辑记录 {stats['count']} 条，独立落盘结果 {stats['unique']} 条，实际模型调用 {stats['calls']} 次。评分状态为{stats['scores']}。", "",
                      "| 组别 | 前五条命中 | 已知可答题拒答 | 资料外拒答 | 双满分 | 回答得分率 | 引用支持得分率 |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
        for key, group in stats["groups"].items():
            values = [group.get("hits"), group["answerable_refused"], group["outside_refused"], group["joint"]]
            numbers = ["待评或不适用" if n is None else str(n)+"/"+str(size) for n,size in zip(values,[group["answerable"],group["answerable"],group["outside"],group["answerable"]])]
            rates = ["待评或不适用" if r is None else f"{r:.1%}" for r in (group["correctness"], group.get("support_rate"))]
            purpose, stage = key.split("/")
            lines.append("| "+" | ".join([sections[purpose]+" · "+names[stage],*numbers,*rates])+" |")
        lines.append(f"\n[逐题结果]({split}/per_question.csv) · [分题型及原始指标]({split}/summary.json)")
        if stats.get("pairs"):
            lines.extend(["", "### 同题回答得分变化", "", "仅统计可回答题。", ""])
            for name, counts in stats["pairs"].items():
                lines.append(f"- 冻结候选相对{names[name]}，"+"，".join(f"{k} {counts.get(k,0)} 道" for k in ("改善","相同","退化","未评"))+"。")
            lines.append(f"\n[配对明细]({split}/paired.csv)")
        if stats["draft_count"]:
            lines.extend(["",f"共 {stats['draft_count']} 题含待审要点。下表仅反映对草案中原文位置的匹配，不代表回答正确或正式要点覆盖率。","",
                          "| 逐项对照 | 候选 | 入选 | 预算后 | 实际发送 | 最终引用 |","| --- | ---: | ---: | ---: | ---: | ---: |"])
            for stage in STAGES:
                if "ablation/"+stage in stats["groups"]:
                    subset = stats["groups"]["ablation/"+stage]["draft_points"]
                    lines.append("| "+names[stage]+" | "+" | ".join(f"{subset[k]:.1%}" if subset[k] is not None else "待齐" for k in PHASES)+" |")
    verification = run/"checks/verification.json"
    if not verification.exists():
        pending.append("实机切版和计时待核对")
    else:
        checked = read(verification)
        failed = [x["label"] for x in checked["versions"]["outcomes"] if x["status"] != "pass"]
        if failed:
            pending.append("实机未通过的场景包括"+"、".join(failed))
        lines.extend(["","## 事实变更", "",f"{len(checked['versions']['outcomes'])} 个场景中有 {len(failed)} 个未达预期。"])
        lines.extend(["","## 真实流式验收","","| 方案 | 有效首条样本 | 首条中位毫秒 | 总耗时中位毫秒 |","| --- | ---: | ---: | ---: |"])
        for name, group in checked["timing"].items():
            first = group["first_ms"]["median"]
            lines.append(f"| {'原融合' if name=='legacy' else '冻结候选'} | {group['first_ms']['n']} | {round(first,2) if first is not None else '不适用'} | {round(group['total_ms']['median'],2)} |")
    lines.extend(["","## 待办与默认方案","", *["- "+x for x in pending],
                  "- 保留旧默认。没有独立盲评证据时不宣称新增方案效果更优。",""])
    write_bytes(run/"report/验收结果.md", "\n".join(lines).encode(), replace=True)
    return dict(records=sum(s["count"] for s in parts.values()), pending=pending, report="report/验收结果.md")
