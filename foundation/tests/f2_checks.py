"""F2 reference checks (RP-01 to RP-06, R2-01 to R2-18) and F2 spot checks for run_all.py.

Independent of producer code: reads the exported Parquet tables and the cleaned source
files directly. Every query is saved as foundation/sql/<evidence id>.sql.
"""
from __future__ import annotations

import csv
import json
import random
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'foundation_output'
MEAS = ROOT / 'data/Data Challenge - Spoortunnel Best/opgeschoonde data/meetwaarden'
MONTHS = ['2026-06', '2026-07', '2026-08', '2026-09', '2026-10']
SOURCE_ROWS = {'2026-06': 115992000, '2026-07': 119858400, '2026-08': 119858400, '2026-09': 116640000, '2026-10': 45014640}
STAT_BITS = {'Value': ('v_value', 1), 'Average': ('v_avg', 2), 'Min': ('v_min', 4), 'Max': ('v_max', 8)}
F2_PAGE_SECTIONS = ['Summary', 'Table inventory', 'Reference checks', 'Patch results', 'Signals', 'Data quality per month', 'Plausible ranges',
                    'Coverage', 'Example chart-ready table', 'Windows', 'Labels', 'Coverage matrix', 'Verification loop log', 'Open issues',
                    'Decisions applied', 'Appendix']


def src(month=None):
    if month:
        return f"read_parquet('{(MEAS / f'meetwaarden_{month}.parquet').as_posix()}')"
    return f"read_parquet('{MEAS.as_posix()}/meetwaarden_*.parquet')"


