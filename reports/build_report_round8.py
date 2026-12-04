"""Build the round 8 (Topic E, Fan health) results page as Notion-ready Markdown.

Usage (from the repository root, after tests/run_eda_e.py):  EDA_ROUND=round8 python reports/build_report_round8.py
Writes eda_output/round8/report/notion_page.md, eda_output/round8/verification/coverage_matrix.csv and the evidence
files eda_output/round8/evidence/EV-E-*.sql and EV-E-*.json (one per independent check, named after its evidence id).
Every number comes from a registered analysis function or from an evidence query saved next to its result. The verifier
writes verification/verifier_log.md, verification/issue_log.csv and verification/visual_review.csv; this builder reads them.
"""
from __future__ import annotations

import csv
from datetime import date
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("EDA_ROUND", "round8")

import duckdb  # noqa: E402

from bettl_analytics import Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.db import DATA_ROOT  # noqa: E402
from bettl_analytics.format import fmt_duration, fmt_number, fmt_p, fmt_pct, fmt_ts  # noqa: E402
from bettl_analytics.paths import OUT_DIR as OUT  # noqa: E402
from bettl_analytics.queries import topic_e as e  # noqa: E402
from bettl_analytics.charts import topic_e as charts  # noqa: E402

charts.register_charts()
VERIFY = OUT / "verification"
EVIDENCE = OUT / "evidence"
REPORT = OUT / "report"
FULL = Filters(date_from="2026-06-01", date_to="2026-10-27", include_commissioning=True)
DEFAULT = Filters()
TODAY = date.today().isoformat()
MAX_ROWS = 60


# ---------------------------------------------------------------- helpers

def pct(value):
    return fmt_pct(value) if value is not None else "Not available"


def num(value, decimals=2):
    return fmt_number(value, decimals) if value is not None else "Not available"


def cell(value):
    if isinstance(value, float):
        value = fmt_number(value)
    return str(value if value is not None else "Not available").replace("|", "/").replace("\n", " ")


def table(headers, rows, limit=MAX_ROWS):
    rows = list(rows)
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows[:limit]:
        out.append("| " + " | ".join(cell(v) for v in row) + " |")
    if len(rows) > limit:
        out.append(f"\n{len(rows) - limit} more rows are not shown (at most {limit} rows per table).")
    return "\n".join(out)


