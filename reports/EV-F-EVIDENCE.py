"""EV-F-EVIDENCE: producer evidence for round 5 (Topic D patch and Topic F).

Run from the repository root after tests/run_eda.py: python reports/EV-F-EVIDENCE.py
Writes eda_output/round5/verification/EV-F-EVIDENCE.json, the saved queries (queries/<evidence id>.sql with results) and the
independent second-path checks (two_path_checks.csv). Numbers come from registered analysis functions; the second path is
plain SQL on the foundation tables, named after its evidence ID.
"""
from __future__ import annotations

import csv
from collections import Counter
from datetime import datetime
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bettl_analytics import Filters, run_analysis  # noqa: E402
from bettl_analytics.db import query  # noqa: E402
from bettl_analytics.paths import VERIFY_DIR  # noqa: E402
from bettl_analytics.queries import topic_f as f  # noqa: E402

F = Filters()
LOCAL = ZoneInfo("Europe/Amsterdam")
EPISODES = ("2026-07-15-2001", "2026-08-23-0231", "2026-07-08-2113")
QUERIES = {
    "EV-F-Q01-warning-15jul": """SELECT incident_id, strftime(timezone('Europe/Amsterdam', start_utc), '%Y-%m-%d %H:%M') AS start_local,
            strftime(timezone('Europe/Amsterdam', end_utc), '%Y-%m-%d %H:%M') AS end_local, round(epoch(end_utc - start_utc) / 3600, 2) AS hours
        FROM fact_incident WHERE is_default AND start_utc BETWEEN TIMESTAMPTZ '2026-07-15 17:55:00+00' AND TIMESTAMPTZ '2026-07-15 18:10:00+00'""",
    "EV-F-Q02-fire-pump-1": """SELECT strftime(timezone('Europe/Amsterdam', start_utc), '%Y-%m-%d %H:%M') AS start_local,
            strftime(timezone('Europe/Amsterdam', end_utc), '%Y-%m-%d %H:%M') AS end_local, round(duration_s / 86400, 2) AS days
        FROM fact_episode WHERE object_key = '*T.95=SGA000JP01' AND is_primary_for_analysis AND family_group = 'component_unavailable'
          AND start_utc BETWEEN TIMESTAMPTZ '2026-07-15 17:55:00+00' AND TIMESTAMPTZ '2026-07-15 18:10:00+00'""",
    "EV-F-Q03-mains-logbook": """SELECT melding, min(strftime(timezone('Europe/Amsterdam', ts_utc), '%Y-%m-%d %H:%M:%S')) AS first_local
        FROM fact_event WHERE stream = 'logbook' AND is_primary_for_analysis AND melding IN ('Netvoeding uitval', 'Uitval NET-Spanning', 'UPS bedrijf')
          AND ts_utc BETWEEN TIMESTAMPTZ '2026-07-15 17:55:00+00' AND TIMESTAMPTZ '2026-07-15 19:00:00+00' GROUP BY 1 ORDER BY 1""",
    "EV-F-Q04-mains-measured": """WITH p AS (SELECT quantile_cont(v_avg, 0.01) AS p1 FROM fact_measurement WHERE signal_id = 420
            AND ts_utc BETWEEN TIMESTAMPTZ '2026-07-08 18:01:00+00' AND TIMESTAMPTZ '2026-07-15 15:01:00+00' AND v_avg IS NOT NULL)
        SELECT strftime(timezone('Europe/Amsterdam', min(ts_utc)), '%Y-%m-%d %H:%M') AS first_minute_below_p1, any_value(p.p1) AS p1
        FROM fact_measurement, p WHERE signal_id = 420 AND ts_utc BETWEEN TIMESTAMPTZ '2026-07-15 17:56:00+00' AND TIMESTAMPTZ '2026-07-16 18:00:00+00'
          AND v_avg < p.p1""",
    "EV-F-Q05-components-15jul": """SELECT count(DISTINCT object_key) AS components, count(*) AS outages FROM fact_episode
        WHERE is_primary_for_analysis AND family_group = 'component_unavailable'
          AND start_utc BETWEEN TIMESTAMPTZ '2026-07-15 17:59:00+00' AND TIMESTAMPTZ '2026-07-16 10:46:00+00'""",
    "EV-F-Q06-precut-window": "SELECT count(DISTINCT signal_id) AS signals FROM measurement_window WHERE window_type = 'outage_15jul'",
    "EV-F-Q07-warning-23aug": """SELECT strftime(timezone('Europe/Amsterdam', start_utc), '%Y-%m-%d %H:%M') AS start_local,
            strftime(timezone('Europe/Amsterdam', end_utc), '%Y-%m-%d %H:%M') AS end_local, round(epoch(end_utc - start_utc) / 3600, 2) AS hours
        FROM fact_incident WHERE is_default AND start_utc BETWEEN TIMESTAMPTZ '2026-08-23 00:25:00+00' AND TIMESTAMPTZ '2026-08-23 00:40:00+00'""",
}


def save_queries():
    folder = VERIFY_DIR / "queries"
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, sql in QUERIES.items():
        (folder / f"{name}.sql").write_text(sql + "\n", encoding="utf-8")
        rows = query(sql)
        out[name] = rows
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            if rows:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
    return out


def hm(text):
    return str(text)[:16].replace("T", " ") if text else None


