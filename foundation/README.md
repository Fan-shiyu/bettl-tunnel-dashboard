# BETTL foundation data dictionary (F1 events, F1 patch and F2 measurements)

## How to rebuild

1. `python foundation/src/build.py` (F1 event foundation; `--reuse-events` reuses unchanged event partitions).
2. `python foundation/src/f1_patch.py` (F2 Part A: P-01 to P-04 and P-06; keeps pristine `<table>_v1.parquet` copies).
3. `python foundation/src/f2_build.py` (F2 Part B; `--steps` selects steps).
4. `python foundation/src/f2_docs.py` (this file), `python foundation/src/f2_independent.py`, `python foundation/src/f2_report.py`.
5. `python foundation/tests/run_all.py --loop N` (F1 and F2 checks; output prefix `f2_` by default, `--prefix ""` reproduces the F1 round files).

UTC timestamps are instants; clients should `SET TimeZone='UTC'` for UTC display. Local grouping uses Europe/Amsterdam. Source data and the Stage 2 and F-00 outputs are read-only. Views for every table: `foundation_output/bettl.duckdb` (F1 only: `bettl_f1.duckdb`). The minute window function is `foundation/src/windows.py` and the macros `measurement_window_by_signal` and `measurement_window_by_object` in `bettl.duckdb`.

## Source schema: cleaned measurement files

Five files `opgeschoonde data/meetwaarden/meetwaarden_2026-06.parquet` to `meetwaarden_2026-10.parquet`, read before building (evidence EV-F2-00-01). One row per signal, minute and statistic (long format).

| Column | Type | Meaning |
| --- | --- | --- |
| Naam | VARCHAR | Signal name (becomes dim_signal.signal_name). Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| tijd_utc | TIMESTAMPTZ_NS | Minute-end timestamp in UTC (key; becomes ts_utc). Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| tijd_lokaal | TIMESTAMPTZ_NS | The same instant labelled in Europe/Amsterdam local time (not used as key). Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| zone | VARCHAR | Zone name of the object. Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| object | VARCHAR | Object description. Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| systeem | VARCHAR | Building part code (T.nn). Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| tag | VARCHAR | Object tag (backup marker in the name, not in the tag). Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| grootheid | VARCHAR | Measured quantity. Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| type_meting | VARCHAR | Statistic: Value, Average, Min or Max. Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| Eenheid | VARCHAR | Unit. Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |
| Meting | DOUBLE | Reading (DOUBLE; can be empty). Months: 2026-06, 2026-07, 2026-08, 2026-09, 2026-10. |

## F1 tables (patched by F2 Part A where noted)

### dim_object

Grain: one logical source/dictionary object. Key: object_key. Rule: Union dictionary keys and observed event keys; choose lexicographic non-null dictionary attributes and expose source lineage.

| Column | Type | Meaning |
| --- | --- | --- |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| building_part | VARCHAR | Dictionary/source T.nn building code; do not infer tube from a numeric range. |
| tube | VARCHAR | Dictionary-derived1,2,platform,other; shared/technical building codes remain other. |
| zone | VARCHAR | Dictionary building-part location, falling back to observed object zone only for unmapped codes; technical rooms can have multiple functions. |
| system_code | VARCHAR | Installation-family prefix from tag code, linked to Systeemcodes. |
| tag_code | VARCHAR | Object tag without the trailing backup marker. |
| description | VARCHAR | Dictionary object description; conflicting candidates use lexicographic minimum, not an inferred physical meaning. |
| typical | VARCHAR | Dictionary reference equipment template. |
| kilometre | VARCHAR | Dictionary railway position; strings preserve source formatting. |
| plc | VARCHAR | Dictionary controller assignment; PLC means industrial control computer. |
| has_backup | BOOLEAN | At least one observed backup-copy row exists for this logical object. |
| in_master_list | BOOLEAN | Canonical object identity occurs in the dictionary master list. |
| in_rules | BOOLEAN | At least one exact normalised rule CIC matches this object; system value is any linked object. |
| first_seen_utc | TIMESTAMP WITH TIME ZONE | UTC instant for first seen. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| last_seen_utc | TIMESTAMP WITH TIME ZONE | UTC instant for last seen. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| logbook_rows_primary | BIGINT | Logbook source-row count with is_primary_for_analysis true. |
| object_class | VARCHAR | F1 patch P-03: first-match rule on description, typical and system code (rules in foundation_output/reports/f2_object_class_rules.csv). The seven F1 classes keep their rules; train detection objects are refined into train_standstill_detection, track_section, railway_signal and running_direction before the F1 train_detector fallback. |
| display_name_en | VARCHAR | F1 patch P-06 proposal: short plain-English object name from class, place (building part) and number; the tag code is appended in brackets only where needed to keep names unique. |

### dim_system

Grain: one system code. Key: system_code. Rule: Dictionary system name with proposed English gloss and counts of linked dimension objects.

| Column | Type | Meaning |
| --- | --- | --- |
| system_code | VARCHAR | Installation-family prefix from tag code, linked to Systeemcodes. |
| name_nl | VARCHAR | Original Dutch dictionary installation type. |
| name_en | VARCHAR | Proposed short English gloss; no authoritative terminology is claimed. |
| objects | BIGINT | Number of logical dimension objects for this system. |
| logbook_rows_primary | DOUBLE | Logbook source-row count with is_primary_for_analysis true. |
| in_rules | BOOLEAN | At least one exact normalised rule CIC matches this object; system value is any linked object. |

### dim_rule

Grain: one workbook rule row. Key: rule_id. Rule: Preserve the 50 workbook rows; exact normalised CIC matching, no guessed wildcard expansion.

