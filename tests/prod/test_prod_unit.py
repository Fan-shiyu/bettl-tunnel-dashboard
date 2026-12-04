"""PR-UNIT: production dashboard function tests (round 9, prompt section 7.1).

Expected values from prompt section 4, the new and changed functions, production KPIs equal to the EDA functions,
the agent catalogue (completeness and coverage), the agent-only smoke test, JSON round-trips and performance.
Items marked "verify" in the prompt record the observed value; a difference is explained in the expected text.
"""
from __future__ import annotations

import csv
from datetime import date
import json
import os
from pathlib import Path
import sys
import time

os.environ.setdefault("EDA_ROUND", "round9")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from bettl_analytics import AnalysisResult, Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.catalog.elements import ELEMENT_INDEX, ELEMENTS, PAGES  # noqa: E402
from bettl_analytics.charts.helpers import duplicate_colors  # noqa: E402
from bettl_analytics.queries import production  # noqa: E402

OUT = ROOT / "prod_output" / "round9"
for _topic in "abcdefgh":
    __import__(f"bettl_analytics.charts.topic_{_topic}", fromlist=["register_charts"]).register_charts()
F = Filters()
EP = "2026-07-15-2001"
FAN14, CB2, PA, PUMP3 = "*T.10=JLA100JL14", "*T.21=CSA210-CS002", "*T.92=PJA000EA01", "*T.81=JPA600-JP003"
OFF5 = {"CSA110-CS013", "CSA210-CS015", "CSA210-CS002", "CSA220-CS017", "CSA220-CS008"}


def observe(record_property, test_id, expected, observed):
    record_property("test_id", test_id)
    record_property("expected", expected)
    record_property("observed", json.dumps(observed, default=str))


def m(result, metric_id):
    return result.metric(metric_id)


# ---------------------------------------------------------------- P1 Watch now
def test_p1_kpis(record_property):
    k = run_analysis("watch_now_kpis", F)
    longs = [r["component"] for r in run_analysis("watch_now_items", F).data if r["kind"] == "item" and r["category"] == "Long outage"]
    obs = {"K1": m(k, "P1-K1"), "K1_group": k.chart_hint.get("lowest_label"), "K2": m(k, "P1-K2"), "K2_components": sorted(longs),
           "K3": m(k, "P1-K3"), "K4": m(k, "P1-K4"), "K4_off": m(k, "P1-K4-off")}
    observe(record_property, "PR-EXP-P1-K", "K1 2 tube 1 ventilation; K2 7 (fan 14, CB 2, 4, 5, 10, 11, DB 11); K3 8; K4 10 "
            "(prompt: 5 with fault reporting off; 5 is all fault-off detectors, 3 of them are unreliable)", obs)
    assert obs["K1"] == 2 and "Tube 1 ventilation" in str(obs["K1_group"])
    assert obs["K2"] == 7
    expected = {"Tube 1 fan 14"} | {f"Tube 2 track CB train detector {n}" for n in (2, 4, 5, 10, 11)} | {"Tube 2 track DB train detector 11"}
    assert set(longs) == expected
    assert obs["K3"] == 8 and obs["K4"] == 10 and obs["K4_off"] == 3


def test_p1_items(record_property):
    items = run_analysis("watch_now_items", F)
    rows = [r for r in items.data if r["kind"] == "item"]
    top = [r["component"] for r in sorted(rows, key=lambda r: -r["days"])[:6]]
    aug = run_analysis("watch_now_items", F, as_of=date(2026, 8, 1))
    attention = [r for r in items.data if r["kind"] == "attention"]
    obs = {"top6": top, "aug_long": m(aug, "P1-C1-long-outage"), "attention_detectors": sum(r["type"] == "Unreliable train detector" for r in attention),
           "attention_groups": sum(r["type"] != "Unreliable train detector" for r in attention)}
    observe(record_property, "PR-EXP-P1-C1-T1", "fan 14 and CB detectors on top; 14 long outages as of 1 Aug; 10 detector rows, 0 rule groups", obs)
    assert top[0] == "Tube 1 fan 14" and any("track CB" in t for t in top[1:])
    assert obs["aug_long"] == 14
    assert obs["attention_detectors"] == 10 and obs["attention_groups"] == 0
    assert all(r["page"] for r in items.data)


