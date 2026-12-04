# F1: ProRail Data Challenge 2026, foundation part 1 (events side)

## 1. Context and goal
We analyse data from the Best railway tunnel (BETTL) for a ProRail data challenge. Earlier rounds investigated and corrected the data: Stage 2 (./profile_output/stage2/) and F-00 (./profile_output/f00/, scripts in ./profile_scripts/f00/, including reconcile.py). F1 builds the first part of the foundation: clean, joined, tested tables for the event side (logbook, test history, reference data). F2 (measurements) comes later and will reuse dim_object and dim_calendar, so keep their names and keys stable.
The foundation is data engineering, not analysis: no prediction models, no causal claims, no interpretation beyond the documented rules. Rebuild everything from the source data; Stage 2 and F-00 outputs are references for checking, not inputs to copy (123 of 125 Stage 2 CSVs could not be validated).
The reader has a data and AI background but no railway knowledge. Explain railway terms in one plain sentence at first use.

## 2. Domain primer (the dictionary workbook wins on conflict; record conflicts)
- Two tunnel tubes: tube 1 west and tube 2 east. Building part T.00 is the platform area, T.10 the main code of tube 1, T.20 of tube 2; other T.nn codes exist (for example T.81 north pump cellar PK-N, T.95 south pump cellar PK-Z). Derive tube and zone for every building part from the dictionary sheets Bouwdelen and Bouwdeelcodes; do not invent mappings.
- The logbook is the control system's event diary. richting komt means a state begins, gaat means it ends.
- Message formats: PLC format (richting lowercase komt or gaat; klasse such as actief, niet actief); system format (richting capitalised Komt or Gaat; klasse such as Storing (fault), Kwiteren (acknowledge), Commando (command), Terugmelding (feedback)); other (richting such as tekst, On, Off, Aanbrengen, Wissen).
- Priorities: documented 1 alarm, 2 critical failure, 3 pre-alarm, 4 failure, 9 note, 12 other. In the data 9 never occurs; 0, 5 and 8 occur. For PLC-format messages the master list class maps to priority (A to 1 in 94.2%, S to 4 in 98.7%, kS to 2 in 86.3%, vA to 3 in 100%). Plain messages (class M) carry priority 0 before a switch date and 12 after it; for most systems the switch was on 3 September 2026.
- Availability indicator (Beschik. Indicator, tag BI) at T.00, T.10 and T.20, with levels IW ("Direct herstel < 36 uur", repair within 36 hours), expired repair period ("Herstelperiode verlopen", exactly 36 hours after IW start), OAW ("Sluiten tunnelbuis", close the tube) and no action ("Geen actie", the normal state).
- Fans: each tube has 16 physical fans (Tunnelventilator, JLA...JL01 to JL16) plus one collective ventilation system object (Tunnelventilatie, JLA100 or JLA200).
- Drainage pumps: 6 physical pumps (Vloeistofafvoerpomp 1 to 3) in the north cellar (T.81, JPA600) and the south cellar (T.95, JPA700). The running state is the PLC message In with klasse actief.
- Backup PLC copies: safety-critical objects send their states twice; tag_dubbel = true marks the backup copy.
- Windows (local calendar days, Europe/Amsterdam): before 1 Jun 2026 only the test history exists (test_history_only); 1 Jun is a partial first logbook day (pre_commissioning_partial, from about 14:45 local); 2 to 7 Jun is commissioning; 8 Jun (go-live) to 27 Oct is operational.
- Known dates: official (ProRail): 8 Jun go-live, 15 Jul mains power loss to both UPSs (warning from 18:01 UTC for about 18.4 hours), 9 Sep strike, 25 Oct clock change. Reported by other teams, unconfirmed: 4 Aug, 3 Sep, 23 Sep, 25 Sep, 26 Sep, 1 Oct, 2 Oct.

