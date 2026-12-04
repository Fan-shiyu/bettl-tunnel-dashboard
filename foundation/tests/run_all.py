"""Independent F1 verification. Run locally after the producer has finished.

The verifier reads exported Parquet and the two explicitly allowed source files.
It never imports producer transformation code or writes source data.
"""
from pathlib import Path
import argparse
import csv
import datetime as dt
import json
import os
import random
import re
import shutil
import sys
import duckdb
import psutil

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'foundation_output'
VERIFY = OUT / 'verification'
SQL = ROOT / 'foundation/sql'
CHECKS = []


def write_csv(path, rows, columns):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--loop', type=int, default=1)
    parser.add_argument('--prefix', default='f2_', help="Output file prefix in foundation_output/verification; '' reproduces the F1 round files.")
    args = parser.parse_args()
    P = args.prefix
    VERIFY.mkdir(parents=True, exist_ok=True)
    SQL.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("SET TimeZone='Europe/Amsterdam'")
    cores=os.cpu_count() or 1
    memory=int(psutil.virtual_memory().total*.6)
    temporary=VERIFY/'tmp';temporary.mkdir(exist_ok=True)
    con.execute(f'SET threads={cores}')
    con.execute(f"SET memory_limit='{memory}B'")
    con.execute("SET temp_directory='"+temporary.as_posix()+"'")
    (VERIFY/'verifier_runtime_settings.json').write_text(json.dumps(dict(threads=cores,memory_limit_bytes=memory,temp_directory=str(temporary.relative_to(ROOT)),free_disk_bytes=shutil.disk_usage(ROOT).free),indent=2)+'\n',encoding='utf-8')
    tables = {}
    for path in (OUT / 'tables').glob('*.parquet'):
        tables[path.stem] = str(path).replace('\\', '/')
    for folder in (OUT / 'tables').iterdir():
        if folder.is_dir() and '.' not in folder.name:
            tables[folder.name] = str(folder / '**/*.parquet').replace('\\', '/')
    for table, path in tables.items():
        con.execute(f"CREATE VIEW {table} AS SELECT * FROM read_parquet('{path}',union_by_name=true,hive_partitioning=true)")
    unmatched_csv=OUT/'reports/unmatched_objects.csv'
    if unmatched_csv.exists():
        con.execute("CREATE VIEW listed_unmatched AS SELECT * FROM read_csv('"+unmatched_csv.as_posix()+"',header=true,all_varchar=true)")
    elif 'fact_unmatched_object' in tables:
        con.execute('CREATE VIEW listed_unmatched AS SELECT * FROM fact_unmatched_object')

    def query(evidence, sql, params=None):
        sql=re.sub(r'(?<![\w\"])window(?![\w\"])','"window"',sql)
        (SQL / (evidence + '.sql')).write_text(sql + ';\n', encoding='utf-8')
        return con.execute(sql, params or []).fetchall()

    def check(number, sql, expected=None, predicate=None):
        evidence = f'EV-V{number:02d}'
        if expected is None:
            expected={
                2:{0:3696682,1:1756,2:2976,3:1621,4:27305,5:8,8:99,12:6462044,9:0},
                7:'Approximately 96.1 percent; exact observed coverage reported',
                16:'Gap0:47/39 full/operational;10:39/32;60:32/28;300:28/24; gap10 at least60s:23/18; at least300s:12/9',
                17:'15Jul18.44h;4Aug7.85h;26Sep92.62h;2Oct480.70h; final two expiry36.00h; tolerance0.1h',
                19:'At least1 end_match for *T.95=SGA000JP01 on23Aug',
                22:'All differences0; absolute floating-point tolerance0.000001',
            }.get(number,'Specified reference condition')
        try:
            result = query(evidence, sql)
            observed = result[0][0] if len(result) == 1 and len(result[0]) == 1 else result
            passed = predicate(observed) if predicate else observed == expected
            CHECKS.append(dict(check=f'R-{number:02d}', expected=json.dumps(expected, default=str), observed=json.dumps(observed, default=str), passed=bool(passed), evidence_id=evidence))
        except Exception as error:
            CHECKS.append(dict(check=f'R-{number:02d}', expected=json.dumps(expected, default=str), observed=type(error).__name__ + ': ' + str(error).splitlines()[0], passed=False, evidence_id=evidence))

    check(1, "SELECT stream,count(*) FROM fact_event GROUP BY 1 ORDER BY 1", [('logbook',10192491),('testhistorie',2441360)], lambda x: dict(x) == {'logbook':10192491,'testhistorie':2441360})
    check(2, "SELECT cast(prioklasse AS INTEGER),count(*) FROM fact_event WHERE stream='logbook' GROUP BY 1 ORDER BY 1", predicate=lambda x: dict(x) == {0:3696682,1:1756,2:2976,3:1621,4:27305,5:8,8:99,12:6462044})
    check(3, 'SELECT count(*)-count(DISTINCT event_id) FROM fact_event', 0)
    check(4, 'SELECT count(*) FROM fact_event WHERE failure_strict AND NOT failure_broad', 0)
    check(5, "SELECT sum(failure_strict::INTEGER),sum(failure_broad::INTEGER) FROM fact_event WHERE stream='logbook' AND window='operational'", [(4190,14432)])
    check(6, "SELECT sum(failure_strict::INTEGER),sum(failure_broad::INTEGER) FROM fact_event WHERE stream='logbook' AND window='commissioning'", [(10891,50819)])
    check(7, "SELECT 100.0*sum(o.in_master_list::INTEGER)/count(*) FROM fact_event e LEFT JOIN dim_object o USING(object_key) WHERE stream='logbook'", predicate=lambda x: 95.9 < x < 96.3)
    check(8, "SELECT count(*) FILTER(WHERE object_class='physical_fan'),count(*) FILTER(WHERE object_class='physical_fan' AND cast(tube AS VARCHAR)='1'),count(*) FILTER(WHERE object_class='physical_fan' AND cast(tube AS VARCHAR)='2'),count(*) FILTER(WHERE object_class='ventilation_system') FROM dim_object", [(32,16,16,2)])
    check(9, "SELECT building_part,count(*) FROM dim_object WHERE object_class='drainage_pump' GROUP BY 1 ORDER BY 1", [('T.81',3),('T.95',3)])
    check(10, 'SELECT count(*) FROM dim_rule', 50)
    check(11, "SELECT count(*) FROM dim_priority_regime WHERE system_code IN ('CSA','CUA','EKC','EKE','EUE','JLA','JLB','JPA','SCA','SMC') AND switch_date_5pct=DATE '2026-09-03'", 10)
    # P-05: warning levels only 319/9; all four indicator levels (including the normal Geen actie state) 436/12.
    check(12, "SELECT count(*) FILTER(WHERE state<>'Geen actie'),count(*) FILTER(WHERE state<>'Geen actie' AND end_status='unknown_end'),count(*),count(*) FILTER(WHERE end_status='unknown_end') FROM fact_episode WHERE family_group='indicator_level'", [(319,9,436,12)])
    # P-05: with the approved backup fallback 24,692 starts (north 8/8/14,468, south 5/12/10,191); original copy only 24,671.
    check(13, "SELECT o.building_part,regexp_extract(e.object_key,'([123])$',1),count(*),count(*) FILTER(WHERE NOT e.tag_dubbel) FROM fact_episode e JOIN dim_object o USING(object_key) WHERE family_group='pump_running' AND e.is_primary_for_analysis GROUP BY 1,2 ORDER BY 1,2", expected='North pumps 1/2/3: 8/8/14,468; south pumps 1/2/3: 5/12/10,191; total 24,692; original-primary only 24,671', predicate=lambda x: len(x)==6 and {(a,b):c for a,b,c,d in x}=={('T.81','1'):8,('T.81','2'):8,('T.81','3'):14468,('T.95','1'):5,('T.95','2'):12,('T.95','3'):10191} and sum(r[2] for r in x)==24692 and sum(r[3] for r in x)==24671)
    check(14, "SELECT o.building_part,count(*) FROM fact_episode e JOIN dim_object o USING(object_key) WHERE family_group='pump_running' AND e.is_primary_for_analysis AND cast(start_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE)=DATE '2026-10-25' GROUP BY 1 ORDER BY 1", [('T.81',246),('T.95',383)])
    check(15, "SELECT count(*),count(*) FILTER(WHERE family_group='component_unavailable'),count(*) FILTER(WHERE family_group='indicator_level'),count(*) FILTER(WHERE family_group='indicator_level' AND state='Geen actie' AND long_class<>'normal_state') FROM fact_episode WHERE duration_s>604800 AND family_group IN ('component_unavailable','indicator_level')", [(36,21,15,0)])
    check(16, "SELECT gap_seconds,count(*),count(*) FILTER(WHERE window='operational'),count(*) FILTER(WHERE duration_h*3600>=60),count(*) FILTER(WHERE duration_h*3600>=60 AND window='operational'),count(*) FILTER(WHERE duration_h*3600>=300),count(*) FILTER(WHERE duration_h*3600>=300 AND window='operational') FROM fact_incident GROUP BY 1 ORDER BY 1", predicate=lambda x: [(r[0],r[1],r[2]) for r in x]==[(0,47,39),(10,39,32),(60,32,28),(300,28,24)] and next(r[3:] for r in x if r[0]==10)==(23,18,12,9))
    check(17, "SELECT cast(start_utc AS DATE),duration_h,iw_to_expiry_h FROM fact_incident WHERE is_default AND cast(start_utc AS DATE) IN (DATE '2026-07-15',DATE '2026-08-04',DATE '2026-09-26',DATE '2026-10-02') ORDER BY 1", predicate=lambda x: len(x)==4 and all(abs(row[1]-want)<.1 for row,want in zip(x,[18.44,7.85,92.62,480.70])) and all(abs(row[2]-36)<.01 for row in x[2:]))
    check(18, "SELECT count(DISTINCT relation) FROM link_incident_driver l JOIN fact_incident i USING(incident_id) WHERE i.is_default AND cast(i.start_utc AS DATE)=DATE '2026-10-02' AND object_key='*T.92=PJA000EA01' AND relation IN ('start_match','end_match')", 2)
    check(19, "SELECT count(*) FROM link_incident_driver l JOIN fact_incident i USING(incident_id) WHERE i.is_default AND cast(i.end_utc AS DATE)=DATE '2026-08-23' AND object_key='*T.95=SGA000JP01' AND relation='end_match'", predicate=lambda x:x>=1)
    # P-05: PLC-format default scope 240/0; both formats (original copy) 465/83.
    check(20, "WITH s AS(SELECT unnest(['logbook','testhistorie']) stream) SELECT s.stream,count(t.run_id) FILTER(WHERE t.run_format='plc' AND t.in_default_scope AND t.is_primary_for_analysis),count(t.run_id) FILTER(WHERE NOT t.tag_dubbel) FROM s LEFT JOIN fact_test_run t USING(stream) GROUP BY 1 ORDER BY 1", [('logbook',240,465),('testhistorie',0,83)])
    # P-05: October fan (JLA) runs 33 (28 passed, 3 failed, 2 none); all systems 40 (34, 3, 3).
    check(21, "SELECT outcome,count(*) FILTER(WHERE system_code='JLA'),count(*) FROM fact_test_run WHERE is_primary_for_analysis AND in_default_scope AND stream='logbook' AND start_utc>=TIMESTAMPTZ '2026-10-01 00:00:00+02' GROUP BY 1 ORDER BY 1", [('failed',3,3),('none',2,3),('passed',28,34)])
    aggregate_sql=[]
    for metric,predicate in [('events_total','is_primary_for_analysis'),('failure_strict','is_primary_for_analysis AND failure_strict'),('failure_broad','is_primary_for_analysis AND failure_broad')]:
        aggregate_sql.append(f"SELECT '{metric}' metric,(SELECT sum({metric}) FROM agg_daily_object)-(SELECT count(*) FROM fact_event WHERE {predicate}) difference")
    for family in ['pump_running','fan_running','component_unavailable','storing','indicator_level','other_state']:
        for metric,expression in [('starts','count(*)'),('closed_hours','sum(duration_s)/3600'),('flicker_count','count(*) FILTER(WHERE flicker)')]:
            column=family+'_'+metric
            aggregate_sql.append(f"SELECT '{column}',(SELECT sum({column}) FROM agg_daily_object)-(SELECT {expression} FROM fact_episode WHERE is_primary_for_analysis AND family_group='{family}')")
            aggregate_sql.append(f"SELECT '{column}_system',(SELECT sum({column}) FROM agg_daily_system)-(SELECT sum({column}) FROM agg_daily_object)")
    for metric,predicate in [('test_runs','is_primary_for_analysis AND in_default_scope'),('test_failed',"is_primary_for_analysis AND in_default_scope AND outcome='failed'")]:
        aggregate_sql.append(f"SELECT '{metric}',(SELECT sum({metric}) FROM agg_daily_object)-(SELECT count(*) FROM fact_test_run WHERE {predicate})")
    check(22,' UNION ALL '.join(aggregate_sql),predicate=lambda x:all(r[1] is not None and abs(r[1])<1e-6 for r in x))
    facts = [t for t in tables if t.startswith('fact_') and 'object_key' in [r[0] for r in con.execute(f'DESCRIBE {t}').fetchall()]]
    unmatched_condition=" AND NOT EXISTS(SELECT 1 FROM listed_unmatched u WHERE u.object_key IS NOT DISTINCT FROM f.object_key)" if con.execute("SELECT count(*) FROM information_schema.tables WHERE table_name='listed_unmatched'").fetchone()[0] else ''
    check(23, 'SELECT sum(n) FROM ('+' UNION ALL '.join(f'SELECT count(*) n FROM {t} f LEFT JOIN dim_object o USING(object_key) WHERE o.object_key IS NULL'+unmatched_condition for t in facts)+')', 0)
    # P-05: 2025-12-29 to 2026-10-27 inclusive is 303 days.
    check(24, "SELECT count(*),count(DISTINCT local_date),min(local_date),max(local_date) FROM dim_calendar", [(303,303,dt.date(2025,12,29),dt.date(2026,10,27))])
    if 'state_sequence_audit' in tables:
        check(29,'SELECT duplicate_starts,r2_starts-r1_starts,length(scope_note)>0 FROM state_sequence_audit',[(51625,51625,True)])
    else:
        check(29, 'SELECT sum(duplicate_starts) FROM fact_episode', 51625)

    def file_check(number, observed, passed, expected):
        CHECKS.append(dict(check=f'R-{number:02d}', expected=str(expected), observed=json.dumps(observed,default=str), passed=bool(passed), evidence_id=f'EV-V{number:02d}'))

    try:
        claims=list(csv.DictReader((OUT/'reports/claims.csv').open(encoding='utf-8-sig')))
        evidence=list(csv.DictReader((OUT/'reports/evidence_register.csv').open(encoding='utf-8-sig')))
        cid=[r.get('claim_id') for r in claims]; eid=[r.get('evidence_id') for r in evidence]
        cited=[s.strip() for r in claims for s in re.split('[;,| ]+',r.get('evidence_ids','')) if s.strip()]
        file_check(25, [len(cid),len(eid),len(set(cited)-set(eid))],len(cid)==len(set(cid)) and len(eid)==len(set(eid)) and not set(cited)-set(eid),'unique IDs, zero missing references')
    except Exception as error:
        file_check(25,type(error).__name__,False,'claim/evidence files exist')
    written=[p for folder in [ROOT/'foundation',OUT/'reports',VERIFY] for p in folder.rglob('*') if p.is_file() and p.suffix in ('.py','.sql','.md','.csv','.json','.txt')]
    bad=[str(p.relative_to(ROOT)) for p in written if chr(8212) in p.read_text(encoding='utf-8-sig',errors='replace')]
    string_scans=[]
    for table in tables:
        columns=[r[0] for r in con.execute(f'DESCRIBE {table}').fetchall() if r[1]=='VARCHAR']
        if columns:
            condition=' OR '.join('contains("'+c.replace('"','""')+'",chr(8212))' for c in columns)
            string_scans.append(f"SELECT '{table}' table_name,count(*) bad_rows FROM {table} WHERE {condition}")
    if string_scans:
        for table,count in query('EV-V26_TABLES',' UNION ALL '.join(string_scans)):
            if count: bad.append(f'{table}:{count} rows')
    file_check(26,bad,not bad,'zero files with U+2014')
    readme=(ROOT/'foundation/README.md').read_text(encoding='utf-8') if (ROOT/'foundation/README.md').exists() else ''
    missing=[f'{t}.{col[0]}' for t in tables for col in con.execute(f'DESCRIBE {t}').fetchall() if col[0] not in readme]
    generic_dictionary=readme.count('computed by the saved production query')
    file_check(27,{'missing_columns':missing,'generic_column_definitions':generic_dictionary},not missing and generic_dictionary==0,'every column has a meaningful definition, rule, and tests; every table has its exact grain and key')

    spots=spot_checks(con,tables,query)
    file_check(28,[len(spots),sum(r['passed'] for r in spots)],len(spots)==10 and all(r['passed'] for r in spots),'10 passing independent source spot checks')
    write_csv(VERIFY/(P+'spot_checks.csv'),spots,['spot_check_id','table','sample_id','method','passed','observed'])
    draft=(OUT/'reports/results_page_draft.md').read_text(encoding='utf-8') if (OUT/'reports/results_page_draft.md').exists() else ''
    headings=['Summary','Table inventory','Reference checks','Dimension samples','Incidents','Driver summary','Pumps','Test runs','Long episodes','Failure counts','Coverage matrix','Verification loop log','Open issues','Decisions applied','Appendix']
    absent=[h for h in headings if h.lower() not in draft.lower()]
    absent += [f'R-{n:02d}' for n in range(1,31) if f'R-{n:02d}' not in draft]
    if re.search(r'\|\s*Verifier pending\s*\|',draft): absent.append('Reference checks and verification loop numbers remain placeholders')
    coverage_path=OUT/'reports/coverage_matrix.csv'
    if coverage_path.exists():
        with coverage_path.open(encoding='utf-8-sig') as handle:
            unfinished=[r['requirement_id'] for r in csv.DictReader(handle) if r['status']=='Not started']
        if unfinished: absent.append('Coverage matrix contains unfinished rows:'+','.join(unfinished))
    inventory=draft.split('## 2. Table inventory',1)[-1].split('## 3.',1)[0]
    for field in ['grain','tests passed','tests failed']:
        if field not in inventory.lower().replace('_',' '): absent.append('Table inventory: '+field)
    if not re.search(r'coverage.{0,50}status counts',draft,re.IGNORECASE) and 'status | count' not in draft.lower(): absent.append('Coverage status counts')
    table_lengths=[];current=0
    for line in draft.splitlines()+['']:
        if line.startswith('|'): current+=1
        elif current:
            table_lengths.append(max(current-2,0));current=0
    if table_lengths and max(table_lengths)>60: absent.append(f'Embedded table exceeds 60 rows: {max(table_lengths)}')
    summary=draft.split('## 1. Summary',1)[-1].split('## 2.',1)[0]
    summary_bullets=sum(line.startswith('- ') for line in summary.splitlines())
    if summary_bullets>12: absent.append(f'Summary exceeds 12 bullets: {summary_bullets}')
    file_check(30,absent,not absent,'15 required sections and 30 reference IDs; manual numerical review required')
    # F2: patch checks RP-01 to RP-06, measurement checks R2-01 to R2-18, results page and 10 F2 spot checks.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import f2_checks
    f2_checks.run(con,tables,query,CHECKS,P)
    f2_spots=f2_checks.spot_checks(con,query)
    write_csv(VERIFY/(P+'measurement_spot_checks.csv'),f2_spots,['spot_check_id','table','sample_id','method','passed','observed'])
    CHECKS.append(dict(check='SPOT-F2',expected='10 passing F2 spot checks (4 fact_measurement, 2 aggregates, 2 windows, 2 patched F1 tables)',observed=json.dumps([len(f2_spots),sum(r['passed'] for r in f2_spots)]),passed=len(f2_spots)==10 and all(r['passed'] for r in f2_spots),evidence_id='EV-VFS'))
    CHECKS.sort(key=lambda r:r['check'])
    # Check all declared table keys independently of the reference-value checks.
    keys={'dim_object':['object_key'],'dim_system':['system_code'],'dim_rule':['rule_id'],'dim_calendar':['local_date'],'dim_priority_regime':['system_code'],'fact_event':['event_id'],'fact_episode':['episode_id'],'fact_incident':['incident_id'],'fact_test_run':['run_id'],'agg_daily_object':['local_date','object_key'],'agg_daily_system':['local_date','system_code','tube'],'dim_signal':['signal_id'],'fact_measurement':['signal_id','ts_utc'],'measurement_coverage':['signal_id','local_date'],'agg_signal_hourly':['signal_id','hour_start_utc'],'agg_signal_daily':['signal_id','local_date'],'dim_placeholder':['signal_id','value'],'dim_label':['label_type','raw_value'],'measurement_window':['window_id','signal_id','ts_utc'],'measurement_window_index':['window_id']}
    for table,columns in keys.items():
        if table not in tables: continue
        try:
            actual=query('EV-VKEY_'+table,f"SELECT count(*)-count(DISTINCT row({','.join(columns)})) FROM {table}")[0][0]
            CHECKS.append(dict(check='KEY-'+table,expected='0',observed=str(actual),passed=actual==0,evidence_id='EV-VKEY_'+table))
        except Exception as error:
            CHECKS.append(dict(check='KEY-'+table,expected='0',observed=type(error).__name__,passed=False,evidence_id='EV-VKEY_'+table))
    required={
        'dim_object':'object_key building_part tube zone system_code tag_code description typical object_class kilometre plc has_backup in_master_list in_rules first_seen_utc last_seen_utc logbook_rows_primary display_name_en',
        'dim_system':'system_code name_nl name_en objects logbook_rows_primary in_rules',
        'dim_rule':'rule_id object_key raw_cic_code level description threshold_text matched_in_dim_object',
        'dim_calendar':'local_date window is_go_live is_strike is_clock_change known_event_label known_event_provenance has_logbook has_test_history logbook_rows test_history_rows',
        'dim_priority_regime':'system_code switch_date_5pct switch_date_1pct switch_date_10pct note',
        'fact_event':'event_id stream ts_utc local_date window object_key tag_dubbel is_primary_for_analysis system_code building_part zone melding klasse richting prioklasse treinnummer message_format master_class message_family is_train_routine is_test_message failure_strict failure_broad failure_strict_if_included priority_regime',
        'fact_episode':'episode_id object_key tag_dubbel is_primary_for_analysis state family_group start_utc end_utc duration_s end_status start_event_id end_event_id duplicate_starts flicker long long_class window direction',
        'fact_incident':'incident_id gap_seconds is_default start_utc end_utc duration_h max_level hours_iw hours_expired hours_oaw indicators expiry_reached closure_reached iw_to_expiry_h window flicker short',
        'link_incident_driver':'incident_id object_key object_class system_code family_group relation offset_s in_rules rank_score',
        'fact_test_run':'run_id stream object_key object_class system_code start_utc outcome outcome_utc minutes_to_outcome outcome_cap_0_5h outcome_cap_2h outcome_cap_6h window is_primary_for_analysis run_format in_default_scope tag_dubbel',
        'agg_daily_object':'local_date object_key events_total failure_strict failure_broad test_runs test_failed component_unavailable_hours',
        'agg_daily_system':'local_date system_code tube events_total failure_strict failure_broad test_runs test_failed component_unavailable_hours',
    }
    schema_missing=[]
    query('EV-VSCHEMA','SELECT table_name,column_name,data_type FROM information_schema.columns ORDER BY table_name,ordinal_position')
    for table,columns in required.items():
        actual={r[0] for r in con.execute(f'DESCRIBE {table}').fetchall()} if table in tables else set()
        schema_missing.extend(table+'.'+column for column in columns.split() if column not in actual)
    CHECKS.append(dict(check='SCHEMA',expected='all specified columns exist',observed=json.dumps(schema_missing),passed=not schema_missing,evidence_id='EV-VSCHEMA'))
    utc_errors=0
    utc_indices=[]
    for line in draft.splitlines():
        if not line.startswith('|'):
            utc_indices=[];continue
        cells=[c.strip() for c in line.strip('|').split('|')]
        if any(c.endswith('_utc') for c in cells): utc_indices=[i for i,c in enumerate(cells) if c.endswith('_utc')]
        elif utc_indices:
            utc_errors+=sum(i<len(cells) and bool(re.search(r'\+0[12]:00',cells[i])) for i in utc_indices)
    CHECKS.append(dict(check='PAGE-UTC',expected='UTC fields display UTC',observed=str(utc_errors),passed=utc_errors==0,evidence_id='EV-VPAGEUTC'))
    write_csv(VERIFY/(P+'reference_checks.csv'),CHECKS,['check','expected','observed','passed','evidence_id'])
    write_csv(VERIFY/(P+f'reference_checks_loop{args.loop}.csv'),CHECKS,['check','expected','observed','passed','evidence_id'])
    issues=[]
    # P-05 replaced the five documented F1 reference deviations with corrected references.
    established_deviations={}
    for row in CHECKS:
        if not row['passed']:
            description,fix=established_deviations.get(row['check'],(f"Expected {row['expected']}; observed {row['observed']}",'Investigate the independent check and document or correct the discrepancy.'))
            issues.append(dict(issue_id=f"V{args.loop}-{row['check']}",loop=args.loop,check=row['check'],severity='medium' if row['check'] in established_deviations else 'high',description=description,fix=fix,status='open'))
    prior=[]
    if (VERIFY/(P+'issue_log.csv')).exists():
        prior=list(csv.DictReader((VERIFY/(P+'issue_log.csv')).open(encoding='utf-8-sig')))
    passed_checks={c['check'] for c in CHECKS if c['passed']}
    failed_checks={c['check'] for c in CHECKS if not c['passed']}
    preceding_open={r['check'] for r in prior if r['status']=='open' and int(r['loop'])<args.loop}
    previous_snapshot=VERIFY/(P+f'reference_checks_loop{args.loop-1}.csv')
    if not previous_snapshot.exists() and args.loop==2 and not P:
        previous_snapshot=VERIFY/'loop1_review_checks.csv'
    if previous_snapshot.exists():
        with previous_snapshot.open(encoding='utf-8-sig') as handle:
            preceding_open={r['check'] for r in csv.DictReader(handle) if r['passed']=='False'}
    fixed_checks=preceding_open & passed_checks
    new_issue_ids={r['check']:r['issue_id'] for r in issues}
    for row in prior:
        if row['check'] in passed_checks and row['status'] in ('open','carried_forward'):
            row['status']='fixed'
        elif row['status']=='open' and row['check'] in failed_checks and row['issue_id']!=new_issue_ids[row['check']]:
            row['status']='carried_forward'
            row['fix']+=' Continues as '+new_issue_ids[row['check']]+'.'
    by_id={r['issue_id']:r for r in prior}
    by_id.update({r['issue_id']:r for r in issues})
    write_csv(VERIFY/(P+'issue_log.csv'),list(by_id.values()),['issue_id','loop','check','severity','description','fix','status'])
    loops=[]
    if (VERIFY/(P+'loop_log.csv')).exists(): loops=list(csv.DictReader((VERIFY/(P+'loop_log.csv')).open(encoding='utf-8-sig')))
    loops=[r for r in loops if int(r['loop'])!=args.loop]
    loops.append(dict(loop=args.loop,issues_found=len(failed_checks-preceding_open),fixed=len(fixed_checks),remaining=len(failed_checks),checks_passed=sum(r['passed'] for r in CHECKS),checks_failed=len(issues)))
    write_csv(VERIFY/(P+'loop_log.csv'),loops,['loop','issues_found','fixed','remaining','checks_passed','checks_failed'])
    print(json.dumps({'checks':len(CHECKS),'passed':sum(r['passed'] for r in CHECKS),'failed':len(issues),'spot_checks':len(spots)}))
    return bool(issues)


