"""EV-EDA-TOPIC-G: Topic G (data health) reference values R-G01 to R-G11, sum checks, JSON round-trips, registry and performance."""
from __future__ import annotations

import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

os.environ.setdefault("EDA_ROUND", "round6")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import plotly.io as pio  # noqa: E402
import pytest  # noqa: E402
from jsonschema import Draft202012Validator  # noqa: E402

from bettl_analytics import AnalysisResult, Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.charts import topic_g as charts  # noqa: E402
from bettl_analytics.queries import topic_g as g  # noqa: E402

charts.register_charts()
from bettl_analytics.paths import OUT_DIR as OUT  # noqa: E402  (follows EDA_ROUND)
VERIFY = OUT / "verification"
FULL = Filters(date_from="2026-06-01", date_to="2026-10-27", include_commissioning=True)
G_FUNCTIONS = ["signal_health_kpis", "signal_status_by_system", "signal_quality_daily", "problem_type_matrix", "logbook_consistency",
               "monitoring_coverage", "signal_detail", "component_message_sequence", "signal_watchlist", "signal_health_catalogue",
               "issue_register", "configuration_findings", "delivery_notes", "unit_plausibility", "backup_agreement"]


def kpi(result, metric_id):
    return next(m.value for m in result.headline if m.id == metric_id)


def observe(record_property, test_id, expected, observed):
    record_property("test_id", test_id)
    record_property("expected", expected)
    record_property("observed", json.dumps(observed, default=str))


def test_r_g01_signals(record_property):
    kpis = run_analysis("signal_health_kpis", Filters())
    facts = run_analysis("delivery_notes").chart_hint["facts"]
    observed = {"signals": kpi(kpis, "G-K1"), "electrical": kpi(kpis, "G-K1-electrical"), "non_electrical": kpi(kpis, "G-K1-non-electrical"),
                "october_delivered": facts["october_delivered_signals"]}
    observe(record_property, "R-G01", "675 signals (289 electrical, 386 non-electrical); October delivers 289", observed)
    assert observed == {"signals": 675, "electrical": 289, "non_electrical": 386, "october_delivered": 289}


def test_r_g02_ups_runtime(record_property):
    placeholders = g._placeholders()
    signals = g._signals()
    ups = [int(s) for s in signals.index if signals.loc[s, "quantity"] == "Batterij capaciteit"]
    values = {int(s): next(p["rows"] for p in placeholders[s] if p["value"] == 327680.0) for s in ups}
    delivered = {s: 4 * int(g._daily().query("signal_id == @s")["delivered"].sum()) for s in ups}
    catalogue = run_analysis("signal_health_catalogue", Filters())
    status = {r["signal_id"]: r["status"] for r in catalogue.data}
    observed = {"placeholder_values": values, "values": delivered, "status": {s: status[s] for s in ups},
                "share_pct": {s: round(values[s] / delivered[s] * 100, 1) for s in ups}}
    observe(record_property, "R-G02", "Both UPS battery runtime signals show 327,680 in about 95% of values (668,463 of 699,776) and are dead", observed)
    assert len(ups) == 2 and max(values.values()) == 668463 and set(delivered.values()) == {699776}
    assert all(94 <= v <= 96 for v in observed["share_pct"].values())
    assert all(v == "Dead" for v in observed["status"].values())


def test_r_g03_wind(record_property):
    placeholders = g._placeholders()
    signals = g._signals()
    direction = {p["value"] for s in signals.index if signals.loc[s, "quantity"] == "Windrichting" for p in placeholders.get(int(s), [])}
    units = [u for u in run_analysis("unit_plausibility", Filters(), flagged_only=True).data if u["quantity_code"] == "Windsnelheid"]
    observed = {"direction_placeholders": sorted(direction), "wind_speed_flags": len(units), "fits": sorted({u["fits_unit"] for u in units})}
    observe(record_property, "R-G03", "Wind direction placeholders -1 and -2; wind speed flagged as fitting m/s", observed)
    assert {-1.0, -2.0} <= direction and units and observed["fits"] == ["m/s"]


