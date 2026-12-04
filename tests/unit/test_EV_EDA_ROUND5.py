"""EV-EDA-ROUND5: Topic F references (R-F01 to R-F10), Topic D patch references (R-DP01, R-DP02), sum checks and
JSON round-trips of the round 5 functions."""
from __future__ import annotations

from datetime import datetime
import json
from zoneinfo import ZoneInfo

import pytest

from bettl_analytics import Filters, run_analysis
from bettl_analytics.db import query
from bettl_analytics.queries import shared_events as se
from bettl_analytics.queries import topic_f as f

LOCAL = ZoneInfo("Europe/Amsterdam")
F = Filters()
JULY = "2026-07-15-2001"
AUGUST = "2026-08-23-0231"
EIGHTH = "2026-07-08-2113"


def local(epoch):
    return datetime.fromtimestamp(epoch, LOCAL)


def hm(epoch):
    return local(epoch).strftime("%m-%d %H:%M") if epoch else None


def reference(name):
    if name == "R-F01":
        ep = f.episode_by_id(JULY, F)
        starts = [local(w["start"]).strftime("%m-%d %H:%M") for w in ep["windows"]]
        first = ep["windows"][0]
        observed = {"episode": ep["episode_id"], "windows": starts, "first window": [first["components"], first["systems"], first["label"]]}
        expected = ["07-15 20:01", "07-15 21:50", "07-15 22:19", "07-15 22:45", "07-15 23:56", "07-16 06:47", "07-16 12:43"]
        return observed, "windows 20:01, 21:50, 22:19, 22:45, 23:56 (15 July), 06:47 and 12:43 (16 July) in one episode; 20:01 window 63 components, 9 systems, power-related", \
            starts == expected and first["components"] == 63 and first["systems"] == 9 and first["label"].startswith("power-related")
    if name == "R-F02":
        ep = f.episode_by_id(JULY, F)
        warnings = [(hm(w["start"]), hm(w["end"]), round(w["hours"], 2), w["driver"]) for w in ep["warnings"]]
        kpis = run_analysis("event_kpis", F, episode=JULY)
        observed = {"warnings": warnings, "F-K4": kpis.metric("F-K4")}
        return observed, "warning 15 July 20:01 to 16 July 14:28 (about 18.4 hours), fire main driver", \
            any(w[0] == "07-15 20:01" and w[1] == "07-16 14:28" and abs(w[2] - 18.4) < 0.1 and "Fire" in w[3] for w in warnings)
    if name == "R-F03":
        rows = [r for r in f.outages(JULY) if r["in_episode"] and "fire pump" in r["component"].lower() and r["start"] < f.episode_by_id(JULY, F)["start"] + 300]
        observed = {r["component"]: hm(r["end"]) for r in rows}
        return observed, "fire pumps unavailable until about 02:28 local (Given); fire pump 1 lingers until 23 August", \
            observed.get("Fire main, fire pump 2") == "07-16 02:28"
    if name == "R-F04":
        found = {w["id"]: (local(w["start"]).strftime("%H:%M"), len(w["objects"])) for w in se.cascade_windows()["windows"]
                 if w["system_code"] == "JLA" and local(w["start"]).strftime("%m-%d %H:%M") in ("07-15 23:08", "07-16 02:43")}
        return found, "tube 2 fan cascades at 23:08 and 02:43 local, 18 components each", sorted(v for v in found.values()) == [("02:43", 18), ("23:08", 18)]
    if name == "R-F05":
        rows = [r for r in f.outages(JULY) if r["component"] == "Fire main, fire pump 1" and r["in_episode"]]
        observed = [{"end": hm(r["end"]), "days": round(r["duration_s"] / 86400, 2), "lingering": r["lingering"]} for r in rows]
        return observed, "fire pump 1 lingering until 23 August (about 38.4 days)", any(o["lingering"] and o["end"].startswith("08-23") and abs(o["days"] - 38.4) < 0.2 for o in observed)
    if name == "R-F06":
        pw = f.power(JULY)
        observed = {"logbook loss": hm(pw["log_loss"]), "logbook back": hm(pw["log_back"]), "measured loss": hm(pw["meas_loss"]),
                    "measured back": hm(pw["meas_back"]), "UPS on battery": [hm(pw["ups_on"]), hm(pw["ups_off"])],
                    "hours without mains (logbook)": round((pw["log_back"] - pw["log_loss"]) / 3600, 2)}
        return observed, "mains to both UPSs lost for about 2 hours from about 20:01 (Given); detected restoration reported", \
            observed["logbook loss"] == "07-15 20:01" and 1.8 <= observed["hours without mains (logbook)"] <= 2.6 and observed["measured loss"] in ("07-15 20:01", "07-15 20:02")
    if name == "R-F07":
        rows = [r for r in f.outages(JULY) if r["in_episode"] and r["system_code"] == "JLA" and " fan " in r["component"]]
        lost = sorted({r["component"] for r in rows if r["component"].split()[-1].isdigit() and int(r["component"].split()[-1]) <= 8})
        types = {r["recovery_type"] for r in rows if r["component"] in lost}
        observed = {"fans 1 to 8 out": lost, "recovery types (hypothesis)": sorted(types)}
        return observed, "fans 1 to 8 lost in both tubes; fan switching did not recover automatically (Given); report what the recovery type shows", len(lost) == 16
    if name == "R-F08":
        ep = f.episode_by_id(AUGUST, F)
        observed = {"windows": [(local(w["start"]).strftime("%m-%d %H:%M"), w["label"]) for w in ep["windows"]],
                    "warnings": [(hm(w["start"]), hm(w["end"]), round(w["hours"], 2)) for w in ep["warnings"]]}
        return observed, "23 August: power-related window at 02:31 and a warning from 02:31 to 04:54 (about 2.4 hours); the window label is reported as observed", \
            observed["windows"][0][0] == "08-23 02:31" and any(abs(w[2] - 2.4) < 0.1 and w[1] == "08-23 04:54" for w in observed["warnings"])
    if name == "R-F09":
        ep = f.episode_by_id(EIGHTH, F)
        w = ep["windows"][0]
        observed = {"label": ep["label"], "components": w["components"], "systems": w["systems"]}
        return observed, "8 July 21:13 control-system-wide, 640 components across 30 systems", \
            ep["label"].startswith("control-system-wide") and w["components"] == 640 and w["systems"] == 30
    if name == "R-F10":
        n = query("SELECT count(DISTINCT signal_id) AS n FROM measurement_window WHERE window_type = 'outage_15jul'")[0]["n"]
        return {"signals": n}, "the pre-cut 15 July measurement window has 307 signals", n == 307
    if name == "R-DP01":
        rows = run_analysis("exercise_status", F, asset_group="fans").data
        fan = next(r for r in rows if r["asset"] == "Tube 1 fan 14")
        observed = {k: fan[k] for k in ("last_run_type", "days_since", "status", "runs_too_short")}
        return observed, "tube 1 fan 14 never exercised and overdue after DP-1", fan["never_exercised"] and fan["status"] == "overdue"
    if name == "R-DP02":
        rows = run_analysis("exercise_status", F, asset_group="fans").data
        names = [f"Tube 1 fan {n}" for n in (9, 10, 11, 12)] + [f"Tube 2 fan {n}" for n in (11, 12, 13, 14)]
        observed = {r["asset"]: r["runs_night"] for r in rows if r["asset"] in names}
        history = run_analysis("exercise_history", F, asset_group="fans").chart_hint
        observed["sensitivity"] = history["night_sensitivity"]
        return observed, "tube 1 fans 9 to 12 and tube 2 fans 11 to 14 show night operation (counts reported)", all(observed.get(n, 0) > 0 for n in names)
    raise ValueError(name)


