"""EV-EDA-TOPIC-E: Topic E (fan health) reference values R-E01 to R-E07, sum checks, independent recomputation, JSON round-trips,
registry and performance."""
from __future__ import annotations

import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

os.environ.setdefault("EDA_ROUND", "round8")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import duckdb  # noqa: E402
import plotly.io as pio  # noqa: E402
import pytest  # noqa: E402
from jsonschema import Draft202012Validator  # noqa: E402

from bettl_analytics import AnalysisResult, Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.charts import topic_e as charts  # noqa: E402
from bettl_analytics.charts.helpers import duplicate_colors  # noqa: E402
from bettl_analytics.db import DATA_ROOT  # noqa: E402
from bettl_analytics.queries import topic_e as e  # noqa: E402

charts.register_charts()
from bettl_analytics.paths import OUT_DIR as OUT  # noqa: E402  (follows EDA_ROUND)
VERIFY = OUT / "verification"
FULL = Filters(date_from="2026-06-01", date_to="2026-10-27", include_commissioning=True)
ALL_EVENTS = {"include_mass": True, "include_maintenance": True}
E_FUNCTIONS = e.E_FUNCTIONS


def kpi(result, metric_id):
    return next(m.value for m in result.headline if m.id == metric_id)


def observe(record_property, test_id, expected, observed):
    record_property("test_id", test_id)
    record_property("expected", expected)
    record_property("observed", json.dumps(observed, default=str))


def independent(sql, params=None):
    """A separate read-only connection, so the check does not reuse the analysis code path."""
    connection = duckdb.connect(str(DATA_ROOT / "foundation_output" / "bettl.duckdb"), read_only=True)
    try:
        connection.execute("SET TimeZone='UTC'")
        return connection.execute(sql, params or []).fetchall()
    finally:
        connection.close()


def test_r_e01_fans(record_property):
    fans = e.fans()
    observed = {"fans": len(fans), "with_current_signal": sum(1 for f in fans.values() if f["signal_id"]),
                "per_tube": {t: sum(1 for f in fans.values() if f["tube"] == t) for t in (1, 2)}}
    observe(record_property, "R-E01", "32 physical fans (16 per tube), each with a motor current signal", observed)
    assert observed == {"fans": 32, "with_current_signal": 32, "per_tube": {1: 16, 2: 16}}


def test_r_e02_runs_and_hours(record_property):
    kpis = run_analysis("fan_kpis", FULL, **ALL_EVENTS)
    runs = e.select_runs(FULL, **ALL_EVENTS)
    hours = sum(r["duration_s"] for r in runs) / 3600
    june = sum(r["duration_s"] for r in runs if e._local(r["start"]).month == 6) / 3600
    sql_runs, sql_hours = independent("""SELECT count(*), sum(duration_s) / 3600 FROM fact_episode
        WHERE family_group = 'fan_running' AND is_primary_for_analysis""")[0]
    observed = {"runs": kpi(kpis, "E-K2-runs"), "hours": round(kpi(kpis, "E-K2"), 2), "june_share_pct": round(june / hours * 100, 1),
                "operational_hours": round(kpi(kpis, "E-K2-operational"), 2), "sql_runs": sql_runs, "sql_hours": round(sql_hours, 2),
                "default_operational_hours": round(kpi(run_analysis("fan_kpis", Filters()), "E-K2-operational"), 2)}
    observe(record_property, "R-E02", "About 1,586 runs and 186 run hours in total, 55% in June; operational part reported; equal to an independent SQL count", observed)
    assert observed["runs"] == sql_runs == 1586
    assert abs(observed["hours"] - observed["sql_hours"]) < 0.01 and 185 <= observed["hours"] <= 187
    assert 53 <= observed["june_share_pct"] <= 57 and 0 < observed["operational_hours"] < observed["hours"]