def test_r_g04_system_wide_minutes(record_property):
    facts = run_analysis("delivery_notes").chart_hint["facts"]
    observed = {k: facts[k] for k in ("system_wide_minutes_per_signal", "system_wide_days", "system_wide_first", "system_wide_last")}
    observe(record_property, "R-G04", "736 system-wide missing minutes in June to August (8 per day), listed as a delivery note", observed)
    assert facts["system_wide_minutes_per_signal"] == 736 and facts["system_wide_last"] <= "2026-08-31"
    assert any(r["note"] == "System-wide missing minutes" for r in run_analysis("delivery_notes").data)


def test_r_g05_empty_values(record_property):
    facts = run_analysis("delivery_notes").chart_hint["facts"]
    observed = {"empty_values": facts["empty_values"], "first": facts["empty_first"], "last": facts["empty_last"]}
    observe(record_property, "R-G05", "1,239,192 empty source values, all in June", observed)
    assert facts["empty_values"] == 1239192 and facts["empty_first"].startswith("2026-06") and facts["empty_last"].startswith("2026-06")


def test_r_g06_counter_99(record_property):
    config = run_analysis("configuration_findings")
    per = {m.id: m.value for m in config.headline if m.id.startswith("G-K5-")}
    keys = {r["object_key"] for r in config.data if r["kind"] == "Counter 99"}
    observed = {"per_snapshot": per, "includes_b08": "*T.22=CSA220-CS008" in keys, "g_k5": kpi(run_analysis("signal_health_kpis", Filters()), "G-K5")}
    observe(record_property, "R-G06", "5 counter-99 detectors in each of the 3 snapshots, including B08 (track DB detector 8); G-K5 = 5", observed)
    assert len(per) == 3 and set(per.values()) == {5} and observed["includes_b08"] and observed["g_k5"] == 5


def test_r_g07_priorities(record_property):
    log = run_analysis("logbook_consistency", FULL)
    switches = log.chart_hint["priority_switch_counts"]
    observed = {"p0": kpi(log, "G-S5-p0"), "p5": kpi(log, "G-S5-p5"), "p8": kpi(log, "G-S5-p8"), "switch_dates": switches}
    observe(record_property, "R-G07", "Priority switch on 3 September for most systems; priorities 0 (3,696,682), 5 (8) and 8 (99)", observed)
    assert observed["p0"] == 3696682 and observed["p5"] == 8 and observed["p8"] == 99
    assert max(switches, key=switches.get) == "2026-09-03"


def test_r_g08_logbook(record_property):
    log = run_analysis("logbook_consistency", FULL)
    observed = {"duplicates_all": kpi(log, "G-S5-duplicates-all"), "duplicates_episodes": kpi(log, "G-S5-duplicates"),
                "no_end": kpi(log, "G-S5-no-end"), "inferred": kpi(log, "G-S5-no-end-inferred")}
    observe(record_property, "R-G08", "51,625 duplicate starts; 58 outages with no logged end, 51 of them inferred (whole delivery)", observed)
    assert observed["duplicates_all"] == 51625 and observed["no_end"] == 58 and observed["inferred"] == 51


def test_r_g09_blind_spots(record_property):
    coverage = run_analysis("monitoring_coverage")
    drainage = next(r for r in coverage.data if r["object_class"] == "drainage_pump")
    measured = [drainage[c] for c in ("current", "voltage", "pressure", "temperature", "speed", "battery", "other")]
    series_counters = [q for q in g._signals()["quantity"].unique() if any(w in q.lower() for w in ("uren ingeschakeld", "aantal inschakeling", "kwh", "trilling", "vibrat"))]
    observed = {"drainage_blind_spot": drainage["blind_spot"], "drainage_measurements": measured,
                "counter_quantities_in_series": series_counters, "vibration": sorted({r["vibration"] for r in coverage.data}),
                "g_k6": kpi(run_analysis("signal_health_kpis", Filters()), "G-K6")}
    observe(record_property, "R-G09", "Drainage pumps have no measurement signals; no run-hour, start, vibration or energy counters in the data "
                                      "(observed: run-hour, start and energy counters exist only as readings in the setpoint snapshots)", observed)
    assert drainage["blind_spot"] and set(measured) == {"no"} and not series_counters and observed["vibration"] == ["no"]
    assert "Drainage pump" in run_analysis("signal_health_kpis", Filters()).chart_hint["blind_spot_types"]


