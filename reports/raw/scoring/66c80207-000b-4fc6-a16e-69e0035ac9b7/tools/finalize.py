"""Import the rule and AI score CSVs into a finished experiment, then save a scored export next to the raw run files.

Usage: python finalize.py <experiment_id> <scoring_dir>
- import_rule.csv  -> scorer "规则判定：可回答问题被拒答，正确性记 0"
- import_ai.csv    -> scorer "AI 评审（Claude Opus 5.5，未经人工复核）"
- writes reports/raw/<id>-scored.json and reports/raw/<id>-scored.csv; the raw <id>.json/.csv from the run stay untouched.
Uses the project's local seeded teacher account on 127.0.0.1 only.
"""
import sys
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[5]  # 归档位置：reports/raw/scoring/<实验ID>/tools/finalize.py
BASE = "http://127.0.0.1:8010"
IMPORTS = [("import_rule.csv", "规则判定：可回答问题被拒答，正确性记 0"),
           ("import_ai.csv", "AI 评审（Claude Opus 5.5，未经人工复核）")]


def main(experiment_id, folder):
    folder = Path(folder)
    with httpx.Client(base_url=BASE, timeout=120, trust_env=False) as client:
        response = client.post("/api/auth/login", json=dict(username="teacher", password="teacher123"))
        response.raise_for_status()
        client.headers["Authorization"] = "Bearer " + response.json()["token"]
        for name, scorer in IMPORTS:
            path = folder / name
            response = client.post(f"/api/experiments/{experiment_id}/import-scores",
                                   files={"file": (name, path.read_bytes(), "text/csv")}, data={"scorer": scorer})
            if response.status_code >= 400:
                raise SystemExit(f"{name}: {response.status_code} {response.text[:500]}")
            print(name, "updated", response.json()["updated"])
        out = ROOT / "reports" / "raw"
        for format in ("json", "csv"):
            response = client.get(f"/api/experiments/{experiment_id}/export", params={"format": format})
            response.raise_for_status()
            (out / f"{experiment_id}-scored.{format}").write_bytes(response.content)
            print("saved", out / f"{experiment_id}-scored.{format}")
        client.post("/api/auth/logout")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
