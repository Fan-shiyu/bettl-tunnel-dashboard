"""One JSON line per turn in prod_output/round10/logs/. Never the API key: any key-like text is masked before writing."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from pathlib import Path

from .config import LOG_DIR

KEY_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")


def scrub(text):
    return KEY_PATTERN.sub("[masked]", text)


def log_turn(record, directory=None):
    directory = Path(directory) if directory else LOG_DIR
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc)
    line = {"timestamp": stamp.isoformat(), **record}
    path = directory / f"turns_{stamp:%Y-%m-%d}.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(scrub(json.dumps(line, ensure_ascii=False, default=str)) + "\n")
    return path