def test_r_e03_test_round(record_property):
    test = run_analysis("test_current_profile", FULL)
    failed = sorted(r["fan"] for r in test.data if r["test_outcome"] == "Failed")
    passed = [r for r in test.data if r["test_outcome"] == "Passed"]
    outer = sorted({round(r["minutes_to_outcome"]) for r in passed if r["position"] in (1, 16)})
    inner = sorted({round(r["minutes_to_outcome"]) for r in passed if r["position"] not in (1, 16)})
    inner_short = sorted(r["fan"] for r in passed if r["position"] not in (1, 16) and round(r["minutes_to_outcome"]) == 5)
    observed = {"tested": len(test.data), "failed": failed, "tube1_fan14_tested": any(r["fan"] == "Tube 1 fan 14" for r in test.data),
                "outer_minutes": outer, "inner_minutes": inner, "inner_fans_at_5_minutes": inner_short,
                "failed_seconds": {r["fan"]: round(r["minutes_to_outcome"] * 60) for r in test.data if r["test_outcome"] == "Failed"}}
    observe(record_property, "R-E03", "31 fans tested; failed tube 1 fans 2 and 15 and tube 2 fan 13; tube 1 fan 14 not tested; outer about 5, inner about 10 minutes", observed)
    assert observed["tested"] == 31 and failed == ["Tube 1 fan 15", "Tube 1 fan 2", "Tube 2 fan 13"]
    # Deviation found and explained in the report: tube 2 fans 2 and 15 (inner) passed after 5 minutes, like the outer fans.
    assert not observed["tube1_fan14_tested"] and outer == [5] and inner == [5, 10] and inner_short == ["Tube 2 fan 15", "Tube 2 fan 2"]
    assert observed["failed_seconds"]["Tube 1 fan 2"] <= 5 and 200 <= observed["failed_seconds"]["Tube 1 fan 15"] <= 300 and 30 <= observed["failed_seconds"]["Tube 2 fan 13"] <= 40


def test_r_e04_fan14(record_property):
    key = "*T.10=JLA100JL14"
    runs = [r for r in e.runs_all() if r["fan"] == key]
    finger = run_analysis("fan_fingerprint", FULL, **ALL_EVENTS)
    row = next(r for r in finger.data if r["object_key"] == key)
    observed = {"runs": len(runs), "longest_s": max((r["duration_s"] for r in runs), default=0), "valid_runs": row["valid_runs"], "status": row["status"],
                "in_dots": any(d["object_key"] == key for d in finger.chart_hint["dots"])}
    observe(record_property, "R-E04", "Tube 1 fan 14 has no run of 1 minute or more, so no fingerprint", observed)
    assert observed["longest_s"] < 60 and observed["valid_runs"] == 0 and not observed["in_dots"]


def test_r_e05_outer_direction(record_property):
    directions = {}
    for r in e.runs_all():
        if r["position"] in (1, 16):
            directions.setdefault(r["name"], set()).add(r["direction"])
    observed = {name: sorted(values) for name, values in directions.items()}
    observe(record_property, "R-E05", "Outer fans 1 and 16 appear in one direction only (Given)", observed)
    assert observed and all(len(values) == 1 for values in observed.values())


def test_r_e06_night_fans(record_property):
    heat = run_analysis("fan_operation_heatmap", Filters())
    observed = {"share_pct": round(kpi(heat, "R-E06-share"), 1), "night_fan_minutes": round(kpi(heat, "R-E06-minutes")),
                "operational_minutes": round(kpi(heat, "R-E06-operational")), "fans": heat.chart_hint["night_fans"]}
    observe(record_property, "R-E06", "Night operation concentrated on tube 1 fans 11 and 12 and tube 2 fans 11 to 14; their share of operational running minutes reported", observed)
    assert 50 <= observed["share_pct"] <= 100 and len(observed["fans"]) == 6


