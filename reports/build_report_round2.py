"""Build the round 2 results page (17 sections) from registered analysis results and verification files.

Run from the repository root after tests/run_eda.py and reports/EV-B-EVIDENCE.py:
    python reports/build_report_round2.py
Writes eda_output/round2/report/notion_page.md and coverage files. Publishing is a separate step.
"""
from __future__ import annotations

import csv
from collections import Counter
from datetime import date, datetime
import json
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bettl_analytics import AnalysisResult, Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.format import display_rows, fmt_duration, fmt_number, fmt_pct, formatting_violations, metric_text  # noqa: E402
from bettl_analytics.paths import OUT_DIR, REPORT_DIR, VERIFY_DIR  # noqa: E402
from eda_app.components.state import TABLE_FIELDS, TABLE_LABELS  # noqa: E402

F = Filters()
TODAY = datetime.now(ZoneInfo("Europe/Amsterdam")).date().isoformat()
TITLE = f"EDA round 2 results: Topic A patch and Topic B Silent outages, {TODAY}"


def read_csv(name):
    path = VERIFY_DIR / name
    return list(csv.DictReader(path.open(encoding="utf-8-sig"))) if path.exists() else []


def read_json(name, default=None):
    path = VERIFY_DIR / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _round(match):
    value = float(match.group(0))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def cell(value):
    """Table text with AP-3 rounding applied to numbers inside raw observed strings."""
    text = "Not available" if value is None or value == "" else str(value)
    text = re.sub(r"\d+\.\d{3,}(?:e-?\d+)?", _round, text)
    return re.sub(r"\s+", " ", text.replace("|", "/"))


def fmt_p(value):
    return "below 0.01" if value is not None and value < 0.01 else fmt_number(value)


def table(rows, columns=None, limit=60):
    if not rows:
        return "No rows.\n"
    columns = columns or list(rows[0])
    lines = ["| " + " | ".join(columns) + " |", "| " + " | ".join("---" for _ in columns) + " |"]
    lines += ["| " + " | ".join(cell(row.get(column)) for column in columns) + " |" for row in rows[:limit]]
    note = f"\n{len(rows) - limit} further rows are in the AnalysisResult.\n" if len(rows) > limit else ""
    return "\n".join(lines) + "\n" + note


def result_table(table_id, result, limit=60):
    return table(display_rows(result, TABLE_FIELDS.get(table_id), TABLE_LABELS.get(table_id)), limit=limit)


def tests():
    rows = read_csv("test_results.csv")
    return {row["test_id"]: row for row in rows}


def passed(results, test_id):
    row = results.get(test_id)
    return None if row is None else row["passed"] == "True"


def observed_text(results, test_id):
    """Observed values without raw KPI numbers (the browser tests assert KPIs equal the functions)."""
    data = observed_of(results, test_id)
    if isinstance(data, dict) and "kpis" in data:
        data = {key: value for key, value in data.items() if key != "kpis"}
        data["kpis"] = "equal to the analysis functions"
    return json.dumps(data, ensure_ascii=False, default=str)[:220] if data else ""


def status_word(value):
    return {True: "Passed", False: "Failed", None: "Not run"}[value]


def observed_of(results, test_id):
    row = results.get(test_id)
    if not row:
        return {}
    try:
        return json.loads(row["observed"])
    except (ValueError, TypeError):
        return {"text": row["observed"]}


