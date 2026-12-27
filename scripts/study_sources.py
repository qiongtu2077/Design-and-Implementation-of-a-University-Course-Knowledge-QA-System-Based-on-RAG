"""核对真实原页的位置往返和表格恢复，按清单导出可逐格复核的文字。"""
import json
import sqlite3
from collections import Counter, defaultdict
from .study_io import read, write, write_csv


def inspect_index(run, parser):
    """只读遍历新库，禁止使用浮动版本、空位置或不可往返的正文区间。"""
    base = run / "indexes" / parser
    manifest = read(base / "index.json")
    table, errors, counts = [], [], Counter()
    db = sqlite3.connect((base / "data/ragqa.db").as_uri()+"?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        for doc in manifest["documents"]:
            pages = {r["number"]: r["text"] for r in db.execute("SELECT number,text FROM pages WHERE version_id=?", (doc["id"],))}
            if len(pages) != doc["pages"]:
                raise ValueError(f"{doc['name']} 页数不符")
            for chunk in db.execute("SELECT * FROM chunks WHERE version_id=? ORDER BY rowid", (doc["id"],)):
                counts[chunk["strategy"]] += 1
                spans = json.loads(chunk["source_spans"])
                if not spans:
                    errors.append([doc["name"], chunk["id"], "缺少映射"])
                cells = defaultdict(list)
                for s in spans:
                    counts["spans"] += 1
                    quote = chunk["text"][s["chunk_start"]:s["chunk_end"]]
                    if quote != pages[s["page"]][s["page_start"]:s["page_end"]] or not quote:
                        errors.append([doc["name"], chunk["id"], "无法逐字回到原页"])
                    if s["kind"] == "table":
                        # 同一表格行有多个值，按该片段中的实际文本行归集。
                        line_no = chunk["text"].count("\n", 0, s["chunk_start"])
                        cells[(s["page"], line_no)].append((s, quote))
                for (number, line_no), row in cells.items():
                    values = defaultdict(str)
                    for span, text in row:
                        values[span["role"]] += text
                    if not all(values[name] for name in ("row","column","value")):
                        errors.append([doc["name"], chunk["id"], "表格关系不完整"])
                    table.append(dict(document=doc["name"], page=number, chunk_id=chunk["id"], line=line_no+1,
                                      row=row[-1][0]["row"], column=row[-1][0]["column"], row_title=values["row"],
                                      column_title=values["column"], value=values["value"],
                                      source=json.dumps([[s["page_start"],s["page_end"]] for s,_ in row]), review="", reviewer=""))
    finally:
        db.close()
    expected = sum(doc["details"].get("tables", {}).get("values",0) for doc in manifest["documents"])
    if len(table) != expected:
        errors.append(["总计",len(table),f"已登记{expected}个原始值"])
    if errors:
        raise ValueError(f"{parser} 索引错误：{errors[:5]}")
    return dict(counts=counts, restored=len(table), mismatch=len(errors)), table


def source_report(run):
    """分开报告自动位置检查和待人工检查的行列归属。"""
    baseline, _ = inspect_index(run, "baseline")
    tables, rows = inspect_index(run, "tables")
    target = run / "review/tables.csv"
    if rows and not target.exists():
        write_csv(target,rows,list(rows[0]))
    result = dict(baseline=baseline,tables=tables,scope="逐字验证映射与登记数，尚不能据此断定表格语义正确")
    write(run/"checks/source-audit.json", result)
    return result
