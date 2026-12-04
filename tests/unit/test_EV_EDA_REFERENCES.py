"""EV-EDA-REFERENCES: executable prompt references and analytics contracts."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import statistics
import subprocess
import sys

import plotly.io as pio
import pytest
from jsonschema import Draft202012Validator

from bettl_analytics import Filters, REGISTRY, run_analysis
from bettl_analytics.charts.topic_a import register_charts

register_charts()

from bettl_analytics.paths import ROOT, VERIFY_DIR as OUT  # noqa: E402
FUNCTIONS = ["warnings_kpis", "warnings_list", "driver_summary", "recurrence", "recovery_curve", "incident_drivers", "incident_events", "incident_sensors", "precursors", "watch_backtest", "merge_sensitivity", "home_info",
             # Topic B (round 2)
             "outage_kpis", "outage_catalogue", "outage_backlog", "system_outage_summary", "rule_groups", "headroom_series",
             "headroom_time_share", "rule_summary", "outage_durations", "threshold_sensitivity", "silent_vs_warned",
             "repair_days", "rule_group_detail", "watchlist", "rule_check", "watchlist_evaluation",
             # Round 3: shared events and Topic C
             "mass_events", "outage_chains", "relapses", "failure_kpis", "failure_weekly", "frequency_impact", "system_failure_summary",
             "repeat_offenders", "failure_heatmap", "time_pattern_test", "failure_trends", "traffic_context", "component_history",
             "component_list", "rising_rate", "counting_comparison", "priority_ranking",
             # Round 4: shared patch functions and Topic D
             "cascades", "pattern_classes", "common_cause_groups", "maintenance_periods", "suppressed_detectors",
             "pump_kpis", "pump_share", "pump_daily", "run_length_trend", "pump_start_heatmap", "short_cycles", "pump_day_detail",
             "exercise_status", "exercise_history", "pump_summary", "peak_days", "pump_anomalies", "cellar_comparison",
             # Round 5: Topic F
             "event_episodes", "event_kpis", "event_unavailable_curve", "event_sequence", "event_power", "event_headroom", "event_recovery",
             "event_system_detail", "event_still_out", "event_component_outages", "resilience_checklist",
             # Round 6: Topic G
             "signal_health_kpis", "signal_status_by_system", "signal_quality_daily", "problem_type_matrix", "logbook_consistency",
             "monitoring_coverage", "signal_detail", "component_message_sequence", "signal_watchlist", "signal_health_catalogue",
             "issue_register", "configuration_findings", "delivery_notes", "unit_plausibility", "backup_agreement",
             # Round 7: Topic H
             "detection_kpis", "detection_heatmap", "detection_weekly", "speed_effect", "counter_validation", "false_activations",
             "passage_view", "detector_daily_rate", "reliability_watchlist", "reliability_backtest", "detector_catalogue", "track_summary",
             "check_construction",
             # Round 8: Topic E
             "fan_kpis", "fan_fingerprint", "fan_operation_heatmap", "direction_asymmetry", "start_peak_scatter", "operation_triggers",
             "start_reliability", "fan_run_profile", "fan_current_history", "fan_watchlist", "test_current_profile", "fan_mismatches",
             "fan_backtest", "fan_cutoffs"]


def result(name, **filters):
    return run_analysis(name, Filters(**filters))


def values(**filters):
    return result("warnings_kpis", **filters).data[0]


def reference(number):
    k = values()
    if number == 1:
        return k["warnings"], 18, k["warnings"] == 18
    if number == 2:
        return k["warning_hours"], "605.0 +/- 0.1 hours", abs(k["warning_hours"] - 605) <= 0.1
    if number == 3:
        observed = {key: k[key] for key in ("top_system", "top_system_share_pct")}
        return observed, "Public address and alarm; 96.1 +/- 0.1 percent", "public address" in k["top_system"].lower() and abs(k["top_system_share_pct"] - 96.1) <= 0.1
    if number == 4:
        return [k["expired_warnings"], k["expired_hours"]], "2 warnings; 501.3 +/- 0.2 hours", k["expired_warnings"] == 2 and abs(k["expired_hours"] - 501.3) <= 0.2
    if number == 5:
        return [k["median_duration_h"], k["max_duration_h"]], "median 0.085 +/- 0.02 hours; maximum 480.7 +/- 0.1 hours", abs(k["median_duration_h"] - 0.085) <= 0.02 and abs(k["max_duration_h"] - 480.7) <= 0.1
    if number == 6:
        return k["closure_warnings"], 0, k["closure_warnings"] == 0
    if number == 7:
        rows = result("driver_summary").data
        observed = {r["driver_system_code"]: [r["hours"], r["warnings"]] for r in rows}
        expected = {"PJA": [581.2, 3, 0.2], "SGA": [20.9, 5, 0.1], "CSA": [2, 1, 0.1], "EHA": [0.8, 6, 0.1], "EKE": [0.1, 2, 0.05], "JLB": [0.02, 1, 0.02]}
        okay = set(observed) == set(expected) and all(observed[s][1] == n and abs(observed[s][0] - h) <= tolerance for s, (h, n, tolerance) in expected.items())
        total = sum(r["hours"] for r in rows)
        return {"systems": observed, "sum_hours": total, "kpi_hours": k["warning_hours"]}, expected, okay and abs(total - k["warning_hours"]) < 1e-8
    if number == 8:
        rows = result("warnings_list").data
        expected = {"2026-07-14": ["*T.91=JLB000"], "2026-07-15": ["*T.95=SGA000"], "2026-07-16": ["*T.95=SGA000"], "2026-07-30": ["*T.95=SGA000"] * 2, "2026-08-23": ["*T.95=SGA000"], "2026-08-04": ["*T.92=PJA000EA01"], "2026-09-26": ["*T.92=PJA000EA01"], "2026-10-02": ["*T.92=PJA000EA01"], "2026-08-09": ["*T.22=CSA220"], "2026-08-11": ["*T.92=EHA092-EA001"] * 6, "2026-08-25": ["*T.10=EKE100"] * 2}
        observed = {}
        for row in rows:
            observed.setdefault(row["start_date"], []).append(row["driver_object_key"])
        return observed, expected, observed == expected
    if number == 9:
        k = values(include_commissioning=True)
        return k["warnings"], 23, k["warnings"] == 23
    if number == 10:
        k = values(min_duration_s=300)
        return k["warnings"], 9, k["warnings"] == 9
    if number == 11:
        k = values(date_from="2026-09-01")
        observed = [k["warnings"], k["warning_hours"], k["expired_warnings"]]
        return observed, "2 warnings; 573.3 +/- 0.2 hours; 2 expired", k["warnings"] == k["expired_warnings"] == 2 and abs(k["warning_hours"] - 573.3) <= 0.2
    if number == 12:
        rows = result("warnings_list", location="T.20").data
        k = values(location="T.20")
        return {"count": k["warnings"], "dates": [r["start_date"] for r in rows]}, "List count equals KPI; 2026-08-09 included", len(rows) == k["warnings"] and any(r["start_date"] == "2026-08-09" for r in rows)
    if number == 13:
        rows = result("merge_sensitivity").data
        observed = {int(r["gap_seconds"]): [r["full_period"], r["operational"]] for r in rows}
        expected = {0: [24, 18], 10: [23, 18], 60: [20, 17], 300: [18, 15]}
        return observed, expected, observed == expected
    if number == 14:
        row = next(r for r in result("warnings_list").data if r["start_date"] == "2026-10-02")
        return {key: row[key] for key in ("driver_object_key", "driver_system_code", "match_type")}, "Public address and alarm; start and end match", row["driver_object_key"] == "*T.92=PJA000EA01" and "start" in row["match_type"].lower() and "end" in row["match_type"].lower()
    raise ValueError(number)


@pytest.mark.parametrize("number", range(1, 15), ids=lambda n: f"R-A{n:02}")
def test_reference(number, record_property):
    record_property("test_id", f"R-A{number:02}")
    observed, expected, passed = reference(number)
    record_property("observed", json.dumps(observed, default=str))
    record_property("expected", json.dumps(expected, default=str))
    assert passed, f"Observed {observed}; expected {expected}"


@pytest.mark.parametrize("function_id", FUNCTIONS)
def test_analysis_serialization(function_id, record_property):
    record_property("test_id", f"SERIALIZE-{function_id}")
    analysis = result(function_id)
    artifact_dir = OUT / "serialization"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / f"{function_id}-result.json").write_text(analysis.model_dump_json(indent=2), encoding="utf-8")
    restored = type(analysis).model_validate_json(analysis.model_dump_json())
    assert restored.model_dump(mode="json") == analysis.model_dump(mode="json")
    assert analysis.id and analysis.title and isinstance(analysis.n, int)
    assert all({"name", "label_en", "unit", "format"} <= set(c.model_dump() if hasattr(c, "model_dump") else c) for c in analysis.columns)
    assert {"tables", "filters"} <= set(analysis.provenance)
    for chart in REGISTRY[function_id].chart_functions:
        figure = chart(analysis)
        original = json.loads(pio.to_json(figure, remove_uids=False))
        figure_path = artifact_dir / f"{function_id}-{chart.__name__}.json"
        pio.write_json(figure, figure_path, remove_uids=False)
        restored_figure = pio.read_json(figure_path)
        assert json.loads(pio.to_json(restored_figure, remove_uids=False)) == original


def test_registry(record_property):
    from bettl_analytics.registry import list_registry
    record_property("test_id", "REGISTRY")
    metadata = list_registry()
    assert len(metadata) >= len(FUNCTIONS)
    assert set(FUNCTIONS) <= {m["id"] for m in metadata}
    for item in metadata:
        for field in ("question", "when_to_use", "how_to_read"):
            assert len(item[field]) >= 20, (item["id"], field)
        schema = item.get("parameters", item.get("parameter_schema"))
        assert schema and schema.get("type") == "object"
        assert "properties" in schema and "filters" in schema["properties"]
        assert len(schema["$defs"]["Filters"]["properties"]) == 6
        Draft202012Validator.check_schema(schema)
        json.dumps(schema, allow_nan=False)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    (OUT.parent / "registry.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")


@pytest.mark.parametrize("function_id", FUNCTIONS)
def test_performance(function_id, record_property):
    record_property("test_id", f"PERF-{function_id}")
    process = subprocess.run([sys.executable, str(ROOT / "tests/unit/EV-EDA-PERF.py"), function_id], cwd=ROOT, capture_output=True, text=True)
    assert process.returncode == 0, process.stderr
    measurement = json.loads(process.stdout)
    timings = measurement["runs_ms"]
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "function_timings.csv"
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["function_id", "median_ms", "max_ms", "cold_ms", "warm_median_ms", "runs_ms", "n"])
        if not exists:
            writer.writeheader()
        writer.writerow(dict(function_id=function_id, median_ms=statistics.median(timings), max_ms=max(timings), cold_ms=timings[0], warm_median_ms=statistics.median(timings[1:]), runs_ms=json.dumps(timings), n=measurement["n"]))
    record_property("observed", json.dumps({"median_ms": statistics.median(timings), "max_ms": max(timings)}))
    record_property("expected", "Every run under 2000 milliseconds")
    assert max(timings) < 2000


def test_filters_roundtrip(record_property):
    record_property("test_id", "FILTERS")
    for filters in (Filters(), Filters(include_commissioning=True), Filters(date_from="2026-09-01", location="T.20", min_duration_s=300)):
        assert Filters.model_validate_json(filters.model_dump_json()) == filters
        params = filters.to_url()
        restored = Filters.from_url(params)
        if isinstance(restored, tuple):
            restored = restored[0]
        assert restored == filters
    invalid, warnings = Filters.from_url({"from": "invalid", "commissioning": "2", "loc": "unknown", "min_dur": "20"})
    assert invalid == Filters() and len(warnings) == 4
    assert Filters(include_commissioning=True).date_from.isoformat() == "2026-06-01"
    assert Filters(include_commissioning=True, date_from="2026-09-01").date_from.isoformat() == "2026-09-01"
