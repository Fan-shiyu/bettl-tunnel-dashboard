"""EV-EDA-TOPIC-B: Topic B reference values (R-B01 to R-B07), sum checks and Topic A patch acceptance."""
from __future__ import annotations

from datetime import datetime
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from bettl_analytics import Filters, run_analysis
from bettl_analytics.db import query
from bettl_analytics.format import display_rows, formatting_violations
from bettl_analytics.queries import topic_b

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from eda_app.components.state import TABLE_FIELDS, TABLE_LABELS  # noqa: E402

LOCAL = ZoneInfo("Europe/Amsterdam")
DAY = 86400


def _local_date(epoch):
    return datetime.fromtimestamp(epoch, LOCAL).date().isoformat()


def _outage(key, minimum_days=5):
    rows = [r for r in topic_b._core(False) if r["object_key"] == key and r["full_s"] > minimum_days * DAY]
    return [{"days": round(r["full_s"] / DAY, 2), "start": _local_date(r["start"]), "end": _local_date(r["end"]),
             "warned": r["warned_op"], "ongoing": r["ongoing"]} for r in rows]


def reference(number):
    filters = Filters()
    if number == 1:
        rows = query("""SELECT count(*) AS total, count(*) FILTER (WHERE tag_dubbel) AS backup,
                count(*) FILTER (WHERE NOT tag_dubbel) AS primary_copies,
                count(*) FILTER (WHERE is_primary_for_analysis) AS primary_for_analysis
            FROM fact_episode WHERE family_group = 'component_unavailable' AND duration_s > 7 * 86400""")[0]
        return rows, "21 episodes over 7 days including 3 backup copies, so 18 primary", (rows["total"], rows["backup"], rows["primary_copies"]) == (21, 3, 18)
    if number == 2:
        expected = {"*T.21=CSA210-CS010": (108.6, "2026-09-24"), "*T.21=CSA210-CS011": (108.6, "2026-09-24"),
                    "*T.01=EKC000EE01": (109.6, "2026-09-25"), "*T.01=EKE000EE05": (109.6, "2026-09-25"),
                    "*T.10=JLA100JL14": (87.7, "2026-09-03"), "*T.95=SGA000JP01": (38.4, "2026-08-23"),
                    "*T.92=PJA000EA01": (20.0, "2026-10-22"), "*T.10=JLA100JL02": (8.5, "2026-10-14")}
        observed, okay = {}, True
        for key, (days, end) in expected.items():
            match = [o for o in _outage(key) if abs(o["days"] - days) <= 0.1]
            observed[key] = match or _outage(key)
            # End dates are compared in local time with one day of tolerance (UTC and local dates differ near midnight).
            okay &= bool(match) and abs((datetime.fromisoformat(match[0]["end"]) - datetime.fromisoformat(end)).days) <= 1
        return observed, {k: f"about {d} days, ending {e}" for k, (d, e) in expected.items()}, okay
    if number == 3:
        observed = {key: [o["warned"] for o in _outage(key, 15)] for key in ("*T.92=PJA000EA01", "*T.95=SGA000JP01", "*T.10=JLA100JL14")}
        fan = [o for o in _outage("*T.10=JLA100JL14", 80)]
        okay = observed["*T.92=PJA000EA01"] == [True] and observed["*T.95=SGA000JP01"] == [True] and fan and not fan[0]["warned"]
        return observed, "Public address 2 October and fire pump 1 warned; tube 1 fan 14 (87.7 days) silent", bool(okay)
    if number == 4:
        rows = [r for r in run_analysis("headroom_series", filters, include_mass=True).data if r["rule_group"] == "RG-1"]
        window = [r for r in rows if r["end_local"] > "2026-06-08" and r["start_local"] < "2026-09-03T11:44"]
        worst = max(r["headroom"] for r in window)
        return {"max_headroom_8_jun_to_3_sep": worst, "intervals": len(window)}, "RG-1 headroom at most 2 from 8 June to 3 September", worst <= 2
    if number == 5:
        result = run_analysis("repair_days", filters)
        flagged = [r["date"] for r in result.data if r["repair_day"]]
        counts = {r["date"]: r["outages_ended"] for r in result.data if r["date"] in ("2026-09-24", "2026-09-25")}
        return {"repair_days": flagged, "threshold": result.chart_hint["threshold"], "counts": counts}, "24 and 25 September are repair days", {"2026-09-24", "2026-09-25"} <= set(flagged)
    if number == 6:
        # Checked in both the round 2 definition and the round 3 defaults (chains, mass events excluded).
        old = sum_checks(filters, chain=False, include_mass=True)
        new = sum_checks(filters)
        return {"segments_with_mass": old[0], "chains_without_mass": new[0]}, old[1], old[2] and new[2]
    if number == 7:
        groups = {g["rule_group"]: g["members"] for g in run_analysis("rule_groups", filters).chart_hint["groups"]}
        return groups, "RG-1 and RG-2 have 16 members each", groups["RG-1"] == 16 and groups["RG-2"] == 16
    raise ValueError(number)


