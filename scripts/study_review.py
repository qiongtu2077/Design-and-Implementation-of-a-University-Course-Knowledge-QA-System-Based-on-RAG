"""实验匿名复核。教师评审、模型初评、规则拒答各自保留，不能自动签署人工意见。"""
import csv
import json
import re
import secrets
from collections import defaultdict
from pathlib import Path
from statistics import mean
from .study_io import ROOT, Pending, digest, read, write, write_bytes, write_csv, timestamp
from .study_batch import BASE, checked_record, dataset_for, design, locked_plan
from backend.study import STAGES, ENHANCED

FIELDS = ["匿名号", "回答分", "引用分", "是否拒答", "遗漏要点", "错引位置", "复核意见", "评分来源"]
ISSUES = ["题号", "匿名号", "原因", "待补材料"]
EXTERNAL = re.compile(r"模型|自动|初评|待复核|AI|GPT|Codex|Claude|未人工", re.I)


# -------------------- 按用途读入及去组别 -------------------- #
def matrix_rows(run, split):
    """逐条按矩阵核验落盘记录，拒绝混批和同组重复题号。"""
    folder = run / "runs" / split
    _, samples = dataset_for(run, split)
    questions = {s.id: s for s in samples}
    manifest = read(folder / "matrix.json")
    # 拦住同名错组和遗漏整组。只有数量校验无法发现成对交换的结果。
    sections = design(split, locked_plan(run) if split != "dev" else None)
    expected = {(part, name, sid): f"{parser}/{key}/{sid}.json"
                for part, group in sections.items() for name, (parser, key) in group.items() for sid in questions}
    if len(manifest) != len(expected):
        raise ValueError("矩阵行数与冻结的组别和题量不符")
    paths, seen, inputs = {}, set(), {}
    for link in manifest:
        sid = link["sample_id"]
        key = (link["section"], link["group"], sid)
        if key in seen or sid not in questions:
            raise ValueError("未知题号或重复矩阵键")
        if expected.get(key) != link["path"]:
            raise ValueError("矩阵结果路径与分组不符")
        seen.add(key)
        path = (folder / link["path"]).resolve()
        if not path.is_relative_to(folder.resolve()) or path.stem != sid:
            raise ValueError("矩阵路径越界或题号不一致")
        if path not in paths:
            parser = path.parent.parent.name
            if parser not in inputs:
                inputs[parser] = digest(read(folder / parser / "inputs.json"))
            paths[path] = checked_record(path, inputs[parser])
        row = paths[path]
        if (row["sample_id"] != sid or row["stage"] != path.parent.name or row["parser"] != path.parent.parent.name
                or link["sha256"] != digest(row)):
            raise ValueError(f"{sid} 结果不一致")
        yield link, questions[sid], row


def anonymous_detail(sample, row):
    """只暴露答题所需评审材料，不泄露组别、原路径、计时、初评或筛选结果。"""
    citations = set(row["citations"])
    details = row["trace"].get("answer_details", {})
    if details.get("sources"):
        # 句级回答按陈述回查，不能用同一片段内其他未引用文字代替依据。
        evidence = [dict(point=c["text"], source=[details["sources"][str(n)]["text"] for n in c["sentence_ids"]])
                    for item in details["items"] for c in item["statements"]]
    else:
        evidence = [dict(number=e["number"], text=e["text"]) for e in row["trace"].get("prepared", []) if e["number"] in citations]
    return dict(question=sample.question, reference=sample.reference_answer, answerable=sample.answerable,
                answer=row["answer"], cited=evidence, refusal=row["refused"])


