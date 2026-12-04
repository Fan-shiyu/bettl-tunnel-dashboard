"""EV-D-EVIDENCE: producer evidence for round 4 (Topic C patch and Topic D).

Run from the repository root after tests/run_eda.py: python reports/EV-D-EVIDENCE.py
Writes eda_output/round4/verification/EV-D-EVIDENCE.json, the saved queries (queries/<evidence id>.sql) and their
results, and the independent second-path checks (two_path_checks.csv). Numbers come from registered analysis
functions; the second path is plain SQL on the foundation tables, named after its evidence ID.
"""
from __future__ import annotations

import csv
from collections import Counter
from datetime import date
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bettl_analytics import Filters, run_analysis  # noqa: E402
from bettl_analytics.db import query  # noqa: E402
from bettl_analytics.paths import VERIFY_DIR  # noqa: E402
from bettl_analytics.queries import shared_events as se  # noqa: E402
from bettl_analytics.queries import topic_b as b  # noqa: E402
from bettl_analytics.queries import topic_c as c  # noqa: E402
from bettl_analytics.queries import topic_d as d  # noqa: E402

F = Filters()
FULL = Filters(include_commissioning=True)
ALL = {"include_mass": True, "include_maintenance": True}

QUERIES = {
    "EV-D-Q01-pump-starts": """SELECT o.display_name_en AS pump, count(*) AS starts,
            sum(e.duration_s) FILTER (WHERE e.end_utc IS NOT NULL) / 3600 AS closed_run_hours,
            median(e.duration_s) AS median_run_s, max(e.start_utc) AS last_start_utc
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.family_group = 'pump_running' AND e.is_primary_for_analysis GROUP BY 1 ORDER BY 1""",
    "EV-D-Q02-busiest-day": """SELECT o.building_part AS cellar, count(*) AS starts FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.family_group = 'pump_running' AND e.is_primary_for_analysis
          AND CAST(timezone('Europe/Amsterdam', e.start_utc) AS DATE) = DATE '2026-10-25' GROUP BY 1 ORDER BY 1""",
    "EV-D-Q03-south-months": """SELECT strftime(timezone('Europe/Amsterdam', e.start_utc), '%Y-%m') AS month, count(*) AS starts
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.family_group = 'pump_running' AND e.is_primary_for_analysis AND o.building_part = 'T.95' GROUP BY 1 ORDER BY 1""",
    "EV-D-Q04-maintenance": """SELECT o.tube, e.state, count(*) AS episodes, sum(e.duration_s) / 3600 AS hours,
            sum(e.duration_s) FILTER (WHERE e.start_utc >= TIMESTAMPTZ '2026-06-08 00:00:00+02') / 3600 AS operational_hours
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE o.object_class = 'tube_mode' AND e.is_primary_for_analysis AND e.state LIKE 'Mode Onderhoud%' GROUP BY ALL ORDER BY 1, 2""",
    "EV-D-Q05-standby-last-run": """SELECT o.display_name_en AS asset, max(e.start_utc) AS last_start_utc,
            date_diff('day', CAST(timezone('Europe/Amsterdam', max(e.start_utc)) AS DATE), DATE '2026-10-27') AS days_to_27_october
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.family_group = 'pump_running' AND e.is_primary_for_analysis AND right(o.tag_code, 1) IN ('1', '2') GROUP BY 1 ORDER BY 1""",
    "EV-CP-Q01-cascade-minutes": """SELECT strftime(timezone('Europe/Amsterdam', date_trunc('minute', e.start_utc)), '%Y-%m-%d %H:%M') AS minute_local,
            count(DISTINCT e.object_key) AS components
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.is_primary_for_analysis AND e.family_group = 'component_unavailable' AND o.system_code = 'JLA'
        GROUP BY 1 HAVING count(DISTINCT e.object_key) >= 5 ORDER BY 1""",
    "EV-CP-Q02-non-equipment": """SELECT raw_value, label_en, explanation_en FROM dim_label
        WHERE (label_type = 'system_code' AND raw_value IN ('BI', 'OA')) OR (label_type = 'object_class' AND raw_value IN ('availability_indicator', 'operator_alarm'))""",
    "EV-CP-Q03-lift-starts": """SELECT o.display_name_en AS lift, strftime(timezone('Europe/Amsterdam', e.start_utc), '%H') AS hour_local, count(*) AS outage_starts
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.is_primary_for_analysis AND e.family_group = 'component_unavailable' AND o.object_class = 'lift'
          AND e.start_utc >= TIMESTAMPTZ '2026-06-08 00:00:00+02' GROUP BY ALL HAVING count(*) >= 20 ORDER BY 1, 2""",
}


