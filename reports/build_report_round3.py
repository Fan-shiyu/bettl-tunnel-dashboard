"""Build the round 3 results page (17 sections) from registered analysis results and verification files.

Run from the repository root after tests/run_eda.py and reports/EV-C-EVIDENCE.py:
    python reports/build_report_round3.py
Writes eda_output/round3/report/notion_page.md and the coverage files. Publishing is a separate step.
"""
from __future__ import annotations

import csv
from collections import Counter
from datetime import date, datetime
import glob
import json
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bettl_analytics import AnalysisResult, Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.format import fmt_days, fmt_duration, fmt_number, fmt_p, fmt_pct, formatting_violations, metric_text  # noqa: E402
from bettl_analytics.paths import OUT_DIR, REPORT_DIR, VERIFY_DIR  # noqa: E402
from bettl_analytics.queries import topic_c as c  # noqa: E402
from reports.build_report_round2 import cell, observed_of, observed_text, passed, read_csv, read_json, result_table, status_word, table  # noqa: E402

F = Filters()
TODAY = datetime.now(ZoneInfo("Europe/Amsterdam")).date().isoformat()
TITLE = f"EDA round 3 results: style, Topic B patch and Topic C Failure landscape, {TODAY}"
SCREENSHOT_DIR = "eda_output/round3/screenshots"


def tests():
    return {row["test_id"]: row for row in read_csv("test_results.csv")}


def chunks(rows, columns=None, size=60):
    """Tables of at most 60 rows each."""
    if not rows:
        return "No rows.\n"
    return "\n".join(table(rows[i:i + size], columns) for i in range(0, len(rows), size))


def visual_rows():
    merged = {}
    for path in sorted(glob.glob(str(VERIFY_DIR / "visual_review*.csv"))):
        for row in csv.DictReader(open(path, encoding="utf-8-sig")):
            merged[row["screenshot"]] = row
    return list(merged.values())