def prepare_review(run, split):
    """同题、同文、同引用才共用判断，随机匿名号与组别映射分离。"""
    folder = run / "review" / split
    keyfile = run / "private" / (split+"-mapping.json")
    matrix_sha = digest(run / "runs" / split / "matrix.json")
    if keyfile.exists():
        previous = read(keyfile)
        if previous["matrix"] != matrix_sha:
            raise ValueError("本批次评审映射对应另一份矩阵")
        aliases = previous["aliases"]
    else:
        aliases = {}
    cards, links, rules, keypoints = {}, {}, {}, {}
    for entry, sample, row in matrix_rows(run, split):
        key = entry["path"]
        if key in links:
            continue
        if sample.answerable:
            keypoints[sample.id] = dict(question=sample.question, review_status="待人工拆分",
                                       references=[r.model_dump() for r in sample.references], points=[])
        if row["refused"] is True:
            rules[key] = dict(correctness=0 if sample.answerable else None, support=None, refused=True,
                              reviewer="规则判定：整题拒答", kind="rule")
            links[key] = None
            continue
        card = anonymous_detail(sample, row)
        fingerprint = digest(card)
        token = aliases.setdefault(fingerprint, secrets.token_hex(7))
        links[key] = token
        cards[token] = dict(token=token, **card)
    mapping = dict(matrix=matrix_sha, aliases=aliases, links=links, rules=rules)
    write(keyfile, mapping)
    if not (folder / "cards.json").exists():
        order = list(cards)
        secrets.SystemRandom().shuffle(order)
        write(folder / "cards.json", [cards[k] for k in order])
    ordered = read(folder / "cards.json")
    if {c["token"]: c for c in ordered} != cards:
        raise ValueError("盲评材料被修改")
    # 正确性和引用核查分开，先看去角标的回答，后看每条陈述实际使用的原文。
    write(folder / "answers.json", [dict(token=c["token"], question=c["question"], reference=c["reference"],
                                         answer=re.sub(r"\[\d+\]", "", c["answer"])) for c in ordered])
    write(folder / "citations.json", [dict(token=c["token"], question=c["question"], answer=c["answer"],
                                           cited=c["cited"]) for c in ordered if c["cited"]])
    if not (folder / "ratings.csv").exists():
        write_csv(folder / "ratings.csv", [{"匿名号": c["token"]} for c in ordered], FIELDS)
    if not (folder / "keypoints.json").exists():
        write(folder / "keypoints.json", dict(dataset=digest([c.model_dump() for c in dataset_for(run, split)[1]]), questions=keypoints))
    form = (ROOT / "scripts/review_form.html").read_text(encoding="utf8")
    contents = json.dumps(ordered, ensure_ascii=False).replace("<", r"\u003c")
    write_bytes(folder / "review.html", form.replace("/*CARDS*/[]", contents).encode("utf-8"), replace=True)
    return dict(cards=len(cards), rules=len(rules), results=len(links), split=split, materials=str(folder))


# -------------------- 批量校验与修订 -------------------- #
def read_ratings(path, cards):
    """整批校验匿名键、必填维度和来源；空白保持待核状态，备注不能代替分数。"""
    entries = {}
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != FIELDS:
            raise ValueError("列名与评审表不符")
        for line, record in enumerate(reader, 2):
            if None in record or None in record.values():
                raise ValueError(f"第 {line} 行列数不符")
            token = record["匿名号"]
            if token in entries or token not in cards:
                raise ValueError(f"第 {line} 行匿名号重复或跨批")
            card = cards[token]
            values = {}
            for name, title in (("correctness", "回答分"), ("support", "引用分"), ("refused", "是否拒答")):
                raw = record[title].strip()
                if raw not in (("", "0", "1") if name == "refused" else ("", "0", "1", "2")):
                    raise ValueError(f"第 {line} 行{title}须为允许的整数")
                values[name] = int(raw) if raw else None
            if not card["cited"] and values["support"] is not None:
                raise ValueError(f"第 {line} 行无引用可评")
            if not card["answerable"] and values["correctness"] is not None:
                raise ValueError(f"第 {line} 行资料外问题无需回答分")
            reviewer = record["评分来源"].strip()
            if any(v is not None for v in values.values()) and not reviewer:
                raise ValueError(f"第 {line} 行请填写真实评分来源")
            if reviewer and not EXTERNAL.search(reviewer) and not reviewer.startswith("人工复核/"):
                raise ValueError(f"第 {line} 行人工意见应以 人工复核/真实署名 标识，模型意见需注明模型")
            if reviewer == "人工复核/":
                raise ValueError("缺少复核署名")
            kind = "initial" if EXTERNAL.search(reviewer) else "human" if reviewer else "pending"
            entries[token] = dict(**values, reviewer=reviewer, kind=kind, note=record["复核意见"],
                                  missing=record["遗漏要点"], incorrect=record["错引位置"])
    return entries


