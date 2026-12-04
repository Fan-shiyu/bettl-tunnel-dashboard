"""EDA-unchanged evidence: fingerprint every registered function at default filters (data and headline) and every
attached EDA chart (figure JSON). Run on dev before the round 9 changes (--save baseline) and after (--compare).

Usage: python tests/prod/eda_baseline.py --save PATH | --compare PATH
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import plotly.io as pio  # noqa: E402

import bettl_analytics  # noqa: E402,F401
from bettl_analytics import Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint  # noqa: E402

SKIP_NEW = {"watch_now_kpis", "watch_now_items", "component_profile", "component_timeline"}
# Pre-existing on dev: operation_triggers (Topic E) gives a slightly different Mann-Whitney U and effect size from run
# to run (three runs on unmodified dev: 197,861,802.5, 197,861,964 and 197,862,111.5). Its data, minute counts and medians
# are compared; the unstable statistics and the chart (which prints them) are not.
UNSTABLE = {"operation_triggers": {"data", "E-S5-u", "E-S5-p", "E-S5-effect", "E-S5-median-other", "E-S5-median-running", "chart operation_triggers_chart"}}


def figure_hash(figure):
    spec = json.loads(pio.to_json(figure, remove_uids=True))
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:20]


def snapshot():
    out = {}
    for fid, spec in sorted(REGISTRY.items()):
        if fid in SKIP_NEW:
            continue
        result = run_analysis(fid, Filters())
        headline = {m.id: m.value for m in result.headline}
        out[fid] = {"data": data_fingerprint(result.data), "rows": len(result.data), "title": result.title,
                    "headline": json.loads(json.dumps(headline, default=str)),
                    "charts": {c.__name__: figure_hash(c(result)) for c in spec.chart_functions}}
    return out


def main():
    mode, path = sys.argv[1], Path(sys.argv[2])
    snap = snapshot()
    if mode == "--save":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(snap, indent=1), encoding="utf-8")
        print(f"saved {len(snap)} functions, {sum(len(v['charts']) for v in snap.values())} charts")
        return 0
    base = json.loads(path.read_text(encoding="utf-8"))
    diffs = []
    for fid, old in base.items():
        new = snap.get(fid)
        if new is None:
            diffs.append((fid, "missing"))
            continue
        skip = UNSTABLE.get(fid, set())
        for key in ("data", "rows", "title"):
            if key not in skip and old[key] != new[key]:
                diffs.append((fid, key))
        for mid, value in old["headline"].items():
            if mid not in skip and new["headline"].get(mid) != value:
                diffs.append((fid, f"headline {mid}"))
        for chart, h in old["charts"].items():
            if f"chart {chart}" not in skip and new["charts"].get(chart) != h:
                diffs.append((fid, f"chart {chart}"))
    added = {fid: [m for m in snap[fid]["headline"] if m not in base[fid]["headline"]] for fid in base if fid in snap}
    print(json.dumps({"functions": len(base), "differences": diffs, "added_headlines": {k: v for k, v in added.items() if v}}, indent=1))
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main())