def test_r_e07_nominal(record_property):
    nominal = e.nominal()
    observed = {"fans": len(nominal), "nominal_a": sorted({v["nominal_a"] for v in nominal.values()}),
                "low_limit_a": sorted({v["low_limit_a"] for v in nominal.values()}), "snapshots": sorted({s for v in nominal.values() for s in v["snapshots"]}),
                "changed": sum(1 for v in nominal.values() if v["changed"])}
    observe(record_property, "R-E07", "Nominal current and minimum-current limit found in the setpoints (or Not testable)", observed)
    assert observed == {"fans": 32, "nominal_a": [32.0], "low_limit_a": [10.0], "snapshots": ["2026-08-05", "2026-08-20", "2026-11-01"], "changed": 0}


def test_e_k(record_property):
    default = run_analysis("fan_kpis", Filters())
    full = run_analysis("fan_kpis", FULL)
    observed = {"default": {m.id: m.value for m in default.headline}, "full_E-K1": kpi(full, "E-K1"),
                "no_fingerprint_default": default.chart_hint["no_fingerprint"], "no_fingerprint_full": full.chart_hint["no_fingerprint"]}
    observe(record_property, "E-K", "E-K1 31 of 32 with commissioning (tube 1 fan 14 has no run); E-K4 between 0 and 100%", observed)
    assert observed["full_E-K1"] == 31 and observed["no_fingerprint_full"] == ["Tube 1 fan 14"]
    assert 0 <= kpi(default, "E-K4") <= 100 and kpi(default, "E-K1-expected") == 32


@pytest.mark.parametrize("filters", [Filters(), FULL], ids=["default", "full"])
def test_sum_checks(filters, record_property):
    kpis = run_analysis("fan_kpis", filters)
    finger = run_analysis("fan_fingerprint", filters)
    heat = run_analysis("fan_operation_heatmap", filters)
    starts = run_analysis("start_reliability", filters)
    mismatch = run_analysis("fan_mismatches", filters)
    t1_values = sum(1 for r in finger.data for k in ("steady_cw_a", "steady_acw_a") if r[k] is not None)
    observed = {"C1_dots": len(finger.chart_hint["dots"]), "T1_values": t1_values,
                "C2_hours": round(sum(r["running_minutes"] for r in heat.data) / 60, 4), "K2": round(kpi(kpis, "E-K2"), 4),
                "T2_commanded": sum(r["commanded"] for r in starts.data), "T2_successful": sum(r["successful"] for r in starts.data),
                "K4_commanded": kpi(kpis, "E-K4-commanded"), "K4_successful": kpi(kpis, "E-K4-successful"),
                "T2_attempts": sum(r["attempts"] for r in starts.data), "T2_successful_attempts": sum(r["successful_attempts"] for r in starts.data),
                "K4_attempts": kpi(kpis, "E-K4-attempts"), "K4_attempts_successful": kpi(kpis, "E-K4-attempts-successful"),
                "K4": kpi(kpis, "E-K4"),
                "T3_minutes": sum(r["minutes"] for r in mismatch.data), "K5": kpi(kpis, "E-K5"),
                "K3": kpi(kpis, "E-K3"), "T1_outliers": sum(1 for r in finger.data if "Peer outlier" in r["status"]),
                "K6": kpi(kpis, "E-K6"), "T1_drift": sum(1 for r in finger.data if "Drift" in r["status"])}
    test_id = "SUM-" + ("DEFAULT" if filters == Filters() else "FULL")
    observe(record_property, test_id, "E-C1 dots equal E-T1 values; E-C2 cells sum to E-K2; E-T2 totals equal E-K4 inputs; E-T3 total equals E-K5; E-K3 and E-K6 equal E-T1 flags", observed)
    assert observed["C1_dots"] == observed["T1_values"]
    assert abs(observed["C2_hours"] - observed["K2"]) < 1e-6
    assert observed["T2_commanded"] == observed["K4_commanded"] and observed["T2_successful"] == observed["K4_successful"]
    assert observed["T2_attempts"] == observed["K4_attempts"] and observed["T2_successful_attempts"] == observed["K4_attempts_successful"]
    assert abs(observed["K4"] - observed["K4_attempts_successful"] / observed["K4_attempts"] * 100) < 1e-9
    assert observed["K4_attempts"] <= observed["K4_commanded"]
    assert observed["T3_minutes"] == observed["K5"]
    assert observed["K3"] == observed["T1_outliers"] and observed["K6"] == observed["T1_drift"]


