"""Build the agent catalogue (prod_output/round9/agent_catalog.json) and the coverage report (catalog_coverage.csv).

Usage (repository root):  EDA_ROUND=round9 python -m prod_app.build_catalog
- agent_catalog.json: one entry per production element and per registered function, plus pages with starter questions.
- catalog_coverage.csv: every element of the curation inventory (EDA charts, tables and KPIs) mapped to a registered function and
  its surface: the production element id that shows it, "agent" (agent only) or "methods".
Exit code 1 when an entry is incomplete or an inventory element has no function.
"""
from __future__ import annotations

import csv
from datetime import date
import importlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bettl_analytics  # noqa: E402,F401
from bettl_analytics import Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.catalog.elements import ELEMENTS, PAGES  # noqa: E402

OUT = ROOT / "prod_output" / "round9"
INVENTORY = ROOT / "eda_output" / "curation" / "inventory.json"
FUNCTION_MODULES = ("functions_ab", "functions_cd", "functions_fg", "functions_heh")
FIELDS = ("explain_what", "explain_how_to_read", "explain_watch_for", "caveat", "example_questions", "related")

# EDA chart id -> production element id that shows the same thing (dropped charts stay agent-only).
CHART_HOME = {"A-C2": "P2-C1", "A-C3": "P2-C2", "B-C3": "P3-C1", "B-C8": "P3-C2", "B-C1": "P3-C3", "D-C9": "P4-C1", "D-C2": "P4-C2",
              "E-C10": "P4-C3", "H-C1": "P5-C1", "H-C3": "P5-C2", "H-C5": "P5-C3", "H-C6": "P5-C4", "F-C1": "P6-C1", "F-C4": "P6-C2",
              "F-C6": "P6-C3", "C-C2": "P7-C1", "C-C4": "P7-C2", "C-C9": "P7-C3", "C-C3": "P7-C3", "G-C1": "P8-C1", "G-C5": "P8-C2",
              "C-C7": "P9-C1", "H-C7": "P9-C2", "G-C6": "P9-C2", "B-C5": "methods", "H-C4": "methods"}
TABLE_HOME = {"F-T5": "P6-T1", "G-T2": "P8-T1", "B-T5": "P1-C1", "D-T3": "P1-C1", "H-T1": "P5-C1", "B-T2": "P1-T1", "C-T7": "P7-C3",
              "C-T2": "P7-C3", "H-T4": "methods", "H-S1": "methods", "HOME-GLOSSARY": "methods", "G-T6": "methods"}
TABLE_FUNCTION = {"B-T4": "repair_days", "E-S1-IDLE": "fan_cutoffs", "E-S1-OUT": "fan_cutoffs"}
# EDA headline metric -> production KPI element.
METRIC_HOME = {"A-K1": "P2-K1", "A-K2": "P2-K2", "A-K3": "P2-K3", "A-K4-hours": "P2-K4", "B-K4": "P3-K1", "B-K5": "P3-K2",
               "C-K1": "P7-K1", "C-K4": "P7-K2", "C-K3": "P7-K3", "C-K5": "P7-K4", "F-K1": "P6-K1", "F-K3": "P6-K2", "F-K4": "P6-K3",
               "F-K6": "P6-K4", "G-K4": "P8-K1", "G-K2-dead": "P8-K2", "G-K6": "P8-K3", "G-K3": "P8-K4", "H-K2": "P5-K1", "H-K3": "P5-K2",
               "H-K4": "P5-K4", "D-K4-north": "P4-K1", "D-K4-south": "P4-K1", "D-K3-north": "P4-K4", "D-K3-south": "P4-K4",
               "G-K5": "P5-K3", "H-K6": "P1-K4"}