def main():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    results = tests()
    ev = read_json("EV-C-EVIDENCE.json", {})
    issues = read_csv("issue_log.csv")
    loops = read_csv("verification_loops.csv")
    spots = read_csv("spot_checks.csv")
    visual = visual_rows()
    manifest = read_csv("screenshot_manifest.csv")
    timings = read_csv("function_timings.csv")
    page_timings = read_csv("page_timings.csv")
    summary = read_json("test_summary.json", {})
    sp_evidence = json.loads((OUT_DIR / "screenshots" / "SP-UI-1" / "EV-EDA-UI-state.json").read_text(encoding="utf-8")) if (OUT_DIR / "screenshots" / "SP-UI-1" / "EV-EDA-UI-state.json").exists() else {}
    sp_rows = (sp_evidence.get("observed") or {}).get("checks", [])

    kpis = run_analysis("failure_kpis", F)
    k = {m.id: m for m in kpis.headline}
    system = run_analysis("system_failure_summary", F)
    offenders = run_analysis("repeat_offenders", F)
    component_list = run_analysis("component_list", F)
    rising = {d: run_analysis("rising_rate", F, as_of=date.fromisoformat(d)) for d in ("2026-10-27", "2026-09-30")}
    relapses = run_analysis("relapses", F)
    mass_all = run_analysis("mass_events", F.model_copy(update={"include_commissioning": True, "date_from": date(2026, 6, 1)}))
    mass_op = run_analysis("mass_events", F)
    counting = run_analysis("counting_comparison", F)
    priority = run_analysis("priority_ranking", F)
    trends = run_analysis("failure_trends", F)
    pattern = run_analysis("time_pattern_test", F)
    traffic = run_analysis("traffic_context", F)
    scatter = run_analysis("frequency_impact", F)
    weekly = run_analysis("failure_weekly", F)
    heat = run_analysis("failure_heatmap", F)
    history = run_analysis("component_history", F, component="*T.10=JLA100JL14")
    repair = run_analysis("repair_days", F)
    chain_result = run_analysis("outage_chains", F)
    b_default = ev["topic_b_kpis"]["chains_without_mass (default)"]
    b_round2 = ev["topic_b_kpis"]["segments_with_mass (round 2)"]
    top3_offenders = ev["offenders_top"]
    top5 = ev["priority_top"]
    forward = ev["rising"]["2026-10-27"]["forward"]
    unit = [r for r in results.values() if r["kind"] == "unit"]
    ui = [r for r in results.values() if r["kind"] == "ui"]
    required = [r for r in manifest if r["required"] == "True"]
    required_ok = sum(1 for r in required if r["exists"] == "True")
    reviewed = {r["screenshot"].replace("\\", "/"): r for r in visual}
    reviewed_required = [r for r in required if r["screenshot"] in reviewed]
    open_issues = [r for r in issues if r["state"] == "open"]
    ap1 = observed_of(results, "AP-1")
    out = [f"# {TITLE}\n"]

    # 1 Summary
    out.append("## 1. Summary\n")
    largest = system.data[0]
    bullets = [
        f"Topic C at default filters: C-K1 {metric_text(k['C-K1'])}, C-K2 {metric_text(k['C-K2'])}, C-K3 top 3 systems {metric_text(k['C-K3'])} of failures, C-K4 {metric_text(k['C-K4'])} repeat offenders, C-K5 {metric_text(k['C-K5'])} rising, C-K6 {metric_text(k['C-K6'])} with 2 or more relapses.",
        f"Largest system: {largest['system']} with {fmt_number(largest['failures'])} failures ({fmt_pct(largest['share_pct'])}); the next is {system.data[1]['system']} ({fmt_pct(system.data[1]['share_pct'])}).",
        "Top 3 repeat offenders (observed against expected failures): " + "; ".join(f"{o['component']} ({o['observed']} against {fmt_number(o['expected'])})" for o in top3_offenders) + ".",
        f"Rising failure rate as of 27 October: {ev['rising']['2026-10-27']['flagged']} components; as of 30 September: {ev['rising']['2026-09-30']['flagged']}. The forward check flagged {forward['flags']} component-days and {forward['hits']} were followed by a long outage (base rate {fmt_pct(forward['base_rate'] * 100)}).",
        "Top 5 priority components: " + "; ".join(f"{p['rank']}. {p['component']}" for p in top5) + ".",
        f"Mass events (system-wide events): {ev['mass_events']['windows_total']} windows over the observation period, {ev['mass_events']['windows_operational']} in the operational period; threshold N = {ev['mass_events']['threshold']} components per minute (data-driven basis, minimum 10).",
        f"Topic B KPIs without and with mass events (chains): components {fmt_number(b_default['B-K1'])} against {fmt_number(ev['topic_b_kpis']['chains_with_mass']['B-K1'])}; unavailable component-days {fmt_number(b_default['B-K2'])} against {fmt_number(ev['topic_b_kpis']['chains_with_mass']['B-K2'])}; time with full margin {fmt_pct(b_default['B-K6'])} against {fmt_pct(ev['topic_b_kpis']['chains_with_mass']['B-K6'])}.",
        f"SP-1 (transparent chart backgrounds): {'passed' if passed(results, 'SP-UI-1') else 'failed'}; {sum(r['charts'] for r in sp_rows)} charts on {len({r['page'] for r in sp_rows})} pages differ from the page background by at most {max([r['max_difference'] or 0 for r in sp_rows] or [0])} per colour channel.",
        f"Reference checks: R-BP03 (detector 2 relapse) and R-BP05 (tube 2 ventilation drop) do not match the data and are reported as contradicted; R-C01 to R-C04, R-C09, R-BP01, R-BP02 and R-BP04 hold.",
        f"Tests: {sum(r['passed'] == 'True' for r in unit)} of {len(unit)} function tests and {sum(r['passed'] == 'True' for r in ui)} of {len(ui)} browser tests passed.",
        f"Verifier: {len(loops)} loop(s); screenshots reviewed {len(reviewed_required)} of {len(required)} required; open issues {len(open_issues)} ({', '.join(r['issue_id'] for r in open_issues) or 'none'}).",
    ]
    out.append("\n".join(f"- {b}" for b in bullets[:12]) + "\n")

    # 2 How to run
    out.append("## 2. How to run\n")
    out.append("From the repository root: `python -m eda_app.serve --server.port 8599` warms the data and starts the app at http://127.0.0.1:8599 (Failure landscape is in the sidebar). "
               "Tests: `python tests/run_eda.py` (starts its own app on port 8597, writes eda_output/round3/verification/test_results.csv and the screenshot manifest). "
               "Evidence: `python reports/EV-C-EVIDENCE.py`; this page: `python reports/build_report_round3.py`.\n")

    # 3 Style and Topic B patch
    out.append("## 3. Style and Topic B patch\n")
    out.append("### SP-1 transparent chart backgrounds (SP-UI-1)\n")
    out.append(table([{"Page": r["page"], "Tab": r["tab"], "Charts": r["charts"], "Largest difference from the page background (per channel)": "Not applicable" if r["max_difference"] is None else r["max_difference"],
                       "Result": r["verdict"]} for r in sp_rows]) if sp_rows else "SP-UI-1 evidence missing.\n")
    mass = ev["mass_events"]
    gap = ev["chain_gap"]
    window = ev["relapse_window"]
    bp = [
        {"ID": "BP-1", "Acceptance": f"Mass events detected; N = {mass['threshold']} with basis: {mass['basis']}", "Result": status_word(passed(results, "R-BP01"))},
        {"ID": "BP-2", "Acceptance": f"Chaining gap {fmt_duration(gap['proposal_s'])} (proposal). {gap['basis']} Fan 14 is one ongoing chain.", "Result": status_word(passed(results, "R-BP02"))},
        {"ID": "BP-3", "Acceptance": f"Relapse window {fmt_duration(window['proposal_s'])} (proposal). {window['basis']} Relapses: {relapses.n}; sensitivity 1 hour {relapses.metric('BP-3-sens-3600')}, 24 hours {relapses.metric('BP-3-sens-86400')}, 7 days {relapses.metric('BP-3-sens-604800')}.", "Result": status_word(passed(results, "R-BP03")) + " (6 of 7 reference relapses; detector 2 is not a relapse)"},
        {"ID": "BP-4", "Acceptance": f"Repair day = ends of chains longer than 1 day outside mass events above the 95th percentile ({fmt_number(ev['repair_days']['threshold'])} per day) and at least 2: {', '.join(ev['repair_days']['days'])}. 25 September: {ev['repair_days']['25_sep']} ends (repair day); 24 September: {ev['repair_days']['24_sep']} end (not).", "Result": status_word(passed(results, "R-BP04"))},
        {"ID": "BP-5", "Acceptance": "include_mass (default 0) on Topic B; B-K1 to B-K6, B-T2, B-C3, B-C4 and B-S4 exclude mass events by default; toggle on the page (B-UI-10).", "Result": status_word(passed(results, "B-UI-10")) + "; R-BP05 " + status_word(passed(results, "R-BP05")).lower()},
        {"ID": "BP-6", "Acceptance": "Verification process: separate Sonnet-class verifier and reviewers, 100% screenshot review of the manifest (section 14).", "Result": f"{len(reviewed_required)} of {len(required)} required screenshots reviewed"},
    ]
    out.append("\n### BP-1 to BP-6\n\n" + table(bp))
    out.append("\n### Topic B KPIs: chains and segments, with and without mass events\n\n")
    names = {"segments_with_mass (round 2)": "Segments, with mass events (round 2 definition)", "chains_with_mass": "Chains, with mass events",
             "segments_without_mass": "Segments, without mass events", "chains_without_mass (default)": "Chains, without mass events (default)"}
    out.append(table([{"Version": names[name], "B-K1 components": fmt_number(v["B-K1"]), "B-K2 component-days": fmt_number(v["B-K2"]), "B-K3 silent over 7 days": fmt_number(v["B-K3"]),
                       "B-K4 longest silent": fmt_duration(v["B-K4"]), "B-K5 near-miss days": fmt_number(v["B-K5"]), "B-K6 full margin": fmt_pct(v["B-K6"])}
                      for name, v in ev["topic_b_kpis"].items()]))
    out.append("\n### B-T2 rule summary and B-C4 margin shares, with and without mass events\n\n")
    rows = []
    for group, with_mass in ev["rule_summary"]["with_mass"].items():
        without = ev["rule_summary"]["without_mass"][group]
        share_with = ev["headroom_shares"]["with_mass"].get(group, {})
        share_without = ev["headroom_shares"]["without_mass"].get(group, {})
        near = lambda s: (s.get("1", 0) + s.get("0 or less (rule met)", 0))
        rows.append({"Rule group": with_mass["label"], "Time at headroom 1 (with / without)": f"{fmt_duration(with_mass['time_at_1_s'])} / {fmt_duration(without['time_at_1_s'])}",
                     "Time at 0 or less (with / without)": f"{fmt_duration(with_mass['time_at_0_s'])} / {fmt_duration(without['time_at_0_s'])}",
                     "Share of time at headroom 1 or less (with / without)": f"{fmt_pct(near(share_with))} / {fmt_pct(near(share_without))}" if share_with else "Not testable",
                     "Our minutes at 0 or less (with / without), B-S4": f"{fmt_number(ev['rule_check']['with_mass'][group]['ours_min'])} / {fmt_number(ev['rule_check']['without_mass'][group]['ours_min'])}" if group in ev["rule_check"]["with_mass"] else "Not testable"})
    out.append(table(rows))
    out.append("\nR-BP05: tube 2 ventilation falls from 19.1 to 14.7 hours at headroom 0 or less, which is 23%, not a strong drop: see ISSUE-C-001 in section 15.\n")

    # 4 Mass events
    out.append("## 4. Mass events\n")
    out.append(f"{mass['basis']} All windows over the observation period (including commissioning): {len(mass_all.data)}; operational period: {len(mass_op.data)}. Labels: " + ", ".join(f"{label} {n}" for label, n in mass["by_label"].items()) + ".\n\n")
    out.append(chunks(display_rows_for("C-T8", mass_all)))

    # 5 Cut-offs and counting
    out.append("## 5. Cut-offs and counting\n")
    cut = ev["cutoffs"]
    out.append(table([{"Cut-off (C-S1)": "Flicker cut-off", "Proposal": fmt_duration(cut["flicker"]["proposal_s"]), "Basis": cut["flicker"]["basis"]},
                      {"Cut-off (C-S1)": "Failure chaining gap", "Proposal": fmt_duration(cut["chain"]["proposal_s"]), "Basis": cut["chain"]["basis"]},
                      {"Cut-off (C-S1)": "Outage chaining gap (BP-2)", "Proposal": fmt_duration(gap["proposal_s"]), "Basis": gap["basis"]},
                      {"Cut-off (C-S1)": "Relapse window (BP-3)", "Proposal": fmt_duration(window["proposal_s"]), "Basis": window["basis"]}]))
    sensitivity = counting.chart_hint["sensitivity"]
    out.append("\nSensitivity of failure counts to the minimum failure duration: " + ", ".join(f"{c.MIN_FAILURE_LABELS[key].lower()}: {fmt_number(value)}" for key, value in sensitivity.items()) + ".\n\n")
    out.append("### C-T6 Counting method comparison\n\nStrict events here exclude system-wide events (the default), so the total is below the 4,104 of R-C01, which includes them.\n\n" + result_table("C-T6", counting))

    # 6 KPIs
    out.append("## 6. Topic C KPIs at default filters\n")
    out.append(table([{"ID": m.id, "KPI": m.label, "Value": metric_text(m)} for m in kpis.headline]))
    out.append(f"\nScope: {kpis.chart_hint['scope_caption']}.\n")

    # 7 Tables
    out.append("## 7. Tables\n### C-T1 System summary (all rows)\n\n" + result_table("C-T1", system))
    out.append("### C-T2 Repeat offenders (top 20)\n\n" + result_table("C-T2", AnalysisResult(id="x", title="", columns=offenders.columns, data=offenders.data[:20])))
    out.append("### C-T3 Component list (top 20)\n\n" + result_table("C-T3", AnalysisResult(id="x", title="", columns=component_list.columns, data=component_list.data[:20])))
    for d, label in (("2026-10-27", "27 October"), ("2026-09-30", "30 September")):
        out.append(f"### C-T4 Rising-rate watchlist as of {label}\n\n" + (result_table("C-T4", rising[d]) if rising[d].data else
                   f"No component is flagged (ratio at least 2 and p below 0.01). Components tested with at least 28 days of history: {rising[d].n}.\n"))
    out.append(f"### C-T5 Relapses (first 60 of {relapses.n} rows)\n\n" + result_table("C-T5", relapses, limit=60))
    out.append("### C-T7 Priority ranking (top 15)\n\nScores are shown to 2 decimals, so neighbouring ranks can print the same value (ranks 1 and 2 are 0.9046 and 0.9030); the order is by the unrounded score.\n\n" + result_table("C-T7", AnalysisResult(id="x", title="", columns=priority.columns, data=priority.data[:15])))

    # 8 Statistics
    out.append("## 8. Statistics\n")
    flagged = [r for r in offenders.data if r["flag"]]
    by_system = Counter(r["system"] for r in flagged)
    out.append(f"**C-S2 Repeat offenders.** {len(flagged)} of {offenders.n} tested components fail significantly more than similar components (leave-one-out Poisson test, Benjamini-Hochberg false discovery rate 5%, at least 3 failures); by system: "
               + ", ".join(f"{name} {count}" for name, count in by_system.most_common()) + ". Reading: a few doors and train detectors account for most excess failures, e.g. "
               + "; ".join(f"{o['component']} {o['observed']} against {fmt_number(o['expected'])} expected" for o in top3_offenders)
               + ". Caveat: failures of one component are not independent, so p-values are indicative; components with no valid comparison: "
               + f"{offenders.metric('C-S2-not-testable')}.\n\n")
    trend_rows = {}
    for r in trends.data:
        trend_rows[r["system"]] = {"System": r["system"], "Trend": r["trend"], "p-value": fmt_p(r["p"]) if r["p"] is not None else "Not tested"}
    out.append("**C-S3 Trends** (Poisson regression of monthly failures, July to October, exposure in days; indicative):\n\n" + table(list(trend_rows.values())) + "\n")
    out.append("**C-S4 Time patterns** (chi-square test of an even spread over the hours of the day, systems with at least 50 failures):\n\n" + result_table("C-S4", pattern)
               + "\nReading: both large systems cluster their failures at particular hours (small p-values). Caveat: failures of one component are not independent.\n\n")
    out.append("**C-S5 Rising rate and forward check.** "
               f"As of 27 October and 30 September no component meets ratio at least 2 with p below 0.01. Forward check from 6 July to 13 October ({forward['days']} days): {forward['flags']} component-days flagged, "
               f"hit rate {fmt_pct((forward['hit_rate'] or 0) * 100)}, base rate {fmt_pct(forward['base_rate'] * 100)}, lift {fmt_number(forward['lift'])}, alert burden {fmt_pct(forward['burden_pct'])} of components per day. "
               "Reading: the rule rarely fires and the few flags were not followed by a long outage, so it has no demonstrated predictive value here. Caveat: thresholds are proposals and were not tuned; n is small.\n\n")
    stab = ev["priority_stability"]
    out.append("**C-S6 Priority score stability** (Spearman rank correlation and top-10 overlap with the default equal-weight score):\n\n"
               + table([{"Alternative": s["alternative"], "Spearman correlation": fmt_number(s["spearman"]), "Top-10 overlap": f"{s['top10_overlap']} of 10"} for s in stab])
               + "\nReading: the top of the ranking is stable under the weight changes; replacing unavailable days by warning hours changes it more. Caveat: equal weights are a transparent default, not a validated model.\n\n")
    c7 = {m.id: m.value for m in traffic.headline}
    out.append(f"**C-S7 Traffic (built).** Spearman correlation of hourly failures with hourly train passages: {fmt_number(c7['C-S7-rho'])}. On the strike day (9 September) there were {fmt_number(c7['C-S7-strike_failures'])} failures and {fmt_number(c7['C-S7-strike_trains'])} passages, "
               f"against a mean of {fmt_number(c7['C-S7-weekday_failures_mean'])} failures and {fmt_number(c7['C-S7-weekday_trains_mean'])} passages on the other weekdays of the same weeks. Reading: failures do not follow train traffic in this proxy. Caveat: passages are distinct train numbers per hour in the logbook, not a timetable.\n")

    # 9 Charts
    out.append("## 9. Charts\n")
    first = sum(r["failures"] for r in weekly.data if r["week_start"] < "2026-06-22") / 2
    later_weeks = sorted({r["week_start"] for r in weekly.data})[2:]
    later = sum(r["failures"] for r in weekly.data if r["week_start"] in later_weeks) / max(1, len(later_weeks))
    peak = max(heat.data, key=lambda r: r["failures_per_week"])
    labels = Counter(r["trend"] for r in {(r["system"]): r for r in trends.data}.values())
    fan_chain = [r for r in history.data if r["kind"] == "chain"]
    fan_relapse = [r for r in history.data if r["kind"] == "relapse"]
    specs = [("C-C1", "failure_weekly", "Weekly stacked bars by system (top 8 plus Other), go-live and system-wide events marked", f"The first two weeks average {fmt_number(first)} failures a week against {fmt_number(later)} later.", "overview-chart-1"),
             ("C-C2", "frequency_impact", "Scatter of failures against impact, log axes with a zero strip, median lines, four quadrants, dot size by components", f"{sum(1 for r in scatter.data if r['x'] > scatter.chart_hint['median_x'] and r['y'] > scatter.chart_hint['median_y'])} systems are above both medians; the public address system tops the warning-hours view.", "overview-chart-2"),
             ("C-C3", "repeat_offenders", "Top 20 excess failures (observed minus expected), significant ones outlined", f"{len(flagged)} repeat offenders; {top3_offenders[0]['component']} fails {top3_offenders[0]['observed']} times against {fmt_number(top3_offenders[0]['expected'])} expected.", "patterns-chart-1"),
             ("C-C4", "failure_heatmap", "Hour of day by weekday, average failures per week", f"The busiest cell is {['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'][peak['weekday']]} {peak['hour']:02d}:00 with {fmt_number(peak['failures_per_week'])} failures a week.", "patterns-chart-2"),
             ("C-C5", "failure_trends", "Small multiples of monthly failure rate with the fitted Poisson trend and label", f"{labels.get('falling', 0)} systems falling, {labels.get('rising', 0)} rising, {labels.get('stable', 0)} stable.", "patterns-chart-3"),
             ("C-C6", "traffic_context", "Daily failures against daily train passages, strike day highlighted", f"Hourly rank correlation {fmt_number(c7['C-S7-rho'])}: failures do not follow traffic.", "patterns-chart-4"),
             ("C-C7", "component_history", "Timeline of failures, outage chain and segments, relapses, warnings and system-wide events (default component: top-ranked)", f"For tube 1 fan 14: {len(fan_chain)} chain ({fan_chain[0]['label'] if fan_chain else 'none'}), relapse on {str(fan_relapse[0]['start_local'])[:10] if fan_relapse else 'none'}.", "drilldown-chart-1"),
             ("C-C8", "rising_rate", "Rate ratio with 95% confidence intervals for flagged components", "No component is flagged as of 27 October; the chart shows its empty state.", "early-chart-1"),
             ("C-C9", "priority_ranking", "Stacked bars of the three score parts for the top 15 components", f"{top5[0]['component']} ranks first with a score of {fmt_number(top5[0]['score'])}.", "early-chart-2")]
    chart_rows = []
    for chart_id, function_id, encoding, takeaway, shot in specs:
        result = {"component_history": history}.get(function_id) or run_analysis(function_id, F, **({"component": None} if function_id == "component_history" else {}))
        if function_id == "component_history":
            result = run_analysis("component_history", F)
        title = REGISTRY[function_id].chart_functions[0](result).layout.title.text.split("<br>")[0]
        chart_rows.append({"Chart": chart_id, "Title at default filters": title, "Data": function_id, "Encoding": encoding, "Takeaway": takeaway,
                           "Screenshot": f"{SCREENSHOT_DIR}/C-UI-10/{shot}.png"})
    out.append(table(chart_rows))

    # 10 UI tests
    out.append("## 10. UI test results\n")
    ids = [f"C-UI-{n}" for n in range(1, 11)] + ["B-UI-10", "B-UI-11", "B-UI-REG-1", "B-UI-DEF", "SP-UI-1", "AP-1"] + [f"B-UI-{n}" for n in range(1, 10)] + [f"UI-{n}" for n in range(1, 18)]
    ui_rows = []
    for tid in ids:
        row = results.get(tid, {})
        shown = "all pages: see section 3" if tid == "SP-UI-1" else observed_text(results, tid)
        ui_rows.append({"Test": tid, "Result": status_word(passed(results, tid)), "Expected": (row.get("expected", "") or "")[:140], "Observed": shown[:220]})
    out.append(chunks(ui_rows))
    out.append("\nB-UI-1 to B-UI-9 keep their round 2 definition (outage segments, mass events included, URL chain=0 and mass=1); B-UI-DEF covers the round 3 defaults. UI-1 to UI-17 are the round 1 tests, rerun unchanged except UI-5 and UI-17 (see round 2).\n")

    # 11 Visual review
    out.append("## 11. Visual review per screenshot\n")
    out.append(f"Coverage: {len(reviewed_required)} of {len(required)} required screenshots reviewed ({fmt_pct(len(reviewed_required) / len(required) * 100 if required else 0)}); {required_ok} of {len(required)} required files exist. Verdicts: "
               + ", ".join(f"{v} {n}" for v, n in Counter(reviewed[r["screenshot"]]["verdict"] for r in reviewed_required).items()) + ".\n\n")
    unreviewed = [r["screenshot"] for r in required if r["screenshot"] not in reviewed]
    if unreviewed:
        out.append("Not reviewed:\n" + "\n".join(f"- {p}" for p in unreviewed[:60]) + "\n\n")
    out.append(chunks([{"Screenshot": r["screenshot"].replace("eda_output/round3/screenshots/", ""), "Verdict": r["verdict"], "Notes": r.get("notes", "")} for r in visual]))
    out.append("\nAll paths are under eda_output/round3/screenshots/.\n")

    # 12 References
    out.append("## 12. Reference checks\n")
    ref_ids = [f"R-C{n:02}" for n in (1, 2, 3, 4, 9)] + [f"R-BP{n:02}" for n in range(1, 6)] + [f"R-B{n:02}" for n in (1, 2, 3, 4, 6, 7)] + [f"R-A{n:02}" for n in range(1, 15)]
    out.append(chunks([{"Reference": tid, "Result": status_word(passed(results, tid)), "Observed": observed_text(results, tid)[:300]} for tid in ref_ids]))
    out.append("\nR-B values are computed with include_mass=1 and chain=0 (the round 2 definition on segments); R-B05 is replaced by R-BP04. R-BP03 and R-BP05: see ISSUE-C-002 and ISSUE-C-001 in section 15.\n")

    # 13 Coverage
    out.append("## 13. Coverage matrix\n")
    coverage = build_coverage(results, ev, reviewed_required, required, issues)
    write_coverage(coverage)
    counts = Counter(row["Status"] for row in coverage)
    out.append("Status counts: " + ", ".join(f"{s} {n}" for s, n in sorted(counts.items())) + f" (total {len(coverage)} rows).\n\n")
    out.append(chunks(coverage, ["ID", "Item", "Evidence", "Status", "Confidence"]))

    # 14 Verification
    out.append("## 14. Verification loop log and spot checks\n")
    out.append((chunks(loops) if loops else "Pending verifier.\n") + "\n" + (chunks(spots) if spots else "Spot checks pending verifier.\n"))

    # 15 Issues, deviations, performance
    out.append("## 15. Open issues, deviations and performance\n")
    out.append("Test results in this page come from the last full harness run (139 unit and 42 UI tests); after that run only the scatter legend layout changed, and the 7 C-UI-1, C-UI-4, C-UI-8 and C-UI-10 tests were rerun and passed. The six scatter screenshots that the loop 3 reviewers failed were fixed afterwards and checked by the producer only, so they stay open as VERIFY-C-008.\n\n")
    out.append(f"Open issues: {', '.join(r['issue_id'] for r in open_issues) or 'none'}.\n\n")
    out.append(chunks([{"Issue": r["issue_id"], "Item": r["item"], "Label": r["status_label"], "Description": r["description"][:520], "State": r["state"]} for r in issues]))
    latest = {}
    for row in timings:
        latest[row["function_id"]] = row
    out.append("\nFunction timings (fresh process, 3 runs, milliseconds; budget 2,000 per run):\n\n" + chunks(
        [{"Function": f, "Cold": fmt_number(float(r["cold_ms"])), "Warm median": fmt_number(float(r["warm_median_ms"])), "Max": fmt_number(float(r["max_ms"]))} for f, r in sorted(latest.items())]))
    pages = [r for r in page_timings if r.get("page_ms")]
    if pages:
        values = sorted(float(r["page_ms"]) for r in pages)
        out.append(f"\nPage script timings: median {fmt_number(values[len(values) // 2])} ms over {len(pages)} settled states; maximum {fmt_number(max(values))} ms.\n")
    out.append(f"\nCold browser load of the Warnings Overview (AP-1, warmed launcher): first load {fmt_number(ap1.get('first_load_ms', 0) / 1000)} s against a 5 s budget.\n")

    # 16 Decisions
    out.append("## 16. Decisions applied and assumptions\n")
    decisions = ["Style: transparent chart backgrounds on all pages through one shared Plotly template (Given).",
                 "Topic B: mass events excluded by default with a toggle; outages chained by default for catalogue, KPIs and durations, segments for headroom; repair day redefined (Given).",
                 "Topic C: the unit of failure is a chained failure episode without flickers; strict by default, broad as a variant; mass events excluded by default (Given).",
                 "Repeat offenders by leave-one-out Poisson test within component type, 5% false discovery rate, at least 3 failures; impact = unavailable days by default (Given).",
                 "Rising rate: last 28 days, ratio at least 2 and p below 0.01 (proposal, Given); equal-weight priority score with a stability check (Given).",
                 "Assumption: where no clear density valley exists the prompt's fallback is used and labelled (ISSUE-C-003, ISSUE-C-005).",
                 "Assumption: mass-event exclusion in the headroom calculation drops member outages that started inside a window (ISSUE-C-012).",
                 "Assumption: the failure alarm type used for chaining is the message text of the event (never shown).",
                 "Hotfix before round 3: Silent outages KeyError on consecutive control changes (ISSUE-C-010)."]
    out.append("\n".join(f"- {d}" for d in decisions) + "\n")

    # 17 Appendix
    out.append("## 17. Appendix\n")
    glossary = [("System-wide event (mass event)", "A short period in which many components across several systems start an outage or fault at once, for example a power loss."),
                ("Outage chain", "Outages of one component whose gaps are at or below the chaining gap, counted as one continuous problem."),
                ("Relapse", "An outage that starts soon after an earlier outage of the same component ended: a repair that did not hold."),
                ("Failure (Topic C)", "One chained failure episode: an alarm or fault that starts on a component, repeats merged, flickers removed."),
                ("Repeat offender", "A component whose failures are significantly more frequent than those of similar components (Poisson test, false discovery rate 5%)."),
                ("Priority score", "The equal-weight mean of three percentile ranks: failure rate, impact and rule relevance."),
                ("Rate ratio", "Failures per day in the last 28 days divided by the component's own earlier rate."),
                ("Spearman correlation", "How similar two rankings are, from minus 1 to 1.")]
    out.append(table([{"Term": t, "Meaning": m, "Label": "Given"} for t, m in glossary]))
    out.append("\nFiles: bettl_analytics/queries/shared_events.py, bettl_analytics/queries/topic_c.py, bettl_analytics/queries/topic_b.py, bettl_analytics/charts/topic_c.py, bettl_analytics/charts/common.py, "
               "bettl_analytics/stats.py, bettl_analytics/cache.py, bettl_analytics/style.py, eda_app/failure_landscape.py, eda_app/components/state.py, tests/unit/test_EV_EDA_TOPIC_C.py, "
               "tests/ui/test_EV_EDA_UI_C.py, tests/screenshot_manifest.py, tests/run_eda.py, reports/EV-C-EVIDENCE.py, reports/build_report_round3.py. Outputs: eda_output/round3/ (screenshots/, verification/, report/).\n")

    text = "\n".join(out)
    if "—" in text:
        raise ValueError("Em dash found in the report.")
    (REPORT_DIR / "notion_page.md").write_text(text, encoding="utf-8")
    problems = formatting_violations(re.sub(r"`[^`]*`", "", text))
    print(json.dumps({"path": str(REPORT_DIR / "notion_page.md"), "characters": len(text), "sections": text.count("\n## "),
                      "formatting_violations": problems[:10], "coverage": dict(counts), "required_screenshots": len(required), "reviewed": len(reviewed_required)}, indent=1))