| Column | Type | Meaning |
| --- | --- | --- |
| rule_id | VARCHAR | Stable identifier at the documented table grain, derived from source-row identity or deterministic ordered workbook/incident rows. |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| raw_cic_code | VARCHAR | Original structured CIC value from the rule workbook. |
| level | VARCHAR | Original IW or OAW rule level. |
| description | VARCHAR | Dictionary object description; conflicting candidates use lexicographic minimum, not an inferred physical meaning. |
| threshold_text | VARCHAR | Original structured workbook condition; no threshold value is silently selected. |
| matched_in_dim_object | BOOLEAN | Exact normalised rule object identity exists in dim_object. |

### dim_calendar

Grain: one Amsterdam calendar day. Key: local_date. Rule: Inclusive specified date range; factual303 days, no invented304th day.

| Column | Type | Meaning |
| --- | --- | --- |
| local_date | DATE | Amsterdam local calendar date, with DST respected. |
| window | VARCHAR | Amsterdam local-day phase: test_history_only, pre_commissioning_partial, commissioning, operational. |
| is_go_live | BOOLEAN | Calendar flag for go live, using the explicit Given date in the F1 specification. |
| is_strike | BOOLEAN | Calendar flag for strike, using the explicit Given date in the F1 specification. |
| is_clock_change | BOOLEAN | Calendar flag for clock change, using the explicit Given date in the F1 specification. |
| known_event_label | VARCHAR | Given official or other-team event label; no failure label is inferred. |
| known_event_provenance | VARCHAR | official ProRail versus unconfirmed other teams; empty when no known event is listed. |
| has_logbook | BOOLEAN | True when at least one source row exists for this stream/day. |
| has_test_history | BOOLEAN | True when at least one source row exists for this stream/day. |
| logbook_rows | BIGINT | Number of source rows for the named stream on this calendar day. |
| test_history_rows | BIGINT | Number of source rows for the named stream on this calendar day. |

### dim_priority_regime

Grain: one observed PLC system code. Key: system_code. Rule: First observed day whose entire remaining observed daily priority0/(0+12) tail stays below each threshold.

| Column | Type | Meaning |
| --- | --- | --- |
| system_code | VARCHAR | Installation-family prefix from tag code, linked to Systeemcodes. |
| switch_date_5pct | DATE | First observed local day whose remaining daily priority0 share stays below 5pct. No-data days do not establish persistence. |
| switch_date_1pct | DATE | First observed local day whose remaining daily priority0 share stays below 1pct. No-data days do not establish persistence. |
| switch_date_10pct | DATE | First observed local day whose remaining daily priority0 share stays below 10pct. No-data days do not establish persistence. |
| note | VARCHAR | Observed-data scope and default/sensitivity explanation. |

### fact_event

Grain: one source row, both streams. Key: event_id. Rule: Source projection, independent master signal-class lookup, 60-second nearest-primary fallback, approved failure flags.

| Column | Type | Meaning |
| --- | --- | --- |
| event_id | VARCHAR | stream plus colon plus zero-based Parquet source file_row_number; stable while source bytes are unchanged. |
| ts_utc | TIMESTAMP WITH TIME ZONE | UTC instant for ts. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| local_date | DATE | Amsterdam local calendar date, with DST respected. |
| window | VARCHAR | Amsterdam local-day phase: test_history_only, pre_commissioning_partial, commissioning, operational. |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| tag_dubbel | BOOLEAN | True for the backup PLC delivery, false for the original delivery (in fact_test_run: the copy of the start event). |
| is_primary_for_analysis | BOOLEAN | Original rows always retained; a backup is eligible only if no same logical object/message/class/direction original exists within inclusive60 seconds. |
| system_code | VARCHAR | Installation-family prefix from tag code, linked to Systeemcodes. |
| building_part | VARCHAR | Dictionary/source T.nn building code; do not infer tube from a numeric range. |
| zone | VARCHAR | Dictionary building-part location, falling back to observed object zone only for unmapped codes; technical rooms can have multiple functions. |
| melding | VARCHAR | Whitelisted dictionary-backed cleaned message; unknown text is suppressed with a stable hash. |
| klasse | VARCHAR | Source message class; case and original category are retained. |
| richting | VARCHAR | Source direction including original case; lowercase PLC and capitalised system formats remain distinct. |
| prioklasse | INTEGER | Original integer priority; no recoding of0,5,8 or12. |
| treinnummer | VARCHAR | Original structured train number, retained without treating routine traffic as a failure. |
| family_starts | BIGINT | Number of observed starts for this message hash and class across both streams. |
| family_ends | BIGINT | Number of observed ends for this message hash and class across both streams. |
| message_format | VARCHAR | plc for lowercase komt/gaat; system for Komt/Gaat; other otherwise. |
| master_class | VARCHAR | Unique object+normalised dictionary description generic class; ambiguous/missing mappings are unmapped. |
| is_train_routine | BOOLEAN | Routine CSA traffic/number state, excluding mapped alarm classes and priorities1-4. |
| is_test_message | BOOLEAN | The cleaned source message contains test, independently of whether it starts a run. |
| edge | INTEGER | 1 for comes, -1 for goes,0 otherwise, preserving format separately. |
| message_hash | VARCHAR | SHA-256 of cleaned message used internally for stable pairing and suppression. |
| source_file | VARCHAR | Repository-relative original Parquet filename for row lineage. |
| file_row_number | BIGINT | Zero-based original source Parquet row position, not a generated row order. |
| priority_regime | VARCHAR | before/after the system5% switch date, unknown if the date cannot be determined. |
| failure_strict_if_included | BOOLEAN | Strict predicate before the test-history exclusion; retained for sensitivity. |
| message_family | VARCHAR | Train number/routine and command/feedback precede pairing; text-only directions are pulse; binary comes/goes categories remain state-pair candidates even when one boundary is censored. Global start/end counts expose the Stage2 single-edge hypothesis without discarding unknown ends. |
| failure_strict | BOOLEAN | Count/flag of strict failure candidates according to this table grain; test history excluded. |
| failure_broad | BOOLEAN | Count/flag of broad failure candidates according to this table grain; test history excluded. |
| month | VARCHAR | Amsterdam calendar month formatted YYYY-MM; also the fact_event Parquet partition key. |
| stream | VARCHAR | logbook or testhistorie; testhistorie failure flags are false and its rows do not create state episodes. |

