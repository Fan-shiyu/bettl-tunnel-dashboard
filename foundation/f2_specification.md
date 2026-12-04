# F2: ProRail Data Challenge 2026, foundation part 2 (measurements) plus F1 patch

Source: Notion page "Codex prompt: ProRail F2 foundation measurements plus F1 patch" (ProRail Library). Copied verbatim for traceability.

## 1. Context and goal
We analyse data from the Best railway tunnel (BETTL) for a ProRail data challenge. F1 built the event side of the foundation in ./foundation/ and ./foundation_output/ (tables dim_object, dim_system, dim_rule, dim_calendar, dim_priority_regime, fact_event, fact_episode, fact_incident, link_incident_driver, fact_test_run, agg_daily_object, agg_daily_system; tests in ./foundation/tests/run_all.py; data dictionary in ./foundation/README.md). This round has two parts:
- Part A: a small patch of F1.
- Part B: F2, the measurement side: link every sensor signal to an F1 object, flag suspicious values without deleting anything, and make the 517 million minute readings fast to use through compact storage, hourly and daily summaries, and a window function.
This is data engineering, not analysis: no prediction models, no causal claims.
The reader has a data and AI background but no railway knowledge. Explain railway terms in one plain sentence at first use. Follow AGENTS.md (traceability, verification loop, results contract).

## 2. Domain primer (the dictionary workbook wins on conflict; record conflicts)
- The cleaned measurement files hold one row per signal, per minute, per statistic. Each signal has 4 statistics per minute: Value (last reading in the minute), Average, Min and Max. The timestamp marks the END of the minute (a value at 12:01 covers 12:00 to 12:01).
- The cleaned files carry a UTC timestamp and a local (Europe/Amsterdam) timestamp; use the UTC instant as the key. Clock change on 25 Oct 2026 (the local hour 02:00 to 03:00 occurs twice).
- Signal groups (dictionary sheet Meetwaarden, column signaalgroep): "stroom" means electrical signals (currents, voltages, power, frequency, motor current), 289 signals; "niet-stroom" means everything else (train detection counters and occupancy times, temperatures, battery, weather), 386 signals. The cleaned October file contains only the 289 electrical signals; non-electrical signals end on 30 September. This is a known delivery gap, not an error.
- June to August: 1,432 timestamps per day instead of 1,440. The same 8 minutes per day are missing for every signal at once (736 minutes in total over 92 days). September is complete (1,440 per day).
- There are no run-hour, start-count, vibration or energy (kWh) counters in the measurements.
- Placeholder values ("sentinels"): numbers a system writes when it has no real reading, such as -1, 9999, 65535 (the largest 16-bit number) or 327680. The first profiling run found about 1.37 million rows with one of 327680, -1, 9999 or 65535.
- Backup copies: 9 measurement signal names carry a trailing asterisk; they arrive via the backup PLC (control computer) and duplicate a primary signal.
- Fans: each tube has 16 physical fans with a motor current signal (32 signals in total). On 1 Oct 2026 an automatic test ran each fan in sequence (about 10 minutes each, 5 minutes for the outer fans 1 and 16).
- Known windows: the 15 July mains power loss (warning from 2026-07-15 18:01 UTC for about 18.4 hours); tube 1 fan 2 failed its test on 1 Oct and was unavailable from 6 to 14 Oct.

## 3. Hard rules
- Source data is read-only. Never modify, move or delete anything under data/. Never overwrite Stage 2, F-00 or F1 outputs except the F1 tables and tests that Part A explicitly patches; keep a copy of every patched F1 table as <name>_v1.parquet before replacing it.
- Code goes to ./foundation/ (src/, sql/, tests/); outputs to ./foundation_output/ (tables/, reports/, verification/).
- Never use em dashes (the long dash character) in anything you write.
- The data is confidential and only for this challenge. Run locally. Never upload data. Never print raw text, RVO free text, person names or initials. The Notion page may contain derived tables and summaries, and at most 5 extract rows per claim.
- Use DuckDB on the Parquet files. No full tables in pandas, no import into SQLite, no SELECT * on measurement files. Process one month at a time.
- Check cores, RAM and disk first; set DuckDB memory_limit to about 60% of RAM, threads to the core count, temp_directory to a folder with space. Report the settings and the run time of each heavy step.
- No network calls except installing Python packages and publishing to Notion.
- Do not commit data or outputs. Commit code only if the user explicitly asks in this session.
- Never delete, replace or impute readings. Flag them.
- If a query runs longer than about 15 minutes, stop, record it, and use a documented alternative.