def import_review(run, split, source="ratings.csv"):
    """在校验全部通过后写入独立修订版本，历史评分和人工覆盖精确可查。"""
    folder = run / "review" / split
    keyfile = run / "private" / (split+"-mapping.json")
    mapping = read(keyfile)
    if digest(run / "runs" / split / "matrix.json") != mapping["matrix"]:
        raise ValueError("输入矩阵已变化")
    cards = {c["token"]: c for c in read(folder / "cards.json")}
    for token, card in cards.items():
        if mapping["aliases"].get(digest({k: v for k, v in card.items() if k != "token"})) != token:
            raise ValueError("评审题目或出处不匹配")
    entries = read_ratings(folder / source, cards)
    if set(entries) != set(cards):
        raise ValueError("评分表匿名号集合不完整")
    scores = dict(mapping["rules"])
    issues = []
    for name, token in mapping["links"].items():
        if token is None:
            continue
        item, card = entries[token], cards[token]
        gaps = []
        if card["answerable"] and item["correctness"] is None:
            gaps.append("回答分")
        if card["cited"] and item["support"] is None:
            gaps.append("引用分")
        if card["refusal"] is None and not card["answerable"] and item["refused"] is None:
            gaps.append("是否拒答")
        if item["kind"] != "human":
            gaps.append("人工签核")
        if gaps:
            issues.append(dict(zip(ISSUES, [Path(name).stem, token, "待复核", "、".join(gaps)])))
        scores[name] = dict(item, refused=item["refused"] if card["refusal"] is None else card["refusal"])
    revision = dict(matrix=mapping["matrix"], source=source, scores=scores)
    key = digest(revision)
    write(run / "private" / split / (key+".json"), revision)
    current = run / "private" / split / ("initial.json" if source == "initial.csv" else "current.json")
    write_csv(folder / ("initial-issues.csv" if source == "initial.csv" else "issues.csv"), issues, ISSUES, replace=True)
    if not current.exists() or read(current)["revision"] != key:
        write(current, dict(revision=key, time=timestamp(), pending=len(issues)), replace=True)
    return dict(revision=key, records=len(scores), pending=len(issues), source=source)


def get_scores(run, split, *, initial=False):
    """通过不可变修订取评分，自动初评和人工回导绝不互相覆盖。"""
    folder = run / "private" / split
    path = folder / ("initial.json" if initial else "current.json")
    pointer = read(path)
    revision = read(folder / (pointer["revision"]+".json"))
    if digest(revision) != pointer["revision"] or revision["matrix"] != digest(run / "runs" / split / "matrix.json"):
        raise ValueError("评分修订与原始矩阵不一致")
    return revision["scores"], pointer


# -------------------- 独立题与方案冻结 -------------------- #
def normalized(text):
    """去掉排版符号，只用于发现明显重复，语义与等价证据仍需人工复核。"""
    return re.sub(r"[\W_]+", "", text.casefold())


def validate_holdout(data, old):
    """检查独立题的用途、份额及重复问题、答案和原文别名。"""
    from collections import Counter
    from backend.schemas import Dataset
    dataset = Dataset.model_validate(data)
    counts = Counter(s.category for s in dataset.samples)
    if counts != {"比较或多问": 10, "表格或跨页": 8, "普通题": 6, "资料外问题": 6}:
        raise ValueError("独立验证需要 10 道比较、8 道表格或跨页、6 道普通题和 6 道资料外题")
    ids, questions, answers, quotes = set(), set(), set(), set()
    for position, previous in enumerate([*old, *dataset.samples]):
        if position >= len(old):
            if previous.split != "test" or previous.answerable == (previous.category == "资料外问题"):
                raise ValueError("新题用途或可答性错误")
            references = {(r.document_name, r.page, normalized(r.quote)) for r in previous.references}
            if (previous.id in ids or normalized(previous.question) in questions
                    or previous.answerable and normalized(previous.reference_answer) in answers or references & quotes):
                raise ValueError("独立题与已使用的题目、参考答案或标注位置重复，请复核")
        ids.add(previous.id)
        questions.add(normalized(previous.question))
        if previous.answerable:
            answers.add(normalized(previous.reference_answer))
        quotes.update((r.document_name, r.page, normalized(r.quote)) for r in previous.references)
    return dataset