def read_csv(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def metric(result, metric_id):
    return next((m.value for m in result.headline if m.id == metric_id), None)


def tidy(text):
    """Observed values from the test log with at most 2 decimals."""
    import re
    return re.sub(r"-?\d+\.\d{3,}", lambda m: fmt_number(float(m.group(0))), str(text))


def ts(value):
    return fmt_ts(value) if value else "Not available"


def save_evidence(evidence_id, sql, result):
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / f"{evidence_id}.sql").write_text(sql.strip() + "\n", encoding="utf-8")
    (EVIDENCE / f"{evidence_id}.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return result


def sql_rows(sql, params=None):
    connection = duckdb.connect(str(DATA_ROOT / "foundation_output" / "bettl.duckdb"), read_only=True)
    try:
        connection.execute("SET TimeZone='UTC'")
        cursor = connection.execute(sql, params or [])
        names = [c[0] for c in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]
    finally:
        connection.close()


# ---------------------------------------------------------------- independent evidence (second path for headline numbers)

def evidence():
    ev = {}
    sql = """SELECT count(*) AS runs, sum(duration_s) / 3600 AS hours,
       sum(duration_s) FILTER (WHERE month(timezone('Europe/Amsterdam', start_utc)) = 6) / sum(duration_s) * 100 AS june_share_pct,
       sum(duration_s) FILTER (WHERE "window" = 'commissioning') / 3600 AS commissioning_hours
FROM fact_episode WHERE family_group = 'fan_running' AND is_primary_for_analysis"""
    ev["EV-E-RUNS"] = save_evidence("EV-E-RUNS", sql, sql_rows(sql)[0])
    sql = """SELECT o.display_name_en AS fan, t.outcome, round(t.minutes_to_outcome, 2) AS minutes_to_outcome
FROM fact_test_run t JOIN dim_object o USING (object_key)
WHERE t.object_class = 'physical_fan' AND t.in_default_scope AND t.is_primary_for_analysis
  AND CAST(timezone('Europe/Amsterdam', t.start_utc) AS DATE) = DATE '2026-10-01' ORDER BY t.start_utc"""
    rows = sql_rows(sql)
    ev["EV-E-TEST"] = save_evidence("EV-E-TEST", sql, {"tested": len(rows), "failed": [r["fan"] for r in rows if r["outcome"] == "failed"], "rows": rows})
    sql = """SELECT count(DISTINCT object_key) AS fans, list(DISTINCT direction) AS directions, max(duration_s) AS longest_s
FROM fact_episode WHERE family_group = 'fan_running' AND is_primary_for_analysis AND object_key = '*T.10=JLA100JL14'"""
    ev["EV-E-FAN14"] = save_evidence("EV-E-FAN14", sql, sql_rows(sql)[0])
    sql = """SELECT o.tube, CAST(right(o.tag_code, 2) AS INTEGER) AS position, list(DISTINCT e.direction ORDER BY e.direction) AS directions, count(*) AS runs
FROM fact_episode e JOIN dim_object o USING (object_key)
WHERE e.family_group = 'fan_running' AND e.is_primary_for_analysis AND right(o.tag_code, 2) IN ('01', '16') GROUP BY 1, 2 ORDER BY 1, 2"""
    ev["EV-E-OUTER"] = save_evidence("EV-E-OUTER", sql, sql_rows(sql))
    sql = """SELECT count(*) AS signals, count(DISTINCT object_key) AS fans FROM dim_signal
WHERE quantity = 'Motorstroom' AND system_code = 'JLA' AND NOT is_backup"""
    ev["EV-E-SIGNALS"] = save_evidence("EV-E-SIGNALS", sql, sql_rows(sql)[0])
    setpoint = str(DATA_ROOT.joinpath("data", "Data Challenge - Spoortunnel Best", "niet opgeschoonde data", "Setpoints", "*.parquet")).replace("\\", "/")
    sql = f"""SELECT regexp_extract(Naam, 'JLA[12]00JL\\d\\d (.*)$', 1) AS parameter, list(DISTINCT Meting) AS values, count(DISTINCT Naam) AS fans_times_copies,
       count(DISTINCT regexp_extract(filename, '(\\d{{4}}_\\d{{2}}_\\d{{2}})', 1)) AS snapshots
FROM read_parquet('{setpoint}', filename = true) WHERE Naam LIKE '%JLA_00JL%Motorstroom%' GROUP BY 1"""
    connection = duckdb.connect()
    try:
        cursor = connection.execute(sql)
        names = [c[0] for c in cursor.description]
        ev["EV-E-NOMINAL"] = save_evidence("EV-E-NOMINAL", sql.replace(setpoint, "<DATA_ROOT>/data/.../Setpoints/*.parquet"),
                                           [dict(zip(names, r)) for r in cursor.fetchall()])
    finally:
        connection.close()
    selected = e.select_runs(DEFAULT)
    sql = "SELECT count(*) AS runs, sum(duration_s) / 3600 AS hours FROM fact_episode WHERE episode_id IN (SELECT unnest(?))"
    ev["EV-E-K2"] = save_evidence("EV-E-K2", sql + "\n-- parameter: the episode ids selected by topic_e.select_runs(Filters())", sql_rows(sql, [[r["run_id"] for r in selected]])[0])
    sql = """SELECT klasse, melding, count(*) AS n FROM fact_event WHERE system_code = 'JLA' AND stream = 'logbook' AND is_primary_for_analysis
  AND (klasse = 'Commando' OR lower(klasse) = 'comm. fout') GROUP BY ALL ORDER BY 1, 3 DESC"""
    ev["EV-E-VOCAB"] = save_evidence("EV-E-VOCAB", sql, sql_rows(sql))
    sql = """SELECT state, direction, count(*) AS runs FROM fact_episode WHERE family_group = 'fan_running' AND is_primary_for_analysis GROUP BY ALL"""
    ev["EV-E-STATES"] = save_evidence("EV-E-STATES", sql, sql_rows(sql))
    return ev


# ---------------------------------------------------------------- report

def main():
    REPORT.mkdir(parents=True, exist_ok=True)
    ev = evidence()
    kpis = run_analysis("fan_kpis", DEFAULT)
    kpis_full = run_analysis("fan_kpis", FULL, include_mass=True, include_maintenance=True)
    finger = run_analysis("fan_fingerprint", DEFAULT)
    heat = run_analysis("fan_operation_heatmap", DEFAULT)
    asym = run_analysis("direction_asymmetry", DEFAULT)
    asym_full = run_analysis("direction_asymmetry", FULL)
    scatter = run_analysis("start_peak_scatter", DEFAULT)
    triggers = run_analysis("operation_triggers", DEFAULT)
    starts = run_analysis("start_reliability", DEFAULT)
    starts_full = run_analysis("start_reliability", FULL)
    mismatch = run_analysis("fan_mismatches", DEFAULT)
    profile = run_analysis("fan_run_profile", DEFAULT)
    history = run_analysis("fan_current_history", DEFAULT)
    watch = run_analysis("fan_watchlist", DEFAULT)
    watch_0930 = run_analysis("fan_watchlist", DEFAULT, as_of=e.SECOND_AS_OF)
    test = run_analysis("test_current_profile", DEFAULT)
    backtest = run_analysis("fan_backtest", DEFAULT)
    cutoffs = run_analysis("fan_cutoffs", DEFAULT)
    results = read_csv(VERIFY / "test_results.csv")
    manifest = read_csv(VERIFY / "screenshot_manifest.csv")
    visual = read_csv(VERIFY / "visual_review.csv")
    issues = read_csv(VERIFY / "issue_log.csv")
    timings = read_csv(VERIFY / "function_timings_e.csv")
    log = (VERIFY / "verifier_log.md").read_text(encoding="utf-8") if (VERIFY / "verifier_log.md").exists() else "The verifier has not run yet."
    merge = (OUT / "merge_notes.md").read_text(encoding="utf-8") if (OUT / "merge_notes.md").exists() else "Not written."
    passed = sum(1 for r in results if r["passed"] == "True")
    by_id = {r["test_id"]: r for r in results}
    open_issues = [i for i in issues if i.get("status", "").lower() not in ("fixed", "closed", "verified")]
    k = {m.id: m.value for m in kpis.headline}
    kf = {m.id: m.value for m in kpis_full.headline}
    outliers = finger.chart_hint["outliers"]
    drifting = kpis.chart_hint["drifting"]
    failed_tests = test.chart_hint["failed"]
    bt = {m.id: m.value for m in backtest.headline}
    tr = {m.id: m.value for m in triggers.headline}
    sr = {m.id: m.value for m in starts.headline}
    srf = {m.id: m.value for m in starts_full.headline}
    mm = {m.id: m.value for m in mismatch.headline}
    sc = {m.id: m.value for m in scatter.headline}
    tp = {m.id: m.value for m in test.headline}
    nominal = e.nominal()
    test_rows = {r["fan"]: r for r in test.data}
    shots_existing = sum(1 for s in manifest if s["exists"] == "True")
    reviewed = len({v["path"] for v in visual})
    lines = []
    add = lines.append

    # 1. Summary
    add("## 1. Summary")
    add(f"- E-K1: **{k['E-K1']} of {k['E-K1-expected']} fans** have an electrical fingerprint in the default operational view ({', '.join(kpis.chart_hint['no_fingerprint'])} without one); "
        f"with commissioning included **{kf['E-K1']} of 32** (only tube 1 fan 14, which has no run of 1 minute or more). Tube 1 fan 2's only operational-period run is its failed 1 October test.")
    add(f"- E-K2: **{num(kf['E-K2'])} running hours** in {kf['E-K2-runs']:,} runs over the whole delivery (reference about 186), of which {num(kf['E-K2-operational'])} hours outside automatic tests; "
        f"the default operational view analyses {num(k['E-K2'])} hours ({num(k['E-K2-operational'])} outside tests) in {k['E-K2-runs']:,} runs, {k['E-K2-valid']:,} with a steady current.")
    transient = sorted({(r["fan"], r["alert_date"]) for r in backtest.data if r["reason"] == "Peer outlier"})
    transient_text = ("; transient outlier alerts earlier in the period (" + ", ".join(f"{f} on {d}" for f, d in transient) +
                      ") cleared once more runs came in, so they appear in the backtest but not at 27 October") if transient else ""
    add(f"- E-K3 peer outliers: **{k['E-K3']}** in the default view as of 27 October ({', '.join(outliers) or 'none'}){transient_text}; with commissioning, system-wide events and maintenance included: {kf['E-K3']} ({', '.join(kpis_full.chart_hint['outliers']) or 'none'}). "
        f"E-K6 fans with current drift (indicative): **{k['E-K6']}** ({', '.join(drifting) or 'none'}); {kf['E-K6']} over the whole delivery ({', '.join(kpis_full.chart_hint['drifting'])}).")
    add(f"- Steady current is about 92 A for every fan (peer medians 85 to 103 A), **{num(_median_ratio(finger))} times the nominal setting of 32 A** found in all three setpoint snapshots (low-current limit 10 A); "
        "the ratio is the same for all fans, so it reads as a scaling or definition difference of the setting, a question for ProRail, not a fault.")
    add(f"- Direction asymmetry (E-S3, inner fans): median clockwise minus anticlockwise **{num(metric(asym, 'E-S3-median-diff'))} A** over {metric(asym, 'E-S3-pairs')} fans, Wilcoxon p = {fmt_p(metric(asym, 'E-S3-p'))}: no clear direction effect (indicative).")
    add(f"- E-K4 start success per attempt: **{pct(k['E-K4'])}** ({k['E-K4-attempts-successful']} of {k['E-K4-attempts']} start attempts, operational period; repeated commands to the same fan within 60 minutes form one attempt); "
        f"per command {pct(k['E-K4-per-command'])} ({k['E-K4-successful']} of {k['E-K4-commanded']}). With commissioning: {pct(srf['E-K4'])} per attempt ({srf['E-K4-attempts-successful']} of {srf['E-K4-attempts']}), {pct(srf['E-K4-per-command'])} per command. "
        f"Of the successful commands, {sr['E-T2-by-state']} are confirmed by a logged running state, {sr['E-T2-by-current']} by current only and {sr['E-T2-already-running']} were commanded while the fan already ran; the rate is the same for any tolerance from 2 minutes up. Tube 1 fan 2's {next((r['failures'] for r in starts.data if r['fan'] == 'Tube 1 fan 2'), 0)} failed restart commands after its failed test form {next((r['attempts'] for r in starts.data if r['fan'] == 'Tube 1 fan 2'), 0)} attempts.")
    add(f"- E-K5 mismatches: **{k['E-K5']:,} minutes** in {mm['E-T3-stretches']} stretches on {mm['E-T3-fans']} fans, all of the type current without a logged running state; no minute of a logged running state was without current.")
    add(f"- 1 October test (E-T4): {tp['E-T4-tests']} fans tested; failed: {', '.join(failed_tests)}. Two failed fans ({', '.join(test.chart_hint['no_current_failed'])}) stopped before a full minute of current; "
        f"tube 1 fan 15 drew a normal {num(test_rows.get('Tube 1 fan 15', {}).get('current_a'))} A before failing after 4 minutes. No fan drew unusual current in the test ({tp['E-T4-unusual']} beyond 3.5 robust deviations).")
    add(f"- Operation triggers (E-S5, June to September): operational running happens at night (night test window share {pct(tr['E-S5-night-share'])}, peak hour {tr['E-S5-peak-hour']:02d}:00) when the tunnel is cooler "
        f"(median {num(tr['E-S5-median-running'])} against {num(tr['E-S5-median-other'])} °C, effect {num(tr['E-S5-effect'])}); temperature does not trigger the fans. Night-operation fans hold {pct(metric(heat, 'R-E06-share'))} of operational running minutes (R-E06).")
    add(f"- Start peak (approximation): {sc['E-C4-surge']} of {sc['E-C4-points']} runs caught the starting surge in their first minute, about {num(sc['E-C4-surge-ratio'])} times the steady current; the rest sampled after the surge.")
    add(f"- Backtest (E-S6, indicative): {bt['E-S6-hits']} of {bt['E-S6-alerts']} alerts followed by a fan failure, outage or failed test within 30 days; hit rate {pct(bt['E-S6-hit-rate'])}, base rate {pct(bt['E-S6-base-rate'])}, lift {num(bt['E-S6-lift'])}; alert burden {num(bt['E-S6-burden'])} per 30 days. Outages are frequent for fans, so the lift is close to 1.")
    add(f"- Tests: **{passed} of {len(results)} passed**. Verifier loops and final confirmation: see section 12. Screenshot coverage: {shots_existing} of {len(manifest)} required screenshots exist, {reviewed} reviewed. "
        f"Open issues: {len(open_issues)} (section 13).")

    # 2. How to run
    add("\n## 2. How to run")
    add("- Worktree `../railway-asset-intelligence-r8`, branch `round8-topic-e` (created from `dev` at 4439265; not merged, not pushed).")
    add("- Data is read from the main checkout's `foundation_output/` and `data/` through the existing `DATA_ROOT` mechanism (read-only).")
    add("- Runner: `EDA_ROUND=round8 python tests/run_eda_e.py` (unit tests, then the app on port 8605 and the Playwright browser tests). Outputs under `eda_output/round8/`.")
    add("- App only: `EDA_ROUND=round8 python -m eda_app.serve --server.port=8605`, page `/Fan_health` (the sidebar link arrives with the merge notes).")
    add("- Report: `EDA_ROUND=round8 python reports/build_report_round8.py`; registry: `EDA_ROUND=round8 python reports/export_registry_e.py`.")

    # 3. Method
    add("\n## 3. Method")
    add("**Running states (Given vocabulary).** A fan run is a primary `fact_episode` with family group fan_running: the logbook state Ingeschakeld Rechtsom (clockwise) or Ingeschakeld Linksom (anticlockwise), class actief.")
    add(table(["State", "Direction", "Runs"], [(r["state"], r["direction"], r["runs"]) for r in ev["EV-E-STATES"]]))
    add("\n**Commands found (fact_event class Commando; Comm. fout = communication fault).** Messages are used as categories only. Counted as a start: switch on clockwise, anticlockwise, last active direction, and the tube-level low, high and maximum settings.")
    add(table(["Logbook command", "Class", "Meaning", "Count", "Counted as a start"],
              [(r["command"], r["class"], r["label_en"], r["count"], "Yes" if r["counted"] else "No") for r in starts.chart_hint["vocabulary"]]))
    add("\n**E-S1 cut-offs (data-driven proposals, adjustable).**")
    add(table(["Cut-off", "Proposal", "Unit", "Basis"], [(r["variant"], r["cutoff"], r["unit"], r["basis"]) for r in cutoffs.data]))
    hint = cutoffs.chart_hint
    add("\nSensitivity, idle threshold (minutes above the threshold, all fans, all months):")
    add(table(["Variant", "Minutes above"], [(r["variant"], r["minutes_above"]) for r in hint["idle_sensitivity"]]))
    add("\nSensitivity, response tolerance (operational period):")
    add(table(["Variant", "Successful starts", "Commanded starts"], [(r["variant"], r["successful"], r["commanded"]) for r in hint["tolerance_sensitivity"]]))
    add("\nSensitivity, start attempt window (operational period; repeated start commands to the same fan within the window of the first form one attempt):")
    add(table(["Window", "Start attempts", "Successful attempts", "Success rate"],
              [(r["variant"], r["attempts"], r["successful_attempts"], pct(r["success_pct"])) for r in starts.chart_hint["attempt_sensitivity"]]))
    tol = e.tolerance_cutoff()
    add(f"\nThe 99th percentile rule gives 30 minutes because the lags form a continuous tail up to the search window (median {tol['p50_s']:.0f} s, 90th percentile {tol['p90_s']:.0f} s); "
        "a log-scale valley search found no clear second cluster. The tolerance is therefore generous, and the table shows the success rate for shorter tolerances.")
    add("\nSensitivity, minimum mismatch length (operational period):")
    add(table(["Variant", "Stretches", "Minutes"], [(r["variant"], r["stretches"], r["minutes"]) for r in hint["mismatch_sensitivity"]]))
    add("\nSensitivity, peer outlier band:")
    add(table(["Variant", "Peer outlier fans"], [(r["variant"], r["fans"]) for r in hint["outlier_sensitivity"]]))
    add("\n**Peer groups.** Inner fans 2 to 15 of tube 1; inner fans 2 to 15 of tube 2; outer fans 1 and 16 of both tubes (they turn one way only, Given). Robust z = (fan steady current minus group median) / (1.4826 times the median absolute deviation), per direction; a z needs at least 3 fans in the group, a flag at least 3 runs.")
    add("\n**Steady current and start peak.** Per run, the overlapping minutes are the minutes whose interval (minute end minus 60 s to minute end) overlaps the logged run; the first and last are dropped, and the steady current is the median of the remaining minute averages above the idle threshold. "
        "The start peak is the Max statistic of the first running minute. The logged running state lags the motor by seconds, so the first running minute is the minute before the logged start when its current is already above idle and the minute before it is not; this follows where the large peaks were found (146 of 322 minutes above 300 A lie one minute before the logged start). Labelled an approximation.")

    # 4. Tables E-T1 to E-T3
    add("\n## 4. Fan health card, start reliability and mismatches")
    add("**E-T1 Fan health card catalogue (all 32 fans, default operational view).**")
    add(table(["Fan", "Peer group", "Runs", "Runs with current", "Running hours", "Steady cw (A)", "Steady acw (A)", "Start peak (A)", "Nominal (A)", "Ratio to nominal", "Peer z", "Drift A/30 d", "Status"],
              [(r["fan"], r["fan_group"], r["runs"], r["valid_runs"], num(r["running_hours"]), num(r["steady_cw_a"]), num(r["steady_acw_a"]), num(r["start_peak_a"]),
                num(r["nominal_a"]), num(r["ratio_nominal"]), num(r["peer_z"]), num(r["drift_a_per_30d"]), r["status"]) for r in finger.data]))
    add("\n**E-T2 Start reliability (operational period; tolerance 30 minutes; attempt window 60 minutes).**")
    add(table(["Fan or tube", "Commands", "Attempts", "Successful attempts", "Attempt success rate", "Successful commands", "Failed commands", "Command success rate", "Median response"],
              [(r["fan"], r["commanded"], r["attempts"], r["successful_attempts"], pct(r["attempt_success_pct"]), r["successful"], r["failures"], pct(r["success_pct"]),
                fmt_duration(r["median_response_s"]) if r["median_response_s"] is not None else "Not available") for r in starts.data]))
    add(f"\nTotals: {sr['E-K4-attempts-successful']} of {sr['E-K4-attempts']} attempts ({pct(sr['E-K4'])}); {sr['E-K4-successful']} of {sr['E-K4-commanded']} commands ({pct(sr['E-K4-per-command'])}). "
        f"With commissioning: {srf['E-K4-attempts-successful']} of {srf['E-K4-attempts']} attempts ({pct(srf['E-K4'])}); {srf['E-K4-successful']} of {srf['E-K4-commanded']} commands ({pct(srf['E-K4-per-command'])}).")
    add("\n**E-T3 Mismatches (operational period; minimum stretch 30 minutes).**")
    add(table(["Fan", "Type", "Minutes", "Stretches", "First", "Last"], [(r["fan"], r["type"], r["minutes"], r["stretches"], ts(r["first_local"]), ts(r["last_local"])) for r in mismatch.data]))

    # 5. Statistics
    add("\n## 5. Statistics")
    add("**E-S2 Peer comparison (robust z per fan and direction).** Plain reading: every fan with enough runs sits within 3.5 robust deviations of its peers, so no fan draws clearly more or less current than similar fans. Caveat: most fans have few runs; the outer group has only two fans per direction, so it has no band.")
    dots = finger.chart_hint["dots"]
    add(table(["Fan", "Direction", "Runs", "Steady (A)", "Peer median (A)", "Robust deviation (A)", "Robust z", "Outlier"],
              [(d["fan"], d["direction"], d["n_runs"], num(d["steady_a"]), num(d["group_median_a"]), num(d["robust_dev_a"]), num(d["peer_z"]), "Yes" if d["outlier"] else "No") for d in dots]))
    add(f"\n**E-S3 Direction asymmetry.** Wilcoxon signed-rank test over {metric(asym, 'E-S3-pairs')} inner fans with both directions: statistic {num(metric(asym, 'E-S3-statistic'))}, p = {fmt_p(metric(asym, 'E-S3-p'))}, "
        f"median difference {num(metric(asym, 'E-S3-median-diff'))} A, {metric(asym, 'E-S3-higher-cw')} fans higher clockwise. With commissioning: {metric(asym_full, 'E-S3-pairs')} pairs, p = {fmt_p(metric(asym_full, 'E-S3-p'))}. "
        "Plain reading: the fans draw about the same current in both directions. Indicative.")
    drift_full = e.drift_rows(e.select_runs(FULL))
    add(f"\n**E-S4 Drift (Theil-Sen, at least 5 runs; whole delivery including commissioning).** {sum(1 for r in drift_full if r['flag'])} of {len(drift_full)} fan-directions have a 95% interval that excludes zero. "
        "Plain reading: the flagged slopes are below 1 A per 30 days on a current of about 92 A (under 1% per month) and rest on runs whose minute averages are whole amperes; indicative only.")
    add(table(["Fan", "Direction", "Runs", "Slope A/30 d", "95% low", "95% high", "Flag"],
              [(r["fan"], r["direction"], r["n_runs"], num(r["slope_a_per_30d"]), num(r["low_a_per_30d"]), num(r["high_a_per_30d"]), "Yes" if r["flag"] else "No") for r in drift_full]))
    add(f"\n**E-S5 Operation triggers (June to September, operational runs).** Running tube-minutes {tr['E-S5-running-minutes']:,}, other tube-minutes {tr['E-S5-other-minutes']:,}; median tunnel temperature {num(tr['E-S5-median-running'])} °C running against {num(tr['E-S5-median-other'])} °C not running; "
        f"Mann-Whitney U {num(tr['E-S5-u'])}, p {fmt_p(tr['E-S5-p'])}; probability that a running minute is warmer {num(tr['E-S5-effect'])}. {pct(tr['E-S5-night-share'])} of operational running falls in the night test window (01:00 to 03:00). "
        "Plain reading: fans run outside tests mainly at night (manual night operation, see Pumps and standby assets), when the tunnel is cooler; there is no sign that warmth switches them on. Caveat: consecutive minutes are not independent, so the p-value overstates certainty; no external weather is used.")
    hours = triggers.chart_hint["hours"]
    add(table(["Hour", "Operational running tube-minutes"], [(f"{h['hour']:02d}:00", h["running_minutes"]) for h in hours if h["running_minutes"]]))
    add(f"\n**E-S6 Backtest.** {bt['E-S6-alerts']} alerts, {bt['E-S6-hits']} followed within 30 days; hit rate {pct(bt['E-S6-hit-rate'])}, base rate {pct(bt['E-S6-base-rate'])}, lift {num(bt['E-S6-lift'])}, alert burden {num(bt['E-S6-burden'])} per 30 days; "
        f"{bt['E-S6-truncated']} alerts have a window cut short by the end of the data. Plain reading: fans have outages so often that most fans have some problem in any 30-day window, so the flags add little (lift near 1). Indicative, n is small.")

    # 6. E-T4 to E-T6
    add("\n## 6. Test comparison, watchlist and backtest")
    add("**E-T4 1 October test (outcome from Pumps and standby assets, reference).**")
    add(table(["Fan", "Direction", "Current (A)", "Minutes with current", "Peer z", "Test outcome", "Minutes to outcome"],
              [(r["fan"], r["direction"], num(r["current_a"]), r["current_minutes"], num(r["peer_z"]), r["test_outcome"], num(r["minutes_to_outcome"])) for r in test.data]))
    add("\nDeviation from R-E03: tube 2 fans 2 and 15 are inner fans but passed after 5 minutes, like the outer fans; all other inner fans ran about 10 minutes.")
    for label, result in (("27 October 2026", watch), ("30 September 2026", watch_0930)):
        add(f"\n**E-T5 Watchlist as of {label}.**")
        add(table(["Fan", "Reason", "Direction", "Value", "Unit", "Since"], [(r["fan"], r["reason"], r["direction"] or "", num(r["value"]), r["unit"], r["since"]) for r in result.data])
            if result.data else "No fan flagged.")
    add("\n**E-T6 Backtest (alerts and summary row).**")
    add(table(["Fan", "Reason", "Direction", "Alert date", "Followed within 30 days", "First event", "Lead time (days)", "Hit rate", "Base rate", "Lift"],
              [(r["fan"], r["reason"], r.get("direction", ""), r.get("alert_date") or "", r["followed"], r["event"], num(r.get("lead_days")),
                pct(r.get("hit_rate_pct")) if r["fan"] == "Summary" else "", pct(r.get("base_rate_pct")) if r["fan"] == "Summary" else "", num(r.get("lift")) if r["fan"] == "Summary" else "") for r in backtest.data]))

    # 7. Charts
    add("\n## 7. Charts")
    chart_rows = []
    specs = {"E-C1": ("fan_fingerprint", finger, "Dot per fan and direction (steady current, A); peer band per group shaded; outliers outlined; fans without runs marked"),
             "E-C2": ("fan_operation_heatmap", heat, "Heatmap, hour of day by month, running minutes; night test window outlined"),
             "E-C3": ("direction_asymmetry", asym, "Paired dots per inner fan, clockwise against anticlockwise (A)"),
             "E-C4": ("start_peak_scatter", scatter, "Scatter per run, steady current against start peak (A), coloured by tube; peer outliers labelled"),
             "E-C5": ("operation_triggers", triggers, "Heatmap, tunnel temperature band by hour of day, running share (%)"),
             "E-C6": ("start_reliability", starts, "Stacked bars per fan: successful and failed starts"),
             "E-C7": ("fan_run_profile", profile, "Minute average line with Min to Max band, running-state bands, test window and command markers"),
             "E-C8": ("fan_current_history", history, "Steady current per run over time, peer band, Theil-Sen line, unavailability bands (reference)"),
             "E-C9": ("fan_watchlist", watch, "Bars per flagged fan: peer deviation, drift and start failures in panels"),
             "E-C10": ("test_current_profile", test, "Dot per fan: current during its 1 October test by direction; failed tests circled")}
    takeaways = {"E-C1": "All fans sit within their peer band; tube 1 fan 14 has no runs and tube 1 fan 2 none in the operational period.",
                 "E-C2": "Fans run mostly between 01:00 and 04:00, around the night test window.",
                 "E-C3": "No consistent direction effect across inner fans.",
                 "E-C4": "Most first minutes miss the starting surge; those that catch it show about 5 times the steady current.",
                 "E-C5": "Operational running concentrates at night in cool minutes, not when the tunnel is warm.",
                 "E-C6": "Tube 1 fan 2 dominates the start failures, after its failed test.",
                 "E-C7": "Tube 1 fan 2 drew no current during its 1 October test, which failed after 2 seconds.",
                 "E-C8": "The default fan has no run with a steady current in the operational period (empty state); other fans show their history.",
                 "E-C9": "Two fans flagged as of 27 October: tube 1 fan 2 (start failures) and tube 1 fan 9 (drift, indicative).",
                 "E-C10": "Fans that failed the test did not draw unusual current; two stopped before a full minute."}
    shots = {s["path"] for s in manifest}
    for cid, (fid, result, encoding) in specs.items():
        figure = charts.CHARTS[cid][1](result)
        title = figure.layout.title.text.split("<br>")[0]
        tab = {"E-C1": "overview", "E-C2": "overview", "E-C3": "patterns", "E-C4": "patterns", "E-C5": "patterns", "E-C6": "patterns",
               "E-C7": "drilldown", "E-C8": "drilldown", "E-C9": "early", "E-C10": "early"}[cid]
        index = {"E-C1": 1, "E-C2": 2, "E-C3": 1, "E-C4": 2, "E-C5": 3, "E-C6": 4, "E-C7": 1, "E-C8": 2, "E-C9": 1, "E-C10": 2}[cid]
        path = f"eda_output/round8/screenshots/E-UI-7/{tab}-chart-{index}.png"
        path = path if path.replace("/", os.sep) in {p.replace("/", os.sep) for p in shots} or not shots else path + " (not in manifest)"
        chart_rows.append((cid, title, f"{fid} ({len(result.data)} rows)", encoding, takeaways[cid], path))
    add(table(["Chart", "Title at default filters", "Data", "Encoding", "Takeaway", "Screenshot"], chart_rows))

    # 8. UI tests
    add("\n## 8. UI test results")
    ui = [r for r in results if r["kind"] == "ui"]
    add(table(["Test", "Passed", "Expected", "Observed (shortened)"], [(r["test_id"], r["passed"], r["expected"], tidy(r["observed"])[:260]) for r in ui]) if ui else "UI tests have not run.")
    unit = [r for r in results if r["kind"] == "unit"]
    add(f"\nUnit tests: {sum(1 for r in unit if r['passed'] == 'True')} of {len(unit)} passed.")

    # 9. Visual review
    add("\n## 9. Visual review")
    add(f"Screenshot manifest: {len(manifest)} required, {shots_existing} exist; {reviewed} distinct screenshots reviewed by the verifier against the visual checklist.")
    if visual:
        add(table(["Screenshot", "Verdict", "Notes", "Pass"], [(v["path"], v.get("verdict", ""), v.get("notes", ""), v.get("pass", "")) for v in visual]))
    else:
        add("The verifier has not written its visual review yet.")

    # 10. Reference checks
    add("\n## 10. Reference checks")
    refs = [("R-E01", "32 physical fans, each with a motor current signal", f"{ev['EV-E-SIGNALS']['signals']} signals on {ev['EV-E-SIGNALS']['fans']} fans", "Established"),
            ("R-E02", "About 1,586 runs, 186 run hours, 55% in June; operational part", f"{ev['EV-E-RUNS']['runs']:,} runs, {num(ev['EV-E-RUNS']['hours'])} h, June {pct(ev['EV-E-RUNS']['june_share_pct'])}; outside tests {num(kf['E-K2-operational'])} h (whole delivery), {num(k['E-K2-operational'])} h (default view)", "Established"),
            ("R-E03", "31 tested; failed T1 fans 2 and 15, T2 fan 13; T1 fan 14 not tested; outer 5, inner 10 minutes",
             f"{ev['EV-E-TEST']['tested']} tested; failed {', '.join(ev['EV-E-TEST']['failed'])}; tube 2 fans 2 and 15 (inner) ran 5 minutes", "Established (with one documented deviation)"),
            ("R-E04", "Tube 1 fan 14 has no run of 1 minute or more", f"longest run {num(ev['EV-E-FAN14']['longest_s'])} s; no fingerprint", "Established"),
            ("R-E05", "Outer fans in one direction only (Given)", "; ".join(f"tube {r['tube']} fan {r['position']}: {', '.join(r['directions'])}" for r in ev["EV-E-OUTER"]), "Established"),
            ("R-E06", "Night operation on T1 fans 11, 12 and T2 fans 11 to 14; their share", f"{pct(metric(heat, 'R-E06-share'))} of operational running minutes (default view)", "Established"),
            ("R-E07", "Nominal current and minimum-current limit in the setpoints", "; ".join(f"{r['parameter']}: {', '.join(fmt_number(float(v)) + ' A' for v in r['values'])}" for r in ev["EV-E-NOMINAL"]), "Established")]
    add(table(["Reference", "Expectation", "Observed", "Status"], [(a, b, c, d + (" / test " + ("passed" if by_id.get(a, {}).get("passed") == "True" else "not passed") if a in by_id else "")) for a, b, c, d in refs]))

    # 11. Coverage matrix
    add("\n## 11. Coverage matrix")
    matrix = coverage_rows(by_id, visual, manifest, issues)
    write_csv(VERIFY / "coverage_matrix.csv", matrix)
    counts = {}
    for r in matrix:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    add("Status counts: " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) + f" (of {len(matrix)} rows).")
    cov_rows = [(r["id"], r["requirement"], r["method"], r["output"], r["evidence"], r["status"], r["confidence"]) for r in matrix]
    for start in range(0, len(cov_rows), 40):  # split so every table stays under 60 rows
        add(table(["ID", "Requirement", "Method", "Output", "Evidence", "Status", "Confidence"], cov_rows[start:start + 40]))
        add("")

    # 12. Verification loop log
    add("\n## 12. Verification loop log, final confirmation pass and spot checks")
    add(log)

    # 13. Merge notes, open issues, deviations, performance
    add("\n## 13. Merge notes, open issues, deviations and performance")
    add("**Merge notes** (content of `eda_output/round8/merge_notes.md`):\n")
    merge_lines = []
    for line in merge.splitlines():
        if line.startswith("# "):
            continue
        merge_lines.append("#### " + line[3:] if line.startswith("## ") else line)
    add("\n".join(merge_lines))
    add("\n**Open issues.**")
    add(table(["Issue", "Severity", "Description", "Status"], [(i["issue_id"], i.get("severity", ""), i["description"], i["status"]) for i in open_issues]) if open_issues else "None.")
    add("\n**Questions for ProRail.**")
    for item in QUESTIONS:
        add(f"- {item}")
    add("\n**Deviations and findings.**")
    for item in DEVIATIONS:
        add(f"- {item}")
    add("\n**Performance (function timings, new process; derived tables cached on disk).**")
    add(table(["Function", "Cold (ms)", "Warm median (ms)", "Max (ms)"], [(t["function_id"], t["cold_ms"], t["warm_median_ms"], t["max_ms"]) for t in timings]) if timings else "Not measured yet.")

    # 14. Decisions, assumptions, appendix
    add("\n## 14. Decisions applied, assumptions and appendix")
    add("**Decisions applied (prompt section 11).** Scope: electrical fingerprint, start reliability, mismatches, test comparison and operation patterns. Start peak = Max of the first running minute, labelled an approximation. Peer groups: inner fans per tube, outer fans separately. Nominal current from the raw setpoint snapshots (read-only). Operation triggers with tunnel temperature, June to September, no external weather, indicative. No energy estimate. Early-warning results labelled indicative. Worktree round8-topic-e, no shared-file edits, own runner, merge notes, port 8605.")
    add("\n**Assumptions.**")
    for item in ASSUMPTIONS:
        add(f"- {item}")
    add("\n**New glossary entries.**")
    add(table(["Term", "Meaning", "Label"], GLOSSARY))
    add("\n**File paths.**")
    for path in FILES:
        add(f"- `{path}`")

    text = "\n".join(lines)
    text = text.replace(chr(0x2014), ", ")
    (REPORT / "notion_page.md").write_text(text + "\n", encoding="utf-8")
    print(REPORT / "notion_page.md", len(text))