def test_r_g10_test_history(record_property):
    facts = run_analysis("delivery_notes").chart_hint["facts"]
    loss = (facts["tests_raw"] - facts["tests_clean"]) / facts["tests_raw"] * 100
    observed = {"raw": facts["tests_raw"], "clean": facts["tests_clean"], "loss_pct": round(loss, 1)}
    observe(record_property, "R-G10", "Test history: 2,854,194 raw rows against 2,441,360 cleaned (14.5% loss), listed as a delivery note", observed)
    assert observed == {"raw": 2854194, "clean": 2441360, "loss_pct": 14.5}


def test_r_g11_flapping(record_property):
    log = run_analysis("logbook_consistency", Filters())
    ranked = g.flapping_components()
    observed = {"flapping_default": kpi(log, "G-S5-flapping"), "flapping_ranked": sum(n for *_, n in ranked), "top": ranked[0][1]}
    observe(record_property, "R-G11", "849 flapping segments in the operational period (round 4 pattern classes)", observed)
    assert observed["flapping_default"] == 849 and observed["flapping_ranked"] == 849


def test_kpi_acceptance(record_property):
    kpis = run_analysis("signal_health_kpis", Filters())
    gaps = run_analysis("signal_health_kpis", Filters(), include_delivery_gaps=True)
    observed = {m.id: m.value for m in kpis.headline}
    observed["G-K3-gaps"] = kpi(gaps, "G-K3")
    observe(record_property, "G-K", "G-K1 675; G-K2 sums to G-K1 and dead includes both UPS runtimes; G-K3 in 0 to 100 and lower with gaps; G-K4 >= 1; G-K5 5; G-K6 includes drainage pumps", observed)
    assert observed["G-K2-healthy"] + observed["G-K2-degraded"] + observed["G-K2-dead"] == observed["G-K1"] == 675
    assert 0 <= observed["G-K3"] <= 100 and observed["G-K3-gaps"] < observed["G-K3"]
    assert observed["G-K4"] >= 1 and observed["G-K5"] == 5


def test_sum_c1_equals_k1(record_property):
    for kwargs in ({}, {"signal_group": "electrical"}, {"include_delivery_gaps": True}, {"systems": ["EUE", "CUA"]}):
        status = run_analysis("signal_status_by_system", Filters(), **kwargs)
        kpis = run_analysis("signal_health_kpis", Filters(), **kwargs)
        assert sum(r["signals"] for r in status.data) == kpi(kpis, "G-K1"), kwargs
    observe(record_property, "SUM-C1", "G-C1 totals equal G-K1 for four selections", {"ok": True})


def test_sum_c3_equals_t1(record_property):
    matrix = run_analysis("problem_type_matrix", Filters())
    catalogue = run_analysis("signal_health_catalogue", Filters())
    worst = 0.0
    for row in matrix.data:
        part = [r for r in catalogue.data if r["system_code"] == row["system_code"]]
        column = next(k for k, v in g.PROBLEM_LABELS.items() if v == row["problem"])
        minutes = sum(r[column] for r in part)
        assert minutes == row["minutes"], row
        share = minutes / sum(r["denominator"] for r in part) * 100
        worst = max(worst, abs(share - row["share_pct"]))
    observe(record_property, "SUM-C3", "Every G-C3 cell equals the G-T1 aggregate of its system", {"cells": len(matrix.data), "max_difference": worst})
    assert worst < 1e-9