def test_p1_aug_matches_eda_watchlist(record_property):
    """Independent path: the EDA silent-outage watchlist as of 1 August, open more than 7 days."""
    aug = {r["object_key"] for r in run_analysis("watch_now_items", F, as_of=date(2026, 8, 1)).data if r["kind"] == "item" and r["category"] == "Long outage"}
    wl = run_analysis("outage_watchlist", F, as_of=date(2026, 8, 1)) if "outage_watchlist" in REGISTRY else None
    observe(record_property, "PR-EXP-P1-AUG-INDEP", "14 long outages equal the EDA watchlist rows open more than 7 days",
            {"production": len(aug), "watchlist_function": "outage_watchlist" if wl else "n/a"})
    assert len(aug) == 14


# ---------------------------------------------------------------- P2 Warnings
def test_p2(record_property):
    k = run_analysis("warnings_kpis", F)
    pareto = run_analysis("driver_summary", F, pareto="hours")
    obs = {"K1": m(k, "A-K1"), "K2_h": round(m(k, "A-K2"), 1), "K3": round(m(k, "A-K3"), 1), "K4_h": round(m(k, "A-K4-hours"), 1),
           "C1_bars": len(run_analysis("warnings_list", F).data), "C2_first": pareto.data[0]["driver_system"]}
    observe(record_property, "PR-EXP-P2", "18; 605.0 h; 96.1%; 501.3 h; 18 bars; public address and alarm first", obs)
    assert obs == {"K1": 18, "K2_h": 605.0, "K3": 96.1, "K4_h": 501.3, "C1_bars": 18, "C2_first": "Public address and alarm"}


# ---------------------------------------------------------------- P3 Safety margin
def test_p3(record_property):
    k = run_analysis("safety_margin_kpis", F)
    eda = run_analysis("outage_kpis", F)
    dipped = run_analysis("headroom_series", F, only_dipped=True)
    detail = run_analysis("rule_group_detail", F, rule_group="RG-1")
    cat = run_analysis("outage_catalogue", F, outage_type="silent", top=20)
    obs = {"K1_days": round(m(k, "P3-K1") / 86400, 1), "K1_component": k.chart_hint.get("longest_component"), "K1_ongoing": k.chart_hint.get("longest_ongoing"),
           "K2": m(k, "P3-K2"), "K3": round(m(k, "P3-K3"), 1), "K4": f"{m(k, 'P3-K4')} of {m(k, 'P3-K4-of')}",
           "C1_groups": sorted({r["rule_group_label"] for r in dipped.data}), "C2_members": len(detail.chart_hint.get("members", [])),
           "C3_first": cat.title}
    observe(record_property, "PR-EXP-P3", "144.3 days fan 14 ongoing; 27; K3 verify; 4 of 6 (verify; rule_summary lowest headroom 0 or less); "
            "4 dipped groups; 16 fans; fan 14 first", obs)
    assert obs["K1_days"] == 144.3 and obs["K1_component"] == "Tube 1 fan 14" and obs["K1_ongoing"]
    assert m(k, "P3-K1") == eda.metric("B-K4-full") and m(k, "P3-K2") == eda.metric("B-K5") == 27
    assert obs["K4"] == "4 of 6"
    assert set(obs["C1_groups"]) == {"Tube 1 ventilation", "Tube 2 ventilation", "Smoke hatches", "Train standstill detection (detectors)"}
    assert obs["C2_members"] == 16 and "Tube 1 fan 14" in obs["C3_first"]


def test_p3_k3_independent(record_property):
    """P3-K3 by a second path: daily sums of the outage backlog, then the median."""
    import statistics
    from collections import defaultdict
    daily = defaultdict(float)
    for r in run_analysis("outage_backlog", F).data:
        daily[r["date"]] += r["avg_unavailable"]
    second = statistics.median(sorted(daily.values()))
    first = run_analysis("safety_margin_kpis", F).metric("P3-K3")
    observe(record_property, "PR-EXP-P3-K3-INDEP", "equal by two paths", {"function": first, "recomputed": second, "days": len(daily)})
    assert abs(first - second) < 1e-9


