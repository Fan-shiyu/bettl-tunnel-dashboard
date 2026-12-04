"""Supplementary evidence and reconciliation checks for the local profile."""
import argparse
import csv
import json
import re
from pathlib import Path

import pyarrow.parquet as pq
from profile import C, DATA, OUT, ROOT, classify, export, snapshot, write


def read(name):
    with (OUT/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))


def supplement():
    from profile import schemas, benchmark_one_signal, normalize, logbooks, linkage
    all_groups=json.loads((OUT/'datasets.json').read_text(encoding='utf-8'))
    normalize(all_groups)
    logbooks({k:v for k,v in all_groups.items() if k in {'logbook_cleaned','testhistorie_cleaned'}})
    linkage(all_groups)
    benchmark_one_signal()
    saved_schema=json.loads((OUT/'schema.json').read_text(encoding='utf-8'))
    groups=json.loads((OUT/'datasets.json').read_text(encoding='utf-8'))
    refreshed=schemas({k:[Path(p) for p in v] for k,v in groups.items() if k in {'logbook_uncleaned','testhistorie_uncleaned'}},[])
    saved_schema.update(refreshed)
    (OUT/'schema.json').write_text(json.dumps(saved_schema,indent=2,ensure_ascii=False),encoding='utf-8')
    C.execute('''CREATE OR REPLACE TABLE measurement_clock AS SELECT instant,ts,
        strftime(CAST(instant AS TIMESTAMPTZ),'%z') utc_offset,
        epoch(ts-CAST(CAST(instant AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP))/3600 local_minus_utc_hours
        FROM measurement_clock''')
    export('03_clean_clock_consistency.csv','''SELECT count(*) rows,
        count(*) FILTER(WHERE tijd_lokaal<>tijd_utc) unequal_instants,
        count(*) FILTER(WHERE tijd_lokaal IS NULL OR tijd_utc IS NULL) missing_instants
        FROM measurements_cleaned_source''')
    export('04_setpoint_snapshots.csv', '''SELECT CAST(ts AS DATE) AS snapshot_date,
        count(*) rows,count(DISTINCT name) signal_names,count(DISTINCT cic) objects
        FROM setpoints_uncleaned GROUP BY 1 ORDER BY 1''')
    export('03_resolution_by_group.csv', '''SELECT 'cleaned' variant,strftime(day,'%Y-%m') AS month,
        coalesce(d.signal_group,'unmatched') signal_group,s.aggregation,
        min(timestamps) min_timestamps_per_signal_day,max(timestamps) max_timestamps_per_signal_day,
        count(*) signal_days,count(DISTINCT s.name) signals
        FROM measurements_cleaned_daily s LEFT JOIN dictionary_keys d
        ON upper(trim(s.name))=d.name_key AND d.kind='measurements' GROUP BY 1,2,3,4''')
    for dataset in ['logbook_uncleaned','testhistorie_uncleaned']:
        export('05_privacy_candidates_'+dataset+'.csv',f'''SELECT 'Omschrijving' column_name,
            count(*) rows,
            count(*) FILTER(WHERE regexp_matches(Omschrijving,'(?i)(gebruiker|operator|bedienaar|naam)\\s*[:=]\\s*[a-z]')) name_context_candidates,
            count(*) FILTER(WHERE regexp_matches(Omschrijving,'\\b[A-Z]\\.[A-Z]\\.')) initials_candidates,
            count(*) FILTER(WHERE regexp_matches(Omschrijving,'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{{2,}}')) email_candidates,
            'Candidate counts only; descriptions and identity strings are never exported.' notes
            FROM {dataset}_source''')
    storage=[]
    for p in sorted(DATA.rglob('*.parquet')):
        s=pq.ParquetFile(p).schema_arrow
        storage.append(dict(path=p.relative_to(ROOT).as_posix(),dataset=classify(p),
                            columns=[dict(name=f.name,type=str(f.type),nullable=f.nullable) for f in s]))
    (OUT/'storage_schemas.json').write_text(json.dumps(storage,indent=2),encoding='utf-8')
    for dataset in ['measurements_cleaned','logbook_cleaned','testhistorie_cleaned']:
        if dataset=='measurements_cleaned':
            export('03_dst_offsets_'+dataset+'.csv',f'''SELECT clock.ts::DATE AS day,
                extract(hour FROM clock.ts) AS hour,clock.utc_offset,count(*) rows,count(DISTINCT clock.instant) distinct_instants
                FROM {dataset}_source src JOIN measurement_clock clock ON src.tijd_lokaal=clock.instant
                WHERE clock.ts::DATE IN ('2026-10-25','2026-03-29') GROUP BY 1,2,3 ORDER BY 1,2,3''')
            continue
        export('03_dst_offsets_'+dataset+'.csv',f'''SELECT CAST(CAST(tijd_lokaal AS TIMESTAMPTZ) AS TIMESTAMP)::DATE AS day,
            extract(hour FROM CAST(CAST(tijd_lokaal AS TIMESTAMPTZ) AS TIMESTAMP)) AS hour,
            strftime(CAST(tijd_lokaal AS TIMESTAMPTZ),'%z') utc_offset,
            count(*) rows,count(DISTINCT CAST(tijd_lokaal AS TIMESTAMPTZ)) distinct_instants
            FROM {dataset}_source WHERE
            CAST(CAST(tijd_lokaal AS TIMESTAMPTZ) AS TIMESTAMP)::DATE IN ('2026-10-25','2026-03-29')
            GROUP BY 1,2,3 ORDER BY 1,2,3''')
    for dataset in ['logbook_uncleaned','testhistorie_uncleaned','logbook_cleaned']:
        field='"Datum Tijd"' if 'uncleaned' in dataset else 'tijd'
        export('03_raw_offsets_'+dataset+'.csv',f'''SELECT regexp_extract({field},'([+-][0-9]{{4}})$',1) utc_offset,
            count(*) rows FROM {dataset}_source GROUP BY 1''')
    export('06_asset_log_messages.csv', '''SELECT system_code,object,
        CASE WHEN message IN(SELECT melding FROM dictionary_sheet_7) THEN left(message,80)
            ELSE '[unreviewed message suppressed]' END message,count(*) rows
        FROM logbook_cleaned WHERE system_code IN ('JLA','JPA','SGA','EUE','EHA','CSA','SCA','SMC','JLB')
        GROUP BY 1,2,3''')
    export('07_rvo_system_codes.csv', '''SELECT "CIC-deelsysteem" system_code,count(*) rows,
        count(*) FILTER(WHERE EXISTS(SELECT 1 FROM logbook_cleaned l WHERE
            l.system_code=trim(r."CIC-deelsysteem"))) rows_with_system_in_logbook
        FROM rvo_revised_sheet_0 r GROUP BY 1''')
    export('07_normalized_signal_matches.csv', '''WITH d AS (
        SELECT kind,upper(regexp_replace(cic,'\\*$',''))||'|'||upper(trim(quantity)) join_key,count(*) candidates
        FROM dictionary_keys GROUP BY 1,2),
        s AS(SELECT DISTINCT dataset,month,name,dictionary_match,
            CASE WHEN dataset LIKE 'measurements%' THEN 'measurements' ELSE 'setpoints' END kind,
            upper(regexp_replace(cic,'\\*$',''))||'|'||upper(trim(regexp_extract(name,
                '\\*T\\.[0-9]+=[A-Za-z0-9*_-]+\\s+(.*)$',1))) join_key
            FROM signal_inventory)
        SELECT dataset,month,count(*) signal_names,count(*) FILTER(WHERE dictionary_match) strict_name_matches,
            count(*) FILTER(WHERE d.join_key IS NOT NULL) normalized_cic_quantity_matches,
            count(*) FILTER(WHERE candidates>1) names_with_multiple_reference_candidates
        FROM s LEFT JOIN d USING(kind,join_key) GROUP BY 1,2''')
    counter_presence()
    C.close()