## 4. Inputs
ROOT is the folder "Data Challenge - Spoortunnel Best" under data/.
- ROOT/opgeschoonde data/meetwaarden/meetwaarden_2026-06.parquet to meetwaarden_2026-10.parquet (cleaned measurements, 517,363,440 rows in total)
- ROOT/Signaalwoordenboek BETTL - v4.xlsx (sheet Meetwaarden for signal attributes; sheets Systeemcodes, Bouwdelen, Bouwdeelcodes, Signalenoverzicht ProRail for labels)
- F1 tables and tests in ./foundation_output/tables/ and ./foundation/
- Leads only (recompute, do not copy): ./profile_output/stage2/s2_05_d_sentinel_register.csv, s2_05_g_plausibility_table.csv, s2_05_b_effective_resolution.csv, s2_05_c_missing_slots.csv, s2_05_e_nulls.csv
Out of scope: raw files (including the raw October 15 minute files), RVO workbook, external data.

## 5. Approved decisions
1. All 675 signals go into the tables; pre-cut windows only for the event types in F2-06.
2. Summaries per period: min = lowest of the minute Min values; max = highest of the minute Max values; mean = mean of the minute Average values; last = Value of the last minute. Never average the Min or Max statistics.
3. Summary grain: hourly and daily. Minute data is reached through the window function.
4. October non-electrical signals: cleaned data only; the gap is recorded in dim_signal and measurement_coverage.
5. Suspicious values are flagged, never deleted. Summaries use values that are not empty and not labelled placeholder; they also report counts of every flag.
6. Plausible ranges are proposed by you per quantity and unit, labelled proposals, with the basis written down.
7. The 8 missing minutes per day are not filled in; the coverage table shows them.
8. Backup signal copies keep an is_backup flag; summaries use the primary signal; where both exist, report agreement.
9. Storage: a compact copy, one Parquet file per month, with integer signal codes and flags.
10. Pre-cut windows: October test runs, operational incidents, the 15 July outage, and fan runs only if Part A finds them (then a sample, not all).

## 6. Working method (mandatory)
6.1 Traceability as in AGENTS.md: ./foundation_output/reports/f2_coverage_matrix.csv (one row per requirement P-01 to P-06, F2-01 to F2-08, and per reference check RP-01 to RP-06 and R2-01 to R2-18), f2_evidence_register.csv (queries saved in ./foundation/sql/ named by evidence ID), f2_claims.csv (every claim on the page states a result with a number), f2_assumptions.csv.
6.2 Tests: extend ./foundation/tests/run_all.py so that it covers F1 (with the corrected references from P-05) and F2. It exits non-zero on failure.
6.3 Independent recomputation: every headline number in the Summary is computed twice by independent paths.
6.4 Producer and verifier loop as in AGENTS.md: the verifier (fresh context, a subagent if available, otherwise a separate session) runs run_all.py, checks every reference value, does 10 random spot checks (at least 4 on fact_measurement against the source files, 2 on aggregates, 2 on windows, 2 on the patched F1 tables), checks the data dictionary, privacy, em dashes, and the draft page against the results contract (section 10). Issues go to ./foundation_output/verification/f2_issue_log.csv. Maximum 3 loops. Open issues are reported, never silently passed. If an observed value differs from an expected reference value, investigate and explain; do not change code to force a match.