def seal_holdout(run):
    """封存经署名审定的独立题，核对全部引用后将题集与选型绑定。"""
    import sqlite3
    from backend.schemas import Dataset
    folder = run / "review/holdout"
    data = read(folder / "dataset.json")
    old = [s for filename in ("real_dataset.json", "dataset.json", "dataset-smoke.json")
           for s in Dataset.model_validate(read(ROOT / "samples" / filename)).samples]
    dataset = validate_holdout(data, old)
    for parser in ("baseline", "tables"):
        path = run / "indexes" / parser / "data/ragqa.db"
        db = sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)
        try:
            pages = {(name, n): "".join(text.split()) for name, n, text in db.execute("""SELECT d.name,p.number,p.text FROM pages p
                JOIN versions v ON v.id=p.version_id JOIN documents d ON d.id=v.document_id WHERE v.version=d.current_version AND v.status='ready'""")}
            for sample in dataset.samples:
                for ref in sample.references:
                    if "".join(ref.quote.split()) not in pages.get((ref.document_name, ref.page), ""):
                        raise ValueError("独立题原文未通过双索引校验，请检查复核材料")
        finally:
            db.close()
    plan = locked_plan(run)
    review = folder / "approval.json"
    form = (ROOT / "scripts/holdout_form.html").read_text(encoding="utf8")
    content = json.dumps(dict(digest=digest(data), questions=data["samples"]), ensure_ascii=False).replace("<", r"\u003c")
    write_bytes(folder / "review.html", form.replace("/*REVIEW*/{}", content).encode("utf8"), replace=True)
    if not review.exists():
        write(review, dict(dataset=digest(data), reviewer="", confirmed=False,
                           instructions="核查题意、参考答案、与旧题的知识点重合及原文位置，确认后署名。"))
    approval = read(review)
    if (approval.get("dataset") != digest(data) or approval.get("confirmed") is not True
            or not approval.get("reviewer", "").strip() or EXTERNAL.search(approval["reviewer"])):
        raise Pending(f"请在 {folder / 'review.html'} 逐题核对并导出至 {review}")
    if "checked" in approval and sorted(approval["checked"]) != sorted(s.id for s in dataset.samples):
        raise ValueError("已核对题目与待封存题集不一致")
    write(folder / "seal.json", dict(dataset=digest(data), plan=digest(plan), reviewer=approval["reviewer"]))
    return dict(sealed=len(dataset.samples))


def freeze(run, initial=False):
    """仅按开发题完整评分选择候选，初评选型只能用于工程回归。"""
    scores, pointer = get_scores(run, "dev", initial=initial)
    folder = run / "runs/dev"
    stats = defaultdict(list)
    for link, sample, row in matrix_rows(run, "dev"):
        if link["section"] != "ablation":
            continue
        score = scores[link["path"]]
        if sample.answerable and (score["correctness"] is None or not row["refused"] and score["support"] is None):
            raise Pending("开发集仍有未判定的回答或引用")
        if not initial and score["kind"] not in ("human", "rule"):
            raise Pending("缺少人工评分，不能作为正式选型")
        stats[link["group"]].append((sample, row, score))
    if not initial and pointer["pending"]:
        raise Pending("开发集人工复核仍未完成")
    ranking = {}
    for stage, items in stats.items():
        valid = [(r, s) for q, r, s in items if q.answerable]
        # 使用实际调用的时间，不能把缓存复用当作零时延推理。
        measured = [r["generation_ms"] for r, _ in valid if r["trace"]["model_calls"]]
        ranking[stage] = dict(joint=sum(s["correctness"] == s["support"] == 2 and not r["refused"] for r,s in valid),
                              correctness=sum(s["correctness"] for _,s in valid), support=sum(s["support"] or 0 for _,s in valid),
                              over_refused=sum(r["refused"] for r,_ in valid),
                              outside_wrong=sum(not r["refused"] for q,r,_ in items if not q.answerable),
                              measured_ms=mean(measured) if measured else None,
                              active=sum(r["trace"]["input_signature"] != stats[BASE][i][1]["trace"]["input_signature"]
                                         for i, (_,r,_) in enumerate(items)))
    baseline = ranking[BASE]
    candidates = [key for key in ENHANCED if ranking[key]["active"]]
    if not candidates:
        raise Pending("所有增强组均未产生不同输入，需复核开发阶段")
    qualified = [k for k in candidates if all(ranking[k][field] <= baseline[field] for field in ("over_refused", "outside_wrong"))]

    def sort_key(key):
        """先比较双满分，再按回答分、引用、实测耗时与复杂度决定平局。"""
        group = ranking[key]
        return (-group["joint"], -group["correctness"], -group["support"], group["measured_ms"] or float("inf"), list(STAGES).index(key))

    winner = min(qualified or candidates, key=sort_key)
    inputs = read(folder / "baseline/inputs.json")
    plan = dict(stage=winner, prompts=inputs["prompts"], code=inputs["code"], corpus=read(run / "audit/inputs.json")["corpus"],
                config=inputs["params"], models=[inputs["chat_digest"], inputs["embedding_digest"]],
                dev_revision=pointer["revision"], criteria=ranking, eligible=bool(qualified) and not initial,
                purpose="工程回归，模型初评非人工" if initial else "开发集选型，仍需独立验证",
                tables_reason="未同时具备人工表格核对和质量改善证据，单独报告解析组")
    write(run / "frozen.json", dict(plan=plan, sha256=digest(plan)))
    return dict(stage=winner, purpose=plan["purpose"], ranking=ranking)
