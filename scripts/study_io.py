"""课程证据实验的批次隔离、文件校验和原子写入。"""
import csv
import hashlib
import io
import json
import os
import platform
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "reports" / "raw" / "course-evidence"


class Pending(RuntimeError):
    """缺少模型或尚待真实评审，保留已完成的产物。"""


# -------------------- 批次文件 -------------------- #
def timestamp():
    """统一记录带时区的时间。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(value):
    """对原始文件或按键排序的结构化数据计算摘要。"""
    if isinstance(value, Path):
        with value.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def read(path):
    """读取本地实验文件，缺少输入时给出完整路径。"""
    if not path.is_file():
        raise Pending(f"缺少 {path}")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_bytes(path, data, *, replace=False):
    """同目录临时落盘，重复写入须原样一致或显式允许替换。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not replace:
        if path.read_bytes() != data:
            raise ValueError(f"已有不同内容，请使用另一批次：{path}")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write(path, value, *, replace=False):
    """保存可复核记录，禁止无提示覆盖旧结果。"""
    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode()
    write_bytes(path, data, replace=replace)


def write_csv(path, rows, fields, *, replace=False):
    """导出带固定列序的中文表格，保护人工填写的旧文件。"""
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    write_bytes(path, out.getvalue().encode("utf-8-sig"), replace=replace)


# -------------------- 环境与运行记录 -------------------- #
def safe_run(path):
    """只允许独立的实验子目录，防止复用生产资料或经链接越界。"""
    base = RUNS.absolute()
    path = path.absolute()
    if path.parent != base or path.resolve().parent != base or path.resolve() != path or path.name in {"", ".", ".."}:
        raise ValueError(f"批次必须是 {base} 下的独立目录")
    path.mkdir(parents=True, exist_ok=True)
    for child in path.rglob("*"):
        if child.is_symlink() or not child.resolve().is_relative_to(path):
            raise ValueError(f"批次含越界目录或链接：{child}")
    return path


def configure(run, subdir="data", *, tables=False):
    """导入应用之前锁定隔离库及实验开关，仅连接本机模型。"""
    directory = (run / subdir).resolve()
    if not directory.is_relative_to(run) or directory == run or directory == (ROOT / "data").resolve():
        raise ValueError("数据目录越界")
    os.environ.update(RAGQA_DATA_DIR=str(directory), RAGQA_ENABLE_RERANK="false",
                      RAGQA_OLLAMA_URL="http://127.0.0.1:11434", RAGQA_ENABLE_EVIDENCE_STUDY="true",
                      RAGQA_TABLE_INDEX=str(tables).lower())
    from backend.config import settings
    if settings.data_dir.resolve() != directory or settings.ollama_url != os.environ["RAGQA_OLLAMA_URL"]:
        raise ValueError("后端配置已被提前加载，拒绝操作非本批次目录")
    return directory


def source_state():
    """记录版本、工作树差异与运行平台，省略绝对路径及会话环境。"""
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    changes = subprocess.check_output(["git", "diff", "--no-ext-diff", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL)
    files = [path for folder in ("backend", "scripts") for path in sorted((ROOT / folder).rglob("*.py"))]
    return dict(commit=commit, diff_sha256=hashlib.sha256(changes).hexdigest(), lock_sha256=digest(ROOT / "uv.lock"),
                sources=digest({p.relative_to(ROOT).as_posix(): digest(p) for p in files}),
                os=platform.platform(), python=platform.python_version(), cpu=platform.processor())


def journal(run, action, state, details):
    """在结果落盘后原子更新批次记录，保留各次失败和重试。"""
    path = run / "manifest.json"
    manifest = read(path) if path.exists() else dict(batch=run.name, created_at=timestamp(), steps=[])
    if manifest["batch"] != run.name:
        raise ValueError("清单与批次目录不一致")
    manifest["steps"].append(dict(at=timestamp(), action=action, status=state, details=details, environment=source_state()))
    write(path, manifest, replace=True)