def spot_checks(con,tables,query):
    """Seeded random source-row and interval checks, with no producer imports."""
    random.seed(20261116)
    rows=[]
    source=ROOT/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek'
    for stream,file in [('logbook','bedrijfsvoering_plus'),('testhistorie','testhistorie')]:
        path=str(source/(file+'.parquet')).replace('\\','/')
        con.execute(f"CREATE VIEW source_{stream} AS SELECT *,file_row_number AS source_row,upper('*'||systeem||'='||regexp_replace(tag_code,'\\*$','')) AS source_key,cast(tijd_lokaal AS TIMESTAMPTZ) AS source_utc FROM read_parquet('{path}',file_row_number=true)")
    indicator_sql="""SELECT source_key,coalesce(tag_dubbel,false),melding,klasse,lower(richting),source_utc,source_row FROM source_logbook WHERE tag_code='BI' AND lower(richting) IN ('komt','gaat') AND (lower(melding) LIKE '%direct herstel%' OR lower(melding) LIKE '%herstelperiode verlopen%' OR lower(melding) LIKE '%sluiten tunnelbuis%') ORDER BY source_utc,source_row"""
    indicator_source=query('EV-VS_INDICATOR_SOURCE',indicator_sql)
    opened={}; intervals=[]
    for obj,backup,message,klass,direction,timestamp,index in indicator_source:
        state=(obj,backup,message,klass)
        if direction=='komt': opened.setdefault(state,timestamp)
        elif state in opened: intervals.append((opened.pop(state),timestamp))
    rebuilt_incidents={}
    for gap in (0,10,60,300):
        merged=[]
        for start,end in sorted(intervals):
            if merged and (start-merged[-1][1]).total_seconds()<=gap:
                merged[-1]=(merged[-1][0],max(merged[-1][1],end))
            else: merged.append((start,end))
        rebuilt_incidents[gap]=merged
    scopes=[('fact_event',3),('fact_episode',3),('fact_incident',2),('fact_test_run',2)]
    for table,n in scopes:
        if table not in tables: continue
        key={'fact_event':'event_id','fact_episode':'episode_id','fact_incident':'incident_id','fact_test_run':'run_id'}[table]
        seed=random.randrange(2**31)
        sample_sql=f'SELECT * FROM {table} ORDER BY hash({key},{seed}) LIMIT {n}'
        if table=='fact_event':
            sample_sql=f"(SELECT * FROM fact_event WHERE NOT tag_dubbel ORDER BY hash(event_id,{seed}) LIMIT 1) UNION ALL (SELECT * FROM fact_event WHERE tag_dubbel ORDER BY hash(event_id,{seed}) LIMIT 2)"
        sample=con.execute(sample_sql)
        names=[d[0] for d in sample.description]
        sampled=[dict(zip(names,r)) for r in sample.fetchall()]
        (SQL / ('EV-VS_SAMPLE_'+table+'.sql')).write_text(sample_sql+';\n',encoding='utf-8')
        for row in sampled:
            sid=f'EV-VS{len(rows)+1:02d}'
            try:
                if table=='fact_event':
                    stream,index=row['event_id'].rsplit(':',1)
                    sql=f"SELECT count(*) FROM source_{stream} s WHERE source_row={int(index)} AND coalesce(tag_dubbel,false) IS NOT DISTINCT FROM ? AND melding IS NOT DISTINCT FROM ? AND klasse IS NOT DISTINCT FROM ? AND richting IS NOT DISTINCT FROM ? AND try_cast(prioklasse AS INTEGER) IS NOT DISTINCT FROM ? AND source_key=? AND source_utc=? AND ?=(NOT coalesce(tag_dubbel,false) OR NOT EXISTS(SELECT 1 FROM source_{stream} p WHERE NOT coalesce(p.tag_dubbel,false) AND p.source_key=s.source_key AND p.melding=s.melding AND p.klasse=s.klasse AND p.richting=s.richting AND p.source_utc BETWEEN s.source_utc-INTERVAL 60 SECOND AND s.source_utc+INTERVAL 60 SECOND))"
                    observed=query(sid,sql,[row['tag_dubbel'],row['melding'],row['klasse'],row['richting'],row['prioklasse'],row['object_key'],row['ts_utc'],row['is_primary_for_analysis']])[0][0]
                    passed=observed==1
                elif table=='fact_episode':
                    stream,index=row['start_event_id'].rsplit(':',1)
                    sql=f"""WITH seed AS (SELECT * FROM source_{stream} WHERE source_row={int(index)}), seq AS (SELECT s.source_utc,s.source_row,lower(s.richting) edge FROM source_{stream} s,seed t WHERE s.source_key=t.source_key AND coalesce(s.tag_dubbel,false)=coalesce(t.tag_dubbel,false) AND s.melding=t.melding AND s.klasse=t.klasse AND lower(s.richting) IN ('komt','gaat') AND (s.source_utc,s.source_row)>=(t.source_utc,t.source_row)) SELECT min(source_utc) FILTER(WHERE edge='gaat'),count(*) FILTER(WHERE edge='komt' AND (source_utc,source_row)<coalesce((SELECT struct_pack(a:=source_utc,b:=source_row) FROM seq WHERE edge='gaat' ORDER BY 1 LIMIT 1),struct_pack(a:=TIMESTAMPTZ '9999-01-01',b:=9223372036854775807))) FROM seq"""
                    result=query(sid,sql)[0]
                    observed=int(result[0]==row['end_utc'])
                    passed=result[0]==row['end_utc'] and result[1]-1==row['duplicate_starts']
                    if row['end_utc'] is not None: passed=passed and abs((row['end_utc']-row['start_utc']).total_seconds()-row['duration_s'])<.001
                elif table=='fact_incident':
                    observed=int((row['start_utc'],row['end_utc']) in rebuilt_incidents[row['gap_seconds']])
                    passed=observed==1 and abs((row['end_utc']-row['start_utc']).total_seconds()/3600-row['duration_h'])<.001
                else:
                    stream=row['stream']
                    sql=f"""WITH starts AS (SELECT source_utc,source_row,coalesce(tag_dubbel,false) backup,lead(source_utc) OVER(PARTITION BY coalesce(tag_dubbel,false) ORDER BY source_utc,source_row) next_start FROM source_{stream} WHERE source_key=? AND melding='Test actief' AND richting='komt'), seed AS (SELECT * FROM starts WHERE source_utc=?), outcomes AS (SELECT s.source_utc,s.melding FROM source_{stream} s,seed t WHERE s.source_key=? AND coalesce(s.tag_dubbel,false)=t.backup AND s.richting='komt' AND s.melding IN ('Test geslaagd','Test niet geslaagd','Test onderbroken') AND (s.source_utc,s.source_row)>(t.source_utc,t.source_row) AND s.source_utc<=t.source_utc+INTERVAL 2 HOUR AND (t.next_start IS NULL OR s.source_utc<t.next_start) ORDER BY s.source_utc,s.source_row LIMIT 1) SELECT source_utc,CASE melding WHEN 'Test geslaagd' THEN 'passed' WHEN 'Test niet geslaagd' THEN 'failed' ELSE 'interrupted' END FROM outcomes"""
                    result=query(sid,sql,[row['object_key'],row['start_utc'],row['object_key']])
                    passed=(not result and row['outcome']=='none') or bool(result and result[0]==(row['outcome_utc'],row['outcome']))
                    observed=int(passed)
                rows.append(dict(spot_check_id=sid,table=table,sample_id=row[key],method='Independent source row or interval reconstruction',passed=passed,observed=observed))
            except Exception as error:
                rows.append(dict(spot_check_id=sid,table=table,sample_id=row[key],method='Independent source row or interval reconstruction',passed=False,observed=type(error).__name__))
    return rows


if __name__=='__main__':
    sys.exit(main())