# Round 12 (F4): agent-only function -> the dashboard element closest to it, offered as "Closest dashboard view" next to the
# CSV download. Only clear topic matches; functions without a close element keep the CSV only.
CLOSEST_VIEW = {
    # Standby assets
    "exercise_status": "P4-C1", "cellar_comparison": "P4-C2", "peak_days": "P4-C2", "pump_anomalies": "P4-C2", "pump_day_detail": "P4-C2",
    "pump_kpis": "P4-C2", "pump_share": "P4-C2", "pump_start_heatmap": "P4-C2", "pump_summary": "P4-C2", "run_length_trend": "P4-C2",
    "short_cycles": "P4-C2",
    # Fan health
    "fan_kpis": "P4-C3", "fan_watchlist": "P4-C3", "fan_fingerprint": "P4-C3", "fan_current_history": "P4-C3", "start_peak_scatter": "P4-C3",
    "start_reliability": "P4-C3", "direction_asymmetry": "P4-C3",
    # Safety margin, silent outages, warnings
    "rule_summary": "P3-C1", "rule_groups": "P3-C2", "headroom_time_share": "P3-C1", "outage_kpis": "P3-C3", "system_outage_summary": "P3-C3",
    "silent_vs_warned": "P3-C3", "watchlist": "P3-C3", "outage_backlog": "P3-C3",
    "incident_drivers": "P2-C2", "incident_events": "P2-C1", "recurrence": "P2-C1", "recovery_curve": "P2-C1",
    # Train detection
    "detector_catalogue": "P5-C1", "track_summary": "P5-C1", "detection_weekly": "P5-C1", "reliability_watchlist": "P5-C1",
    "suppressed_detectors": "P5-C1", "check_construction": "P11-C2",
    # System-wide events
    "event_episodes": "P6-C1", "mass_events": "P6-C1", "event_sequence": "P6-C1", "event_headroom": "P6-C1", "event_system_detail": "P6-C1",
    "event_component_outages": "P6-C3", "event_still_out": "P6-C3",
    # Failures
    "system_failure_summary": "P7-C1", "failure_trends": "P7-C1", "repeat_offenders": "P7-C3", "rising_rate": "P7-C3",
    "failure_weekly": "P7-C2", "time_pattern_test": "P7-C2",
    # Data health
    "signal_health_catalogue": "P8-C1", "signal_quality_daily": "P8-C1", "signal_watchlist": "P8-C1", "problem_type_matrix": "P8-C1",
    "configuration_findings": "P8-T1",
    # One component
    "component_history": "P9-C1", "relapses": "P9-C1", "outage_chains": "P9-C1",
}
# KPI functions per EDA page and tab (the KPI rows of each tab).
KPI_FUNCTIONS = {("Warnings", "overview"): ["warnings_kpis"], ("Silent outages", "overview"): ["outage_kpis"],
                 ("Silent outages", "early"): ["watchlist_evaluation", "watchlist"], ("Failure landscape", "overview"): ["failure_kpis"],
                 ("Pumps and standby assets", "overview"): ["pump_kpis"], ("Event replay", "overview"): ["event_kpis"],
                 ("Data health", "overview"): ["signal_health_kpis"], ("Data health", "patterns"): ["backup_agreement", "logbook_consistency"],
                 ("Data health", "early"): ["signal_watchlist"], ("Train detection", "overview"): ["detection_kpis"],
                 ("Train detection", "early"): ["reliability_watchlist", "reliability_backtest"], ("Fan health", "overview"): ["fan_kpis"],
                 ("Fan health", "patterns"): ["direction_asymmetry", "operation_triggers", "fan_mismatches"],
                 ("Fan health", "early"): ["fan_watchlist", "fan_backtest"]}


def chart_map():
    """EDA chart id -> registered function id, from each topic's CHARTS dict and the registry attachments."""
    builder_to_function = {}
    for fid, spec in REGISTRY.items():
        for builder in spec.chart_functions:
            builder_to_function[getattr(builder, "__name__", str(builder))] = fid
    out = {}
    for topic in "abcdefgh":
        module = importlib.import_module(f"bettl_analytics.charts.topic_{topic}")
        for chart_id, value in getattr(module, "CHARTS", {}).items():
            if isinstance(value, tuple):
                out[chart_id] = value[0]
            else:
                out[chart_id] = builder_to_function.get(value.__name__)
    return out


def table_map():
    """EDA table id -> function id, from the render_table calls of the EDA app (variable assigned by run_analysis)."""
    out = dict(TABLE_FUNCTION)
    for path in list((ROOT / "eda_app").glob("*.py")) + list((ROOT / "eda_app" / "pages").glob("*.py")):
        src = path.read_text(encoding="utf-8")
        assigns = {m.group(1): m.group(2) for m in re.finditer(r"(\w+)\s*=\s*run_analysis\(\s*\"(\w+)\"", src)}
        for m in re.finditer(r"render_table\(\s*\"([A-Z0-9-]+)\"\s*,\s*([^\n]{0,160})", src):
            table_id, rest = m.group(1), m.group(2)
            if table_id in out:
                continue
            fid = next((f for var, f in assigns.items() if re.search(rf"\b{var}\b", rest)), None)
            if fid is None:
                inline = re.search(r"run_analysis\(\s*\"(\w+)\"", rest)
                fid = inline.group(1) if inline else None
            if fid:
                out[table_id] = fid
    return out