## 7. Part A: F1 patch
P-01 Driver table cleanup (link_incident_driver). Exclude objects with object_class availability_indicator from the candidates. Keep relation active_during only for candidate episodes that are open at the incident start (start before the incident start and end after it, or unknown end). Keep start_match, end_match, start_near and end_near as they are. Recompute rank_score. Report the row count before and after, and list every operational incident (at least 60 seconds, default variant) whose top driver changed.
P-02 Test-run format check. For every system-format "Test actief" start (richting Komt) in the logbook and the test history, look for a PLC-format start (richting komt) on the same object within 5 seconds. Classify each as duplicate_of_plc or extra_run, and report counts per stream, month and system code. If extra runs exist, add them to fact_test_run with run_format = system and in_default_scope = false; the default scope stays PLC-format only.
P-03 Object classes. Extend object_class in dim_object with rule-based classes from typical and description, at least: fire_pump (Brandblus pomp), fire_main_system (Blusleiding systeem), fire_main_valve, smoke_hatch (Rookluik), smoke_exhaust_system, overpressure_ventilation, fire_alarm_panel (Brandmeldcentrale), manual_call_point, heat_detector, lighting_system, lighting_group, escape_door, lift, ups, energy_monitor, mains_monitor (Netwachter), switchgear, train_standstill_detection, track_section, weather_sensor, plus the F1 classes. Document every rule. Report counts per class and the share of logbook rows (primary) still in class other.
P-04 Fan running state. Check whether the logbook records physical fans (object_class physical_fan) switching on and off or running in a direction. Report the message vocabulary for physical fans with counts. If a running state exists, add family_group fan_running to fact_episode (rule R1, same columns as pump_running, plus direction if available) and report runs and hours per fan per month. If none exists, mark P-04 Not testable with the evidence.
P-05 Corrected F1 reference values. Update the F1 references in run_all.py: R-12 warning levels only 319 episodes and 9 unknown ends, all four levels 436 and 12; R-13 pump starts with the backup fallback 24,692 (north pump 3 14,468, south pump 3 10,191, north pumps 1 and 2 8 and 8, south pumps 1 and 2 5 and 12) and original-primary only 24,671; R-20 PLC-format runs 240 (logbook) and 0 (test history), combined formats 465 and 83; R-21 October fan (JLA) runs 33 (28 passed, 3 failed, 2 none) and all systems 40 (34 passed, 3 failed, 3 none); R-24 calendar 303 days. All F1 checks must pass after the patch (taking P-01 to P-04 into account).
P-06 Display names. Add display_name_en to dim_object: a short plain-English name built from class, tube and number (for example "Tube 1 fan 7", "North pump cellar, pump 3", "Public address and alarm system", "Fire main, fire pump 1"). Label them proposals. Every object gets one.

## 8. Part B: F2 tables
First read the column names and types of the five cleaned measurement files and document them in README.md before building anything.