### fact_episode

Grain: one R1 interval for an eligible logbook state. Key: episode_id. Rule: Partition by logical object, backup, message hash and class; retain first consecutive start and pair next end.

| Column | Type | Meaning |
| --- | --- | --- |
| episode_id | VARCHAR | Stable identifier at the documented table grain, derived from source-row identity or deterministic ordered workbook/incident rows. |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| tag_dubbel | BOOLEAN | True for the backup PLC delivery, false for the original delivery (in fact_test_run: the copy of the start event). |
| is_primary_for_analysis | BOOLEAN | Original rows always retained; a backup is eligible only if no same logical object/message/class/direction original exists within inclusive60 seconds. |
| state | VARCHAR | Cleaned message naming the paired state. |
| classification_is_alarm | BOOLEAN | Broad failure predicate of the opening logbook event; only unflagged other_state starts are treated as no-alarm for long classification. |
| family_group | VARCHAR | pump_running, fan_running (F1 patch P-04: physical fan Ingeschakeld Rechtsom or Linksom, class actief), component_unavailable, storing, indicator_level or other_state. Indicator level includes the normal Geen actie state; other BI controls are other_state. |
| start_utc | TIMESTAMP WITH TIME ZONE | UTC instant for start. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| end_utc | TIMESTAMP WITH TIME ZONE | UTC instant for end. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| duration_s | DOUBLE | Elapsed UTC seconds for a closed episode; NULL for unknown end, with no duration cap. |
| end_status | VARCHAR | closed when a matching end exists, otherwise unknown_end. |
| start_event_id | VARCHAR | Stable fact_event reference for this boundary, NULL for an unobserved end. |
| end_event_id | VARCHAR | Stable fact_event reference for this boundary, NULL for an unobserved end. |
| duplicate_starts | BIGINT | Additional consecutive comes ignored while this state is already open. |
| window | VARCHAR | Amsterdam local-day phase: test_history_only, pre_commissioning_partial, commissioning, operational. |
| flicker | BOOLEAN | Closed duration below60 seconds; unknown duration is not assumed flicker. |
| long | BOOLEAN | Closed duration above604800 seconds; no cap is imposed. |
| long_class | VARCHAR | For long states: normal_state for Geen actie/other no-alarm states, missing_end_suspect for repeated comes, outage_candidate otherwise; not a confirmed physical outage. |
| direction | VARCHAR | F1 patch P-04: for fan_running episodes the rotation direction (clockwise for Ingeschakeld Rechtsom, anticlockwise for Ingeschakeld Linksom); NULL for other families. |

### fact_orphan_end_counts

Grain: one object/copy/message/class state key. Key: object_key, tag_dubbel, message_hash, klasse. Rule: Count ends without an open start, including repeated ends.

| Column | Type | Meaning |
| --- | --- | --- |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| tag_dubbel | BOOLEAN | True for the backup PLC delivery, false for the original delivery (in fact_test_run: the copy of the start event). |
| message_hash | VARCHAR | SHA-256 of cleaned message used internally for stable pairing and suppression. |
| klasse | VARCHAR | Source message class; case and original category are retained. |
| orphan_ends | BIGINT | Goes observations without an open state, including additional consecutive ends. |

### fact_incident

Grain: one maximal closed warning union per gap variant. Key: incident_id. Rule: Merge closed IW/expired/OAW intervals with gaps0/10/60/300 seconds; highest active level owns each time segment.

| Column | Type | Meaning |
| --- | --- | --- |
| incident_id | VARCHAR | Stable identifier at the documented table grain, derived from source-row identity or deterministic ordered workbook/incident rows. |
| gap_seconds | BIGINT | Incident union tolerance:0,10,60 or300; only10 is the default. |
| is_default | BOOLEAN | True for the10-second incident merge variant. |
| start_utc | TIMESTAMP WITH TIME ZONE | UTC instant for start. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| end_utc | TIMESTAMP WITH TIME ZONE | UTC instant for end. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| duration_h | DOUBLE | Incident elapsed UTC hours, including permitted merge gaps. |
| max_level | VARCHAR | Highest observed warning severity: IW then expired then OAW. |
| hours_iw | DOUBLE | Union hours whose highest active warning is IW; merged silent gaps contribute no warning-level hours. |
| hours_expired | DOUBLE | Union hours whose highest active warning is expired. |
| hours_oaw | DOUBLE | Union hours whose highest active warning is OAW. |
| indicators | VARCHAR | Semicolon-delimited logical indicators participating in the merged warning. |
| expiry_reached | BOOLEAN | At least one expired-period interval participates in this incident. |
| closure_reached | BOOLEAN | Positive elapsed OAW warning time occurs; this is a logged warning, not proof of a physical closure. |
| iw_to_expiry_h | DOUBLE | Elapsed hours between earliest IW start and earliest expired start in the incident, NULL if either is absent. |
| window | VARCHAR | Amsterdam local-day phase: test_history_only, pre_commissioning_partial, commissioning, operational. |
| flicker | BOOLEAN | Closed duration below60 seconds; unknown duration is not assumed flicker. |
| short | BOOLEAN | Closed incident duration below300 seconds. |

### fact_incident_unknown_end

Grain: one warning interval with unknown end. Key: episode_id. Rule: Unclosed warning levels, kept separate from finite incident unions.