def _numbers(text):
    return [float(x.replace(",", "")) for x in re.findall(r"-?\d[\d,]*\.?\d*", text)]


def kpi_match(page, tab, label, headlines):
    """Match an EDA KPI tile (label: value) to a headline metric of the tab's KPI functions by label words and value."""
    name, _, value_text = label.partition(": ")
    words = set(re.findall(r"[a-z0-9]+", name.lower()))
    shown = _numbers(value_text)
    best = None
    for fid in KPI_FUNCTIONS.get((page, tab), []):
        for metric in headlines.get(fid, []):
            mwords = set(re.findall(r"[a-z0-9]+", metric["label"].lower()))
            overlap = len(words & mwords) / max(1, len(words))
            value_ok = 0
            if isinstance(metric["value"], (int, float)) and shown:
                v = float(metric["value"])
                value_ok = any(abs(s - v) <= max(0.06 * abs(v), 0.6) or abs(s - v / 24) <= 0.1 or abs(s - v / 86400) <= 0.1
                               or abs(s - v / 3600) <= 0.1 for s in shown)
            score = overlap + (0.6 if value_ok else 0)
            if best is None or score > best[0]:
                best = (score, fid, metric["id"])
    return (best[1], best[2]) if best and best[0] >= 0.5 else (None, None)


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    functions = []
    for name in FUNCTION_MODULES:
        functions += importlib.import_module(f"bettl_analytics.catalog.{name}").FUNCTIONS
    by_function = {f["function_id"]: f for f in functions}
    problems = []
    missing = sorted(set(REGISTRY) - set(by_function))
    extra = sorted(set(by_function) - set(REGISTRY))
    if missing:
        problems.append(f"functions without a catalogue entry: {missing}")
    if extra:
        problems.append(f"catalogue entries for unknown functions: {extra}")
    element_ids = {e["element_id"] for e in ELEMENTS}
    used = {}
    for e in ELEMENTS:
        used.setdefault(e["function_id"], []).append(e)
    entries = []
    for e in ELEMENTS:
        page = PAGES[e["element_id"].split("-")[0]]
        entries.append({**e, "deep_link": f"/{page['url']}?focus={e['element_id']}"})
    for fid in sorted(REGISTRY):
        f = by_function.get(fid)
        if f is None:
            continue
        homes = used.get(fid, [])
        surface = "dashboard" if any(h["surface"] == "dashboard" for h in homes) else "methods" if homes else "agent"
        schema = REGISTRY[fid].parameters_schema.get("properties", {})
        defaults = {k: v.get("default") for k, v in schema.items() if k != "filters" and "default" in v}
        home = next((h for h in homes if h["surface"] == "dashboard"), homes[0] if homes else None)
        entries.append({"element_id": None, "function_id": fid, "surface": surface,
                        "production_page": home["production_page"] if home else None, "concept": f["concept"], "topic": f["topic"],
                        "kind": f["kind"], "default_params": json.loads(json.dumps(defaults, default=str)),
                        "deep_link": f"/{PAGES[home['element_id'].split('-')[0]]['url']}?focus={home['element_id']}" if home else None,
                        "production_elements": [h["element_id"] for h in homes],
                        "closest_element": CLOSEST_VIEW.get(fid) if surface == "agent" else None,
                        **{k: f[k] for k in FIELDS}})
    for fid, element in CLOSEST_VIEW.items():
        if fid not in REGISTRY or element not in element_ids:
            problems.append(f"CLOSEST_VIEW {fid} -> {element}: unknown function or element")
        elif used.get(fid):
            problems.append(f"CLOSEST_VIEW {fid}: the function is on the dashboard already")
    known = element_ids | set(REGISTRY)
    for entry in entries:
        name = entry["element_id"] or entry["function_id"]
        if not entry["explain_what"] or not isinstance(entry["explain_how_to_read"], list) or not 2 <= len(entry["explain_how_to_read"]) <= 3:
            problems.append(f"{name}: explain_what or explain_how_to_read incomplete")
        if not entry["explain_watch_for"]:
            problems.append(f"{name}: explain_watch_for empty")
        if not isinstance(entry["example_questions"], list) or len(entry["example_questions"]) != 2:
            problems.append(f"{name}: example_questions must be 2")
        related = entry["related"]
        if not isinstance(related, list) or not 2 <= len(related) <= 4 or any(r not in known for r in related):
            problems.append(f"{name}: related must be 2 to 4 known ids ({related})")
        text = json.dumps(entry, ensure_ascii=False)
        if "\u2014" in text or "\u2013" in text:
            problems.append(f"{name}: em or en dash")
        if entry["function_id"] not in REGISTRY:
            problems.append(f"{name}: unknown function {entry['function_id']}")
    pages = []
    for pid, meta in PAGES.items():
        starters = [{"question": q, "function_id": fid} for q, fid in meta["starters"]]
        for s in starters:
            if s["function_id"] not in REGISTRY:
                problems.append(f"{pid}: starter question function {s['function_id']} unknown")
        pages.append({"page_id": pid, "name": meta["name"], "url": "/" + meta["url"], "group": meta["group"], "question": meta["question"],
                      "starter_questions": starters, "elements": [e["element_id"] for e in ELEMENTS if e["element_id"].startswith(pid + "-")]})
    catalog = {"generated": date.today().isoformat(), "pages": pages, "entries": entries,
               "counts": {"elements": len(ELEMENTS), "functions": len([e for e in entries if e["element_id"] is None]),
                          "surface": {s: sum(1 for e in entries if e["element_id"] is None and e["surface"] == s) for s in ("dashboard", "agent", "methods")}}}
    (OUT / "agent_catalog.json").write_text(json.dumps(catalog, indent=1, ensure_ascii=False), encoding="utf-8")

    # ---------------------------------------------------------------- coverage of the curation inventory
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    charts, tables = chart_map(), table_map()
    headlines = {}
    for fids in KPI_FUNCTIONS.values():
        for fid in fids:
            if fid not in headlines:
                headlines[fid] = [{"id": m.id, "label": m.label, "value": m.value} for m in run_analysis(fid, Filters()).headline]
    rows = []
    for record in inventory:
        for e in record["elements"]:
            if e["type"] not in ("chart", "table", "KPI"):
                continue
            row = {"page": record["page"], "tab": record["tab_label"], "type": e["type"], "eda_id": e.get("id") or "", "label": e["label"][:90]}
            if e["type"] == "chart":
                fid = charts.get(e["id"])
                home = CHART_HOME.get(e["id"], "agent")
                metric = ""
            elif e["type"] == "table":
                base_id = (e.get("id") or "").replace(" (all rows)", "")
                fid = tables.get(base_id)
                home = TABLE_HOME.get(base_id, "agent")
                metric = ""
            else:
                fid, metric = kpi_match(record["page"], record["tab"], e["label"], headlines)
                home = METRIC_HOME.get(metric, "agent") if metric else "agent"
            row.update(function_id=fid or "", metric_id=metric or "", surface=home if fid else "unmapped")
            rows.append(row)
    with (OUT / "catalog_coverage.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["page", "tab", "type", "eda_id", "label", "function_id", "metric_id", "surface"])
        writer.writeheader()
        writer.writerows(rows)
    unmapped = [r for r in rows if not r["function_id"]]
    summary = {"inventory_elements": len(rows), "by_type": {t: sum(1 for r in rows if r["type"] == t) for t in ("chart", "table", "KPI")},
               "mapped": len(rows) - len(unmapped), "unmapped": unmapped,
               "surface": {s: sum(1 for r in rows if (r["surface"].startswith("P") and s == "dashboard") or r["surface"] == s)
                           for s in ("dashboard", "agent", "methods", "unmapped")},
               "catalog_counts": catalog["counts"], "problems": problems}
    (OUT / "catalog_summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "unmapped"}, indent=1, ensure_ascii=False)[:3000])
    if unmapped:
        print("UNMAPPED:", [(r["page"], r["tab"], r["type"], r["eda_id"], r["label"]) for r in unmapped][:20])
    return 1 if (problems or unmapped) else 0


if __name__ == "__main__":
    raise SystemExit(build())