## 3. Hard rules
- Source data is read-only. Never modify, move or delete anything under data/. Never overwrite Stage 2 or F-00 outputs.
- Write code to ./foundation/ (src/, sql/, tests/) and outputs to ./foundation_output/ (tables/, reports/, verification/). Add foundation_output/ to .gitignore if missing.
- Never use em dashes (the long dash character) in anything you write.
- The data is confidential and only for this challenge. Run locally. Never upload data. Never print or store raw (uncleaned) text, RVO free text, person names or initials. The Notion page may contain derived tables and at most 5 extract rows per claim; dimension tables built from the dictionary may be shown as samples.
- Use DuckDB on the Parquet files. No full tables in pandas, no import into SQLite. Use filename and file_row_number as source row keys.
- Check cores, RAM and disk first; set DuckDB memory_limit to about 60% of RAM, threads to the core count, temp_directory to a folder with space. Report the settings.
- No network calls except installing Python packages and publishing to Notion.
- Do not commit data or outputs. Commit code only if the user explicitly asks in this session.
- Parameters: store variants where listed; do not silently pick final values. Mark defaults as defaults.
- If a query runs longer than about 10 minutes, stop, record it, and use a documented alternative.

## 4. Inputs
ROOT is the folder "Data Challenge - Spoortunnel Best" under data/.
- ROOT/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet (cleaned logbook, 10,192,491 rows)
- ROOT/opgeschoonde data/logboek/testhistorie.parquet (cleaned test history, 2,441,360 rows)
- ROOT/Signaalwoordenboek BETTL - v4.xlsx (sheets Bouwdelen, Bouwdeelcodes, Systeemcodes, Signalenoverzicht ProRail, Logboek objecten, Logboek meldingen)
- data/Prorail Q&A 1/Bttl - IW-OAW  overzicht - 12-11-2026.xlsx (50 escalation rules)
- For rules and reference values only: ./profile_output/f00/ and ./profile_scripts/f00/ (reconcile.py, failure definitions, test-run logic, indicator pairing model), ./profile_output/stage2/s2_04_a_message_families.csv (message family rules: recompute, do not copy).
Out of scope: measurements (F2), raw files, RVO workbook.

## 5. Approved decisions
1. Test history goes into fact_event with stream = testhistorie, but it is excluded from failure counts and episodes by default.
2. Backup rule: keep all rows. is_primary_for_analysis = true for primary rows, and for a backup row only when no primary row with the same object_key, melding, klasse and richting exists within 60 seconds.
3. Train occupancy: keep train routine and train number events in fact_event (flagged), but build no episodes for them.
4. Indicator model: pairing only (each level is its own komt and gaat pair). The ladder model is dropped.
5. Incidents: store merge variants of 0, 10, 60 and 300 seconds; the default is 10 seconds. Keep all incidents; flag flicker (under 60 seconds) and short (under 300 seconds).
6. Long states: no duration cap. Flag episodes longer than 7 days and classify them (section 7, F1-06).
7. F1 now, F2 later.
8. link_incident_driver is a deterministic link table; its interpretation belongs to EDA.
9. Failure definitions (from F-00, defaults): strict = PLC format, richting komt, prioklasse 1 to 4. Broad = strict, plus any komt in either format whose master list class is A, kS, vA or S, plus klasse Storing with richting Komt, plus component Niet beschikbaar starts; train routine and train number messages excluded, train detection faults kept.