def run(con, tables, query, checks, prefix):
    def add(cid, expected, observed, passed, evidence):
        checks.append(dict(check=cid, expected=json.dumps(expected, default=str) if not isinstance(expected, str) else expected,
                           observed=json.dumps(observed, default=str), passed=bool(passed), evidence_id=evidence))

    def guarded(cid, expected, evidence, fn):
        try:
            observed, passed = fn()
            add(cid, expected, observed, passed, evidence)
        except Exception as error:  # a failing check is reported, never skipped
            add(cid, expected, type(error).__name__ + ': ' + str(error).splitlines()[0], False, evidence)

    one = lambda eid, sql: query(eid, sql)[0][0]
    f1 = {c['check']: c for c in checks}

    # Patch checks
    def rp01():
        r = query('EV-VRP01', "SELECT count(*) FILTER(WHERE object_class='availability_indicator'),count(*),(SELECT count(*) FROM link_incident_driver_v1) FROM link_incident_driver")[0]
        bad = one('EV-VRP01_open', """SELECT count(*) FROM link_incident_driver l JOIN fact_incident i USING(incident_id) LEFT JOIN fact_episode e ON e.episode_id=l.candidate_id
            WHERE l.relation='active_during' AND NOT (e.episode_id IS NOT NULL AND e.start_utc<i.start_utc AND (e.end_utc>i.start_utc OR e.end_utc IS NULL))""")
        ok = r[0] == 0 and r[1] < 509492 and bad == 0 and f1.get('R-18', {}).get('passed') and f1.get('R-19', {}).get('passed')
        return dict(availability_indicator_rows=r[0], rows_after=r[1], rows_before=r[2], active_during_not_open=bad, r18=f1.get('R-18', {}).get('passed'), r19=f1.get('R-19', {}).get('passed')), ok
    guarded('RP-01', 'no availability_indicator rows; rows below 509,492; active_during only for episodes open at incident start; R-18 and R-19 pass', 'EV-VRP01', rp01)

    def rp02():
        rows = query('EV-VRP02', """WITH s AS(SELECT * FROM fact_event WHERE melding='Test actief' AND richting='Komt'),p AS(SELECT * FROM fact_event WHERE melding='Test actief' AND richting='komt')
            SELECT s.stream,CASE WHEN EXISTS(SELECT 1 FROM p WHERE p.stream=s.stream AND p.object_key=s.object_key AND abs(epoch(p.ts_utc-s.ts_utc))<=5) THEN 'duplicate_of_plc'
              WHEN EXISTS(SELECT 1 FROM fact_test_run t WHERE t.run_id='RUN:'||s.event_id AND t.run_format='system' AND NOT t.in_default_scope) THEN 'extra_run' ELSE 'unclassified' END c,count(*)
            FROM s GROUP BY 1,2 ORDER BY 1,2""")
        return rows, all(r[1] != 'unclassified' for r in rows) and rows
    guarded('RP-02', 'every system-format Test actief start is duplicate_of_plc or an extra_run in fact_test_run', 'EV-VRP02', rp02)

    def rp03():
        r = query('EV-VRP03', """SELECT count(*) FILTER(WHERE object_class IS NULL),count(*) FILTER(WHERE object_class='physical_fan'),count(*) FILTER(WHERE object_class='drainage_pump'),
            count(DISTINCT object_class),round(100.0*sum(logbook_rows_primary) FILTER(WHERE object_class='other')/sum(logbook_rows_primary),4) FROM dim_object""")[0]
        return dict(unclassified=r[0], physical_fan=r[1], drainage_pump=r[2], classes=r[3], pct_logbook_rows_other=r[4]), r[0] == 0 and r[1] == 32 and r[2] == 6
    guarded('RP-03', 'every object has a class; physical_fan 32; drainage_pump 6', 'EV-VRP03', rp03)

    def rp04():
        r = query('EV-VRP04', """SELECT (SELECT count(*) FROM fact_episode WHERE family_group='fan_running'),
            (SELECT count(*) FROM fact_episode e JOIN dim_object d USING(object_key) JOIN fact_event s ON s.event_id=e.start_event_id
               WHERE d.object_class='physical_fan' AND s.klasse='actief' AND s.melding IN ('Ingeschakeld Rechtsom','Ingeschakeld Linksom')),
            (SELECT count(*) FROM fact_episode WHERE family_group='fan_running' AND direction IS NULL)""")[0]
        vocab = (OUT / 'reports/f2/EV-F2-P04-01.csv').exists()
        return dict(fan_running_episodes=r[0], independent_count=r[1], missing_direction=r[2], vocabulary_reported=vocab), r[0] > 0 and r[0] == r[1] and r[2] == 0 and vocab
    guarded('RP-04', 'fan running vocabulary reported and fan_running episodes built (independent count equal)', 'EV-VRP04', rp04)

    f1_refs = [c for c in checks if re.fullmatch(r'R-\d\d', c['check'])]
    add('RP-05', 'every F1 reference check R-01 to R-30 passes with the corrected references',
        dict(f1_checks=len(f1_refs), failed=[c['check'] for c in f1_refs if not c['passed']]), f1_refs and all(c['passed'] for c in f1_refs), 'EV-V01')

    guarded('RP-06', 'every dim_object row has display_name_en', 'EV-VRP06', lambda: (lambda r: (dict(objects=r[0], missing=r[1]), r[1] == 0))(
        query('EV-VRP06', 'SELECT count(*),count(*) FILTER(WHERE display_name_en IS NULL OR display_name_en=\'\') FROM dim_object')[0]))

    # F2 checks against the cleaned source files
    def r201():
        rows = query('EV-VR2-01', ' UNION ALL '.join(f"SELECT '{m}',count(*) FROM {src(m)}" for m in MONTHS))
        obs = {m: n for m, n in rows}
        return dict(obs, total=sum(obs.values())), obs == SOURCE_ROWS and sum(obs.values()) == 517363440
    guarded('R2-01', dict(SOURCE_ROWS, total=517363440), 'EV-VR2-01', r201)

    def r202():
        rows = query('EV-VR2-02', ' UNION ALL '.join(f"SELECT '{m}',count(DISTINCT Naam) FROM {src(m)}" for m in MONTHS))
        obs = dict(rows)
        return obs, all(obs[m] == (289 if m == '2026-10' else 675) for m in MONTHS)
    guarded('R2-02', '675 signals in June to September, 289 in October', 'EV-VR2-02', r202)

    def r203():
        rows = query('EV-VR2-03', 'SELECT month,' + '+'.join(f'sum((present_mask&{b}>0)::BIGINT)' for _, b in STAT_BITS.values()) + ' FROM fact_measurement GROUP BY 1 ORDER BY 1')
        dup = {m: SOURCE_ROWS[m] - n for m, n in rows}
        stored = one('EV-VR2-03b', 'SELECT count(*) FROM fact_measurement_duplicates')
        return dict(source_minus_stored_statistics=dup, duplicate_rows_stored=stored), all(v == 0 for v in dup.values()) and stored == 0
    guarded('R2-03', 'duplicates 0: every source row maps to exactly one stored statistic', 'EV-VR2-03', r203)

    guarded('R2-04', 129340860, 'EV-VR2-04', lambda: (lambda n: (n, n == 129340860))(one('EV-VR2-04', 'SELECT count(*) FROM fact_measurement')))

    def r205():
        sample = f"""SELECT Naam,CAST(tijd_utc AS TIMESTAMPTZ) ts,type_meting,Meting FROM {src()} USING SAMPLE reservoir(1000 ROWS) REPEATABLE (42)"""
        con.execute('CREATE OR REPLACE TEMP TABLE r205 AS ' + sample)
        (ROOT / 'foundation/sql/EV-VR2-05_sample.sql').write_text(sample + ';\n', encoding='utf-8')
        r = query('EV-VR2-05', """SELECT count(*),count(*) FILTER(WHERE CASE s.type_meting WHEN 'Value' THEN f.v_value WHEN 'Average' THEN f.v_avg WHEN 'Min' THEN f.v_min ELSE f.v_max END IS NOT DISTINCT FROM s.Meting
              AND f.present_mask&(CASE s.type_meting WHEN 'Value' THEN 1 WHEN 'Average' THEN 2 WHEN 'Min' THEN 4 ELSE 8 END)>0)
            FROM r205 s LEFT JOIN dim_signal d ON d.signal_name=s.Naam LEFT JOIN fact_measurement f ON f.signal_id=d.signal_id AND f.ts_utc=s.ts""")[0]
        return dict(sampled=r[0], recovered_exactly=r[1]), r[0] == 1000 and r[1] == 1000
    guarded('R2-05', '1000 of 1000 random source rows recovered exactly', 'EV-VR2-05', r205)

    def r206():
        rows = query('EV-VR2-06', f"""WITH d AS(SELECT CAST(CAST(tijd_utc AS TIMESTAMPTZ) AT TIME ZONE 'Europe/Amsterdam' AS DATE) AS d_local,count(*) n FROM {src()} GROUP BY 1)
            SELECT d_local,n,CASE WHEN d_local=DATE '2026-10-25' THEN 1734000 WHEN d_local>=DATE '2026-10-01' THEN 1664640 WHEN d_local>=DATE '2026-09-01' THEN 3888000 ELSE 3866400 END expected FROM d ORDER BY 1""")
        deviating = [dict(day=r[0], rows=r[1], expected=r[2]) for r in rows if r[1] != r[2]]
        return dict(days=len(rows), deviating_days=deviating), not deviating
    guarded('R2-06', 'June to August 3,866,400; September 3,888,000; October 1,664,640 except 25 October 1,734,000', 'EV-VR2-06', r206)

    def r207():
        rows = query('EV-VR2-07', f"""WITH g AS(SELECT unnest(generate_series(TIMESTAMP '2026-06-01 00:00' AT TIME ZONE 'Europe/Amsterdam',TIMESTAMP '2026-08-31 23:59' AT TIME ZONE 'Europe/Amsterdam',INTERVAL 1 MINUTE)) ts),
            o AS(SELECT DISTINCT CAST(tijd_utc AS TIMESTAMPTZ) ts FROM {src()} WHERE CAST(tijd_utc AS TIMESTAMPTZ)<TIMESTAMPTZ '2026-08-31 22:00:00+00')
            SELECT strftime(ts AT TIME ZONE 'Europe/Amsterdam','%H:%M') clock,count(*) FROM g ANTI JOIN o USING(ts) GROUP BY 1 ORDER BY 1""")
        total = sum(n for _, n in rows)
        return dict(missing_minutes=total, local_clock_times_minute_end=[c for c, _ in rows]), total == 736
    guarded('R2-07', '736 system-wide missing minutes in June to August (8 per day on 92 days)', 'EV-VR2-07', r207)

    def r208():
        n = one('EV-VR2-08', f'SELECT count(*)-count(Meting) FROM {src()}')
        stored = one('EV-VR2-08b', 'SELECT ' + '+'.join(f'sum((null_mask&{b}>0)::BIGINT)' for _, b in STAT_BITS.values()) + ' FROM fact_measurement')
        return dict(source_nulls=n, flagged_nulls=stored), n == stored and abs(n - 1239192) / 1239192 < .01
    guarded('R2-08', 'about 1,239,192 null source values; exact count equals the null flags', 'EV-VR2-08', r208)

    def r209():
        n = one('EV-VR2-09', f'SELECT count(*) FROM {src()} WHERE Meting IN (327680,-1,9999,65535)')
        labels = query('EV-VR2-09b', 'SELECT label,sum(rows) FROM dim_placeholder WHERE value IN (327680,-1,9999,65535) GROUP BY 1 ORDER BY 1')
        return dict(source_rows=n, by_label={a: int(b) for a, b in labels}), abs(n - 1.37e6) / 1.37e6 < .01 and sum(b for _, b in labels) == n
    guarded('R2-09', 'about 1.37 million rows; labels reconcile to the source count', 'EV-VR2-09', r209)

    def r210():
        r = query('EV-VR2-10', """SELECT count(*) FILTER(WHERE NOT s.is_backup AND o.object_key IS NULL),count(*) FILTER(WHERE s.signal_group='stroom'),count(*) FILTER(WHERE s.signal_group='niet-stroom'),
            count(*) FILTER(WHERE s.quantity='Motorstroom' AND o.object_class='physical_fan'),count(*) FILTER(WHERE s.quantity='Motorstroom' AND o.object_class='physical_fan' AND o.tube='1'),count(*) FILTER(WHERE s.is_backup)
            FROM dim_signal s LEFT JOIN dim_object o USING(object_key)""")[0]
        return dict(unlinked_primary=r[0], stroom=r[1], niet_stroom=r[2], fan_motor_current=r[3], tube1=r[4], backups=r[5]), r[0] == 0 and r[1] == 289 and r[2] == 386 and r[3] == 32 and r[4] == 16
    guarded('R2-10', 'all non-backup signals link; 289 stroom; 386 niet-stroom; 32 fan motor currents (16 per tube)', 'EV-VR2-10', r210)

    def r211():
        r = query('EV-VR2-11', """WITH h AS(SELECT signal_id,local_date,sum(n_observed) n,min("min") mn,max("max") mx FROM agg_signal_hourly GROUP BY 1,2)
            SELECT (SELECT sum(n_observed) FROM agg_signal_hourly),(SELECT count(*) FROM fact_measurement),
              count(*) FILTER(WHERE d.n_observed<>h.n),count(*) FILTER(WHERE d."min" IS DISTINCT FROM h.mn),count(*) FILTER(WHERE d."max" IS DISTINCT FROM h.mx),count(*) FILTER(WHERE h.n IS NULL)
            FROM agg_signal_daily d LEFT JOIN h USING(signal_id,local_date)""")[0]
        # Informational: mean can fall outside [min, max] because validity is judged per statistic (spec F2-05).
        info = query('EV-VR2-11b', """SELECT (SELECT count(*) FROM agg_signal_hourly WHERE mean<"min"-1e-9 OR mean>"max"+1e-9),(SELECT count(*) FROM agg_signal_daily WHERE mean<"min"-1e-9 OR mean>"max"+1e-9),
            (SELECT count(*) FROM fact_measurement WHERE v_avg<v_min-1e-9 OR v_avg>v_max+1e-9)""")[0]
        return dict(hourly_observed=r[0], fact_rows=r[1], daily_count_mismatch=r[2], daily_min_mismatch=r[3], daily_max_mismatch=r[4], daily_without_hours=r[5],
                    info_hourly_mean_outside_min_max=info[0], info_daily_mean_outside_min_max=info[1], info_source_minutes_avg_outside_min_max=info[2]), r[0] == r[1] and not any(r[2:])
    guarded('R2-11', 'hourly n_observed sums to fact rows; daily equals hourly per day for counts, min and max', 'EV-VR2-11', r211)

    def r212():
        r = query('EV-VR2-12', """SELECT (SELECT sum(observed_minutes) FROM measurement_coverage),(SELECT count(*) FROM fact_measurement),
            (SELECT count(*) FROM measurement_coverage c JOIN dim_signal s USING(signal_id) WHERE s.signal_group='niet-stroom' AND c.local_date>=DATE '2026-10-01' AND (c.expected_minutes<>0 OR c.reason IS NULL)),
            (SELECT count(*) FROM measurement_coverage c JOIN dim_signal s USING(signal_id) WHERE s.signal_group='niet-stroom' AND c.local_date>=DATE '2026-10-01'),
            (SELECT count(*) FROM measurement_coverage WHERE observed_minutes+system_wide_missing_minutes+other_missing_minutes<>expected_minutes)""")[0]
        return dict(coverage_observed=r[0], fact_rows=r[1], october_non_electrical_bad=r[2], october_non_electrical_rows=r[3], unbalanced_rows=r[4]), r[0] == r[1] and r[2] == 0 and r[3] > 0 and r[4] == 0
    guarded('R2-12', 'coverage observed equals fact rows; October non-electrical expected 0 with reason; every row balances', 'EV-VR2-12', r212)

    def r213():
        import sys as _sys
        if str(ROOT / 'foundation/src') not in _sys.path:
            _sys.path.insert(0, str(ROOT / 'foundation/src'))
        from windows import MACRO_SQL, get_window
        con.execute(MACRO_SQL)
        wins = query('EV-VR2-13a', "SELECT window_id,start_utc,end_utc FROM measurement_window_index WHERE signals>0 ORDER BY hash(window_id,20261116) LIMIT 5")
        cols = 'signal_id,ts_utc,v_value,v_avg,v_min,v_max,null_mask,placeholder_mask,suspect_mask,out_of_range_mask'
        cmp_sql = f"""WITH w AS(SELECT {cols} FROM measurement_window WHERE window_id=$1),
            m AS(SELECT {cols} FROM measurement_window_by_signal((SELECT list(DISTINCT signal_id) FROM measurement_window WHERE window_id=$1),$2,$3))
            SELECT (SELECT count(*) FROM w),(SELECT count(*) FROM m),(SELECT count(*) FROM (SELECT * FROM w EXCEPT ALL SELECT * FROM m)),(SELECT count(*) FROM (SELECT * FROM m EXCEPT ALL SELECT * FROM w))"""
        (ROOT / 'foundation/sql/EV-VR2-13.sql').write_text(cmp_sql + ';\n-- Run per sampled window ($1 window_id, $2 start_utc, $3 end_utc); also windows.get_window row count.\n', encoding='utf-8')
        results = []
        for wid, a, b in wins:
            r = con.execute(cmp_sql, [wid, a, b]).fetchone()
            ids = [x[0] for x in con.execute('SELECT DISTINCT signal_id FROM measurement_window WHERE window_id=?', [wid]).fetchall()]
            py_rows = len(get_window(con, a.astimezone(__import__('datetime').timezone.utc).replace(tzinfo=None), b.astimezone(__import__('datetime').timezone.utc).replace(tzinfo=None), signal_ids=ids))
            results.append(dict(window_id=wid, window_rows=r[0], macro_rows=r[1], same_content=r[2] == 0 and r[3] == 0, python_function_rows=py_rows))
        return results, len(results) == 5 and all(x['window_rows'] == x['macro_rows'] == x['python_function_rows'] and x['same_content'] for x in results)
    guarded('R2-13', '5 random windows equal the window macro and windows.get_window output (rows and content)', 'EV-VR2-13', r213)

    def r214():
        r = query('EV-VR2-14', """WITH runs AS(SELECT t.run_id,EXISTS(SELECT 1 FROM dim_signal s WHERE s.object_key=t.object_key) has_signals FROM fact_test_run t
              WHERE t.system_code='JLA' AND t.in_default_scope AND t.is_primary_for_analysis AND t.stream='logbook' AND strftime(t.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m')='2026-10')
            SELECT count(*),count(*) FILTER(WHERE has_signals),count(*) FILTER(WHERE has_signals AND NOT EXISTS(SELECT 1 FROM measurement_window_index w WHERE w.window_type='test_run' AND w.anchor_id=runs.run_id AND w."rows">0)),count(*) FILTER(WHERE NOT has_signals) FROM runs""")[0]
        return dict(october_jla_runs=r[0], with_signals=r[1], missing_window=r[2], runs_without_signals=r[3]), r[0] == 33 and r[2] == 0
    guarded('R2-14', 'a test_run window for every October JLA run whose object has signals', 'EV-VR2-14', r214)

    def r215():
        rows = query('EV-VR2-15', """SELECT s.system_code,count(DISTINCT w.signal_id),count(*) FROM measurement_window w JOIN dim_signal s USING(signal_id) WHERE w.window_type='outage_15jul' GROUP BY 1 ORDER BY 1""")
        miss = query('EV-VR2-15b', """WITH want AS(SELECT f.signal_id,f.ts_utc FROM fact_measurement f JOIN dim_signal s USING(signal_id)
              WHERE (s.system_code LIKE 'E%' OR s.system_code IN ('SGA','JLA')) AND f.ts_utc BETWEEN TIMESTAMPTZ '2026-07-15 17:00:00+00' AND TIMESTAMPTZ '2026-07-16 14:00:00+00'),
            got AS(SELECT signal_id,ts_utc FROM measurement_window WHERE window_type='outage_15jul')
            SELECT (SELECT count(DISTINCT signal_id) FROM want),(SELECT count(*) FROM want),(SELECT count(*) FROM (SELECT * FROM want EXCEPT ALL SELECT * FROM got)),(SELECT count(*) FROM (SELECT * FROM got EXCEPT ALL SELECT * FROM want))""")[0]
        return dict(per_system=rows, expected_signals=miss[0], expected_rows=miss[1], missing_rows=miss[2], extra_rows=miss[3]), bool(rows) and all(re.match(r'^(E|SGA|JLA)', r[0]) for r in rows) and miss[2] == 0 and miss[3] == 0
    guarded('R2-15', 'outage_15jul window exists, lists signals per system (E*, EUE, SGA, JLA) and holds exactly every such signal-minute', 'EV-VR2-15', r215)

    def r216():
        rows = query('EV-VR2-16', """SELECT b.signal_id,p.signal_id,count(*),round(100.0*count(*) FILTER(WHERE fb.v_avg IS NOT DISTINCT FROM fp.v_avg)/count(*),3)
            FROM dim_signal b JOIN dim_signal p ON p.signal_id=b.primary_signal_id JOIN fact_measurement fb ON fb.signal_id=b.signal_id JOIN fact_measurement fp ON fp.signal_id=p.signal_id AND fp.ts_utc=fb.ts_utc
            WHERE b.is_backup GROUP BY 1,2 ORDER BY 1""")
        return [dict(backup=a, primary=b, shared_minutes=c, equal_average_pct=d) for a, b, c, d in rows], len(rows) == 9
    guarded('R2-16', 'agreement reported for each of the 9 backup signals', 'EV-VR2-16', r216)

    def r217():
        r = query('EV-VR2-17', """WITH need AS(
              SELECT 'system_code' t,system_code v FROM dim_object UNION SELECT 'system_code',system_code FROM dim_signal
              UNION SELECT 'object_class',object_class FROM dim_object UNION SELECT 'quantity',quantity FROM dim_signal UNION SELECT 'unit',unit FROM dim_signal
              UNION SELECT 'family_group',family_group FROM fact_episode UNION SELECT 'window_type',window_type FROM measurement_window_index
              UNION SELECT 'melding',state FROM fact_episode UNION SELECT 'melding',melding FROM (SELECT melding,count(*) n FROM fact_event GROUP BY 1 ORDER BY 2 DESC,1 LIMIT 100))
            SELECT count(*),count(*) FILTER(WHERE l.raw_value IS NULL),(SELECT count(*) FROM dim_label WHERE label_en LIKE 'Untranslated%'),(SELECT max(length(short_label_en)) FROM dim_label)
            FROM need n LEFT JOIN dim_label l ON l.label_type=n.t AND l.raw_value IS NOT DISTINCT FROM n.v WHERE n.v IS NOT NULL""")[0]
        return dict(required=r[0], missing=r[1], untranslated=r[2], max_short_label=r[3]), r[1] == 0 and r[2] == 0 and r[3] <= 25
    guarded('R2-17', 'dim_label covers 100% of the required label scope; short labels at most 25 characters', 'EV-VR2-17', r217)

    def r218():
        claims = list(csv.DictReader((OUT / 'reports/f2_claims.csv').open(encoding='utf-8-sig')))
        evidence = list(csv.DictReader((OUT / 'reports/f2_evidence_register.csv').open(encoding='utf-8-sig')))
        cids = [c['claim_id'] for c in claims]
        eids = [e['evidence_id'] for e in evidence]
        saved = {f.stem for f in (ROOT / 'foundation/sql').glob('EV-V*')}
        cited = {s.strip() for c in claims for s in re.split('[;, ]+', c.get('evidence_ids', '')) if s.strip()}
        missing_refs = sorted(x for x in cited if x not in eids and x not in saved)
        r26, r27 = f1.get('R-26', {}), f1.get('R-27', {})
        short = query('EV-VR2-18', 'SELECT count(*) FROM dim_signal WHERE length(short_name_en)>30')[0][0]
        ok = len(cids) == len(set(cids)) and len(eids) == len(set(eids)) and not missing_refs and r26.get('passed') and r27.get('passed') and short == 0 and cids
        return dict(claims=len(cids), evidence=len(eids), missing_references=missing_refs, no_em_dash=r26.get('passed'), all_columns_documented=r27.get('passed'), short_names_over_30=short), ok
    guarded('R2-18', 'claim and evidence IDs unique; no em dash (R-26); every column documented (R-27)', 'EV-VR2-18', r218)

    # Results page check against the F2 results contract
    def page():
        draft = (OUT / 'reports/f2_notion_page.md').read_text(encoding='utf-8')
        absent = [s for s in F2_PAGE_SECTIONS if not re.search(r'^## \d+\. ' + re.escape(s), draft, re.M | re.I)]
        absent += [c for c in [f'RP-0{i}' for i in range(1, 7)] + [f'R2-{i:02d}' for i in range(1, 19)] if c not in draft]
        lengths, current = [], 0
        for line in draft.splitlines() + ['']:
            if line.startswith('|'):
                current += 1
            elif current:
                lengths.append(max(current - 2, 0))
                current = 0
        summary = draft.split('## 1. Summary', 1)[-1].split('## 2.', 1)[0]
        bullets = sum(line.startswith('- ') for line in summary.splitlines())
        if lengths and max(lengths) > 60:
            absent.append(f'table over 60 rows: {max(lengths)}')
        if bullets > 12:
            absent.append(f'summary bullets {bullets}')
        if chr(8212) in draft:
            absent.append('em dash')
        return dict(problems=absent, max_table_rows=max(lengths or [0]), summary_bullets=bullets), not absent
    guarded('PAGE-F2', '16 sections in order, every RP and R2 ID, tables at most 60 rows, at most 12 summary bullets', 'EV-VPAGEF2', page)


