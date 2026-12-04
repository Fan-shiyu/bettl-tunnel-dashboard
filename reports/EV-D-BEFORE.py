"""EV-D-BEFORE: Topic B and C values with the round 3 code (commit 9f84f09), the "before" side of the CP tables.

Run from a git worktree of commit 9f84f09 with the repository root as argument:
    git worktree add <dir> 9f84f09 && cd <dir> && python <repo>/reports/EV-D-BEFORE.py <repo> > <repo>/eda_output/round4/verification/EV-D-BEFORE.json
The foundation database is read read-only from <repo>/foundation_output.
"""
import json, sys, os
sys.path.insert(0, os.getcwd())
os.environ["BETTL_DISK_CACHE"] = "0"
import bettl_analytics.db as db
from pathlib import Path
db.ROOT = Path(sys.argv[1])  # read the real foundation DB read-only
from bettl_analytics import Filters, run_analysis
F = Filters()
out = {}
out["B"] = {m.id: m.value for m in run_analysis("outage_kpis", F).headline}
out["B_component"] = run_analysis("outage_kpis", F).chart_hint.get("longest_silent_component")
out["C"] = {m.id: m.value for m in run_analysis("failure_kpis", F).headline}
out["C_T7_top15"] = [(r["rank"], r["component"], r["score"]) for r in run_analysis("priority_ranking", F).data[:15]]
heat = run_analysis("failure_heatmap", F).data
total = sum(r["failures_per_week"] for r in heat)
out["C_C4_0100_share_pct"] = sum(r["failures_per_week"] for r in heat if r["hour"] == 1) / total * 100
out["C_T1"] = [(r["system_code"], r["failures"]) for r in run_analysis("system_failure_summary", F).data]
out["relapses"] = run_analysis("relapses", F).n
print(json.dumps(out, default=str))
