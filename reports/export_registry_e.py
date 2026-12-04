"""Export the Topic E registry entries (with JSON Schema parameters) to eda_output/round8/registry_e.json.

Usage (from the repository root):  EDA_ROUND=round8 python reports/export_registry_e.py
The central registry export is left to the merge (see eda_output/round8/merge_notes.md).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("EDA_ROUND", "round8")

from bettl_analytics.registry import REGISTRY  # noqa: E402
from bettl_analytics.queries import topic_e  # noqa: E402  (registers the Topic E functions)
from bettl_analytics.charts.topic_e import register_charts  # noqa: E402

E_FUNCTIONS = topic_e.E_FUNCTIONS


def export(path=None):
    register_charts()
    from bettl_analytics.paths import OUT_DIR
    target = Path(path) if path else OUT_DIR / "registry_e.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    entries = [REGISTRY[name].as_dict() for name in E_FUNCTIONS]
    target.write_text(json.dumps(entries, indent=2), encoding="utf-8")
    return target


if __name__ == "__main__":
    print(export())
