"""Build the parameter grid (prompt section 3) and freeze it as prod_output/serving/grid.json.

Usage: python deploy/grid.py
Runs inside stage/full against the full foundation, because some control values (detectors, components, episodes,
component signals) are resolved from the data. Every call records its sources (defaults, warmup, dashboard:Pn,
agent:<file>, e2e, tour).
"""
from __future__ import annotations

import ast
import glob
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy import common  # noqa: E402

GRID_FILE = common.OUT / "grid.json"
DATE_RANGES = [("2026-06-08", "2026-10-27"), ("2026-09-01", "2026-10-27"), ("2026-06-08", "2026-07-31")]
LOCATIONS = ["all", "T.00", "T.10", "T.20"]
PUMP_CELLARS = ["T.81", "T.95"]
AS_OF_DATES = ["2026-08-01", "2026-09-30", "2026-10-27"]
RULE_GROUPS = ["RG-1", "RG-2", "RG-3", "RG-5a", "RG-5b", "RG-6"]
LENSES = ["margin", "warning"]
EPISODE_DAYS = ["2026-07-08", "2026-07-15", "2026-08-23"]
PASSAGE_WINDOWS = ["2026-07-20 03:00", "2026-09-15 08:00", "2026-10-01 17:30"]
TOUR_FILE = common.WORKTREE / "prod_app" / "tour.yaml"


def _tour_steps():
    """The guided tour's steps (prod_app/tour.yaml, round 11): element shown per step and the number calls of its text."""
    import yaml
    return (yaml.safe_load(TOUR_FILE.read_text(encoding="utf-8")) or {}).get("steps", [])


TOUR_STEPS = [step["element"] for step in _tour_steps()]
C ="bettl_analytics.charts."

# Page calls of prod_app/pages/*.py on dev: (function, params, page chart builder or None). "{as_of}" etc. are controls.
PAGE_CALLS = {
    "P1": [("watch_now_kpis", {"as_of": "{as_of}"}, None), ("watch_now_items", {"as_of": "{as_of}"}, C + "production:watch_now_chart")],
    "P2": [("warnings_kpis", {}, None), ("warnings_list", {}, C + "topic_a:warning_durations"),
           ("driver_summary", {"pareto": "hours"}, C + "topic_a:driver_pareto")],
    "P3": [("safety_margin_kpis", {}, None), ("headroom_series", {"only_dipped": True}, C + "topic_b:headroom_chart"),
           ("rule_group_detail", {"rule_group": "{group}"}, C + "topic_b:rule_group_chart"),
           ("outage_catalogue", {"outage_type": "silent", "top": 20}, C + "topic_b:outage_timeline")],
    "P4": [("standby_kpis", {}, None), ("exercise_history", {"asset_group": "all"}, C + "topic_d:exercise_history_chart"),
           ("pump_daily", {}, C + "topic_d:pump_daily_chart"), ("test_current_profile", {}, C + "topic_e:test_profile_chart")],
    "P5": [("detection_kpis", {}, None), ("detection_heatmap", {}, C + "topic_h:detection_heatmap_chart"),
           ("speed_effect", {"band_labels": "plain"}, C + "topic_h:speed_effect_chart"),
           ("false_activations", {"top": 10}, C + "topic_h:false_activations_chart"),
           ("passage_view", {"detector": "{detector}"}, C + "topic_h:passage_chart")],
    "P6": [("event_kpis", {"episode": "{episode}"}, None),
           ("event_unavailable_curve", {"episode": "{episode}"}, C + "topic_f:unavailable_curve_chart"),
           ("event_power", {"episode": "{episode}", "panels": "frequency,voltage"}, C + "topic_f:power_chart"),
           ("event_recovery", {"episode": "{episode}"}, C + "topic_f:recovery_chart"),
           ("resilience_checklist", {"episode": "{episode}"}, None)],
    "P7": [("failure_kpis", {}, None), ("frequency_impact", {}, C + "topic_c:frequency_impact_chart"),
           ("failure_heatmap", {}, C + "topic_c:failure_heatmap_chart"),
           ("priority_ranking", {"lens": "{lens}", "mark_repeat": True}, C + "topic_c:priority_chart")],
    "P8": [("signal_health_kpis", {}, None), ("signal_status_by_system", {}, C + "topic_g:signal_status_chart"),
           ("monitoring_coverage", {}, C + "topic_g:coverage_chart"), ("issue_register", {}, None)],
    "P9": [("component_profile", {"component": "{component}"}, None),
           ("component_timeline", {"component": "{component}"}, C + "production:component_timeline_chart")],
    "P11": [("outage_durations", {}, C + "topic_b:duration_histogram"), ("counter_validation", {}, C + "topic_h:counter_validation_chart"),
            ("delivery_notes", {}, None)],
}
PAGE_DEFAULTS = {"as_of": "2026-10-27", "group": "RG-1", "detector": "CSA210-CS002", "episode": "2026-07-15-2001", "lens": "margin",
                 "component": "*T.10=JLA100JL14"}