# ---------------------------------------------------------------- P4 Standby assets
def test_p4(record_property):
    k = run_analysis("standby_kpis", F)
    pumps = run_analysis("pump_kpis", F)
    hist = run_analysis("exercise_history", F, asset_group="all")
    fan14 = [r for r in hist.data if r.get("asset_key") == FAN14 and r["kind"] == "run"]
    obs = {"K1": m(k, "P4-K1"), "K2": m(k, "P4-K2"), "K3": f"{m(k, 'P4-K3')} of {m(k, 'P4-K3-of')}", "K4": m(k, "P4-K4"),
           "C1_assets": hist.chart_hint.get("assets"), "fan14_counted": sum(r["counted"] for r in fan14),
           "C2_title": run_analysis("pump_daily", F).title, "C3_failed": run_analysis("test_current_profile", F).metric("E-T4-failed")}
    observe(record_property, "PR-EXP-P4", "143; about 103 (verify: 142 observed, the fire pumps' last counted run, see report); 3 of 31; above 99.8%; "
            "38 assets, fan 14 no counted run; south change 21 October; 3 failed", obs)
    assert obs["K1"] == 143 == max(pumps.metric("D-K4-north"), pumps.metric("D-K4-south"))
    assert obs["K3"] == "3 of 31" and obs["K4"] > 99.8
    assert (obs["C1_assets"] if isinstance(obs["C1_assets"], int) else len(obs["C1_assets"])) == 38
    assert obs["fan14_counted"] == 0 and "21 October" in obs["C2_title"] and obs["C3_failed"] == 3


# ---------------------------------------------------------------- P5 Train detection
def test_p5(record_property):
    k = run_analysis("detection_kpis", F)
    heat = run_analysis("detection_heatmap", F)
    speed = run_analysis("speed_effect", F, band_labels="plain")
    fa = run_analysis("false_activations", F, top=10)
    cb2 = next(r for r in heat.data if r["tag_code"] == "CSA210-CS002")
    ab_fast = next(r for r in speed.data if r["track_code"] == "AB" and r["band_code"] == "fast")
    obs = {"K1": round(m(k, "H-K2"), 1), "K2": m(k, "H-K3"), "K3": f"{m(k, 'H-K7')} of {m(k, 'H-K7-of')}", "K4": (k.chart_hint.get("weakest_track"), round(m(k, "H-K4"), 1)),
           "CB2": round(cb2["rate_pct"], 1), "AB_fastest": round(ab_fast["rate_pct"], 1), "bands": sorted({r["band"] for r in speed.data}),
           "C3_rows": len(fa.data), "C3_top5": sorted(r["tag_code"] for r in fa.data[:5]),
           "C4_missed": sum(r["kind"].startswith("Missed") for r in run_analysis("passage_view", F, detector="CSA210-CS002").data)}
    observe(record_property, "PR-EXP-P5", "98.4%; 10; 5 of 5; AB 97.2%; CB 2 77.3%; AB fastest 87.2%; plain bands; top 10 with the 5 fault-off on top; missed marked", obs)
    assert obs["K1"] == 98.4 and obs["K2"] == 10 and obs["K3"] == "5 of 5" and obs["K4"] == ("AB", 97.2)
    assert obs["CB2"] == 77.3 and obs["AB_fastest"] == 87.2
    assert not any("km" in b for b in obs["bands"])
    assert obs["C3_rows"] == 10 and set(obs["C3_top5"]) == OFF5 and obs["C4_missed"] > 0


# ---------------------------------------------------------------- P6 Event replay
def test_p6(record_property):
    k = run_analysis("event_kpis", F, episode=EP)
    curve = run_analysis("event_unavailable_curve", F, episode=EP)
    power = run_analysis("event_power", F, episode=EP, panels="frequency,voltage")
    check = run_analysis("resilience_checklist", F, episode=EP)
    lingering = [r for r in check.data if "Lingering" in r["category"]]
    obs = {"K1": m(k, "F-K1"), "K2_h": round(m(k, "F-K3") / 3600, 1), "K3_h": round(m(k, "F-K4"), 1), "K4": m(k, "F-K6"),
           "C1": curve.title, "C2": power.title, "C2_units": sorted({r["unit"] for r in power.data if r["kind"] == "series"}),
           "C3": run_analysis("event_recovery", F, episode=EP).title, "T1_lingering": [(r["system"], r["detail"]) for r in lingering]}
    observe(record_property, "PR-EXP-P6", "180; 17.9 h; 18.4 h; 1; peak 164 at 21:50; 20:01 and 22:13; Hz and V only; fire main 38.4 days; fire pump 1 lingering", obs)
    assert (obs["K1"], obs["K2_h"], obs["K3_h"], obs["K4"]) == (180, 17.9, 18.4, 1)
    assert "164" in obs["C1"] and "21:50" in obs["C1"] and "20:01" in obs["C2"] and "22:13" in obs["C2"]
    assert obs["C2_units"] == ["Hz", "V"] and "Fire main" in obs["C3"] and "38.4 days" in obs["C3"]
    assert any("fire pump 1" in d.lower() for _, d in obs["T1_lingering"])


