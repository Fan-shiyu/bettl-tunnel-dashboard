"""EV-C-EVIDENCE: producer evidence for round 3 (saved queries, field map, issue log seed, comparison numbers).

Run from the repository root: python reports/EV-C-EVIDENCE.py
Writes to eda_output/round3/verification/. Numbers come from registered analysis functions or from the
saved SQL named after its evidence ID.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bettl_analytics import Filters, run_analysis  # noqa: E402
from bettl_analytics.db import query  # noqa: E402
from bettl_analytics.paths import VERIFY_DIR  # noqa: E402
from bettl_analytics.queries import shared_events as se  # noqa: E402
from bettl_analytics.queries import topic_b as b  # noqa: E402
from bettl_analytics.queries import topic_c as c  # noqa: E402

F = Filters()
QUERIES = {
    "EV-C-Q01-priority-switch": """SELECT priority_regime, prioklasse, count(*) AS events, count(*) FILTER (WHERE failure_strict) AS strict_failures
        FROM fact_event WHERE stream = 'logbook' AND is_primary_for_analysis GROUP BY ALL ORDER BY 1, 2""",
    "EV-C-Q02-raw-counts": """SELECT count(*) FILTER (WHERE failure_strict) AS strict, count(*) FILTER (WHERE failure_broad) AS broad,
        count(*) FILTER (WHERE failure_broad AND NOT coalesce(is_test_message, false) AND NOT coalesce(is_train_routine, false)) AS broad_without_test_and_routine
        FROM fact_event WHERE stream = 'logbook' AND is_primary_for_analysis AND "window" = 'operational'""",
    "EV-C-Q03-train-numbers": """SELECT count(*) AS rows_with_train_number, count(DISTINCT treinnummer) AS distinct_train_numbers
        FROM fact_event WHERE treinnummer IS NOT NULL AND treinnummer <> ''""",
    "EV-C-Q04-event-columns": "SELECT column_name FROM (DESCRIBE fact_event)",
}

FIELD_MAP = [
    ("failure_strict, failure_broad", "fact_event.failure_strict, failure_broad (alarm priorities 1 to 4; broad adds fault and not-available starts)", "Established"),
    ("test messages, train routine messages", "fact_event.is_test_message, is_train_routine", "Established"),
    ("episode started by a failure event", "fact_episode.start_event_id = fact_event.event_id; is_primary_for_analysis", "Established"),
    ("alarm type for chaining", "fact_event.melding (message text); only as a grouping key, never shown", "Established"),
    ("priority regime", "fact_event.priority_regime, prioklasse; dim_priority_regime", "Established"),
    ("train passages", "fact_event.treinnummer (distinct train numbers per hour)", "Established"),
    ("components per type and exposure", "dim_object.object_class, first_seen_utc, last_seen_utc", "Established"),
    ("single-component rule object", "dim_rule.object_key for rules that are not Topic B multi-member groups", "Established"),
    ("warning hours as primary driver", "analytics_warnings.driver_object_key, duration_h (Topic A)", "Established"),
    ("go-live, strike day", "dim_calendar.is_go_live, is_strike (8 June, 9 September used as labels)", "Established"),
    ("mass_event table", "Derived in shared_events.py from fact_episode starts (no source column)", "Derived"),
]


def write_csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def kpi_values(**kwargs):
    return {m.id: m.value for m in run_analysis("outage_kpis", F, **kwargs).headline}


def main():
    VERIFY_DIR.mkdir(parents=True, exist_ok=True)
    results = {}
    for evidence_id, sql in QUERIES.items():
        (VERIFY_DIR / f"{evidence_id}.sql").write_text(sql + "\n", encoding="utf-8")
        results[evidence_id] = query(sql)
    write_csv(VERIFY_DIR / "EV-C-FIELDMAP.csv", [dict(prompt_field=a, foundation_column=b_, status=s) for a, b_, s in FIELD_MAP],
              ["prompt_field", "foundation_column", "status"])
    # Topic B with and without mass events, chains against segments
    variants = {"segments_with_mass (round 2)": dict(chain=False, include_mass=True), "chains_with_mass": dict(chain=True, include_mass=True),
                "segments_without_mass": dict(chain=False, include_mass=False), "chains_without_mass (default)": dict(chain=True, include_mass=False)}
    kpis = {name: kpi_values(**kw) for name, kw in variants.items()}
    rules = {}
    shares = {}
    for label, mass in (("with_mass", True), ("without_mass", False)):
        rules[label] = {r["rule_group"]: {"label": r["rule_group_label"], "time_at_1_s": r["time_at_1_s"], "time_at_0_s": r["time_at_0_s"], "lowest": r["lowest_headroom"]}
                        for r in run_analysis("rule_summary", F, include_mass=mass).data}
        shares[label] = {}
        for r in run_analysis("headroom_time_share", F, include_mass=mass).data:
            shares[label].setdefault(r["rule_group"], {})[r["headroom_band"]] = r["share_pct"]
    check = {label: {r["rule_group"]: {"ours_min": r["ours_min"], "indicator_min": r["indicator_min"], "both_min": r["both_min"]}
                     for r in run_analysis("rule_check", F, include_mass=mass).data} for label, mass in (("with_mass", True), ("without_mass", False))}
    windows = se.mass_event_windows()
    start, end = b._period(F)
    repair = run_analysis("repair_days", F)
    cutoffs = c._cutoffs("strict")
    rising = {d: run_analysis("rising_rate", F, as_of=d) for d in ("2026-10-27", "2026-09-30")}
    priority = run_analysis("priority_ranking", F)
    offenders = run_analysis("repeat_offenders", F)
    relevance = {}
    for key in {r["object_key"] for r in c._select(F, "strict", False, "auto", None)}:
        relevance[c._relevance(key)] = relevance.get(c._relevance(key), 0) + 1
    evidence = {
        "queries": results,
        "topic_b_kpis": kpis, "rule_summary": rules, "headroom_shares": shares, "rule_check": check,
        "mass_events": {"threshold": windows["threshold"], "p999": windows["p999"], "basis": windows["basis"],
                        "windows_total": len(windows["windows"]),
                        "windows_operational": sum(1 for w in windows["windows"] if w["start"] >= b.OP_START),
                        "by_label": {label: sum(1 for w in windows["windows"] if w["label"] == label) for label in ("power-related (hypothesis)", "unknown")}},
        "chain_gap": {k: v for k, v in se.chain_gap().items() if k != "curve"}, "relapse_window": {k: v for k, v in se.relapse_window().items() if k != "curve"},
        "repair_days": {"threshold": repair.chart_hint["threshold"], "days": [r["date"] for r in repair.data if r["repair_day"]],
                        "24_sep": next(r["outages_ended"] for r in repair.data if r["date"] == "2026-09-24"),
                        "25_sep": next(r["outages_ended"] for r in repair.data if r["date"] == "2026-09-25")},
        "cutoffs": {name: {k: v for k, v in item.items() if k != "curve"} for name, item in cutoffs.items()},
        "rising": {d: {"flagged": len(r.data), "forward": r.chart_hint["forward"]} for d, r in rising.items()},
        "priority_top": [{"rank": r["rank"], "component": r["component"], "system": r["system"], "score": r["score"]} for r in priority.data[:5]],
        "priority_stability": priority.chart_hint["stability"],
        "offenders_top": [{"component": r["component"], "system": r["system"], "observed": r["observed"], "expected": r["expected"], "flag": r["flag"]} for r in offenders.data[:3]],
        "rule_relevance_failing_components": relevance,
    }
    (VERIFY_DIR / "EV-C-EVIDENCE.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")

    issues = [
        ("ISSUE-C-001", "R-BP05", "Contradicted", "Tube 2 ventilation time at headroom 0 or less falls only from 19.1 to 14.7 hours (23%) without mass events. Nine tube 2 fans failed together on 15 July at 23:08 and 16 July at 02:45, which is 9 components of one system: below the mass-event rule (at least 10 components across at least 3 systems), so they are not excluded. The definition was not changed to force the reference.", "Reported with both values.", "open"),
        ("ISSUE-C-002", "R-BP03", "Contradicted", "Tube 2 track CB train detector 2 shows no relapse on 24 September: its previous outage ended on 17 August (two outages of 1.0 second) and the earlier one on 1 August, far outside the relapse window; its 24 September outage is the first of its chain. Detectors 4, 5, 10 and 11, fan 14 (3 September, 3.3 minutes) and tube 1 fan 2 (6 October, 1.7 minutes) are relapses as given.", "Reported; 6 of 7 reference relapses hold.", "open"),
        ("ISSUE-C-003", "R-BP02", "Deviation", "The data-driven chaining gap is the 1 hour fallback (no clear valley in the gap density). Tube 1 fan 14's chain starts on 5 June 18:15 local (20 segments, including commissioning-period outages with gaps of an hour or less), not on 7 June 19:35; it still runs to the period end. Tube 2 detectors 10 and 11 are one ongoing chain each, starting 7 June 11:57.", "Reported; criterion (one chain to the period end) holds.", "closed"),
        ("ISSUE-C-004", "R-BP01", "Deviation", "The 15 July 20:01 and 23 August 02:31 windows are detected. 8 July around 20:28 is not: seven tube 1 fans failed together (one system), below the threshold. The system-wide event on 8 July is at 21:13 (640 components across 30 systems).", "Reported.", "closed"),
        ("ISSUE-C-005", "C-S1", "Deviation", "Neither failure cut-off has a clear valley (flicker cut-off: valley at 29 seconds is 98% of the lower peak; chaining gap: valley at 1 second is 61%), so the fallbacks (1 minute and 5 minutes) are used and labelled.", "Reported with the sensitivity table.", "closed"),
        ("ISSUE-C-006", "R-C01", "Deviation", "Broad failure events are 14,303 before and 13,991 after excluding test and train-routine messages (strict is 4,104 either way); the page uses the exclusion as the prompt specifies.", "Reported.", "closed"),
        ("ISSUE-C-007", "C-S5", "Supported", "No component is flagged as of 27 October or 30 September (ratio at least 2 and p below 0.01). The forward check flags 25 component-days over 100 days and none was followed by an outage chain of at least 1 day within 14 days, against a base rate of 0.1%: the proposal has no demonstrated value here.", "Reported as a result, not tuned.", "closed"),
        ("ISSUE-C-008", "C-C6, C-S7", "Supported", "Train passages (distinct train numbers per hour) are available; the hourly Spearman correlation with failures is 0.06, so failures do not follow traffic in this proxy.", "Built; reported.", "closed"),
        ("ISSUE-C-009", "Priority switch", "Established", "The 3 September priority switch changes plain messages from priority 0 to 12; failure_strict is true only for priority classes 1 to 4 in every regime (EV-C-Q01), so it does not affect failure counts.", "Evidence saved.", "closed"),
        ("ISSUE-C-010", "Hotfix", "Established", "KeyError 'min_duration_s' on Silent outages after consecutive control changes: Streamlit drops a widget's session value after a run in which the widget is not drawn, and the page hides the minimum-duration slider. Filter values now fall back to the URL value; regression test B-UI-REG-1 fails before and passes after.", "Fixed before round 3 work.", "closed"),
        ("ISSUE-C-011", "C-T1", "Decision", "The Components column counts every observable component of the system in the selection (first to last seen), also those without a failure; the rate per component divides by their observable days.", "Stated in the registry description.", "closed"),
        ("ISSUE-C-012", "BP-5", "Decision", "Mass-event exclusion removes member outages that started inside a mass-event window (plus or minus 2 minutes) from the headroom calculation, instead of masking time; outages that began in the window and continue afterwards are therefore excluded entirely.", "Stated in the registry and caveats.", "closed"),
    ]
    issue_path = VERIFY_DIR / "issue_log.csv"
    existing = list(csv.DictReader(issue_path.open(encoding="utf-8"))) if issue_path.exists() else []
    producer = [dict(issue_id=i, item=item, status_label=label, description=text, resolution=res, state=state, loop="producer") for i, item, label, text, res, state in issues]
    verifier = [row for row in existing if not row["issue_id"].startswith("ISSUE-C-")]
    write_csv(issue_path, producer + verifier, ["issue_id", "item", "status_label", "description", "resolution", "state", "loop"])
    print(json.dumps({k: evidence[k] for k in ("mass_events", "chain_gap", "relapse_window", "repair_days", "rising", "rule_relevance_failing_components")}, indent=1, default=str)[:3500])


if __name__ == "__main__":
    main()