| Column | Type | Meaning |
| --- | --- | --- |
| episode_id | VARCHAR | Stable identifier at the documented table grain, derived from source-row identity or deterministic ordered workbook/incident rows. |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| tag_dubbel | BOOLEAN | True for the backup PLC delivery, false for the original delivery (in fact_test_run: the copy of the start event). |
| is_primary_for_analysis | BOOLEAN | Original rows always retained; a backup is eligible only if no same logical object/message/class/direction original exists within inclusive60 seconds. |
| state | VARCHAR | Cleaned message naming the paired state. |
| classification_is_alarm | BOOLEAN | Broad failure predicate of the opening logbook event; only unflagged other_state starts are treated as no-alarm for long classification. |
| family_group | VARCHAR | pump_running, fan_running (F1 patch P-04: physical fan Ingeschakeld Rechtsom or Linksom, class actief), component_unavailable, storing, indicator_level or other_state. Indicator level includes the normal Geen actie state; other BI controls are other_state. |
| start_utc | TIMESTAMP WITH TIME ZONE | UTC instant for start. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| end_utc | TIMESTAMP WITH TIME ZONE | UTC instant for end. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| duration_s | DOUBLE | Elapsed UTC seconds for a closed episode; NULL for unknown end, with no duration cap. |
| end_status | VARCHAR | closed when a matching end exists, otherwise unknown_end. |
| start_event_id | VARCHAR | Stable fact_event reference for this boundary, NULL for an unobserved end. |
| end_event_id | VARCHAR | Stable fact_event reference for this boundary, NULL for an unobserved end. |
| duplicate_starts | BIGINT | Additional consecutive comes ignored while this state is already open. |
| window | VARCHAR | Amsterdam local-day phase: test_history_only, pre_commissioning_partial, commissioning, operational. |
| flicker | BOOLEAN | Closed duration below60 seconds; unknown duration is not assumed flicker. |
| long | BOOLEAN | Closed duration above604800 seconds; no cap is imposed. |
| long_class | VARCHAR | For long states: normal_state for Geen actie/other no-alarm states, missing_end_suspect for repeated comes, outage_candidate otherwise; not a confirmed physical outage. |
| level | VARCHAR | Original IW or OAW rule level. |

### link_incident_driver

Grain: one incident/candidate/relation. Key: incident_id, candidate_id, relation. Rule: F1 patch P-01: primary component-unavailable/storing intervals and strict events, excluding availability-indicator objects; match within 2 seconds, near within 60 seconds, or active_during for an interval episode that is open at the incident start (start before it and end after it or unknown).

| Column | Type | Meaning |
| --- | --- | --- |
| incident_id | VARCHAR | Stable identifier at the documented table grain, derived from source-row identity or deterministic ordered workbook/incident rows. |
| candidate_id | VARCHAR | Source episode_id or event_id for this deterministic temporal candidate. |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| object_class | VARCHAR | F1 patch P-03: first-match rule on description, typical and system code (rules in foundation_output/reports/f2_object_class_rules.csv). The seven F1 classes keep their rules; train detection objects are refined into train_standstill_detection, track_section, railway_signal and running_direction before the F1 train_detector fallback. |
| system_code | VARCHAR | Installation-family prefix from tag code, linked to Systeemcodes. |
| family_group | VARCHAR | pump_running, fan_running (F1 patch P-04: physical fan Ingeschakeld Rechtsom or Linksom, class actief), component_unavailable, storing, indicator_level or other_state. Indicator level includes the normal Geen actie state; other BI controls are other_state. |
| relation | VARCHAR | start_match/end_match within2 seconds, start_near/end_near within60 seconds, or active_during for an earlier overlapping state. |
| offset_s | DOUBLE | Signed component start minus incident start, or component end minus incident end for end relations. |
| in_rules | BOOLEAN | At least one exact normalised rule CIC matches this object; system value is any linked object. |
| rank_score | INTEGER | Hypothesis: start_match100,end_match90,start_near50,end_near40,active_during10. Page aggregates per object with an additional200 for both boundary matches; no causal meaning. |

### fact_test_run

Grain: one Test actief start (PLC or system format). Key: run_id. Rule: First eligible outcome before next same-object/copy start or cap. F1 patch P-02: PLC-format starts form the default scope; system-format starts without a PLC start within 5 seconds are added as extra runs with run_format system and in_default_scope false.

| Column | Type | Meaning |
| --- | --- | --- |
| run_id | VARCHAR | Stable identifier at the documented table grain, derived from source-row identity or deterministic ordered workbook/incident rows. |
| stream | VARCHAR | logbook or testhistorie; testhistorie failure flags are false and its rows do not create state episodes. |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| system_code | VARCHAR | Installation-family prefix from tag code, linked to Systeemcodes. |
| start_utc | TIMESTAMP WITH TIME ZONE | UTC instant for start. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| outcome | VARCHAR | Default2-hour outcome passed/failed/interrupted/none, before the next run. |
| outcome_utc | TIMESTAMP WITH TIME ZONE | UTC instant for outcome. NULL represents an unobserved boundary; clients should SET TimeZone=UTC. |
| minutes_to_outcome | DOUBLE | Elapsed minutes from start to default outcome; NULL when none. |
| outcome_cap_0_5h | VARCHAR | First outcome at30-minute cap, or none; source outcome label is retained in the variant. |
| outcome_cap_2h | VARCHAR | First outcome at default2-hour cap, or none. |
| outcome_cap_6h | VARCHAR | First outcome at6-hour cap, or none. |
| window | VARCHAR | Amsterdam local-day phase: test_history_only, pre_commissioning_partial, commissioning, operational. |
| is_primary_for_analysis | BOOLEAN | Original rows always retained; a backup is eligible only if no same logical object/message/class/direction original exists within inclusive60 seconds. |
| object_class | VARCHAR | F1 patch P-03: first-match rule on description, typical and system code (rules in foundation_output/reports/f2_object_class_rules.csv). The seven F1 classes keep their rules; train detection objects are refined into train_standstill_detection, track_section, railway_signal and running_direction before the F1 train_detector fallback. |
| run_format | VARCHAR | F1 patch P-02: plc for lowercase komt starts (default scope), system for capitalised Komt starts. |
| in_default_scope | BOOLEAN | F1 patch P-02: true for PLC-format runs, the default analysis scope; false for system-format extra runs. |
| tag_dubbel | BOOLEAN | True for the backup PLC delivery, false for the original delivery (in fact_test_run: the copy of the start event). |