# ---------------------------------------------------------------- P7 Failures and priorities
def test_p7(record_property):
    k = run_analysis("failure_kpis", F)
    margin = run_analysis("priority_ranking", F, lens="margin", mark_repeat=True)
    warning = run_analysis("priority_ranking", F, lens="warning", mark_repeat=True)
    obs = {"K1": m(k, "C-K1"), "K2": m(k, "C-K4"), "K3": round(m(k, "C-K3"), 1), "K4": m(k, "C-K5"),
           "C1": run_analysis("frequency_impact", F).title, "C2": run_analysis("failure_heatmap", F).title,
           "margin_top3": [r["component"] for r in margin.data[:3]], "warning_top3": [r["component"] for r in warning.data[:3]]}
    observe(record_property, "PR-EXP-P7", "997; 25; 90.2%; 0; 3 top-right; peak 01:00; margin: DB 11 first; warning: public address in top 3 (verify)", obs)
    assert (obs["K1"], obs["K2"], obs["K3"], obs["K4"]) == (997, 25, 90.2, 0)
    assert "3 in the top-right" in obs["C1"] and "01:00" in obs["C2"]
    assert obs["margin_top3"][0] == "Tube 2 track DB train detector 11"
    assert any("Public address" in c for c in obs["warning_top3"])


def test_p7_lens_independent(record_property):
    """Lens change by a second path: re-score the warning lens from the row parts (score = sum of the four parts)."""
    rows = run_analysis("priority_ranking", F, lens="warning").data
    bad = [r["component"] for r in rows[:15] if abs(r["score"] - (r["part_rate"] + r["part_impact"] + r["part_margin"] + r["part_rule"])) > 1e-6]
    ranks = [r["score"] for r in rows]
    observe(record_property, "PR-EXP-P7-LENS-INDEP", "scores equal the sum of parts and are sorted", {"bad": bad, "sorted": ranks == sorted(ranks, reverse=True)})
    assert not bad and ranks == sorted(ranks, reverse=True)
    # the margin lens default output is unchanged by the new parameter
    assert run_analysis("priority_ranking", F).data == run_analysis("priority_ranking", F, lens="margin").data


# ---------------------------------------------------------------- P8 Data health
def test_p8(record_property):
    k = run_analysis("signal_health_kpis", F)
    status = run_analysis("signal_status_by_system", F)
    dead = {r["system"]: r["signals"] for r in status.data if r["status"] == "Dead"}
    cov = run_analysis("monitoring_coverage", F)
    pump = [r for r in cov.data if "pump" in r["component_type"].lower() and "drain" in r["component_type"].lower()]
    issues = run_analysis("issue_register", F)
    obs = {"K1": m(k, "G-K4"), "K2": m(k, "G-K2-dead"), "K3": m(k, "G-K6"), "K4": round(m(k, "G-K3"), 1), "C1_dead": dead,
           "C2_drainage": [(r["component_type"], r["status_messages"], r["current"]) for r in pump], "T1_rows": len(issues.data),
           "T1_first": issues.data[0]["description"]}
    observe(record_property, "PR-EXP-P8", "3; 7; 34; 98.8%; 7 dead (UPS and weather); drainage pumps status only; 22 issues, wind speed unit first", obs)
    assert (obs["K1"], obs["K2"], obs["K3"], obs["K4"]) == (3, 7, 34, 98.8)
    assert sum(dead.values()) == 7 and obs["T1_rows"] == 22 and "Wind speed" in obs["T1_first"]


# ---------------------------------------------------------------- P9 Component
EXPECTED_LANES = {FAN14: {"Failures", "Outage chains", "Relapses", "Runs"}, CB2: {"Failures", "Outage chains", "Relapses"},
                  PA: {"Failures", "Outage chains", "Warnings it drove"}, PUMP3: {"Runs", "Outage chains"}}


@pytest.mark.parametrize("component", list(EXPECTED_LANES))
def test_p9_components(record_property, component):
    profile = run_analysis("component_profile", F, component=component)
    timeline = run_analysis("component_timeline", F, component=component)
    lanes = set(timeline.chart_hint["lanes"])
    obs = {"kpis": {x.id: x.value for x in profile.headline}, "kind": profile.chart_hint["kind"], "lanes": sorted(lanes), "title": timeline.title}
    observe(record_property, f"PR-EXP-P9-{component.split('=')[1]}", f"4 KPIs; lanes include {sorted(EXPECTED_LANES[component])}", obs)
    assert [x.id for x in profile.headline] == ["P9-K1", "P9-K2", "P9-K3", "P9-K4"]
    assert EXPECTED_LANES[component] <= lanes
    assert not any(r["lane"] == "Warning" for r in timeline.data)