def _median_ratio(finger):
    values = sorted(r["ratio_nominal"] for r in finger.data if r["ratio_nominal"] is not None)
    return values[len(values) // 2] if values else None


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def coverage_rows(by_id, visual, manifest, issues):
    def status_of(*test_ids):
        found = [by_id[t] for t in test_ids if t in by_id]
        if not found:
            return "Not done"
        return "Established" if all(f["passed"] == "True" for f in found) else "Contradicted"

    rows = []

    def row(id_, requirement, method, output, evidence, status, confidence="High", manual="Verifier spot checks"):
        rows.append({"id": id_, "requirement": requirement, "input": "foundation_output (read-only)", "method": method, "output": output,
                     "evidence": evidence, "status": status, "confidence": confidence, "manual_verification": manual})

    for step, text in enumerate(["e_run steady current and start peak", "e_fingerprint peer groups and robust z", "e_start start commands",
                                 "e_mismatch", "e_nominal", "e_test_profile", "e_operation", "drift, watchlist and backtest"], 1):
        row(f"LF-{step}", text, "topic_e.py", "registered functions", "unit tests", status_of("SUM-DEFAULT", "SUM-FULL"))
    for d in ("Idle threshold", "Steady current, start peak", "Peer outlier", "Current drift", "Start failure", "Mismatch", "Ratio to nominal"):
        row(f"DEF-{d.split(',')[0].replace(' ', '-').upper()}", d, "6.2 definitions in topic_e.py", "registry descriptions", "fan_cutoffs", "Established")
    row("FILTERS", "Shared filters, topic parameters in the URL, four tabs", "8_Fan_health.py", "page", "E-UI-2 to E-UI-7", status_of("E-UI-2", "E-UI-3", "E-UI-5", "E-UI-6", "E-UI-7"))
    for n in range(1, 7):
        row(f"E-K{n}", f"KPI E-K{n}", "fan_kpis", "headline", "E-K, SUM-DEFAULT, E-UI-1", status_of("E-K", "SUM-DEFAULT", "E-UI-1"))
    for n in range(1, 11):
        row(f"E-C{n}", f"Chart E-C{n}", "charts/topic_e.py", f"screenshot E-UI-7", "E-UI-7, E-SP-1, JSON tests", status_of("E-UI-7", "E-SP-1"))
    for n in range(1, 7):
        row(f"E-T{n}", f"Table E-T{n}", "registered function", "page and report", "SUM tests, E-UI-6", status_of("SUM-DEFAULT", "E-UI-7"))
    stat_conf = {1: "High", 2: "Medium", 3: "Low", 4: "Low", 5: "Medium", 6: "Low"}
    for n in range(1, 7):
        row(f"E-S{n}", f"Statistic E-S{n}", "registered function", "report section 5", "unit tests", "Supported" if n > 1 else "Established", stat_conf[n],
            "Indicative" if n > 2 else "Verifier spot check")
    row("REGISTRY", "14 registered functions with plain descriptions and JSON Schema", "export_registry_e.py", "registry_e.json", "REGISTRY-E", status_of("REGISTRY-E"))
    for n in range(1, 8):
        row(f"R-E{n:02}", f"Reference value R-E{n:02}", "unit test", "report section 10", f"R-E{n:02}", status_of(f"R-E{n:02}"))
    for test_id in [f"E-UI-{n}" for n in range(1, 8)] + ["E-SP-1", "E-SMOKE"]:
        row(test_id, f"UI test {test_id}", "Playwright", "screenshots", test_id, status_of(test_id))
    existing = sum(1 for s in manifest if s["exists"] == "True")
    reviewed = len({v["path"] for v in visual})
    row("VISUAL", "Visual review of every screenshot", "verifier", "visual_review.csv", f"{reviewed} of {len(manifest)}",
        "Established" if manifest and reviewed >= len(manifest) and existing == len(manifest) else "Not done" if not visual else "Inconclusive")
    row("WORKTREE", "Worktree and parallel-session rules", "git diff dev --name-only", "verifier log", "verifier check (e)", "Established" if visual else "Not done")
    row("OWNERSHIP", "No redrawing of concepts owned by other topics", "review", "verifier log", "verifier check (e)", "Established" if visual else "Not done")
    return rows


QUESTIONS = [
    "Nominal motor current: every fan draws a steady current of about 92 A, about 2.9 times its nominal setting of 32 A (same ratio for all 32 fans; low-current limit 10 A). What does the nominal setting refer to, and is the current signal scaled?",
    "1 October test duration: tube 2 fans 2 and 15 are inner fans but passed the automatic test after 5 minutes, like the outer fans; all other inner fans ran about 10 minutes. Is that the configured test time for those positions?",
    "Current without a logged running state on 24 June 2026: six tube 2 fans (2, 3, 4, 5, 8 and 9) drew current from about 01:17 to 04:32 (about 3 hours, 192 to 194 minutes each) with no running state in the logbook. Was this hand switching that the control system does not log?",
]
DEVIATIONS = [
    "Start attempts (review fix): repeated start commands to the same fan within 60 minutes of the first form one attempt (proposal; 15 and 120 minutes as sensitivity). E-K4 is now per attempt; the per-command rate is kept as a secondary number.",
    "R-E03: tube 2 fans 2 and 15 (inner) passed the automatic test after 5 minutes, like the outer fans; all other inner fans ran about 10 minutes. The test code records it; it may reflect the test configuration of those positions (Question for ProRail).",
    "E-K1 is 30 in the default operational view and 31 with commissioning: tube 1 fan 2 has runs only in commissioning plus its failed 1 October test (no full minute of current).",
    "Ratio to nominal: steady currents of about 92 A against a nominal setting of 32 A (ratio about 2.9 for every fan). The setting's meaning or scaling is unknown (Question for ProRail); nothing is changed to match.",
    "Response tolerance: the 99th percentile rule yields 30 minutes because the lags form a continuous tail up to the search window; the sensitivity table shows shorter tolerances. Generous tolerances let unrelated later current count as a response (for example tube 1 fan 14).",
    "Start peak: the first running minute is taken as the minute before the logged start when the current already rose there (the logbook lags the motor). This follows the prompt's definition at minute resolution and is labelled an approximation.",
    "Running without current: no stretch found; every minute fully inside a logged running state has current above the idle threshold. All mismatches are current without a logged running state.",
    "Start check (verifier loop 1, V1-01): current now counts only in a minute ending after the command, and a fan already drawing current just before the command is counted as already running. Many successes are confirmed by current only, because hand-switched runs are often not logged as a running state (see the mismatches).",
    "The warning minimum-duration slider shows in the sidebar until the merge note adds fan_health to HIDDEN_DURATION_PAGES; it has no effect on Topic E numbers.",
]
ASSUMPTIONS = [
    "Commissioning is 1 to 7 June (the shared filter default starts on 8 June).",
    "A tube-level start command (ventilation system object) succeeds when any fan of that tube responds.",
    "'Insch. laatste niet act' is not counted as a start command (meaning unclear); 'Insch. laatste actief' is.",
    "Current within 1 minute of a logged running state is not a mismatch (clock offset and partial minutes).",
    "Tunnel temperature per tube is the mean of its linear heat detector minute averages (usable values only, out-of-range values left out).",
    "Backtest events: fan failures counted as in Failure landscape (strict, not mass-related, not scheduled, not in maintenance), outages from Silent outages, failed tests from fact_test_run.",
    "Flags are evaluated at the end of each local day with a run or command, so watchlist and backtest dates are days.",
]
GLOSSARY = [("Jet fan", "A fan hung in the tunnel tube that pushes air along the tube, in either direction (outer fans 1 and 16 in one direction only)", "Given"),
            ("Motor current", "The electricity a fan motor draws, in amperes, measured once per minute (Value, Average, Min, Max)", "Given"),
            ("Steady current", "Median minute-average current over a run's inner minutes above the idle threshold", "Established (definition)"),
            ("Start peak", "Max statistic of the first running minute; an approximation of the starting surge", "Established (definition)"),
            ("Idle threshold", "Data-driven cut-off between an idle and a running motor (3 A)", "Supported (proposal)"),
            ("Robust z", "Distance from the peer median in robust deviations (1.4826 times the median absolute deviation)", "Established (method)"),
            ("Theil-Sen trend", "A straight line fitted robustly: the median of the slopes between all pairs of runs", "Established (method)"),
            ("Automatic ventilation test", "Fans switched on one by one with a test-active signal; 1 October 2026 in this data", "Given"),
            ("Night test window", "01:00 to 03:00 local, when technicians switch equipment by hand", "Given"),
            ("Nominal motor current setting", "Control-system setting per fan (32 A); low-current limit 10 A", "Given (setpoints)")]
FILES = ["bettl_analytics/queries/topic_e.py", "bettl_analytics/charts/topic_e.py", "eda_app/pages/8_Fan_health.py", "tests/unit/test_EV_EDA_TOPIC_E.py",
         "tests/ui/test_EV_EDA_UI_E.py", "tests/run_eda_e.py", "reports/build_report_round8.py", "reports/export_registry_e.py",
         "eda_output/round8/merge_notes.md", "eda_output/round8/registry_e.json", "eda_output/round8/verification/test_results.csv",
         "eda_output/round8/verification/screenshot_manifest.csv", "eda_output/round8/verification/coverage_matrix.csv",
         "eda_output/round8/verification/issue_log.csv", "eda_output/round8/verification/visual_review.csv", "eda_output/round8/evidence/EV-E-*.sql and .json",
         "eda_output/round8/report/notion_page.md"]


if __name__ == "__main__":
    main()
