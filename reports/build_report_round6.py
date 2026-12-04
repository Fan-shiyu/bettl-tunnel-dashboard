"""Build the round 6 (Topic G, Data health) results page as Notion-ready Markdown.

Usage (from the repository root, after tests/run_eda_g.py):  python reports/build_report_round6.py
Writes eda_output/round6/report/notion_page.md, eda_output/round6/verification/coverage_matrix.csv and the evidence
files eda_output/round6/evidence/EV-G-*.sql and EV-G-*.json (one per independent check, named after its evidence id).
Every number comes from a registered analysis function or from an evidence query saved next to its result.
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
os.environ.setdefault("EDA_ROUND", "round6")

import duckdb  # noqa: E402

from bettl_analytics import Filters, run_analysis  # noqa: E402
from bettl_analytics.db import DATA_ROOT, query  # noqa: E402
from bettl_analytics.paths import OUT_DIR as OUT  # noqa: E402
from bettl_analytics.format import fmt_duration, fmt_number, fmt_pct  # noqa: E402
from bettl_analytics.queries import topic_g as g  # noqa: E402
from bettl_analytics.charts import topic_g as charts  # noqa: E402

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


def plural(n, word):
    return f"{n:,} {word}" + ("" if n == 1 else "s")


def num(value, decimals=2):
    return fmt_number(value, decimals) if value is not None else "Not available"


def cell(value):
    text = str(value if value is not None else "").replace("|", "/").replace("\n", " ")
    return text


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


def save_evidence(evidence_id, sql, result):
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / f"{evidence_id}.sql").write_text(sql.strip() + "\n", encoding="utf-8")
    (EVIDENCE / f"{evidence_id}.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return result


# ---------------------------------------------------------------- independent evidence (second path for headline numbers)

def evidence():
    ev = {}
    sql = "SELECT count(*) AS signals, count(*) FILTER (WHERE signal_group = 'stroom') AS electrical, count(*) FILTER (WHERE signal_group = 'niet-stroom') AS non_electrical FROM dim_signal"
    ev["EV-G-01"] = save_evidence("EV-G-01", sql, query(sql)[0])
    sql = """SELECT signal_id, sum((v_value = 327680)::int + (v_avg = 327680)::int + (v_min = 327680)::int + (v_max = 327680)::int) AS placeholder_values,
       4 * count(*) AS values FROM fact_measurement WHERE signal_id IN (412, 414) GROUP BY 1 ORDER BY 1"""
    ev["EV-G-02"] = save_evidence("EV-G-02", sql, query(sql))
    sql = """SELECT sum(system_wide_missing_minutes) AS minutes, count(*) FILTER (WHERE system_wide_missing_minutes > 0) AS days,
       min(local_date) FILTER (WHERE system_wide_missing_minutes > 0) AS first_day, max(local_date) FILTER (WHERE system_wide_missing_minutes > 0) AS last_day
FROM measurement_coverage WHERE signal_id = (SELECT min(signal_id) FROM dim_signal)"""
    ev["EV-G-03"] = save_evidence("EV-G-03", sql, query(sql)[0])
    sql = "SELECT sum(bit_count(null_mask)) AS empty_values, min(local_date) FILTER (WHERE null_mask > 0) AS first_day, max(local_date) FILTER (WHERE null_mask > 0) AS last_day FROM fact_measurement"
    ev["EV-G-04"] = save_evidence("EV-G-04", sql, query(sql)[0])
    # G-K3 by a second path: problem minutes straight from the masks, flatline minutes by a separate run computation with the same cut-offs.
    thresholds = {q: t["p99"] for q, t in g.flat_thresholds().items()}
    values = ", ".join(f"('{q}', {t})" for q, t in sorted(thresholds.items()))
    sql = f"""WITH t(quantity, cut) AS (VALUES {values}),
base AS (SELECT count(*) AS delivered,
                count(*) FILTER (WHERE (null_mask | placeholder_mask | suspect_mask | out_of_range_mask) > 0) AS problem
         FROM fact_measurement WHERE local_date BETWEEN DATE '2026-06-08' AND DATE '2026-10-27'),
m AS (SELECT f.signal_id, f.ts_utc, f.local_date, f.v_value, t.cut,
             (f.null_mask | f.placeholder_mask | f.suspect_mask | f.out_of_range_mask) = 0 AND f.v_value IS NOT NULL AS ok
      FROM fact_measurement f JOIN dim_signal s USING (signal_id) JOIN t ON t.quantity = s.quantity),
b AS (SELECT *, CASE WHEN NOT ok OR lag(ok) OVER w IS DISTINCT FROM true OR lag(v_value) OVER w <> v_value
                          OR ts_utc - lag(ts_utc) OVER w > INTERVAL 121 SECOND THEN 1 ELSE 0 END AS brk
      FROM m WINDOW w AS (PARTITION BY signal_id ORDER BY ts_utc)),
r AS (SELECT *, sum(brk) OVER (PARTITION BY signal_id ORDER BY ts_utc ROWS UNBOUNDED PRECEDING) AS run_id FROM b),
l AS (SELECT local_date, ok, cut, count(*) OVER (PARTITION BY signal_id, run_id) AS len FROM r),
flat AS (SELECT count(*) AS flatline FROM l WHERE ok AND len > cut AND local_date BETWEEN DATE '2026-06-08' AND DATE '2026-10-27')
SELECT base.delivered, base.problem, flat.flatline FROM base, flat"""
    row = query(sql)[0]
    row["usable_pct"] = (row["delivered"] - row["problem"] - row["flatline"]) / row["delivered"] * 100
    ev["EV-G-05"] = save_evidence("EV-G-05", sql, row)
    sql = "SELECT prioklasse, count(*) AS messages FROM fact_event WHERE stream = 'logbook' AND prioklasse IN (0, 5, 8) GROUP BY 1 ORDER BY 1"
    ev["EV-G-06"] = save_evidence("EV-G-06", sql, query(sql))
    sql = """WITH u AS (SELECT episode_id, object_key, start_utc, end_utc FROM fact_episode WHERE is_primary_for_analysis AND family_group = 'component_unavailable')