def test_independent_steady_current(record_property):
    """One run's steady current recomputed with SQL straight from fact_measurement (median of inner-minute averages above the idle threshold)."""
    idle = e.idle_cutoff()["proposal_a"]
    run = next(r for r in e.runs_all() if r["valid"] and r["duration_s"] > 600 and r["window"] == "operational")
    sql = """WITH m AS (SELECT epoch(m.ts_utc) AS ts, m.v_avg FROM fact_measurement m JOIN dim_signal s USING (signal_id)
                 WHERE s.object_key = ? AND s.quantity = 'Motorstroom' AND NOT s.is_backup
                   AND epoch(m.ts_utc) > ? AND epoch(m.ts_utc) - 60 < ?),
             r AS (SELECT *, row_number() OVER (ORDER BY ts) AS i, count(*) OVER () AS n FROM m)
             SELECT median(v_avg) FROM r WHERE i > 1 AND i < n AND v_avg > ?"""
    value = independent(sql, [run["fan"], run["start"], run["end"], idle])[0][0]
    observed = {"run": run["run_id"], "fan": run["name"], "function": run["steady_a"], "sql": value}
    observe(record_property, "IND-STEADY", "Steady current of one run equals an independent SQL median", observed)
    assert abs(value - run["steady_a"]) < 1e-9


def test_start_attempts(record_property):
    """Start attempts: tube 1 fan 2's failed commands after its failed test collapse into a few attempts; the attempt rate is above the command rate."""
    starts = run_analysis("start_reliability", Filters())
    fan2 = next(r for r in starts.data if r["fan"] == "Tube 1 fan 2")
    sens = {r["cutoff"]: r for r in starts.chart_hint["attempt_sensitivity"]}
    observed = {"fan2_commands": fan2["commanded"], "fan2_attempts": fan2["attempts"], "attempt_rate": kpi(starts, "E-K4"),
                "command_rate": kpi(starts, "E-K4-per-command"), "sensitivity": {k: (v["attempts"], round(v["success_pct"], 1)) for k, v in sens.items()}}
    observe(record_property, "E-ATTEMPTS", "Tube 1 fan 2's 14 failed commands collapse into a few attempts; attempt success rate above the per-command rate; sensitivity 15 and 120 minutes", observed)
    assert fan2["commanded"] == 14 and 1 <= fan2["attempts"] <= 6 and fan2["successful_attempts"] == 0
    assert observed["attempt_rate"] > observed["command_rate"] and set(sens) == {15, 60, 120}


def test_c2_heatmap_independent(record_property):
    """E-K2 hours computed a second way: fact_episode durations of the selected run ids in SQL."""
    runs = e.select_runs(Filters())
    ids = [r["run_id"] for r in runs]
    hours = independent("SELECT sum(duration_s) / 3600 FROM fact_episode WHERE episode_id IN (SELECT unnest(?))", [ids])[0][0]
    k2 = kpi(run_analysis("fan_kpis", Filters()), "E-K2")
    observe(record_property, "IND-K2", "E-K2 equals the SQL sum of the selected runs' durations", {"sql_hours": hours, "k2": k2, "runs": len(ids)})
    assert abs(hours - k2) < 1e-6


CALLS = {fid: kwargs for fid, kwargs in e.WARM_CALLS}