F2-01 dim_signal. Grain: one signal name (675 plus any backup variants). Columns: signal_id (stable integer, assigned by sorted signal name), signal_name, object_key (built like F1: "*" + building part + "=" + tag without backup marker; must exist in dim_object), is_backup, quantity (grootheid), unit, signal_group (stroom or niet-stroom from the dictionary), months_present (list), first_ts_utc, last_ts_utc, statistics_present (which of Value, Average, Min, Max exist per month), plausible_low, plausible_high, plausible_basis, display_name_en (for example "Tube 1 fan 7, motor current (A)"), short_name_en (at most 30 characters for chart axes).
F2-02 fact_measurement. Grain: one signal and one minute (wide format: the 4 statistics become columns), one Parquet file per source month. Columns: signal_id, ts_utc (minute end, as in the source), interval_start_utc (ts_utc minus 1 minute), local_date (local date of the interval start), v_value, v_avg, v_min, v_max, and flag columns: null_mask, placeholder_mask, suspect_mask, out_of_range_mask (one bit per statistic: 1 Value, 2 Average, 4 Min, 8 Max), is_backup. Before pivoting, check that (signal, timestamp, statistic) is unique; store any duplicates in fact_measurement_duplicates and report them; never drop rows silently. The pivot must be lossless: every source value is recoverable.
F2-03 dim_placeholder. Grain: one signal and one suspicious value. Rebuild the candidate list: the values 327680, -1, 9999, 65535, 32767, -32768 and 99999, plus data-driven candidates (a value that repeats exactly across many signals with different units, or an isolated extreme far outside the signal's p0.1 to p99.9 range). Columns: signal_id, value, rows, first_ts_utc, last_ts_utc, in_all_statistics, label (placeholder, real, unknown), basis. placeholder_mask uses label placeholder; suspect_mask uses label unknown.
F2-04 measurement_coverage. Grain: one signal and one local date. Columns: signal_id, local_date, expected_minutes (1,440; 1,500 on 25 Oct; 0 where the signal was not delivered, for example October non-electrical, with a reason column), observed_minutes, system_wide_missing_minutes (the minutes absent for every signal), other_missing_minutes, null_minutes, placeholder_minutes, suspect_minutes, out_of_range_minutes.
F2-05 agg_signal_hourly. Grain: one signal and one UTC hour (by interval start). Columns: signal_id, hour_start_utc, hour_start_local, local_date, n_observed, n_valid (not empty and not placeholder, judged on the statistic used), n_null, n_placeholder, n_suspect, n_out_of_range, min (lowest valid v_min), max (highest valid v_max), mean (mean of valid v_avg), last (v_value of the last valid minute), std_avg (standard deviation of valid v_avg).
F2-06 agg_signal_daily. Same columns per signal and local date, built from fact_measurement with the same rules (not by averaging hourly means).
F2-07 Window function and pre-cut windows. Write ./foundation/src/windows.py (a Python function) and a DuckDB macro that return minute rows with flags for a list of signal IDs or object keys and a UTC time range. Pre-cut into measurement_window (window_id, window_type, anchor_id, object_key, signal_id, plus the fact_measurement columns), with a header table measurement_window_index (window_id, window_type, anchor_id, start_utc, end_utc, signals, rows):
- test_run: every October fan (JLA) test run: signals of the tested object (and of the tube's ventilation system object if it has signals), from 10 minutes before the run start to 10 minutes after the outcome (or 20 minutes after the start if there is no outcome).
- incident: every operational incident of at least 60 seconds (default variant): signals of its top 3 drivers (after P-01); from 60 minutes before the start to 60 minutes after the end; for incidents longer than 24 hours, two windows (around the start and around the end).
- outage_15jul: 2026-07-15 17:00 UTC to 2026-07-16 14:00 UTC, all signals of systems starting with E (energy), EUE (UPS), SGA (fire main) and JLA (ventilation).
- fan_run: only if P-04 found fan running states: 20 runs chosen at random (seed 42) across both tubes and all months, from 10 minutes before to 10 minutes after each run.
F2-08 dim_label. Grain: one label type and one raw value. Purpose: later charts must be understandable for people without railway knowledge. Label types: system_code, object_class, quantity, unit, melding (all values used in fact_episode, plus the top 100 by row count in fact_event), klasse, richting, family_group, window, building_part, zone, window_type. Columns: label_type, raw_value, label_en, short_label_en (at most 25 characters), explanation_en (one plain sentence for chart tooltips and annotations), source (dictionary or proposal). Translate Dutch terms faithfully; mark translations as proposals.

Store every table as Parquet in ./foundation_output/tables/ (fact_measurement, measurement_coverage and agg_signal_hourly partitioned by month). Create ./foundation_output/bettl.duckdb with views for ALL F1 and F2 tables (leave bettl_f1.duckdb untouched). Document every table and column in ./foundation/README.md.

## 9. Reference checks
Patch checks:
- RP-01 link_incident_driver: no availability_indicator objects; row count lower than 509,492 (report both); R-18 and R-19 still pass.
- RP-02 every system-format test start is classified (duplicate_of_plc or extra_run); counts reported.
- RP-03 every object has a class; physical_fan 32, drainage_pump 6; report class counts and the share of rows in other.
- RP-04 fan running vocabulary reported; fan_running episodes built or P-04 marked Not testable with evidence.
- RP-05 run_all.py passes every F1 check with the corrected references.
- RP-06 every dim_object row has display_name_en.
F2 checks:
- R2-01 source rows per month: June 115,992,000; July 119,858,400; August 119,858,400; September 116,640,000; October 45,014,640; total 517,363,440.
- R2-02 distinct signals per month: 675 in June to September, 289 in October.
- R2-03 (signal, timestamp, statistic) duplicates: count reported (expected 0).
- R2-04 fact_measurement rows: 129,340,860 (source rows divided by 4) if every signal-minute has all 4 statistics; otherwise explain with counts per statistic and month.
- R2-05 lossless pivot: for 1,000 random source rows the value is recovered exactly from fact_measurement.
- R2-06 daily source rows by the local date of the source timestamp: June to August 3,866,400; September 3,888,000; October 1,664,640, except 25 Oct with 1,734,000; list every deviating day.
- R2-07 system-wide missing minutes in June to August: 736 (8 per day on 92 days); report the local clock times of the missing minutes.
- R2-08 null source values: about 1,239,192 (Stage 2); report the exact count.
- R2-09 rows with a value of 327680, -1, 9999 or 65535: about 1.37 million (first run); report the exact count and how many end up labelled placeholder, real or unknown.
- R2-10 dim_signal: every non-backup signal links to an object_key in dim_object; 289 stroom and 386 niet-stroom signals; 32 physical-fan motor current signals (16 per tube).
- R2-11 sum-to-total: sum of n_observed in agg_signal_hourly equals fact_measurement rows; agg_signal_daily n_observed equals the hourly sum per day; daily min equals the min of hourly mins and daily max the max of hourly maxes.
- R2-12 coverage: sum of observed_minutes equals fact_measurement rows; the October non-electrical signals have expected_minutes 0 with a reason.
- R2-13 window function: 5 random windows equal a direct query on fact_measurement.
- R2-14 a test_run window exists for every October JLA test run whose object has signals; report how many runs have none.
- R2-15 the outage_15jul window exists and lists its signals per system.
- R2-16 backup signals: agreement between each backup and its primary (share of minutes with equal Average) reported.
- R2-17 dim_label covers 100% of system codes, object classes, quantities, units, family groups and window types, and the melding scope defined in F2-08.
- R2-18 claim and evidence IDs unique; no em dash characters; every column documented.

## 10. Results contract: what the Notion page must contain
Create exactly ONE new page in the Notion database "Library" (data source <internal Notion data source>; the only property is Name). Title: "F2 results: ProRail foundation measurements and F1 patch, <YYYY-MM-DD>". Every embedded table has at most 60 rows. Use display names (from P-06 and dim_label) next to codes in every table. Sections, in this order:
1. Summary: at most 12 bullets, each with numbers: rows per table; source rows against compact rows; signals per month; null, placeholder, suspect and out-of-range counts; system-wide missing minutes; driver table rows before and after P-01; test-run format result; fan running state found or not; verifier loops and open issues.
2. Table inventory: table, grain, rows, columns, tests passed, tests failed.
3. Reference checks: every RP and R2 check with expected, observed, pass.
4. Patch results: (a) for each of the 18 operational incidents of at least 60 seconds: start (local), duration in hours, max level, top driver display name, and whether the top driver changed; (b) object class counts; (c) test-run format table per stream, month and system; (d) physical fan message vocabulary with counts, and fan_running runs and hours per tube and month if built.
5. Signals: counts by system code, signal group and unit (at most 40 rows), and 10 sample rows of dim_signal (signal_id, display_name_en, short_name_en, unit, signal_group, months_present).
6. Data quality per month: source rows, compact rows, nulls, placeholders, suspects, out of range, system-wide missing minutes; and the top 20 rows of dim_placeholder (signal display name, value, rows, label, basis).
7. Plausible ranges: every quantity and unit with low, high and basis.
8. Coverage: per month and signal group: expected minutes, observed minutes, missing percentage; plus every signal with under 95% coverage in any delivered month (at most 40 rows, otherwise the top 40).
9. Example chart-ready table: agg_signal_daily for tube 1 fan 2 motor current from 2026-09-25 to 2026-10-20 (local date, n_valid, min, mean, max), which covers the failed test on 1 Oct and the unavailability from 6 to 14 Oct.
10. Windows: counts per window_type (windows, signals, rows), and every incident and outage window (at most 40 rows).
11. Labels: dim_label row counts per label_type and 15 sample rows (label_type, raw_value, label_en, short_label_en, explanation_en).
12. Coverage matrix with status counts.
13. Verification loop log and spot checks.
14. Open issues and deviations from this prompt.
15. Decisions applied and assumptions.
16. Appendix: glossary (label Given), data dictionary location, file paths, re-run commands, run time per heavy step.
Only create a new page; never edit or delete existing pages.