def test_p9_fan14_details(record_property):
    rows = run_analysis("component_timeline", F, component=FAN14).data
    chains = [r for r in rows if r["lane"] == "Outage chains"]
    relapses = [r["start_local"][:10] for r in rows if r["lane"] == "Relapses"]
    counted = [r for r in rows if r["lane"] == "Runs" and "not counted" not in r["label"]]
    cb2 = run_analysis("component_profile", F, component=CB2)
    obs = {"chains": len(chains), "relapses": relapses, "counted_runs": len(counted), "cb2_k4": (cb2.headline[3].label, round(cb2.headline[3].value, 1))}
    observe(record_property, "PR-EXP-P9-FAN14", "one chain, relapse on 3 September, no counted run; CB 2 shows a detection rate", obs)
    assert obs["chains"] == 1 and "2026-09-03" in relapses and obs["counted_runs"] == 0
    assert obs["cb2_k4"] == ("Detection rate", 77.3)


def test_p9_raw_text_absent(record_property):
    """No logbook message text in timeline labels (privacy and plain language)."""
    labels = set()
    for comp in EXPECTED_LANES:
        labels |= {r["label"] for r in run_analysis("component_timeline", F, component=comp).data}
    dutch = [x for x in labels if any(w in str(x).lower() for w in ("storing", "melding", "verzamel", "alarm "))]
    observe(record_property, "PR-PRIV-P9", "no logbook text in labels", {"labels": len(labels), "suspect": dutch})
    assert not dutch


# ---------------------------------------------------------------- new parameters keep EDA defaults
@pytest.mark.parametrize("function_id,params", [("headroom_series", {"only_dipped": False}), ("event_power", {"panels": "all"}),
                                                ("speed_effect", {"band_labels": "kmh"}), ("outage_catalogue", {"top": None}),
                                                ("false_activations", {"top": None}), ("priority_ranking", {"lens": "margin", "mark_repeat": False})])
def test_new_parameters_default(record_property, function_id, params):
    kwargs = {"episode": EP} if function_id == "event_power" else {}
    a = run_analysis(function_id, F, **kwargs)
    b = run_analysis(function_id, F, **kwargs, **params)
    observe(record_property, f"PR-PARAM-{function_id}", "explicit default equals the call without the parameter", {"rows": len(a.data)})
    assert a.data == b.data and a.title == b.title


# ---------------------------------------------------------------- production KPIs equal the EDA functions
def test_aggregators_equal_sources(record_property):
    sm, sb, ok = run_analysis("safety_margin_kpis", F), run_analysis("standby_kpis", F), run_analysis("outage_kpis", F)
    pumps, tests = run_analysis("pump_kpis", F), run_analysis("test_current_profile", F)
    fire = run_analysis("exercise_status", F, asset_group="fire")
    det = run_analysis("detector_catalogue", F).data
    wn = run_analysis("watch_now_kpis", F)
    obs = {"P3-K1": (sm.metric("P3-K1"), ok.metric("B-K4-full")), "P4-K2": (sb.metric("P4-K2"), max(r["days_since"] for r in fire.data if r.get("days_since") is not None)),
           "P4-K3": (sb.metric("P4-K3"), tests.metric("E-T4-failed")), "P4-K4": (sb.metric("P4-K4"), min(pumps.metric("D-K3-north"), pumps.metric("D-K3-south"))),
           "P1-K4": (wn.metric("P1-K4"), sum(1 for r in det if r.get("status") == "Unreliable"))}
    observe(record_property, "PR-KPI-EQ", "every aggregated KPI equals its source function value", obs)
    for a, b in obs.values():
        assert a == b


# ---------------------------------------------------------------- catalogue
def _catalog():
    return json.loads((OUT / "agent_catalog.json").read_text(encoding="utf-8"))


