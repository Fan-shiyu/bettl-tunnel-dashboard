"""EV-EDA-TOPIC-H: Topic H (train detection reliability) reference values R-H01 to R-H06, KPI acceptance, sum checks,
an independent recomputation of the sandwich checks, JSON round-trips, the registry export and performance."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

os.environ.setdefault("EDA_ROUND", "round7")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import plotly.io as pio  # noqa: E402
import pytest  # noqa: E402
from jsonschema import Draft202012Validator  # noqa: E402

from bettl_analytics import AnalysisResult, Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.charts import topic_h as charts  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint, duplicate_colors  # noqa: E402
from bettl_analytics.queries import topic_h as h  # noqa: E402

charts.register_charts()
from bettl_analytics.paths import OUT_DIR as OUT  # noqa: E402  (follows EDA_ROUND)
VERIFY = OUT / "verification"
H_FUNCTIONS = h.H_FUNCTIONS
COUNTER_99 = {("AB", 13), ("CB", 15), ("CB", 2), ("DB", 17), ("DB", 8)}


def kpi(result, metric_id):
    return next(m.value for m in result.headline if m.id == metric_id)


def observe(record_property, test_id, expected, observed):
    record_property("test_id", test_id)
    record_property("expected", expected)
    record_property("observed", json.dumps(observed, default=str))


def catalogue(**kwargs):
    return run_analysis("detector_catalogue", Filters(), **kwargs).data


# ---------------------------------------------------------------- reference values


def test_r_h01_detector_count(record_property):
    build = run_analysis("check_construction", Filters())
    hint = build.chart_hint
    observed = {"per_track": hint["per_track"], "total": kpi(build, "R-H01-detectors"), "objects": kpi(build, "R-H01-objects"),
                "extra_objects": [e["tag_code"] for e in hint["extra_objects"]],
                "km_increases_with_number": {o["track"]: o["km_increases_with_number"] for o in hint["order"]},
                "spacing_median_m": {o["track"]: round(o["spacing_median_m"], 1) for o in hint["order"]}}
    observe(record_property, "R-H01", "19 detectors per track, 76 in total; the 2 other train detector objects are tube-level signals", observed)
    assert observed["per_track"] == {"AB": 19, "BB": 19, "CB": 19, "DB": 19}
    assert observed["total"] == 76 and observed["objects"] == 78
    assert sorted(observed["extra_objects"]) == ["CSA100-TB", "CSA200-TB"]
    assert all(observed["km_increases_with_number"].values())


def test_r_h02_counter_99(record_property):
    rows = catalogue()
    flagged = {(r["track"], r["position"]) for r in rows if r["fault_reporting_off"]}
    detail = [{"detector": r["detector"], "checks": r["checks"], "rate_pct": round(r["rate_pct"], 2), "false_per_1000": round(r["false_per_1000"], 2),
               "status": r["status"]} for r in rows if r["fault_reporting_off"]]
    observe(record_property, "R-H02", "The 5 counter-99 detectors (AB 13, CB 15, CB 2, DB 17, DB 8) carry the reference flag; rates reported",
            {"flagged": sorted(flagged), "detail": detail})
    assert flagged == COUNTER_99


def test_r_h03_cb_outages(record_property):
    off = {(r["track"], r["position"]): r for r in catalogue()}
    on = {(r["track"], r["position"]): r for r in catalogue(include_unavailable=True)}
    observed = {f"CB {n}": {"checks_unav_0": off[("CB", n)]["checks"], "checks_unav_1": on[("CB", n)]["checks"],
                            "misses_unav_0": off[("CB", n)]["misses"], "misses_unav_1": on[("CB", n)]["misses"]} for n in (2, 4, 5, 10, 11)}
    observe(record_property, "R-H03", "CB 2, 4, 5, 10 and 11 checks reported with include_unavailable 0 and 1 (1 never fewer)", observed)
    assert all(v["checks_unav_1"] >= v["checks_unav_0"] for v in observed.values())
    total_off = sum(r["checks"] for r in off.values())
    total_on = sum(r["checks"] for r in on.values())
    assert total_on > total_off


def test_r_h04_track_ab(record_property):
    rows = [r for r in catalogue() if r["track"] == "AB"]
    fast = run_analysis("detector_catalogue", Filters(), track="AB", speed="fast").data
    by_fast = sorted((r for r in fast if r["checks"] >= h.MIN_CHECKS), key=lambda r: r["rate_pct"])
    rates = [r["rate_pct"] for r in rows if r["checks"] >= h.MIN_CHECKS]
    lowest = min(rows, key=lambda r: r["rate_pct"])
    observed = {"lowest_overall": (lowest["detector"], round(lowest["rate_pct"], 2)), "track_median_pct": round(statistics.median(rates), 2),
                "lowest_fast": [(r["detector"], round(r["rate_pct"], 2), r["checks"]) for r in by_fast[:3]],
                "fast_median_pct": round(statistics.median(r["rate_pct"] for r in by_fast), 2)}
    observe(record_property, "R-H04", "Report whether one track AB detector has a clearly lower rate, in particular in the fast band (ProRail: about 80%, unconfirmed)", observed)
    assert by_fast and by_fast[0]["rate_pct"] < observed["fast_median_pct"]


def test_r_h05_strike_day(record_property):
    b = h.base()
    checks = b["checks"][~b["checks"]["excluded"]]
    counts = checks.groupby("day").size()
    day = lambda d: int(counts.get(h._day_no(d), 0))  # noqa: E731
    strike = day(date(2026, 9, 9))
    around = [day(date(2026, 9, d)) for d in (2, 3, 4, 7, 8, 10, 11, 14, 15, 16)]
    observed = {"strike_day_checks": strike, "surrounding_weekdays": around, "median_weekday": statistics.median(around)}
    observe(record_property, "R-H05", "9 September has far fewer checks than the surrounding weekdays", observed)
    assert strike < 0.2 * observed["median_weekday"]


def test_r_h06_durations(record_property):
    durations = h.base()["durations"]
    q = durations["quantiles"]
    observed = {"n": durations["n"], "unpaired": durations["unpaired"], "p0_1_s": q["0.001"], "p1_s": q["0.01"], "median_s": q["0.5"],
                "p95_s": q["0.95"], "p99_s": q["0.99"], "max_s": q["1"], "below_4_5_s": durations["below_hold"]}
    observe(record_property, "R-H06", "Activation durations are at least about 5 seconds (Given)", observed)
    assert q["0.001"] >= 4.5 and durations["below_hold"] / durations["n"] < 0.001


# ---------------------------------------------------------------- KPI acceptance and sum checks


@pytest.mark.parametrize("params", [{}, {"track": "AB"}, {"speed": "fast"}, {"include_unavailable": True}],
                         ids=["defaults", "track-AB", "speed-fast", "unavailable"])
def test_kpi_acceptance(params, record_property):
    name = "H-K-" + ("-".join(f"{k}-{v}" for k, v in params.items()) or "defaults")
    k = run_analysis("detection_kpis", Filters(), **params)
    t1 = run_analysis("detector_catalogue", Filters(), **params).data
    t2 = run_analysis("track_summary", Filters(), **params).data
    t5 = run_analysis("reliability_watchlist", Filters(), track=params.get("track", "all"), include_unavailable=params.get("include_unavailable", False))
    checks = sum(r["checks"] for r in t1)
    falses = sum(r["false_activations"] for r in t1)
    checks_all = sum(r["checks_all_speeds"] for r in t1)
    weakest = min((r for r in t2 if r["rate_pct"] is not None), key=lambda r: r["rate_pct"])
    observed = {"K1": kpi(k, "H-K1"), "T1_checks": checks, "K2": kpi(k, "H-K2"), "K3": kpi(k, "H-K3"),
                "T1_unreliable": sum(r["status"] == "Unreliable" for r in t1), "K4": kpi(k, "H-K4"), "T2_min": weakest["rate_pct"],
                "K5": kpi(k, "H-K5"), "T1_false_per_1000": falses / checks_all * 1000, "K6": kpi(k, "H-K6"), "T5": len(t5.data)}
    observe(record_property, name, "K1 = H-T1 checks; 0 <= K2 <= 100; K3 = H-T1 flags; K4 = H-T2 lowest; K5 = H-T1 aggregate; K6 = H-T5", observed)
    assert observed["K1"] == checks and 0 <= observed["K2"] <= 100 and observed["K3"] == observed["T1_unreliable"]
    assert abs(observed["K4"] - observed["T2_min"]) < 1e-9 and abs(observed["K5"] - observed["T1_false_per_1000"]) < 1e-9
    assert observed["K6"] == observed["T5"]


def test_sum_c1_equals_t1(record_property):
    heat = {(r["track"], r["position"]): r for r in run_analysis("detection_heatmap", Filters()).data}
    t1 = {(r["track"], r["position"]): r for r in catalogue()}
    worst = max(abs((heat[k]["rate_pct"] or 0) - (t1[k]["rate_pct"] or 0)) for k in t1)
    same_checks = all(heat[k]["checks"] == t1[k]["checks"] and heat[k]["status"] == t1[k]["status"] for k in t1)
    observe(record_property, "SUM-H-C1", "Every H-C1 cell equals its H-T1 row (checks, rate, status)", {"cells": len(heat), "max_rate_difference": worst, "same_checks": same_checks})
    assert len(heat) == len(t1) == 76 and worst < 1e-9 and same_checks


def test_sum_c2_weekly(record_property):
    weekly = run_analysis("detection_weekly", Filters())
    k1 = kpi(run_analysis("detection_kpis", Filters()), "H-K1")
    total = sum(r["checks"] for r in weekly.data)
    strike = weekly.chart_hint["strike_week"]
    observe(record_property, "SUM-H-C2", "Weekly checks in H-C2 add up to H-K1; the strike week is present", {"weekly_sum": total, "K1": k1, "strike_week": strike})
    assert total == k1 and any(r["week"] == strike for r in weekly.data)


def test_sum_t2_equals_t1(record_property):
    t1 = catalogue()
    worst = 0.0
    rows = run_analysis("track_summary", Filters()).data
    for row in rows:
        part = [r for r in t1 if r["track"] == row["track_code"]]
        assert row["checks"] == sum(r["checks"] for r in part) and row["detectors"] == len(part)
        worst = max(worst, abs(row["rate_pct"] - sum(r["hits"] for r in part) / sum(r["checks"] for r in part) * 100))
    observe(record_property, "SUM-H-T2", "H-T2 equals the H-T1 aggregate per track", {"tracks": len(rows), "max_rate_difference": worst})
    assert len(rows) == 4 and worst < 1e-9


def test_sum_c3_matches_s3(record_property):
    result = run_analysis("speed_effect", Filters())
    bands = {b["band"]: b for b in result.chart_hint["bands"]}
    per_band = {}
    for r in result.data:
        per_band.setdefault(r["band"], 0)
        per_band[r["band"]] += r["checks"]
    observe(record_property, "SUM-H-C3", "H-C3 checks per band add up to the H-T3 band totals; chi-square per track present",
            {"chart": per_band, "table": {k: v["checks"] for k, v in bands.items()}, "tests": len(result.chart_hint["chi_square"])})
    assert all(per_band[k] == bands[k]["checks"] for k in bands) and len(result.chart_hint["chi_square"]) == 4


def test_c9_matches_t6(record_property):
    result = run_analysis("reliability_backtest", Filters())
    followed = sum(r["followed"] for r in result.data)
    observe(record_property, "SUM-H-C9", "H-C9 dots equal the H-T6 rows with a later failure or outage; base rate and lift in the headline",
            {"rows": len(result.data), "with_event": sum(r["lead_days"] is not None for r in result.data), "followed": followed,
             "hit_rate": kpi(result, "H-S5-hit-rate"), "base_rate": kpi(result, "H-S5-base-rate"), "lift": kpi(result, "H-S5-lift")})
    assert kpi(result, "H-S5-evaluated-days") > 0 and "Base rate" in result.chart_hint["scope_caption"]


# ---------------------------------------------------------------- independent recomputation (second path for the headline numbers)


def _independent(code):
    """Sandwich checks of one detector rebuilt from raw activations with numpy only (no SQL ASOF join), all periods included."""
    b = h.base()
    det = b["det"].set_index("tag_code")
    w = b["window"]
    row = det.loc[code]
    neigh = b["neighbours"].set_index("k").loc[int(row["idx"])]
    act = b["act"]
    fill = w["fill_s"]
    by = {i: g.sort_values("start_s") for i, g in act.groupby("idx")}
    own = by[int(row["idx"])]
    own_start = own["start_s"].to_numpy()
    own_end = np.where(np.isfinite(own["end_s"].to_numpy()), own["end_s"].to_numpy(), own_start + fill)
    scale = neigh["dist_km"] / w["interior_km"]
    lo, hi = w["lag_lo_s"] * scale, w["lag_hi_s"] * scale
    t_from = datetime(2026, 6, 1, tzinfo=h.LOCAL).timestamp()
    t_to = datetime(2026, 10, 28, tzinfo=h.LOCAL).timestamp()
    checks = hits = 0
    for first, second, xf, xs in ((neigh["lo"], neigh["hi"], neigh["xlo"], neigh["xhi"]), (neigh["hi"], neigh["lo"], neigh["xhi"], neigh["xlo"])):
        a = by[int(first)]["start_s"].to_numpy()
        s = by[int(second)]["start_s"].to_numpy()
        pos = np.searchsorted(s, a, side="left")
        ok = pos < len(s)
        tf, ts = a[ok], s[pos[ok]]
        lag = ts - tf
        keep = (lag >= lo) & (lag <= hi)
        tf, ts = tf[keep], ts[keep]
        latest = {}
        for f, t in zip(tf, ts):
            latest[t] = max(latest.get(t, -1e18), f)
        for t, f in latest.items():
            if not (t_from <= f < t_to):
                continue
            tk = f + (neigh["xk"] - xf) / (xs - xf) * (t - f)
            win_lo, win_hi = min(f, tk) - w["tolerance_s"], max(t, tk) + w["tolerance_s"]
            j = np.searchsorted(own_start, win_hi, side="right") - 1
            checks += 1
            hits += bool(j >= 0 and own_end[j] >= win_lo)
    return checks, hits


@pytest.mark.parametrize("code", ["CSA110-CS004", "CSA110-CS001", "CSA210-CS002", "CSA220-CS019"])
def test_independent_checks(code, record_property):
    checks, hits = _independent(code)
    full = Filters(date_from="2026-06-01", date_to="2026-10-27", include_commissioning=True)
    row = next(r for r in run_analysis("detector_catalogue", full, include_unavailable=True).data if r["tag_code"] == code)
    observed = {"independent": {"checks": checks, "hits": hits}, "function": {"checks": row["checks"], "hits": row["hits"]}}
    observe(record_property, f"INDEP-{code}", "Checks and hits rebuilt with numpy from raw activations equal the function output", observed)
    assert checks == row["checks"] and hits == row["hits"]


# ---------------------------------------------------------------- JSON round-trips, registry and performance


@pytest.mark.parametrize("function_id", H_FUNCTIONS)
def test_json_round_trip(function_id, record_property, tmp_path):
    record_property("test_id", f"JSON-{function_id}")
    result = run_analysis(function_id, Filters())
    text = result.model_dump_json()
    assert json.loads(AnalysisResult.model_validate_json(text).model_dump_json()) == json.loads(text)
    assert chr(0x2014) not in text
    for chart in REGISTRY[function_id].chart_functions:
        figure = chart(result)
        original = json.loads(pio.to_json(figure, remove_uids=False))
        path = tmp_path / f"{function_id}.json"
        pio.write_json(figure, path, remove_uids=False)
        assert json.loads(pio.to_json(pio.read_json(path), remove_uids=False)) == original
        layout = figure.layout
        assert layout.paper_bgcolor == "rgba(0,0,0,0)" and layout.plot_bgcolor == "rgba(0,0,0,0)"
        assert not duplicate_colors(figure), duplicate_colors(figure)
        assert any("Source:" in (a.text or "") for a in layout.annotations)
    record_property("observed", json.dumps({"rows": len(result.data), "n": result.n, "fingerprint": data_fingerprint(result.data)[:16]}))


def test_empty_state(record_property):
    result = run_analysis("detection_heatmap", Filters(location="T.00"))
    figure = charts.detection_heatmap_chart(result)
    texts = [a.text for a in figure.layout.annotations]
    observe(record_property, "H-EMPTY", "A location without train detectors shows the empty-state message", {"rows": len(result.data), "annotations": texts})
    assert not result.data and any("No train detector checks" in t for t in texts)


def test_registry_h(record_property):
    sys.path.insert(0, str(ROOT / "reports"))
    from export_registry_h import export
    path = export()
    entries = json.loads(path.read_text(encoding="utf-8"))
    assert sorted(e["id"] for e in entries) == sorted(H_FUNCTIONS)
    for entry in entries:
        for field in ("question", "when_to_use", "how_to_read", "outputs"):
            assert len(entry[field]) >= 20, (entry["id"], field)
        schema = entry["parameters"]
        assert schema["type"] == "object" and "filters" in schema["properties"]
        Draft202012Validator.check_schema(schema)
        assert chr(0x2014) not in json.dumps(entry, ensure_ascii=False)
    observe(record_property, "REGISTRY-H", "registry_h.json lists every H function with a valid JSON Schema",
            {"functions": len(entries), "path": str(path.relative_to(ROOT))})


PERF_CODE = """
import json, os, sys, time
os.environ.setdefault("EDA_ROUND", "round7")
sys.path.insert(0, '.')
import bettl_analytics
from bettl_analytics.queries import topic_h
from bettl_analytics import Filters, run_analysis
timings = []
for _ in range(3):
    started = time.perf_counter()
    result = run_analysis(sys.argv[1], Filters())
    timings.append((time.perf_counter() - started) * 1000)
    from bettl_analytics.registry import clear_cache
    clear_cache()
print(json.dumps({"runs_ms": timings, "n": result.n}))
"""


@pytest.mark.parametrize("function_id", H_FUNCTIONS)
def test_performance(function_id, record_property):
    record_property("test_id", f"PERF-{function_id}")
    process = subprocess.run([sys.executable, "-c", PERF_CODE, function_id], cwd=ROOT, capture_output=True, text=True, env={**os.environ})
    assert process.returncode == 0, process.stderr[-2000:]
    timings = json.loads(process.stdout.strip().splitlines()[-1])["runs_ms"]
    VERIFY.mkdir(parents=True, exist_ok=True)
    path = VERIFY / "function_timings_h.csv"
    new = not path.exists()
    with path.open("a", encoding="utf-8") as handle:
        if new:
            handle.write("function_id,cold_ms,warm_median_ms,max_ms\n")
        handle.write(f"{function_id},{timings[0]:.1f},{statistics.median(timings[1:]):.1f},{max(timings):.1f}\n")
    record_property("expected", "Cold (first call in a new process, derived tables on disk) and warm runs under 2000 milliseconds")
    record_property("observed", json.dumps({"cold_ms": round(timings[0], 1), "warm_median_ms": round(statistics.median(timings[1:]), 1)}))
    assert max(timings) < 2000
