"""EV-EDA-ROUND4: Topic D references (R-D01 to R-D06), Topic C patch references (R-CP01 to R-CP10), sum checks,
colour uniqueness on every chart and the round 4 statistics against scipy."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime
import json
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from bettl_analytics import REGISTRY, Filters, run_analysis
from bettl_analytics import stats as S
from bettl_analytics.charts.helpers import duplicate_colors
from bettl_analytics.queries import shared_events as se
from bettl_analytics.queries import topic_b as b
from bettl_analytics.queries import topic_c as c
from bettl_analytics.queries import topic_d as d

LOCAL = ZoneInfo("Europe/Amsterdam")
F = Filters()
FULL = Filters(include_commissioning=True)
ALL_RUNS = {"include_mass": True, "include_maintenance": True}


def local(epoch):
    return datetime.fromtimestamp(epoch, LOCAL)


def summary_full():
    return {r["pump"]: r for r in run_analysis("pump_summary", FULL, **ALL_RUNS).data}


# ---------------------------------------------------------------- R-D

def reference_d(name):
    if name == "R-D01":
        rows = summary_full()
        observed = {"total": sum(r["starts"] for r in rows.values()), **{p: r["starts"] for p, r in rows.items()},
                    "D-K1 full period": run_analysis("pump_kpis", FULL, **ALL_RUNS).metric("D-K1"),
                    "D-K1 default (operational, exclusions)": run_analysis("pump_kpis", F).metric("D-K1")}
        expected = {"total": 24692, "North pump 3": 14468, "South pump 3": 10191, "North pump 1": 8, "North pump 2": 8, "South pump 1": 5, "South pump 2": 12}
        return observed, expected, all(observed[k] == v for k, v in expected.items()) and observed["D-K1 full period"] == 24692
    if name == "R-D02":
        rows = summary_full()
        observed = {"North pump 3": rows["North pump 3"]["run_hours"], "South pump 3": rows["South pump 3"]["run_hours"]}
        return observed, "north pump 3 about 238.0 hours, south pump 3 about 104.4 hours (within 1%)", \
            abs(observed["North pump 3"] - 238.0) / 238.0 < 0.01 and abs(observed["South pump 3"] - 104.4) / 104.4 < 0.01
    if name == "R-D03":
        result = run_analysis("pump_daily", FULL, **ALL_RUNS)
        day = {r["cellar"]: r["starts"] for r in result.data if r["date"] == "2026-10-25"}
        kpis = run_analysis("pump_kpis", F)
        observed = {**day, "D-K6 north": kpis.metric("D-K6-north"), "D-K6 south": kpis.metric("D-K6-south")}
        return observed, "25 October: north 246, south 383 starts", day == {"North cellar": 246, "South cellar": 383} \
            and observed["D-K6 north"] == 246 and observed["D-K6 south"] == 383
    if name == "R-D04":
        # Round 5 (DP-1): the exercise monitor counts only runs of at least the minimum exercise length, so the last run of
        # any length comes from the pump summary (D-T1).
        observed = {r["pump"]: r["last_run"][:10] for r in run_analysis("pump_summary", F).data if r["pump_id"][-1] in "12"}
        kpis = run_analysis("pump_kpis", F)
        observed.update({"D-K4 north": kpis.metric("D-K4-north"), "D-K4 south": kpis.metric("D-K4-south")})
        june = all(v.startswith("2026-06") for k, v in observed.items() if k.endswith(("1", "2")))
        return observed, "pumps 1 and 2 last ran in June (ProRail: around 11 June); about 138 days as of 27 October", \
            june and observed["South pump 2"] == "2026-06-11" and observed["D-K4 south"] == 138
    if name == "R-D05":
        result = run_analysis("pump_daily", FULL, **ALL_RUNS)
        months = Counter()
        for r in result.data:
            if r["cellar"] == "South cellar":
                months[r["date"][:7]] += r["starts"]
        observed = {"August": months["2026-08"], "September": months["2026-09"]}
        return observed, "south starts: August about 1,408, September about 2,636", \
            abs(observed["August"] - 1408) <= 14 and abs(observed["September"] - 2636) <= 26
    if name == "R-D06":
        rows = summary_full()
        north = [r["duration_s"] for r in d.runs() if r["asset_group"] == "drainage" and r["location_code"] == "T.81" and r["duration_s"] is not None]
        south = [r["duration_s"] for r in d.runs() if r["asset_group"] == "drainage" and r["location_code"] == "T.95" and r["duration_s"] is not None]
        observed = {"north all pumps": float(np.median(north)), "south all pumps": float(np.median(south)),
                    "North pump 3 (D-T1)": rows["North pump 3"]["median_run_s"], "South pump 3 (D-T1)": rows["South pump 3"]["median_run_s"]}
        return observed, "median run length per start: north about 56 s, south about 36 s", \
            abs(observed["north all pumps"] - 56) <= 1 and abs(observed["south all pumps"] - 36) <= 1
    raise ValueError(name)


@pytest.mark.parametrize("name", ["R-D01", "R-D02", "R-D03", "R-D04", "R-D05", "R-D06"])
def test_reference_d(name, record_property):
    record_property("test_id", name)
    observed, expected, passed = reference_d(name)
    record_property("observed", json.dumps(observed, default=str))
    record_property("expected", json.dumps(expected, default=str))
    assert passed, f"Observed {observed}; expected {expected}"


# ---------------------------------------------------------------- R-CP

def reference_cp(name):
    if name == "R-CP01":
        # CP-1: the round 3 checks VERIFY-C-001 to C-007 are re-run by the verifier; here the C sum checks (R-C09) with the new parts.
        kpis = {m.id: m.value for m in run_analysis("failure_kpis", F).headline}
        total_t1 = next(r["failures"] for r in run_analysis("system_failure_summary", F).data if r["system_code"] == "all")
        parts = run_analysis("priority_ranking", F).data
        error = max(abs(p["part_rate"] + p["part_impact"] + p["part_margin"] + p["part_rule"] - p["score"]) for p in parts)
        observed = {"C-K1": kpis["C-K1"], "C-T1 total": total_t1, "C-C1 bars": sum(r["failures"] for r in run_analysis("failure_weekly", F).data),
                    "max part error": error}
        return observed, "C-K1 = C-T1 total = C-C1 bars; four score parts sum to the score", \
            observed["C-K1"] == total_t1 == observed["C-C1 bars"] and error < 1e-9
    if name == "R-CP02":
        kpis = run_analysis("outage_kpis", F)
        observed = {"B-K6": kpis.metric("B-K6"), "B-K4 days": kpis.metric("B-K4") / 86400, "B-K4 component": kpis.chart_hint["longest_silent_component"],
                    "recovery period days": se.recovery_period()["proposal_s"] / 86400}
        return observed, "Topic B, chains, without mass events: B-K6 0.0%, B-K4 about 142 days (tube 1 fan 14)", \
            abs(observed["B-K6"]) < 0.05 and abs(observed["B-K4 days"] - 142) <= 1.5 and observed["B-K4 component"] == "Tube 1 fan 14"
    if name == "R-CP03":
        found = {}
        for label, (month, day, hour, minute) in {"8 July 20:28": (7, 8, 20, 28), "15 July 23:08": (7, 15, 23, 8), "16 July 02:45": (7, 16, 2, 45)}.items():
            target = datetime(2026, month, day, hour, minute, tzinfo=LOCAL).timestamp()
            found[label] = [(w["id"], w["system"], len(w["objects"])) for w in se.cascade_windows()["windows"]
                            if w["start"] - 300 <= target <= w["end"] + 300 and w["system_code"] == "JLA"]
        return {**found, "k": se.cascade_windows()["k"]}, "cascades of tunnel ventilation near 8 July 20:28, 15 July 23:08 and 16 July 02:45 local", all(found.values())
    if name == "R-CP04":
        labels = {local(w["start"]).strftime("%m-%d %H:%M"): w["label"] for w in se.mass_event_windows()["windows"]}
        counts = Counter(w["label"] for w in se.mass_event_windows()["windows"] if w["start"] >= b.OP_START)
        observed = {"8 July 21:13": labels.get("07-08 21:13"), "15 July 20:01": labels.get("07-15 20:01"), "operational label counts": dict(counts)}
        return observed, "8 July 21:13 control-system-wide; 15 July 20:01 power-related", \
            observed["8 July 21:13"].startswith("control-system-wide") and observed["15 July 20:01"].startswith("power-related")
    if name == "R-CP05":
        default = run_analysis("system_failure_summary", F).data
        included = run_analysis("system_failure_summary", F, include_non_equipment=True).data
        observed = {"default has availability indicator": any(r["system_code"] == "BI" for r in default),
                    "toggle has availability indicator": any(r["system_code"] == "BI" for r in included),
                    "toggle systems": [r["system"] for r in included if r["system_code"] in ("BI", "OA")]}
        return observed, "availability indicator absent from C-T1 by default; the toggle restores it", \
            not observed["default has availability indicator"] and observed["toggle has availability indicator"]
    if name == "R-CP06":
        classes = se.pattern_classes()["classes"]
        lifts = Counter(classes.get(r["episode_id"], "single") for r in b._core(False) if r["object_class"] == "lift" and r["start"] >= b.OP_START)
        detector = Counter(classes.get(r["episode_id"], "single") for r in b._core(False)
                           if r["object_key"] == "*T.22=CSA220-CS017" and local(r["start"]).date() == date(2026, 6, 12))
        fan = [classes.get(r["episode_id"], "single") for r in b._core(False) if r["object_key"] == "*T.10=JLA100JL14" and local(r["start"]).date() == date(2026, 9, 3)]
        observed = {"lift classes (operational)": dict(lifts), "detector 17 on 12 June": dict(detector), "fan 14 on 3 September": fan,
                    "lift clock times": {k: [(m // 60, m % 60) for m, *_ in v] for k, v in se.pattern_classes()["times"].items()}}
        return observed, "lifts scheduled; tube 2 track DB detector 17 on 12 June flapping; tube 1 fan 14 on 3 September true relapse", \
            lifts.most_common(1)[0][0] == "scheduled" and detector.most_common(1)[0][0] == "flapping" and "true relapse" in fan
    if name == "R-CP07":
        rows = run_analysis("priority_ranking", F).data
        rank = next((r["rank"] for r in rows if r["component"] == "Tube 1 fan 14"), None)
        return {"tube 1 fan 14 rank": rank, "top 5": [r["component"] for r in rows[:5]]}, "tube 1 fan 14 enters the top 15", rank is not None and rank <= 15
    if name == "R-CP08":
        data = se.common_cause()
        objects = c._objects()
        group = next((g for g in data["groups"] if "*T.10=SCA100-CG005" in g), [])
        doors = sorted(objects[k]["component"] for k in group if objects[k]["component"].startswith("Tube 1 door"))
        observed = {"group of tube 1 door 1": [objects[k]["component"] for k in group], "tube 1 doors in it": doors,
                    "at Jaccard 0.7": next((g for g in run_analysis("common_cause_groups", F).chart_hint["groups_07"] if "Tube 1 door 1" in g), [])}
        return observed, "tube 1 doors 1 to 5 form one group", len(doors) == 5
    if name == "R-CP09":
        hours = run_analysis("maintenance_periods", FULL)
        heat_default = run_analysis("failure_heatmap", F)
        heat_with = run_analysis("failure_heatmap", F, include_maintenance=True)
        def share(result):
            total = sum(r["failures_per_week"] for r in result.data)
            return sum(r["failures_per_week"] for r in result.data if r["hour"] == 1) / total * 100 if total else None
        observed = {"maintenance hours (full period)": hours.metric("CP-9-hours"), "periods": hours.metric("CP-9-periods"),
                    "C-C4 01:00 share without maintenance": share(heat_default), "C-C4 01:00 share with maintenance": share(heat_with)}
        return observed, "maintenance hours per location and month reported; C-C4 01:00 share before and after", \
            observed["maintenance hours (full period)"] > 0 and observed["C-C4 01:00 share without maintenance"] is not None
    if name == "R-CP10":
        problems = []
        for function_id, spec in REGISTRY.items():
            for chart in spec.chart_functions or []:
                duplicates = duplicate_colors(chart(run_analysis(function_id)))
                if duplicates:
                    problems.append({"function": function_id, "chart": chart.__name__, "duplicates": duplicates})
        from eda_app.components import state  # noqa: F401  (checks the modebar setting in the shared renderer)
        import inspect
        modebar = '"displayModeBar": False' in inspect.getsource(state.render_chart)
        return {"charts with duplicate colours": problems, "modebar hidden": modebar}, \
            "colour-uniqueness check passes on every chart; modebar hidden (SP-UI-1 is a UI test)", not problems and modebar
    raise ValueError(name)


@pytest.mark.parametrize("name", [f"R-CP{n:02d}" for n in range(1, 11)])
def test_reference_cp(name, record_property):
    record_property("test_id", name)
    observed, expected, passed = reference_cp(name)
    record_property("observed", json.dumps(observed, default=str))
    record_property("expected", json.dumps(expected, default=str))
    assert passed, f"Observed {observed}; expected {expected}"


def test_suppressed_detectors(record_property):
    record_property("test_id", "CP-10-SUPPRESSED")
    result = run_analysis("suppressed_detectors", F)
    per = Counter(r["snapshot"] for r in result.data)
    record_property("observed", json.dumps({"per snapshot": dict(per), "detectors": sorted({r["component"] for r in result.data})}))
    assert set(per) == {"2026-08-05", "2026-08-20", "2026-11-01"}
    assert "*T.22=CSA220-CS008" in se.suppressed_map()  # ProRail's example detector B08


# ---------------------------------------------------------------- sum checks

def test_d_sums(record_property):
    record_property("test_id", "D-SUMS")
    kpis = run_analysis("pump_kpis", F)
    daily = run_analysis("pump_daily", F)
    heat = run_analysis("pump_start_heatmap", F)
    share = run_analysis("pump_share", F)
    summary = run_analysis("pump_summary", F)
    status = run_analysis("exercise_status", F)
    detail = run_analysis("pump_day_detail", F)
    observed = {"D-K1": kpis.metric("D-K1"), "D-C2 total": sum(r["starts"] for r in daily.data), "D-C4 cells": sum(r["starts"] for r in heat.data),
                "D-T1 total": sum(r["starts"] for r in summary.data),
                "D-C1 share sums": {cellar: sum(r["share_pct"] for r in share.data if r["cellar"] == cellar) for cellar in ("North cellar", "South cellar")},
                "D-K5": kpis.metric("D-K5"), "D-T3 due or overdue": sum(1 for r in status.data if r["status"] in ("due", "overdue")),
                "D-C7 runs": detail.n, "D-T5 rows": sum(1 for r in detail.data if r["kind"] == "run")}
    record_property("observed", json.dumps(observed))
    assert observed["D-K1"] == observed["D-C2 total"] == observed["D-C4 cells"] == observed["D-T1 total"]
    assert all(abs(v - 100) < 1e-6 for v in observed["D-C1 share sums"].values())
    assert observed["D-K5"] == observed["D-T3 due or overdue"]
    assert observed["D-C7 runs"] == observed["D-T5 rows"]
    fans = run_analysis("exercise_status", F, asset_group="fans")
    history = run_analysis("exercise_history", F, asset_group="fans")
    assert len(fans.data) == 32 and sum(1 for r in history.data if r["kind"] == "asset") == 32
    assert all(r["status"] == "overdue" for r in status.data)  # pumps 1 and 2 overdue at the default policy (D-C8)


def test_d_fan14_exercise(record_property):
    record_property("test_id", "D-C9-FAN14")
    rows = [r for r in run_analysis("exercise_history", F, asset_group="fans").data if r["kind"] == "run" and r["asset"] == "Tube 1 fan 14"]
    record_property("observed", json.dumps([(r["start_local"], r["duration_s"], r["run_type"]) for r in rows]))
    record_property("expected", "Tube 1 fan 14 shows no run in the operational period (verify); observed result recorded")
    assert len(rows) <= 1 and all(r["duration_s"] is not None and r["duration_s"] <= 5 for r in rows)


# ---------------------------------------------------------------- statistics against scipy

def test_theil_sen_matches_scipy(record_property):
    from scipy import stats
    record_property("test_id", "D-S2-THEILSEN")
    rng = np.random.default_rng(4)
    x = np.arange(80, dtype=float)
    y = 0.4 * x + rng.normal(0, 6, 80).round()
    slope, intercept, low, high = S.theil_sen(x, y)
    expected = stats.theilslopes(y, x)
    assert slope == pytest.approx(expected.slope) and intercept == pytest.approx(expected.intercept)
    assert low == pytest.approx(expected.low_slope) and high == pytest.approx(expected.high_slope)


def test_mann_kendall_close_to_kendall_tau(record_property):
    from scipy import stats
    record_property("test_id", "D-S2-MK")
    rng = np.random.default_rng(5)
    y = np.cumsum(rng.normal(0.1, 1, 120))
    mk = S.mann_kendall(y)
    tau = stats.kendalltau(np.arange(len(y)), y)
    assert mk["p"] == pytest.approx(tau.pvalue, rel=0.1, abs=1e-6)


def test_change_point_and_mad(record_property):
    record_property("test_id", "D-S4-CHANGEPOINT")
    series = [10] * 30 + [40] * 20
    cp = S.single_change_point(series)
    assert cp["index"] == 30 and cp["before"] == 10 and cp["after"] == 40
    med, low, high = S.mad_band([1, 2, 3, 4, 100], 3.5)
    assert med == 3 and low < 1 and high < 100


def test_cellar_comparison_matches_scipy(record_property):
    from scipy import stats
    record_property("test_id", "D-S3-SCIPY")
    result = run_analysis("cellar_comparison", F)
    north = [r["north_starts"] for r in result.data]
    south = [r["south_starts"] for r in result.data]
    assert result.metric("D-S3-rho") == pytest.approx(stats.spearmanr(north, south).statistic)
    assert result.metric("D-S3-p") == pytest.approx(stats.mannwhitneyu(north, south, method="asymptotic").pvalue, rel=1e-6)