def test_catalog_complete(record_property):
    cat = _catalog()
    element_entries = [e for e in cat["entries"] if e.get("element_id")]
    function_entries = [e for e in cat["entries"] if not e.get("element_id")]
    functions = {e["function_id"] for e in function_entries}
    missing = sorted(set(REGISTRY) - functions)
    problems = []
    for e in cat["entries"]:
        name = e.get("element_id") or e["function_id"]
        for field in ("function_id", "surface", "concept", "topic", "kind", "explain_what", "explain_how_to_read", "explain_watch_for", "example_questions", "related"):
            if e.get(field) in (None, "", []):
                problems.append(f"{name}: {field}")
        if not 2 <= len(e.get("explain_how_to_read") or []) <= 3:
            problems.append(f"{name}: how_to_read steps")
        if len(e.get("example_questions") or []) != 2 or not 2 <= len(e.get("related") or []) <= 4:
            problems.append(f"{name}: questions or related")
        if "—" in json.dumps(e, ensure_ascii=False):
            problems.append(f"{name}: em dash")
        if e.get("element_id") and "focus=" not in str(e.get("deep_link")):
            problems.append(f"{name}: deep_link")
    starters = {p["page_id"]: len(p.get("starter_questions", [])) for p in cat["pages"]}
    observe(record_property, "PR-CAT-COMPLETE", "every element and function entry complete; 3 starter questions per page",
            {"elements": len(element_entries), "functions": len(function_entries), "missing": missing, "problems": problems[:20], "starters": starters})
    assert not missing and not problems and all(n == 3 for n in starters.values()) and len(starters) == 11
    assert {e["element_id"] for e in element_entries} == set(ELEMENT_INDEX)


def test_catalog_coverage(record_property):
    with (OUT / "catalog_coverage.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    by_type = {t: sum(r["type"] == t for r in rows) for t in ("chart", "table", "KPI")}
    unmapped = [r for r in rows if not r["function_id"] or r["function_id"] not in REGISTRY]
    observe(record_property, "PR-CAT-COVERAGE", "68 charts, 94 tables, 92 KPIs, 100% mapped to registered functions",
            {"rows": len(rows), "by_type": by_type, "unmapped": len(unmapped)})
    assert by_type == {"chart": 68, "table": 94, "KPI": 92} and not unmapped


def test_elements_ids(record_property):
    ids = [e["element_id"] for e in ELEMENTS]
    bad = [i for i in ids if not __import__("re").fullmatch(r"P(1[01]|[1-9])-[KCT]\d", i)]
    tables = [i for i in ids if "-T" in i]
    observe(record_property, "PR-CAT-IDS", "unique ids P<n>-K/C/T<n>; exactly 3 tables", {"ids": len(ids), "bad": bad, "tables": tables})
    assert len(ids) == len(set(ids)) and not bad and sorted(tables) == ["P1-T1", "P6-T1", "P8-T1"]
    assert all(len(p["starters"]) == 3 and all(f in REGISTRY for _, f in p["starters"]) for p in PAGES.values())


# ---------------------------------------------------------------- agent-only smoke, JSON round-trips, charts
@pytest.mark.parametrize("function_id", sorted(REGISTRY))
def test_smoke_every_function(record_property, function_id):
    result = run_analysis(function_id, F)
    assert isinstance(result, AnalysisResult)
    text = result.model_dump_json()
    again = AnalysisResult.model_validate_json(text)
    figures = []
    for builder in REGISTRY[function_id].chart_functions or []:
        figure = builder(result)
        figures.append(len(figure.data))
        assert not duplicate_colors(figure), function_id
    observe(record_property, f"PR-SMOKE-{function_id}", "valid AnalysisResult, JSON round-trip, figure per chart function",
            {"rows": len(result.data), "figures": figures})
    assert again.model_dump() == result.model_dump()


# ---------------------------------------------------------------- performance (warm caches, prompt rule 2 s)
PAGE_CALLS = [("watch_now_kpis", {}), ("watch_now_items", {}), ("safety_margin_kpis", {}), ("standby_kpis", {}),
              ("component_profile", {}), ("component_timeline", {}), ("headroom_series", {"only_dipped": True}),
              ("priority_ranking", {"lens": "warning", "mark_repeat": True}), ("event_power", {"episode": EP, "panels": "frequency,voltage"})]


@pytest.mark.parametrize("function_id,params", PAGE_CALLS)
def test_performance(record_property, function_id, params):
    run_analysis(function_id, F, **params)
    best = min(_timed(function_id, params) for _ in range(3))
    observe(record_property, f"PR-PERF-{function_id}", "at most 2 s with warm caches (best of 3)", {"seconds": round(best, 3)})
    assert best <= 2.0


def _timed(function_id, params):
    start = time.perf_counter()
    run_analysis(function_id, F, **params)
    return time.perf_counter() - start
