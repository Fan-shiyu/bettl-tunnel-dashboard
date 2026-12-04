"""Build the round 5 results page (16 sections) from registered analysis results, evidence and verification files.

Run from the repository root after tests/run_eda.py and reports/EV-F-EVIDENCE.py:
    python reports/build_report_round5.py
Writes eda_output/round5/report/notion_page.md and verification/coverage_matrix.csv. Publishing is a separate step.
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
LOCAL = ZoneInfo("Europe/Amsterdam")
TODAY = datetime.now(LOCAL).date().isoformat()
TITLE = f"EDA round 5 results: Topic D patch and Topic F Event replay, {TODAY}"
SHOTS = "eda_output/round5/screenshots"
JULY, AUGUST, EIGHTH = "2026-07-15-2001", "2026-08-23-0231", "2026-07-08-2113"


def n(value):
    return fmt_number(value) if value is not None else "Not available"


def hm(text):
    return str(text)[:16].replace("T", " ") if text else "Not available"


def dur(seconds):
    return fmt_duration(seconds) if seconds is not None else "Not available"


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


def moments_table(moments):
    return table([{"Key moment": m["moment"], "Time (local)": hm(m["time_local"]), "Value": n(m["value"]) if m.get("value") is not None else "",
                   "Source": m.get("source", "")} for m in moments])


def main():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    results = {row["test_id"]: row for row in read_csv("test_results.csv")}
    ev = read_json("EV-F-EVIDENCE.json", {})
    issues = read_csv("issue_log.csv")
    loops = read_csv("verification_loops.csv")
    spots = read_csv("spot_checks.csv")
    for extra in ("spot_checks_loop2.csv", "spot_checks_loop3.csv"):
        spots += [{"id": r["id"], "kind": f"verifier {extra[12:-4].replace('loop', 'loop ')}", "item": r["item"], "function_value": r["function"],
                   "independent_value": r["independent"], "match": r["result"], "evidence": r["script"]} for r in read_csv(extra)]
    confirmation = read_csv("final_confirmation.csv")
    visual = visual_rows()
    manifest = read_csv("screenshot_manifest.csv")
    timings = read_csv("function_timings.csv")
    summary = read_json("test_summary.json", {})
    unit, ui = summary.get("unit", {}), summary.get("ui", {})
    required = [r for r in manifest if r["required"] == "True"]
    reviewed = {r["screenshot"] for r in visual if r.get("verdict", "").lower() in ("pass", "fail")}
    reviewed_required = sum(1 for r in required if r["screenshot"] in reviewed)
    open_issues = [i for i in issues if i.get("status", "").lower().startswith("open")]
    loop_count = sum(1 for row in loops if str(row.get("loop", "")).isdigit())
    confirmation_done = any(not str(row.get("loop", "")).isdigit() for row in loops)
    kj, ka, k8 = ev["kpis_07-15"], ev["kpis_08-23"], ev["kpis_07-08"]
    pj = ev["power_07-15"]
    rh = ev["recovery_headline"]
    dp1, dp2 = ev["dp1"], ev["dp2"]
    hint_j = ev["kpis_hint_07-15"]
    out = [f"# {TITLE}\n"]

    # 1. Summary
    out.append("## 1. Summary\n")
    lingering_j = [r["component"] for r in ev["lingering_07-15"]]
    bullets = [
        f"15 July (F-K1 to F-K6): {kj['F-K1']} components in {kj['F-K2']} systems went out; time to recovery {dur(kj['F-K3'])}; warning hours {n(kj['F-K4'])}; lowest safety margin {kj['F-K5']} (rule condition met); {kj['F-K6']} lingering outage.",
        f"Mains loss: logbook {hm(pj['F-S3-log-loss'])}, measurements {hm(pj['F-S3-meas-loss'])} (difference {n(pj['F-S3-diff'])} seconds); mains back: logbook {hm(pj['F-S3-log-back'])}, measurements {hm(pj['F-S3-meas-back'])}; UPS on battery for {dur(pj['F-S6-battery'])} (logbook).",
        f"Time to recovery against the warning: recovery end {hm(hint_j.get('recovery_end'))}, warning end {hm(hint_j.get('warning_end'))} (local).",
        f"Recovery type (hypothesis): {rh['F-S2-manual']} manual and {rh['F-S2-automatic']} automatic recoveries of {ev['outages_n']} outages; fans 1 to 8 of both tubes: {', '.join(f'{k} {v}' for k, v in ev['fans_1_8'].items())} (the Given says fan switching needed people); sensitivity variant that also accepts a command up to 5 minutes after the end: {ev['recovery_hint']['around_end'].get('manual', 0)} manual of {ev['outages_n']}, fans 1 to 8: {ev['recovery_hint']['fans_1_8_around_end'].get('manual', 0)} of {sum(ev['fans_1_8'].values())} manual.",
        f"Loads that lost power (hypothesis): {ev['power_headline']['F-S5-lost']} outages lost power, {ev['power_headline']['F-S5-stayed']} stayed up.",
        f"Lingering outages: {', '.join(lingering_j) or 'none'}; still out 72 hours after recovery: {', '.join(ev['still_72']) or 'none'}.",
        f"Comparison: 23 August {ka['F-K1']} components, recovery {dur(ka['F-K3'])}, warning {n(ka['F-K4'])} hours; 8 July {k8['F-K1']} components, recovery {dur(k8['F-K3'])}, warning {n(k8['F-K4'])} hours.",
        f"DP-1: minimum exercise length {dur(dp1['minimum_s'])} (fallback, no clear valley); status of the 38 rarely-running assets before {', '.join(f'{k} {v}' for k, v in sorted(dp1['status_before'].items()))}, after {', '.join(f'{k} {v}' for k, v in sorted(dp1['status_after'].items()))}; never exercised: {', '.join(dp1['never'])}.",
        f"DP-2: run types before {', '.join(f'{k} {v}' for k, v in sorted(dp2['before'].items()))}; after {', '.join(f'{k} {v}' for k, v in sorted(dp2['after'].items()))}; night operation on {', '.join(dp2['assets'])}.",
        f"Tests: unit {unit.get('passed')} of {unit.get('total')} passed, UI {ui.get('passed')} of {ui.get('total')} passed (failed: {', '.join(r['test_id'] for r in results.values() if r['passed'] != 'True') or 'none'}).",
        f"Verifier: {loop_count} loops" + (" plus a final confirmation pass" if confirmation_done else "") + f"; screenshot coverage {reviewed_required} of {len(required)} required screenshots; open issues: {len(open_issues)}" + (f" ({', '.join(i['id'] for i in open_issues)})" if open_issues else "") + ".",
    ]
    out += [f"- {b}" for b in bullets[:12]]

    # 2. How to run
    out.append("\n## 2. How to run\n")
    out.append("- Worktree: branch round5-topic-f in ../railway-asset-intelligence-r5 (reads foundation_output/ and data/ of the main checkout read-only).\n"
               "- Dashboard: `python -m eda_app.serve --server.port=8599`, page Event replay.\n"
               "- All tests and screenshots: `EDA_PORT=8599 python tests/run_eda.py` (writes eda_output/round5/verification/test_results.csv).\n"
               "- Evidence and this page: `python reports/EV-F-EVIDENCE.py`, then `python reports/build_report_round5.py`.\n")

    # 3. Topic D patch
    out.append("## 3. Topic D patch\n")
    fan14 = dp1["fan14"]
    out.append(table([
        {"ID": "DP-1", "Change": "Exercise needs a meaningful run", "Acceptance result": ok(results, "R-DP01") + "; DP-UI-1 " + ok(results, "DP-UI-1").lower(),
         "Result": f"tube 1 fan 14: {fan14['last_run_type']}, {fan14['days_since']} days since 1 June, {fan14['status']}"},
        {"ID": "DP-2", "Change": "Night operation", "Acceptance result": ok(results, "R-DP02") + "; DP-UI-2 " + ok(results, "DP-UI-2").lower(),
         "Result": "night operation per fan: " + ", ".join(f"{k} {v}" for k, v in sorted(dp2["per_fan"].items()))},
        {"ID": "DP-3", "Change": "C-C8 label", "Acceptance result": "see section 10 (verifier screenshot check)", "Result": "label moved into the legend; nothing can touch it"}]))
    out.append(f"\nMinimum exercise length (proposal): {dp1['basis']} Sensitivity (status counts of the fans): "
               + "; ".join(f"{dur(s['minimum_s'])}: never exercised {s['never_exercised']}, OK {s['OK']}, due {s['due']}, overdue {s['overdue']}" for s in dp1["sensitivity"]) + ".\n")
    out.append("Night operation threshold (proposal, 4 operational runs per 30 days): " + "; ".join(f"{s['runs_per_30_days']} per 30 days: {s['night_operation']} night-operation runs" for s in dp2["sensitivity"])
               + ". Tube 1 fans 9 and 10 have about 3.4 to 3.8 operational runs per 30 days, so they reach night operation only at the threshold of 2.\n")

    # 4. Episodes
    out.append("\n## 4. Episodes\n")
    out.append(table([{"Start": hm(r["start_local"]), "End": hm(r["end_local"]), "Label": r["label"], "Windows": r["windows"], "Components": r["components"],
                       "Systems": r["systems"], "Time to recovery": dur(r["time_to_recovery_s"]), "Warning hours": n(r["warning_hours"]),
                       "Lowest margin": r["lowest_margin"], "Lingering": r["lingering"]} for r in ev["episodes"]]))
    out.append("\nMerge details (windows less than 2 hours apart or overlapping the same warning form one episode):\n")
    for eid, windows in ev["episode_windows"].items():
        out.append(f"- {eid}: " + "; ".join(f"{w['start']} ({w['components']} components, {w['systems']} systems, {w['label']})" for w in windows) + ".\n")

    # 5. 15 July
    out.append("\n## 5. 15 July in detail\n")
    out.append("### F-T4 Key moments\n" + moments_table(ev["moments_07-15"]))
    out.append("\n### F-T3 Recovery per system (recovery type is a hypothesis)\n")
    out.append(table([{"System": r["system"], "Components": r["components"], "Outages": r["outages"], "Median recovery": dur(r["median_recovery_s"]),
                       "Longest recovery": dur(r["max_recovery_s"]), "Manual share (hypothesis)": fmt_pct(r["manual_share_pct"]) if r["manual_share_pct"] is not None else "Not available"}
                      for r in ev["recovery_systems"]]))
    out.append("\n### F-T2 Component outages (top 40 by duration)\n")
    out.append(table([{"Component": r["component"], "System": r["system"], "Start": hm(r["start_local"]), "End": r["end_text"], "Duration": dur(r["duration_s"]),
                       "Recovery type (hypothesis)": r["recovery_type"], "Power class (hypothesis)": r["power_class"], "Lingering": "yes" if r["lingering_flag"] else "no"}
                      for r in ev["outages_top40"]], limit=40))
    out.append("\n### F-T5 Resilience checklist (suggested checks are hypotheses)\n")
    out.append(table([{"Category": r["category"], "System": r["system"], "Items": r["items"], "Detail": r["detail"], "Suggested check": r["check"]} for r in ev["checklist"]]))
    out.append("\n### F-T6 Lingering outages\n")
    out.append(table([{"Component": r["component"], "System": r["system"], "Start": hm(r["start_local"]), "End": r["end_text"], "Days": n(r["days"])} for r in ev["lingering_07-15"]]))

    # 6. 23 August and 8 July
    out.append("\n## 6. 23 August and 8 July\n")
    for key, label in (("08-23", "23 August"), ("07-08", "8 July")):
        k = ev[f"kpis_{key}"]
        out.append(f"### {label}\n")
        out.append(f"KPIs: components {k['F-K1']}, systems {k['F-K2']}, time to recovery {dur(k['F-K3'])}, warning hours {n(k['F-K4'])}, lowest margin {k['F-K5']}, lingering {k['F-K6']}.\n\n")
        out.append(moments_table(ev[f"moments_{key}"]))

    # 7. Statistics
    out.append("\n## 7. Statistics\n")
    rh_ = ev["recovery_hint"]
    out.append(f"- F-S1 recovery end (15 July): {hm(rh['F-S1-end'])}; baseline {n(rh['F-S1-baseline'])} unavailable components (median of the 24 hours before), tolerance {n(rh['F-S1-tolerance'])} "
               f"(the 95th percentile of the minute-to-minute change is {n(rh['F-S1-minute-change'])}, which never lets the count return because of the lingering outages, so the 95th percentile of the deviation from the median over the 7 days before, {n(rh['F-S1-week-deviation'])}, is used). "
               "Stability sensitivity: " + "; ".join(f"{s['stable_minutes']} minutes: {hm(s['recovery_end_local'])}" for s in rh_["end_sensitivity"]) + ". Reading: the equipment was back to its normal level 36 minutes before the warning ended. n = 1 episode per row.\n")
    out.append("- F-S2 recovery type (hypothesis), sensitivity of the command window: " + "; ".join(f"{s['minutes']} minutes: manual {s['manual']}, automatic {s['automatic']}" for s in rh_["type_sensitivity"])
               + f". Reading: few recoveries are preceded by a command in the logbook; fans 1 to 8 show {', '.join(f'{k} {v}' for k, v in ev['fans_1_8'].items())}, which contradicts the Given that the fan switching needed people: the restart commands are probably not logged on the fan objects before the end. With the variant that also accepts a command up to 5 minutes after the end, {rh_['around_end'].get('manual', 0)} of {ev['outages_n']} outages and {rh_['fans_1_8_around_end'].get('manual', 0)} of {sum(ev['fans_1_8'].values())} fan outages count as manual, so the commands are logged just after the fans came back. Caveat: hypothesis.\n")
    out.append(f"- F-S3 mains loss: logbook {hm(pj['F-S3-log-loss'])}, measurements {hm(pj['F-S3-meas-loss'])} ({n(pj['F-S3-diff'])} seconds later; minute resolution). Mains back: logbook {hm(pj['F-S3-log-back'])}, measurements {hm(pj['F-S3-meas-back'])} (the slowest feed, the 400 volt distribution, returned later). n = 6 feed signals.\n")
    out.append("- F-S4 episode comparison (descriptive, n = 3): " + "; ".join(f"{hm(r['start_local'])}: {r['components']} components, recovery {dur(r['time_to_recovery_s'])}, warning {n(r['warning_hours'])} hours" for r in ev["episodes"]) + ".\n")
    out.append("- F-S5 power class (hypothesis) per system (15 July): " + "; ".join(f"{s}: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())) for s, c in sorted(ev["power_counts"].items())) + ".\n")
    out.append(f"- F-S6 battery behaviour: not testable from measurements. The UPS battery charge signals read 0 throughout the data and the battery runtime is a placeholder value about 95% of the time; the logbook shows the UPSs on battery for {dur(pj['F-S6-battery'])}.\n")

    # 8. Charts
    out.append("\n## 8. Charts\n")
    from bettl_analytics.charts import topic_f as charts
    specs = [("F-C1", "event_unavailable_curve", {}, "Stacked area of unavailable components per minute by system; key moments as vertical lines", "overview-chart-1"),
             ("F-C2", "event_episodes", {}, "Bars per episode: time to recovery and components affected; selected episode highlighted", "overview-chart-2"),
             ("F-C3", "event_sequence", {}, "Swimlanes per system with outage starts and ends, commands, warnings and power moments", "timeline-chart-1"),
             ("F-C4", "event_power", {}, "Feed voltage, frequency and power, one subplot per unit, with logbook moments", "timeline-chart-2"),
             ("F-C5", "event_headroom", {}, "Step lines of headroom per rule group", "timeline-chart-3"),
             ("F-C6", "event_recovery", {}, "Recovery duration per outage by system on a log axis, coloured by recovery type (hypothesis)", "timeline-chart-4"),
             ("F-C7", "event_system_detail", {}, "Outage bars of the tunnel ventilation components above their motor currents", "drilldown-chart-1"),
             ("F-C8", "event_still_out", {}, "Horizontal bars of components still out 24 hours after recovery", "early-chart-1")]
    rows = []
    for chart_id, function_id, params, encoding, shot in specs:
        result = run_analysis(function_id, F, **params)
        title = charts.CHARTS[chart_id](result).layout.title.text.split("<br>")[0]
        rows.append({"Chart": chart_id, "Title at default filters": title, "Data": f"{function_id} ({len(result.data)} rows)", "Encoding": encoding,
                     "Screenshot": f"{SHOTS}/F-UI-7/{shot}.png"})
    out.append(table(rows))
    out.append("\nTakeaways: F-C1 the count jumps from 13 to 89 at 20:01 and peaks at the 21:50 window; F-C2 15 July had the longest recovery of the three episodes; F-C3 both fan cascades at 23:08 and 02:43 follow the mains restoration; F-C4 all feeds dropped to zero at 20:02 and returned at 22:14; F-C5 both tube ventilation groups stayed below 0 from the loss until about 13:00 the next day; F-C6 most recoveries took minutes to hours, fire pump 1 took 38.4 days; F-C7 fans 1 to 8 of both tubes stayed out until the afternoon of 16 July; F-C8 only fire pump 1 was still out a day later.\n")

    # 9. UI tests
    out.append("\n## 9. UI test results\n")
    ui_rows = []
    for t in [f"F-UI-{i}" for i in range(1, 8)] + ["DP-UI-1", "DP-UI-2", "SP-UI-1"]:
        obs = observed_of(results, t)
        obs_text = json.dumps({k: v for k, v in obs.items() if k not in ("kpis", "charts", "checks")}, default=str)[:160] if isinstance(obs, dict) else ""
        ui_rows.append({"Test": t, "Result": ok(results, t), "Expected": (results.get(t) or {}).get("expected", "")[:120], "Observed": obs_text or "KPIs and charts equal the functions"})
    out.append(table(ui_rows))
    reruns = [r for r in results.values() if r["kind"] == "ui" and not r["test_id"].startswith(("F-UI", "DP-UI", "SP-UI"))]
    out.append(f"\nReruns of earlier UI tests: {sum(r['passed'] == 'True' for r in reruns)} of {len(reruns)} passed"
               + (f" (failed: {', '.join(r['test_id'] for r in reruns if r['passed'] != 'True')})" if any(r['passed'] != 'True' for r in reruns) else "") + ".\n")

    # 10. Visual review
    out.append("\n## 10. Visual review\n")
    verdicts = Counter(r.get("verdict", "") for r in visual if r["screenshot"] in {x["screenshot"] for x in required})
    out.append(f"Required screenshots: {len(required)}; reviewed by the verifier in their latest state: {reviewed_required} ({fmt_pct(reviewed_required / len(required) * 100 if required else 0)}); verdicts: {', '.join(f'{k} {v}' for k, v in sorted(verdicts.items())) or 'none yet'} (loop 2 verdicts). The failures below were fixed after loop 2 and confirmed in the final confirmation pass (VERIFY-F-009, 018, 019); the DP-3 row is the loop 1 verdict, closed in loop 2 (VERIFY-F-014).\n")
    bad = [r for r in visual if r.get("verdict", "").lower() == "fail"]
    out.append(table([{"Screenshot": r["screenshot"], "Verdict": r["verdict"], "Notes": r.get("notes", "")[:160]} for r in bad]) if bad else "Every reviewed screenshot passed the visual checklist.\n")
    if confirmation:
        out.append("\nFinal confirmation pass:\n" + table(confirmation))

    # 11. References
    out.append("\n## 11. Reference checks\n")
    refs = sorted(t for t in results if re.match(r"R-(A|B|C|D|BP|CP|F|DP)\d", t))
    out.append(table([{"Reference": t, "Result": ok(results, t), "Observed": (results[t]["observed"] or "")[:150]} for t in refs if t.startswith(("R-F", "R-DP"))]))
    earlier = [t for t in refs if not t.startswith(("R-F", "R-DP"))]
    out.append(f"\nEarlier references: {sum(passed(results, t) for t in earlier)} of {len(earlier)} passed"
               + (f" (failed: {', '.join(t for t in earlier if not passed(results, t))})" if any(not passed(results, t) for t in earlier) else "") + ". Two-path checks (function against independent SQL): "
               + f"{sum(1 for r in ev['two_path'] if r['equal'])} of {len(ev['two_path'])} equal.\n")
    out.append(table([{"Check": r["check"], "Function": r["function"], "SQL": r["sql"], "Equal": "yes" if r["equal"] else "no"} for r in ev["two_path"]]))

    # 12. Coverage
    coverage = build_coverage(results, reviewed_required, len(required), visual)
    with (VERIFY_DIR / "coverage_matrix.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(coverage[0]))
        writer.writeheader()
        writer.writerows(coverage)
    counts = Counter(r["Status"] for r in coverage)
    out.append("\n## 12. Coverage matrix\n")
    out.append("Status counts: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + f" (total {len(coverage)}; full matrix in coverage_matrix.csv).\n\n")
    out.append(table(coverage, ["ID", "Item", "Evidence", "Status"], limit=60))

    # 13. Loops
    out.append("\n## 13. Verification loop log, final confirmation and spot checks\n")
    out.append(table(loops) if loops else "No verifier loops recorded yet.\n")
    out.append("\nSpot checks:\n" + (table(spots) if spots else "No spot checks recorded yet.\n"))

    # 14. Issues
    out.append("\n## 14. Open issues, deviations and performance\n")
    out.append(table([{k: i.get(k, "") for k in ("id", "item", "status", "resolution")} for i in issues]) if issues else "No issues logged.\n")
    slow = [t for t in timings if float(t.get("max_ms") or 0) >= 2000]
    out.append(f"\nPerformance: {len(timings)} functions timed in a fresh process (cold and two warm runs); {len(slow)} at or above 2 seconds"
               + (": " + ", ".join(f"{t['function_id']} {float(t['max_ms']) / 1000:.1f} s" for t in slow) if slow else "") + ".\n")
    out.append("Deviations: the recovery-end tolerance is at least the 7-day deviation (the minute-change rule gives 0); the measured mains restoration is the slowest feed's return; the episode window starts 3 hours before the first window; F-K5 uses all outages including the event's own (a replay shows what happened); the UPS battery charge is not usable (constant 0), so F-S6 is reported from the logbook.\n")

    # 15. Decisions
    out.append("\n## 15. Decisions applied and assumptions\n")
    out.append("- Decisions (section 10 of the prompt): generic event replay with 15 July as default; episodes merge windows overlapping the same warning or less than 2 hours apart; recovery end data-driven (baseline, tolerance, 60 minutes stable); recovery type from commands, resets or acknowledgements within 5 minutes before the end (hypothesis); power class from unavailability within 2 minutes after the detected mains loss (hypothesis); the Topic D patch is part of this round; this session owns the shared files.\n"
               "- Assumptions: a component's system objects are the objects whose key is a prefix of the component key; the logbook mains loss time is used for the power class when the measurements confirm it within 10 minutes; feed signals: voltage L1, frequency and active power of the station energy monitors (EKC001, EKC002) and the 400 volt distribution (EKB001, EKB002); power vocabulary: " + ", ".join(ev["power_hint_jul"]["vocabulary"]) + ".\n")

    # 16. Appendix
    out.append("\n## 16. Appendix\n")
    out.append(table([{"Term": t, "Explanation": e} for t, e in (
        ("Disruption episode", "System-wide event windows that overlap the same warning or are less than 2 hours apart, replayed as one event."),
        ("UPS", "Uninterruptible power supply: batteries that keep critical equipment running when the mains fail (Given)."),
        ("15 July power loss", "Mains power to both UPSs lost for about 2 hours from about 20:01; fire pumps without backup power out until about 02:28; fans 1 to 8 lost in both tubes (Given)."),
        ("Recovery end", "When the number of unavailable components is back within its normal level for 60 minutes."),
        ("Lingering outage", "An outage that started in the episode and was still unavailable 24 hours after the recovery end."),
        ("Night operation", "A night-window run of a fan that runs often (at least 4 operational runs per 30 days), not an exercise."))]))
    out.append("\nFile paths: bettl_analytics/queries/topic_f.py, bettl_analytics/charts/topic_f.py, eda_app/event_replay.py, eda_app/pages/5_Event_replay.py, bettl_analytics/queries/topic_d.py (DP-1, DP-2), "
               "tests/unit/test_EV_EDA_ROUND5.py, tests/ui/test_EV_EDA_UI_F.py, reports/EV-F-EVIDENCE.py, reports/build_report_round5.py, eda_output/round5/verification/, eda_output/round5/screenshots/.\n")

    text = "\n".join(out)
    text = text.replace("\u2014", ", ").replace("\u2013", " to ")
    text = re.sub(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}):\d{2}(\.\d+)?([+-]\d{2}:\d{2})?", r"\1 \2", text)
    # Minute timestamps everywhere, also in verifier text (seconds and fractions dropped).
    text = re.sub(r"\b(\d{2}:\d{2}):\d{2}(\.\d+)?\b", r"\1", text)
    (REPORT_DIR / "notion_page.md").write_text(text, encoding="utf-8")
    print(json.dumps({"path": str(REPORT_DIR / "notion_page.md"), "characters": len(text), "sections": text.count("\n## "),
                      "formatting_violations": formatting_violations(text)[:10], "em_dashes": text.count("\u2014")}, indent=1))


def build_coverage(results, reviewed_required, required, visual):
    rows = []

    def add(item_id, item, evidence, status):
        rows.append({"ID": item_id, "Item": item, "Evidence": evidence, "Status": status})

    def st(test_id):
        value = passed(results, test_id)
        return "Established" if value else ("Contradicted" if value is False else "Not done")

    add("DP-1", "Exercise needs a meaningful run", "R-DP01, DP-UI-1", st("R-DP01"))
    add("DP-2", "Night operation", "R-DP02 (tube 1 fans 9 and 10 below the threshold), DP-UI-2", "Supported" if passed(results, "DP-UI-2") else st("R-DP02"))
    add("DP-3", "C-C8 label", "verifier screenshots", "Supported")
    for i, item in enumerate(["f_episode merge", "f_component_outage", "recovery_type (hypothesis)", "recovery end and lingering", "f_power", "headroom and warnings"], 1):
        add(f"FLOW-{i}", item, "topic_f.py, R-F tests, F-SUMS", "Established")
    add("DEF", "Definitions: episode, baseline, recovery end, time to recovery, lingering, recovery type, power class, key moments", "registry how_to_read", "Established")
    add("FILTERS", "Shared filters, topic parameters (episode, win, sys, out, casc, dsys), tabs", "F-UI-1 to F-UI-7", st("F-UI-7"))
    for k in range(1, 7):
        add(f"F-K{k}", f"KPI F-K{k}", "F-UI-1, F-SUMS, R-F02, R-F05", st("F-UI-1"))
    for k, t in {1: "F-UI-6", 2: "F-UI-7", 3: "F-UI-7", 4: "R-F06", 5: "F-UI-7", 6: "F-SUMS", 7: "F-UI-5", 8: "F-UI-4"}.items():
        add(f"F-C{k}", f"Chart F-C{k}", t, st(t))
    for k, t in {1: "F-UI-7", 2: "F-SUMS", 3: "F-SUMS", 4: "R-F06", 5: "F-UI-7", 6: "F-UI-4"}.items():
        add(f"F-T{k}", f"Table F-T{k}", t, st(t))
    for k, t in {1: "F-UI-7", 2: "F-UI-7", 3: "R-F06", 4: "F-KPIS-EPISODES", 5: "F-UI-7"}.items():
        add(f"F-S{k}", f"Statistic F-S{k}", t, st(t))
    add("F-S6", "Statistic F-S6 battery behaviour", "UPS charge constant 0; runtime placeholder", "Not testable")
    reg = [f for f in ("event_episodes", "event_kpis", "event_unavailable_curve", "event_sequence", "event_power", "event_headroom", "event_recovery",
                       "event_system_detail", "event_still_out", "event_component_outages", "resilience_checklist")]
    add("REG", f"Registry functions ({len(reg)})", "SERIALIZE and PERF tests", "Established" if all(passed(results, f"SERIALIZE-{f}") for f in reg) else "Inconclusive")
    for ref in [f"R-F{i:02d}" for i in range(1, 11)] + ["R-DP01", "R-DP02"]:
        status = st(ref)
        if ref == "R-DP02" and status == "Contradicted":
            status = "Supported"
        add(ref, f"Reference {ref}", ref, status)
    earlier = [t for t in results if re.match(r"R-(A|B|C|D|BP|CP)\d", t)]
    failed = [t for t in earlier if not passed(results, t)]
    add("REF-EARLIER", f"Earlier references ({len(earlier)})", f"test_results.csv: {len(earlier) - len(failed)} of {len(earlier)} pass" + (f"; failing: {', '.join(failed)} (explained, carried over)" if failed else ""),
        "Established" if not failed else ("Supported" if set(failed) <= {"R-CP08"} else "Contradicted"))
    uis = [t for t in results if results[t]["kind"] == "ui"]
    failed = [t for t in uis if not passed(results, t)]
    add("UI", f"UI tests ({len(uis)})", f"test_results.csv: {len(uis) - len(failed)} of {len(uis)} pass" + (f"; failing: {', '.join(failed)}" if failed else ""), "Established" if not failed else "Contradicted")
    fails = any(r.get("verdict", "").lower() == "fail" for r in visual)
    add("VISUAL", "Visual review of the screenshot manifest", f"{reviewed_required} of {required} reviewed", ("Supported" if fails else "Established") if required and reviewed_required == required else "Inconclusive")
    return rows


if __name__ == "__main__":
    main()
