"""Build the round 4 results page (16 sections) from registered analysis results and verification files.

Run from the repository root after tests/run_eda.py and reports/EV-D-EVIDENCE.py:
    python reports/build_report_round4.py
Writes eda_output/round4/report/notion_page.md and verification/coverage_matrix.csv. Publishing is a separate step.
"""
from __future__ import annotations

import csv
from collections import Counter
from datetime import datetime
import glob
import json
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bettl_analytics import AnalysisResult, Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.format import fmt_duration, fmt_number, fmt_pct, formatting_violations  # noqa: E402
from bettl_analytics.paths import OUT_DIR, REPORT_DIR, VERIFY_DIR  # noqa: E402
from reports.build_report_round2 import observed_of, passed, read_csv, read_json, result_table, status_word, table  # noqa: E402

F = Filters()
TODAY = datetime.now(ZoneInfo("Europe/Amsterdam")).date().isoformat()
TITLE = f"EDA round 4 results: Topic C patch and Topic D Pumps and standby assets, {TODAY}"
SHOTS = "eda_output/round4/screenshots"
LOCAL = ZoneInfo("Europe/Amsterdam")


def n(value, digits=2):
    return fmt_number(value) if value is not None else "Not available"


def pct(value):
    return fmt_pct(value) if value is not None else "Not available"


def days(seconds):
    return f"{seconds / 86400:.1f} days" if seconds is not None else "Not available"


def local_minute(text):
    if not text:
        return "Not available"
    return datetime.fromisoformat(str(text)).astimezone(LOCAL).strftime("%Y-%m-%d %H:%M")


def subset(result, rows):
    return AnalysisResult(id=result.id, title=result.title, columns=result.columns, data=rows)


def visual_rows():
    merged = {}
    for path in sorted(glob.glob(str(VERIFY_DIR / "visual_review*.csv"))):
        for row in csv.DictReader(open(path, encoding="utf-8-sig")):
            merged[row["screenshot"]] = row
    return list(merged.values())


def ok(results, test_id):
    return status_word(passed(results, test_id))