### agg_daily_object

Grain: one local date and logical object, including NULL unmatched bucket. Key: local_date, object_key. Rule: Primary-analysis source rows and starts; clip closed intervals to Amsterdam midnight boundaries; unclosed hours remain unknown.

| Column | Type | Meaning |
| --- | --- | --- |
| local_date | DATE | Amsterdam local calendar date, with DST respected. |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| events_total | BIGINT | Count of source events from both streams eligible for primary analysis on this local day. |
| failure_strict | BIGINT | Count/flag of strict failure candidates according to this table grain; test history excluded. |
| failure_broad | BIGINT | Count/flag of broad failure candidates according to this table grain; test history excluded. |
| test_runs | BIGINT | Number of eligible test starts on the local day, both streams; F1 patch: default scope (PLC format) only. |
| test_failed | BIGINT | Number of eligible default-cap runs explicitly marked failed. |
| pump_running_starts | BIGINT | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| pump_running_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| pump_running_open_at_day_end | BIGINT | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| pump_running_flicker_count | BIGINT | Family episodes starting this day whose closed duration is below60 seconds. |
| fan_running_starts | BIGINT | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| fan_running_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| fan_running_open_at_day_end | BIGINT | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| fan_running_flicker_count | BIGINT | Family episodes starting this day whose closed duration is below60 seconds. |
| component_unavailable_starts | BIGINT | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| component_unavailable_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| component_unavailable_open_at_day_end | BIGINT | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| component_unavailable_flicker_count | BIGINT | Family episodes starting this day whose closed duration is below60 seconds. |
| storing_starts | BIGINT | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| storing_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| storing_open_at_day_end | BIGINT | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| storing_flicker_count | BIGINT | Family episodes starting this day whose closed duration is below60 seconds. |
| indicator_level_starts | BIGINT | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| indicator_level_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| indicator_level_open_at_day_end | BIGINT | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| indicator_level_flicker_count | BIGINT | Family episodes starting this day whose closed duration is below60 seconds. |
| other_state_starts | BIGINT | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| other_state_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| other_state_open_at_day_end | BIGINT | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| other_state_flicker_count | BIGINT | Family episodes starting this day whose closed duration is below60 seconds. |
| component_unavailable_hours | DOUBLE | Sum of closed component-unavailable intervals clipped to the day; overlaps between distinct states are not silently unioned. |

### agg_daily_system

Grain: one local date/system/tube. Key: local_date, system_code, tube. Rule: Sum object daily metrics through the unique object dimension.

| Column | Type | Meaning |
| --- | --- | --- |
| local_date | DATE | Amsterdam local calendar date, with DST respected. |
| system_code | VARCHAR | Installation-family prefix from tag code, linked to Systeemcodes. |
| tube | VARCHAR | Dictionary-derived1,2,platform,other; shared/technical building codes remain other. |
| events_total | DOUBLE | Count of source events from both streams eligible for primary analysis on this local day. |
| failure_strict | DOUBLE | Count/flag of strict failure candidates according to this table grain; test history excluded. |
| failure_broad | DOUBLE | Count/flag of broad failure candidates according to this table grain; test history excluded. |
| test_runs | DOUBLE | Number of eligible test starts on the local day, both streams; F1 patch: default scope (PLC format) only. |
| test_failed | DOUBLE | Number of eligible default-cap runs explicitly marked failed. |
| pump_running_starts | DOUBLE | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| pump_running_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| pump_running_open_at_day_end | DOUBLE | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| pump_running_flicker_count | DOUBLE | Family episodes starting this day whose closed duration is below60 seconds. |
| fan_running_starts | DOUBLE | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| fan_running_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| fan_running_open_at_day_end | DOUBLE | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| fan_running_flicker_count | DOUBLE | Family episodes starting this day whose closed duration is below60 seconds. |
| component_unavailable_starts | DOUBLE | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| component_unavailable_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| component_unavailable_open_at_day_end | DOUBLE | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| component_unavailable_flicker_count | DOUBLE | Family episodes starting this day whose closed duration is below60 seconds. |
| storing_starts | DOUBLE | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| storing_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| storing_open_at_day_end | DOUBLE | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| storing_flicker_count | DOUBLE | Family episodes starting this day whose closed duration is below60 seconds. |
| indicator_level_starts | DOUBLE | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| indicator_level_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| indicator_level_open_at_day_end | DOUBLE | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| indicator_level_flicker_count | DOUBLE | Family episodes starting this day whose closed duration is below60 seconds. |
| other_state_starts | DOUBLE | Primary-analysis R1 starts for this family on the local day; each episode contributes once. |
| other_state_closed_hours | DOUBLE | Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded. |
| other_state_open_at_day_end | DOUBLE | Count of primary-analysis family intervals still open at local day end, including unknown ends. |
| other_state_flicker_count | DOUBLE | Family episodes starting this day whose closed duration is below60 seconds. |
| component_unavailable_hours | DOUBLE | Sum of closed component-unavailable intervals clipped to the day; overlaps between distinct states are not silently unioned. |

### fact_unmatched_object

Grain: one unmatched object key and stream, including NULL key. Key: object_key, stream. Rule: Explicitly count source records lacking a matching logical object.

| Column | Type | Meaning |
| --- | --- | --- |
| object_key | VARCHAR | Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched. |
| stream | VARCHAR | logbook or testhistorie; testhistorie failure flags are false and its rows do not create state episodes. |
| rows | BIGINT | Source row count for this unmatched key/stream. |

### state_sequence_audit

Grain: one complete non-null-object logbook binary-state scope. Key: single row. Rule: R2 counts every start; R1 counts initial starts of consecutive runs; difference is ignored duplicate starts, before family exclusions.