## 6. Working method (mandatory)
6.1 Traceability. In ./foundation_output/reports/ keep coverage_matrix.csv (one row per requirement F1-01 to F1-11 and per reference check R-01 to R-30 in section 8; columns requirement_id, text, outputs, evidence_ids, status, confidence, manual_verification), evidence_register.csv (with saved queries in ./foundation/sql/ named by evidence ID), claims.csv (every claim on the results page states a result with a number, has a claim ID, a label Given, Established, Supported, Hypothesis or Question, and evidence IDs), assumptions.csv. Status vocabulary: Established, Supported, Inconclusive, Contradicted, Not testable, Not done. No row may stay Not started.
6.2 Tests. Extend reconcile.py into ./foundation/tests/run_all.py: row totals, key uniqueness, referential integrity (every object_key in fact tables exists in dim_object or is listed as unmatched), sum-to-total checks between fact and aggregate tables, every reference check in section 8, ID uniqueness. It exits non-zero on failure.
6.3 Independent recomputation. Every headline number in the Summary is computed twice by two independent paths that do not share join logic; both values are recorded.
6.4 Producer and verifier loop.
- Producer: builds the tables and the draft results page (./foundation_output/reports/results_page_draft.md).
- Verifier: a separate reviewer with a fresh context (a subagent if your tool supports one, otherwise a separate session) that receives only this prompt, the outputs and the checklist below, not the producer's reasoning. Checklist: (a) run run_all.py; (b) check every reference value in section 8; (c) 10 random spot checks: pick random events, episodes, incidents and test runs and recompute them from the source with an independent query; (d) every table column is documented in the data dictionary; (e) the draft page contains every item of the results contract in section 10 with real numbers; (f) privacy rules; (g) search all written files for the em dash character (U+2014).
- Every finding goes to ./foundation_output/verification/issue_log.csv (issue_id, loop, check, severity, description, fix, status). The producer fixes; the verifier re-checks. Maximum 3 loops. Publish only after the loop ends. Issues still open after 3 loops are listed on the page as open, never silently passed.

## 7. Tables to build
Store every table as Parquet in ./foundation_output/tables/ (partition fact_event by stream and month) and create views for all of them in ./foundation_output/bettl_f1.duckdb. Write ./foundation/README.md as the data dictionary: for every table its grain, key, every column with type and meaning, the rule that produces it, and the tests that cover it.