NAMED_COMPONENTS = [r"^Tube 1 fan 14 ", r"Tube 2 track CB train detector 2\b", r"^Public address and alarm system",
                    r"North.*pump 3|pump 3.*north|north_3", r"^Fire main, fire pump 1 "]
OTHER_COMPONENTS = [r"^Tube 2 fan 3 ", r"smoke hatch", r"escape route light", r"South.*pump 1|pump 1.*south", r"fire pump 2",
                    r"Tube 1 track AB train detector 5\b", r"track section", r"UPS|battery", r"arc flash", r"camera",
                    r"escape door|door", r"jet fan|fan 1 ", r"lighting", r"control computer", r"power|transformer|distribution"]


def _fill(params, controls):
    return {k: (controls[v[1:-1]] if isinstance(v, str) and v.startswith("{") and v.endswith("}") else v) for k, v in params.items()}


class Grid:
    def __init__(self):
        self.calls = {}

    def add(self, kind, function, source, params=None, filters=None, chart=None, args=None):
        params = params or {}
        filters = {k: v for k, v in (filters or {}).items() if v is not None}
        key = json.dumps([kind, function, params, filters, chart, args], sort_keys=True, default=str)
        entry = self.calls.get(key)
        if entry is None:
            entry = {"kind": kind, "function": function, "params": params, "filters": filters, "sources": []}
            if chart:
                entry["chart"] = chart
            if args is not None:
                entry["args"] = args
            self.calls[key] = entry
        if source not in entry["sources"]:
            entry["sources"].append(source)
        return entry

    def finish(self):
        calls = list(self.calls.values())
        for i, entry in enumerate(calls, 1):
            entry["id"] = f"G{i:04d}"
        return calls


def filter_variants():
    out = []
    for date_from, date_to in DATE_RANGES:
        for location in LOCATIONS:
            out.append({"date_from": date_from, "date_to": date_to, "location": location})
    for location in PUMP_CELLARS:
        out.append({"date_from": DATE_RANGES[0][0], "date_to": DATE_RANGES[0][1], "location": location})
    return out


def _filters_dict(f):
    """Non-default filters only (the runner builds Filters(**dict))."""
    defaults = {"date_from": "2026-06-08", "date_to": "2026-10-27", "location": "all"}
    return {k: v for k, v in f.items() if defaults.get(k) != v}