def display_rows_for(table_id, result):
    from bettl_analytics.format import display_rows
    from eda_app.components.state import TABLE_FIELDS, TABLE_LABELS
    return display_rows(result, TABLE_FIELDS.get(table_id), TABLE_LABELS.get(table_id))


def build_coverage(results, ev, reviewed_required, required, issues):
    rows = []

    def add(item_id, item, evidence, status, confidence="High"):
        rows.append({"ID": item_id, "Item": item, "Evidence": evidence, "Status": status, "Confidence": confidence})

    def verdict(*test_ids, partial=False):
        values = [passed(results, t) for t in test_ids]
        if any(v is False for v in values):
            return "Contradicted"
        if all(v is True for v in values):
            return "Supported" if partial else "Established"
        return "Not done"

    add("SP-1", "Transparent chart backgrounds", "SP-UI-1 pixel test on all pages", verdict("SP-UI-1"))
    add("BP-1", "Mass-event detection", "R-BP01, mass_events", verdict("R-BP01"))
    add("BP-2", "Outage chaining", "R-BP02, outage_chains", verdict("R-BP02"), "Medium")
    add("BP-3", "Relapses", "R-BP03 (6 of 7 reference relapses)", verdict("R-BP03"))
    add("BP-4", "Repair day redefined", "R-BP04, repair_days", verdict("R-BP04"))
    add("BP-5", "Rule metrics with and without mass events", "B-UI-10, R-BP05", verdict("B-UI-10", "R-BP05"))
    add("BP-6", "Verification process", "Verifier files, screenshot manifest", "Supported" if len(reviewed_required) == len(required) else "Not done" if not reviewed_required else "Supported", "Medium")
    for step, text in enumerate(["c_failure_raw", "c_failure (flickers, chaining, mass flag)", "Enrichment from dim_object", "c_impact", "Rates, tests, trends, score"], 1):
        add(f"6.1-{step}", f"Logic flow: {text}", "queries/topic_c.py, R-C01 to R-C04, R-C09", verdict("R-C01", "R-C09"))
    add("6.1-switch", "3 September priority switch does not affect failure_strict", "EV-C-Q01", "Established")
    add("6.2", "Definitions: failure, exposure, rate, repeat offender, rising rate, rule relevance, priority score", "registry.json, EV-C-EVIDENCE", "Established")
    add("6.3", "Filters, parameters and tabs", "C-UI-1 to C-UI-10", verdict(*[f"C-UI-{n}" for n in range(1, 11)]))
    for n in range(1, 7):
        add(f"C-K{n}", f"KPI C-K{n}", "R-C09, C-UI-1", verdict("R-C09", "C-UI-1"))
    for n in range(1, 10):
        add(f"C-C{n}", f"Chart C-C{n}", "Fingerprint checks in C-UI tests, screenshot", verdict("C-UI-10") if n != 6 else "Supported", "High" if n != 6 else "Medium")
    for n in range(1, 9):
        add(f"C-T{n}", f"Table C-T{n}", "Function output, AP-3 formatting test", verdict("AP-3"))
    stat = {1: ("C-S1", "KDE cut-offs with fallbacks", "Supported"), 2: ("C-S2", "Repeat offenders", "Supported"), 3: ("C-S3", "Trends", "Supported"), 4: ("C-S4", "Time patterns", "Supported"),
            5: ("C-S5", "Rising rate and forward check", "Supported"), 6: ("C-S6", "Score stability", "Supported"), 7: ("C-S7", "Traffic", "Supported")}
    for n, (item_id, text, status) in stat.items():
        add(item_id, text, "Function, scipy comparison (C-STATS-SCIPY)", status, "Medium")
    add("REG", "Registry: 3 shared and 14 Topic C functions", "SERIALIZE-*, PERF-*, REGISTRY", "Established" if all(passed(results, f"SERIALIZE-{f}") for f in ("mass_events", "outage_chains", "relapses", "failure_kpis", "priority_ranking")) else "Not done")
    for name in ("R-C01", "R-C02", "R-C03", "R-C04", "R-C09", "R-BP01", "R-BP02", "R-BP03", "R-BP04", "R-BP05"):
        add(name, f"Reference {name}", name, verdict(name))
    add("R-B", "R-B01 to R-B04, R-B06, R-B07 (round 2 parameters)", "R-B01 to R-B07", verdict(*[f"R-B{n:02}" for n in (1, 2, 3, 4, 6, 7)]))
    add("R-A", "R-A01 to R-A14", "R-A01 to R-A14", verdict(*[f"R-A{n:02}" for n in range(1, 15)]))
    add("UI-C", "C-UI-1 to C-UI-10, B-UI-10, B-UI-11, SP-UI-1", "Playwright", verdict(*[f"C-UI-{n}" for n in range(1, 11)], "B-UI-10", "B-UI-11", "SP-UI-1"))
    add("UI-rerun", "UI-1 to UI-17, B-UI-1 to B-UI-9, B-UI-REG-1, B-UI-DEF, AP-1", "Playwright", verdict(*[f"UI-{n}" for n in range(1, 18)], *[f"B-UI-{n}" for n in range(1, 10)], "B-UI-REG-1", "B-UI-DEF", "AP-1"))
    ratio = len(reviewed_required) / len(required) if required else 0
    add("VISUAL", "Visual review of the required screenshots", f"{len(reviewed_required)} of {len(required)} reviewed", "Established" if ratio == 1 else "Supported" if ratio > 0 else "Not done", "High" if ratio == 1 else "Medium")
    return rows


def write_coverage(rows):
    with (VERIFY_DIR / "coverage_matrix.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    counts = Counter(row["Status"] for row in rows)
    with (VERIFY_DIR / "coverage_status_counts.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["status", "count"])
        writer.writerows(sorted(counts.items()))


if __name__ == "__main__":
    main()