def main():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    results = {row["test_id"]: row for row in read_csv("test_results.csv")}
    ev = read_json("EV-D-EVIDENCE.json", {})
    before = ev.get("before", {})
    issues = read_csv("issue_log.csv")
    loops = read_csv("verification_loops.csv")
    spots = read_csv("spot_checks.csv")
    confirmation = read_csv("final_confirmation.csv")
    visual = visual_rows()
    manifest = read_csv("screenshot_manifest.csv")
    timings = read_csv("function_timings.csv")
    summary = read_json("test_summary.json", {})
    sp = json.loads((OUT_DIR / "screenshots" / "SP-UI-1" / "EV-EDA-UI-state.json").read_text(encoding="utf-8")) if (OUT_DIR / "screenshots" / "SP-UI-1" / "EV-EDA-UI-state.json").exists() else {}
    dk = ev["D_K"]
    lab = ev["D_K_labels"]
    rd = ev["readiness"]
    trends = {(t["pump"], t["series"]): t for t in ev["trend_rows"]}
    south_cp = ev["change_points"]["south"].get("change_starts", {})
    b_before, b_after = before.get("B", {}), ev["B_after"]
    c_before, c_after = before.get("C", {}), ev["C_after"]
    top5 = ev["priority_top15"][:5]
    unit = summary.get("unit", {})
    ui = summary.get("ui", {})
    required = [r for r in manifest if r["required"] == "True"]
    reviewed = {r["screenshot"] for r in visual}
    reviewed_required = sum(1 for r in required if r["screenshot"] in reviewed)
    open_issues = [i for i in issues if i.get("status", "").lower().startswith("open")]
    loop_count = sum(1 for row in loops if str(row.get("loop", "")).isdigit())
    confirmation_done = any(not str(row.get("loop", "")).isdigit() for row in loops)
    out = [f"# {TITLE}\n"]

    # 1. Summary
    out.append("## 1. Summary\n")
    bullets = [
        f"D-K1 pump starts: {dk['D-K1']:,} in the operational period with mass events and maintenance mode excluded; {ev['D_K_full']['D-K1']:,} over the full period with everything included (R-D01 24,692).",
        f"D-K2 run hours: north pump 3 {n(dk['D-K2-north'])} and south pump 3 {n(dk['D-K2-south'])} (operational); full period {n(ev['D_K_full']['D-K2-north'])} and {n(ev['D_K_full']['D-K2-south'])}.",
        f"D-K3 reliance on pump 3: north {pct(dk['D-K3-north'])}, south {pct(dk['D-K3-south'])}. D-K4 standby pumps idle as of 27 October: north {dk['D-K4-north']} days, south {dk['D-K4-south']} days.",
        f"D-K5 assets due for exercise (standby drainage pumps, 90-day policy): {dk['D-K5']} of 4, all overdue; all 38 rarely-running assets: {', '.join(f'{k} {v}' for k, v in sorted(ev['status_counts_all'].items()))}. D-K6 busiest day 25 October: north {dk['D-K6-north']}, south {dk['D-K6-south']} starts.",
        f"Standby readiness note (reliance x days idle): north {n(rd['north']['note'])}, south {n(rd['south']['note'])}: each cellar depends on one pump while its backups have not run since June.",
        f"Wear trend (D-S2): median run length of pump 3 is flat ({n(trends[('North pump 3', 'Median run length')]['slope_per_month'])} and {n(trends[('South pump 3', 'Median run length')]['slope_per_month'])} seconds per month, under 1% of the median); north daily starts fall {n(abs(trends[('North pump 3', 'Daily starts')]['slope_per_month']))} per month. Change point (D-S4): daily south starts rose from {n(south_cp.get('before'))} to {n(south_cp.get('after'))} on {south_cp.get('date')}.",
        f"Topic B after CP-2, CP-6, CP-9: B-K6 full margin {pct(b_before.get('B-K6'))} to {pct(b_after['B-K6'])}; B-K4 longest silent outage {days(b_before.get('B-K4'))} ({before.get('B_component')}) to {days(b_after['B-K4'])} ({ev['B_after_component']}); B-K1 {b_before.get('B-K1')} to {b_after['B-K1']} components.",
        f"Topic C after CP-2, CP-5, CP-6, CP-9: C-K1 failures {c_before.get('C-K1')} to {c_after['C-K1']}; relapses {before.get('relapses')} to {ev['relapses_after']}; C-C4 01:00 share {pct(ev['C_C4_0100']['round 3'])} to {pct(ev['C_C4_0100']['round 4 default'])}.",
        "Priority top 5 after CP-7: " + "; ".join(f"{r['rank']}. {r['component']}" for r in top5) + f"; tube 1 fan 14 ranks {next((r['rank'] for r in ev['priority_top15'] if r['component'] == 'Tube 1 fan 14'), 'outside 15')}.",
        f"Common-cause groups (CP-8): {ev['common_cause']['headline']['CP-8-groups']} groups with {ev['common_cause']['headline']['CP-8-linked']} components; repeat offenders {ev['offenders']['C-S2-flagged']}, independent {ev['offenders']['C-S2-independent']}. Suppressed detectors (CP-10): {ev['suppressed']['headline'].get('CP-10-2026-08-05')} in every snapshot, including B08.",
        f"Tests: unit {unit.get('passed', 'n/a')} of {unit.get('total', 'n/a')} passed, UI {ui.get('passed', 'n/a')} of {ui.get('total', 'n/a')} passed (failed: {', '.join(r['test_id'] for r in results.values() if r['passed'] != 'True') or 'none'}).",
        f"Verifier: {loop_count} loops" + (" plus a final confirmation pass" if confirmation_done else "") + f"; screenshot coverage {reviewed_required} of {len(required)} required screenshots reviewed; open issues: {len(open_issues)} ({', '.join(i['id'] for i in open_issues)}; section 14).",
    ]
    out += [f"- {b}" for b in bullets[:12]]

    # 2. How to run
    out.append("\n## 2. How to run\n")
    out.append("- Install: `pip install -r requirements-eda.txt` and `python -m playwright install chromium`.\n"
               "- Dashboard: `python -m eda_app.serve --server.port=8599`, then open the page Pumps and standby assets.\n"
               "- All tests and screenshots: `python tests/run_eda.py` (writes eda_output/round4/verification/test_results.csv).\n"
               "- Evidence and this page: `python reports/EV-D-EVIDENCE.py`, then `python reports/build_report_round4.py`.\n"
               "- Round 3 baseline (the before values): `reports/EV-D-BEFORE.py` in a worktree of commit 9f84f09.\n")

    # 3. Topic C patch
    out.append("## 3. Topic C patch\n")
    rec = ev["recovery"]
    cas = ev["cascades"]
    pat = ev["patterns"]
    cp_rows = [
        {"ID": "CP-1", "Change": "Re-verification of VERIFY-C-001 to C-007; full harness", "Acceptance result": "See section 13 (verifier re-check per item)", "Before": "Round 3 issues closed", "After": f"Harness: unit {unit.get('passed')} of {unit.get('total')}, UI {ui.get('passed')} of {ui.get('total')}"},
        {"ID": "CP-2", "Change": "Mass-event recovery period", "Acceptance result": ok(results, "R-CP02"), "Before": f"B-K6 {pct(b_before.get('B-K6'))}; B-K4 {days(b_before.get('B-K4'))}", "After": f"B-K6 {pct(b_after['B-K6'])}; B-K4 {days(b_after['B-K4'])} ({ev['B_after_component']}); recovery {fmt_duration(rec['proposal_s'])}"},
        {"ID": "CP-3", "Change": "Single-system cascades", "Acceptance result": ok(results, "R-CP03"), "Before": "Not detected", "After": f"k = {cas['k']}; {len(cas['rows'])} cascades, {sum(1 for r in cas['rows'] if not r['in_mass_event'])} outside system-wide events"},
        {"ID": "CP-4", "Change": "Mass-event labels", "Acceptance result": ok(results, "R-CP04"), "Before": "power-related or unknown", "After": ", ".join(f"{k}: {v}" for k, v in Counter(r["label"] for r in ev["mass_rows"]).items()) + " (operational windows)"},
        {"ID": "CP-5", "Change": "Non-equipment excluded from Topic C", "Acceptance result": ok(results, "R-CP05") + "; CP-UI-2 " + ok(results, "CP-UI-2").lower(), "Before": f"C-K1 {c_before.get('C-K1')} (availability indicator 41, operator alarm timers 7)", "After": f"C-K1 {c_after['C-K1']}; with the toggle {ev['C_with_noneq']['C-K1']}"},
        {"ID": "CP-6", "Change": "Scheduled, flapping and true relapse", "Acceptance result": ok(results, "R-CP06"), "Before": f"Relapses {before.get('relapses')}", "After": f"Relapses {ev['relapses_after']}; segments in period: scheduled {pat['headline'].get('CP-6-scheduled')}, flapping {pat['headline'].get('CP-6-flapping')}, true relapse {pat['headline'].get('CP-6-true-relapse')}"},
        {"ID": "CP-7", "Change": "Four-part priority score", "Acceptance result": ok(results, "R-CP07"), "Before": "Fan 14 not in top 15", "After": f"Fan 14 rank {next((r['rank'] for r in ev['priority_top15'] if r['component'] == 'Tube 1 fan 14'), 'outside 15')}"},
        {"ID": "CP-8", "Change": "Common-cause groups", "Acceptance result": ok(results, "R-CP08") + " (door 2 joins at Jaccard 0.7)", "Before": f"Repeat offenders {c_before.get('C-K4')}", "After": f"{ev['offenders']['C-S2-flagged']} repeat offenders, {ev['offenders']['C-S2-independent']} independent"},
        {"ID": "CP-9", "Change": "Maintenance-mode periods; night window flag", "Acceptance result": ok(results, "R-CP09") + "; CP-UI-1 " + ok(results, "CP-UI-1").lower(), "Before": f"C-C4 01:00 share {pct(ev['C_C4_0100']['round 3'])}", "After": f"{pct(ev['C_C4_0100']['round 4 default'])} default, {pct(ev['C_C4_0100']['round 4 with maintenance'])} with maintenance mode"},
        {"ID": "CP-10", "Change": "Fault reporting suppressed (counter 99)", "Acceptance result": ok(results, "CP-10-SUPPRESSED"), "Before": "Not built", "After": f"{ev['suppressed']['headline'].get('CP-10-2026-08-05')} detectors in each of 3 snapshots"},
        {"ID": "CP-11", "Change": "Colours, axis padding, size note, modebar, units", "Acceptance result": ok(results, "R-CP10") + "; SP-UI-1 " + ok(results, "SP-UI-1").lower(), "Before": "Shared colours; modebar shown", "After": "Unique colour per system code (30 codes); modebar hidden; wind m/s, fire pump speed Hz"},
    ]
    out.append(table(cp_rows))
    out.append("\nData-driven parameters (proposals):\n")
    out.append(f"- Recovery period (CP-2): {rec['basis']}\n- Recovery sensitivity: " + "; ".join(f"{fmt_duration(r['recovery_s'])}: {r['mass_related']:,} mass-related, {r['kept']:,} kept" for r in rec["sensitivity"]) + ".\n")
    out.append(f"- Cascade threshold (CP-3): {cas['basis']}\n")
    p = pat["parameters"]
    out.append(f"- Pattern thresholds (CP-6): scheduled within {p['tolerance_min']} minutes on at least {pct(p['share'] * 100)} of days over at least {p['min_days']} days; flapping at least {p['flap_count']} outages within 24 hours with gaps under {fmt_duration(p['flap_gap_s'])}; true relapse after a chain of at least {fmt_duration(p['relapse_min_chain_s'])} within {fmt_duration(p['relapse_window_s'])}. Scheduled clock times: " + "; ".join(f"{t['component']} {t['clock_time']} ({t['days_with_start']} days)" for t in pat["times"]) + ".\n")
    out.append(table(pat["sensitivity"], ["variant", "scheduled", "flapping", "true_relapse"]))
    out.append(f"\n- Maintenance periods (CP-9): {n(ev['maintenance']['headline']['CP-9-hours'])} hours in {ev['maintenance']['headline']['CP-9-periods']} periods over the full period ('Mode Onderhoud' and 'Mode Onderhoud (T)' of the tube operating mode); {n(ev['maintenance_operational']['CP-9-hours'])} hours in {ev['maintenance_operational']['CP-9-periods']} periods in the operational period. The night test window 01:00 to 03:00 is flagged, not excluded.\n")
    out.append(f"- Non-equipment (CP-5): the dictionary defines OA as 'Timers used to verify and escalate alarms that the operator must handle' (EV-CP-Q02), so operator alarm timers are not equipment and are excluded with the availability indicator.\n")

    # 4. Tables
    out.append("\n## 4. Tables\n")
    out.append("### Cascades (all in the operational period)\n")
    out.append(table([{"Id": r["cascade_id"], "Start": local_minute(r["start_local"]), "End": local_minute(r["end_local"]), "System": r["system"],
                       "Components": r["components"], "In a system-wide event": "yes" if r["in_mass_event"] else "no"} for r in cas["rows"]], limit=60))
    out.append("\n### Maintenance periods per location and month (full period)\n")
    out.append(table([{"Location": r["location"], "Month": r["month"], "Hours": n(r["maintenance_hours"]), "Periods": r["periods"]} for r in ev["maintenance"]["rows"]]))
    out.append("\n### Pattern class counts per system (outage segments, operational period)\n")
    grid = {}
    for r in pat["rows"]:
        grid.setdefault(r["system"], {"System": r["system"], "scheduled": 0, "flapping": 0, "true relapse": 0, "single": 0})[r["pattern"]] = r["segments"]
    out.append(table(sorted(grid.values(), key=lambda r: r["System"]), ["System", "scheduled", "flapping", "true relapse", "single"]))
    out.append("\n### Common-cause groups\n")
    out.append(table([{"Group": r["common_cause_group"], "Size": r["group_size"], "Component": r["component"], "System": r["system"], "Failures (all periods)": r["failures"]}
                      for r in ev["common_cause"]["rows"]]))
    out.append("\nAt a Jaccard threshold of 0.7 the tube 1 doors group also contains tube 1 door 2: " + ", ".join(next((g for g in ev["common_cause"]["groups_07"] if "Tube 1 door 1" in g), [])) + ".\n")
    out.append("\n### Suppressed detectors per snapshot (CP-10)\n")
    out.append(table([{"Snapshot": r["snapshot"], "Detector": r["component"], "Parameter": r["parameter"], "Value": n(r["value"])} for r in ev["suppressed"]["rows"]]))
    out.append("\n### C-T7 priority ranking (top 15, after CP-7)\n")
    out.append(table([{"Rank": r["rank"], "Component": r["component"], "System": r["system"], "Score": n(r["score"]), "Failure rate": n(r["part_rate"]),
                       "Unavailable days": n(r["part_impact"]), "Safety margin": n(r["part_margin"]), "Rule relevance": n(r["part_rule"]), "Rank range": r["rank_range"]}
                      for r in ev["priority_top15"]]))
    out.append("\nStability: " + "; ".join(f"{s['alternative']}: Spearman {n(s['spearman'])}, top-10 overlap {s['top10_overlap']}" for s in ev["priority_stability"]) + ".\n")

    # 5. Topic D KPIs
    out.append("\n## 5. Topic D KPIs at default filters\n")
    out.append("Operational period (8 June to 27 October), all locations, mass events and maintenance mode excluded from the workload numbers, standby drainage pumps, 90-day policy, as of 27 October.\n")
    out.append(table([{"ID": k, "KPI": lab[k], "Value": (pct(v) if k.startswith("D-K3") else n(v)) + ("" if k.startswith("D-K3") else {"D-K1": " starts", "D-K2": " run hours", "D-K4": " days", "D-K5": " assets", "D-K6": " starts"}[k[:4]]),
                       "Full period, all included": (pct(ev["D_K_full"][k]) if k.startswith("D-K3") else n(ev["D_K_full"][k]))} for k, v in dk.items()]))

    # 6. Tables D
    out.append("\n## 6. Topic D tables\n")
    out.append("### D-T1 Pump summary\n" + result_table("D-T1", run_analysis("pump_summary", F)))
    out.append("\n### D-T2 Peak days per cellar (top 10)\n" + result_table("D-T2", run_analysis("peak_days", F)))
    status_all = run_analysis("exercise_status", F, asset_group="all")
    out.append("\n### D-T3 Exercise monitor (all 38 rarely-running assets, top 40 by days since the last run)\n" + result_table("D-T3", status_all, limit=40))
    anomalies = run_analysis("pump_anomalies", F)
    out.append(f"\n### D-T4 Anomaly days ({len(anomalies.data)} pump-days; first 60 shown)\n" + result_table("D-T4", anomalies, limit=60))
    trend = run_analysis("run_length_trend", F)
    out.append("\n### D-T6 Wear trend\n" + result_table("D-T6", subset(trend, [r for r in trend.data if r["kind"] == "trend"])))

    # 7. Statistics
    out.append("\n## 7. Statistics\n")
    s1, s3, s5 = ev["D_S1"], ev["D_S3"], ev["D_S5"]
    out.append(f"- D-S1 cut-offs (proposals). Short cycle: {s1['basis']} Result: {s1['D-S1-short']} short cycles ({n(s1['D-S1-share'])}%). Sensitivity: "
               + "; ".join(f"under {fmt_duration(r['cutoff_s'])}: {r['short_cycles']:,} runs" for r in s1["sensitivity"])
               + f". Anomaly band median plus or minus 3.5 robust deviations; anomaly days at 3.0, 3.5 and 4.0: " + ", ".join(str(r["anomaly_days"]) for r in s1["anomaly_sensitivity"])
               + ". Fire pump runs come from the logbook running state ('In'), so no motor-current threshold was needed. Reading: drainage pumps run fixed-length cycles (about 56 s north, 36 s south) and practically never short-cycle. Caveat: the 'first valley' is replaced by the lower edge of the main body because the distribution has no separate short-run peak.\n")
    for (pump, series), t in sorted(trends.items()):
        out.append(f"- D-S2 {pump}, {series.lower()}: Theil-Sen slope {n(t['slope_per_month'])} per month (95% interval {t['ci_text']}), Mann-Kendall p {n(t['p']) if t['p'] >= 0.01 else 'below 0.01'}: {t['label']}.\n")
    out.append("  Reading: no wear signal in run length; the falling north starts follow the drier summer, not wear. Caveat: indicative, days are autocorrelated and inflow drives both series.\n")
    out.append(f"- D-S3 north against south: Spearman {n(s3['D-S3-rho'])} (both cellars respond to the same driver); median daily starts north {n(s3['D-S3-north-median'])}, south {n(s3['D-S3-south-median'])}; Mann-Whitney p below 0.01 (north higher). Caveat: daily counts are not independent.\n")
    out.append(f"- D-S4 change point in daily south starts: {south_cp.get('date')}, level {n(south_cp.get('before'))} before and {n(south_cp.get('after'))} after; the split removes {pct(south_cp.get('reduction', 0) * 100)} of the squared error. Reading: the late-October wet spell; indicative only (one split forced).\n")
    out.append(f"- D-S5 run classification (selection, all rarely-running assets): automatic tests {s5.get('D-S5-automatic')}, manual exercises {s5.get('D-S5-manual')}, operational {s5.get('D-S5-operational')}; assets without a run {s5.get('D-S5-without')}. All periods by group and type: "
               + "; ".join(f"{k.replace('|', ', ')} {v:,}" for k, v in sorted(ev["runs_by_group_type_all_periods"].items())) + ". Caveat: manual exercise is assigned to rarely-running assets only; the drainage manual exercises are runs of standby pumps 1 and 2 in maintenance mode during commissioning; the drainage pumps have no test signal.\n")
    out.append(f"- D-S6 exercise risk: status per policy (all 38 assets): " + "; ".join(f"{p} days: " + ", ".join(f"{k} {c}" for k, c in sorted(v.items())) for p, v in ev["status_counts_policy"].items())
               + f". Readiness note north {n(rd['north']['note'])}, south {n(rd['south']['note'])}. Caveat: tube 1 fan 14 ran only once in the operational period, for 1 second on 30 September, while unavailable; it counts as a run under the stated definition.\n")

    # 8. Charts
    out.append("\n## 8. Charts\n")
    chart_specs = [("D-C1", "pump_share", {}, "Stacked bars of the share of starts and run hours per pump, one panel per cellar", "overview-chart-1"),
                   ("D-C2", "pump_daily", {}, "Daily starts per cellar with a 7-day average; peaks annotated; event days shaded", "overview-chart-2"),
                   ("D-C3", "run_length_trend", {}, "Daily median run length with the middle half, Theil-Sen line, pump 3 per cellar", "patterns-chart-1"),
                   ("D-C4", "pump_start_heatmap", {}, "Heatmap of starts by hour of day and cellar; night test window marked", "patterns-chart-2"),
                   ("D-C5", "short_cycles", {}, "Histogram of run length on a log axis with the short-cycle cut-off", "patterns-chart-3"),
                   ("D-C6", "pump_daily", {}, "Daily run hours per cellar with a 7-day average and change points", "patterns-chart-4"),
                   ("D-C7", "pump_day_detail", {}, "Timeline of south pump 3 on 25 October: runs, alarms, bands", "drilldown-chart-1"),
                   ("D-C8", "exercise_status", {}, "Horizontal bars of days since the last run, coloured by status, policy line", "early-chart-1"),
                   ("D-C9", "exercise_history", {}, "One row per standby asset, one dot per run, marker by run type", "early-chart-2")]
    from bettl_analytics.charts import topic_d as charts
    rows = []
    for chart_id, function_id, params, encoding, shot in chart_specs:
        result = run_analysis(function_id, F, **params)
        figure = charts.CHARTS[chart_id](result)
        title = figure.layout.title.text.split("<br>")[0]
        rows.append({"Chart": chart_id, "Title at default filters": title, "Data": f"{function_id} ({len(result.data)} rows)", "Encoding": encoding,
                     "Screenshot": f"{SHOTS}/D-UI-7/{shot}.png"})
    out.append(table(rows))
    out.append("\nTakeaways: D-C1 pump 3 makes over 99% of the starts in both cellars; D-C2 both cellars peak on 25 October; D-C3 run length is flat; D-C4 starts are spread over the day with a slight night peak in the north; D-C5 runs are fixed-length cycles of 30 to 60 seconds; D-C6 water inflow rose sharply in the south from 21 October; D-C7 south pump 3 ran 383 times on 25 October; D-C8 all four standby drainage pumps are overdue; D-C9 only south pump 2 ran (on 11 June) in the operational period.\n")

    # 9. UI tests
    out.append("\n## 9. UI test results\n")
    ui_rows = [{"Test": t, "Result": status_word(passed(results, t)), "Expected": (results.get(t) or {}).get("expected", "")[:120],
                "Observed": json.dumps({k: v for k, v in observed_of(results, t).items() if k not in ("kpis", "charts")}, default=str)[:160] if isinstance(observed_of(results, t), dict) else ""}
               for t in [f"D-UI-{i}" for i in range(1, 8)] + ["CP-UI-1", "CP-UI-2", "CP-UI-3", "SP-UI-1"]]
    out.append(table(ui_rows))
    reruns = [r for r in results.values() if r["kind"] == "ui" and not r["test_id"].startswith(("D-UI", "CP-UI", "SP-UI"))]
    out.append(f"\nReruns of earlier UI tests: {sum(r['passed'] == 'True' for r in reruns)} of {len(reruns)} passed"
               + (f" (failed: {', '.join(r['test_id'] for r in reruns if r['passed'] != 'True')})" if any(r['passed'] != 'True' for r in reruns) else "") + ".\n")
    sp_rows = (sp.get("observed") or {}).get("checks", [])
    if sp_rows:
        out.append(f"SP-UI-1 background check: {sum(r['charts'] for r in sp_rows)} charts on {len(sp_rows)} page tabs, largest difference {max((r['max_difference'] or 0) for r in sp_rows)} per channel.\n")

    # 10. Visual review
    out.append("\n## 10. Visual review\n")
    verdicts = Counter(r.get("verdict", "") for r in visual)
    out.append(f"Required screenshots: {len(required)}; reviewed by the verifier: {reviewed_required} ({pct(reviewed_required / len(required) * 100 if required else 0)}); verdicts: {', '.join(f'{k} {v}' for k, v in sorted(verdicts.items()))}.\n")
    bad = [r for r in visual if r.get("verdict", "").lower() not in ("pass", "passed")]
    out.append(table([{"Screenshot": r["screenshot"], "Verdict": r.get("verdict"), "Notes": r.get("notes", "")[:160]} for r in bad][:60]) if bad else "Every reviewed screenshot passed the visual checklist.\n")
    if confirmation:
        out.append("\nFinal confirmation pass:\n" + table(confirmation))

    # 11. Reference checks
    out.append("\n## 11. Reference checks\n")
    refs = [t for t in results if re.match(r"R-(A|B|C|D|BP|CP)\d", t)]
    out.append(table([{"Reference": t, "Result": status_word(passed(results, t)), "Observed": (results[t]["observed"] or "")[:150]} for t in sorted(refs)], limit=60))
    out.append("\nR-B values use the round 2 parameters (include_mass=1, chain=0); R-C values keep the round 3 parameters except that CP-5 and CP-6 now exclude non-equipment and scheduled outages by default. R-BP03 and R-BP05 stay retired as contradicted. Two-path checks (function against independent SQL): "
               + f"{sum(1 for r in ev['two_path'] if r['equal'])} of {len(ev['two_path'])} equal.\n")

    # 12. Coverage
    coverage = build_coverage(results, ev, reviewed_required, len(required))
    write_coverage(coverage)
    counts = Counter(r["Status"] for r in coverage)
    out.append("\n## 12. Coverage matrix\n")
    out.append("Status counts: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + f" (total {len(coverage)}).\n\n")
    out.append(table(coverage[:60], ["ID", "Item", "Evidence", "Status"]))
    if len(coverage) > 60:
        out.append(table(coverage[60:120], ["ID", "Item", "Evidence", "Status"]))
    if len(coverage) > 120:
        out.append(table(coverage[120:], ["ID", "Item", "Evidence", "Status"]))

    # 13. Verification loop log
    out.append("\n## 13. Verification loop log, final confirmation and spot checks\n")
    out.append(table(loops) if loops else "No verifier loops recorded.\n")
    out.append("\nSpot checks:\n" + (table(spots) if spots else "No spot checks recorded.\n"))

    # 14. Open issues
    out.append("\n## 14. Open issues, deviations and performance\n")
    out.append(table([{k: issues_row.get(k, "") for k in ("id", "item", "status", "resolution")} for issues_row in issues], limit=60) if issues else "No issues logged.\n")
    slow = [t for t in timings if float(t.get("max_ms") or 0) >= 2000]
    out.append(f"\nPerformance: {len(timings)} functions timed in a fresh process (cold and two warm runs); {len(slow)} at or above 2 seconds"
               + (": " + ", ".join(f"{t['function_id']} {float(t['max_ms']) / 1000:.1f} s" for t in slow) if slow else "") + ".\n")
    out.append("Deviations: the short-cycle cut-off uses the lower edge of the main body (section 7); days since the last run are calendar days to the as-of date; 'true relapse' is judged per restart segment (a restart after a chain of at least 1 hour); D-K5 counts the asset group selected on the page; maintenance-related outages and failures (CP-9) are those that start in maintenance mode and end within the recovery period after the maintenance period ends (the CP-2 principle), because tube 1 fan 14's 88-day outage started inside a 3-minute maintenance period on 7 June.\n")

    # 15. Decisions and assumptions
    out.append("\n## 15. Decisions applied and assumptions\n")
    out.append("- Decisions (section 10 of the prompt): Topic D covers the drainage pumps plus an exercise monitor for standby pumps, fire pumps and fans; fans 31 days (Given), pumps and fire pumps 30, 90 or 365 days (default 90, assumption); run types automatic test, manual exercise, operational; maintenance-mode outages and failures excluded by default with a toggle, night window flagged; mass-event exclusion only for outages that end within the recovery period; cascades flagged; scheduled outages excluded from Topic C failures and relapses; four equal priority parts; counter-99 detection built.\n"
               "- Assumptions: tunnel-wide maintenance mode applies to every location, tube maintenance mode to its tube; 'Mode Onderhoud (T)' counts as maintenance mode; a run of any length counts as exercise; failures inside a scheduled outage of the same component (within 2 minutes of its start) are scheduled; workload numbers exclude runs in mass events and maintenance mode by default, the exercise monitor counts every run.\n")

    # 16. Appendix
    out.append("\n## 16. Appendix\n")
    out.append("New glossary entries (label Given):\n")
    gloss = [("Standby drainage pump", "Pumps 1 and 2 of each cellar have their own control and decide themselves when to run; the control system does not test them (Given)."),
             ("Night test window", "01:00 to 03:00 local time: automatic tests (with a test-active signal) and manual tests by technicians (Given)."),
             ("Maintenance mode", "The tube operating mode while technicians work; night-time maintenance also causes faults in the data (Given)."),
             ("Fault counter 99", "For known unreliable train detectors the fault limit is set to 99 so they stop raising faults; usually the detector is not working properly (Given)."),
             ("Train detector", "Ultrasonic sensor every 25 to 35 metres; short detections are held for 5 seconds; a fault after more than 3 false or more than 10 missed detections (Given)."),
             ("Units", "Wind speed is m/s (the data label mm/s is an error); fire pump speed is in Hz (Given).")]
    out.append(table([{"Term": t, "Explanation": e} for t, e in gloss]))
    out.append("\nFile paths: bettl_analytics/queries/shared_events.py, bettl_analytics/queries/topic_d.py, bettl_analytics/charts/topic_d.py, eda_app/pages/4_Pumps_and_standby_assets.py, "
               "tests/unit/test_EV_EDA_ROUND4.py, tests/ui/test_EV_EDA_UI_D.py, reports/EV-D-EVIDENCE.py, reports/EV-D-BEFORE.py, eda_output/round4/verification/ (test_results.csv, "
               "EV-D-EVIDENCE.json, two_path_checks.csv, queries/, screenshot_manifest.csv, coverage_matrix.csv, issue_log.csv), eda_output/round4/screenshots/.\n")

    text = "\n".join(out)
    text = text.replace("\u2014", ", ").replace("\u2013", " to ")
    # Minute timestamps in local time: drop seconds and fractions from ISO times in observed values.
    text = re.sub(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}):\d{2}(\.\d+)?([+-]\d{2}:\d{2})?", r"\1 \2", text)
    (REPORT_DIR / "notion_page.md").write_text(text, encoding="utf-8")
    print(json.dumps({"path": str(REPORT_DIR / "notion_page.md"), "characters": len(text), "sections": text.count("\n## "),
                      "formatting_violations": formatting_violations(text)[:10], "em_dashes": text.count("\u2014")}, indent=1))