def resolve_controls():
    from bettl_analytics import Filters, run_analysis
    from bettl_analytics.queries import production, topic_f, topic_h
    catalogue = run_analysis("detector_catalogue", Filters()).data
    unreliable = [r["tag_code"] for r in catalogue if r["status"] == "Unreliable"]
    normal = [r for r in catalogue if r["status"] == "Normal"]
    others = []
    tracks = sorted({r["track"] for r in normal})
    per_track = {t: sorted([r for r in normal if r["track"] == t], key=lambda r: r["position"]) for t in tracks}
    need = 20 - min(len(unreliable), 10)
    while len(others) < need and any(per_track.values()):
        for t in tracks:
            rows = per_track[t]
            if rows and len(others) < need:
                others.append(rows.pop(len(rows) // 2)["tag_code"])
    detectors = unreliable[:10] + others
    if "CSA210-CS002" not in detectors:
        detectors[-1] = "CSA210-CS002"
    episodes = [e["episode_id"] for e in topic_f.episodes() if e["operational"] and e["episode_id"][:10] in EPISODE_DAYS]
    options = production.component_options()
    components = [production.DEFAULT_COMPONENT]
    for pattern in NAMED_COMPONENTS + OTHER_COMPONENTS:
        hit = next((k for k, v in options.items() if re.search(pattern, v, re.I) and k not in components), None)
        if hit:
            components.append(hit)
        if len(components) >= 20:
            break
    for key in sorted(options):
        if len(components) >= 20:
            break
        if key not in components:
            components.append(key)
    missing_named = [p for p in NAMED_COMPONENTS if not any(re.search(p, options[k], re.I) for k in components)]
    follow = {}
    for component in components:
        profile = run_analysis("component_profile", Filters(), component=component)
        if profile.chart_hint.get("kind") == "detector":
            follow[component] = ("detector_daily_rate", {"detector": component.split("=", 1)[1]}, C + "topic_h:detector_daily_chart")
        else:
            signal = production.component_signal(component)
            if signal is not None:
                follow[component] = ("signal_detail", {"signal": int(signal)}, C + "topic_g:signal_detail_chart")
    return {"detectors": detectors, "unreliable": unreliable, "episodes": episodes, "components": components,
            "component_labels": {k: options[k] for k in components}, "missing_named": missing_named, "follow": follow,
            "detector_count": len(topic_h.detector_options())}


def add_dashboard(grid, controls):
    variants = filter_variants()
    for page, calls in PAGE_CALLS.items():
        for function, params, chart in calls:
            filled = _fill(params, PAGE_DEFAULTS)
            for f in variants:
                grid.add("analysis", function, f"dashboard:{page}", filled, _filters_dict(f), chart)
    control_values = {"as_of": ("P1", AS_OF_DATES), "group": ("P3", RULE_GROUPS), "lens": ("P7", LENSES),
                      "episode": ("P6", controls["episodes"]), "detector": ("P5", controls["detectors"]),
                      "component": ("P9", controls["components"])}
    for control, (page, values) in control_values.items():
        for value in values:
            for function, params, chart in PAGE_CALLS[page]:
                if any(v == "{" + control + "}" for v in params.values()):
                    grid.add("analysis", function, f"dashboard:{page}:{control}", _fill(params, {**PAGE_DEFAULTS, control: value}), {}, chart)
    for component, (function, params, chart) in controls["follow"].items():
        grid.add("analysis", function, "dashboard:P9:follow", params, {}, chart)
        for f in variants[:4]:
            grid.add("analysis", function, "dashboard:P9:follow", params, _filters_dict(f), chart)
    for detector in [PAGE_DEFAULTS["detector"]] + controls["detectors"][:3]:
        for window in PASSAGE_WINDOWS:
            grid.add("analysis", "passage_view", "dashboard:P5:window", {"detector": detector, "window_start": window}, {},
                     C + "topic_h:passage_chart")
    helpers = ["bettl_analytics.queries.topic_h:detector_options", "bettl_analytics.queries.topic_f:episodes",
               "bettl_analytics.queries.production:component_options"]
    for helper in helpers:
        grid.add("helper", helper, "dashboard:helpers", args=[])
    for component in controls["components"]:
        grid.add("helper", "bettl_analytics.queries.production:component_signal", "dashboard:helpers", args=[component])


def _records():
    files = sorted(glob.glob(str(common.MAIN / "prod_output" / "round10" / "evaluation" / "records_live*.jsonl")))
    for path in files:
        for line in open(path, encoding="utf-8"):
            record = json.loads(line)
            yield Path(path).name, record


def _parse_tools(value):
    if isinstance(value, list):
        return value
    try:
        return ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return []


def add_tool_call(grid, source, tool, tool_input):
    tool_input = dict(tool_input or {})
    if tool in ("search_catalog", "find_component", "explain_element", "get_definition", "run_analysis"):
        grid.add("tool", tool, source, tool_input)
    if tool == "run_analysis" and tool_input.get("function_id"):
        filters = {k: tool_input[k] for k in ("date_from", "date_to", "location") if tool_input.get(k)}
        params = tool_input.get("params") or {}
        if isinstance(params, dict):
            grid.add("analysis", tool_input["function_id"], source, params, filters)


def add_agent(grid):
    count = 0
    for name, record in _records():
        for step in _parse_tools(record.get("tools")) or []:
            add_tool_call(grid, f"agent:{name}", step.get("tool"), step.get("input"))
            count += 1
    return count


def e2e_questions():
    source = (common.WORKTREE / "bettl_agent" / "evaluation" / "test_e2e.py").read_text(encoding="utf-8")
    found = set(re.findall(r'"(?:text|then)":\s*"([^"]+)"', source))
    if re.search(r'"via":', source):
        found.add("Explain this chart")
    return sorted(found)


def add_e2e(grid):
    """Tool calls of the logged live turns (prod_output/round10/logs) whose question is an E2E question or its follow-up."""
    questions = set(e2e_questions())
    results = common.read_json(common.MAIN / "prod_output" / "round10" / "evaluation" / "e2e_results.json")["runs"]
    for run in results:
        questions.add(run.get("question"))
        if run.get("follow_up_clicked"):
            questions.add(run["follow_up_clicked"])
        second = run.get("second") or {}
        if second.get("question"):
            questions.add(second["question"])
    questions.discard(None)
    found = set()
    count = 0
    for path in sorted(glob.glob(str(common.MAIN / "prod_output" / "round10" / "logs" / "**" / "turns_*.jsonl"), recursive=True)):
        if "eval_" in path:
            continue
        for line in open(path, encoding="utf-8"):
            turn = json.loads(line)
            if turn.get("question") in questions:
                found.add(turn["question"])
                for step in _parse_tools(turn.get("tools")) or []:
                    add_tool_call(grid, "e2e", step.get("tool"), step.get("input"))
                    count += 1
    return {"questions": len(questions), "questions_with_logged_tools": len(found), "tool_calls": count,
            "missing": sorted(questions - found)}


def add_tour(grid):
    from bettl_analytics.catalog.elements import ELEMENT_INDEX
    chart_of = {(f, json.dumps(_fill(p, PAGE_DEFAULTS), sort_keys=True)): c for calls in PAGE_CALLS.values() for f, p, c in calls}
    steps = []
    for element in TOUR_STEPS:
        entry = ELEMENT_INDEX[element]
        params = dict(entry.get("default_params") or {})
        if element.startswith("P1-"):
            params.setdefault("as_of", PAGE_DEFAULTS["as_of"])
        chart = chart_of.get((entry["function_id"], json.dumps(params, sort_keys=True)))
        grid.add("analysis", entry["function_id"], f"tour:{element}", params, {}, chart)
        steps.append({"element": element, "function": entry["function_id"], "params": params})
    # The numbers in each step's text come from registered functions at default filters (prod_app/tour.py value()).
    for step in _tour_steps():
        for name, spec in (step.get("numbers") or {}).items():
            params = dict(spec.get("params") or {})
            grid.add("analysis", spec["fn"], f"tour:{step['element']}:{name}", params, {}, None)
            steps.append({"element": step["element"], "number": name, "function": spec["fn"], "params": params})
    return steps


PROBE_FILE = common.OUT / "probe_grid.json"


def probe():
    """Out-of-grid probe (not part of the acceptance): values a user or the agent can pick that the grid does not use.
    Every component on the Component page, every detector, every episode with every event window, a sample of signals,
    fan runs and incident drill-downs. Its differences show what the deployed version cannot do (deploy/reductions.yaml)."""
    from bettl_analytics import Filters, run_analysis
    from bettl_analytics.queries import production, topic_e, topic_f, topic_h
    grid = Grid()
    components = sorted(production.component_options())
    for component in components:
        grid.add("analysis", "component_profile", "probe:component", {"component": component})
        grid.add("analysis", "component_timeline", "probe:component", {"component": component})
    signals = sorted({int(s) for s in (production.component_signal(c) for c in components) if s is not None})
    for signal in signals[::25]:
        grid.add("analysis", "signal_detail", "probe:signal", {"signal": signal}, {}, C + "topic_g:signal_detail_chart")
    for code in topic_h.detector_options():
        grid.add("analysis", "passage_view", "probe:detector", {"detector": code}, {}, C + "topic_h:passage_chart")
        grid.add("analysis", "detector_daily_rate", "probe:detector", {"detector": code})
    for ep in topic_f.episodes():
        e = ep["episode_id"]
        for function in ("event_kpis", "event_recovery", "event_still_out", "event_component_outages", "resilience_checklist"):
            grid.add("analysis", function, "probe:episode", {"episode": e})
        for window in ("24h", "72h", "7d"):
            for function in ("event_unavailable_curve", "event_power", "event_headroom", "event_sequence", "event_system_detail"):
                grid.add("analysis", function, "probe:episode", {"episode": e, "window": window})
    fans = topic_e.fans()
    for fan in sorted(fans):
        grid.add("analysis", "fan_current_history", "probe:fan", {"fan": fan})
        runs = [r["run_id"] for r in topic_e.runs_all() if r["fan"] == fan]
        for run in runs[::25]:
            grid.add("analysis", "fan_run_profile", "probe:fan_run", {"fan": fan, "run": run})
    for test in topic_e.test_rows_all():
        grid.add("analysis", "fan_run_profile", "probe:fan_test", {"fan": test["object_key"], "run": test["run_id"]})
    incidents = [r["incident_id"] for r in run_analysis("warnings_list", Filters()).data if r.get("incident_id")]
    for incident in incidents[:20]:
        for window in ("60m", "24h"):
            for function in ("incident_events", "incident_sensors"):
                grid.add("analysis", function, "probe:incident", {"window": window}, {"selected_id": str(incident)})
    calls = grid.finish()
    for entry in calls:
        entry["id"] = "P" + entry["id"][1:]
    meta = {"calls": len(calls), "components": len(components), "signals_sampled": len(signals[::25]), "signals_with_component": len(signals),
            "by_source": {s: sum(1 for c in calls if s in c["sources"]) for s in sorted({x for c in calls for x in c["sources"]})}}
    common.write_json(PROBE_FILE, {"meta": meta, "calls": calls})
    print(json.dumps(meta, indent=1))


def main():
    os.environ.update(common.stage_env(common.make_full_stage(), "full"))
    common.use_stage(common.STAGE_FULL)
    if "--probe" in sys.argv:
        return probe()
    from bettl_analytics import REGISTRY
    from bettl_analytics.warmup import DEFAULT_CALLS
    grid = Grid()
    for function in REGISTRY:
        grid.add("analysis", function, "defaults")
    for function, params in DEFAULT_CALLS:
        grid.add("analysis", function, "warmup", params)
    controls = resolve_controls()
    add_dashboard(grid, controls)
    agent_steps = add_agent(grid)
    e2e = add_e2e(grid)
    tour = add_tour(grid)
    calls = grid.finish()
    counts = {}
    for entry in calls:
        for source in entry["sources"]:
            top = source.split(":")[0]
            counts[top] = counts.get(top, 0) + 1
    meta = {"functions_registered": len(REGISTRY), "calls": len(calls), "by_source": counts,
            "by_kind": {k: sum(1 for c in calls if c["kind"] == k) for k in ("analysis", "helper", "tool")},
            "controls": {k: v for k, v in controls.items() if k != "follow"},
            "follow_ons": {k: list(v[:2]) for k, v in controls["follow"].items()},
            "agent_tool_steps_read": agent_steps, "e2e": e2e, "tour": tour,
            "tour_source": "prod_app/tour.yaml not on dev; the six planned steps are used",
            "filter_variants": filter_variants(), "stage_commit": (common.STAGE_FULL / ".stage_commit").read_text().strip()}
    common.write_json(GRID_FILE, {"meta": meta, "calls": calls})
    print(json.dumps({k: meta[k] for k in ("calls", "by_source", "by_kind")}, indent=1))
    print("missing named components:", controls["missing_named"])
    print("e2e:", {k: v for k, v in e2e.items() if k != "missing"}, "missing:", e2e["missing"][:5])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