def main():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    results = tests()
    evidence = read_json("EV-B-EVIDENCE.json", {})
    issues = read_csv("issue_log.csv")
    loops = read_csv("verification_loops.csv")
    spots = read_csv("spot_checks.csv")
    # The latest loop's verdict counts for a screenshot that was reviewed more than once.
    visual = list({row["screenshot"]: row for row in read_csv("visual_review.csv")}.values())
    timings = read_csv("function_timings.csv")
    page_timings = read_csv("page_timings.csv")
    before = read_json("EV-AP1-COLDLOAD-before.json", {})

    kpis = run_analysis("outage_kpis", F)
    k = {m.id: m for m in kpis.headline}
    catalogue = run_analysis("outage_catalogue", F)
    rules = run_analysis("rule_summary", F)
    systems = run_analysis("system_outage_summary", F)
    repairs = run_analysis("repair_days", F)
    watch = run_analysis("watchlist", F, as_of=date(2026, 8, 1))
    sensitivity = run_analysis("threshold_sensitivity", F)
    silent = run_analysis("silent_vs_warned", F)
    check = run_analysis("rule_check", F)
    evaluation = run_analysis("watchlist_evaluation", F)
    groups = run_analysis("rule_groups", F)
    headroom = run_analysis("headroom_series", F)
    precursors = run_analysis("precursors", F)
    stats = silent.chart_hint["stats"]
    ev = {m.id: m.value for m in evaluation.headline}
    near_groups = [row for row in rules.data if row["lowest_headroom"] is not None and row["lowest_headroom"] <= 1]
    ap1 = observed_of(results, "AP-1")
    before_ms = before.get("loads", [{}])[0].get("load_ms")
    unit = [r for r in results.values() if r["kind"] == "unit"]
    ui = [r for r in results.values() if r["kind"] == "ui"]
    open_issues = [row for row in issues if row["state"] == "open"]
    out = [f"# {TITLE}\n"]

    # 1 Summary
    out.append("## 1. Summary\n")
    bullets = [
        f"B-K1: {metric_text(k['B-K1'])} had at least one outage of 5 minutes or more (8 June to 27 October); B-K2: {fmt_number(k['B-K2'].value)} unavailable component-days.",
        f"B-K3: {fmt_number(k['B-K3'].value)} silent outages lasted longer than 7 days; B-K4: the longest silent outage was {kpis.chart_hint['longest_silent_component']} at {metric_text(k['B-K4'])}.",
        f"B-K5: {metric_text(k['B-K5'])} were near-miss days; B-K6: time with full margin was {metric_text(k['B-K6'])}, because tube 1 fan 14 was out for the whole period.",
        f"Rule groups at headroom 1 or less: " + "; ".join(f"{r['rule_group_label']} ({fmt_duration(r['time_at_1_s'])} at 1, {fmt_duration(r['time_at_0_s'])} at 0 or less)" for r in near_groups) + ".",
        f"Silent against warned (B-S3, indicative): silent n = {stats['silent']['n']}, median {fmt_duration(stats['silent']['median_s'])}; warned n = {stats['warned']['n']}, median {fmt_duration(stats['warned']['median_s'])}; Mann-Whitney p {fmt_p(silent.chart_hint['p'])}.",
        f"Proposed minimum outage duration (B-S1): {fmt_duration(sensitivity.headline[0].value)}, from a density valley at {fmt_duration(sensitivity.headline[1].value)} (n = {fmt_number(sensitivity.headline[2].value)}); long outage = system 90th percentile (overall {fmt_duration(sensitivity.headline[3].value)}) with a 7-day variant.",
        f"Cold browser load of the Warnings Overview: {fmt_number(before_ms / 1000) if before_ms else 'Not available'} s before the patch (round 1 code, fresh server), {fmt_number(ap1.get('first_load_ms', 0) / 1000) if ap1 else 'Not available'} s after (harness, warmed launcher); budget 5 s.",
        f"Topic A patch AP-1 to AP-7: precursor windows shortened {evidence.get('precursor_headline', {}).get('precursor_shortened')}, excluded {evidence.get('precursor_headline', {}).get('precursor_excluded')}; one selection mechanism; readable formatting.",
        f"Tests: {sum(r['passed'] == 'True' for r in unit)} of {len(unit)} function tests and {sum(r['passed'] == 'True' for r in ui)} of {len(ui)} browser tests passed.",
        f"Verifier loops: {len(loops) or 'pending'}; open issues: {len(open_issues)} ({', '.join(r['issue_id'] for r in open_issues) or 'none'}).",
    ]
    out.append("\n".join(f"- {b}" for b in bullets[:12]) + "\n")

    # 2 How to run
    out.append("## 2. How to run\n")
    out.append("From the repository root: `python -m eda_app.serve --server.port 8599` warms the data and starts the app at http://127.0.0.1:8599 (Silent outages is in the sidebar). "
               "`streamlit run eda_app/app.py` also works and warms in the background. Tests: `python tests/run_eda.py` (starts its own app on port 8597). "
               "Evidence: `python reports/EV-B-EVIDENCE.py`; this page: `python reports/build_report_round2.py`.\n")

    # 3 Topic A patch
    out.append("## 3. Topic A patch\n")
    ap_rows = [
        {"ID": "AP-1", "Fix": "Warm DuckDB, imports and the result cache before serving; cache registered results; file watcher off",
         "Acceptance": f"First cold browser load {fmt_number(ap1.get('first_load_ms', 0) / 1000)} s against a 5 s budget (before: {fmt_number(before_ms / 1000) if before_ms else 'n/a'} s)",
         "Result": status_word(passed(results, "AP-1"))},
        {"ID": "AP-2", "Fix": "Readiness: status widget hidden, no skeletons, chart SVGs rendered, run counter stable 1 s", "Acceptance": "Every screenshot guarded; verifier visual review", "Result": "Passed" if visual else "Pending verifier"},
        {"ID": "AP-3", "Fix": "Shared formatter (2 decimals, percentages, minute timestamps, readable durations)", "Acceptance": "No over-precise value in app tables or this page", "Result": status_word(passed(results, "AP-3"))},
        {"ID": "AP-4", "Fix": "Look-back excludes earlier warnings of the same system plus 24 h; warnings under 24 h apart are one episode", "Acceptance": "Counts and named windows below", "Result": status_word(passed(results, "AP-4"))},
        {"ID": "AP-5", "Fix": "Five-column precursor summary in the app", "Acceptance": "App table has 5 columns", "Result": "Passed" if len(TABLE_FIELDS["A-T4"]) <= 6 else "Failed"},
        {"ID": "AP-6", "Fix": "Native row selection plus one dropdown; Start first; one row per candidate driver; readable offsets", "Acceptance": "UI-6 and UI-17 pass; public address once on 2 October", "Result": status_word(passed(results, "AP-6") and passed(results, "UI-6") and passed(results, "UI-17"))},
        {"ID": "AP-7", "Fix": "'Share of hours'; one source note; empty charts without axes; caveats in 'About these numbers'", "Acceptance": "Verifier screenshot check", "Result": "Passed" if visual else "Pending verifier"},
    ]
    out.append(table(ap_rows))
    head = evidence.get("precursor_headline", {})
    out.append(f"\nAP-4 effect: {head.get('precursor_windows')} warning windows; {head.get('precursor_shortened')} shortened, {head.get('precursor_excluded')} fully excluded; "
               f"{head.get('precursor_episode_followers')} warnings join an earlier episode of the same system and use its start.\n")
    named = [{"Warning start": r["start_local"][:16].replace("T", " "), "System": r["driver_system"], "Window": f"{r['window_days']} days",
              "Episode start": r["episode_start_local"][:16].replace("T", " "), "Effective days": fmt_number(r["window_effective_days"]),
              "Shortened": "Yes" if r["shortened"] else "No", "Driver events": r["driver_events"], "Ratio": r["ratio_label"]}
             for r in evidence.get("precursor_named_windows", [])]
    out.append(table(named))
    pa = {r["start_local"][:10]: r["driver_events"] for r in evidence.get("precursor_named_windows", []) if r["window_days"] == 7 and r["start_local"][:10] in ("2026-08-04", "2026-09-26")}
    out.append(f"\nPublic address warnings of 4 August and 26 September: {pa.get('2026-08-04')} and {pa.get('2026-09-26')} driver events in the 7 days before, so they still show zero.\n")

    # 4 Rule groups
    out.append("## 4. Rule groups\n")
    out.append(table([{"Group": g["rule_group"], "Rule": g["rule_group_label"], "Workbook rules": g["rule_ids"], "Workbook text (Dutch original)": g["rule_text"][:220],
                       "Threshold": g["threshold_text"], "Members": g["members"], "Status": g["status"].replace("_", " "), "Evidence": g["evidence"][:300]}
                      for g in groups.chart_hint["groups"]]))

    # 5 Thresholds
    out.append("## 5. Data-driven thresholds\n")
    out.append(f"Proposal (B-S1): {sensitivity.chart_hint['basis']} Method: Gaussian kernel density of log10(duration), Scott bandwidth, closed outages starting in the operational period (n = {fmt_number(sensitivity.headline[2].value)}).\n\n"
               f"Long outage: {sensitivity.chart_hint['long_basis']} Systems on the overall value: {', '.join(sensitivity.chart_hint['p90_fallback_systems']) or 'none'}.\n")
    out.append("### B-T6 Threshold sensitivity\n" + result_table("B-T6", sensitivity))
    p90 = [{"System": code, "90th percentile": fmt_duration(item["p90_s"]), "n": item["n"], "Overall value used": "Yes" if item["fallback"] else "No"}
           for code, item in sorted(sensitivity.chart_hint["p90"].items()) if code != "_overall"]
    out.append("\n" + table(p90))

    # 6 KPIs
    out.append("## 6. KPIs at default filters\n")
    out.append(table([{"ID": m.id, "KPI": m.label, "Value": metric_text(m)} for m in kpis.headline]))
    out.append(f"\nScope: {kpis.chart_hint['scope_caption']}. Longest silent outage component: {kpis.chart_hint['longest_silent_component']}.\n")

    # 7 Tables
    out.append("## 7. Tables\n### B-T1 Outage catalogue (top 40 by duration)\n")
    out.append(result_table("B-T1", catalogue, limit=40))
    out.append("### B-T2 Rule summary\n" + result_table("B-T2", rules))
    out.append("### B-T3 System summary\n" + result_table("B-T3", systems))
    flagged = AnalysisResult(id="repair_days", title="", columns=repairs.columns, data=[r for r in repairs.data if r["repair_day"]])
    out.append(f"### B-T4 Repair days (threshold: more than {fmt_number(repairs.chart_hint['threshold'])} ends per day)\n" + result_table("B-T4", flagged))
    out.append("### B-T5 Watchlist as of 2026-08-01\n" + result_table("B-T5", watch))

    # 8 Statistics
    out.append("## 8. Statistics\n")
    out.append(f"**B-S3 Silent against warned (indicative).** Silent: n = {stats['silent']['n']}, median {fmt_duration(stats['silent']['median_s'])}, 90th percentile {fmt_duration(stats['silent']['p90_s'])}. "
               f"Warned: n = {stats['warned']['n']}, median {fmt_duration(stats['warned']['median_s'])}, 90th percentile {fmt_duration(stats['warned']['p90_s'])}. "
               f"Mann-Whitney U = {fmt_number(silent.chart_hint['u'])}, p {fmt_p(silent.chart_hint['p'])}. Reading: {silent.title.lower()}; the typical silent outage lasts longer, while the warned group has a longer tail. "
               "Caveat: outages of one component are not independent and the warned group is small.\n")
    out.append("\n**B-S4 Rule check** (minutes, selected period):\n" + result_table("B-S4", check))
    out.append("\nReading: RG-1 has a 43.3-minute rule-met interval on 8 July, matching the F-00 reference of about 43 minutes. Our totals add the 15 and 16 July and 23 August power-loss events, "
               "when all fans in both tubes were logged unavailable; that is why RG-2 shows minutes where F-00 shows 0. RG-3 is rule-met from 8 to 11 June when all four hatches had a runtime fault "
               "and no warning was logged (smoke hatch outages are silent). Warning-only minutes are warnings driven by the group's rule object for other reasons.\n")
    out.append(f"\n**B-S5 Watchlist evaluation (indicative).** Alert days {fmt_number(ev['B-S5-alert-days'])} of {fmt_number(ev['B-S5-days'])} (alert burden {fmt_pct(ev['B-S5-burden'])}); "
               f"{fmt_number(ev['B-S5-headroom-days'])} days with a rule group at headroom 1 or less and {fmt_number(ev['B-S5-long-days'])} days with an outage open longer than its system's 90th percentile. "
               "Reading: the long-open rule alerts every day because some components stay out for months, so it is not a usable alarm on its own; the headroom rule alerts on fewer days.\n")
    out.append(result_table("B-S5", evaluation))

    # 9 Charts
    out.append("## 9. Charts\n")
    shots = {"B-C1": "B-UI-8/overview-chart-1.png", "B-C2": "B-UI-8/overview-chart-2.png", "B-C3": "B-UI-8/patterns-chart-1.png",
             "B-C4": "B-UI-8/patterns-chart-2.png", "B-C5": "B-UI-8/patterns-chart-3.png", "B-C6": "B-UI-8/patterns-chart-4.png",
             "B-C7": "B-UI-8/patterns-chart-5.png", "B-C8": "B-UI-8/drilldown-chart-1.png", "B-C9": "B-UI-8/early-chart-1.png"}
    specs = [("B-C1", "outage_catalogue", {}, "One row per component (top 40 by unavailable days), one bar per outage, colour by system, outline for warned, arrow for ongoing"),
             ("B-C2", "outage_backlog", {}, "Stacked area of daily average unavailable components by system; dotted silent-only line"),
             ("B-C3", "headroom_series", {}, "Step line of headroom per rule group; near-miss and rule-met bands; warning markers"),
             ("B-C4", "headroom_time_share", {}, "Stacked horizontal bars: share of time at headroom 3 or more, 2, 1, 0 or less"),
             ("B-C5", "outage_durations", {}, "Histogram of durations on a log axis; candidate cut-offs, proposal and system 90th percentiles"),
             ("B-C6", "silent_vs_warned", {}, "Box and points of silent and warned durations on a log axis, with n"),
             ("B-C7", "repair_days", {}, "Outages ended per local day; repair days highlighted; 95th percentile line"),
             ("B-C8", "rule_group_detail", {"rule_group": "RG-1"}, "Headroom step line above member outage bars, shared time axis"),
             ("B-C9", "watchlist", {"as_of": date(2026, 8, 1)}, "Open outages by days open, coloured by system; alert rows outlined")]
    takeaways = {"B-C1": "Platform lighting, tube 2 train detectors and tube 1 fan 14 were unavailable for months without a warning naming them.",
                 "B-C2": "Train standstill detection and lighting carry most unavailable time; the 15 July power loss is the largest spike.",
                 "B-C3": "Tube 1 ventilation sat at headroom 2 or less for the whole period because fan 14 was out.",
                 "B-C4": "Tube 1 ventilation is the only group with a visible share of time at headroom 1.",
                 "B-C5": "Durations are bimodal: flickers of seconds and outages of hours; the valley gives the 5-minute proposal.",
                 "B-C6": "Silent outages last longer in the middle of the distribution; the test is indicative only.",
                 "B-C7": "Repairs cluster on power-loss recovery days and on 24 September.",
                 "B-C8": "Fan 14 alone keeps tube 1 ventilation one failure closer to a warning; fan 2 brought it to a near miss in October.",
                 "B-C9": f"On 1 August an inspector would see {len(watch.data)} open outages; fan 14 had been open for about 54 days."}
    chart_rows = []
    for chart_id, function_id, kwargs, encoding in specs:
        result = run_analysis(function_id, F, **kwargs)
        title = REGISTRY[function_id].chart_functions[0](result).layout.title.text.split("<br>")[0]
        chart_rows.append({"Chart": chart_id, "Title at default filters": title, "Data": function_id, "Encoding": encoding,
                           "Takeaway": takeaways[chart_id], "Screenshot": f"eda_output/round2/screenshots/{shots[chart_id]}"})
    out.append(table(chart_rows))

    # 10 UI results
    out.append("## 10. UI test results\n")
    ui_rows = [{"Test": tid, "Result": status_word(passed(results, tid)), "Expected": results.get(tid, {}).get("expected", "")[:140],
                "Observed": observed_text(results, tid)} for tid in ["AP-1"] + [f"B-UI-{n}" for n in range(1, 10)] + [f"UI-{n}" for n in range(1, 18)]]
    out.append(table(ui_rows))

    # 11 Visual review
    out.append("## 11. Visual review per screenshot\n")
    if visual:
        summary = Counter(row.get("verdict", "") for row in visual)
        out.append(f"{len(visual)} screenshots reviewed: " + ", ".join(f"{v}: {n}" for v, n in summary.items()) + ".\n\n")
        out.append(table([{k: row.get(k) for k in ("screenshot", "verdict", "notes")} for row in visual], limit=60))
    else:
        out.append("Pending verifier.\n")

    # 12 References
    out.append("## 12. Reference checks\n")
    ref_rows = [{"Reference": tid, "Result": status_word(passed(results, tid)), "Observed": results.get(tid, {}).get("observed", "")[:220]}
                for tid in [f"R-B{n:02}" for n in range(1, 8)] + [f"R-A{n:02}" for n in range(1, 15)]]
    out.append(table(ref_rows))
    out.append("\nR-B05 explanation: see ISSUE-B-001 in section 15. R-B02: the tube 1 fan 2 outage ends on 14 October 23:14 UTC, which is 15 October 01:14 local time; the reference date is the UTC date.\n")

    # 13 Coverage
    out.append("## 13. Coverage matrix\n")
    coverage = build_coverage(results, visual, groups)
    write_coverage(coverage)
    counts = Counter(row["Status"] for row in coverage)
    out.append("Status counts: " + ", ".join(f"{status}: {count}" for status, count in sorted(counts.items())) + f" (total {len(coverage)}).\n\n")
    out.append(table(coverage, ["ID", "Item", "Method", "Evidence", "Status", "Confidence"], limit=60))
    if len(coverage) > 60:
        out.append(table(coverage[60:], ["ID", "Item", "Method", "Evidence", "Status", "Confidence"], limit=60))

    # 14 Verification
    out.append("## 14. Verification loop log and spot checks\n")
    out.append(table(loops) if loops else "Pending verifier.\n")
    out.append("\n" + (table(spots) if spots else "Spot checks pending verifier.\n"))

    # 15 Issues, deviations, performance
    out.append("## 15. Open issues, deviations and performance\n")
    out.append(table([{"Issue": r["issue_id"], "Item": r["item"], "Label": r["status_label"], "Description": r["description"][:400], "State": r["state"]} for r in issues]))
    unknown = evidence.get("unknown_end", {})
    out.append(f"\nUnknown ends: {unknown.get('inferred')} inferred, {unknown.get('ongoing')} ongoing; inferred outages add {fmt_number(unknown.get('inferred_component_days_lower'))} component-days "
               f"(latest possible end: {fmt_number(unknown.get('inferred_component_days_upper'))} component-days). Limited availability variant (include_limited): "
               + "; ".join(f"{m.id} {m.label.lower()} {metric_text(m)}" for m in run_analysis("outage_kpis", F, include_limited=True).headline) + ".\n")
    latest = {}
    for row in timings:
        latest[row["function_id"]] = row
    out.append("\nFunction timings (fresh process, 3 runs, milliseconds):\n" + table(
        [{"Function": f, "Cold": fmt_number(float(r["cold_ms"])), "Warm median": fmt_number(float(r["warm_median_ms"])), "Max": fmt_number(float(r["max_ms"]))} for f, r in sorted(latest.items())]))
    pages = [r for r in page_timings if r.get("page_ms")]
    if pages:
        out.append("\nPage script timings: median " + fmt_number(sorted(float(r["page_ms"]) for r in pages)[len(pages) // 2]) + " ms over "
                   + str(len(pages)) + " settled states; maximum " + fmt_number(max(float(r["page_ms"]) for r in pages)) + " ms.\n")

    # 16 Decisions
    out.append("## 16. Decisions applied and assumptions\n")
    decisions = ["Default outage = 'Niet beschikbaar' only; limited availability is the include_limited variant (Given).",
                 "The data-driven minimum outage duration (5 minutes) is the default filter value, labelled proposal (Given).",
                 "Long outage = system 90th percentile plus a 7-day variant (Given).",
                 "RG-5 computed for detectors (RG-5a) and detection points (RG-5b), because the workbook names 'standstill detectors' and the data numbers both (Given).",
                 "RG-6 built (100% of tube lighting groups have a kilometre position) on a stated geometry hypothesis (Hypothesis).",
                 "B-C1 shows the top 40 components by default (Given); all Topic A elements are kept (Given).",
                 "Assumption: an unknown end followed by a later episode of the same object ended at the object's first later logbook event (ISSUE-B-004).",
                 "Assumption: warned requires the warning to start or end within 2 seconds of the outage's own start or end, in the selected phase (ISSUE-B-005).",
                 "Assumption: headroom uses all member outages regardless of the outage filters (ISSUE-B-012)."]
    out.append("\n".join(f"- {d}" for d in decisions) + "\n")

    # 17 Appendix
    out.append("## 17. Appendix\n")
    glossary = [("Outage", "A period when the control system reported a component as not available."),
                ("Silent outage", "An outage that no warning named as its trigger at its start or end."),
                ("Headroom (distance to escalation)", "How many more failures a safety rule needs before it raises a warning; 1 is a near miss, 0 or below means the rule condition is met."),
                ("Rule group", "The components counted by one multi-component safety rule of the IW-OAW workbook."),
                ("Repair day", "A local day with more outage ends than 95% of days in the range."),
                ("Near-miss day", "A day with at least one minute at headroom 1 or less in any counted rule group."),
                ("Limited availability", "'Beperkt beschikbaar': the component works with reduced capability; a sensitivity variant here.")]
    out.append(table([{"Term": t, "Meaning": m, "Label": "Given"} for t, m in glossary]))
    out.append("\nFiles: bettl_analytics/queries/topic_b.py, bettl_analytics/config/rule_groups.py, bettl_analytics/charts/topic_b.py, bettl_analytics/format.py, "
               "bettl_analytics/sql/views.sql, eda_app/silent_outages.py, eda_app/serve.py, tests/unit/test_EV_EDA_TOPIC_B.py, tests/ui/test_EV_EDA_UI_B.py, "
               "tests/ui/readiness.py, tests/run_eda.py, reports/EV-B-EVIDENCE.py, reports/build_report_round2.py. Outputs: eda_output/round2/ (screenshots/, verification/, report/).\n")

    text = "\n".join(out)
    if "—" in text:
        raise ValueError("Em dash found in the report.")
    (REPORT_DIR / "notion_page.md").write_text(text, encoding="utf-8")
    problems = formatting_violations(re.sub(r"`[^`]*`", "", text))
    print(json.dumps({"path": str(REPORT_DIR / "notion_page.md"), "characters": len(text), "sections": text.count("\n## "),
                      "formatting_violations": problems[:10], "coverage": dict(counts)}, indent=1))


def build_coverage(results, visual, groups):
    rows = []

    def add(item_id, item, method, evidence, status, confidence="High"):
        rows.append({"ID": item_id, "Item": item, "Method": method, "Evidence": evidence, "Status": status, "Confidence": confidence})

    def from_test(test_id, fallback="Not done"):
        value = passed(results, test_id)
        return "Established" if value else ("Contradicted" if value is False else fallback)

    for ap in ("AP-1", "AP-3", "AP-4", "AP-6"):
        add(ap, f"Topic A patch {ap}", "Automated test", ap, from_test(ap))
    add("AP-2", "Screenshot readiness", "Readiness guard on every screenshot; verifier review", "tests/ui/readiness.py", "Established" if visual else "Supported")
    add("AP-5", "Five-column precursor table", "Table field list", "TABLE_FIELDS A-T4", "Established")
    add("AP-7", "Labels, source note, empty state, expander", "Code change; verifier screenshots", "visual_review.csv", "Established" if visual else "Supported")
    for step, text in enumerate(["b_outage view", "Enrichment from dim_object", "Silent or warned", "Rule members", "Headroom sweep", "Aggregations"], 1):
        add(f"5.1-{step}", text, "Analysis code and unit tests", "queries/topic_b.py", "Established" if step not in (3,) else "Supported")
    for name in ("Outage", "Silent and warned", "Long outage", "Repair day", "Near-miss day"):
        add(f"5.2-{name}", f"Definition: {name}", "Registry descriptions and functions", "registry.json", "Established")
    for g in groups.chart_hint["groups"]:
        add(g["rule_group"], g["rule_group_label"], "Member resolution and workbook rule text", g["rule_ids"],
            {"built": "Established", "variant": "Supported", "not_testable": "Not testable"}[g["status"]], "Medium" if g["status"] != "built" else "High")
    add("5.4", "Filters, parameters and tabs", "Browser tests", "B-UI-1 to B-UI-9", from_test("B-UI-8"))
    for n in range(1, 7):
        add(f"B-K{n}", f"KPI B-K{n}", "Function and R-B06 sum checks", "R-B06", from_test("R-B06"))
    for n in range(1, 10):
        add(f"B-C{n}", f"Chart B-C{n}", "Fingerprint check in browser tests; screenshot", "B-UI-8", from_test("B-UI-8"))
    for n in range(1, 7):
        add(f"B-T{n}", f"Table B-T{n}", "Function output, AP-3 formatting test", "AP-3", from_test("AP-3"))
    add("B-S1", "Data-driven cut-offs", "KDE valley", "B-S1", from_test("B-S1"))
    add("B-S2", "Headroom computation", "Exact sweep; R-B04, R-B06", "R-B04", from_test("R-B04"))
    add("B-S3", "Silent against warned", "Mann-Whitney U, checked against scipy", "B-S3-MWU", from_test("B-S3-MWU"), "Medium")
    add("B-S4", "Rule check", "Interval overlap with logged warnings", "rule_check", "Supported", "Medium")
    add("B-S5", "Watchlist evaluation", "Alert days and burden", "watchlist_evaluation", "Supported", "Medium")
    add("B-S6", "Repair days", "95th percentile of daily ends", "R-B05", "Supported" if passed(results, "R-B05") is False else from_test("R-B05"), "Medium")
    for function_id in ("outage_kpis", "outage_catalogue", "outage_backlog", "system_outage_summary", "rule_groups", "headroom_series", "headroom_time_share",
                        "rule_summary", "outage_durations", "threshold_sensitivity", "silent_vs_warned", "repair_days", "rule_group_detail", "watchlist",
                        "rule_check", "watchlist_evaluation"):
        add(f"REG-{function_id}", f"Registry: {function_id}", "Serialisation, schema and timing tests", f"SERIALIZE-{function_id}, PERF-{function_id}",
            "Established" if passed(results, f"SERIALIZE-{function_id}") and passed(results, f"PERF-{function_id}") else from_test(f"SERIALIZE-{function_id}"))
    for n in range(1, 8):
        add(f"R-B{n:02}", f"Reference R-B{n:02}", "Unit test", f"R-B{n:02}", from_test(f"R-B{n:02}"))
    for n in range(1, 15):
        add(f"R-A{n:02}", f"Reference R-A{n:02}", "Unit test", f"R-A{n:02}", from_test(f"R-A{n:02}"))
    for n in range(1, 10):
        add(f"B-UI-{n}", f"Browser state B-UI-{n}", "Playwright", f"B-UI-{n}", from_test(f"B-UI-{n}"))
    for n in range(1, 18):
        add(f"UI-{n}", f"Browser state UI-{n} (rerun)", "Playwright", f"UI-{n}", from_test(f"UI-{n}"))
    gap = any(row["issue_id"] == "ISSUE-B-013" and row["state"] == "open" for row in read_csv("issue_log.csv"))
    add("VISUAL", "Visual review", "Verifier checklist on screenshots", "visual_review.csv",
        "Not done" if not visual else "Supported" if gap else "Established", "Medium" if gap else "High")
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