def spot_checks(con, query):
    """10 seeded spot checks: 4 fact_measurement rows against the source, 2 aggregates, 2 windows, 2 patched F1 rows."""
    random.seed(20261117)
    out = []

    def rec(table, sample, passed, observed):
        out.append(dict(spot_check_id=f'EV-VFS{len(out) + 1:02d}', table=table, sample_id=sample, method='Independent recomputation from source or base table', passed=bool(passed), observed=json.dumps(observed, default=str)))

    # Two uniform rows plus two flagged rows (placeholder, then out of range) so that every mask is exercised.
    seed = random.randrange(2 ** 31)
    picks = query('EV-VFS_SAMPLE_fact', f"""(SELECT f.signal_id,f.ts_utc,f.month,s.signal_name FROM fact_measurement f JOIN dim_signal s USING(signal_id) ORDER BY hash(f.signal_id,f.ts_utc,{seed}) LIMIT 2)
        UNION ALL (SELECT f.signal_id,f.ts_utc,f.month,s.signal_name FROM fact_measurement f JOIN dim_signal s USING(signal_id) WHERE f.placeholder_mask>0 ORDER BY hash(f.signal_id,f.ts_utc,{seed}) LIMIT 1)
        UNION ALL (SELECT f.signal_id,f.ts_utc,f.month,s.signal_name FROM fact_measurement f JOIN dim_signal s USING(signal_id) WHERE f.out_of_range_mask>0 ORDER BY hash(f.signal_id,f.ts_utc,{seed}) LIMIT 1)""")
    for sid, ts, month, name in picks:
        try:
            srow = con.execute(f"SELECT type_meting,Meting FROM {src(month)} WHERE Naam=? AND CAST(tijd_utc AS TIMESTAMPTZ)=?", [name, ts]).fetchall()
            frow = con.execute('SELECT v_value,v_avg,v_min,v_max,present_mask,null_mask,placeholder_mask,suspect_mask,out_of_range_mask FROM fact_measurement WHERE signal_id=? AND ts_utc=?', [sid, ts]).fetchone()
            lo, hi = con.execute('SELECT plausible_low,plausible_high FROM dim_signal WHERE signal_id=?', [sid]).fetchone()
            labels = dict(con.execute('SELECT value,label FROM dim_placeholder WHERE signal_id=?', [sid]).fetchall())
            got = {t: v for t, v in srow}
            want_ph = sum(STAT_BITS[t][1] for t, v in got.items() if v is not None and labels.get(v) == 'placeholder')
            want_su = sum(STAT_BITS[t][1] for t, v in got.items() if v is not None and labels.get(v) == 'unknown')
            want_oor = sum(STAT_BITS[t][1] for t, v in got.items() if v is not None and labels.get(v) != 'placeholder' and (v < lo or v > hi))
            ok = len(srow) == len(got) and all(got.get(t) == frow[i] for i, t in enumerate(['Value', 'Average', 'Min', 'Max']) if t in got) \
                and frow[4] == sum(STAT_BITS[t][1] for t in got) and frow[5] == sum(STAT_BITS[t][1] for t, v in got.items() if v is None) \
                and frow[6] == want_ph and frow[7] == want_su and frow[8] == want_oor
            rec('fact_measurement', f'{sid}@{ts}', ok, dict(source=got, stored=frow, expected_masks=(want_ph, want_su, want_oor)))
        except Exception as error:
            rec('fact_measurement', f'{sid}@{ts}', False, type(error).__name__)
    # One hourly row from a flagged hour and one at random; every column recomputed from the source file.
    hours = query('EV-VFS_SAMPLE_hourly', f"""(SELECT h.*,s.signal_name FROM agg_signal_hourly h JOIN dim_signal s USING(signal_id) WHERE h.n_placeholder>0 OR h.n_out_of_range>0 ORDER BY hash(h.signal_id,h.hour_start_utc,{seed}) LIMIT 1)
        UNION ALL (SELECT h.*,s.signal_name FROM agg_signal_hourly h JOIN dim_signal s USING(signal_id) WHERE h.n_placeholder=0 ORDER BY hash(h.signal_id,h.hour_start_utc,{seed}) LIMIT 1)""")
    cols = [d[0] for d in con.execute(f'SELECT h.*,s.signal_name FROM agg_signal_hourly h JOIN dim_signal s USING(signal_id) LIMIT 0').description]
    for row in hours:
        h = dict(zip(cols, row))
        sid, hour = h['signal_id'], h['hour_start_utc']
        try:
            r = con.execute(f"""WITH x AS(SELECT CAST(tijd_utc AS TIMESTAMPTZ) ts,type_meting t,Meting v FROM {src()} WHERE Naam=? AND CAST(tijd_utc AS TIMESTAMPTZ)>? AND CAST(tijd_utc AS TIMESTAMPTZ)<=?+INTERVAL 1 HOUR),
                p AS(SELECT value FROM dim_placeholder WHERE signal_id=? AND label='placeholder'),
                ok AS(SELECT * FROM x WHERE v IS NOT NULL AND v NOT IN (SELECT value FROM p))
                SELECT (SELECT count(DISTINCT ts) FROM x),(SELECT count(*) FROM ok WHERE t='Average'),(SELECT min(v) FROM ok WHERE t='Min'),(SELECT max(v) FROM ok WHERE t='Max'),
                  (SELECT avg(v) FROM ok WHERE t='Average'),(SELECT arg_max(v,ts) FROM ok WHERE t='Value'),(SELECT stddev_samp(v) FROM ok WHERE t='Average'),
                  (SELECT count(DISTINCT ts) FROM x WHERE v IS NULL),(SELECT count(DISTINCT ts) FROM x WHERE v IN (SELECT value FROM p))""", [h['signal_name'], hour, hour, sid]).fetchone()
            near = lambda a, b: (a is None and b is None) or (a is not None and b is not None and abs(a - b) < 1e-9 * max(1, abs(a)))
            stored = (h['n_observed'], h['n_valid'], h['min'], h['max'], h['mean'], h['last'], h['std_avg'], h['n_null'], h['n_placeholder'])
            ok = r[0] == stored[0] and r[1] == stored[1] and r[7] == stored[7] and r[8] == stored[8] and all(near(a, b) for a, b in zip(r[2:7], stored[2:7]))
            rec('agg_signal_hourly', f'{sid}@{hour}', ok, dict(source=r, stored=stored))
        except Exception as error:
            rec('agg_signal_hourly', f'{sid}@{hour}', False, type(error).__name__)
    wins = query('EV-VFS_SAMPLE_window', f"SELECT window_id,start_utc,end_utc,\"rows\" FROM measurement_window_index WHERE \"rows\">0 ORDER BY hash(window_id,{random.randrange(2**31)}) LIMIT 2")
    for wid, a, b, nrows in wins:
        try:
            names = [r[0] for r in con.execute('SELECT DISTINCT s.signal_name FROM measurement_window w JOIN dim_signal s USING(signal_id) WHERE window_id=?', [wid]).fetchall()]
            n, total, nulls = con.execute(f"SELECT count(DISTINCT (Naam,tijd_utc)),sum(Meting),count(*)-count(Meting) FROM {src()} WHERE list_contains(?,Naam) AND CAST(tijd_utc AS TIMESTAMPTZ) BETWEEN ? AND ?", [names, a, b]).fetchone()
            wtotal, wnulls = con.execute('SELECT sum(coalesce(v_value,0)+coalesce(v_avg,0)+coalesce(v_min,0)+coalesce(v_max,0)),sum(bit_count(null_mask)) FROM measurement_window WHERE window_id=?', [wid]).fetchone()
            ok = n == nrows and nulls == wnulls and abs((total or 0) - (wtotal or 0)) <= 1e-6 * max(1, abs(total or 0))
            rec('measurement_window', wid, ok, dict(source_signal_minutes=n, window_rows=nrows, source_sum=total, window_sum=wtotal, source_nulls=nulls, window_nulls=wnulls))
        except Exception as error:
            rec('measurement_window', wid, False, type(error).__name__)
    logbook = (ROOT / 'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet').as_posix()
    ep = query('EV-VFS_SAMPLE_fan', f"SELECT episode_id,start_event_id,end_event_id,direction FROM fact_episode WHERE family_group='fan_running' AND end_utc IS NOT NULL ORDER BY hash(episode_id,{random.randrange(2**31)}) LIMIT 1")
    for eid, start, end, direction in ep:
        try:
            rows = con.execute(f"SELECT file_row_number,melding,klasse,richting FROM read_parquet('{logbook}',file_row_number=true) WHERE file_row_number IN (?,?)",
                               [int(start.split(':')[1]), int(end.split(':')[1])]).fetchall()
            d = {r[0]: r for r in rows}
            s, e = d.get(int(start.split(':')[1])), d.get(int(end.split(':')[1]))
            want = {'Ingeschakeld Rechtsom': 'clockwise', 'Ingeschakeld Linksom': 'anticlockwise'}
            ok = s and e and s[2] == 'actief' and s[3] == 'komt' and e[3] == 'gaat' and s[1] == e[1] and want.get(s[1]) == direction
            rec('fact_episode (fan_running)', eid, ok, dict(start=s[1:] if s else None, end=e[1:] if e else None, direction=direction))
        except Exception as error:
            rec('fact_episode (fan_running)', eid, False, type(error).__name__)
    link = query('EV-VFS_SAMPLE_link', f"""SELECT l.incident_id,l.candidate_id,l.relation,l.object_class,e.start_utc,e.end_utc,i.start_utc,i.end_utc FROM link_incident_driver l
        JOIN fact_incident i USING(incident_id) LEFT JOIN fact_episode e ON e.episode_id=l.candidate_id ORDER BY hash(l.incident_id,l.candidate_id,l.relation,{random.randrange(2**31)}) LIMIT 1""")
    for inc, cand, rel, cls, cs, ce, istart, iend in link:
        if rel == 'active_during':
            ok = cs is not None and cs < istart and (ce is None or ce > istart)
        elif rel.startswith('start'):
            off = abs(((cs or con.execute("SELECT ts_utc FROM fact_event WHERE event_id=?", [cand]).fetchone()[0]) - istart).total_seconds())
            ok = off <= (2 if rel == 'start_match' else 60)
        else:
            ok = ce is not None and abs((ce - iend).total_seconds()) <= (2 if rel == 'end_match' else 60)
        rec('link_incident_driver', f'{inc}/{cand}/{rel}', ok and cls != 'availability_indicator', dict(relation=rel, object_class=cls))
    return out