| Column | Type | Meaning |
| --- | --- | --- |
| duplicate_starts | BIGINT | Additional consecutive comes ignored while this state is already open. |
| r2_starts | BIGINT | All observed binary start rows before collapsing repeats. |
| r1_starts | BIGINT | Start observations after collapsing consecutive repeated starts. |
| scope_note | VARCHAR | Explicit scope and exclusions of the sequence arithmetic. |

### Backup copies of patched F1 tables

dim_object_v1, fact_episode_v1, link_incident_driver_v1, fact_test_run_v1, agg_daily_object_v1 and agg_daily_system_v1 are the unpatched F1 tables (same columns and meanings as the F1 sections above, without display_name_en, direction, run_format, in_default_scope, tag_dubbel in fact_test_run, and fan_running columns).

## F2 measurement tables

### dim_signal

Grain: one measurement signal name (675, of which 9 backup copies). Key: signal_id. Rule: Distinct Naam over the five cleaned files; signal_id by sorted name; object_key as in F1; dictionary sheet Meetwaarden wins on quantity, unit and signal group.

Tests: KEY-dim_signal, R2-02, R2-10, R2-16, R2-18 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| signal_id | SMALLINT | Stable SMALLINT signal identifier assigned by sorted signal name (1 to 675). |
| signal_name | VARCHAR | Original measurement signal name (Naam) as delivered. |
| object_key | VARCHAR | F1 object identity *building=tag (tag without backup marker); joins to dim_object. |
| is_backup | BOOLEAN | True for a backup copy of a signal (asterisk after the tag in the name, delivered via the backup PLC). |
| primary_signal_id | SMALLINT | For a backup copy, the signal_id of the primary signal it duplicates; NULL otherwise. |
| system_code | VARCHAR | Installation family prefix of the tag (for example JLA ventilation); joins to dim_label system_code. |
| quantity | VARCHAR | Measured quantity (grootheid) from the dictionary sheet Meetwaarden. |
| unit | VARCHAR | Unit (Eenheid) as delivered; units that look inconsistent are kept and explained in dim_label. |
| signal_group | VARCHAR | stroom (electrical signals, 289) or niet-stroom (all other signals, 386), from the dictionary. |
| months_present | VARCHAR[] | Source months (YYYY-MM) in which the signal is delivered. |
| first_ts_utc | TIMESTAMP WITH TIME ZONE | First delivered (or observed) minute-end timestamp in UTC. |
| last_ts_utc | TIMESTAMP WITH TIME ZONE | Last delivered (or observed) minute-end timestamp in UTC. |
| statistics_present | STRUCT("month" VARCHAR, "statistics" VARCHAR)[] | Per source month, the statistics delivered for the signal (Average/Max/Min/Value). |
| plausible_low | DOUBLE | Proposed lowest plausible value for the quantity and unit. |
| plausible_high | DOUBLE | Proposed highest plausible value for the quantity and unit. |
| plausible_basis | VARCHAR | Basis of the proposed plausible range. |
| display_name_en | VARCHAR | Proposed plain-English name: object display name, quantity and unit. |
| short_name_en | VARCHAR | Proposed name of at most 30 characters for chart axes (T = tube, TR = technical room, P = platform, LHD = linear heat detector, TSD = train standstill detection, * = backup copy); descriptive words of the object part are dropped (numbers are kept) when the name would exceed 30 characters; short names can still repeat, so pair them with signal_id, and display_name_en is the full unique name. |
| in_dictionary | BOOLEAN | True when the signal name is listed in the dictionary sheet Meetwaarden. |

### fact_measurement

Grain: one signal and one minute (wide: the four statistics are columns). Key: signal_id, ts_utc. Rule: Lossless pivot of the long source rows (one row per signal, minute and statistic) month by month; readings are never deleted or imputed, only flagged in bit masks (1 Value, 2 Average, 4 Min, 8 Max). Stored as one Parquet folder per source month, sorted by signal_id and ts_utc.

Tests: KEY-fact_measurement, R2-03, R2-04, R2-05, R2-08 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| signal_id | SMALLINT | Stable SMALLINT signal identifier assigned by sorted signal name (1 to 675). |
| ts_utc | TIMESTAMP WITH TIME ZONE | Minute-end timestamp in UTC as in the source (a value at 12:01 covers 12:00 to 12:01). |
| interval_start_utc | TIMESTAMP WITH TIME ZONE | Start of the one-minute interval: ts_utc minus 1 minute (UTC). |
| local_date | DATE | Europe/Amsterdam calendar date of the interval start (for measurements) or local calendar date (F1 tables). |
| v_value | DOUBLE | Value statistic: last reading in the minute. |
| v_avg | DOUBLE | Average statistic of the minute. |
| v_min | DOUBLE | Min statistic of the minute. |
| v_max | DOUBLE | Max statistic of the minute. |
| present_mask | UTINYINT | Bit mask of statistics delivered for this minute (1 Value, 2 Average, 4 Min, 8 Max); 15 means all four. |
| null_mask | UTINYINT | Bit mask of statistics delivered without a value (empty reading). |
| placeholder_mask | UTINYINT | Bit mask of statistics equal to a value labelled placeholder for this signal in dim_placeholder. |
| suspect_mask | UTINYINT | Bit mask of statistics equal to a value labelled unknown for this signal in dim_placeholder. |
| out_of_range_mask | UTINYINT | Bit mask of non-empty, non-placeholder statistics outside the proposed plausible range of the signal. |
| is_backup | BOOLEAN | True for a backup copy of a signal (asterisk after the tag in the name, delivered via the backup PLC). |
| month | VARCHAR | Partition column: source month (fact_measurement) or month of local_date (coverage and hourly summaries), YYYY-MM. |

### fact_measurement_duplicates

Grain: one duplicate source row (signal, timestamp, statistic). Key: Naam, ts_utc, type_meting. Rule: Source rows whose key occurs more than once; empty when the key is unique (expected).