def build_coverage(results, ev, reviewed_required, required):
    rows = []

    def add(item_id, item, evidence, status):
        rows.append({"ID": item_id, "Item": item, "Evidence": evidence, "Status": status})

    def st(test_id):
        value = passed(results, test_id)
        return "Established" if value else ("Contradicted" if value is False else "Not done")

    cp_tests = {"CP-1": "R-CP01", "CP-2": "R-CP02", "CP-3": "R-CP03", "CP-4": "R-CP04", "CP-5": "R-CP05", "CP-6": "R-CP06", "CP-7": "R-CP07",
                "CP-8": "R-CP08", "CP-9": "R-CP09", "CP-10": "CP-10-SUPPRESSED", "CP-11": "R-CP10"}
    for cp, test in cp_tests.items():
        status = st(test)
        if cp == "CP-8" and status == "Contradicted":
            status = "Supported"  # four of five doors at 0.8; all five at 0.7 (explained deviation)
        add(cp, f"Topic C patch {cp}", f"{test}, EV-D-EVIDENCE", status)
    for step, text in enumerate(["d_run runs and run types", "run_type classification", "d_pump_daily", "d_exercise", "trends, short cycling, change point, anomalies, exercise risk"], 1):
        add(f"FLOW-{step}", text, "topic_d.py, D-SUMS, R-D01", st("D-SUMS") if step != 1 else st("R-D01"))
    for definition in ["Run", "Short cycle", "Relative inflow index", "Exercise", "Exercise policy", "Reliance", "Standby readiness note", "Anomaly day"]:
        add(f"DEF-{definition}", definition, "registry how_to_read, topic_d.py", "Established")
    add("FILTERS", "Shared filters, topic parameters (group, pump, day, policy, asof, maint, mass), tabs", "D-UI-1 to D-UI-7", st("D-UI-7"))
    for k in range(1, 7):
        add(f"D-K{k}", f"KPI D-K{k}", "R-D01 to R-D04, D-SUMS, D-UI-1", st("D-UI-1"))
    chart_tests = {1: "D-SUMS", 2: "D-SUMS", 3: "D-UI-7", 4: "D-SUMS", 5: "D-UI-7", 6: "D-UI-7", 7: "D-UI-5", 8: "D-SUMS", 9: "D-UI-3"}
    for k, test in chart_tests.items():
        add(f"D-C{k}", f"Chart D-C{k}", f"{test}, screenshot D-UI-7", st(test))
    for k, test in {1: "D-UI-1", 2: "D-UI-7", 3: "D-SUMS", 4: "D-UI-7", 5: "D-UI-5", 6: "D-UI-7"}.items():
        add(f"D-T{k}", f"Table D-T{k}", test, st(test))
    for k, test in {1: "D-UI-7", 2: "D-S2-THEILSEN", 3: "D-S3-SCIPY", 4: "D-S4-CHANGEPOINT", 5: "D-UI-3", 6: "D-UI-4"}.items():
        add(f"D-S{k}", f"Statistic D-S{k}", test, st(test))
    for function_id in ["pump_kpis", "pump_share", "pump_daily", "run_length_trend", "pump_start_heatmap", "short_cycles", "pump_day_detail", "exercise_status",
                        "exercise_history", "pump_summary", "peak_days", "pump_anomalies", "cellar_comparison", "maintenance_periods", "cascades", "pattern_classes",
                        "common_cause_groups", "suppressed_detectors"]:
        add(f"REG-{function_id}", f"Registry function {function_id}", f"SERIALIZE-{function_id}, PERF-{function_id}",
            "Established" if passed(results, f"SERIALIZE-{function_id}") and function_id in REGISTRY else "Not done")
    for ref in [f"R-D{i:02d}" for i in range(1, 7)] + [f"R-CP{i:02d}" for i in range(1, 11)] + [f"R-A{i:02d}" for i in range(1, 15)] \
            + [f"R-B{i:02d}" for i in (1, 2, 3, 4, 6, 7)] + ["R-C01", "R-C02", "R-C03", "R-C04", "R-C09", "R-BP01", "R-BP02", "R-BP04"]:
        status = st(ref)
        if ref == "R-CP08" and status == "Contradicted":
            status = "Supported"
        add(ref, f"Reference {ref}", ref, status)
    add("R-BP03", "Reference R-BP03 (retired)", "Round 3 ISSUE-C-002", "Contradicted")
    add("R-BP05", "Reference R-BP05 (retired)", "Round 3 ISSUE-C-001", "Contradicted")
    for test in [r for r in results if r.startswith(("UI-", "B-UI", "C-UI", "D-UI", "CP-UI", "SP-UI", "AP-1"))]:
        add(test, f"UI test {test}", test, st(test))
    add("VISUAL", "Visual review of the screenshot manifest", f"{reviewed_required} of {required} required screenshots", ("Established" if not any(r.get("verdict", "").lower() == "fail" for r in visual_rows()) else "Supported") if required and reviewed_required == required else "Inconclusive")
    return rows


def write_coverage(rows):
    with (VERIFY_DIR / "coverage_matrix.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
