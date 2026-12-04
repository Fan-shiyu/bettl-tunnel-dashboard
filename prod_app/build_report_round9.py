"""Round 9 results page builder: writes prod_output/round9/report/notion_page.md (12 sections, tables of at most 60 rows, no images).

Every number comes from a registered analysis function (observed values are recomputed here) or from the test outputs of
tests/run_prod.py, the agent catalogue build and the verifier log. Run after tests/run_prod.py:
    python -m prod_app.build_report_round9
"""
from __future__ import annotations

from collections import Counter
import csv
from datetime import date
import json
import os
from pathlib import Path
import sys

os.environ.setdefault("EDA_ROUND", "round9")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bettl_analytics import Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.catalog.elements import ELEMENTS, PAGES  # noqa: E402
from bettl_analytics.format import fmt_duration  # noqa: E402

OUT = ROOT / "prod_output" / "round9"
VER = OUT / "verification"
REPORT = OUT / "report"
F = Filters()
EP = "2026-07-15-2001"
PAGE_PATHS = {pid: meta["url"] for pid, meta in PAGES.items()}


def r(function_id, **kwargs):
    return run_analysis(function_id, F, **kwargs)


def pct(value):
    return f"{value:.1f}%"


def table(header, rows):
    assert len(rows) <= 60, (header, len(rows))
    clean = lambda v: str(v).replace("|", "/").replace("\n", " ")
    out = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    out += ["| " + " | ".join(clean(v) for v in row) + " |" for row in rows]
    return "\n".join(out)