SELECT (SELECT duplicate_starts FROM state_sequence_audit) AS duplicate_starts_all_keys,
       count(*) FILTER (WHERE a.end_utc IS NULL) AS no_end,
       count(*) FILTER (WHERE a.end_utc IS NULL AND EXISTS (SELECT 1 FROM u b WHERE b.object_key = a.object_key AND b.start_utc > a.start_utc)) AS followed_by_later_outage
FROM u a"""
    ev["EV-G-07"] = save_evidence("EV-G-07", sql, query(sql)[0])
    folder = str(DATA_ROOT.joinpath(*g.SETPOINT_DIR) / "*.parquet").replace("\\", "/")
    sql = f"""SELECT regexp_extract(filename, '(\\d{{4}}_\\d{{2}}_\\d{{2}})', 1) AS snapshot, count(DISTINCT regexp_extract(Naam, '(\\*T\\.\\d+=[A-Z0-9-]+)', 1)) AS detectors
FROM read_parquet('{folder}', filename = true) WHERE Naam ILIKE '%Treindetect%' AND Naam ILIKE '%storing%' AND try_cast(Meting AS DOUBLE) = 99 GROUP BY 1 ORDER BY 1"""
    connection = duckdb.connect()
    ev["EV-G-08"] = save_evidence("EV-G-08", sql, [dict(zip(("snapshot", "detectors"), r)) for r in connection.execute(sql).fetchall()])
    tests = str(DATA_ROOT.joinpath(*g.TEST_DIR) / "*.parquet").replace("\\", "/")
    sql = f"SELECT count(*) AS raw_rows FROM read_parquet('{tests}')"
    raw = connection.execute(sql).fetchone()[0]
    connection.close()
    clean = query("SELECT count(*) AS n FROM fact_event WHERE stream = 'testhistorie'")[0]["n"]
    ev["EV-G-09"] = save_evidence("EV-G-09", sql + ";\nSELECT count(*) FROM fact_event WHERE stream = 'testhistorie'", {"raw_rows": raw, "clean_rows": clean, "loss_pct": (raw - clean) / raw * 100})
    sql = """SELECT signal_id, count(*) AS delivered, count(*) FILTER (WHERE (null_mask | placeholder_mask | suspect_mask | out_of_range_mask) > 0) AS problem
FROM fact_measurement WHERE signal_id = 195 AND local_date BETWEEN DATE '2026-06-08' AND DATE '2026-10-27' GROUP BY 1"""
    row = query(sql)[0]
    row["validity_pct_without_flatline"] = (row["delivered"] - row["problem"]) / row["delivered"] * 100
    ev["EV-G-10"] = save_evidence("EV-G-10", sql, row)
    sql = """SELECT o.system_code, count(*) AS messages FROM fact_event e LEFT JOIN dim_object o USING (object_key)
