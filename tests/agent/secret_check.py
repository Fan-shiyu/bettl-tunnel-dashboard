"""AG-SEC: the API key never appears in code, logs, outputs or the git history; .env is git-ignored; no em dashes in agent outputs.

The key is read from .env and only compared, never printed. Writes prod_output/<round>/verification/secret_check.json with counts.
Usage: python tests/agent/secret_check.py
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bettl_agent.config import api_key  # noqa: E402

from bettl_agent.config import OUT as ROUND_OUT  # noqa: E402

OUT = ROUND_OUT / "verification" / "secret_check.json"
SCAN = ["bettl_agent", "bettl_analytics", "prod_app", "tests", "eda_app", "prod_output/round10", "prod_output/round11", "AGENTS.md", "CLAUDE.md", "README.md",
        ".env.example", "requirements-agent.txt"]
SKIP_SUFFIX = {".png", ".jpg", ".duckdb", ".parquet", ".pyc", ".pkl"}


def scan_files(needles):
    hits, scanned = {}, 0
    for item in SCAN:
        base = ROOT / item
        paths = [base] if base.is_file() else (p for p in base.rglob("*") if p.is_file()) if base.exists() else []
        for path in paths:
            if path.suffix in SKIP_SUFFIX or "__pycache__" in path.parts:
                continue
            scanned += 1
            try:
                data = path.read_bytes()
            except OSError:
                continue
            for name, needle in needles.items():
                if needle and needle.encode() in data:
                    hits.setdefault(name, []).append(str(path.relative_to(ROOT)))
    return hits, scanned


def main():
    key = api_key()
    needles = {"full_key": key, "key_tail_12": key[-12:] if len(key) > 20 else "", "key_head_after_prefix": key[7:19] if len(key) > 20 else ""}
    file_hits, scanned = scan_files(needles)
    history = subprocess.run(["git", "log", "-p", "--all"], cwd=ROOT, capture_output=True).stdout
    history_hits = {name: (needle.encode() in history) for name, needle in needles.items() if needle}
    ignored = subprocess.run(["git", "check-ignore", ".env"], cwd=ROOT, capture_output=True, text=True).stdout.strip() == ".env"
    tracked = subprocess.run(["git", "ls-files", ".env"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    em_dash = []
    for path in (ROUND_OUT / "evaluation").glob("records_*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if "—" in (record.get("answer") or "") + (record.get("explanation") or ""):
                em_dash.append(f"{record['question_id']} r{record.get('repeat')}")
    result = {"key_present_in_env": bool(key), "files_scanned": scanned, "file_hits": {k: len(v) for k, v in file_hits.items()},
              "file_hit_paths": file_hits, "git_history_hits": history_hits, "env_ignored": ignored, "env_tracked": bool(tracked),
              "answers_with_em_dash": em_dash, "ok": bool(key) and not file_hits and not any(history_hits.values()) and ignored and not tracked}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "file_hit_paths"}, indent=1))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