def counter_presence():
    export('06_counter_presence.csv', '''WITH x AS (SELECT *,
        CASE WHEN regexp_matches(lower(name||' '||coalesce(unit,'')),'bedrijfsur|draaiur|run.?hour') THEN 'run_hours'
        WHEN regexp_matches(lower(name),'(aantal|number|count).*start|start.*(aantal|number|count)') THEN 'starts'
        WHEN regexp_matches(lower(name),'trilling|vibr') THEN 'vibration'
        WHEN regexp_matches(lower(name||' '||coalesce(unit,'')),'kwh') THEN 'kwh_counter'
        ELSE NULL END requested_quantity FROM signal_inventory WHERE dataset='measurements_cleaned')
        SELECT requested_quantity,system_code,asset_type,quantity,unit,count(DISTINCT name) signals,
            min(minimum) minimum,max(maximum) maximum FROM x WHERE requested_quantity IS NOT NULL
        GROUP BY 1,2,3,4,5''')


def refresh_events():
    from profile import normalize, transition_pairing
    groups=json.loads((OUT/'datasets.json').read_text(encoding='utf-8'))
    normalize(groups)
    for dataset in groups:
        if dataset.startswith(('logbook','testhistorie')):
            transition_pairing(dataset)
            export('05_bi_escalations_'+dataset+'.csv',f'''SELECT ts,event_instant,cic,object,message
                FROM {dataset} WHERE system_code='BI' AND lower(message) IN
                ('direct herstel','herstelperiode verlopen','sluiten tunnelbuis') ORDER BY event_instant''')
    counter_presence()
    C.close()