Tests: KEY-fact_measurement_duplicates, R2-03 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| Naam | VARCHAR | Original signal name of a duplicate source row. |
| ts_utc | TIMESTAMP WITH TIME ZONE | Minute-end timestamp in UTC as in the source (a value at 12:01 covers 12:00 to 12:01). |
| type_meting | VARCHAR | Original statistic name of a duplicate source row (Value, Average, Min, Max). |
| Meting | DOUBLE | Original reading of a duplicate source row. |
| month | VARCHAR | Partition column: source month (fact_measurement) or month of local_date (coverage and hourly summaries), YYYY-MM. |

### dim_placeholder

Grain: one signal and one suspicious value. Key: signal_id, value. Rule: Candidates: the fixed codes 327680, -1, 9999, 65535, 32767, -32768, 99999; values repeated exactly across 3 or more units (negative or at least 1000 in size); isolated extremes far outside the signal range. Label: placeholder (feeds placeholder_mask), unknown (feeds suspect_mask) or real.

Tests: KEY-dim_placeholder, R2-09 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| signal_id | SMALLINT | Stable SMALLINT signal identifier assigned by sorted signal name (1 to 675). |
| value | DOUBLE | The suspicious value (exact number). |
| rows | DOUBLE | Number of rows: source rows with the value (dim_placeholder) or minute rows in the window (measurement_window_index). |
| first_ts_utc | TIMESTAMP WITH TIME ZONE | First delivered (or observed) minute-end timestamp in UTC. |
| last_ts_utc | TIMESTAMP WITH TIME ZONE | Last delivered (or observed) minute-end timestamp in UTC. |
| in_all_statistics | BOOLEAN | True when the value occurs in all four statistics of the signal. |
| label | VARCHAR | placeholder (a code written when there is no real reading), real (a genuine reading) or unknown (cannot tell; flagged as suspect). |
| basis | VARCHAR | Plain-language reason for the label. |
| candidate_kind | VARCHAR | fixed (known code), repeated_across_units or isolated_extreme. |
| statistics | VARCHAR | Statistics in which the value occurs. |
| neighbour_rows | DOUBLE | Readings of the signal within plus or minus 1 of the value (excluding the value itself); a continuum suggests a real reading. |

### measurement_coverage

Grain: one signal and one local date (date of the interval start). Key: signal_id, local_date. Rule: Expected minutes are the one-minute slots of the delivered window that start on that date (1,440; 1,500 on 25 October; edge days and undelivered months documented in reason). System-wide missing minutes are absent for every delivered signal.

Tests: KEY-measurement_coverage, R2-06, R2-07, R2-12 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| signal_id | SMALLINT | Stable SMALLINT signal identifier assigned by sorted signal name (1 to 675). |
| local_date | DATE | Europe/Amsterdam calendar date of the interval start (for measurements) or local calendar date (F1 tables). |
| expected_minutes | BIGINT | Minute slots of the delivered window starting on the local date; 0 when the signal was not delivered. |
| observed_minutes | BIGINT | Minutes present in fact_measurement for the signal and date. |
| system_wide_missing_minutes | BIGINT | Expected minutes that are absent for every delivered signal (for example 8 per day in June to August). |
| other_missing_minutes | BIGINT | Expected minutes missing for this signal only: expected minus observed minus system-wide missing. |
| null_minutes | BIGINT | Minutes with at least one empty statistic. |
| placeholder_minutes | BIGINT | Minutes with at least one placeholder statistic. |
| suspect_minutes | BIGINT | Minutes with at least one suspect statistic. |
| out_of_range_minutes | BIGINT | Minutes with at least one out-of-range statistic. |
| reason | VARCHAR | Explanation when expected minutes differ from 1,440 or the signal was not delivered. |
| month | VARCHAR | Partition column: source month (fact_measurement) or month of local_date (coverage and hourly summaries), YYYY-MM. |

### agg_signal_hourly

Grain: one signal and one UTC hour of the interval start. Key: signal_id, hour_start_utc. Rule: From fact_measurement: min is the lowest valid Min, max the highest valid Max, mean the mean of valid Average, last the Value of the last valid minute. Valid means present, not null and not labelled placeholder for the statistic used. Partitioned by month of local_date.

Tests: KEY-agg_signal_hourly, R2-11 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| signal_id | SMALLINT | Stable SMALLINT signal identifier assigned by sorted signal name (1 to 675). |
| hour_start_utc | TIMESTAMP WITH TIME ZONE | UTC hour of the interval start. |
| hour_start_local | TIMESTAMP | The same hour in Europe/Amsterdam local time (the repeated hour on 25 October appears twice). |
| local_date | DATE | Europe/Amsterdam calendar date of the interval start (for measurements) or local calendar date (F1 tables). |
| n_observed | BIGINT | Minutes present in the period. |
| n_valid | BIGINT | Minutes whose Average statistic is present, not empty and not a placeholder (the basis of mean). |
| n_null | BIGINT | Minutes with at least one empty statistic. |
| n_placeholder | BIGINT | Minutes with at least one placeholder statistic. |
| n_suspect | BIGINT | Minutes with at least one suspect statistic (included in the summaries). |
| n_out_of_range | BIGINT | Minutes with at least one out-of-range statistic (included in the summaries). |
| min | DOUBLE | Lowest valid minute Min in the period. |
| max | DOUBLE | Highest valid minute Max in the period. |
| mean | DOUBLE | Mean of valid minute Average values in the period. |
| last | DOUBLE | Value statistic of the last minute with a valid Value in the period. |
| std_avg | DOUBLE | Sample standard deviation of valid minute Average values in the period. |
| month | VARCHAR | Partition column: source month (fact_measurement) or month of local_date (coverage and hourly summaries), YYYY-MM. |

### agg_signal_daily

Grain: one signal and one local date. Key: signal_id, local_date. Rule: Same rules as agg_signal_hourly, computed directly from fact_measurement (never by averaging hourly means).