def main():
    VERIFY_DIR.mkdir(parents=True, exist_ok=True)
    q = save_queries()
    ev = {}
    # Topic D patch
    fans = run_analysis("exercise_status", F, asset_group="fans")
    allst = run_analysis("exercise_status", F, asset_group="all")
    hist = run_analysis("exercise_history", F, asset_group="all")
    ev["dp1"] = {"minimum_s": allst.chart_hint["minimum_s"], "basis": allst.chart_hint["minimum_basis"], "sensitivity": allst.chart_hint["minimum_sensitivity"],
                 "status_before": allst.chart_hint["status_every_run_counts"], "status_after": allst.chart_hint["status_meaningful_runs"],
                 "never": [r["asset"] for r in allst.data if r["never_exercised"]],
                 "fan14": next(r for r in fans.data if r["asset"] == "Tube 1 fan 14")}
    ev["dp2"] = {"before": hist.chart_hint["types_before_dp2"], "after": hist.chart_hint["types_after_dp2"], "assets": hist.chart_hint["night_operation_assets"],
                 "sensitivity": hist.chart_hint["night_sensitivity"],
                 "per_fan": {r["asset"]: r["runs_night"] for r in fans.data if r["runs_night"] or r["asset"] in ("Tube 1 fan 9", "Tube 1 fan 10")}}
    # Topic F
    ev["episodes"] = run_analysis("event_episodes", F).data
    ev["episode_windows"] = {e["episode_id"]: [{"start": datetime.fromtimestamp(w["start"], LOCAL).strftime("%Y-%m-%d %H:%M"), **{k: w[k] for k in ("components", "systems", "label")}}
                                               for w in e["windows"]] for e in f.episodes() if e["operational"]}
    for ep in EPISODES:
        key = ep[5:10]
        ev[f"kpis_{key}"] = {m.id: m.value for m in run_analysis("event_kpis", F, episode=ep).headline}
        ev[f"kpis_hint_{key}"] = run_analysis("event_kpis", F, episode=ep).chart_hint
        power = run_analysis("event_power", F, episode=ep)
        ev[f"moments_{key}"] = [r for r in power.data if r["kind"] == "moment"]
        ev[f"power_{key}"] = {m.id: m.value for m in power.headline}
        ev[f"headroom_{key}"] = {m.id: m.value for m in run_analysis("event_headroom", F, episode=ep).headline}
    july = "2026-07-15-2001"
    rec = run_analysis("event_recovery", F, episode=july)
    ev["recovery_systems"] = [r for r in rec.data if r["kind"] == "system"]
    ev["recovery_headline"] = {m.id: m.value for m in rec.headline}
    ev["recovery_hint"] = rec.chart_hint
    outages = run_analysis("event_component_outages", F, episode=july)
    ev["outages_top40"] = outages.data[:40]
    ev["outages_n"] = len(outages.data)
    ev["power_counts"] = outages.chart_hint["power_counts"]
    ev["power_headline"] = {m.id: m.value for m in outages.headline}
    ev["checklist"] = run_analysis("resilience_checklist", F, episode=july).data
    for ep in EPISODES:
        ev[f"lingering_{ep[5:10]}"] = [r for r in run_analysis("event_still_out", F, episode=ep).data if r["kind"] == "lingering"]
    ev["still_72"] = [r["component"] for r in run_analysis("event_still_out", F, episode=july, still_out_after=72).data if r["kind"] == "still_out"]
    ev["power_hint_jul"] = {k: v for k, v in run_analysis("event_power", F, episode=july).chart_hint.items() if k in ("detections", "feed_signals", "excluded_signals", "vocabulary", "battery_s")}
    fans_out = [r for r in f.outages(july) if r["in_episode"] and r["system_code"] == "JLA" and " fan " in r["component"]
                and r["component"].split()[-1].isdigit() and int(r["component"].split()[-1]) <= 8]
    ev["fans_1_8"] = dict(Counter(r["recovery_type"] for r in fans_out))
    # Two-path checks
    kp = ev["kpis_07-15"]
    w = q["EV-F-Q01-warning-15jul"]
    checks = [
        ("F-K4 15 July warning hours", round(kp["F-K4"], 2), w[0]["hours"] if w else None),
        ("Fire pump 1 lingering days", round(next(r["days"] for r in ev["lingering_07-15"] if r["component"] == "Fire main, fire pump 1"), 2), q["EV-F-Q02-fire-pump-1"][0]["days"]),
        ("Mains loss, logbook (minute)", hm(ev["power_07-15"]["F-S3-log-loss"]), min(r["first_local"] for r in q["EV-F-Q03-mains-logbook"])[:16]),
        ("Mains loss, measurements (first minute below p1, signal 420)", hm(ev["power_07-15"]["F-S3-meas-loss"]), q["EV-F-Q04-mains-measured"][0]["first_minute_below_p1"]),
        ("R-F10 signals in the pre-cut window", 307, q["EV-F-Q06-precut-window"][0]["signals"]),
        ("F-K4 23 August warning hours", round(ev["kpis_08-23"]["F-K4"], 2), q["EV-F-Q07-warning-23aug"][0]["hours"] if q["EV-F-Q07-warning-23aug"] else None),
        ("F-K1 15 July components (unavailable episodes in the episode span)", kp["F-K1"], q["EV-F-Q05-components-15jul"][0]["components"]),
    ]
    rows = [{"check": n, "function": a, "sql": b_, "equal": str(a) == str(b_) or (isinstance(a, (int, float)) and isinstance(b_, (int, float)) and abs(a - b_) < 0.01)} for n, a, b_ in checks]
    with (VERIFY_DIR / "two_path_checks.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["check", "function", "sql", "equal"])
        writer.writeheader()
        writer.writerows(rows)
    ev["two_path"] = rows
    (VERIFY_DIR / "EV-F-EVIDENCE.json").write_text(json.dumps(ev, indent=2, default=str), encoding="utf-8")
    print(json.dumps(rows, indent=1, default=str))


if __name__ == "__main__":
    main()