def validate():
    checks=[]

    def check(name,passed,detail):
        checks.append(dict(check=name,passed=bool(passed),detail=detail))

    before=json.loads((OUT/'source_manifest_before.json').read_text(encoding='utf-8'))
    after=snapshot()
    integrity=dict(unchanged=before==after,file_count=len(after),
                   changed_paths=[p for p in set(before)|set(after) if before.get(p)!=after.get(p)])
    (OUT/'source_integrity.json').write_text(json.dumps(integrity,indent=2),encoding='utf-8')
    check('source_integrity',before==after,'Compared source file sizes and modification times before and after profiling.')
    inv=read('01_inventory.csv')
    check('inventory_file_count',len(inv)==len(after),len(inv))
    required=['data_profile_report.md','schema.json','storage_schemas.json','workbook_storage_types.json','01_inventory.csv',
              '01_cleaned_vs_uncleaned.csv','03_rows_per_day.csv','04_signal_inventory.csv',
              '08_known_events.csv','09_query_runtime.csv','07_intervention_rule_matches.csv']
    check('required_outputs',all((OUT/p).exists() for p in required),required)
    schema=json.loads((OUT/'schema.json').read_text(encoding='utf-8'))
    check('schema_null_ranges',all(0<=float(c['null_pct'] or 0)<=100 for s in schema.values() for c in s['columns']),len(schema))
    check('schema_distinct_ranges',all(0<=c['distinct_count']<=s['rows'] for s in schema.values() for c in s['columns']),len(schema))
    daily=read('03_rows_per_day.csv')
    for dataset in sorted({r['dataset'] for r in inv if r['format']=='parquet'}):
        expected=sum(int(r['rows']) for r in inv if r['dataset']==dataset)
        normalized=C.execute(f'SELECT count(*),count(*) FILTER(WHERE ts IS NULL) FROM {dataset}').fetchone()
        check('normalized_rows_'+dataset,normalized[0]==expected,dict(expected=expected,observed=normalized[0]))
        check('timestamp_parse_'+dataset,normalized[1]==0,dict(unparsed=normalized[1]))
        check('schema_rows_'+dataset,schema[dataset]['rows']==expected,expected)
        if dataset.startswith(('measurements','logbook','testhistorie')):
            observed=sum(int(r['rows']) for r in daily if r['dataset']==dataset)
            check('daily_reconcile_'+dataset,observed==expected,dict(expected=expected,observed=observed))
        if dataset in {'logbook_cleaned','testhistorie_cleaned'}:
            expected_csa=C.execute(f"SELECT count(*) FROM {dataset}_source WHERE tag_type='CSA'").fetchone()[0]
            observed_csa=C.execute(f"SELECT count(*) FROM {dataset} WHERE system_code='CSA'").fetchone()[0]
            check('csa_tag_type_reconcile_'+dataset,expected_csa==observed_csa,dict(expected=expected_csa,observed=observed_csa))
            matches=read('07_matches_'+dataset+'.csv')[0]
            check('structured_object_dictionary_matches_'+dataset,int(matches['matched_objects'])>0,matches)
        if dataset.startswith(('measurements','setpoints')):
            observed=C.execute(f'SELECT sum(rows) FROM {dataset}_daily').fetchone()[0]
            check('signal_daily_reconcile_'+dataset,observed==expected,dict(expected=expected,observed=observed))
            inventory_rows=C.execute('SELECT sum(rows) FROM signal_inventory WHERE dataset=?',[dataset]).fetchone()[0]
            check('signal_inventory_reconcile_'+dataset,inventory_rows==expected,dict(expected=expected,observed=inventory_rows))
            valuecounts=C.execute(f'SELECT sum(valid_values),sum(rows) FROM {dataset}_daily').fetchone()
            check('numeric_values_'+dataset,valuecounts[0]<=valuecounts[1],dict(non_null_numeric=valuecounts[0],rows=valuecounts[1]))
    signals=read('04_signal_inventory.csv')
    keys=[(r['dataset'],r['month'],r['name']) for r in signals]
    check('signal_inventory_unique_keys',len(keys)==len(set(keys)),len(keys))
    fields=['Inventory summary','Cleaned vs uncleaned','Schemas','Time coverage and time zone','Signal inventory',
            'Logbook profile','Key asset measurement feasibility','Join keys and match rates','Known-event coverage',
            'Scale and storage','Contradictions with documentation','Open questions for ProRail (max 10)']
    report=(OUT/'data_profile_report.md').read_text(encoding='utf-8')
    headings=re.findall(r'^## (.+)$',report,re.M)
    check('report_exact_sections',headings==fields,headings)
    check('report_line_limit',len(report.splitlines())<600,len(report.splitlines()))
    check('known_event_rows',len(read('08_known_events.csv'))==80,len(read('08_known_events.csv')))
    # A whitelist is stronger than an attempted blacklist of personal names.
    approved={r[0] for r in C.execute('SELECT DISTINCT melding FROM dictionary_sheet_7').fetchall()}
    messages=[]
    for p in OUT.glob('05_messages_*.csv'):
        messages+=read(p.name)
    check('exported_message_whitelist',all(r['message'] in approved or r['message']=='[unreviewed message suppressed]' for r in messages),len(messages))
    for p in OUT.glob('05_backup_pairs_*.csv'):
        rows=read(p.name)
        matched=sum(int(r['matched']) for r in rows)
        check('backup_primary_reconcile_'+p.stem,
              sum(int(r['primary']) for r in rows)==matched+sum(int(r['only_primary']) for r in rows),'Global one-to-one conservation.')
        check('backup_secondary_reconcile_'+p.stem,
              sum(int(r['backup']) for r in rows)==matched+sum(int(r['only_backup']) for r in rows),'Global one-to-one conservation.')
    csvs=list(OUT.glob('*.csv'))
    for p in csvs:
        with p.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.reader(f);header=next(reader)
            valid=all(len(row)==len(header) for row in reader)
        check('csv_columns_'+p.name,valid,len(header))
    result=dict(passed=all(c['passed'] for c in checks),checks=checks)
    (OUT/'validation.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    write('output_manifest.csv',[dict(path=p.relative_to(ROOT).as_posix(),size_bytes=p.stat().st_size)
        for p in sorted(OUT.iterdir()) if p.is_file() and p.suffix in {'.csv','.json','.md'}])
    C.close()
    print(json.dumps(dict(passed=result['passed'],checks=len(checks),failed=[c for c in checks if not c['passed']])))
    if not result['passed']:raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--supplement',action='store_true')
    parser.add_argument('--counters',action='store_true')
    parser.add_argument('--events',action='store_true')
    parser.add_argument('--signals',action='store_true')
    args=parser.parse_args()
    if args.signals:
        from profile import build_signal_inventory
        build_signal_inventory(json.loads((OUT/'datasets.json').read_text(encoding='utf-8')))
        C.close()
    elif args.events:
        refresh_events()
    elif args.counters:
        counter_presence()
        C.close()
    else:
        supplement() if args.supplement else validate()