Tests: KEY-agg_signal_daily, R2-11 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| signal_id | SMALLINT | Stable SMALLINT signal identifier assigned by sorted signal name (1 to 675). |
| local_date | DATE | Europe/Amsterdam calendar date of the interval start (for measurements) or local calendar date (F1 tables). |
| n_observed | BIGINT | Minutes present in the period. |
| n_valid | BIGINT | Minutes whose Average statistic is present, not empty and not a placeholder (the basis of mean). |
| n_null | BIGINT | Minutes with at least one empty statistic. |
| n_placeholder | BIGINT | Minutes with at least one placeholder statistic. |
| n_suspect | BIGINT | Minutes with at least one suspect statistic (included in the summaries). |
| n_out_of_range | BIGINT | Minutes with at least one out-of-range statistic (included in the summaries). |
| min | DOUBLE | Lowest valid minute Min in the period. |
| max | DOUBLE | Highest valid minute Max in the period. |
| mean | DOUBLE | Mean of valid minute Average values in the period. |
| last | DOUBLE | Value statistic of the last minute with a valid Value in the period. |
| std_avg | DOUBLE | Sample standard deviation of valid minute Average values in the period. |

### measurement_window

Grain: one window, signal and minute. Key: window_id, signal_id, ts_utc. Rule: Pre-cut minute rows (all fact_measurement columns and flags) for October fan tests, operational incidents (top 3 drivers after P-01), the 15 July power loss and 20 sampled fan runs. Rows whose ts_utc lies in [start_utc, end_utc].

Tests: KEY-measurement_window, R2-13, R2-14, R2-15 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| window_id | VARCHAR | Window identifier: window_type, anchor and, for incidents over 24 hours, :start or :end. |
| window_type | VARCHAR | test_run, incident, outage_15jul or fan_run. |
| anchor_id | VARCHAR | Anchor of the window: run_id, incident_id, episode_id or the outage label. |
| object_key | VARCHAR | F1 object identity *building=tag (tag without backup marker); joins to dim_object. |
| signal_id | SMALLINT | Stable SMALLINT signal identifier assigned by sorted signal name (1 to 675). |
| ts_utc | TIMESTAMP WITH TIME ZONE | Minute-end timestamp in UTC as in the source (a value at 12:01 covers 12:00 to 12:01). |
| interval_start_utc | TIMESTAMP WITH TIME ZONE | Start of the one-minute interval: ts_utc minus 1 minute (UTC). |
| local_date | DATE | Europe/Amsterdam calendar date of the interval start (for measurements) or local calendar date (F1 tables). |
| v_value | DOUBLE | Value statistic: last reading in the minute. |
| v_avg | DOUBLE | Average statistic of the minute. |
| v_min | DOUBLE | Min statistic of the minute. |
| v_max | DOUBLE | Max statistic of the minute. |
| present_mask | UTINYINT | Bit mask of statistics delivered for this minute (1 Value, 2 Average, 4 Min, 8 Max); 15 means all four. |
| null_mask | UTINYINT | Bit mask of statistics delivered without a value (empty reading). |
| placeholder_mask | UTINYINT | Bit mask of statistics equal to a value labelled placeholder for this signal in dim_placeholder. |
| suspect_mask | UTINYINT | Bit mask of statistics equal to a value labelled unknown for this signal in dim_placeholder. |
| out_of_range_mask | UTINYINT | Bit mask of non-empty, non-placeholder statistics outside the proposed plausible range of the signal. |
| is_backup | BOOLEAN | True for a backup copy of a signal (asterisk after the tag in the name, delivered via the backup PLC). |
| month | VARCHAR | Partition column: source month (fact_measurement) or month of local_date (coverage and hourly summaries), YYYY-MM. |

### measurement_window_index

Grain: one window. Key: window_id. Rule: Header per window: anchor, time range, number of objects, signals and rows (windows without signals are kept with 0 rows).

Tests: KEY-measurement_window_index, R2-13, R2-14, R2-15 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| window_id | VARCHAR | Window identifier: window_type, anchor and, for incidents over 24 hours, :start or :end. |
| window_type | VARCHAR | test_run, incident, outage_15jul or fan_run. |
| anchor_id | VARCHAR | Anchor of the window: run_id, incident_id, episode_id or the outage label. |
| start_utc | TIMESTAMP WITH TIME ZONE | Window start (UTC, inclusive) in measurement_window_index; elsewhere the UTC start instant. |
| end_utc | TIMESTAMP WITH TIME ZONE | Window end (UTC, inclusive) in measurement_window_index; elsewhere the UTC end instant. |
| objects | BIGINT | Number of objects whose signals were requested for the window. |
| signals | BIGINT | Number of signals with minute rows in the window. |
| rows | BIGINT | Number of rows: source rows with the value (dim_placeholder) or minute rows in the window (measurement_window_index). |

### dim_label

Grain: one label type and one raw value. Key: label_type, raw_value. Rule: Plain-English labels, short labels (at most 25 characters) and one-sentence explanations for system codes, object classes, quantities, units, messages (all fact_episode states plus the top 100 fact_event messages), classes, directions, family groups, windows, building parts, zones and window types. Translations are proposals.

Tests: KEY-dim_label, R2-17 in foundation/tests/run_all.py (via f2_checks.py).

| Column | Type | Meaning |
| --- | --- | --- |
| label_type | VARCHAR | Kind of code being labelled (system_code, object_class, quantity, unit, melding, klasse, richting, family_group, window, building_part, zone, window_type). |
| raw_value | VARCHAR | The code or Dutch text exactly as in the data. |
| label_en | VARCHAR | Proposed English label. |
| short_label_en | VARCHAR | Proposed short label of at most 25 characters. |
| explanation_en | VARCHAR | One plain sentence for chart tooltips and annotations. |
| source | VARCHAR | dictionary (text from the dictionary workbook) or proposal (translation by the producer). |