F1-01 dim_object. Grain: one logical object. Sources: the master list (Signalenoverzicht ProRail) and every object key observed in the logbook and test history. Key object_key = "*" + building part code + "=" + tag code without backup marker (the F-00 format, for example *T.81=JPA600-JP001). Columns: object_key, building_part, tube (1, 2, platform, other; from the dictionary), zone, system_code, tag_code, description (master list object description), typical, object_class (physical_fan, ventilation_system, drainage_pump, availability_indicator, train_detector, public_address, other; document the rule, based on typical and description), kilometre, plc, has_backup, in_master_list, in_rules, first_seen_utc, last_seen_utc, logbook_rows_primary.
F1-02 dim_system. Grain: system code. Columns: system_code, name_nl (dictionary Systeemcodes), name_en (short plain English gloss, labelled as a proposal), objects, logbook_rows_primary, in_rules.
F1-03 dim_rule. Grain: one IW-OAW workbook row (50). Columns: rule_id, object_key (normalised), raw CIC code, level (IW or OAW), description, threshold text, matched_in_dim_object.
F1-04 dim_calendar. Grain: local day from 2025-12-29 to 2026-10-27. Columns: local_date, window (section 2), is_go_live, is_strike, is_clock_change, known_event_label, known_event_provenance, has_logbook, has_test_history, logbook_rows, test_history_rows.
F1-05 dim_priority_regime. Grain: system code. Recompute the switch date of PLC-format priority 0 to 12 (first day after which the priority 0 share of 0 and 12 stays below 5%, with 1% and 10% as sensitivity). Columns: system_code, switch_date_5pct, switch_date_1pct, switch_date_10pct, note.
F1-06 fact_event. Grain: one source row of the cleaned logbook or test history. Columns: event_id (stream + ":" + file_row_number), stream, ts_utc, local_date, window, object_key, tag_dubbel, is_primary_for_analysis, system_code, building_part, zone, melding, klasse, richting, prioklasse, treinnummer, message_format (plc, system, other), master_class (A, kS, vA, S, M, unmapped; mapping method from Stage 2 S2-01.c, recomputed and documented), message_family (strict_pair, pulse, command, feedback, train_number, train_routine, other; rules recomputed from the Stage 2 family logic and documented), is_train_routine, is_test_message, failure_strict, failure_broad (decision 9; always false for stream testhistorie by default, with the would-be value stored in failure_strict_if_included), priority_regime (before or after the switch date of its system).
F1-07 fact_episode. Grain: one R1 state interval, logbook only, all strict_pair families except train routine and train number. State key: object_key, tag_dubbel, melding, klasse. R1: a komt opens the state; a duplicate komt while open is ignored (count it in duplicate_starts); the next gaat closes it; a gaat without an open state is discarded (count these per state key in a separate table fact_orphan_end_counts). Columns: episode_id, object_key, tag_dubbel, is_primary_for_analysis, state (melding), family_group (pump_running, component_unavailable, storing, indicator_level, other_state), start_utc, end_utc, duration_s, end_status (closed, unknown_end), start_event_id, end_event_id, duplicate_starts, flicker (under 60 seconds), long (over 7 days), long_class (normal_state for indicator Geen actie and other no-alarm states; missing_end_suspect when another komt of the same state appears inside the interval in the raw sequence; outage_candidate otherwise), window (of the start).
F1-08 fact_incident. Grain: one merged warning per merge variant. Build from indicator_level episodes at T.00, T.10 and T.20 with level IW or higher (closed episodes only; list unknown-end episodes separately in fact_incident_unknown_end). An incident is a maximal period in which at least one indicator is at IW or higher, merging gaps up to gap_seconds. Columns: incident_id, gap_seconds (0, 10, 60, 300), is_default (gap 10), start_utc, end_utc, duration_h, max_level, hours_iw, hours_expired, hours_oaw, indicators, expiry_reached, closure_reached, iw_to_expiry_h, window, flicker, short.
F1-09 link_incident_driver. Grain: incident (default variant) by candidate component. Candidates: component_unavailable and storing episodes (primary for analysis) and strict failure events. Relations: start_match (component episode or event starts within 2 seconds of the incident start), end_match (component episode ends within 2 seconds of the incident end), start_near and end_near (within 60 seconds), active_during (component episode started before the incident and overlaps it). Columns: incident_id, object_key, object_class, system_code, family_group, relation, offset_s, in_rules, rank_score. rank_score is a documented proposal (for example both start and end match first, then start match, end match, near matches, active_during), labelled Hypothesis.
F1-10 fact_test_run. Grain: one test run, logbook and test history. Start: Test actief start (PLC komt); outcome: the first Test geslaagd (passed), Test niet geslaagd (not passed) or Test onderbroken (interrupted) start for the same object before the next run or the cap. Columns: run_id, stream, object_key, object_class, system_code, start_utc, outcome (passed, failed, interrupted, none), outcome_utc, minutes_to_outcome, outcome_cap_0_5h, outcome_cap_2h (default), outcome_cap_6h, window, is_primary_for_analysis.
F1-11 agg_daily_object and agg_daily_system. Grain: local day by object (primary for analysis only), and local day by system code and tube. Columns: events_total, failure_strict, failure_broad, test_runs, test_failed, and per family_group: starts, closed_hours (clipped to the local day), open_at_day_end, flicker_count; plus component_unavailable_hours.