def sum_checks(filters, **params):
    outage = {k: v for k, v in params.items() if k in ("chain", "include_mass")}
    mass = {k: v for k, v in params.items() if k == "include_mass"}
    kpis = {m.id: m.value for m in run_analysis("outage_kpis", filters, **outage).headline}
    catalogue = run_analysis("outage_catalogue", filters, **outage).data
    backlog = run_analysis("outage_backlog", filters, **outage).data
    shares = run_analysis("headroom_time_share", filters, **mass).data
    series = [r for r in run_analysis("headroom_series", filters, **mass).data if r["rule_group"] == "RG-1"]
    detail = [r for r in run_analysis("rule_group_detail", filters, rule_group="RG-1", **mass).data if r["kind"] == "headroom"]
    summary = run_analysis("system_outage_summary", filters, **outage).data
    bar_sums = {}
    for row in shares:
        bar_sums[row["rule_group"]] = bar_sums.get(row["rule_group"], 0) + row["share_pct"]
    observed = {
        "B-C2 area": sum(r["component_days"] for r in backlog), "B-K2": kpis["B-K2"],
        "B-T1 component-days": sum(r["clipped_duration_s"] for r in catalogue) / DAY,
        "B-T3 total component-days": next(r["component_days"] for r in summary if r["system_code"] == "all"),
        "B-T1 components": len({r["object_key"] for r in catalogue}), "B-K1": kpis["B-K1"],
        "B-T1 silent over 7 days": sum(r["outage_type"] == "silent" and r["full_duration_s"] > 7 * DAY for r in catalogue), "B-K3": kpis["B-K3"],
        "B-C4 bar sums": bar_sums,
        "B-C8 equals B-C3 (RG-1)": [{k: r[k] for k in ("start_local", "end_local", "failures", "headroom")} for r in detail]
                                    == [{k: r[k] for k in ("start_local", "end_local", "failures", "headroom")} for r in series]}
    okay = (abs(observed["B-C2 area"] - kpis["B-K2"]) < 1e-6 and abs(observed["B-T1 component-days"] - kpis["B-K2"]) < 1e-6
            and abs(observed["B-T3 total component-days"] - kpis["B-K2"]) < 1e-6
            and observed["B-T1 components"] == kpis["B-K1"] and observed["B-T1 silent over 7 days"] == kpis["B-K3"]
            and all(abs(v - 100) < 1e-6 for v in bar_sums.values()) and observed["B-C8 equals B-C3 (RG-1)"])
    observed["B-C8 equals B-C3 (RG-1)"] = bool(observed["B-C8 equals B-C3 (RG-1)"])
    return observed, "Area = B-K2; table totals = KPIs; each B-C4 bar = 100%; B-C8 = B-C3 for RG-1", okay


# R-B05 (round 2 repair days) is replaced by R-BP04 in round 3 (tests/unit/test_EV_EDA_TOPIC_C.py).
@pytest.mark.parametrize("number", [1, 2, 3, 4, 6, 7], ids=lambda n: f"R-B{n:02}")
def test_reference_b(number, record_property):
    record_property("test_id", f"R-B{number:02}")
    observed, expected, passed = reference(number)
    record_property("observed", json.dumps(observed, default=str))
    record_property("expected", json.dumps(expected, default=str))
    assert passed, f"Observed {observed}; expected {expected}"


def test_mann_whitney_matches_scipy(record_property):
    record_property("test_id", "B-S3-MWU")
    import numpy as np
    from scipy.stats import mannwhitneyu
    result = run_analysis("silent_vs_warned", Filters(), chain=False, include_mass=True)
    silent = [r["full_duration_s"] for r in result.data if r["outage_type"] == "silent"]
    warned = [r["full_duration_s"] for r in result.data if r["outage_type"] == "warned"]
    reference_test = mannwhitneyu(silent, warned, alternative="two-sided", method="asymptotic")
    observed = {"u": result.chart_hint["u"], "p": result.chart_hint["p"], "scipy_u": float(reference_test.statistic), "scipy_p": float(reference_test.pvalue)}
    record_property("observed", json.dumps(observed))
    assert np.isclose(observed["u"], observed["scipy_u"]) and np.isclose(observed["p"], observed["scipy_p"], rtol=1e-9, atol=1e-15)


