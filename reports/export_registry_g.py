"""Export the Topic G registry entries (with JSON Schema parameters) to eda_output/round6/registry_g.json.

Usage (from the repository root):  EDA_ROUND=round6 python reports/export_registry_g.py
The central registry export is left to the merge (see eda_output/round6/merge_notes.md).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("EDA_ROUND", "round6")

from bettl_analytics.registry import REGISTRY  # noqa: E402
from bettl_analytics.queries import topic_g  # noqa: E402,F401  (registers the Topic G functions)
from bettl_analytics.charts.topic_g import register_charts  # noqa: E402

G_FUNCTIONS = ["signal_health_kpis", "signal_status_by_system", "signal_quality_daily", "problem_type_matrix", "logbook_consistency",
               "monitoring_coverage", "signal_detail", "component_message_sequence", "signal_watchlist", "signal_health_catalogue",
               "issue_register", "configuration_findings", "delivery_notes", "unit_plausibility", "backup_agreement"]


def export(path=None):
    register_charts()
    from bettl_analytics.paths import OUT_DIR
    target = Path(path) if path else OUT_DIR / "registry_g.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    entries = [REGISTRY[name].as_dict() for name in G_FUNCTIONS]
    target.write_text(json.dumps(entries, indent=2), encoding="utf-8")
    return target


if __name__ == "__main__":
    print(export())