NAMES = [f"R-F{n:02d}" for n in range(1, 11)] + ["R-DP01", "R-DP02"]


@pytest.mark.parametrize("name", NAMES)
def test_reference_f(name, record_property):
    record_property("test_id", name)
    observed, expected, passed = reference(name)
    record_property("observed", json.dumps(observed, default=str))
    record_property("expected", json.dumps(expected, default=str))
    assert passed, f"Observed {observed}; expected {expected}"


def test_f_sums(record_property):
    record_property("test_id", "F-SUMS")
    kpis = run_analysis("event_kpis", F, episode=JULY)
    outages = run_analysis("event_component_outages", F, episode=JULY)
    recovery = run_analysis("event_recovery", F, episode=JULY)
    curve = run_analysis("event_unavailable_curve", F, episode=JULY)
    systems = [r for r in recovery.data if r["kind"] == "system"]
    observed = {"F-K1": kpis.metric("F-K1"), "F-T2 components": len({r["object_key"] for r in outages.data}), "F-K2": kpis.metric("F-K2"),
                "F-T3 rows": len(systems), "F-T3 outages": sum(r["outages"] for r in systems), "F-T2 rows": len(outages.data),
                "F-C1 episode components": curve.chart_hint["episode_components"], "F-C1 peak": curve.chart_hint["peak"]}
    record_property("observed", json.dumps(observed))
    assert observed["F-K1"] == observed["F-T2 components"] == observed["F-C1 episode components"]
    assert observed["F-K2"] == observed["F-T3 rows"] and observed["F-T3 outages"] == observed["F-T2 rows"]
    assert observed["F-C1 peak"] >= 63  # the first window alone has 63 components starting an outage


def test_f_kpis_other_episodes(record_property):
    record_property("test_id", "F-KPIS-EPISODES")
    out = {}
    for ep in (JULY, AUGUST, EIGHTH):
        k = run_analysis("event_kpis", F, episode=ep)
        out[ep] = {m.id: m.value for m in k.headline}
    record_property("observed", json.dumps(out, default=str))
    assert abs(out[AUGUST]["F-K4"] - 2.4) < 0.1 and out[JULY]["F-K6"] >= 1