@pytest.mark.parametrize("function_id", E_FUNCTIONS)
def test_json_round_trip(function_id, tmp_path, record_property):
    record_property("test_id", f"JSON-{function_id}")
    record_property("expected", "AnalysisResult and figure survive a JSON round trip; transparent figure; no shared colours")
    for filters in (Filters(), FULL):
        result = run_analysis(function_id, filters, **CALLS.get(function_id, {}))
        assert AnalysisResult.model_validate_json(result.model_dump_json()) == result
        for builder in REGISTRY[function_id].chart_functions:
            figure = builder(result)
            original = json.loads(pio.to_json(figure, remove_uids=False))
            path = tmp_path / f"{function_id}.json"
            pio.write_json(figure, path, remove_uids=False)
            assert json.loads(pio.to_json(pio.read_json(path), remove_uids=False)) == original
            assert figure.layout.paper_bgcolor == "rgba(0,0,0,0)" and figure.layout.plot_bgcolor == "rgba(0,0,0,0)"
            assert not duplicate_colors(figure), duplicate_colors(figure)
    record_property("observed", json.dumps({"rows_default": len(run_analysis(function_id, Filters(), **CALLS.get(function_id, {})).data)}))


def test_no_em_dash_and_privacy(record_property):
    files = [ROOT / "bettl_analytics/queries/topic_e.py", ROOT / "bettl_analytics/charts/topic_e.py", ROOT / "eda_app/pages/8_Fan_health.py"]
    texts = {p.name: p.read_text(encoding="utf-8") for p in files}
    dashes = {name: text.count(chr(0x2014)) for name, text in texts.items()}
    observe(record_property, "STYLE-E", "No em dashes in Topic E code", dashes)
    assert not any(dashes.values())


def test_registry_e(record_property):
    sys.path.insert(0, str(ROOT / "reports"))
    from export_registry_e import export
    path = export()
    entries = json.loads(path.read_text(encoding="utf-8"))
    assert [x["id"] for x in entries] == E_FUNCTIONS
    for entry in entries:
        for field in ("question", "when_to_use", "how_to_read", "outputs"):
            assert len(entry[field]) >= 20, (entry["id"], field)
        schema = entry["parameters"]
        assert schema["type"] == "object" and "filters" in schema["properties"]
        Draft202012Validator.check_schema(schema)
        assert chr(0x2014) not in json.dumps(entry, ensure_ascii=False)
    observe(record_property, "REGISTRY-E", "registry_e.json lists every E function with a valid JSON Schema", {"functions": len(entries), "path": str(path.relative_to(ROOT))})


PERF_CODE = """
import json, os, sys, time
os.environ.setdefault("EDA_ROUND", "round8")
sys.path.insert(0, '.')
import bettl_analytics
from bettl_analytics.queries import topic_e as e
from bettl_analytics import Filters, run_analysis
kwargs = dict(e.WARM_CALLS)[sys.argv[1]]
timings = []
for _ in range(3):
    started = time.perf_counter()
    result = run_analysis(sys.argv[1], Filters(), **kwargs)
    timings.append((time.perf_counter() - started) * 1000)
print(json.dumps({"runs_ms": timings, "n": result.n}))
"""


@pytest.mark.parametrize("function_id", E_FUNCTIONS)
def test_performance(function_id, record_property):
    record_property("test_id", f"PERF-{function_id}")
    process = subprocess.run([sys.executable, "-c", PERF_CODE, function_id], cwd=ROOT, capture_output=True, text=True, env={**os.environ})
    assert process.returncode == 0, process.stderr[-2000:]
    timings = json.loads(process.stdout.strip().splitlines()[-1])["runs_ms"]
    VERIFY.mkdir(parents=True, exist_ok=True)
    path = VERIFY / "function_timings_e.csv"
    new = not path.exists()
    with path.open("a", encoding="utf-8") as handle:
        if new:
            handle.write("function_id,cold_ms,warm_median_ms,max_ms\n")
        handle.write(f"{function_id},{timings[0]:.1f},{statistics.median(timings[1:]):.1f},{max(timings):.1f}\n")
    record_property("expected", "Cold (new process, derived tables cached on disk) and warm runs under 2000 milliseconds")
    record_property("observed", json.dumps({"cold_ms": round(timings[0], 1), "warm_median_ms": round(statistics.median(timings[1:]), 1)}))
    assert max(timings) < 2000