def test_g_c2_june_dip(record_property):
    daily = run_analysis("signal_quality_daily", Filters(date_from="2026-06-01", include_commissioning=True))
    june = [r for r in daily.data if r["date"] <= "2026-06-06"]
    rest = [r for r in daily.data if r["date"] > "2026-06-07"]
    observed = {"lowest_june": min(r["usable_pct"] for r in june), "lowest_after": min(r["usable_pct"] for r in rest),
                "empty_after_june": sum(r["empty_values"] for r in daily.data if r["date"] > "2026-06-30")}
    observe(record_property, "G-C2-DIP", "The June dip is visible (all empty values in June) when the period starts on 1 June", observed)
    assert observed["lowest_june"] < observed["lowest_after"] - 10 and observed["empty_after_june"] == 0


@pytest.mark.parametrize("function_id", G_FUNCTIONS)
def test_json_round_trip(function_id, record_property, tmp_path):
    record_property("test_id", f"JSON-{function_id}")
    result = run_analysis(function_id, Filters())
    text = result.model_dump_json()
    assert json.loads(AnalysisResult.model_validate_json(text).model_dump_json()) == json.loads(text)
    for chart in REGISTRY[function_id].chart_functions:
        figure = chart(result)
        original = json.loads(pio.to_json(figure, remove_uids=False))
        path = tmp_path / f"{function_id}.json"
        pio.write_json(figure, path, remove_uids=False)
        assert json.loads(pio.to_json(pio.read_json(path), remove_uids=False)) == original
        layout = figure.layout
        assert layout.paper_bgcolor == "rgba(0,0,0,0)" and layout.plot_bgcolor == "rgba(0,0,0,0)"
        from bettl_analytics.charts.helpers import duplicate_colors
        assert not duplicate_colors(figure), duplicate_colors(figure)


def test_registry_g(record_property):
    sys.path.insert(0, str(ROOT / "reports"))
    from export_registry_g import export
    path = export()
    entries = json.loads(path.read_text(encoding="utf-8"))
    assert [e["id"] for e in entries] == G_FUNCTIONS
    for entry in entries:
        for field in ("question", "when_to_use", "how_to_read", "outputs"):
            assert len(entry[field]) >= 20, (entry["id"], field)
        schema = entry["parameters"]
        assert schema["type"] == "object" and "filters" in schema["properties"]
        Draft202012Validator.check_schema(schema)
        assert chr(0x2014) not in json.dumps(entry, ensure_ascii=False)
    observe(record_property, "REGISTRY-G", "registry_g.json lists every G function with a valid JSON Schema", {"functions": len(entries), "path": str(path.relative_to(ROOT))})


PERF_CODE = """
import json, os, sys, time
os.environ.setdefault("EDA_ROUND", "round6")
sys.path.insert(0, '.')
import bettl_analytics
from bettl_analytics.queries import topic_g
from bettl_analytics import Filters, run_analysis
timings = []
for _ in range(3):
    started = time.perf_counter()
    result = run_analysis(sys.argv[1], Filters())
    timings.append((time.perf_counter() - started) * 1000)
print(json.dumps({"runs_ms": timings, "n": result.n}))
"""


@pytest.mark.parametrize("function_id", G_FUNCTIONS)
def test_performance(function_id, record_property):
    record_property("test_id", f"PERF-{function_id}")
    process = subprocess.run([sys.executable, "-c", PERF_CODE, function_id], cwd=ROOT, capture_output=True, text=True,
                             env={**os.environ})
    assert process.returncode == 0, process.stderr[-2000:]
    timings = json.loads(process.stdout.strip().splitlines()[-1])["runs_ms"]
    VERIFY.mkdir(parents=True, exist_ok=True)
    path = VERIFY / "function_timings_g.csv"
    new = not path.exists()
    with path.open("a", encoding="utf-8") as handle:
        if new:
            handle.write("function_id,cold_ms,warm_median_ms,max_ms\n")
        handle.write(f"{function_id},{timings[0]:.1f},{statistics.median(timings[1:]):.1f},{max(timings):.1f}\n")
    record_property("expected", "Cold and warm runs under 2000 milliseconds")
    record_property("observed", json.dumps({"cold_ms": round(timings[0], 1), "warm_median_ms": round(statistics.median(timings[1:]), 1)}))
    assert max(timings) < 2000