def test_proposal_is_data_driven(record_property):
    record_property("test_id", "B-S1")
    sensitivity = run_analysis("threshold_sensitivity", Filters(), chain=False, include_mass=True)
    hint = sensitivity.chart_hint
    record_property("observed", json.dumps({"proposal_s": sensitivity.headline[0].value, "valley_s": sensitivity.headline[1].value, "basis": hint["basis"]}))
    assert hint["clear"] and 60 < sensitivity.headline[1].value < 3600
    assert [row["outages"] for row in sensitivity.data][:5] == sorted([row["outages"] for row in sensitivity.data][:5], reverse=True)


def test_formatting_ap3(record_property):
    """AP-3: no visible table value with more than 2 decimals or with seconds or microseconds."""
    record_property("test_id", "AP-3")
    from bettl_analytics import AnalysisResult
    calls = {"A-T1": ("warnings_list", {}), "A-T2": ("driver_summary", {}), "A-T3": ("incident_drivers", {}), "A-T4": ("precursors", {}),
             "A-T5": ("recurrence", {}), "A-S4": ("watch_backtest", {}), "B-T1": ("outage_catalogue", {}), "B-T2": ("rule_summary", {}),
             "B-T3": ("system_outage_summary", {}), "B-T4": ("repair_days", {}), "B-T5": ("watchlist", {}), "B-T6": ("threshold_sensitivity", {}),
             "B-S4": ("rule_check", {}), "B-S5": ("watchlist_evaluation", {})}
    problems = {}
    for table_id, (function_id, kwargs) in calls.items():
        rows = display_rows(run_analysis(function_id, Filters(), **kwargs), TABLE_FIELDS.get(table_id), TABLE_LABELS.get(table_id))
        found = formatting_violations(json.dumps(rows, ensure_ascii=False))
        if found:
            problems[table_id] = found[:5]
    groups = run_analysis("rule_groups", Filters()).chart_hint["groups"]
    found = formatting_violations(json.dumps(display_rows(AnalysisResult(id="rule_groups", title="", data=groups), TABLE_FIELDS["B-RG"]), ensure_ascii=False))
    if found:
        problems["B-RG"] = found[:5]
    record_property("observed", json.dumps(problems))
    assert not problems, problems


def test_precursor_windows_ap4(record_property):
    record_property("test_id", "AP-4")
    result = run_analysis("precursors", Filters())
    metrics = {m.id: m.value for m in result.headline}
    by = {(r["start_local"][:16], r["window_days"]): r for r in result.data}
    october = by[("2026-10-02T13:32", 7)]
    pa_zero = {day: by[(day, 7)]["driver_events"] for day in ("2026-08-04T08:01", "2026-09-26T10:19")}
    observed = {"shortened": metrics["precursor_shortened"], "excluded": metrics["precursor_excluded"],
                "episode_followers": metrics["precursor_episode_followers"],
                "2 Oct 7-day effective days": october["window_effective_days"], "public address 7-day driver events": pa_zero,
                "16 Jul anchor": by[("2026-07-16T14:42", 7)]["episode_start_local"][:16]}
    record_property("observed", json.dumps(observed))
    assert october["shortened"] and observed["16 Jul anchor"].startswith("2026-07-15")
    assert all(rows["episode_follower"] for (start, _), rows in by.items() if start.startswith("2026-08-11") and start != "2026-08-11T08:36")


def test_drivers_dedup_ap6(record_property):
    record_property("test_id", "AP-6")
    incident = next(r for r in run_analysis("warnings_list", Filters()).data if r["start_date"] == "2026-10-02")
    rows = run_analysis("incident_drivers", Filters(selected_id=incident["incident_id"])).data
    public = [r for r in rows if r["object_key"] == "*T.92=PJA000EA01"]
    record_property("observed", json.dumps({"rows": len(rows), "public_address_rows": len(public), "offset": public[0]["offset_s"] if public else None}))
    assert len(public) == 1 and len(rows) == len({r["object_key"] for r in rows})