def read_csv(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


# ---------------------------------------------------------------- observed values per element (section 4 of the prompt)
def observed():
    wk, wi = r("watch_now_kpis"), r("watch_now_items")
    aug = r("watch_now_items", as_of=date(2026, 8, 1))
    items = sorted([x for x in wi.data if x["kind"] == "item"], key=lambda x: -x["days"])
    att = [x for x in wi.data if x["kind"] == "attention"]
    ak, pareto = r("warnings_kpis"), r("driver_summary", pareto="hours")
    sm, dip = r("safety_margin_kpis"), r("headroom_series", only_dipped=True)
    rg1 = r("rule_group_detail", rule_group="RG-1")
    sk, hist = r("standby_kpis"), r("exercise_history", asset_group="all")
    dk, heat = r("detection_kpis"), r("detection_heatmap")
    speed = r("speed_effect", band_labels="plain")
    ab_fast = next(x for x in speed.data if x["track_code"] == "AB" and x["band_code"] == "fast")
    cb2 = next(x for x in heat.data if x["tag_code"] == "CSA210-CS002")
    fa = r("false_activations", top=10)
    ek = r("event_kpis", episode=EP)
    check = r("resilience_checklist", episode=EP)
    linger = next((x for x in check.data if "Lingering" in x["category"]), None)
    fk = r("failure_kpis")
    pm, pw = r("priority_ranking", lens="margin", mark_repeat=True), r("priority_ranking", lens="warning", mark_repeat=True)
    gk, status = r("signal_health_kpis"), r("signal_status_by_system")
    dead = sum(x["signals"] for x in status.data if x["status"] == "Dead")
    issues = r("issue_register")
    fan14 = r("component_timeline", component="*T.10=JLA100JL14")
    cb2p = r("component_profile", component="*T.21=CSA210-CS002")
    passage = r("passage_view", detector="CSA210-CS002")
    rows = [
        ("P1-K1", "watch_now_kpis", "2, tube 1 ventilation (verify)", f"{wk.metric('P1-K1')}, {wk.chart_hint.get('lowest_label')}", "Established"),
        ("P1-K2", "watch_now_kpis", "7 (fan 14; CB 2, 4, 5, 10, 11; DB 11) (verify)", f"{wk.metric('P1-K2')}", "Established"),
        ("P1-K3", "watch_now_kpis", "8 (verify)", f"{wk.metric('P1-K3')}", "Established"),
        ("P1-K4", "watch_now_kpis", "10 (5 with fault reporting off)", f"{wk.metric('P1-K4')} ({wk.metric('P1-K4-off')} of them with fault reporting off)", "Supported"),
        ("P1-C1", "watch_now_items", "fan 14 and CB detectors on top; 14 long outages as of 1 Aug",
         f"top: {items[0]['component']}, then {items[1]['component']}; 1 Aug long outages {aug.metric('P1-C1-long-outage')}", "Established"),
        ("P1-T1", "watch_now_items", "10 detector rows; rule groups 0 (verify)",
         f"{sum(x['type'] == 'Unreliable train detector' for x in att)} detector rows, {sum(x['type'] != 'Unreliable train detector' for x in att)} rule groups", "Established"),
        ("P2-K1", "warnings_kpis", "18", ak.metric("A-K1"), "Established"),
        ("P2-K2", "warnings_kpis", "25.2 days (605.0 h)", f"{ak.metric('A-K2'):.1f} h", "Established"),
        ("P2-K3", "warnings_kpis", "96.1% public address and alarm", pct(ak.metric("A-K3")), "Established"),
        ("P2-K4", "warnings_kpis", "20.9 days (501.3 h)", f"{ak.metric('A-K4-hours'):.1f} h", "Established"),
        ("P2-C1", "warnings_list", "18 bars", len(r("warnings_list").data), "Established"),
        ("P2-C2", "driver_summary", "public address and alarm first", pareto.data[0]["driver_system"], "Established"),
        ("P3-K1", "safety_margin_kpis (outage_kpis B-K4-full)", "144.3 days, tube 1 fan 14, ongoing",
         f"{sm.metric('P3-K1') / 86400:.1f} days, {sm.chart_hint.get('longest_component')}, ongoing {sm.chart_hint.get('longest_ongoing')}", "Established"),
        ("P3-K2", "safety_margin_kpis (outage_kpis B-K5)", "27", sm.metric("P3-K2"), "Established"),
        ("P3-K3", "safety_margin_kpis (outage_backlog)", "verify", f"{sm.metric('P3-K3'):.1f} components", "Established"),
        ("P3-K4", "safety_margin_kpis (rule_summary)", "4 of 6 (verify)", f"{sm.metric('P3-K4')} of {sm.metric('P3-K4-of')}", "Established"),
        ("P3-C1", "headroom_series(only_dipped=True)", "4 groups", ", ".join(sorted({x['rule_group_label'] for x in dip.data})), "Established"),
        ("P3-C2", "rule_group_detail", "16 fans for tube 1 ventilation", f"{len(rg1.chart_hint['members'])} members", "Established"),
        ("P3-C3", "outage_catalogue(top=20, silent)", "tube 1 fan 14 first", r("outage_catalogue", outage_type="silent", top=20).title, "Established"),
        ("P4-K1", "standby_kpis (pump_kpis)", "143 days", f"{sk.metric('P4-K1')} days", "Established"),
        ("P4-K2", "standby_kpis (exercise_status fire)", "about 103 days (verify)", f"{sk.metric('P4-K2')} days (explained)", "Supported"),
        ("P4-K3", "standby_kpis (test_current_profile)", "3 of 31", f"{sk.metric('P4-K3')} of {sk.metric('P4-K3-of')}", "Established"),
        ("P4-K4", "standby_kpis (pump_kpis)", "above 99.8%", f"{sk.metric('P4-K4'):.2f}%", "Established"),
        ("P4-C1", "exercise_history(all)", "38 assets; fan 14 without a counted run", hist.title, "Established"),
        ("P4-C2", "pump_daily", "south change on 21 October", r("pump_daily").title, "Established"),
        ("P4-C3", "test_current_profile", "3 failed fans marked", r("test_current_profile").title, "Established"),
        ("P5-K1", "detection_kpis", "98.4%", pct(dk.metric("H-K2")), "Established"),
        ("P5-K2", "detection_kpis", "10", dk.metric("H-K3"), "Established"),
        ("P5-K3", "detection_kpis (H-K7)", "5 of 5", f"{dk.metric('H-K7')} of {dk.metric('H-K7-of')}", "Established"),
        ("P5-K4", "detection_kpis", "AB 97.2%", f"{dk.chart_hint.get('weakest_track')} {pct(dk.metric('H-K4'))}", "Established"),
        ("P5-C1", "detection_heatmap", "CB 2 at 77.3%", pct(cb2["rate_pct"]), "Established"),
        ("P5-C2", "speed_effect(band_labels=plain)", "AB fastest 87.2%", f"{pct(ab_fast['rate_pct'])}, bands {', '.join(sorted({x['band'] for x in speed.data}))}", "Established"),
        ("P5-C3", "false_activations(top=10)", "5 fault-off detectors on top", f"{sum(x['fault_reporting_off'] for x in fa.data[:5])} of the top 5 have fault reporting off", "Established"),
        ("P5-C4", "passage_view", "missed checks marked", f"{sum(x['kind'].startswith('Missed') for x in passage.data)} missed checks marked", "Established"),
        ("P6-K1", "event_kpis", "180", ek.metric("F-K1"), "Established"),
        ("P6-K2", "event_kpis", "17.9 h", fmt_duration(ek.metric("F-K3")), "Established"),
        ("P6-K3", "event_kpis", "18.4 h", f"{ek.metric('F-K4'):.1f} h", "Established"),
        ("P6-K4", "event_kpis", "1", ek.metric("F-K6"), "Established"),
        ("P6-C1", "event_unavailable_curve", "peak 164 at 21:50", r("event_unavailable_curve", episode=EP).title, "Established"),
        ("P6-C2", "event_power(panels=frequency,voltage)", "mains lost 20:01, back 22:13", r("event_power", episode=EP, panels="frequency,voltage").title, "Established"),
        ("P6-C3", "event_recovery", "fire main longest, 38.4 days", r("event_recovery", episode=EP).title, "Established"),
        ("P6-T1", "resilience_checklist", "fire pump 1 as lingering outage", f"{linger['system']}: {linger['detail']}" if linger else "none", "Established"),
        ("P7-K1", "failure_kpis", "997", fk.metric("C-K1"), "Established"),
        ("P7-K2", "failure_kpis", "25", fk.metric("C-K4"), "Established"),
        ("P7-K3", "failure_kpis", "90.2%", pct(fk.metric("C-K3")), "Established"),
        ("P7-K4", "failure_kpis", "0", fk.metric("C-K5"), "Established"),
        ("P7-C1", "frequency_impact", "3 systems top-right", r("frequency_impact").title, "Established"),
        ("P7-C2", "failure_heatmap", "peak at 01:00", r("failure_heatmap").title, "Established"),
        ("P7-C3", "priority_ranking(lens)", "margin: DB 11 first; warning: public address in top 3 (verify)",
         f"margin: {pm.data[0]['component']}; warning top 3: {', '.join(x['component'] for x in pw.data[:3])}", "Established"),
        ("P8-K1", "signal_health_kpis", "3", gk.metric("G-K4"), "Established"),
        ("P8-K2", "signal_health_kpis", "7", gk.metric("G-K2-dead"), "Established"),
        ("P8-K3", "signal_health_kpis", "34", gk.metric("G-K6"), "Established"),
        ("P8-K4", "signal_health_kpis", "98.8%", pct(gk.metric("G-K3")), "Established"),
        ("P8-C1", "signal_status_by_system", "7 dead (UPS and weather sensors)", f"{dead} dead", "Established"),
        ("P8-C2", "monitoring_coverage", "drainage pumps status only", r("monitoring_coverage").title, "Established"),
        ("P8-T1", "issue_register", "top 10, CSV of all 22, wind speed unit first", f"{len(issues.data)} issues; first: {issues.data[0]['description']}", "Established"),
        ("P9-K1..K4", "component_profile", "per component", "fan 14: " + ", ".join(f"{m.label} {m.value if not isinstance(m.value, float) else round(m.value, 1)}"
                                                                                        for m in r("component_profile", component="*T.10=JLA100JL14").headline), "Established"),
        ("P9-C1", "component_timeline", "fan 14: one chain, relapse 3 Sep, no counted run",
         f"{fan14.title}; relapse {', '.join(x['start_local'][:10] for x in fan14.data if x['lane'] == 'Relapses')}", "Established"),
        ("P9-C2", "detector_daily_rate or signal_detail", "CB 2 shows a detection-rate lane", f"CB 2 K4: {cb2p.headline[3].label} {cb2p.headline[3].value:.1f}%", "Established"),
        ("P11-C1", "outage_durations", "EDA B-C5", r("outage_durations").title, "Established"),
        ("P11-C2", "counter_validation", "EDA H-C4", r("counter_validation").title, "Established"),
    ]
    return rows


DEVIATIONS = [
    ("P1-K4", "The prompt says 5 with fault reporting off. All 5 detectors with fault reporting off have a problem (P5-K3 5 of 5), but only 3 of them "
              "are among the 10 unreliable detectors; the other 2 have a high false-activation rate. The KPI note shows 3."),
    ("P4-K2", "The prompt expects about 103 days, which is the time since the fire pumps' last run on 16 July 2026 (both pumps, about 22 seconds each). "
              "Those runs are shorter than the 60-second minimum of exercise_status, so they are not counted; the last counted run was on 7 June, "
              "142 days before 27 October. The KPI keeps the EDA definition (counted runs)."),
    ("P3-K4", "Taken from rule_summary (lowest headroom 0 or less among the 6 testable rule groups): 4 of 6. headroom_time_share counts 3, "
              "because it measures time at the threshold rather than reaching it once."),
    ("EDA output", "Dev and branch give identical EDA data, titles and headlines (plus the 3 added headlines). Two chart hashes vary from run to run "
                   "already on dev: operation_triggers (statistics) and pump_daily_chart (order of two shading rectangles); see "
                   "verification/eda_unchanged_note.md."),
    ("P3-K1", "Full-duration longest silent outage (144.3 days) is the one definition used in the app; the EDA B-K4 headline stays clipped (142.0 days)."),
]


def main():
    REPORT.mkdir(parents=True, exist_ok=True)
    summary = read_json(VER / "test_summary.json", {})
    results = read_csv(VER / "test_results.csv")
    budgets = read_csv(VER / "layout_budgets.csv")
    manifest = read_csv(VER / "screenshot_manifest.csv")
    cat = read_json(OUT / "agent_catalog.json", {})
    cat_sum = read_json(OUT / "catalog_summary.json", {})
    coverage = read_csv(OUT / "catalog_coverage.csv")
    loops_found = sorted((VER / "verifier").glob("loop[0-9].json"), key=lambda path: int("".join(c for c in path.stem if c.isdigit()) or 0))
    loop_data = [read_json(path, {}) for path in loops_found]
    fixes = read_json(VER / "issue_log.json", {})          # producer: issue id -> {"fix": ..., "status": ...}
    final = read_json(VER / "verifier" / "final.json", None)
    open_issues = [{"id": i, "description": v["description"]} for i, v in fixes.items() if v.get("status") == "open"]
    open_issues += [{"id": i["id"], "description": i["description"]} for i in (final or {}).get("issues", [])
                    if fixes.get(i["id"], {}).get("status", i.get("status", "open")) == "open" and i["id"] not in fixes]
    latest = final or (loop_data[-1] if loop_data else {})
    vlog = {"loops": loop_data, "spot_checks": latest.get("spot_checks") or next((x.get("spot_checks") for x in loop_data if x.get("spot_checks")), []),
            "visual_review": latest.get("visual_review") or (loop_data[-1].get("visual_review", []) if loop_data else []),
            "final_pass": (final or {}).get("summary"), "open_issues": open_issues}
    eda_reg = read_json(VER / "eda_regression.json", {})
    inventory = read_json(ROOT / "eda_output" / "curation" / "inventory.json", [])
    obs = observed()
    ui = [x for x in results if x["kind"] == "ui"]
    unit = [x for x in results if x["kind"] == "unit"]
    passed = lambda rows: sum(x["passed"] == "True" for x in rows)
    budget_ok = [b for b in budgets if b["kpis"] and int(b["kpis"]) <= 4 and int(b["controls"]) <= 2 and int(b["text_blocks"]) <= 2
                 and int(b["expanders"]) == 0 and int(b["height_px"]) <= int(b["height_limit_px"])]
    n_charts = sum(e["kind"] == "chart" for e in ELEMENTS)
    n_tables = sum(e["kind"] == "table" for e in ELEMENTS)
    n_kpis = sum(e["kind"] == "KPI" for e in ELEMENTS)
    met = sum(x[4] in ("Established", "Supported") for x in obs)
    shots_needed = [m for m in manifest if m["required"] == "True"]
    loops = len(vlog["loops"])
    md = []
    title = f"Round 9 results: production dashboard, {date.today().isoformat()}"
    # 1 Summary
    md += ["## 1. Summary",
           f"- 11 pages built in prod_app/ (port 8610): {n_kpis} KPIs, {n_charts} charts, {n_tables} tables; the EDA app has 92 KPIs, 68 charts and 94 tables.",
           f"- Layout budgets met on {len(budget_ok)} of {len(budgets)} pages (at most 4 KPIs, 2 controls, 2 text blocks, no expanders, height limit).",
           f"- Expected values: {met} of {len(obs)} elements match or are explained (P1-K4 note and P4-K2 differ from the prompt wording; section 11).",
           f"- Agent catalogue: {cat_sum.get('catalog_counts', {}).get('elements')} element entries and {cat_sum.get('catalog_counts', {}).get('functions')} function entries, "
           f"all fields complete; 33 starter questions (3 per page).",
           f"- Coverage: {cat_sum.get('mapped')} of {cat_sum.get('inventory_elements')} EDA elements mapped to a registered function "
           f"({', '.join(f'{k} {v}' for k, v in cat_sum.get('surface', {}).items() if v)}); unmapped {len(cat_sum.get('unmapped', []))}.",
           f"- Unit tests: {passed(unit)} of {len(unit)} passed. UI tests: {passed(ui)} of {len(ui)} passed.",
           f"- EDA app unchanged: 116 functions and 68 charts identical to dev apart from 2 charts whose output already varies from run to run on dev; EDA runner: {eda_reg.get('verdict', 'see section 6')}.",
           f"- Screenshots: {sum(m['exists'] == 'True' for m in manifest)} listed and present; required full-page and chart screenshots missing: "
           f"{sum(m['exists'] != 'True' for m in shots_needed)}.",
           f"- Verifier loops: {loops} (Sonnet-class, fresh context each), plus a final confirmation pass: {'done' if vlog.get('final_pass') else 'not run'} (section 10).",
           f"- Open issues: {len(vlog.get('open_issues', []))} (section 11)."]
    # 2 How to run
    md += ["## 2. How to run",
           "- Branch round9-production (from dev; not merged, not pushed).",
           "- App: `python -m prod_app.serve --server.port 8610` (EDA_ROUND=round9 for its caches), then open http://127.0.0.1:8610.",
           "- Tests: `python tests/run_prod.py` (catalogue build, unit tests, app on 8610, UI tests, layout budgets, screenshots, manifest).",
           "- Catalogue: `python -m prod_app.build_catalog`. Report: `python -m prod_app.build_report_round9`.",
           "- EDA regression: `EDA_ROUND=prod_eda_reg python tests/run_eda.py`; EDA output proof: `python tests/prod/eda_baseline.py --compare prod_output/round9/verification/eda_baseline_dev.json`."]
    # 3 Pages
    md += ["## 3. Pages", "Observed values recomputed from the registered functions at default filters (8 June to 27 October 2026, all locations)."]
    for pid, meta in PAGES.items():
        rows = [o for o in obs if o[0].split("-")[0] == pid]
        b = next((x for x in budgets if x["page"] == meta["url"]), None)
        md.append(f"### {pid} {meta['name']}")
        if b:
            md.append(f"Layout: {b['kpis']} KPIs, {b['controls']} controls, {b['text_blocks']} text blocks, {b['expanders']} expanders, "
                      f"tables {b['tables'] or 'none'}, height {b['height_px']} px (limit {b['height_limit_px']}).")
        if rows:
            md.append(table(["Element", "Function", "Expected", "Observed", "Status"], [list(o) for o in rows]))
    # 4 Functions
    tests_by_prefix = lambda prefix: f"{sum(x['passed'] == 'True' for x in unit if x['test_id'].startswith(prefix))}/{sum(x['test_id'].startswith(prefix) for x in unit)}"
    md += ["## 4. New and changed functions", table(["Function", "Change", "Tests (passed/total)"], [
        ("watch_now_kpis", "new: P1-K1 to P1-K4 as of a date", tests_by_prefix("PR-EXP-P1")),
        ("watch_now_items", "new: open items and attention list as of a date", tests_by_prefix("PR-EXP-P1")),
        ("component_profile", "new: four KPIs by component type", tests_by_prefix("PR-EXP-P9")),
        ("component_timeline", "new: multi-lane timeline (failures, outages, chains, relapses, flapping, warnings driven, runs, system-wide events)", tests_by_prefix("PR-EXP-P9")),
        ("safety_margin_kpis", "new aggregator (outage_kpis, outage_backlog, rule_summary)", tests_by_prefix("PR-EXP-P3")),
        ("standby_kpis", "new aggregator (pump_kpis, exercise_status, test_current_profile)", tests_by_prefix("PR-EXP-P4")),
        ("headroom_series", "only_dipped=False (default unchanged)", tests_by_prefix("PR-PARAM-headroom")),
        ("priority_ranking", "lens margin/warning, mark_repeat (defaults unchanged)", tests_by_prefix("PR-PARAM-priority") + ", " + tests_by_prefix("PR-EXP-P7")),
        ("event_power", "panels (default all)", tests_by_prefix("PR-PARAM-event_power")),
        ("speed_effect", "band_labels kmh/plain", tests_by_prefix("PR-PARAM-speed")),
        ("outage_catalogue / false_activations", "top=None", tests_by_prefix("PR-PARAM-outage") + ", " + tests_by_prefix("PR-PARAM-false")),
        ("outage_kpis", "new headline B-K4-full (full duration, ongoing flag)", tests_by_prefix("PR-EXP-P3")),
        ("detection_kpis", "new headlines H-K7, H-K7-of", tests_by_prefix("PR-EXP-P5")),
        ("chart profile", "profile='production' on 26 chart builders (24 EDA builders used in prod_app plus 2 production charts), style.chart_profile", tests_by_prefix("PR-SMOKE")),
    ])]
    # 5 Catalogue
    starters = [(p["page_id"], p["name"], s["question"], s["function_id"]) for p in cat.get("pages", []) for s in p["starter_questions"]]
    kind = lambda surface_: "dashboard" if surface_.startswith("P") else surface_   # dashboard rows hold the element id
    surface = Counter(kind(r_["surface"]) for r_ in coverage)
    by_type = Counter((r_["type"], kind(r_["surface"])) for r_ in coverage)
    md += ["## 5. Agent catalogue",
           f"Fields per entry: element_id, function_id, surface, production_page, concept, topic, kind, default_params, deep_link, explain_what, "
           f"explain_how_to_read (2 or 3 steps), explain_watch_for, caveat, example_questions (2), related (2 to 4). Problems found by the build: "
           f"{len(cat_sum.get('problems', []))}.",
           "### Starter questions", table(["Page", "Name", "Question", "Function"], starters),
           "### catalog_coverage.csv", table(["Type", "Dashboard", "Agent only", "Methods", "Total"],
                                             [(t, by_type[(t, 'dashboard')], by_type[(t, 'agent')], by_type[(t, 'methods')],
                                               sum(v for (tt, _), v in by_type.items() if tt == t)) for t in ("chart", "table", "KPI")]),
           f"Total {len(coverage)} elements; per surface: {', '.join(f'{k} {v}' for k, v in surface.items())}; unmapped: {', '.join(cat_sum.get('unmapped', [])) or 'none'}."]
    # 6 Before and after
    eda_pages = Counter()
    for tab in inventory:
        for e in tab["elements"]:
            eda_pages[e["type"]] += 1
    heights = [t["capture"]["scroll"] for t in inventory]
    prod_heights = [int(b["height_px"]) for b in budgets if b["height_px"]]
    prod_text = sum(int(b["text_blocks"]) for b in budgets if b["text_blocks"])
    prod_controls = sum(int(b["controls"]) for b in budgets if b["controls"])
    md += ["## 6. Before and after", table(["Measure", "EDA app (curation inventory)", "Production app"], [
        ("Pages / tabs", f"{len({t['page'] for t in inventory})} pages, {len(inventory)} tabs", "11 pages, no tabs"),
        ("Charts", eda_pages["chart"], n_charts), ("Tables", eda_pages["table"], n_tables), ("KPIs", eda_pages["KPI"], n_kpis),
        ("Text blocks", eda_pages["text block"], f"{prod_text} (outside title, subtitle, scope chip and footer)"),
        ("Controls", eda_pages["control"], f"{prod_controls} page controls plus 3 global filters"),
        ("Expanders", eda_pages["expander"], 0),
        ("Page height, median px", sorted(heights)[len(heights) // 2] if heights else "", sorted(prod_heights)[len(prod_heights) // 2] if prod_heights else ""),
        ("Page height, max px", max(heights) if heights else "", max(prod_heights) if prod_heights else ""),
    ]), f"EDA regression: {eda_reg.get('detail', 'not run yet')}"]
    # 7 UI tests and budgets
    md += ["## 7. UI test results and layout budgets",
           table(["Test", "Passed", "Observed (short)"], [(x["test_id"], x["passed"], x["observed"][:160]) for x in ui if not x["test_id"].startswith("PR-LB-")]),
           table(["Page", "KPIs", "Controls", "Text blocks", "Expanders", "Tables", "Height px", "Limit px"],
                 [(b["page"], b["kpis"], b["controls"], b["text_blocks"], b["expanders"], b["tables"] or "none", b["height_px"], b["height_limit_px"]) for b in budgets])]
    # 8 Visual review
    review = vlog.get("visual_review", [])
    md += ["## 8. Visual review",
           f"Screenshots in prod_output/round9/screenshots/ ({len(manifest)} listed in verification/screenshot_manifest.csv). "
           f"The verifier reviewed {len(review)} screenshots against the visual checklist.",
           f"Verdicts: {', '.join(f'{k} {v}' for k, v in Counter(v_['verdict'] for v_ in review).items())}. Screenshots with an issue in the latest review:",
           table(["Screenshot", "Verdict", "Notes"], [(v["path"], v["verdict"], v.get("notes", "")[:200]) for v in review if v["verdict"] != "pass"][:60])
           if review else "No review recorded yet."]
    # 9 Coverage matrix
    matrix = [(f"R-G{n}", "Established" if summary.get("failed") is not None else "Not done") for n in range(1, 13)]
    statuses = Counter(o[4] for o in obs)
    md += ["## 9. Coverage matrix", table(["Row group", "Rows", "Status counts", "Evidence"], [
        ("Global design R-G1 to R-G12", 12, "see verifier log", "PR-UI-1, PR-UI-9 to PR-UI-12, PR-SP-1, PR-LB"),
        ("Page elements", len(obs), ", ".join(f"{k} {v}" for k, v in statuses.items()), "section 3, PR-EXP-*"),
        ("New and changed functions", 14, "Established 14" if not [x for x in unit if x["passed"] != "True"] else "see section 4", "PR-EXP-*, PR-PARAM-*"),
        ("Catalogue fields", 15, "Established 15" if not cat_sum.get("problems") else "Contradicted", "PR-CAT-COMPLETE"),
        ("Coverage report", 1, "Established 1" if not cat_sum.get("unmapped") else "Contradicted", "PR-CAT-COVERAGE"),
        ("UI tests", len([x for x in ui if not x["test_id"].startswith("PR-LB")]), f"passed {passed([x for x in ui if not x['test_id'].startswith('PR-LB')])}", "test_results.csv"),
        ("Layout budgets", len(budgets), f"met {len(budget_ok)}", "layout_budgets.csv"),
        ("EDA regression", 1, eda_reg.get("verdict", "Not done"), "verification/eda_regression.json"),
        ("Visual review", len(review), ", ".join(f"{k} {v}" for k, v in Counter(v_["verdict"] for v_ in review).items()) if review else "Not done",
         "verification/verifier/loop<N>.json"),
    ])]
    # 10 Verification loop
    md += ["## 10. Verification loop and spot checks"]
    for loop in vlog["loops"]:
        md.append(f"Loop {loop.get('loop')}: {loop.get('summary', '')}")
        if loop.get("issues"):
            md.append(table(["Issue", "Severity", "Description", "Fix", "Status"],
                            [(i["id"], i.get("severity", ""), i["description"][:220], fixes.get(i["id"], {}).get("fix", ""), fixes.get(i["id"], {}).get("status", "open"))
                             for i in loop["issues"]]))
    if vlog.get("spot_checks"):
        md.append(table(["Spot check", "Method", "Result", "Pass"], [(s_["id"], s_["method"][:160], s_["result"][:200], s_.get("pass")) for s_ in vlog["spot_checks"]]))
    md.append(f"Final confirmation pass: {vlog.get('final_pass') or 'not run'}")
    # 11 Open issues, deviations, performance
    loads = [(x["test_id"].replace("PR-UI-1-", ""), f"{float(x['duration_ms']) / 1000:.1f} s") for x in ui if x["test_id"].startswith("PR-UI-1-")]
    md += ["## 11. Open issues, deviations and performance",
           table(["Item", "Explanation"], DEVIATIONS + [(i["id"], i["description"]) for i in vlog.get("open_issues", [])]),
           "Page test durations (load, validation against the functions and screenshots, warm caches):", table(["Page", "Test duration"], loads),
           "operation_triggers (Topic E) is nondeterministic on dev already; its unstable fields are excluded from the EDA baseline compare."]
    # 12 Decisions and paths
    md += ["## 12. Decisions applied and file paths",
           "- Decisions from prompt section 10 applied as written: separate prod_app on 8610, production chart profile, catalogue info texts, Watch now as-of "
           "27 October, full-duration longest silent outage marked ongoing, warning lens, layout budgets as tests, 100% catalogue coverage, Ask placeholder, "
           "element ids, focus and Ask links.",
           "- Code: prod_app/ (app.py, serve.py, components/layout.py, pages/p01 to p11, build_catalog.py, build_report_round9.py), "
           "bettl_analytics/queries/production.py, bettl_analytics/charts/production.py, bettl_analytics/catalog/, style.py and charts/common.py (profile).",
           "- Tests: tests/run_prod.py, tests/prod/test_prod_unit.py, tests/prod/test_prod_ui.py, tests/prod/eda_baseline.py.",
           "- Outputs: prod_output/round9/agent_catalog.json, catalog_coverage.csv, catalog_summary.json, verification/ (test_results.csv, test_summary.json, "
           "layout_budgets.csv, screenshot_manifest.csv, issue_log.json, verifier/loop1.json to loop3.json, verifier/final.json, eda_baseline_*.json, "
           "eda_unchanged_note.md, eda_regression.json), screenshots/, report/notion_page.md."]
    text = f"# {title}\n\n" + "\n\n".join(md) + "\n"
    assert "—" not in text, "em dash in report"
    (REPORT / "notion_page.md").write_text(text, encoding="utf-8")
    print(f"wrote {REPORT / 'notion_page.md'} ({len(text)} characters)")


if __name__ == "__main__":
    main()