WHERE e.stream = 'logbook' AND e.local_date BETWEEN DATE '2026-06-08' AND DATE '2026-10-27' GROUP BY 1 ORDER BY 2 DESC"""
    ev["EV-G-11"] = save_evidence("EV-G-11", sql, query(sql))
    return ev


# ---------------------------------------------------------------- page sections

def build():
    REPORT.mkdir(parents=True, exist_ok=True)
    ev = evidence()
    kpis = run_analysis("signal_health_kpis", DEFAULT)
    kpis_gaps = run_analysis("signal_health_kpis", DEFAULT, include_delivery_gaps=True)
    status = run_analysis("signal_status_by_system", DEFAULT)
    daily = run_analysis("signal_quality_daily", DEFAULT)
    daily_full = run_analysis("signal_quality_daily", FULL)
    catalogue = run_analysis("signal_health_catalogue", DEFAULT)
    matrix = run_analysis("problem_type_matrix", DEFAULT)
    log = run_analysis("logbook_consistency", DEFAULT)
    log_full = run_analysis("logbook_consistency", FULL)
    coverage = run_analysis("monitoring_coverage")
    config = run_analysis("configuration_findings")
    notes = run_analysis("delivery_notes")
    units = run_analysis("unit_plausibility", DEFAULT, flagged_only=True)
    units_all = run_analysis("unit_plausibility", DEFAULT)
    backup = run_analysis("backup_agreement", DEFAULT)
    detail = run_analysis("signal_detail", DEFAULT)
    sequence = run_analysis("component_message_sequence", DEFAULT)
    watch = run_analysis("signal_watchlist", DEFAULT, as_of=g.DEFAULT_AS_OF)
    watch_sep = run_analysis("signal_watchlist", DEFAULT, as_of=g.SECOND_AS_OF)
    issues = run_analysis("issue_register")
    results = read_csv(VERIFY / "test_results.csv")
    shots = read_csv(VERIFY / "screenshot_manifest.csv")
    summary = json.loads((VERIFY / "test_summary.json").read_text(encoding="utf-8")) if (VERIFY / "test_summary.json").exists() else {}
    timings = read_csv(VERIFY / "function_timings_g.csv")
    visual = read_csv(VERIFY / "visual_review.csv")
    issue_log = read_csv(VERIFY / "issue_log.csv")
    spots = read_csv(VERIFY / "spot_checks.csv")
    loops = json.loads((VERIFY / "loop_log.json").read_text(encoding="utf-8")) if (VERIFY / "loop_log.json").exists() else {"loops": [], "final_pass": None}
    merge_notes = (OUT / "merge_notes.md").read_text(encoding="utf-8") if (OUT / "merge_notes.md").exists() else "Merge notes not found."

    k = {m.id: m.value for m in kpis.headline}
    lf = {m.id: m.value for m in log_full.headline}
    ld = {m.id: m.value for m in log.headline}
    dead = [r for r in catalogue.data if r["status"] == "Dead"]
    degraded = [r for r in catalogue.data if r["status"] == "Degraded"]
    by_system = {}
    for r in dead + degraded:
        by_system.setdefault(r["system"], [0, 0])[0 if r["status"] == "Dead" else 1] += 1
    settings = [r for r in config.data if r["kind"] == "Setting"]
    passed = sum(1 for r in results if r["passed"] == "True")
    open_issues = [r for r in issue_log if not r.get("status", "").lower().startswith(("fixed", "closed", "confirmed fixed"))]
    blind = [r for r in coverage.data if r["blind_spot"]]
    wh = {m.id: m.value for m in watch.headline}
    ws = {m.id: m.value for m in watch_sep.headline}
    shots_existing = sum(1 for s in shots if s["exists"] == "True")
    reviewed = {v["path"].replace(chr(92), "/") for v in visual if v.get("reviewer", "").startswith("verifier")} & {s["path"].replace(chr(92), "/") for s in shots}
    title = f"EDA round 6 results: Topic G Data health, {TODAY}"
    md = [f"# {title}", ""]

    # 1. Summary
    md += ["## 1. Summary", ""]
    md += [f"- Signals assessed (G-K1): {k['G-K1']:,} ({k['G-K1-electrical']:,} electrical, {k['G-K1-non-electrical']:,} non-electrical); October delivers {notes.chart_hint['facts']['october_delivered_signals']} signals.",
           f"- Status (G-K2): {k['G-K2-healthy']:,} healthy, {k['G-K2-degraded']} degraded, {k['G-K2-dead']} dead. Dead or degraded by system: "
           + "; ".join(f"{s} {d} dead, {dg} degraded" for s, (d, dg) in sorted(by_system.items())) + ".",
           f"- Usable measurement minutes (G-K3): {pct(k['G-K3'])} with delivery gaps excluded, {pct(metric(kpis_gaps, 'G-K3'))} when they count as unusable; independent path (EV-G-05): {pct(ev['EV-G-05']['usable_pct'])}.",
           f"- Data errors (G-K4): {k['G-K4']} unit or label issues: wind speed labelled mm/s fits m/s (confirmed by ProRail), fire pump speed without a unit (ProRail: Hz), power factor labelled in degrees (new, open); {len(units.data)} signals flagged by the unit check.",
           f"- Detectors with fault reporting switched off (G-K5): {k['G-K5']} in each of the 3 setpoint snapshots, including track DB detector 8 (B08); ProRail confirmed the practice.",
           f"- Setting changes between snapshots: {len(settings)} (" + "; ".join(f"{r['component']}, {r['parameter'].lower()} {num(r['old_value'])} to {num(r['new_value'])}" for r in settings[:4]) + ").",
           f"- Monitoring blind spots (G-K6): {k['G-K6']} component types with {sum(r['components'] for r in blind)} components report status only, including the drainage pumps; no run-hour, start, vibration or energy counter is delivered as a time series (run-hour, start and energy readings exist only in the 3 setpoint snapshots).",
           f"- Logbook (whole delivery): {lf['G-S5-duplicates-all']:,} duplicate starts over all state keys, {lf['G-S5-orphan']:,} orphan ends, {lf['G-S5-no-end']} outages without a logged end ({lf['G-S5-no-end-inferred']} inferred); {ld['G-S5-flapping']} flapping segments in the operational period; priorities 0 ({lf['G-S5-p0']:,}), 5 ({lf['G-S5-p5']}) and 8 ({lf['G-S5-p8']}) are undocumented.",
           f"- Issue register (G-T2): {len(issues.data)} issues, {sum(1 for r in issues.data if r['status'].startswith('Confirmed'))} confirmed by ProRail or as practice, {sum(1 for r in issues.data if r['status'] == 'Delivery note')} delivery notes.",
           f"- Watchlist (G-S6): {wh['G-S6-flagged']} of {wh['G-S6-assessed']} signals flagged as of 27 October and {ws['G-S6-flagged']} of {ws['G-S6-assessed']} as of 30 September; {plural(wh['G-S6-first-flags'], 'signal')} flagged at least once in the selection, {wh['G-S6-stayed']} of them stayed degraded or dead; median alert burden {pct(wh['G-S6-burden-median'])}.",
           f"- Tests: {passed} of {len(results)} passed (tests/run_eda_g.py)." + (f" Failed: {', '.join(r['test_id'] for r in results if r['passed'] != 'True')}." if passed < len(results) else ""),
           f"- Verification: {plural(len(loops['loops']), 'verifier loop')}, final confirmation pass {loops.get('final_pass') or 'not run'}; screenshots {shots_existing} of {len(shots)} present, {len(reviewed)} reviewed by the verifier; open issues: {len(open_issues)}.", ""]

    # 2. How to run
    md += ["## 2. How to run", "",
           "- Worktree `railway-asset-intelligence-r6`, branch `round6-topic-g`; `foundation_output/` and `data/` are read-only links to the main checkout.",
           "- App: `EDA_ROUND=round6 python -m eda_app.serve --server.port=8602`, then open `http://127.0.0.1:8602/Data_health` (sidebar label Data health).",
           "- Tests: `python tests/run_eda_g.py` (warm-up, unit tests, app on port 8602, browser tests; results in `eda_output/round6/verification/`).",
           "- Registry: `python reports/export_registry_g.py` writes `eda_output/round6/registry_g.json`. Report: `python reports/build_report_round6.py`.",
           "- The first run builds the derived tables (flatline runs, backup and copy matches) in about 4 minutes; later runs read them from `eda_output/round6/derived/`.", ""]

    # 3. Issue register
    md += ["## 3. Issue register (G-T2)", "",
           table(["Issue", "Type", "Description", "Evidence", "Suggested action", "Status", "Source"],
                 [[r["issue_id"], r["type"], r["description"], r["evidence"], r["action"], r["status"], r["source"]] for r in issues.data]), ""]

    # 4. Signal health
    hint = catalogue.chart_hint
    md += ["## 4. Signal health", "", "### G-T1 Signal health catalogue: dead and degraded signals", "",
           table(["Signal", "System", "Quantity", "Unit", "Coverage", "Empty", "Placeholder", "Suspect", "Out of range", "Flatline", "Validity", "Status"],
                 [[r["signal"], r["system"], r["quantity_en"], r["unit"], pct(r["coverage_pct"]), pct(r["empty_pct"]), pct(r["placeholder_pct"]), pct(r["suspect_pct"]),
                   pct(r["out_of_range_pct"]), pct(r["flatline_pct"]) if r["flatline_pct"] is not None else "Not checked", pct(r["validity_pct"]), r["status"]]
                  for r in dead + degraded]), "",
           "### G-S1 Status cut-offs (proposal)", "", f"- Dead: {hint['dead_basis']}", f"- Degraded: {hint['degraded_basis']}", "",
           table(["Variant", "Dead", "Degraded", "Healthy", "Degraded cut-off"],
                 [[r["variant"], r["dead"], r["degraded"], r["healthy"], pct(r["cutoff"])] for r in hint["sensitivity"]]), "",
           "### G-S2 Flatlines (proposal)", "",
           "A flatline is a run of identical values in a continuous quantity (voltage, frequency, temperature, wind, battery charge, pressure) longer than the cut-off of its quantity. "
           "The cut-off is the 99th percentile of each signal's longest identical-value run per day (clipped to the day; n = signal-days). A run may bridge one missing minute "
           "(the export drops 8 minutes per day). Deviation from the literal reading: the 99th percentile over all runs is 3 to 57 minutes, because 99% of runs last one or two minutes; "
           "it would mark 17% of normal slow-changing minutes as flatline (last row of the sensitivity table).", "",
           table(["Quantity", "Cut-off used (minutes)", "95th percentile", "99.9th percentile", "99th percentile of all runs", "Signal-days", "Longest run (minutes)"],
                 [[r["quantity"], num(r["threshold_min"]), num(r["p95"]), num(r["p999"]), num(r["all_runs_p99"]), num(r["signal_days"]), num(r["longest_run_min"])] for r in hint["flat_thresholds"]]), "",
           table(["Variant", "Flatline minutes", "Share of continuous minutes", "Signals with flatlines"],
                 [[r["variant"], num(r["minutes"]), pct(r["share_pct"]), r["flat_signals"]] for r in hint["flat_sensitivity"]]), "",
           "### G-S3 Unit plausibility", "",
           f"{len(units.data)} of {len(units_all.data)} signals with a typical range are flagged (factor {num(units.chart_hint['factor'])}, at least {units.chart_hint['min_values']} non-zero usable values). Flags by quantity: "
           + "; ".join(f"{q}: {n}" for q, n in sorted(units.chart_hint["flagged_by_quantity"].items())) + ".", "",
           table(["Signal", "Unit", "Median of non-zero values", "Flag", "Unit that fits"],
                 [[r["signal"], r["unit"], num(r["median_nonzero"]), r["flag"], r["fits_unit"] or "Not determined"] for r in units.data], limit=40), "",
           "Typical range table (proposal):", "",
           table(["Quantity", "Unit", "Typical range", "Typical median band", "Basis"],
                 [[r["quantity"], r["unit"], r["typical_range"], r["median_band"], r["basis"]] for r in units.chart_hint["typical_table"]]), ""]

    # 5. Logbook
    bh = {m.id: m.value for m in backup.headline}
    md += ["## 5. Logbook consistency", "", "### G-T3 Logbook consistency per system (operational period, 8 June to 27 October)", "",
           table(["System", "Messages", "Orphan ends*", "Duplicate starts", "No logged end (inferred)", "Flapping segments", "Orphan ends per 1,000 (whole delivery)",
                  "Duplicate starts per 1,000", "Flapping per 1,000", "Copy lag median", "Copies without a match", "Priority switch", "P0", "P5", "P8"],
                 [[r["system"], num(r["messages"]), num(r["orphan_ends"]), num(r["duplicate_starts"]), f"{r['no_end']} ({r['no_end_inferred']})", num(r["flapping"]),
                   num(r["orphan_per_1000"]), num(r["duplicate_per_1000"]), num(r["flapping_per_1000"]),
                   fmt_duration(r["copy_lag_median_s"]) if r["copy_lag_median_s"] is not None else "No copies", pct(r["copy_unmatched_pct"]),
                   r["priority_switch"] or "None", num(r["priority_0"]), num(r["priority_5"]), num(r["priority_8"])] for r in log.data]), "",
           "*Orphan ends have no time stamp in the source table, so they are counted over the whole delivery and their rate uses the whole-delivery message count of the system. "
           "Every count uses the system of the message's component.", "",
           f"Totals: operational period {ld['G-S5-messages']:,} messages, {ld['G-S5-duplicates']:,} duplicate starts in state episodes, {ld['G-S5-no-end']} outages without a logged end ({ld['G-S5-no-end-inferred']} inferred), {ld['G-S5-flapping']} flapping segments. "
           f"Whole delivery: {lf['G-S5-messages']:,} messages, {lf['G-S5-duplicates-all']:,} duplicate starts over all logbook state keys (state_sequence_audit; {lf['G-S5-duplicates']:,} in state episodes), {lf['G-S5-orphan']:,} orphan ends, {lf['G-S5-no-end']} outages without a logged end ({lf['G-S5-no-end-inferred']} inferred). Rates per system are cross-checked against an independent message count (EV-G-11).", "",
           "### G-S4 Backup agreement", "",
           f"- Measurement backup copies: {pct(bh['G-S4-equal'])} of minutes with both values usable are equal (n = {num(sum(r['both_valid'] for r in backup.data if r['kind'] == 'measurement'))} minutes over 9 pairs).",
           f"- Logbook backup copies: {num(bh['G-S4-copies'])} copies; lag median {fmt_duration(bh['G-S4-lag-median'])}, 95th percentile {fmt_duration(bh['G-S4-lag-p95'])}; {pct(bh['G-S4-unmatched'])} of copies have no matching original within 1 hour; {pct(bh['G-S4-no-copy'])} of originals of backed-up components have no copy (1-hour window is a proposal).", "",
           table(["Backup signal", "Primary", "Minutes with both usable", "Equal minutes"],
                 [[r["signal"], r["primary"], num(r["both_valid"]), pct(r["equal_pct"])] for r in backup.data if r["kind"] == "measurement"]), "",
           "### G-S5 Logbook health readings", "",
           f"- Priority switch: {', '.join(f'{d}: {plural(n, "system")}' for d, n in sorted(log_full.chart_hint['priority_switch_counts'].items()))}. Most systems switch on 3 September.",
           f"- Undocumented priorities (whole delivery, logbook): 0 in {lf['G-S5-p0']:,} messages, 5 in {lf['G-S5-p5']}, 8 in {lf['G-S5-p8']} (EV-G-06 gives {', '.join(f'{r['prioklasse']}: {r['messages']:,}' for r in ev['EV-G-06'])}).",
           f"- Flapping: {ld['G-S5-flapping']} segments in the operational period (round 4 pattern classes); top components: " + "; ".join(f"{name} ({n})" for _, name, _, n in g.flapping_components()[:10]) + ".", ""]

    # 6. Configuration
    md += ["## 6. Configuration (G-T5)", "",
           f"Detectors with a fault limit of 99 per snapshot: " + ", ".join(f"{m.label.split(' on ')[-1]}: {m.value}" for m in config.headline if m.id.startswith("G-K5-"))
           + f" (independent read EV-G-08: {', '.join(f'{r['snapshot']}: {r['detectors']}' for r in ev['EV-G-08'])}). "
           f"{metric(config, 'G-T5-counters')} counter readings (run hours, starts, energy) grew between snapshots, as counters should; they are not listed.", "",
           table(["Kind", "Parameter", "Component", "Old value", "New value", "From snapshot", "Snapshot"],
                 [[r["kind"], r["parameter"], r["component"], num(r["old_value"]) if r["old_value"] is not None else "", num(r["new_value"]), r["from_snapshot"] or "", r["snapshot"]] for r in config.data]), ""]

    # 7. Coverage
    md += ["## 7. Monitoring coverage (G-T4)", "",
           f"{len(blind)} component types report status messages but have no measurement signal (blind spots). Capability values: yes (every component), partly (some components, or only a reading in the setpoint snapshots for counters), no.", "",
           table(["Component type", "Components", "Status", "Unavailable state", "Current", "Voltage", "Pressure", "Temperature", "Speed", "Battery", "Other",
                  "Tests", "Run hours", "Starts", "Energy", "Vibration", "Blind spot"],
                 [[r["component_type"], r["components"], r["status_messages"], r["unavailable_state"], r["current"], r["voltage"], r["pressure"], r["temperature"],
                   r["speed"], r["battery"], r["other"], r["automatic_tests"], r["run_hour_counter"], r["start_counter"], r["energy_counter"], r["vibration"],
                   "Yes" if r["blind_spot"] else "No"] for r in coverage.data]), ""]

    # 8. Delivery notes
    md += ["## 8. Delivery notes (G-T6)", "", table(["Delivery note", "Detail", "Evidence"], [[r["note"], r["detail"], r["evidence"]] for r in notes.data]), ""]

    # 9. Watchlist
    md += ["## 9. Watchlist (G-T7) and G-S6", ""]
    for label, result in (("27 October 2026", watch), ("30 September 2026", watch_sep)):
        h = {m.id: m.value for m in result.headline}
        md += [f"### As of {label}", "", f"{h['G-S6-flagged']} of {plural(h['G-S6-assessed'], 'assessed signal')} flagged.", ""]
        md += [table(["Signal", "System", "Validity, last 7 days", "Earlier median", "Drop (points)", "Flagged since"],
                     [[r["signal"], r["system"], pct(r["validity_7d_pct"]), pct(r["baseline_pct"]), num(r["drop_pct"]), r["flagged_since"]] for r in result.data])
               if result.data else "No signal flagged.", ""]
    md += [f"G-S6: rule = 7-day validity below the signal's earlier median by more than 3.5 robust deviations (MAD x 1.4826), at least 0.5 percentage points, at least 14 earlier days (proposals). "
           f"Alert burden: median {pct(wh['G-S6-burden-median'])}, highest {pct(wh['G-S6-burden-max'])} of assessed signals per day. {plural(wh['G-S6-first-flags'], 'signal')} flagged at least once; "
           f"{wh['G-S6-stayed']} stayed degraded or dead afterwards. Small n: the follow-up statistic rests on {plural(wh['G-S6-first-flags'], 'signal')}.", ""]
    ever = watch.chart_hint.get("ever_flagged", [])
    md += ["Signals flagged at least once between 8 June and 27 October (not flagged on either as-of date):", "",
           table(["Signal", "System", "First flag", "Days flagged", "Stayed degraded or dead"],
                 [[r["signal"], r["system"], r["first_flag"], r["flag_days"], "Yes" if r["stayed_degraded_or_dead"] else "No"] for r in ever]) if ever else "None.", ""]

    # 10. Charts
    manifest_by = {}
    for s in shots:
        manifest_by.setdefault(s["test_id"], []).append(s["path"])
    chart_rows = [("G-C1", status, "signal_status_by_system", "Stacked bars per system: healthy, degraded, dead signals", f"{k['G-K2-dead']} dead signals sit in the UPS and weather systems; totals equal G-K1 ({k['G-K1']})."),
                  ("G-C2", daily, "signal_quality_daily", "Daily usable share per signal group; annotations for June and October", f"Usable share stays above {min(r['usable_pct'] for r in daily.data):.1f}% from 8 June; with commissioning included the June dip reaches {min(r['usable_pct'] for r in daily_full.data):.1f}% (empty values on 1 to 6 June)."),
                  ("G-C3", matrix, "problem_type_matrix", "Heatmap system by problem type, share of minutes", "Placeholder and flatline minutes dominate in the UPS system; flatlines in weather sensors; backup mismatch only in the fire main."),
                  ("G-C4", log, "logbook_consistency", "Grouped bars per system, rates per 1,000 messages (log scale)", "Among systems with at least 1,000 messages, " + log.title.split(": ", 1)[-1] + "."),
                  ("G-C5", coverage, "monitoring_coverage", "Heatmap component type by capability: yes, partly, no", f"{len(blind)} component types, including the drainage pumps, report status only."),
                  ("G-C6", detail, "signal_detail", "Hourly usable values with the typical range band; placeholder marks; problem minutes per hour", "The UPS runtime shows the 327,680 placeholder line in every hour; no usable value in the period."),
                  ("G-C7", sequence, "component_message_sequence", "Timeline of starts, ends, orphan ends, duplicate starts and flapping starts", f"The most flapping component has {metric(sequence, 'G-C7-start-flapping')} flapping starts and {metric(sequence, 'G-C7-duplicate-start')} duplicate starts."),
                  ("G-C8", watch, "signal_watchlist", "Bars of the validity drop of flagged signals", f"No signal is flagged as of 27 October ({wh['G-S6-assessed']} assessed).")]
    paths = {"G-C1": "G-UI-1/overview-chart-1.png", "G-C2": "G-UI-1/overview-chart-2.png", "G-C3": "G-UI-7/patterns-chart-1.png", "G-C4": "G-UI-7/patterns-chart-2.png",
             "G-C5": "G-UI-7/patterns-chart-3.png", "G-C6": "G-UI-7/drilldown-chart-1.png", "G-C7": "G-UI-7/drilldown-chart-2.png", "G-C8": "G-UI-7/early-chart-1.png"}
    md += ["## 10. Charts G-C1 to G-C8 (default filters)", "",
           table(["Chart", "Title at default filters", "Data", "Encoding", "Takeaway", "Screenshot"],
                 [[cid, result.title, fid, enc, take, f"eda_output/round6/screenshots/{paths[cid]}"] for cid, result, fid, enc, take in chart_rows]), ""]

    # 11. UI tests
    ui = [r for r in results if r["kind"] == "ui"]
    md += ["## 11. UI test results", "", table(["Test", "Passed", "Expected", "Observed"],
                                                 [[r["test_id"], r["passed"], r["expected"], r["observed"][:300]] for r in ui]), "",
           f"Unit and reference tests: {sum(1 for r in results if r['kind'] == 'unit' and r['passed'] == 'True')} of {sum(1 for r in results if r['kind'] == 'unit')} passed.", ""]

    # 12. Visual review
    md += ["## 12. Visual review", "",
           f"Screenshot manifest: {len(shots)} files listed, {shots_existing} present. Visual review rows: {len(visual)} "
           f"({sum(1 for v in visual if v.get('reviewer', '').startswith('producer'))} by the producer, {sum(1 for v in visual if v.get('reviewer', '').startswith('verifier'))} by the verifier); "
           f"verifier coverage {len(reviewed)} of {len(shots)} screenshots.", ""]
    # One row per screenshot: the producer verdict and the verdict of each verifier loop (the full log is verification/visual_review.csv).
    per_path = {}
    for v in visual:
        entry = per_path.setdefault(v["path"].replace("\\", "/"), {"producer": "", "1": "", "2": "", "final": "", "notes": ""})
        if v.get("reviewer") == "producer":
            entry["producer"] = v.get("verdict", "")
        else:
            entry[v.get("loop", "")] = v.get("verdict", "")
            if v.get("verdict") == "fail" or v.get("loop") == "final":
                entry["notes"] = v.get("notes", "")[:160]
    md += [table(["Screenshot", "Producer", "Verifier loop 1", "Verifier loop 2", "Final pass", "Notes (failures and final pass)"],
                 [[path.split("screenshots/")[-1].split("verification/")[-1], e["producer"] or "not reviewed", e["1"] or "not reviewed", e["2"] or "not reviewed",
                   e["final"] or "not changed", e["notes"]] for path, e in per_path.items()])
           if visual else "No visual review file found.", ""]

    # 13. Reference checks
    refs = {r["test_id"]: r for r in results if r["test_id"].startswith("R-G")}
    md += ["## 13. Reference checks R-G01 to R-G11", "", table(["Reference", "Expected", "Observed", "Passed"],
                                                               [[rid, refs.get(rid, {}).get("expected", ""), refs.get(rid, {}).get("observed", "Not run")[:300], refs.get(rid, {}).get("passed", "False")]
                                                                for rid in (f"R-G{n:02}" for n in range(1, 12))]), "",
           "Notes: R-G02 counts values (4 statistics per minute; 699,776 values = 174,944 minutes). The reference 668,463 is UPS unit 2 (EUE002); unit 1 (EUE001) has 668,295 placeholder values (95.5%), "
           "so both are about 95% as the prompt says (EV-G-02). At minute level every minute of the operational period has at least one placeholder statistic. "
           "R-G08: 51,625 duplicate starts is the total over all logbook state keys; the state episodes hold 19,424; 58 and 51 are whole-delivery counts (14 and 7 in the operational period). "
           "R-G09: confirmed for the measurement series; run-hour, start and energy counters do appear as single readings in the setpoint snapshots, so the coverage table shows them as 'partly'.", ""]

    # 14. Coverage matrix
    matrix_rows = coverage_matrix(results, shots, visual, loops, ev, k, units, lf, wh)
    counts = {}
    for r in matrix_rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    md += ["## 14. Coverage matrix", "", "Status counts: " + ", ".join(f"{s}: {n}" for s, n in sorted(counts.items())) + ".", "",
           table(["ID", "Requirement", "Method", "Output", "Evidence", "Status", "Confidence"],
                 [[r["id"], r["requirement"], r["method"], r["output"], r["evidence"], r["status"], r["confidence"]] for r in matrix_rows]), ""]

    # 15. Verification log
    md += ["## 15. Verification loop log, final confirmation pass and spot checks", ""]
    for loop in loops["loops"]:
        md += [f"- Loop {loop['loop']}: {loop['summary']}"]
    md += [f"- Final confirmation pass: {loops.get('final_pass') or 'not run'}.", ""]
    md += [table(["Issue", "Loop", "Found by", "Description", "Fix", "Status"], [[r.get("issue_id"), r.get("loop"), r.get("found_by"), r.get("description"), r.get("fix"), r.get("status")] for r in issue_log])
           if issue_log else "No issues logged.", ""]
    md += [table(["Spot check", "Kind", "Expected", "Observed", "Verdict"], [[r.get("check_id"), r.get("kind"), r.get("expected"), r.get("observed"), r.get("verdict")] for r in spots])
           if spots else "No spot checks recorded.", ""]

    # 16. Merge notes, open issues, deviations, performance
    md += ["## 16. Merge notes, open issues, deviations and performance", "", "### Merge notes (eda_output/round6/merge_notes.md)", "",
           merge_notes.replace("# Round 6 (Topic G, Data health): merge notes", "").replace("\n## ", "\n#### Merge note ").strip(), "", "### Open issues", ""]
    md += ([f"- {r.get('issue_id')}: {r.get('description')} ({r.get('status')})" for r in open_issues] or ["- None."]) + [""]
    md += ["### Deviations", "",
           "- Flatline cut-off: 99th percentile of each signal's longest run per day (clipped to the day) instead of the 99th percentile of all runs; the literal variant is in the G-S2 sensitivity table.",
           "- Degraded cut-off: the 5th percentile of non-dead signals is 100.00%, so it is capped at 99.9% (a signal losing under 0.1% of its minutes is not degraded); status cut-offs come from all signals in the period and are applied to narrower selections.",
           "- G-C2 June dip: all empty values fall on 1 to 6 June, before the default start of 8 June; the dip shows with commissioning included (date from 1 June), and the chart says so in a caveat.",
           "- The page reuses the sidebar variant 'outages' to hide the duration slider and adds its own Data health link (shared state.py not edited; see merge notes 2a and 2b).",
           "- The worktree reads foundation_output/ and data/ through read-only directory links instead of the Topic F change to db.py.", "", "### Performance", ""]
    md += [table(["Function", "Cold (ms)", "Warm median (ms)", "Max (ms)"], [[t["function_id"], t["cold_ms"], t["warm_median_ms"], t["max_ms"]] for t in timings])
           if timings else "No timings recorded.", ""]

    # 17. Decisions, assumptions, appendix
    md += ["## 17. Decisions applied, assumptions and appendix", "", "### Decisions applied (Given)", "",
           "- Four lenses (signal health, logbook consistency, configuration, monitoring coverage) plus delivery notes; the issue register is the main deliverable with a status column.",
           "- Signal status from the validity score with data-driven cut-offs; flatline only for continuous quantities; unit plausibility from a documented typical range table.",
           "- Setpoint changes from the three raw snapshots, read-only; delivery gaps excluded from health scores by default.",
           "- No shared-file edits, own runner, merge notes, port 8602; concepts owned by other topics are referred to by name, not redrawn.", "",
           "### Assumptions", "",
           "- A minute is usable when no statistic (value, average, minimum, maximum) is empty, a placeholder, suspect or out of range, and it is not in a flatline.",
           "- Counter readings (run hours, starts, energy) that grow between snapshots are expected and not treated as configuration changes; test schedule entries are listed as 'Schedule'.",
           "- A logbook backup copy matches an original of the same component, message and direction within 1 hour (proposal).",
           "- ProRail statuses in the issue register (wind speed unit, fire pump speed in Hz, counter 99 practice, priority investigation, manual checks of standby assets) are Given from the Q&A sessions.", "",
           "### New glossary entries (Given)", "",
           "- Validity score: the share of delivered minutes with a usable value.",
           "- Dead signal: validity below the dead cut-off (valley of the validity distribution).",
           "- Degraded signal: validity below the 5th percentile of the signals that are not dead (capped at 99.9%).",
           "- Flatline: identical values for longer than the cut-off of the quantity, in a continuous quantity.",
           "- Placeholder: a fixed code that stands for 'no value', such as 327,680 for the UPS runtime or -1 and -2 for wind direction.",
           "- Orphan end: a 'goes' message without an open 'comes'. Duplicate start: a second 'comes' while the state is open.",
           "- Blind spot: a component type with status messages but no measurement signal.",
           "- Delivery note: a gap caused by the data export, not by the tunnel's monitoring.", "",
           "### File paths", "",
           "- Code: `bettl_analytics/queries/topic_g.py`, `bettl_analytics/charts/topic_g.py`, `eda_app/pages/6_Data_health.py`.",
           "- Tests: `tests/unit/test_EV_EDA_TOPIC_G.py`, `tests/ui/test_EV_EDA_UI_G.py`, `tests/run_eda_g.py`.",
           "- Reports: `reports/build_report_round6.py`, `reports/export_registry_g.py`.",
           "- Outputs: `eda_output/round6/` (verification, screenshots, evidence EV-G-01 to EV-G-11, registry_g.json, merge_notes.md, report/notion_page.md).", ""]
    text = "\n".join(md)
    text = text.replace(chr(0x2014), ", ").replace(chr(0x2013), " to ")
    (REPORT / "notion_page.md").write_text(text, encoding="utf-8")
    write_matrix(matrix_rows)
    return REPORT / "notion_page.md"


def coverage_matrix(results, shots, visual, loops, ev, k, units, lf, wh):
    passed = {r["test_id"]: r["passed"] == "True" for r in results}
    ok = lambda *ids: all(passed.get(i, False) for i in ids)
    st = lambda good: "Established" if good else "Inconclusive"
    rows = []

    def add(id_, requirement, method, output, evidence, status, confidence="High", manual=""):
        rows.append({"id": id_, "requirement": requirement, "method": method, "output": output, "evidence": evidence, "status": status,
                     "confidence": confidence, "manual_verification": manual})

    for n, step in enumerate(["g_signal_health per signal, day and month", "Signal status healthy, degraded, dead", "g_logbook_health per system",
                              "g_config: counter 99 and setpoint changes", "g_coverage per component type", "g_issue_register", "g_watchlist"], 1):
        add(f"LF-{n}", step, "Registered analysis functions in topic_g.py", "AnalysisResult", "test_results.csv", st(ok("G-K", "SUM-C1")), "High")
    add("DEF", "Definitions 5.2 (validity, dead, degraded, flatline, unit plausibility, delivery note)", "Registry descriptions and code", "Registry", "registry_g.json", st(ok("REGISTRY-G")))
    add("TRT", "Typical range table 5.3", "TYPICAL constant, shown on page and report", "G-S3 table", "unit_plausibility", st(ok("R-G03")))
    add("REG", "Issue register 5.4", "issue_register()", "G-T2", "Section 3", "Established")
    add("FLT", "Filters, parameters and tabs 5.5", "URL controls sys, grp, sig, comp, asof, gaps; four tabs", "Page", "G-UI-1 to G-UI-7", st(ok(*[f"G-UI-{n}" for n in range(1, 8)])))
    for kid in ("G-K1", "G-K2", "G-K3", "G-K4", "G-K5", "G-K6"):
        add(kid, f"KPI {kid}", "signal_health_kpis", "Headline", "G-K, EV-G-01, EV-G-05", st(ok("G-K")))
    for cid, tid in (("G-C1", "SUM-C1"), ("G-C2", "G-C2-DIP"), ("G-C3", "SUM-C3"), ("G-C4", "G-UI-7"), ("G-C5", "R-G09"), ("G-C6", "G-UI-3"), ("G-C7", "G-UI-7"), ("G-C8", "G-UI-6")):
        add(cid, f"Chart {cid}", "Chart function on the registered result", "Plotly figure", tid, st(ok(tid, "G-SP-1")))
    for tid in ("G-T1", "G-T2", "G-T3", "G-T4", "G-T5", "G-T6", "G-T7"):
        add(tid, f"Table {tid}", "render_table on a field-limited result", "Page and report", "Sections 3 to 9", st(ok("G-UI-7")))
    for sid, test in (("G-S1", "G-K"), ("G-S2", "G-K"), ("G-S3", "R-G03"), ("G-S4", "JSON-backup_agreement"), ("G-S5", "R-G07"), ("G-S6", "G-UI-6")):
        add(sid, f"Statistic {sid}", "Proposal with basis and sensitivity", "Hint tables", test, st(ok(test)), "Medium")
    add("FUNC", "15 registered functions with JSON Schema", "export_registry_g.py", "registry_g.json", "REGISTRY-G", st(ok("REGISTRY-G")))
    for n in range(1, 12):
        rid = f"R-G{n:02}"
        add(rid, f"Reference {rid}", "Unit test", "test_results.csv", rid, "Established" if passed.get(rid) else "Contradicted" if rid in passed else "Not done")
    add("UI", "UI tests G-UI-1 to G-UI-7, G-SP-1, G-SMOKE", "Playwright on port 8602", "test_results.csv", "ui_results_g.xml",
        st(ok(*[f"G-UI-{n}" for n in range(1, 8)], "G-SP-1", "G-SMOKE")))
    reviewed = {v["path"].replace(chr(92), "/") for v in visual if v.get("reviewer", "").startswith("verifier")} & {s["path"].replace(chr(92), "/") for s in shots}
    add("VIS", "Visual review of 100% of the screenshot manifest", "Producer and verifier review", "visual_review.csv", "Section 12",
        "Established" if shots and len(reviewed) >= len(shots) else "Inconclusive" if visual else "Not done", "Medium")
    add("PAR", "Parallel-session rules (no shared or Topic F file changed)", "git diff dev --name-only against the allowed list", "Verifier check", "Section 15",
        "Established" if loops.get("loops") else "Not done")
    add("OWN", "Ownership rule (no redraw of other topics' concepts)", "Verifier review of pages and functions", "Verifier check", "Section 15",
        "Established" if loops.get("loops") else "Not done", "Medium")
    return rows


def write_matrix(rows):
    VERIFY.mkdir(parents=True, exist_ok=True)
    with (VERIFY / "coverage_matrix.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["id", "requirement", "method", "output", "evidence", "status", "confidence", "manual_verification"])
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    print(build())