## 8. Reference checks (expected values; each is a coverage row and a test)
- R-01 fact_event rows: logbook 10,192,491; test history 2,441,360.
- R-02 logbook rows per prioklasse: 0: 3,696,682; 1: 1,756; 2: 2,976; 3: 1,621; 4: 27,305; 5: 8; 8: 99; 12: 6,462,044; 9: 0.
- R-03 event_id unique.
- R-04 failure_strict is a subset of failure_broad.
- R-05 operational window, logbook, including backup rows: strict 4,190, broad 14,432. Also report the primary-for-analysis counts (no expected value).
- R-06 commissioning window (2 to 7 Jun), including backup rows: strict 10,891, broad 50,819.
- R-07 master list coverage of logbook rows: about 96.1% (report the exact value).
- R-08 dim_object: 32 physical fans (16 per tube) and 2 ventilation system objects.
- R-09 dim_object: 6 drainage pumps, 3 north (T.81) and 3 south (T.95), with pump numbers 1 to 3.
- R-10 dim_rule: 50 rows; list unmatched rows.
- R-11 dim_priority_regime: switch date 2026-09-03 for CSA, CUA, EKC, EKE, EUE, JLA, JLB, JPA, SCA and SMC.
- R-12 indicator_level episodes: 319, of which 9 have unknown end.
- R-13 pump_running starts (primary): north pump 3: 14,452 starts and about 238.0 closed run hours; south pump 3: 10,189 starts and about 104.4 hours; pumps 1 and 2 ran only in June (north 8 and 8 starts, south 3 and 11).
- R-14 pump starts on 25 Oct: north 246, south 383 (all pumps, primary).
- R-15 episodes longer than 7 days in the groups component_unavailable and indicator_level: 36 (21 component_unavailable including 3 backup rows, 15 indicator_level), and every indicator Geen actie episode is classified normal_state.
- R-16 fact_incident counts (closed only), full period and operational window: gap 0: 47 and 39; gap 10: 39 and 32; gap 60: 32 and 28; gap 300: 28 and 24. Excluding incidents under 60 seconds, gap 10: 23 and 18. Excluding under 300 seconds, gap 10: 12 and 9.
- R-17 reference incidents within 0.1 hours: 15 Jul from 18:01 UTC, 18.44 hours; 4 Aug from 06:01 UTC, 7.85 hours; 26 Sep from 08:19 UTC, 92.62 hours with expiry reached after 36.00 hours; 2 Oct from 11:32 UTC, 480.70 hours with expiry reached after 36.00 hours. No closure reached in the operational window lasting more than 15 seconds.
- R-18 link_incident_driver: the 2 Oct incident has *T.92=PJA000EA01 with both start_match and end_match.
- R-19 link_incident_driver: the 23 Aug incident ending at about 02:54 UTC has an end_match with *T.95=SGA000JP01.
- R-20 fact_test_run, primary, 2 hour cap: logbook 465 runs, test history 83 runs.
- R-21 October test runs: 33 runs; 28 passed, 3 failed (*T.10=JLA100JL02, *T.10=JLA100JL15, *T.20=JLA200JL13), 2 without outcome (the system objects *T.10=JLA100 and *T.20=JLA200); *T.10=JLA100JL14 has no October run. Outer fans JL01 and JL16 take about 5 minutes, others about 10.
- R-22 sum-to-total: agg_daily_object sums equal fact_event and fact_episode totals (failure counts, starts, hours).
- R-23 referential integrity: every object_key in fact tables exists in dim_object or appears in the unmatched list.
- R-24 dim_calendar: one row per day, 304 rows (2025-12-29 to 2026-10-27).
- R-25 claim and evidence IDs unique; every cited evidence ID exists.
- R-26 no em dash characters in written files.
- R-27 every column of every table is documented in ./foundation/README.md.
- R-28 the verifier spot checks (10) all pass, or failures are listed.
- R-29 duplicate_starts total over all logbook state keys equals the R2 minus R1 difference observed in Stage 2 (51,625) if computed over the same scope; explain any scope difference.
- R-30 every item of the results contract (section 10) is present on the page.
If an observed value differs from an expected value, do not adjust the code to force a match: investigate, explain the cause in the issue log, and report it on the page.