def save_queries():
    out = {}
    folder = VERIFY_DIR / "queries"
    folder.mkdir(parents=True, exist_ok=True)
    for name, sql in QUERIES.items():
        (folder / f"{name}.sql").write_text(sql + "\n", encoding="utf-8")
        rows = query(sql)
        out[name] = rows
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            if rows:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
    return out


def metric(result, metric_id):
    return result.metric(metric_id)


def main():
    VERIFY_DIR.mkdir(parents=True, exist_ok=True)
    q = save_queries()
    before = json.loads((VERIFY_DIR / "EV-D-BEFORE.json").read_text(encoding="utf-8")) if (VERIFY_DIR / "EV-D-BEFORE.json").exists() else {}
    ev = {"before": before}

    # ---- Topic D
    kpis = run_analysis("pump_kpis", F)
    kpis_full = run_analysis("pump_kpis", FULL, **ALL)
    ev["D_K"] = {m.id: m.value for m in kpis.headline}
    ev["D_K_labels"] = {m.id: m.label for m in kpis.headline}
    ev["D_K_full"] = {m.id: m.value for m in kpis_full.headline}
    status = run_analysis("exercise_status", F)
    status_all = run_analysis("exercise_status", F, asset_group="all")
    ev["readiness"] = status.chart_hint["readiness"]
    ev["status_counts_all"] = Counter(r["status"] for r in status_all.data)
    ev["status_counts_policy"] = {p: dict(Counter(r["status"] for r in run_analysis("exercise_status", F, asset_group="all", policy=p).data)) for p in (30, 90, 365)}
    trend = run_analysis("run_length_trend", F)
    ev["trend_rows"] = [r for r in trend.data if r["kind"] == "trend"]
    daily = run_analysis("pump_daily", F)
    ev["change_points"] = daily.chart_hint["points"]
    ev["D_S4"] = {m.id: m.value for m in daily.headline}
    cycles = run_analysis("short_cycles", F)
    ev["D_S1"] = {**{m.id: m.value for m in cycles.headline}, "basis": cycles.chart_hint["basis"], "sensitivity": cycles.chart_hint["sensitivity"],
                  "anomaly_sensitivity": cycles.chart_hint["anomaly_sensitivity"]}
    comparison = run_analysis("cellar_comparison", F)
    ev["D_S3"] = {m.id: m.value for m in comparison.headline}
    history = run_analysis("exercise_history", F, asset_group="all")
    ev["D_S5"] = {m.id: m.value for m in history.headline}
    ev["D_S5_by_asset_type"] = Counter(f"{r['run_type']}" for r in history.data if r["kind"] == "run")
    ev["runs_by_group_type_all_periods"] = Counter(f"{r['asset_group']}|{r['run_type']}" for r in d.runs())
    fan14 = [r for r in run_analysis("exercise_history", F, asset_group="fans").data if r["kind"] == "run" and r["asset"] == "Tube 1 fan 14"]
    ev["fan14_runs"] = fan14
    ev["anomalies"] = len(run_analysis("pump_anomalies", F).data)

    # ---- Topic C patch
    after_b = {m.id: m.value for m in run_analysis("outage_kpis", F).headline}
    ev["B_after"] = after_b
    ev["B_after_component"] = run_analysis("outage_kpis", F).chart_hint["longest_silent_component"]
    ev["B_with_maintenance"] = {m.id: m.value for m in run_analysis("outage_kpis", F, include_maintenance=True).headline}
    ev["C_after"] = {m.id: m.value for m in run_analysis("failure_kpis", F).headline}
    ev["C_with_noneq"] = {m.id: m.value for m in run_analysis("failure_kpis", F, include_non_equipment=True).headline}
    ev["C_with_maintenance"] = {m.id: m.value for m in run_analysis("failure_kpis", F, include_maintenance=True).headline}
    heat = run_analysis("failure_heatmap", F).data
    heat_m = run_analysis("failure_heatmap", F, include_maintenance=True).data
    share = lambda rows: sum(r["failures_per_week"] for r in rows if r["hour"] == 1) / sum(r["failures_per_week"] for r in rows) * 100
    ev["C_C4_0100"] = {"round 3": before.get("C_C4_0100_share_pct"), "round 4 default": share(heat), "round 4 with maintenance": share(heat_m)}
    ev["relapses_after"] = run_analysis("relapses", F).n
    recovery = se.recovery_period()
    ev["recovery"] = {"proposal_s": recovery["proposal_s"], "valley_s": recovery.get("valley_s"), "basis": recovery["basis"], "sensitivity": recovery["sensitivity"]}
    mass = run_analysis("mass_events", F)
    ev["mass_rows"] = mass.data
    ev["mass_label_counts_all"] = Counter(w["label"] for w in se.mass_event_windows()["windows"])
    cas = run_analysis("cascades", F)
    ev["cascades"] = {"k": cas.chart_hint["k"], "basis": cas.chart_hint["basis"], "rows": cas.data}
    pat = run_analysis("pattern_classes", F)
    ev["patterns"] = {"headline": {m.id: m.value for m in pat.headline}, "rows": pat.data, "sensitivity": pat.chart_hint["sensitivity"],
                      "times": pat.chart_hint["scheduled_times"], "parameters": pat.chart_hint["parameters"]}
    cc = run_analysis("common_cause_groups", F)
    ev["common_cause"] = {"headline": {m.id: m.value for m in cc.headline}, "rows": cc.data, "sensitivity": cc.chart_hint["sensitivity"],
                          "groups_07": cc.chart_hint["groups_07"]}
    offenders = run_analysis("repeat_offenders", F)
    ev["offenders"] = {m.id: m.value for m in offenders.headline}
    maint = run_analysis("maintenance_periods", FULL)
    ev["maintenance"] = {"rows": maint.data, "headline": {m.id: m.value for m in maint.headline}}
    ev["maintenance_operational"] = {m.id: m.value for m in run_analysis("maintenance_periods", F).headline}
    sup = run_analysis("suppressed_detectors", F)
    ev["suppressed"] = {"rows": sup.data, "headline": {m.id: m.value for m in sup.headline}}
    pr = run_analysis("priority_ranking", F)
    ev["priority_top15"] = pr.data[:15]
    ev["priority_stability"] = pr.chart_hint["stability"]

    # ---- Two-path checks (function against independent SQL)
    pumps = {r["pump"]: r for r in q["EV-D-Q01-pump-starts"]}
    busiest = {r["cellar"]: r["starts"] for r in q["EV-D-Q02-busiest-day"]}
    months = {r["month"]: r["starts"] for r in q["EV-D-Q03-south-months"]}
    last = {r["asset"]: r["days_to_27_october"] for r in q["EV-D-Q05-standby-last-run"]}
    checks = [
        ("D-K1 full period", ev["D_K_full"]["D-K1"], sum(r["starts"] for r in pumps.values())),
        ("D-K2 north pump 3 run hours (full period)", ev["D_K_full"]["D-K2-north"], pumps["North pump cellar, pump 3"]["closed_run_hours"]),
        ("D-K2 south pump 3 run hours (full period)", ev["D_K_full"]["D-K2-south"], pumps["South pump cellar, pump 3"]["closed_run_hours"]),
        ("D-K6 north 25 October", ev["D_K"]["D-K6-north"], busiest.get("T.81")),
        ("D-K6 south 25 October", ev["D_K"]["D-K6-south"], busiest.get("T.95")),
        ("South starts August", sum(r["starts"] for r in run_analysis("pump_daily", FULL, **ALL).data if r["cellar"] == "South cellar" and r["date"].startswith("2026-08")), months.get("2026-08")),
        ("D-K4 south (days since pump 1 or 2)", ev["D_K"]["D-K4-south"], min(v for k, v in last.items() if k.startswith("South"))),
        ("D-K4 north (days since pump 1 or 2)", ev["D_K"]["D-K4-north"], min(v for k, v in last.items() if k.startswith("North"))),
        ("Cascade 8 July 20:28 tube 1 fans (components)", next((len(w["objects"]) for w in se.cascade_windows()["windows"] if w["id"] == "CA-03"), None),
         next((r["components"] for r in q["EV-CP-Q01-cascade-minutes"] if r["minute_local"] == "2026-07-08 20:28"), None)),
    ]
    rows = [{"check": name, "function": a, "sql": b_, "equal": a is not None and b_ is not None and abs(float(a) - float(b_)) < 1e-6} for name, a, b_ in checks]
    with (VERIFY_DIR / "two_path_checks.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["check", "function", "sql", "equal"])
        writer.writeheader()
        writer.writerows(rows)
    ev["two_path"] = rows
    ev["queries"] = {k: v for k, v in q.items()}
    (VERIFY_DIR / "EV-D-EVIDENCE.json").write_text(json.dumps(ev, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"two_path": rows}, indent=1, default=str))


if __name__ == "__main__":
    main()
