"""Regenerate foundation/README.md for F1 (patched) and F2 tables, plus the source schema.

Run: python foundation/src/f2_docs.py   (after f2_build.py; reads foundation_output/bettl.duckdb)
Writes foundation/README.md and foundation_output/reports/f2_table_inventory.csv.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import duckdb
from delivery import GRAINS, meaning as f1_meaning
from f2_common import BASE, REPORTS, ROOT, read_csv, write_csv

F2_GRAINS = {
    'dim_signal': ('one measurement signal name (675, of which 9 backup copies)', 'signal_id', 'Distinct Naam over the five cleaned files; signal_id by sorted name; object_key as in F1; dictionary sheet Meetwaarden wins on quantity, unit and signal group.', 'R2-02, R2-10, R2-16, R2-18'),
    'fact_measurement': ('one signal and one minute (wide: the four statistics are columns)', 'signal_id, ts_utc', 'Lossless pivot of the long source rows (one row per signal, minute and statistic) month by month; readings are never deleted or imputed, only flagged in bit masks (1 Value, 2 Average, 4 Min, 8 Max). Stored as one Parquet folder per source month, sorted by signal_id and ts_utc.', 'R2-03, R2-04, R2-05, R2-08'),
    'fact_measurement_duplicates': ('one duplicate source row (signal, timestamp, statistic)', 'Naam, ts_utc, type_meting', 'Source rows whose key occurs more than once; empty when the key is unique (expected).', 'R2-03'),
    'dim_placeholder': ('one signal and one suspicious value', 'signal_id, value', 'Candidates: the fixed codes 327680, -1, 9999, 65535, 32767, -32768, 99999; values repeated exactly across 3 or more units (negative or at least 1000 in size); isolated extremes far outside the signal range. Label: placeholder (feeds placeholder_mask), unknown (feeds suspect_mask) or real.', 'R2-09'),
    'measurement_coverage': ('one signal and one local date (date of the interval start)', 'signal_id, local_date', 'Expected minutes are the one-minute slots of the delivered window that start on that date (1,440; 1,500 on 25 October; edge days and undelivered months documented in reason). System-wide missing minutes are absent for every delivered signal.', 'R2-06, R2-07, R2-12'),
    'agg_signal_hourly': ('one signal and one UTC hour of the interval start', 'signal_id, hour_start_utc', 'From fact_measurement: min is the lowest valid Min, max the highest valid Max, mean the mean of valid Average, last the Value of the last valid minute. Valid means present, not null and not labelled placeholder for the statistic used. Partitioned by month of local_date.', 'R2-11'),
    'agg_signal_daily': ('one signal and one local date', 'signal_id, local_date', 'Same rules as agg_signal_hourly, computed directly from fact_measurement (never by averaging hourly means).', 'R2-11'),
    'measurement_window': ('one window, signal and minute', 'window_id, signal_id, ts_utc', 'Pre-cut minute rows (all fact_measurement columns and flags) for October fan tests, operational incidents (top 3 drivers after P-01), the 15 July power loss and 20 sampled fan runs. Rows whose ts_utc lies in [start_utc, end_utc].', 'R2-13, R2-14, R2-15'),
    'measurement_window_index': ('one window', 'window_id', 'Header per window: anchor, time range, number of objects, signals and rows (windows without signals are kept with 0 rows).', 'R2-13, R2-14, R2-15'),
    'dim_label': ('one label type and one raw value', 'label_type, raw_value', 'Plain-English labels, short labels (at most 25 characters) and one-sentence explanations for system codes, object classes, quantities, units, messages (all fact_episode states plus the top 100 fact_event messages), classes, directions, family groups, windows, building parts, zones and window types. Translations are proposals.', 'R2-17'),
}
F2_MEANINGS = {
    'signal_id': 'Stable SMALLINT signal identifier assigned by sorted signal name (1 to 675).',
    'signal_name': 'Original measurement signal name (Naam) as delivered.',
    'object_key': 'F1 object identity *building=tag (tag without backup marker); joins to dim_object.',
    'is_backup': 'True for a backup copy of a signal (asterisk after the tag in the name, delivered via the backup PLC).',
    'primary_signal_id': 'For a backup copy, the signal_id of the primary signal it duplicates; NULL otherwise.',
    'system_code': 'Installation family prefix of the tag (for example JLA ventilation); joins to dim_label system_code.',
    'quantity': 'Measured quantity (grootheid) from the dictionary sheet Meetwaarden.',
    'unit': 'Unit (Eenheid) as delivered; units that look inconsistent are kept and explained in dim_label.',
    'signal_group': 'stroom (electrical signals, 289) or niet-stroom (all other signals, 386), from the dictionary.',
    'months_present': 'Source months (YYYY-MM) in which the signal is delivered.',
    'first_ts_utc': 'First delivered (or observed) minute-end timestamp in UTC.',
    'last_ts_utc': 'Last delivered (or observed) minute-end timestamp in UTC.',
    'statistics_present': 'Per source month, the statistics delivered for the signal (Average/Max/Min/Value).',
    'plausible_low': 'Proposed lowest plausible value for the quantity and unit.',
    'plausible_high': 'Proposed highest plausible value for the quantity and unit.',
    'plausible_basis': 'Basis of the proposed plausible range.',
    'display_name_en': 'Proposed plain-English name: object display name, quantity and unit.',
    'short_name_en': 'Proposed name of at most 30 characters for chart axes (T = tube, TR = technical room, P = platform, LHD = linear heat detector, TSD = train standstill detection, * = backup copy); descriptive words of the object part are dropped (numbers are kept) when the name would exceed 30 characters; short names can still repeat, so pair them with signal_id, and display_name_en is the full unique name.',
    'in_dictionary': 'True when the signal name is listed in the dictionary sheet Meetwaarden.',
    'ts_utc': 'Minute-end timestamp in UTC as in the source (a value at 12:01 covers 12:00 to 12:01).',
    'interval_start_utc': 'Start of the one-minute interval: ts_utc minus 1 minute (UTC).',
    'local_date': 'Europe/Amsterdam calendar date of the interval start (for measurements) or local calendar date (F1 tables).',
    'v_value': 'Value statistic: last reading in the minute.',
    'v_avg': 'Average statistic of the minute.',
    'v_min': 'Min statistic of the minute.',
    'v_max': 'Max statistic of the minute.',
    'present_mask': 'Bit mask of statistics delivered for this minute (1 Value, 2 Average, 4 Min, 8 Max); 15 means all four.',
    'null_mask': 'Bit mask of statistics delivered without a value (empty reading).',
    'placeholder_mask': 'Bit mask of statistics equal to a value labelled placeholder for this signal in dim_placeholder.',
    'suspect_mask': 'Bit mask of statistics equal to a value labelled unknown for this signal in dim_placeholder.',
    'out_of_range_mask': 'Bit mask of non-empty, non-placeholder statistics outside the proposed plausible range of the signal.',
    'month': 'Partition column: source month (fact_measurement) or month of local_date (coverage and hourly summaries), YYYY-MM.',
    'Naam': 'Original signal name of a duplicate source row.',
    'type_meting': 'Original statistic name of a duplicate source row (Value, Average, Min, Max).',
    'Meting': 'Original reading of a duplicate source row.',
    'value': 'The suspicious value (exact number).',
    'rows': 'Number of rows: source rows with the value (dim_placeholder) or minute rows in the window (measurement_window_index).',
    'in_all_statistics': 'True when the value occurs in all four statistics of the signal.',
    'label': 'placeholder (a code written when there is no real reading), real (a genuine reading) or unknown (cannot tell; flagged as suspect).',
    'basis': 'Plain-language reason for the label.',
    'candidate_kind': 'fixed (known code), repeated_across_units or isolated_extreme.',
    'statistics': 'Statistics in which the value occurs.',
    'neighbour_rows': 'Readings of the signal within plus or minus 1 of the value (excluding the value itself); a continuum suggests a real reading.',
    'expected_minutes': 'Minute slots of the delivered window starting on the local date; 0 when the signal was not delivered.',
    'observed_minutes': 'Minutes present in fact_measurement for the signal and date.',
    'system_wide_missing_minutes': 'Expected minutes that are absent for every delivered signal (for example 8 per day in June to August).',
    'other_missing_minutes': 'Expected minutes missing for this signal only: expected minus observed minus system-wide missing.',
    'null_minutes': 'Minutes with at least one empty statistic.',
    'placeholder_minutes': 'Minutes with at least one placeholder statistic.',
    'suspect_minutes': 'Minutes with at least one suspect statistic.',
    'out_of_range_minutes': 'Minutes with at least one out-of-range statistic.',
    'reason': 'Explanation when expected minutes differ from 1,440 or the signal was not delivered.',
    'hour_start_utc': 'UTC hour of the interval start.',
    'hour_start_local': 'The same hour in Europe/Amsterdam local time (the repeated hour on 25 October appears twice).',
    'n_observed': 'Minutes present in the period.',
    'n_valid': 'Minutes whose Average statistic is present, not empty and not a placeholder (the basis of mean).',
    'n_null': 'Minutes with at least one empty statistic.',
    'n_placeholder': 'Minutes with at least one placeholder statistic.',
    'n_suspect': 'Minutes with at least one suspect statistic (included in the summaries).',
    'n_out_of_range': 'Minutes with at least one out-of-range statistic (included in the summaries).',
    'min': 'Lowest valid minute Min in the period.',
    'max': 'Highest valid minute Max in the period.',
    'mean': 'Mean of valid minute Average values in the period.',
    'last': 'Value statistic of the last minute with a valid Value in the period.',
    'std_avg': 'Sample standard deviation of valid minute Average values in the period.',
    'window_id': 'Window identifier: window_type, anchor and, for incidents over 24 hours, :start or :end.',
    'window_type': 'test_run, incident, outage_15jul or fan_run.',
    'anchor_id': 'Anchor of the window: run_id, incident_id, episode_id or the outage label.',
    'start_utc': 'Window start (UTC, inclusive) in measurement_window_index; elsewhere the UTC start instant.',
    'end_utc': 'Window end (UTC, inclusive) in measurement_window_index; elsewhere the UTC end instant.',
    'objects': 'Number of objects whose signals were requested for the window.',
    'signals': 'Number of signals with minute rows in the window.',
    'label_type': 'Kind of code being labelled (system_code, object_class, quantity, unit, melding, klasse, richting, family_group, window, building_part, zone, window_type).',
    'raw_value': 'The code or Dutch text exactly as in the data.',
    'label_en': 'Proposed English label.',
    'short_label_en': 'Proposed short label of at most 25 characters.',
    'explanation_en': 'One plain sentence for chart tooltips and annotations.',
    'source': 'dictionary (text from the dictionary workbook) or proposal (translation by the producer).',
}


def column_rows(con, name, f2):
    out = []
    for col, typ in con.execute(f'SELECT column_name,column_type FROM (DESCRIBE {name})').fetchall():
        text = F2_MEANINGS.get(col) if f2 else None
        text = text or f1_meaning(col)
        out.append(f"| {col} | {typ} | {text.replace('|', '/')} |")
    return out


def main():
    con = duckdb.connect(str(BASE / 'bettl.duckdb'), read_only=True)
    con.execute("SET TimeZone='UTC'")
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    inv = []
    parts = ['# BETTL foundation data dictionary (F1 events, F1 patch and F2 measurements)',
             '## How to rebuild',
             '1. `python foundation/src/build.py` (F1 event foundation; `--reuse-events` reuses unchanged event partitions).\n'
             '2. `python foundation/src/f1_patch.py` (F2 Part A: P-01 to P-04 and P-06; keeps pristine `<table>_v1.parquet` copies).\n'
             '3. `python foundation/src/f2_build.py` (F2 Part B; `--steps` selects steps).\n'
             '4. `python foundation/src/f2_docs.py` (this file), `python foundation/src/f2_independent.py`, `python foundation/src/f2_report.py`.\n'
             '5. `python foundation/tests/run_all.py --loop N` (F1 and F2 checks; output prefix `f2_` by default, `--prefix ""` reproduces the F1 round files).',
             'UTC timestamps are instants; clients should `SET TimeZone=\'UTC\'` for UTC display. Local grouping uses Europe/Amsterdam. Source data and the Stage 2 and F-00 outputs are read-only. '
             'Views for every table: `foundation_output/bettl.duckdb` (F1 only: `bettl_f1.duckdb`). The minute window function is `foundation/src/windows.py` and the macros '
             '`measurement_window_by_signal` and `measurement_window_by_object` in `bettl.duckdb`.',
             '## Source schema: cleaned measurement files',
             'Five files `opgeschoonde data/meetwaarden/meetwaarden_2026-06.parquet` to `meetwaarden_2026-10.parquet`, read before building (evidence EV-F2-00-01). '
             'One row per signal, minute and statistic (long format).',
             '| Column | Type | Meaning |', '| --- | --- | --- |']
    schema = read_csv(REPORTS / 'f2' / 'EV-F2-00-01.csv')
    src_meaning = {'Naam': 'Signal name (becomes dim_signal.signal_name).', 'tijd_utc': 'Minute-end timestamp in UTC (key; becomes ts_utc).',
                   'tijd_lokaal': 'The same instant labelled in Europe/Amsterdam local time (not used as key).', 'zone': 'Zone name of the object.',
                   'object': 'Object description.', 'systeem': 'Building part code (T.nn).', 'tag': 'Object tag (backup marker in the name, not in the tag).',
                   'grootheid': 'Measured quantity.', 'type_meting': 'Statistic: Value, Average, Min or Max.', 'Eenheid': 'Unit.', 'Meting': 'Reading (DOUBLE; can be empty).'}
    seen = {}
    for r in schema:
        seen.setdefault((r['column_name'], r['column_type']), []).append(r['month'])
    for (col, typ), months in seen.items():
        parts.append(f"| {col} | {typ} | {src_meaning.get(col, '')} Months: {', '.join(sorted(months))}. |")
    parts.append('## F1 tables (patched by F2 Part A where noted)')
    for name, (grain, key, rule) in GRAINS.items():
        if name not in tables:
            continue
        parts += [f'### {name}', f'Grain: {grain}. Key: {key}. Rule: {rule}', '| Column | Type | Meaning |', '| --- | --- | --- |'] + column_rows(con, name, False)
    parts += ['### Backup copies of patched F1 tables',
              'dim_object_v1, fact_episode_v1, link_incident_driver_v1, fact_test_run_v1, agg_daily_object_v1 and agg_daily_system_v1 are the unpatched F1 tables '
              '(same columns and meanings as the F1 sections above, without display_name_en, direction, run_format, in_default_scope, tag_dubbel in fact_test_run, and fan_running columns).',
              '## F2 measurement tables']
    for name, (grain, key, rule, tests) in F2_GRAINS.items():
        if name not in tables:
            continue
        n = con.execute(f'SELECT count(*) FROM {name}').fetchone()[0]
        cols = con.execute(f'DESCRIBE {name}').fetchall()
        inv.append(dict(table=name, grain=grain, key=key, rows=n, columns=len(cols), tests=tests))
        parts += [f'### {name}', f'Grain: {grain}. Key: {key}. Rule: {rule}', f'Tests: KEY-{name}, {tests} in foundation/tests/run_all.py (via f2_checks.py).',
                  '| Column | Type | Meaning |', '| --- | --- | --- |'] + column_rows(con, name, True)
    text = '\n\n'.join(parts)
    text = re.sub(r'(?m)(^\|[^\n]*\|)\n\n(?=\|)', r'\1\n', text).replace(chr(8212), ',')
    (ROOT / 'foundation/README.md').write_text(text + '\n', encoding='utf-8')
    write_csv(REPORTS / 'f2_table_inventory.csv', inv)
    con.close()
    print(f'README written; {len(inv)} F2 tables documented')


if __name__ == '__main__':
    main()