## 9. Output layout
- ./foundation/src/, ./foundation/sql/ (saved queries named by evidence ID), ./foundation/tests/run_all.py, ./foundation/README.md (data dictionary and exact re-run commands).
- ./foundation_output/tables/*.parquet, ./foundation_output/bettl_f1.duckdb (views), ./foundation_output/reports/ (coverage_matrix.csv, evidence_register.csv, claims.csv, assumptions.csv, results_page_draft.md), ./foundation_output/verification/ (issue_log.csv, spot_checks.csv, loop_log.csv).

## 10. Results contract: what the Notion page must contain
Create exactly ONE new page in the Notion database "Library" (database URL: <internal Notion link>, data source: <internal Notion data source>; the only property is Name). Title: "F1 results: ProRail foundation events side, <YYYY-MM-DD>". Every embedded table has at most 60 rows. Sections, in this order:
1. Summary: at most 12 bullets, each with numbers: table row counts; master list coverage; operational strict and broad failure counts (with backup and primary-only); incident counts at the default variant (all, at least 60 seconds, at least 300 seconds); for each of the 4 reference incidents its top driver; pump totals; October test outcome; long episodes by class; verifier loops and open issues.
2. Table inventory: table, grain, rows, columns, tests passed, tests failed.
3. Reference checks: every R-01 to R-30 with expected, observed, pass.
4. Dimension samples: dim_object (7 rows: two physical fans from different tubes, one ventilation system object, one drainage pump, one availability indicator, *T.92=PJA000EA01, *T.95=SGA000JP01); dim_system (top 10 by logbook rows); dim_rule (5 rows); dim_calendar (rows for 1 Jun, 7 Jun, 8 Jun, 3 Sep, 9 Sep, 25 Oct); dim_priority_regime (all rows).
5. Incidents: all incidents in the operational window at the default variant with duration of at least 60 seconds: start (local and UTC), duration in hours, max level, indicators, expiry reached, closure reached, and the top 3 drivers (object_key, object description, relation, offset in seconds).
6. Driver summary: per system code, the number of incidents in which it has a start_match or end_match.
7. Pumps: per cellar and pump: starts, closed run hours, median run seconds, maximum starts in one day and its date; and starts per month per cellar.
8. Test runs: every October run (object, start local, outcome, minutes to outcome); and monthly runs per system code and outcome for both streams.
9. Long episodes: every episode over 7 days in the component_unavailable and indicator_level groups (object, description, state, start, end, days, long_class), and counts by long_class for all groups.
10. Failure counts: per month, variant (strict, broad) and primary-only versus including backup; and the top 15 system codes in the operational window for strict and broad.
11. Coverage matrix with status counts.
12. Verification loop log: per loop, issues found, fixed, remaining; and the spot check results.
13. Open issues and deviations from this prompt.
14. Decisions applied and assumptions.
15. Appendix: glossary (label Given), data dictionary location, file paths and re-run commands.
Only create a new page; never edit or delete existing pages. If you have no Notion access, save the page as ./foundation_output/reports/notion_page.md and say so.

## 11. Repository guidance
AGENTS.md: if it lacks them, APPEND these three sections at the end without changing anything else, and show the appended text on the page (section 14):

--- BEGIN APPEND ---
## Traceability and coverage (habit for every round)
- Before starting a task, create a coverage matrix with one row per requirement (ID, input, method, output, evidence IDs, status, confidence, manual verification). Complete it at the end; no row stays Not started.
- Status vocabulary: Established, Supported, Inconclusive, Contradicted, Not testable, Not done. Labels for claims: Given, Established, Supported, Hypothesis, Question.
- Save every query or script that produces a result, named after its evidence ID. Every claim cites evidence IDs and states a result with a number.
- Reconcile every table against known totals, and compute headline numbers twice by independent paths.

## Verification loop (every round)
- A producer builds the outputs and a draft results page. A separate verifier with a fresh context (a subagent if available, otherwise a separate session) checks them against the prompt's checklist and reference values, runs the tests, and spot-checks random items against the source.
- Issues go to an issue log; the producer fixes them; the verifier re-checks. Maximum 3 loops. Open issues are reported, never silently passed.

## Results contract (every round)
- Every prompt lists the exact sections, tables and numbers the Notion results page must contain. The results page must contain them with real numbers, so that no CSV needs to be copied by hand. Embedded tables are kept small (at most 60 rows).
--- END APPEND ---

CLAUDE.md: do not edit.

## 12. Final message
At most 15 bullets: table row counts, reference checks passed and failed, verifier loops and open issues, the four reference incidents with their top drivers, and the Notion page URL (or the fallback note). Do not paste raw data.
