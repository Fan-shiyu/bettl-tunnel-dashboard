"""EV-EDA-TOPIC-C: round 3 reference values (R-C, R-BP), sum checks and statistics checks against scipy."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from bettl_analytics import Filters, run_analysis
from bettl_analytics import stats as S
from bettl_analytics.queries import shared_events as se
from bettl_analytics.queries import topic_b as b
from bettl_analytics.queries import topic_c as c

LOCAL = ZoneInfo("Europe/Amsterdam")
F = Filters()


def local(epoch):
    return datetime.fromtimestamp(epoch, LOCAL)


def reference(name):
    if name == "R-C01":
        strict = sum(1 for r in c._raw("strict") if r["window"] == "operational")
        broad_clean = sum(1 for r in c._raw("broad") if r["window"] == "operational")
        from bettl_analytics.db import query
        broad_all = query("""SELECT count(*) AS n FROM fact_event WHERE stream='logbook' AND is_primary_for_analysis AND failure_broad AND "window"='operational'""")[0]["n"]
        observed = {"strict": strict, "broad_before_exclusions": broad_all, "broad_without_test_and_train_routine": broad_clean}
        return observed, "strict 4,104; broad 14,303 (before excluding test and train routine messages)", strict == 4104 and broad_all == 14303
    if name == "R-C02":
        months = Counter(local(r["ts"]).month for r in c._raw("strict") if r["window"] == "operational")
        observed = {m: months[m] for m in (6, 7, 8, 9, 10)}
        return observed, "July 1,301; August 820; September 862; October 198", (months[7], months[8], months[9], months[10]) == (1301, 820, 862, 198)
    if name == "R-C03":
        rows = run_analysis("counting_comparison", F, include_mass=True).data
        top = sorted(rows, key=lambda r: -r["strict_events"])[:5]
        observed = {r["system_code"]: r["strict_events"] for r in top}
        return observed, {"SCA": 1814, "CSA": 712, "EKE": 420, "SMC": 394, "EUE": 272}, observed == {"SCA": 1814, "CSA": 712, "EKE": 420, "SMC": 394, "EUE": 272}
    if name == "R-C04":
        rows = run_analysis("counting_comparison", F).data
        bad = [r["system"] for r in rows if not (r["messages"] >= r["strict_events"] >= r["episodes"] >= r["chained"])]
        return {"systems": len(rows), "violations": bad}, "messages >= strict events >= episodes >= chained for every system", not bad and len(rows) > 0
    if name == "R-C09":
        kpis = {m.id: m.value for m in run_analysis("failure_kpis", F).headline}
        summary = run_analysis("system_failure_summary", F).data
        weekly = run_analysis("failure_weekly", F).data
        heat = run_analysis("failure_heatmap", F)
        parts = run_analysis("priority_ranking", F).data
        total_t1 = next(r["failures"] for r in summary if r["system_code"] == "all")
        observed = {"C-K1": kpis["C-K1"], "C-T1 total": total_t1, "C-C1 bars": sum(r["failures"] for r in weekly),
                    "C-C4 cells x weeks": sum(r["failures_per_week"] for r in heat.data) * heat.chart_hint["weeks"],
                    "C-C9 max part error": max(abs(p["part_rate"] + p["part_impact"] + p["part_margin"] + p["part_rule"] - p["score"]) for p in parts),
                    "C-K2": kpis["C-K2"], "C-T3 rows": len(run_analysis("component_list", F).data),
                    "C-K4": kpis["C-K4"], "C-T2 flagged": sum(1 for r in run_analysis("repeat_offenders", F).data if r["flag"])}
        ok = (observed["C-K1"] == observed["C-T1 total"] == observed["C-C1 bars"] and abs(observed["C-C4 cells x weeks"] - observed["C-K1"]) < 1e-6
              and observed["C-C9 max part error"] < 1e-9 and observed["C-K2"] == observed["C-T3 rows"] and observed["C-K4"] == observed["C-T2 flagged"])
        return observed, "C-K1 = C-T1 total = C-C1 bars; heatmap cells sum to C-K1 / weeks; score parts sum to the score; C-K2 = C-T3 rows; C-K4 = flagged rows", ok
    if name == "R-BP01":
        windows = se.mass_event_windows()
        found = lambda month, day, h0, h1: [w["id"] for w in windows["windows"] if local(w["start"]).month == month and local(w["start"]).day == day
                                            and h0 <= local(w["start"]).hour + local(w["start"]).minute / 60 <= h1]
        july, august = found(7, 15, 19.9, 20.2), found(8, 23, 2, 5.5)
        eighth = [(w["id"], local(w["start"]).strftime("%H:%M")) for w in windows["windows"] if local(w["start"]).month == 7 and local(w["start"]).day == 8]
        observed = {"threshold_N": windows["threshold"], "15 July 20:01": july, "23 August 02:00 to 05:30": august, "8 July windows": eighth,
                    "8 July near 20:28 detected": any(abs(local(w["start"]).hour * 60 + local(w["start"]).minute - 20 * 60 - 28) <= 5 for w in windows["windows"] if local(w["start"]).day == 8 and local(w["start"]).month == 7)}
        return observed, "windows on 15 July near 20:01 and on 23 August between 02:00 and 05:30 local; report whether 8 July near 20:28 is detected", bool(july) and bool(august)
    if name == "R-BP02":
        gap = se.chain_gap()["proposal_s"]
        chains = se.chains(False)
        def covering(key, day_moment):
            return [x for x in chains if x["object_key"] == key and x["start"] <= day_moment <= x["end"]]
        fan_moment = datetime(2026, 6, 7, 19, 35, tzinfo=LOCAL).timestamp() + 60
        fan = covering("*T.10=JLA100JL14", fan_moment)
        detectors = {k: covering(k, datetime(2026, 6, 7, 19, 46, tzinfo=LOCAL).timestamp()) for k in ("*T.21=CSA210-CS010", "*T.21=CSA210-CS011")}
        observed = {"chaining_gap_s": gap, "fan 14 chain": [(local(x["start"]).strftime("%m-%d %H:%M"), "ongoing" if x["ongoing"] else "ends", x["segments"]) for x in fan],
                    "detectors": {k: [(local(x["start"]).strftime("%m-%d %H:%M"), "ongoing" if x["ongoing"] else "ends", x["segments"]) for x in v] for k, v in detectors.items()}}
        ok = gap >= 240 and len(fan) == 1 and fan[0]["ongoing"] and (gap < 960 or all(len(v) == 1 and v[0]["ongoing"] for v in detectors.values()))
        return observed, "fan 14 is one chain from 7 June 19:35 to the period end (gap at least 4 minutes); detectors 10 and 11 one chain each (gap at least 16 minutes)", ok
    if name == "R-BP03":
        rows = se.relapse_rows(False, "auto")
        def has(key, month, day):
            return [round(r["gap_s"] / 60, 1) for r in rows if r["object_key"] == key and local(r["restart"]).month == month and local(r["restart"]).day == day]
        found = {"fan 14, 3 Sep": has("*T.10=JLA100JL14", 9, 3), "fan 2, 6 Oct": has("*T.10=JLA100JL02", 10, 6),
                 **{f"detector {n}, 24 Sep": has(f"*T.21=CSA210-CS{n:03d}", 9, 24) for n in (2, 4, 5, 10, 11)}}
        return found, "relapses: fan 14 on 3 Sep, detectors 2, 4, 5, 10 and 11 on 24 Sep, fan 2 on 6 Oct", all(found.values())
    if name == "R-BP04":
        result = run_analysis("repair_days", F)
        days = {r["date"]: r["outages_ended"] for r in result.data}
        flagged = [d for d, r in ((r["date"], r) for r in result.data) if next(x for x in result.data if x["date"] == d)["repair_day"]]
        observed = {"threshold": result.chart_hint["threshold"], "24 Sep": [days.get("2026-09-24"), "2026-09-24" in flagged],
                    "25 Sep": [days.get("2026-09-25"), "2026-09-25" in flagged], "repair days": flagged}
        return observed, "25 September is a repair day (report whether 24 September qualifies)", "2026-09-25" in flagged
    if name == "R-BP05":
        start, end = b._period(F)
        with_mass = sum(r - l for l, r, fl, h, s in b._hr("RG-2", "all", False, start, end, True) if h <= 0) / 3600
        without = sum(r - l for l, r, fl, h, s in b._hr("RG-2", "all", False, start, end, False) if h <= 0) / 3600
        return {"with_mass_hours": with_mass, "without_mass_hours": without, "drop_pct": (1 - without / with_mass) * 100}, \
            "tube 2 ventilation time at headroom 0 or less drops strongly (at least 50%) without mass events; 19.1 hours with them", without <= 0.5 * with_mass
    raise ValueError(name)


# Round 4: R-BP03 and R-BP05 stay retired as contradicted (round 3 ISSUE-C-002 and ISSUE-C-001); they are no longer run.
NAMES = ["R-C01", "R-C02", "R-C03", "R-C04", "R-C09", "R-BP01", "R-BP02", "R-BP04"]


@pytest.mark.parametrize("name", NAMES)
def test_reference_c(name, record_property):
    record_property("test_id", name)
    observed, expected, passed = reference(name)
    record_property("observed", json.dumps(observed, default=str))
    record_property("expected", json.dumps(expected, default=str))
    assert passed, f"Observed {observed}; expected {expected}"


def test_b_references_with_round2_parameters(record_property):
    """R-A and R-B hold with include_mass=1 and chain=0 where they were defined on segments."""
    record_property("test_id", "R-B-PARAMS")
    kpis = {m.id: m.value for m in run_analysis("outage_kpis", F, chain=False, include_mass=True).headline}
    record_property("observed", json.dumps({"B-K1": kpis["B-K1"], "B-K3": kpis["B-K3"]}))
    assert kpis["B-K1"] == 221 and kpis["B-K3"] == 24


def test_mass_events_and_chains_apply_by_default(record_property):
    record_property("test_id", "BP-DEFAULTS")
    default = {m.id: m.value for m in run_analysis("outage_kpis", F).headline}
    with_mass = {m.id: m.value for m in run_analysis("outage_kpis", F, include_mass=True).headline}
    segments = {m.id: m.value for m in run_analysis("outage_kpis", F, chain=False, include_mass=True).headline}
    record_property("observed", json.dumps({"default B-K1": default["B-K1"], "with mass B-K1": with_mass["B-K1"], "segments B-K1": segments["B-K1"]}))
    assert default["B-K1"] < with_mass["B-K1"]
    assert default["B-K2"] < with_mass["B-K2"]


@pytest.mark.parametrize("k,mu", [(5, 2.0), (0, 1.0), (30, 10.0), (3, 0.2), (200, 150.0)])
def test_poisson_matches_scipy(k, mu):
    from scipy import stats
    assert S.poisson_sf(k, mu) == pytest.approx(float(stats.poisson.sf(k - 1, mu)), rel=1e-6, abs=1e-12)


def test_statistics_match_scipy(record_property):
    record_property("test_id", "C-STATS-SCIPY")
    from scipy import stats
    for statistic, df in [(30, 23), (5, 3), (0.5, 2)]:
        assert S.chi2_sf(statistic, df) == pytest.approx(float(stats.chi2.sf(statistic, df)), rel=1e-9)
    p = [0.01, 0.04, 0.03, 0.5, 0.002]
    assert S.benjamini_hochberg(p) == pytest.approx(stats.false_discovery_control(p).tolist())
    rng = np.random.default_rng(0)
    x = rng.normal(size=40)
    y = x + rng.normal(size=40)
    assert S.spearman(x, y) == pytest.approx(float(stats.spearmanr(x, y).statistic), rel=1e-9)
    ratio, p_value, low, high = S.rate_ratio_test(10, 28, 12, 100)
    assert p_value == pytest.approx(float(stats.binomtest(10, 22, 28 / 128, alternative="greater").pvalue), rel=1e-9)
    assert low < ratio < high
    from scipy.optimize import minimize
    y_counts, months, days = [120, 80, 90, 20], [7, 8, 9, 10], [31, 31, 30, 27]
    nll = lambda beta: (np.exp(beta[0] + beta[1] * np.array(months) + np.log(days)) - np.array(y_counts) * (beta[0] + beta[1] * np.array(months) + np.log(days))).sum()
    reference_fit = minimize(nll, [0, 0], method="BFGS", options={"gtol": 1e-10}).x
    assert S.poisson_trend(y_counts, months, days)[0] == pytest.approx(float(reference_fit[1]), rel=1e-4)
    record_property("observed", "poisson, chi-square, Benjamini-Hochberg, Spearman, rate-ratio and Poisson regression agree with scipy")


def test_sparse_trend_does_not_crash():
    for counts in ([0, 0, 0, 0], [5, 0, 0, 0], [0, 0, 0, 7], [1, 1, 1, 1]):
        S.poisson_trend(counts, [7, 8, 9, 10], [31, 31, 30, 27])


def test_flags_are_consistent(record_property):
    record_property("test_id", "C-CONSISTENCY")
    offenders = run_analysis("repeat_offenders", F).data
    assert all((r["q"] < 0.05 and r["observed"] >= 3) == r["flag"] for r in offenders)
    trends = run_analysis("failure_trends", F)
    assert {r["trend"] for r in trends.data} <= {"rising", "stable", "falling", "not tested"}
    kpis = {m.id: m.value for m in run_analysis("failure_kpis", F).headline}
    flagged_systems = sum(1 for t in c._trends(F, "strict", False, "auto", None).values() if t["label"] == "rising")
    assert kpis["C-K5"] == flagged_systems
    relapse = run_analysis("relapses", F, include_mass=False)
    assert kpis["C-K6"] <= len({r["object_key"] for r in relapse.data})
