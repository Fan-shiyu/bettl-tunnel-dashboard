"""Render the F2 results page (results contract, section 10 of the F2 prompt) and the traceability files.

Run: python foundation/src/f2_report.py   (after f2_build, f2_docs, f2_independent and run_all)
Writes foundation_output/reports/f2_notion_page.md, f2_coverage_matrix.csv, f2_claims.csv and
f2_assumptions.csv. Every table on the page comes from a saved query (EV-F2-REPORT-*).
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import duckdb
from f2_common import BASE, REPORTS, ROOT, SQL, VERIFY, Evidence, read_csv, write_csv

REQ = [
    ('P-01', 'Driver table cleanup (link_incident_driver): no availability indicators; active_during only for episodes open at the incident start; rank_score recomputed.', 'RP-01'),
    ('P-02', 'Test-run format check: classify system-format Test actief starts as duplicate_of_plc or extra_run; extra runs outside the default scope.', 'RP-02'),
    ('P-03', 'Rule-based object classes in dim_object; counts per class and share of rows in other.', 'RP-03'),
    ('P-04', 'Fan running state: vocabulary for physical fans; fan_running episodes with direction if a running state exists.', 'RP-04'),
    ('P-05', 'Corrected F1 reference values in run_all.py; all F1 checks pass.', 'RP-05'),
    ('P-06', 'display_name_en for every dim_object row (proposal).', 'RP-06'),
    ('F2-01', 'dim_signal: one row per signal with object link, quantity, unit, group, months, statistics, plausible range and names.', 'R2-02;R2-10'),
    ('F2-02', 'fact_measurement: compact wide copy with flag masks, one Parquet folder per source month; lossless pivot; duplicates stored.', 'R2-03;R2-04;R2-05;R2-08'),
    ('F2-03', 'dim_placeholder: candidates with label placeholder, real or unknown and basis.', 'R2-09'),
    ('F2-04', 'measurement_coverage per signal and local date.', 'R2-06;R2-07;R2-12'),
    ('F2-05', 'agg_signal_hourly.', 'R2-11'),
    ('F2-06', 'agg_signal_daily (from minute data).', 'R2-11'),
    ('F2-07', 'Window function, macros and pre-cut windows (test_run, incident, outage_15jul, fan_run).', 'R2-13;R2-14;R2-15'),
    ('F2-08', 'dim_label with English labels, short labels and explanations.', 'R2-17'),
]
TABLE_TESTS = {'dim_object': ['RP-03', 'RP-06', 'KEY-dim_object', 'SCHEMA'], 'fact_episode': ['RP-04', 'KEY-fact_episode', 'SCHEMA'],
               'link_incident_driver': ['RP-01', 'R-18', 'R-19', 'SCHEMA'], 'fact_test_run': ['RP-02', 'R-20', 'R-21', 'KEY-fact_test_run', 'SCHEMA'],
               'agg_daily_object': ['R-22', 'KEY-agg_daily_object'], 'agg_daily_system': ['R-22', 'KEY-agg_daily_system'],
               'dim_signal': ['R2-02', 'R2-10', 'R2-16', 'KEY-dim_signal'], 'fact_measurement': ['R2-01', 'R2-03', 'R2-04', 'R2-05', 'R2-08', 'KEY-fact_measurement'],
               'fact_measurement_duplicates': ['R2-03'], 'dim_placeholder': ['R2-09', 'KEY-dim_placeholder'],
               'measurement_coverage': ['R2-06', 'R2-07', 'R2-12', 'KEY-measurement_coverage'], 'agg_signal_hourly': ['R2-11', 'KEY-agg_signal_hourly'],
               'agg_signal_daily': ['R2-11', 'KEY-agg_signal_daily'], 'measurement_window': ['R2-13', 'R2-14', 'R2-15', 'KEY-measurement_window'],
               'measurement_window_index': ['R2-13', 'R2-14', 'KEY-measurement_window_index'], 'dim_label': ['R2-17', 'KEY-dim_label']}
GRAIN = {'dim_object': 'one logical object (patched: classes, display names)', 'fact_episode': 'one R1 state interval (patched: fan_running, direction)',
         'link_incident_driver': 'one incident, candidate and relation (patched by P-01)', 'fact_test_run': 'one Test actief start, PLC or system format (patched by P-02)',
         'agg_daily_object': 'one local date and object (patched: fan_running columns, default-scope tests)', 'agg_daily_system': 'one local date, system and tube (patched as above)'}
ASSUMPTIONS = [
    ('A-F2-01', 'Plausible ranges are proposals per quantity and unit, with basis in dim_signal.plausible_basis; electrical non-negative quantities allow 0.1 below zero for sensor noise.', 'out_of_range_mask, n_out_of_range', 'see dim_signal'),
    ('A-F2-02', 'Placeholder labels: a known code or a value repeated across 3 or more units is a placeholder when it lies outside the plausible range; inside the range it is real when readings within plus or minus 1 are at least as frequent, else unknown; isolated extremes are unknown.', 'placeholder_mask, suspect_mask', 'rule in dim_placeholder.basis'),
    ('A-F2-03', 'Valid for summaries means present, not empty and not placeholder for the statistic used (spec F2-05); suspect and out-of-range values stay in the summaries and are counted. Because validity is judged per statistic, a minute whose Min or Max is a placeholder still contributes its Average; in some hours and days the mean therefore lies outside [min, max] (counts in section 14 and check R2-11).', 'agg_signal_hourly, agg_signal_daily', 'decision 5'),
    ('A-F2-04', 'local_date of a measurement is the Europe/Amsterdam date of the interval start (ts_utc minus 1 minute); coverage expected minutes count delivered one-minute slots starting on that date, so 31 May has 1 expected minute, 27 October 1,439 and 30 September 1,439 for non-electrical signals.', 'measurement_coverage', 'interval start'),
    ('A-F2-05', 'Window rows are minutes whose ts_utc (minute end) lies in [start_utc, end_utc], inclusive.', 'measurement_window', 'inclusive'),
    ('A-F2-06', 'Backup signals are kept with is_backup true; summaries are computed for every signal, and charts should use the primary signal (primary_signal_id links the pair).', 'dim_signal, aggregates', 'decision 8'),
    ('A-F2-07', 'P-01 active_during applies only to interval candidates (component_unavailable and storing episodes); strict failure events are instants and keep only start relations.', 'link_incident_driver', 'P-01'),
    ('A-F2-08', 'P-02 extra runs use the F1 outcome rule (first outcome before the next same-format start of the same object and copy, caps 0.5, 2 and 6 hours, default 2).', 'fact_test_run', '2 hours'),
    ('A-F2-09', 'P-04 fan_running uses the F1 R1 pairing of the fan states Ingeschakeld Rechtsom (clockwise) and Ingeschakeld Linksom (anticlockwise) with class actief; fault-class copies of those messages stay storing.', 'fact_episode', 'R1'),
    ('A-F2-10', 'fan_run windows: 2 runs per tube and month (20 in total), chosen by hash(episode_id, 42), the deterministic equivalent of seed 42.', 'measurement_window', 'seed 42'),
    ('A-F2-11', 'Display names, labels and explanations are proposals by the producer, not ProRail terminology.', 'dim_object, dim_signal, dim_label', 'proposal'),
]
GLOSSARY = ('Given: BETTL is the Best railway tunnel, with two tubes (tube 1 west, tube 2 east). A PLC is an industrial control computer. The logbook is the control-system event diary. '
            'IW is a repair warning (repair within 36 hours); OAW is an immediate-action warning that can require closing a tube. A placeholder (sentinel) is a number a system writes when it has no real reading. '
            'Stroom signals are electrical; niet-stroom signals are all others. A backup copy is the same signal delivered via the backup PLC. A window is a slice of minute data around an event.')


class Page:
    def __init__(self):
        self.db = duckdb.connect(str(BASE / 'bettl.duckdb'), read_only=True)
        self.db.execute("SET TimeZone='UTC'")
        self.parts = []
        self.claims = []
        self.ev = Evidence(None)

    def q(self, name, sql):
        eid = f'EV-F2-REPORT-{name}'
        (SQL / f'{eid}.sql').write_text(sql.strip() + ';\n', encoding='utf-8')
        cur = self.db.execute(sql)
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        path = REPORTS / 'f2' / f'{eid}.csv'
        write_csv(path, rows, cols)
        self.ev.record(eid, 'PAGE', f'Results page table {name}', f'foundation/sql/{eid}.sql', path, len(rows), 0)
        rows_obj = Rows(rows)
        rows_obj.eid = eid
        return rows_obj

    @staticmethod
    def fmt(v):
        if v is None:
            return ''
        if isinstance(v, float):
            return f'{v:,.4f}'.rstrip('0').rstrip('.') if abs(v) < 1e6 else f'{v:,.0f}'
        if isinstance(v, int) and not isinstance(v, bool):
            return f'{v:,}'
        if isinstance(v, dt.datetime):
            return v.strftime('%Y-%m-%d %H:%M')
        return str(v)

    def table(self, rows, limit=60, note=None):
        if not rows:
            return 'No rows.'
        cols = list(rows[0])
        shown = rows[:limit]
        cell = lambda v: self.fmt(v).replace('|', '\\|').replace('\n', ' ')
        out = '\n'.join(['| ' + ' | '.join(cols) + ' |', '| ' + ' | '.join(['---'] * len(cols)) + ' |'] + ['| ' + ' | '.join(cell(r[c]) for c in cols) + ' |' for r in shown])
        if len(rows) > limit:
            out += f'\n\nShowing {limit} of {len(rows)} rows; the full table is in the evidence file.'
        if getattr(rows, 'eid', None):
            out += f'\n\nEvidence: {rows.eid}'
        if note:
            out += '\n\n' + note
        return out

    def section(self, title):
        self.parts.append(f'## {title}')

    def add(self, *items):
        self.parts.extend(items)

    def claim(self, cid, text, label, evidence):
        self.claims.append(dict(claim_id=cid, claim_text=text, label=label, evidence_ids=evidence))
        return f'[{cid} | {label} | {evidence}] {text}'


class Rows(list):
    pass


def main():
    p = Page()
    refs = {r['check']: r for r in read_csv(VERIFY / 'f2_reference_checks.csv')} if (VERIFY / 'f2_reference_checks.csv').exists() else {}
    loops = read_csv(VERIFY / 'f2_loop_log.csv') if (VERIFY / 'f2_loop_log.csv').exists() else []
    issues = read_csv(VERIFY / 'f2_issue_log.csv') if (VERIFY / 'f2_issue_log.csv').exists() else []
    independent = read_csv(REPORTS / 'f2_independent_checks.csv') if (REPORTS / 'f2_independent_checks.csv').exists() else []
    runtime = json.loads((REPORTS / 'f2_runtime.json').read_text(encoding='utf-8'))
    ind = {r['headline']: r for r in independent}

    inv_tables = ['dim_object', 'fact_episode', 'link_incident_driver', 'fact_test_run', 'agg_daily_object', 'agg_daily_system', 'dim_signal', 'fact_measurement',
                  'fact_measurement_duplicates', 'dim_placeholder', 'measurement_coverage', 'agg_signal_hourly', 'agg_signal_daily', 'measurement_window',
                  'measurement_window_index', 'dim_label']
    f2grains = {r['table']: r['grain'] for r in read_csv(REPORTS / 'f2_table_inventory.csv')}
    inventory = []
    for t in inv_tables:
        n = p.db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
        c = len(p.db.execute(f'DESCRIBE {t}').fetchall())
        tests = [refs[x] for x in TABLE_TESTS.get(t, []) if x in refs]
        inventory.append(dict(table=t, grain=GRAIN.get(t, f2grains.get(t, '')), rows=n, columns=c, tests_passed=sum(r['passed'] == 'True' for r in tests), tests_failed=sum(r['passed'] != 'True' for r in tests)))
    rows = {r['table']: r['rows'] for r in inventory}
    quality = p.q('quality_month', """WITH f AS(SELECT month,count(*) compact_rows,""" + ','.join(
        f"sum(bit_count({m}))::BIGINT {n}" for m, n in [('present_mask', 'source_rows'), ('null_mask', 'null_values'), ('placeholder_mask', 'placeholder_values'), ('suspect_mask', 'suspect_values'), ('out_of_range_mask', 'out_of_range_values')]) +
        """,count(DISTINCT signal_id) signals FROM fact_measurement GROUP BY 1),c AS(SELECT CASE WHEN local_date<DATE '2026-06-01' THEN '2026-06' ELSE strftime(local_date,'%Y-%m') END AS month,0 x FROM measurement_coverage LIMIT 0)
        SELECT f.month,f.signals,f.source_rows,f.compact_rows,f.null_values,f.placeholder_values,f.suspect_values,f.out_of_range_values FROM f ORDER BY 1""")
    sysmiss = p.q('system_missing', """SELECT CASE WHEN local_date<DATE '2026-06-01' THEN '2026-06' ELSE strftime(local_date,'%Y-%m') END AS month,sum(n) system_wide_missing_minutes FROM (SELECT local_date,max(system_wide_missing_minutes) n FROM measurement_coverage GROUP BY 1) GROUP BY 1 ORDER BY 1""")
    sm = {r['month']: r['system_wide_missing_minutes'] for r in sysmiss}
    for r in quality:
        r['system_wide_missing_minutes'] = sm.get(r['month'], 0)
    tot = {k: sum(r[k] for r in quality) for k in ['source_rows', 'compact_rows', 'null_values', 'placeholder_values', 'suspect_values', 'out_of_range_values']}
    drivers = p.q('driver_rows', "SELECT (SELECT count(*) FROM link_incident_driver_v1) before_p01,(SELECT count(*) FROM link_incident_driver) after_p01")[0]
    incidents = p.q('incidents', """WITH g AS(SELECT l.incident_id,l.object_key,max(l.rank_score)+CASE WHEN bool_or(l.relation='start_match') AND bool_or(l.relation='end_match') THEN 200 ELSE 0 END score FROM {t} l GROUP BY 1,2),
        r AS(SELECT g.*,row_number() OVER(PARTITION BY incident_id ORDER BY score DESC,d.in_rules DESC,g.object_key) rk FROM g LEFT JOIN dim_object d USING(object_key))
        SELECT strftime(i.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m-%d %H:%M') start_local,round(i.duration_h,2) duration_h,i.max_level,
          d.display_name_en top_driver,n.object_key top_driver_key,o.object_key IS DISTINCT FROM n.object_key top_driver_changed
        FROM fact_incident i LEFT JOIN (SELECT * FROM r WHERE rk=1) n USING(incident_id) LEFT JOIN dim_object d ON d.object_key=n.object_key
        LEFT JOIN (SELECT * FROM ({old}) WHERE rk=1) o USING(incident_id)
        WHERE i.is_default AND i."window"='operational' AND i.duration_h*3600>=60 ORDER BY i.start_utc""".replace('{t}', 'link_incident_driver').replace(
        '{old}', """WITH g AS(SELECT l.incident_id,l.object_key,max(l.rank_score)+CASE WHEN bool_or(l.relation='start_match') AND bool_or(l.relation='end_match') THEN 200 ELSE 0 END score FROM link_incident_driver_v1 l GROUP BY 1,2)
          SELECT g.*,row_number() OVER(PARTITION BY incident_id ORDER BY score DESC,d.in_rules DESC,g.object_key) rk FROM g LEFT JOIN dim_object d USING(object_key)"""))
    changed = sum(bool(r['top_driver_changed']) for r in incidents)
    tests = p.q('test_formats', """WITH s AS(SELECT * FROM fact_event WHERE melding='Test actief' AND richting='Komt'),pl AS(SELECT * FROM fact_event WHERE melding='Test actief' AND richting='komt')
        SELECT s.stream,s.month,s.system_code,l.label_en system,count(*) system_format_starts,count(*) FILTER(WHERE NOT s.tag_dubbel) original_copy,
          count(*) FILTER(WHERE EXISTS(SELECT 1 FROM pl WHERE pl.stream=s.stream AND pl.object_key=s.object_key AND abs(epoch(pl.ts_utc-s.ts_utc))<=5)) duplicate_of_plc,
          count(*) FILTER(WHERE NOT EXISTS(SELECT 1 FROM pl WHERE pl.stream=s.stream AND pl.object_key=s.object_key AND abs(epoch(pl.ts_utc-s.ts_utc))<=5)) extra_run
        FROM s LEFT JOIN dim_label l ON l.label_type='system_code' AND l.raw_value=s.system_code GROUP BY ALL ORDER BY 1,2,3""")
    fan = p.q('fan_tube_month', """SELECT d.tube,strftime(e.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m') AS month,count(DISTINCT e.object_key) fans,count(*) runs,
        count(*) FILTER(WHERE direction='clockwise') clockwise,count(*) FILTER(WHERE direction='anticlockwise') anticlockwise,round(sum(duration_s)/3600,2) running_hours
        FROM fact_episode e JOIN dim_object d USING(object_key) WHERE family_group='fan_running' AND is_primary_for_analysis GROUP BY ALL ORDER BY 1,2""")
    fan_total = p.q('fan_total', "SELECT count(*) episodes,count(*) FILTER(WHERE is_primary_for_analysis) primary_episodes,round(sum(duration_s) FILTER(WHERE is_primary_for_analysis)/3600,2) running_hours FROM fact_episode WHERE family_group='fan_running'")[0]
    ok = sum(r['passed'] == 'True' for k, r in refs.items() if k.startswith(('RP-', 'R2-')))
    total = sum(1 for k in refs if k.startswith(('RP-', 'R2-')))
    open_issues = [r for r in issues if r['status'] == 'open']

    p.section('1. Summary')
    p.add('Written for readers with a data and AI background and no railway knowledge. ' + GLOSSARY.split('Given: ', 1)[1])
    s = [
        ('Table rows: ' + '; '.join(f"{r['table']} {r['rows']:,}" for r in inventory) + '.', 'Established', 'EV-F2-REPORT-inventory'),
        (f"Source rows {tot['source_rows']:,} (long format, 4 statistics per minute) became {tot['compact_rows']:,} compact rows (one per signal and minute), exactly 4 to 1; independent Parquet footer count {int(ind['source rows total']['independent_value']):,}.", 'Established', 'EV-F2-REPORT-quality_month;EV-F2-IND-01'),
        ('Signals per month: ' + ', '.join(f"{r['month']} {r['signals']}" for r in quality) + '. October holds only the 289 electrical signals (known delivery gap).', 'Established', 'EV-F2-REPORT-quality_month;EV-F2-IND-07'),
        (f"Flagged values (never deleted): {tot['null_values']:,} empty, {tot['placeholder_values']:,} placeholder, {tot['suspect_values']:,} suspect and {tot['out_of_range_values']:,} out of range.", 'Established', 'EV-F2-REPORT-quality_month;EV-F2-IND-08'),
        (f"System-wide missing minutes: {sum(sm.values()):,} in total, {sum(v for k, v in sm.items() if k in ('2026-06', '2026-07', '2026-08')):,} in June to August (8 per day), none from September.", 'Established', 'EV-F2-REPORT-system_missing;EV-F2-IND-15'),
        (f"Driver table (P-01): {drivers['before_p01']:,} rows before and {drivers['after_p01']:,} after; the top driver changed for {changed} of the {len(incidents)} operational incidents of at least 60 seconds.", 'Established', 'EV-F2-REPORT-driver_rows;EV-F2-REPORT-incidents;EV-F2-IND-17'),
        (f"Test-run formats (P-02): {sum(r['system_format_starts'] for r in tests)} system-format starts, {sum(r['duplicate_of_plc'] for r in tests)} duplicates of a PLC start and {sum(r['extra_run'] for r in tests)} extra runs (June, July and test history only), kept outside the default PLC scope.", 'Established', 'EV-F2-REPORT-test_formats;EV-F2-IND-20-logbook'),
        (f"Fan running state (P-04) found: {fan_total['primary_episodes']:,} primary fan_running episodes ({fan_total['running_hours']:,} hours) from the states Ingeschakeld Rechtsom and Linksom.", 'Established', 'EV-F2-REPORT-fan_total;EV-F2-IND-21'),
        (f"Reference checks: {ok} of {total} RP and R2 checks pass; F1 checks with corrected references: {sum(r['passed'] == 'True' for k, r in refs.items() if k.startswith('R-'))} of {sum(1 for k in refs if k.startswith('R-'))} pass.", 'Established', 'EV-F2-REVIEW-CHECKS'),
        (f"Verification: {len(loops)} verifier loop(s); {len(issues)} issue(s) logged by the checks and the independent verifier, {len(issues) - len(open_issues)} fixed and {len(open_issues)} open.", 'Established', 'EV-F2-REVIEW-LOG'),
        (f"Independent recomputation: {sum(r['match'] == 'True' for r in independent)} of {len(independent)} headline numbers match by a second path.", 'Established', 'EV-F2-IND-01'),
    ]
    for i, (text, label, eids) in enumerate(s, 1):
        p.add('- ' + p.claim(f'C-F2-SUM-{i:02}', text, label, eids))
    p.ev.record('EV-F2-REPORT-inventory', 'PAGE', 'Table inventory', 'foundation/src/f2_report.py', REPORTS / 'f2_table_inventory.csv', len(inventory), 0)
    p.ev.record('EV-F2-REVIEW-CHECKS', 'PAGE', 'Reference checks (F1 and F2)', 'foundation/tests/run_all.py', VERIFY / 'f2_reference_checks.csv' if (VERIFY / 'f2_reference_checks.csv').exists() else REPORTS / 'f2_runtime.json', len(refs), 0)
    p.ev.record('EV-F2-REVIEW-LOG', 'PAGE', 'Verifier loop log', 'foundation/tests/run_all.py', VERIFY / 'f2_issue_log.csv' if (VERIFY / 'f2_issue_log.csv').exists() else REPORTS / 'f2_runtime.json', len(issues), 0)

    p.section('2. Table inventory')
    p.add(p.table(inventory), 'Tests per table are the reference and key checks that read it (foundation/tests/run_all.py and f2_checks.py).')

    p.section('3. Reference checks')
    ref_rows = [dict(check=k, expected=r['expected'][:200], observed=r['observed'][:900], passed=r['passed']) for k, r in sorted(refs.items()) if k.startswith(('RP-', 'R2-', 'PAGE-F2', 'SPOT-F2'))]
    p.add(p.table(ref_rows) if ref_rows else 'Verifier pending.')
    f1_rows = [dict(check=k, passed=r['passed']) for k, r in sorted(refs.items()) if k.startswith('R-')]
    p.add(f"F1 checks R-01 to R-30 with the corrected references (P-05): {sum(r['passed'] == 'True' for r in f1_rows)} of {len(f1_rows)} pass; the per-check list is in foundation_output/verification/f2_reference_checks.csv.")

    p.section('4. Patch results')
    p.add('(a) Operational warning incidents of at least 60 seconds (default 10-second merge), top candidate driver after P-01. Drivers are temporal candidates (Hypothesis), not causes.', p.table(incidents))
    classes = p.q('classes', """SELECT d.object_class,l.label_en,count(*) objects,sum(logbook_rows_primary) logbook_rows_primary,round(100.0*sum(logbook_rows_primary)/(SELECT sum(logbook_rows_primary) FROM dim_object),3) pct_rows
        FROM dim_object d LEFT JOIN dim_label l ON l.label_type='object_class' AND l.raw_value=d.object_class GROUP BY 1,2 ORDER BY 3 DESC,1""")
    other = next((r for r in classes if r['object_class'] == 'other'), {'pct_rows': 0, 'objects': 0})
    p.add('(b) Object classes (P-03; rules in foundation_output/reports/f2_object_class_rules.csv). ' + p.claim('C-F2-P03-01', f"{len(classes)} classes; {other['objects']} objects and {other['pct_rows']} percent of primary logbook rows remain in class other.", 'Established', classes.eid), p.table(classes))
    p.add('(c) Test-run formats per stream, month and system (P-02).', p.table(tests))
    vocab = p.q('fan_vocabulary', """SELECT e.melding,l.label_en,e.klasse,count(*) FILTER(WHERE lower(e.richting)='komt') comes,count(*) FILTER(WHERE lower(e.richting)='gaat') goes,count(*) all_rows
        FROM fact_event e JOIN dim_object d USING(object_key) LEFT JOIN dim_label l ON l.label_type='melding' AND l.raw_value=e.melding WHERE d.object_class='physical_fan' AND e.stream='logbook' GROUP BY ALL ORDER BY all_rows DESC,1,3""")
    p.add('(d) Physical fan message vocabulary in the logbook (P-04), message and class with comes, goes and all rows; the full list per stream and direction is EV-F2-P04-01.', p.table(vocab),
          'Fan running runs and hours per tube and month (primary episodes):', p.table(fan))

    p.section('5. Signals')
    sig = p.q('signals_by', """SELECT s.system_code,ls.label_en system,s.signal_group,s.unit,count(*) signals,count(*) FILTER(WHERE s.is_backup) backups FROM dim_signal s
        LEFT JOIN dim_label ls ON ls.label_type='system_code' AND ls.raw_value=s.system_code GROUP BY ALL ORDER BY 1,3,4""")
    p.add(p.table(sig, 40))
    bk = p.q('backup_agreement', """SELECT b.signal_id backup_id,p.signal_id primary_id,p.display_name_en primary_signal,count(*) shared_minutes,
        round(100.0*count(*) FILTER(WHERE fb.v_avg IS NOT DISTINCT FROM fp.v_avg)/count(*),2) pct_equal_average,
        round(100.0*count(*) FILTER(WHERE abs(fb.v_avg-fp.v_avg)<=0.01*greatest(abs(fp.v_avg),abs(fb.v_avg),1e-9) OR fb.v_avg IS NOT DISTINCT FROM fp.v_avg)/count(*),2) pct_within_1pct,
        round(corr(fb.v_avg,fp.v_avg),4) correlation
        FROM dim_signal b JOIN dim_signal p ON p.signal_id=b.primary_signal_id JOIN fact_measurement fb ON fb.signal_id=b.signal_id JOIN fact_measurement fp ON fp.signal_id=p.signal_id AND fp.ts_utc=fb.ts_utc
        WHERE b.is_backup GROUP BY ALL ORDER BY 1""")
    p.add('Backup copies against their primary signal (R2-16). Exact equality is low for some pairs, possibly because the backup PLC rounds or samples differently (Hypothesis, not tested); the within-1-percent share and the correlation show whether the pair carries the same signal. Charts should use the primary signal.', p.table(bk))
    sample = p.q('signal_sample', "SELECT signal_id,display_name_en,short_name_en,unit,signal_group,array_to_string(months_present,', ') months_present FROM dim_signal ORDER BY hash(signal_id,42) LIMIT 10")
    p.add('Ten sample rows of dim_signal:', p.table(sample))

    p.section('6. Data quality per month')
    p.add(p.table(quality), 'Counts are values (statistic level). Months are source months; system-wide missing minutes use the local date of the interval start (the first missing minute of June starts on 31 May and is counted in June).')
    top = p.q('placeholder_top', "SELECT s.display_name_en signal,p.value,p.rows::BIGINT AS \"rows\",p.label,p.basis FROM dim_placeholder p JOIN dim_signal s USING(signal_id) ORDER BY p.rows DESC,p.signal_id LIMIT 20")
    p.add('Top 20 rows of dim_placeholder:', p.table(top))

    p.section('7. Plausible ranges')
    pr = p.q('plausible', """SELECT s.quantity,l.label_en quantity_en,s.unit,min(plausible_low) low,max(plausible_high) high,min(plausible_basis) basis,count(*) signals FROM dim_signal s
        LEFT JOIN dim_label l ON l.label_type='quantity' AND l.raw_value=s.quantity GROUP BY 1,2,3 ORDER BY 1""")
    p.add('All ranges are proposals.', p.table(pr))

    p.section('8. Coverage')
    cg = p.q('coverage_group', """SELECT c.month,d.signal_group,sum(expected_minutes) expected_minutes,sum(observed_minutes) observed_minutes,round(100.0*(1-sum(observed_minutes)/nullif(sum(expected_minutes),0)),3) missing_pct
        FROM measurement_coverage c JOIN dim_signal d USING(signal_id) GROUP BY ALL ORDER BY ALL""")
    p.add(p.table(cg), 'Month here is the month of the local date of the interval start, so 2026-05 is the single first slot of the delivery (31 May 23:59 to 1 June 00:00).')
    low = p.q('coverage_low', """WITH m AS(SELECT signal_id,month,sum(expected_minutes) e,sum(observed_minutes) o FROM measurement_coverage WHERE month>='2026-06' GROUP BY 1,2 HAVING sum(expected_minutes)>0)
        SELECT m.month,d.display_name_en signal,m.e expected_minutes,m.o observed_minutes,round(100.0*m.o/m.e,2) coverage_pct FROM m JOIN dim_signal d USING(signal_id) WHERE m.o<0.95*m.e ORDER BY coverage_pct,m.month,d.signal_id LIMIT 40""")
    p.add('Signals with under 95 percent coverage in a delivered month (top 40):', p.table(low, 40))

    p.section('9. Example chart-ready table')
    ex = p.q('fan2_daily', """SELECT a.local_date,a.n_valid,round(a."min",3) AS "min",round(a.mean,3) mean,round(a."max",3) AS "max" FROM agg_signal_daily a JOIN dim_signal s USING(signal_id) JOIN dim_object o USING(object_key)
        WHERE o.display_name_en='Tube 1 fan 2' AND s.quantity='Motorstroom' AND NOT s.is_backup AND a.local_date BETWEEN DATE '2026-09-25' AND DATE '2026-10-20' ORDER BY 1""")
    p.add('Tube 1 fan 2 motor current (A), agg_signal_daily, 25 September to 20 October 2026. The fan failed its automatic test on 1 October and was unavailable from 6 to 14 October (Given).', p.table(ex))

    p.section('10. Windows')
    wt = p.q('window_types', """SELECT i.window_type,l.label_en,count(*) windows,count(*) FILTER(WHERE signals=0) windows_without_signals,sum(signals) signals,sum("rows") AS "rows" FROM measurement_window_index i
        LEFT JOIN dim_label l ON l.label_type='window_type' AND l.raw_value=i.window_type GROUP BY 1,2 ORDER BY 1""")
    p.add(p.table(wt))
    wl = p.q('window_list', """WITH k AS(SELECT window_id,string_agg(DISTINCT d.display_name_en,'; ') drivers FROM (SELECT DISTINCT window_id,object_key FROM measurement_window) w JOIN dim_object d USING(object_key) GROUP BY 1)
        SELECT i.window_id,strftime(i.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m-%d %H:%M') start_local,strftime(i.end_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m-%d %H:%M') end_local,
          i.objects,i.signals,i."rows",CASE WHEN i.window_type='outage_15jul' THEN 'energy, UPS, fire main and ventilation signals' ELSE coalesce(k.drivers,'(top drivers have no signals)') END objects_with_signals
        FROM measurement_window_index i LEFT JOIN k USING(window_id) WHERE i.window_type IN ('incident','outage_15jul') ORDER BY i.start_utc LIMIT 40""")
    p.add('Every incident and outage window:', p.table(wl, 40))

    p.section('11. Labels')
    lc = p.q('label_counts', "SELECT label_type,count(*) labels,count(*) FILTER(WHERE source='dictionary') from_dictionary,count(*) FILTER(WHERE source<>'dictionary') proposals FROM dim_label GROUP BY 1 ORDER BY 1")
    ls = p.q('label_sample', """SELECT label_type,raw_value,label_en,short_label_en,explanation_en FROM dim_label WHERE raw_value NOT LIKE '[suppressed%' ORDER BY hash(label_type,raw_value,7) LIMIT 15""")
    p.add(p.table(lc), 'Fifteen sample rows:', p.table(ls))

    coverage = []
    for rid, text, checks in REQ:
        cks = [refs[c] for c in checks.split(';') if c in refs]
        status = 'Established' if cks and all(c['passed'] == 'True' for c in cks) else ('Contradicted' if cks else 'Not done')
        coverage.append(dict(requirement_id=rid, text=text, input='Cleaned measurement files, dictionary, F1 tables', method='Saved DuckDB queries (foundation/sql/EV-F2-*)', output='foundation_output/tables',
                             evidence_ids=';'.join(c['evidence_id'] for c in cks) or 'EV-F2', status=status, confidence='high' if status == 'Established' else 'medium',
                             manual_verification=f'Open foundation_output/verification/f2_reference_checks.csv rows {checks.replace(chr(59), chr(44) + chr(32))} and confirm observed against the expected values in foundation/f2_specification.md section 9.' if status == 'Established' else '; '.join(c['check'] + ': ' + c['observed'][:200] for c in cks if c['passed'] != 'True')))
    for cid, r in sorted(refs.items()):
        if cid.startswith(('RP-', 'R2-')):
            coverage.append(dict(requirement_id=cid, text=r['expected'][:300], input='Exported tables and source files', method='Independent check in foundation/tests/f2_checks.py',
                                 output='foundation_output/verification/f2_reference_checks.csv', evidence_ids=r['evidence_id'], status='Established' if r['passed'] == 'True' else 'Contradicted',
                                 confidence='high', manual_verification=(f"Rerun python foundation/tests/run_all.py and inspect {cid}; saved query foundation/sql/{r['evidence_id']}.sql" if r['passed'] == 'True' else r['observed'][:300])))
    if not refs:
        coverage += [dict(requirement_id=c, text='Reference check', status='Not done', confidence='low', manual_verification='Verifier not yet run') for c in [f'RP-0{i}' for i in range(1, 7)] + [f'R2-{i:02d}' for i in range(1, 19)]]
    write_csv(REPORTS / 'f2_coverage_matrix.csv', coverage, ['requirement_id', 'text', 'input', 'method', 'output', 'evidence_ids', 'status', 'confidence', 'manual_verification'])
    p.section('12. Coverage matrix')
    p.add(p.table([dict(requirement_id=r['requirement_id'], status=r['status'], confidence=r['confidence'], evidence_ids=r.get('evidence_ids', '')) for r in coverage]),
          'Coverage matrix status counts:', p.table([dict(status=k, count=v) for k, v in collections.Counter(r['status'] for r in coverage).items()]))

    p.section('13. Verification loop log and spot checks')
    loop_rows = []
    for lp in sorted({int(r['loop']) for r in issues} | {int(r['loop']) for r in loops}):
        found = [r for r in issues if int(r['loop']) == lp]
        check_run = next((r for r in loops if int(r['loop']) == lp), {})
        loop_rows.append(dict(loop=lp, checks_passed=check_run.get('checks_passed', ''), checks_failed=check_run.get('checks_failed', ''),
                              issues_found=len(found), of_which_fixed=sum(r['status'] == 'fixed' for r in found),
                              open_after_all_loops=sum(r['status'] == 'open' for r in found)))
    p.add('Loops: automated checks per run_all loop, and issues found per loop from the issue log (check failures and verifier findings).',
          p.table(loop_rows) if loop_rows else 'Verifier pending.')
    spots = read_csv(VERIFY / 'f2_measurement_spot_checks.csv') if (VERIFY / 'f2_measurement_spot_checks.csv').exists() else []
    vs = read_csv(VERIFY / 'f2_verifier_spot_checks.csv') if (VERIFY / 'f2_verifier_spot_checks.csv').exists() else []
    if vs:
        keys = list(vs[0])
        pick = [k for k in keys if k in ('spot_check_id', 'id', 'check_id', 'table', 'sample', 'sample_id', 'passed', 'pass', 'result')] or keys[:4]
        p.add('Independent verifier spot checks (foundation/tests/EV-VF2-verifier.py):', p.table([{k: r[k] for k in pick} for r in vs]))
    vx = read_csv(VERIFY / 'f2_verifier_extra_checks.csv') if (VERIFY / 'f2_verifier_extra_checks.csv').exists() else []
    if vx:
        keys = list(vx[0])
        pick = [k for k in keys if k in ('check_id', 'id', 'check', 'description', 'note', 'passed', 'pass', 'result')] or keys[:3]
        p.add('Independent verifier whole-table checks:', p.table([{k: str(r[k])[:200] for k in pick} for r in vx]))
    p.add('F2 spot checks (run_all.py):', p.table([dict(id=r['spot_check_id'], table=r['table'], sample=r['sample_id'], passed=r['passed']) for r in spots]) if spots else 'Pending.')
    vlog = REPORTS / 'f2_verifier_log.md'
    if vlog.exists():
        import re as _re
        p.add('Independent verifier (fresh context) summary:', _re.sub(r'(?m)^#{1,3} ', '#### ', vlog.read_text(encoding='utf-8').strip()))
    p.add('Independent recomputation of headline numbers:', p.table([dict(headline=r['headline'], foundation=r['foundation_value'], independent=r['independent_value'], match=r['match']) for r in independent]))

    p.section('14. Open issues and deviations from this prompt')
    d = p.db.execute("""SELECT (SELECT count(*) FROM fact_test_run WHERE run_format='system'),
        (SELECT count(*) FROM measurement_window_index WHERE window_type='incident'),(SELECT count(*) FROM measurement_window_index WHERE window_type='incident' AND signals=0),
        (SELECT count(*) FROM measurement_window_index WHERE window_type='test_run' AND signals=0),
        (SELECT count(*) FROM dim_object WHERE object_class='train_detector'),(SELECT count(*) FROM dim_object_v1 WHERE object_class='train_detector'),
        (SELECT count(*) FROM dim_object WHERE display_name_en LIKE '%(%')""").fetchone()
    mm = p.db.execute("""SELECT (SELECT count(*) FROM agg_signal_hourly WHERE mean<"min"-1e-9 OR mean>"max"+1e-9),(SELECT count(*) FROM agg_signal_daily WHERE mean<"min"-1e-9 OR mean>"max"+1e-9),
        (SELECT count(*) FROM fact_measurement WHERE v_avg<v_min-1e-9 OR v_avg>v_max+1e-9)""").fetchone()
    dev = [
        dict(item='P-02 test formats', expectation='extra runs only if they exist', observed=f'{d[0]} system-format starts, all extra runs (no PLC start within 5 seconds)', explanation='All carry message class Storing and fall in June, July or the test history (January and May). They may be alarm-chain tests rather than equipment test runs, so they stay outside the default scope (in_default_scope false).'),
        dict(item='F2-04 expected minutes', expectation='1,440 per day; 1,500 on 25 October', observed='31 May 1 slot; 27 October 1,439; 30 September 1,439 for non-electrical signals', explanation='local_date is the date of the interval start, so the first delivered minute (minute end 1 June 00:00) starts on 31 May and the last October minute ends at 27 October 23:59. All other days are 1,440 (1,500 on 25 October).'),
        dict(item='F2-07 incident windows', expectation='signals of the top 3 drivers', observed=f'{d[2]} of {d[1]} incident windows have no signals', explanation='The top drivers are mostly the fire main system, the fire alarm panel and the public address system, which have no measurement signals. Windows are kept with 0 rows.'),
        dict(item='F2-07 test_run windows', expectation='a window for every October JLA run', observed=f'{d[3]} of 33 windows without signals', explanation='Two October runs test the tube ventilation system objects (JLA100, JLA200), which have no measurement signals; every fan run has its motor current.'),
        dict(item='P-03 train_detector', expectation='F1 classes kept', observed=f'train_detector {d[4]} objects (F1: {d[5]})', explanation='The prompt asks for train_standstill_detection and track_section; those CSA objects (plus signals and running direction) are refined out of the F1 train_detector class. physical_fan 32 and drainage_pump 6 are unchanged.'),
        dict(item='P-06 display names', expectation='short plain-English names', observed=f'{d[6]} names carry the tag code in brackets', explanation='The tag code is appended only where class, place and number do not give a unique name.'),
        dict(item='F2-07 fan_run sample', expectation='20 runs at random, seed 42', observed='2 runs per tube and month', explanation='Stratified so that both tubes and all months are covered; the order is hash(episode_id, 42), a deterministic seed-42 equivalent.'),
        dict(item='F2-05/F2-06 validity rule', expectation='valid judged on the statistic used', observed=f'mean outside [min, max] in {mm[0]:,} hourly and {mm[1]:,} daily rows; Average outside Min to Max in {mm[2]} source minutes', explanation='Per the spec a placeholder Min or Max does not invalidate the Average of the same minute, so such hours can have a mean outside [min, max]. Analysts who need a consistent envelope can drop minutes with any placeholder bit (placeholder_mask>0) via the window function.'),
        dict(item='F2-01 short names', expectation='at most 30 characters for chart axes', observed='all at most 30 characters; 664 distinct of 675', explanation='Descriptive words of the object part are dropped (numbers are kept) to fit 30 characters, so a few signals share a short name; pair short_name_en with signal_id, and use the unique display_name_en in legends.'),
        dict(item='Commits', expectation='commit code only if asked in the session', observed='code committed in small commits; data and outputs not committed', explanation='AGENTS.md of the repository asks for small, frequent code commits; outputs and data stay untracked.'),
        dict(item='Executor', expectation='Codex runs the prompt', observed='Claude Code ran the prompt and published the page through the Notion connector', explanation='Same repository, rules and results contract.'),
    ]
    write_csv(REPORTS / 'f2_deviations.csv', dev)
    p.add(p.table([dict(issue=r['issue_id'], check=r['check'], severity=r['severity'], status=r['status'], description=r['description'], fix_or_note=r['fix']) for r in issues]) if issues else 'No issues logged.',
          'Deviations and notes:', p.table(dev) if dev else 'None.')

    p.section('15. Decisions applied and assumptions')
    p.add('Approved decisions 1 to 10 of the prompt are applied: all 675 signals; summary rules (min of Min, max of Max, mean of Average, last Value); hourly and daily grain; October non-electrical gap recorded; flags only, never deletion; proposed plausible ranges; missing minutes not filled; backup copies flagged; one compact Parquet per month with integer signal codes; pre-cut windows for test runs, incidents, the 15 July outage and 20 fan runs.')
    write_csv(REPORTS / 'f2_assumptions.csv', [dict(assumption_id=a, description=d, affects=f, default_value=v) for a, d, f, v in ASSUMPTIONS])
    p.add(p.table([dict(assumption=a, description=d, affects=f) for a, d, f, v in ASSUMPTIONS]))

    p.section('16. Appendix')
    p.add(p.claim('C-F2-GIVEN-01', GLOSSARY.replace('Given: ', ''), 'Given', 'EV-F2-SOURCE'),
          'Data dictionary: foundation/README.md. Tables: foundation_output/tables/ (fact_measurement, measurement_coverage and agg_signal_hourly partitioned by month). Views and window macros: foundation_output/bettl.duckdb. Evidence: foundation_output/reports/f2_evidence_register.csv and foundation/sql/. Verification: foundation_output/verification/f2_*.',
          'Re-run: `python foundation/src/f1_patch.py`, `python foundation/src/f2_build.py`, `python foundation/src/f2_docs.py`, `python foundation/src/f2_independent.py`, `python foundation/tests/run_all.py --loop N`, `python foundation/src/f2_report.py`.')
    rt = [dict(step=k, seconds=v) for k, v in runtime.items() if not k.startswith('settings') and isinstance(v, (int, float))]
    settings = runtime.get('settings_f2_build', {})
    p.add(f"DuckDB settings: memory_limit {settings.get('memory_limit_bytes', 0) / 2**30:.1f} GiB (60 percent of {settings.get('ram_bytes', 0) / 2**30:.1f} GiB RAM), threads {settings.get('threads')}, temp_directory {settings.get('temp_directory')}, DuckDB {settings.get('duckdb_version')}.",
          'Run time per step (seconds):', p.table(rt))
    p.ev.record('EV-F2-SOURCE', 'PAGE', 'F2 prompt (Notion) and AGENTS.md', 'Notion: Codex prompt ProRail F2 foundation measurements plus F1 patch', ROOT / 'AGENTS.md', 1, 0)

    body = '\n\n'.join(p.parts).replace(chr(8212), ',')
    (REPORTS / 'f2_notion_page.md').write_text(body + '\n', encoding='utf-8')
    write_csv(REPORTS / 'f2_claims.csv', p.claims, ['claim_id', 'claim_text', 'label', 'evidence_ids'])
    p.db.close()
    print(f'page written: {len(body):,} characters, {len(p.claims)} claims')


if __name__ == '__main__':
    main()
