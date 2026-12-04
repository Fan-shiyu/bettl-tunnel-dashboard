"""EV-B-EVIDENCE: producer evidence for round 2 (field map, issue log seed, supporting numbers).

Run from the repository root: python reports/EV-B-EVIDENCE.py
Writes to eda_output/round2/verification/. Every number comes from registered analysis
functions or from the saved queries below (named after their evidence ID).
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
from bettl_analytics.queries import topic_b  # noqa: E402

DAY = 86400
QUERIES = {
    "EV-B-Q01-long-episodes": """SELECT count(*) AS total, count(*) FILTER (WHERE tag_dubbel) AS backup_copies,
        count(*) FILTER (WHERE NOT tag_dubbel) AS primary_copies, count(*) FILTER (WHERE is_primary_for_analysis) AS primary_for_analysis
        FROM fact_episode WHERE family_group = 'component_unavailable' AND duration_s > 7 * 86400""",
    "EV-B-Q02-limited-availability": """SELECT family_group, count(*) AS episodes, count(*) FILTER (WHERE is_primary_for_analysis) AS primary_episodes
        FROM fact_episode WHERE state = 'Beperkt beschikbaar' GROUP BY 1 ORDER BY 1""",
    "EV-B-Q03-unknown-ends": """SELECT count(*) AS unknown_end_primary FROM fact_episode
        WHERE family_group = 'component_unavailable' AND is_primary_for_analysis AND end_status = 'unknown_end'""",
    "EV-B-Q04-episode-columns": "SELECT column_name FROM (DESCRIBE fact_episode)",
}

FIELD_MAP = [
    ("fact_episode with family_group component_unavailable", "fact_episode.family_group = 'component_unavailable'", "Established"),
    ("primary for analysis", "fact_episode.is_primary_for_analysis", "Established"),
    ("logbook stream", "No stream column on fact_episode; episodes are built from the logbook only (foundation README)", "Not available: logged ISSUE-B-003"),
    ("full_start_utc, full_end_utc, full duration", "fact_episode.start_utc, end_utc, duration_s", "Established"),
    ("unknown end", "fact_episode.end_status = 'unknown_end' with NULL end_utc", "Established"),
    ("limited availability (Beperkt beschikbaar)", "fact_episode.state = 'Beperkt beschikbaar' (families other_state and storing)", "Established"),
    ("display_name_en, system_code, object_class, tube, building_part, kilometre", "dim_object columns of the same names", "Established"),
    ("system label", "dim_label (label_type system_code); round 1 display names for warning-driver systems", "Established"),
    ("start_match / end_match driver, default merge variant", "link_incident_driver.relation; fact_incident.is_default (gap 10 s)", "Established"),
    ("warning (fact_incident) overlapping the outage", "fact_incident.start_utc, end_utc, window", "Established"),
    ("rule text and rule id", "dim_rule.rule_id, description, threshold_text (no numeric threshold column)", "Established"),
    ("detector number in the tag code", "dim_object.tag_code suffix -CSnnn (detectors) and -Hnnn (detection points)", "Established"),
]

ISSUES = [
    ("ISSUE-B-001", "R-B05", "Contradicted", "At the default proposal (5 minutes) 24 September is a repair day (22 ends) but 25 September is not (10 ends against a 95th percentile of 15.8, which the 15 and 16 July power-loss days raise). Both days are repair days at a minimum of 1 hour or 1 day.", "Reported; definition not changed to force the reference.", "open"),
    ("ISSUE-B-002", "R-B01", "Supported", "21 episodes over 7 days, 3 backup copies, 18 primary copies, as given. is_primary_for_analysis marks 20, because two fire main episodes exist only as backup-flagged copies.", "Reference checked on tag_dubbel; the analysis keeps is_primary_for_analysis as the prompt asks.", "closed"),
    ("ISSUE-B-003", "Field map", "Not testable", "fact_episode has no stream column. The foundation builds episodes from the logbook only, so the logbook-stream condition holds by construction.", "Documented in the field map.", "closed"),
    ("ISSUE-B-004", "5.1 step 1", "Deviation", "58 primary outages have an unknown end. 51 are followed by a later outage episode of the same object, so they cannot still be open: their end is inferred as the object's first later logbook event, capped at that next start. 7 stay ongoing until the observation end, as the prompt asks.", "Deviation recorded; sensitivity with the latest possible end reported.", "closed"),
    ("ISSUE-B-005", "5.1 step 3", "Deviation", "The link table also matches unrelated state changes of an object at a warning boundary, which made tube 1 fan 14 (87.7 days) warned. Warned now requires the warning to start within 2 seconds of the outage start (start match) or end within 2 seconds of the outage end (end match), and the warning's phase must be in the selected filters.", "R-B03 holds; definition in the registry and on the page.", "closed"),
    ("ISSUE-B-006", "RG-4", "Not testable", "dim_object has one manual call point object per platform (3 in total), so 2 unavailable call points on one platform can never be observed.", "RG-4 marked Not testable with evidence.", "closed"),
    ("ISSUE-B-007", "RG-6", "Hypothesis", "All 18 tube lighting groups have a kilometre position, so RG-6 is built. Covered length per position (halfway to the neighbours) is a stated hypothesis, not data.", "Labelled as a variant and hypothesis.", "closed"),
    ("ISSUE-B-008", "B-S4", "Supported", "RG-1 has a 43.3-minute interval at headroom 0 or less on 8 July, matching the F-00 reference of about 43 minutes. Our totals also include the 15 and 16 July and 23 August power-loss events when all fans in both tubes were logged unavailable; that explains RG-2 (F-00: 0 minutes).", "Explained in the statistics section.", "closed"),
    ("ISSUE-B-009", "B-S5", "Supported", "Alert burden is 100% of days, because some outage is always open longer than its system's 90th percentile; the headroom rule alone alerts on 27 days.", "Reported with both components.", "closed"),
    ("ISSUE-B-010", "5.1 steps 4 and 5", "Deviation", "b_outage_base and b_warned_link are SQL views; the rule-member resolution and the exact headroom sweep run in Python (queries/topic_b.py), because the read-only connection cannot materialise tables and the sweep is iterative.", "Documented.", "closed"),
    ("ISSUE-B-011", "UI-5, UI-17", "Deviation", "After AP-6 the catalogue grid paints on a canvas: UI-17 selects the native grid row and UI-5 reads the warning list from the one dropdown.", "Tests keep their intent.", "closed"),
    ("ISSUE-B-012", "Headroom", "Decision", "Headroom uses every outage of a group's members, whatever the system, type and minimum filters, because the rule condition does not depend on our analysis cut-offs.", "Stated in the registry and caveats.", "closed"),
]


def write_csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    VERIFY_DIR.mkdir(parents=True, exist_ok=True)
    results = {}
    for evidence_id, sql in QUERIES.items():
        (VERIFY_DIR / f"{evidence_id}.sql").write_text(sql + "\n", encoding="utf-8")
        results[evidence_id] = query(sql)
    write_csv(VERIFY_DIR / "EV-B-FIELDMAP.csv", [dict(prompt_field=a, foundation_column=b, status=c) for a, b, c in FIELD_MAP],
              ["prompt_field", "foundation_column", "status"])
    issue_path = VERIFY_DIR / "issue_log.csv"
    existing = list(csv.DictReader(issue_path.open(encoding="utf-8"))) if issue_path.exists() else []
    producer = [dict(issue_id=i, item=item, status_label=label, description=text, resolution=res, state=state, loop="producer")
                for i, item, label, text, res, state in ISSUES]
    verifier = [row for row in existing if not row["issue_id"].startswith("ISSUE-B-")]
    write_csv(issue_path, producer + verifier, ["issue_id", "item", "status_label", "description", "resolution", "state", "loop"])
    core = topic_b._core(False)
    inferred = [r for r in core if r["end_inferred"]]
    filters = Filters()
    precursors = run_analysis("precursors", filters)
    named = [r for r in precursors.data if r["start_local"][:10] in ("2026-07-16", "2026-07-30", "2026-08-11", "2026-10-02", "2026-08-04", "2026-09-26")]
    limited = run_analysis("outage_kpis", filters, include_limited=True)
    evidence = {
        "queries": results,
        "unknown_end": {"inferred": len(inferred), "ongoing": sum(r["ongoing"] for r in core),
                        "inferred_component_days_lower": sum(r["full_s"] for r in inferred) / DAY,
                        "inferred_component_days_upper": sum(r["upper_end"] - r["start"] for r in inferred) / DAY},
        "precursor_headline": {m.id: m.value for m in precursors.headline},
        "precursor_named_windows": [{k: r[k] for k in ("start_local", "driver_system", "window_days", "episode_start_local", "window_effective_days",
                                                        "shortened", "excluded", "driver_events", "ratio_label")} for r in named],
        "limited_variant_kpis": {m.id: m.value for m in limited.headline},
    }
    (VERIFY_DIR / "EV-B-EVIDENCE.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in evidence.items() if k != "precursor_named_windows"}, indent=1, default=str))


if __name__ == "__main__":
    main()
