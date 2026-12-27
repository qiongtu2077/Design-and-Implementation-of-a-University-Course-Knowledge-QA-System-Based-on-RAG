"""规则课件表格检测与位置映射。只有逐格文字能与原页顺序核对时才重建关系。"""
import re
import threading
from dataclasses import dataclass

TABLE_LOCK = threading.Lock()
HEADER = re.compile(r"项目|名称|类别|分类|类型|协议|参数|属性|单位|字段|功能|方式|特征|特点|机制|取值|比较|指标|含义|作用|范围|长度|说明|对象|地址|编号|条件|限制|数值|时间|速率|端口|状态|服务|序号|数目|数量|课程|实验|^属性名$|^(?:name|type|field|value|item|id)$", re.I)


@dataclass(eq=False)
class Grid:
    """同一原表的全部行列，标识只在本次页面解析内使用。"""
    rows: list
    source: str
    rect: tuple = ()


def record(report, number, reason, grid=None):
    """记录逐页恢复量和保守回退原因。"""
    info = report.extra.setdefault("tables", dict(recovered=0, values=0, cells=0, empty=0, events=[]))
    item = dict(page=number, reason=reason)
    if grid:
        count = sum(bool(cell) for row in grid.rows[1:] for cell in row[1:])
        cells = (len(grid.rows)-1)*(len(grid.rows[0])-1)
        item.update(source=grid.source, rows=len(grid.rows), columns=len(grid.rows[0]), values=count, empty=cells-count)
        info["recovered"] += 1
        info["values"] += count
        info["cells"] += cells
        info["empty"] += cells-count
    info["events"].append(item)


def eligible(rows):
    """拒绝合并单元格、缺失或重复表头、无唯一行名等有歧义的候选。"""
    if len(rows) < 2 or len(rows[0]) < 2 or any(len(row) != len(rows[0]) or None in row for row in rows):
        return False
    titles = rows[0][1:]
    names = [row[0] for row in rows[1:]]
    if any(not title or len(title) > 50 or not re.search(r"[A-Za-z一-鿿]", title) for title in titles):
        return False
    if not all(names) or len(set(names)) != len(names) or len(set(titles)) != len(titles):
        return False
    if not (HEADER.search(rows[0][0]) or (not rows[0][0] and len(titles) >= 2)):
        return False
    # 左右键值清单的首行也可能以“服务”等词开头，右侧为选项或陈述时不能充当列名。
    if any(re.search(r"还是|是否|或者|需要|可以|包括|[，。？！：?;；]", title) for title in titles):
        return False
    if len(rows[0]) == 2 and not HEADER.search("".join(titles[0].split())):
        return False
    return any(any(row[1:]) for row in rows[1:])


# -------------------- 网格和无框表格 -------------------- #
def aligned_rows(lines):
    """只接受至少三行三列、列左沿一致、行内单元格互不重叠的无框文本。"""
    rows = []
    for line in sorted(lines, key=lambda value: (value["top"], value["left"])):
        if line["zone"] or not line["text"]:
            continue
        if not rows or abs(line["top"] - rows[-1][0]["top"]) > 2:
            rows.append([])
        rows[-1].append(line)
    grids = []
    for index, row in enumerate(rows):
        cells = sorted(row, key=lambda v: v["left"])
        if len(cells) < 3 or not HEADER.search(cells[0]["text"]):
            continue
        group = [cells]
        for other in rows[index+1:]:
            ordered = sorted(other, key=lambda v: v["left"])
            if len(ordered) != len(cells) or any(abs(v["left"] - w["left"]) > 3 for v, w in zip(cells, ordered)):
                break
            if ordered[0]["top"] - group[-1][0]["bottom"] > 3 * ordered[0]["size"]:
                break
            group.append(ordered)
        if len(group) < 3 or any(a["right"] >= b["left"] for r in group for a, b in zip(r, r[1:])):
            continue
        matrix = [[v["text"] for v in r] for r in group]
        if eligible(matrix):
            grids.append(Grid(matrix, "aligned"))
            for r in group:
                for cell in r:
                    cell["grid"] = grids[-1]
            break
    return grids


def annotate_pdf(page, lines, report, number, normalize):
    """在段落连接前标记表区内的行，模糊归属与纯图片页不做结构推断。"""
    if not lines:
        record(report, number, "无文字层，保留原有识别路径")
        return
    candidates = []
    try:
        # 本地表格检测器维护页面级共享状态，串行提取并立即复制结果。
        with TABLE_LOCK:
            for table in page.find_tables(use_layout=False).tables:
                rows = [[normalize(cell) if cell is not None else None for cell in row] for row in table.extract()]
                if eligible(rows):
                    candidates.append(Grid(rows, "grid", tuple(table.bbox)))
                elif len(rows) >= 2:
                    record(report, number, "表头或单元格不唯一")
    except (ValueError, RuntimeError, IndexError, TypeError) as exc:
        record(report, number, f"表区检测失败，保留正文（{type(exc).__name__}）")
        return
    if not candidates:
        if not aligned_rows(lines) and sum(len(re.findall(r"\d+", line["text"])) >= 3 for line in lines) >= 3:
            record(report, number, "多列数字缺乏明确边界")
        return
    for line in lines:
        mid_x = (line["left"] + line["right"])/2
        mid_y = (line["top"] + line["bottom"])/2
        found = [g for g in candidates if g.rect[0] <= mid_x <= g.rect[2] and g.rect[1] <= mid_y <= g.rect[3]]
        if len(found) == 1:
            line["grid"] = found[0]
    for grid in candidates:
        if not any(line.get("grid") is grid for line in lines):
            record(report, number, "表区无法对应文字坐标")


# -------------------- 将行、列和值绑定到原页 -------------------- #
def table_records(grid, members, page_text, number, max_size):
    """按表区文字的物理顺序对齐每个字符，任一单元格不匹配时整表回退。"""
    positions = []
    for block in members:
        base = block.spans[0]["page_start"]
        positions.extend(base+i for i, char in enumerate(block.text)
                         if not char.isspace() and not (grid.source == "pptx" and char == "|"))
    cursor, locations = 0, {}
    for r, row in enumerate(grid.rows):
        for c, value in enumerate(row):
            expected = "".join(value.split())
            if not expected:
                continue
            assigned = positions[cursor:cursor+len(expected)]
            if "".join(page_text[p] for p in assigned) != expected:
                return []
            cursor += len(expected)
            locations[r, c] = (assigned[0], assigned[-1]+1)
    if cursor != len(positions):
        return []
    records = []
    for row in range(1, len(grid.rows)):
        for col in range(1, len(grid.rows[row])):
            if not grid.rows[row][col]:
                continue
            # 复用表头、行名及原值的独立原页区间，不把合成连接符当作原文。
            fields = [(row, 0, "row"), (0, col, "column"), (row, col, "value")]
            if grid.rows[0][0]:
                fields.insert(0, (0, 0, "subject"))
            text, spans = "", []
            for r, c, role in fields:
                a, b = locations[r, c]
                if text:
                    text += " ｜ "
                for part in re.finditer(r"[^\r\n]+", page_text[a:b]):
                    start = len(text)
                    text += part[0]
                    spans.append(dict(kind="table", row=r, column=c, role=role, chunk_start=start, chunk_end=len(text),
                                      page=number, page_start=a+part.start(), page_end=a+part.end()))
            if len(text) > max_size:
                return []
            records.append((text, spans))
    return records
