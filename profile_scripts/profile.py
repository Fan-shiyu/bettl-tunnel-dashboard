"""Read-only local profiling for the ProRail challenge. Never upload source data."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import importlib.metadata
import json
import re
import threading
import time
from pathlib import Path

import duckdb
import openpyxl
import psutil
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "profile_output"
DATA = ROOT / "data"
OUT.mkdir(exist_ok=True)
(OUT / "tmp").mkdir(exist_ok=True)
DB = OUT / "profile.duckdb"
class Connection:
    """Drain DDL results before Arrow registration (required by DuckDB 2)."""
    def __init__(self, path):
        self.connection = duckdb.connect(str(path))

    def execute(self, sql, *args):
        result = self.connection.execute(sql, *args)
        if sql.lstrip().split(None, 1)[0].upper() in {'CREATE','SET'}:
            result.fetchall()
        return Result(result)

    def __getattr__(self, name):
        return getattr(self.connection, name)


class Result:
    def __init__(self, result):
        self.result = result

    def fetchone(self):
        row = self.result.fetchone()
        self.result.fetchall()
        return row

    def __getattr__(self, name):
        return getattr(self.result, name)


C = Connection(DB)
C.execute("SET memory_limit='3GB'")
C.execute("SET threads=4")
C.execute("SET TimeZone='Europe/Amsterdam'")
C.execute(f"SET temp_directory='{(OUT / 'tmp').as_posix()}'")
TIMINGS = []


def q(s):
    return '"' + s.replace('"', '""') + '"'


def lit(s):
    return "'" + str(s).replace("'", "''") + "'"


def run(sql, label=None):
    start = time.perf_counter()
    peak = [psutil.Process().memory_info().rss]
    stop = threading.Event()

    def sample():
        while not stop.wait(.1):
            peak[0] = max(peak[0], psutil.Process().memory_info().rss)

    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    try:
        result = C.execute(sql)
        if label:
            # Materialize small aggregate results before ending measurement.
            names = [x[0] for x in result.description]
            rows = result.fetchall()
            return names, rows
        return result
    finally:
        stop.set()
        thread.join()
        if label:
            TIMINGS.append(dict(query=label, seconds=round(time.perf_counter()-start, 3),
                                peak_process_rss_mb=round(peak[0]/2**20, 1)))
            ledger = OUT / '09_query_runtime.csv'
            exists = ledger.exists()
            with ledger.open('a',newline='',encoding='utf-8-sig') as f:
                writer=csv.DictWriter(f,fieldnames=['query','seconds','peak_process_rss_mb'])
                if not exists: writer.writeheader()
                writer.writerow(TIMINGS[-1])
            print(f"Completed: {label} ({TIMINGS[-1]['seconds']} s)", flush=True)


def write(name, rows, fields=None):
    rows = list(rows)
    fields = fields or (list(rows[0]) if rows else [])
    with (OUT / name).open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def export(name, sql, label=None):
    names, rows = run(sql, label or name)
    write(name, [dict(zip(names, r)) for r in rows], names)
    return [dict(zip(names, r)) for r in rows]


def snapshot():
    return {p.relative_to(ROOT).as_posix(): dict(size=p.stat().st_size, mtime_ns=p.stat().st_mtime_ns)
            for p in sorted(DATA.rglob('*')) if p.is_file()}


def classify(p):
    s = p.as_posix().lower()
    variant = 'uncleaned' if 'niet opgeschoonde' in s else 'cleaned'
    if p.suffix.lower() == '.parquet':
        if 'meetwaarden' in s: return 'measurements_' + variant
        if 'setpoints' in s: return 'setpoints_' + variant
        if 'testhistorie' in s: return 'testhistorie_' + variant
        return 'logbook_' + variant
    if 'meldingenlijst' in s: return 'rvo_revised' if 'q&a' in s else 'rvo_original'
    if 'signaalwoordenboek' in s: return 'dictionary'
    if 'iw-oaw' in s: return 'intervention_rules'
    return 'supporting_' + p.suffix.lstrip('.').lower()


def source_view(paths):
    return 'read_parquet([' + ','.join(lit(p.as_posix()) for p in paths) + '],union_by_name=true,filename=true)'


def timestamp_expr(cols):
    if 'tijd_lokaal' in cols: return 'CAST(CAST(tijd_lokaal AS TIMESTAMPTZ) AS TIMESTAMP)'
    col = 'DatumTijd' if 'DatumTijd' in cols else 'Datum Tijd' if 'Datum Tijd' in cols else None
    if not col: return 'NULL::TIMESTAMP'
    if col == 'DatumTijd': return f"try_strptime({q(col)}, '%d.%m.%Y %H:%M:%S')"
    return f"CAST(try_strptime(replace({q(col)},',','.'),'%d.%m.%Y %H:%M:%S.%f%z') AS TIMESTAMP)"


def workbook(p, dataset):
    w = openpyxl.load_workbook(p, read_only=True, data_only=True)
    infos = []
    for i, s in enumerate(w):
        it = s.iter_rows(values_only=True)
        header = next(it, ())
        used = {}
        headers = []
        for j, x in enumerate(header):
            x = str(x).strip() if x is not None else f'unnamed_{j+1}'
            used[x] = used.get(x, 0)+1
            headers.append(x if used[x] == 1 else f'{x}_{used[x]}')
        records = [{h: None if v is None else str(v) for h, v in zip(headers, row)}
                   for row in it if any(v is not None for v in row)]
        table = f'{dataset}_sheet_{i}'
        arrow = pa.Table.from_pylist(records, schema=pa.schema([(h, pa.string()) for h in headers]))
        C.register('_workbook', arrow)
        C.execute(f'CREATE OR REPLACE TABLE {q(table)} AS SELECT * FROM _workbook')
        C.unregister('_workbook')
        infos.append(dict(dataset=table, sheet=s.title, rows=len(records), columns=headers))
    w.close()
    return infos


def inventory():
    before = snapshot()
    (OUT / 'source_manifest_before.json').write_text(json.dumps(before, indent=2), encoding='utf-8')
    groups, inv, workbooks = {}, [], []
    for rel, stat in before.items():
        p = ROOT / rel
        dataset = classify(p)
        entry = dict(path=rel, dataset=dataset, format=p.suffix.lstrip('.'), size_bytes=stat['size'],
                     rows=None, min_timestamp=None, max_timestamp=None,
                     partition_pattern=re.sub(r'\d', '#', p.name), notes='')
        if p.suffix == '.parquet':
            pf = pq.ParquetFile(p)
            entry['rows'] = pf.metadata.num_rows
            cols = pf.schema_arrow.names
            expr = timestamp_expr(cols)
            index = cols.index('tijd_lokaal') if 'tijd_lokaal' in cols else -1
            stats = [pf.metadata.row_group(i).column(index).statistics for i in range(pf.metadata.num_row_groups)] if index>=0 else []
            if stats and all(s and s.has_min_max for s in stats):
                span = min(s.min for s in stats), max(s.max for s in stats)
            else:
                span = C.execute(f'SELECT min({expr}),max({expr}) FROM read_parquet(?)', [str(p)]).fetchone()
            entry['min_timestamp'], entry['max_timestamp'] = span
            groups.setdefault(dataset, []).append(p)
        elif p.suffix == '.xlsx':
            sheets = workbook(p, dataset)
            workbooks.extend(sheets)
            entry['rows'] = sum(s['rows'] for s in sheets)
            entry['notes'] = '; '.join(f"{s['sheet']}: {s['rows']} rows, {len(s['columns'])} columns" for s in sheets)
        else:
            entry['notes'] = 'Non-tabular supporting file; no row count or timestamp inferred. Archive not extracted.'
        inv.append(entry)
    write('01_inventory.csv', inv)
    for dataset, paths in groups.items():
        C.execute(f'CREATE OR REPLACE VIEW {dataset}_source AS SELECT * FROM {source_view(paths)}')
    (OUT / 'workbook_sheets.json').write_text(json.dumps(workbooks, indent=2), encoding='utf-8')
    return groups, workbooks


# Free-text columns are not emitted as values, extrema, or examples. This intentionally
# over-suppresses rather than attempting to identify every personal name with a heuristic.
SAFE_TEXT = {'Naam','tijd','site','zone','object','tag','klasse','richting','prioklasse','Prioklasse','systeem','tag_code',
             'tag_type','spoorsectie','bron','DatumTijd','Datum Tijd','Tijdzone','MeetwaardeID','Type meting',
             'type_meting','Eenheid','Meting','ValideManual','Setpoint ID','Type','grootheid',
             'systeemcode','bouwdeelcode','signaalgroep','backup_plc','cic_code','Prio','CIC-deelsysteem',
             'Meldingsdatum','Meldingstijd','resolutie jun-aug 2026','resolutie sep 2026','resolutie vanaf okt 2026'}


def schemas(groups, workbooks):
    schema = {}
    datasets = [(d, d+'_source', None) for d in groups]
    datasets += [(s['dataset'], s['dataset'], s['sheet']) for s in workbooks]
    for dataset, table, sheet in datasets:
        cols = [(n,t) for n,t,*_ in C.execute(f'DESCRIBE {q(table)}').fetchall() if n != 'filename']
        # One scan per dataset computes exact statistics for every column together.
        exprs = ['count(*) AS n']
        for i, (name, dtype) in enumerate(cols):
            col = q(name)
            exprs += [f'count({col}) AS c{i}', f'count(DISTINCT {col}) AS d{i}']
            if name in SAFE_TEXT or dtype not in ('VARCHAR',):
                exprs += [f'min({col}) AS lo{i}',f'max({col}) AS hi{i}']
        names, values = run(f'SELECT {",".join(exprs)} FROM {q(table)}', 'schema '+dataset)
        stats = dict(zip(names, values[0]))
        records = []
        for i, (name, dtype) in enumerate(cols):
            safe = name in SAFE_TEXT or dtype != 'VARCHAR'
            top = []
            if safe and stats[f'd{i}'] <= 50:
                top = [dict(value=str(v)[:80] if v is not None else None,count=n)
                       for v,n in C.execute(f'SELECT {q(name)},count(*) n FROM {q(table)} GROUP BY 1 ORDER BY n DESC LIMIT 10').fetchall()]
            records.append(dict(column=name, dtype=dtype, rows=stats['n'],
                                null_pct=100*(stats['n']-stats[f'c{i}'])/stats['n'] if stats['n'] else None,
                                distinct_count=stats[f'd{i}'], min=str(stats.get(f'lo{i}',''))[:80] if safe else '',
                                max=str(stats.get(f'hi{i}',''))[:80] if safe else '',
                                top_10=json.dumps(top,ensure_ascii=False),
                                notes='' if safe else 'Values suppressed: potentially sensitive free text or identifiers.'))
        write('02_schema_'+dataset+'.csv', records)
        schema[dataset] = dict(sheet=sheet, rows=stats['n'], columns=records)
    (OUT / 'schema.json').write_text(json.dumps(schema,indent=2,ensure_ascii=False), encoding='utf-8')
    return schema


def normalize(groups):
    for dataset in groups:
        table = dataset+'_source'
        cols = [r[0] for r in C.execute(f'DESCRIBE {table}').fetchall()]
        ts = timestamp_expr(cols)
        if dataset.startswith(('measurements','setpoints')):
            source = table
            if dataset=='measurements_cleaned':
                # Convert each distinct clock instant once, not once per signal row.
                # The native timestamp is also retained for Parquet range pushdown.
                run(f'''CREATE OR REPLACE TABLE measurement_clock AS
                    SELECT instant,CAST(CAST(instant AS TIMESTAMPTZ) AS TIMESTAMP) ts,
                    strftime(CAST(instant AS TIMESTAMPTZ),'%z') utc_offset,
                    epoch(CAST(CAST(instant AS TIMESTAMPTZ) AS TIMESTAMP)-
                        CAST(CAST(instant AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP))/3600 local_minus_utc_hours FROM
                    (SELECT DISTINCT tijd_lokaal instant FROM {table})''','build distinct measurement clock')
                ts='clock.ts'
                source=f'{table} src JOIN measurement_clock clock ON src.tijd_lokaal=clock.instant'
            value = 'Meting' if 'cleaned' in dataset and 'uncleaned' not in dataset else "try_cast(replace(Meting,',','.') AS DOUBLE)"
            typ = 'type_meting' if 'type_meting' in cols else q('Type meting') if 'Type meting' in cols else q('Type')
            valid = 'ValideManual' if 'ValideManual' in cols else 'NULL::VARCHAR'
            C.execute(f'''CREATE OR REPLACE VIEW {dataset} AS SELECT {ts} ts, Naam name,
                {value} value, {typ} aggregation, Eenheid unit, {valid} validity, filename,
                {('tijd_lokaal' if dataset=='measurements_cleaned' else 'NULL::TIMESTAMPTZ')} source_instant,
                regexp_extract(Naam, '(\\*T\\.[0-9]+=[A-Za-z0-9*_-]+)',1) cic,
                regexp_extract(Naam, '\\*T\\.([0-9]+)=',1) building_code,
                regexp_extract(Naam, '\\*T\\.[0-9]+=([A-Za-z]+)',1) system_code
                FROM {source}''')
        elif 'Omschrijving' not in cols:
            C.execute(f'''CREATE OR REPLACE VIEW {dataset} AS SELECT {ts} ts, zone, object,
                CAST(tijd_lokaal AS TIMESTAMPTZ) event_instant,
                CASE WHEN systeem IS NOT NULL AND tag_code IS NOT NULL THEN
                    concat('*',systeem,'=',regexp_replace(tag_code,'\\*$',''),CASE WHEN coalesce(tag_dubbel,false) THEN '*' ELSE '' END)
                    ELSE '' END cic, tag tag_raw, melding message, klasse class,
                richting direction, try_cast(prioklasse AS INTEGER) priority,
                regexp_extract(tag_code, '^([A-Za-z]+)',1) system_code,
                coalesce(tag_dubbel,false) backup, filename FROM {table}''')
        else:
            # Raw descriptions are parsed locally using structured reference fields;
            # no raw description is exported or displayed.
            C.execute(f'''CREATE OR REPLACE VIEW {dataset} AS WITH x AS (SELECT {ts} ts,
                try_strptime(replace("Datum Tijd",',','.'),'%d.%m.%Y %H:%M:%S.%f%z') event_instant,
                regexp_extract(Omschrijving,'(\\*T\\.[0-9]+=[A-Za-z0-9*_-]+)',1) cic,
                regexp_split_to_array(trim(Omschrijving),'\\s{{2,}}') parts,
                try_cast(Prioklasse AS INTEGER) priority, filename FROM {table}),
                d AS (SELECT regexp_replace(cic_code,'\\*$','') cic_key,first(zone) zone,first(object) object
                    FROM dictionary_sheet_6 GROUP BY 1)
                SELECT ts,event_instant,cic,regexp_extract(cic,'\\*T\\.[0-9]+=([A-Za-z]+)',1) system_code,
                zone,object,cic tag_raw,
                CASE WHEN cic<>'' AND len(parts)>=5 THEN list_extract(parts,-3) ELSE NULL END message,
                CASE WHEN cic<>'' AND len(parts)>=5 AND list_extract(parts,-2) IN
                    (SELECT DISTINCT klasse FROM dictionary_sheet_7) THEN list_extract(parts,-2) ELSE '[unparsed]' END class,
                CASE WHEN list_extract(parts,-1) IN ('komt','gaat','tekst','Wissen','in','uit')
                    THEN list_extract(parts,-1) ELSE '[unparsed]' END direction,
                regexp_matches(cic,'\\*$') backup,priority,filename FROM x LEFT JOIN d ON
                regexp_replace(x.cic,'\\*$','')=d.cic_key''')
    # Reference keys include quantity, not just CIC, for measurement/setpoint matches.
    C.execute('''CREATE OR REPLACE TABLE dictionary_keys AS
        SELECT 'measurements' kind, Naam name, upper(trim(Naam)) name_key,
               cic_code cic, signaalgroep signal_group, typical asset_type, grootheid quantity, Eenheid unit
        FROM dictionary_sheet_4
        UNION ALL
        SELECT 'setpoints', concat('Bettl ',zone,' ',object,' ',cic_code,' ',grootheid),
               upper(trim(concat('Bettl ',zone,' ',object,' ',cic_code,' ',grootheid))),
               cic_code, NULL, typical, grootheid, Eenheid FROM dictionary_sheet_5''')


def measurements(groups, reuse_daily=False):
    daily = []
    for dataset in groups:
        if not dataset.startswith(('measurements','setpoints')): continue
        daily_query = f'''
            SELECT CAST(ts AS DATE) AS day, name, aggregation, unit,
                   count(*) rows, count(value) valid_values, min(value) minimum, max(value) maximum,
                   sum(value) total_value, count(DISTINCT value) distinct_values,
                   count(DISTINCT ts) timestamps, min(ts) first_ts, max(ts) last_ts,
                   count(*) FILTER(WHERE value IN (327680,-1,9999,65535)) sentinel_rows,
                   count(*) FILTER(WHERE value<0) negative_rows
            FROM {dataset} {{filter}} GROUP BY 1,2,3,4'''
        reusable=False
        if reuse_daily and C.execute("SELECT count(*) FROM information_schema.tables WHERE table_name=?",[dataset+'_daily']).fetchone()[0]:
            expected=sum(pq.ParquetFile(p).metadata.num_rows for p in groups[dataset])
            reusable=C.execute(f'SELECT coalesce(sum(rows),0) FROM {dataset}_daily').fetchone()[0]==expected
        if reusable:
            print('Reusing reconciled daily aggregate: '+dataset,flush=True)
        elif dataset=='measurements_cleaned':
            from zoneinfo import ZoneInfo
            entries=[r for r in csv.DictReader((OUT/'01_inventory.csv').open(encoding='utf-8-sig')) if r['dataset']==dataset]
            first=min(dt.datetime.fromisoformat(r['min_timestamp']).astimezone(ZoneInfo('Europe/Amsterdam')).date() for r in entries)
            last=max(dt.datetime.fromisoformat(r['max_timestamp']).astimezone(ZoneInfo('Europe/Amsterdam')).date() for r in entries)
            C.execute(f'CREATE OR REPLACE TABLE {dataset}_daily AS '+daily_query.format(filter='WHERE false'))
            day=first
            while day<=last:
                end=day+dt.timedelta(days=1)
                start_time=dt.datetime.combine(day,dt.time(),ZoneInfo('Europe/Amsterdam')).isoformat()
                end_time=dt.datetime.combine(end,dt.time(),ZoneInfo('Europe/Amsterdam')).isoformat()
                predicate=f'WHERE source_instant >= CAST({lit(start_time)} AS TIMESTAMPTZ_NS) AND source_instant < CAST({lit(end_time)} AS TIMESTAMPTZ_NS)'
                run(f'INSERT INTO {dataset}_daily '+daily_query.format(filter=predicate),'daily measurements '+str(day))
                day=end
        else:
            run(f'CREATE OR REPLACE TABLE {dataset}_daily AS '+daily_query.format(filter=''), 'daily measurement aggregates '+dataset)
        print('Completed: daily measurement aggregates '+dataset, flush=True)
        export('04_validity_'+dataset+'.csv', f'SELECT validity, count(*) rows FROM {dataset} GROUP BY 1')
        export('04_sentinel_'+dataset+'.csv',f'''SELECT name, strftime(ts,'%Y-%m') AS month, value, count(*) rows
            FROM {dataset} WHERE value IN (327680,-1,9999,65535) GROUP BY 1,2,3''')
        C.execute(f'''CREATE OR REPLACE TABLE {dataset}_signals AS
            SELECT {lit(dataset)} dataset, strftime(day,'%Y-%m') AS month, name, aggregation, unit,
                sum(rows) rows, sum(valid_values) valid_values, min(minimum) minimum, max(maximum) maximum,
                sum(total_value)/nullif(sum(valid_values),0) mean, sum(timestamps) timestamps,
                count(DISTINCT day) observed_days, min(timestamps) min_timestamps_per_day,
                max(timestamps) max_timestamps_per_day,
                min(first_ts) first_ts, max(last_ts) last_ts,
                sum(sentinel_rows) sentinel_rows, sum(negative_rows) negative_rows
            FROM {dataset}_daily GROUP BY 2,3,4,5''')
        if dataset.startswith('measurements'):
            export('03_signal_daily_'+dataset+'.csv',f'SELECT * FROM {dataset}_daily ORDER BY day,name,aggregation')
            clock_source='measurement_clock' if dataset=='measurements_cleaned' else dataset
            run(f'''CREATE OR REPLACE TABLE {dataset}_times AS
                SELECT DISTINCT CAST(ts AS DATE) AS day, ts FROM {clock_source} WHERE ts IS NOT NULL''',
                'distinct clock dates '+dataset)
            daily += export('03_days_'+dataset+'.csv',f'''SELECT {lit(dataset)} dataset, d.day,
                sum(rows) rows, t.distinct_timestamps
                FROM {dataset}_daily d JOIN (SELECT day,count(*) distinct_timestamps FROM {dataset}_times GROUP BY 1) t USING(day)
                GROUP BY d.day,t.distinct_timestamps ORDER BY d.day''')
            export('03_missing_timestamps_'+dataset+'.csv',f'''
                WITH days AS (SELECT day, row_number() OVER(PARTITION BY month(day) ORDER BY day) rn,
                    count(*) OVER(PARTITION BY month(day)) n FROM (SELECT DISTINCT day FROM {dataset}_times)),
                selected AS (SELECT day FROM days WHERE rn IN (1,cast(ceil(n/2.0) AS BIGINT),n)),
                grid AS (SELECT day,unnest(generate_series(day::TIMESTAMP,day::TIMESTAMP+INTERVAL 1 DAY-INTERVAL 15 MINUTE, INTERVAL 15 MINUTE)) ts FROM selected)
                SELECT g.day,g.ts missing_quarter_hour FROM grid g ANTI JOIN {dataset}_times t ON g.ts=t.ts ORDER BY 1,2''')
            export('03_cadence_'+dataset+'.csv', f'''
                WITH s AS (SELECT DISTINCT day FROM {dataset}_times),
                ranked AS (SELECT day,row_number() OVER(PARTITION BY month(day) ORDER BY day) rn,count(*) OVER(PARTITION BY month(day)) n FROM s),
                x AS (SELECT DISTINCT name,aggregation,ts FROM {dataset} JOIN ranked ON CAST(ts AS DATE)=day WHERE rn=cast(ceil(n/2.0) AS BIGINT)),
                gaps AS (SELECT *,epoch(ts-lag(ts) OVER(PARTITION BY name,aggregation,CAST(ts AS DATE) ORDER BY ts)) AS seconds FROM x)
                SELECT strftime(ts,'%Y-%m') AS month,name,aggregation,seconds,count(*) intervals FROM gaps WHERE seconds IS NOT NULL GROUP BY 1,2,3,4''')
    build_signal_inventory(groups)
    return daily


def build_signal_inventory(groups):
    union = ' UNION ALL '.join(f'SELECT * FROM {d}_signals' for d in groups if d.startswith(('measurements','setpoints')))
    C.execute(f'''CREATE OR REPLACE TABLE signal_inventory AS
        SELECT s.*,regexp_extract(s.name,'(\\*T\\.[0-9]+=[A-Za-z0-9*_-]+)',1) cic,
          regexp_extract(s.name,'\\*T\\.([0-9]+)=',1) building_code,
          regexp_extract(s.name,'\\*T\\.[0-9]+=([A-Za-z]+)',1) system_code,
          d.signal_group,d.asset_type,d.quantity, d.name IS NOT NULL dictionary_match,
          s.valid_values=0 entirely_null, s.valid_values>0 AND s.minimum=s.maximum constant_month,
          CASE WHEN d.unit IN ('A','kWh','h','mm/s','Hz','sec','min','rpm') THEN s.negative_rows ELSE NULL END impossible_negative_candidates
        FROM ({union}) s LEFT JOIN (
          SELECT kind,name_key,first(name) name,first(signal_group) signal_group,
                 first(asset_type) asset_type,first(quantity) quantity,first(unit) unit FROM dictionary_keys GROUP BY 1,2
        ) d ON upper(trim(s.name))=d.name_key
          AND d.kind=CASE WHEN s.dataset LIKE 'measurements%' THEN 'measurements' ELSE 'setpoints' END''')
    export('04_signal_aggregations.csv','SELECT * FROM signal_inventory ORDER BY dataset,month,name,aggregation')
    signal_rows = export('04_signal_inventory.csv', '''SELECT dataset,month,name,first(cic) cic,
        first(building_code) building_code,first(system_code) system_code,first(signal_group) signal_group,
        first(asset_type) asset_type,first(quantity) quantity,first(unit) unit,
        string_agg(DISTINCT aggregation,',' ORDER BY aggregation) aggregations,
        sum(rows) rows,sum(valid_values) valid_values,min(minimum) minimum,max(maximum) maximum,
        sum(mean*valid_values)/nullif(sum(valid_values),0) mean,
        bool_and(dictionary_match) dictionary_match,bool_and(entirely_null) entirely_null,
        bool_and(constant_month) all_aggregations_constant,
        sum(sentinel_rows) sentinel_rows,sum(negative_rows) negative_rows,
        sum(impossible_negative_candidates) impossible_negative_candidates
        FROM signal_inventory GROUP BY 1,2,3 ORDER BY 1,2,3''')
    pattern = re.compile(r'^Bettl\s+(\S+)\s+(.*?)\s+(\*T\.\d+=([A-Za-z0-9*_-]+))\s+(.*)$')
    for r in signal_rows:
        m=pattern.match(r['name'])
        r['parse_success']=bool(m)
        r['bouwdeel']=m[1] if m else None
        r['object']=m[2] if m else None
        r['component_code']=m[4].rstrip('*').split('-',1)[1] if m and '-' in m[4] else None
        r['parsed_quantity']=m[5] if m else None
        r['backup']=bool(m and m[4].endswith('*'))
    write('04_signal_inventory.csv',signal_rows)
    export('04_signal_counts.csv', '''SELECT dataset,month,count(DISTINCT name) distinct_names,
        count(DISTINCT replace(name,'* ', ' ')) names_without_backup_marker,
        count(DISTINCT name) FILTER(WHERE regexp_matches(cic,'\\*$')) backup_names,
        count(DISTINCT name) FILTER(WHERE cic='') parse_failure_names
        FROM signal_inventory GROUP BY 1,2''')
    export('04_system_counts.csv', '''SELECT dataset,month,system_code,building_code,count(DISTINCT name) signals,
        sum(rows) rows FROM signal_inventory GROUP BY 1,2,3,4''')
    export('04_parse_failures.csv', '''SELECT DISTINCT dataset,name FROM signal_inventory WHERE cic='' LIMIT 20''')
    export('06_asset_feasibility.csv', '''SELECT dataset,month,coalesce(asset_type,system_code) asset_type,
        system_code,quantity,unit,aggregation,count(*) signals,min(minimum) minimum,max(maximum) maximum,
        sum(mean*valid_values)/nullif(sum(valid_values),0) mean,avg(cast(constant_month AS INT)) share_constant,
        min(min_timestamps_per_day) min_timestamps_per_day,max(max_timestamps_per_day) max_timestamps_per_day
        FROM signal_inventory GROUP BY 1,2,3,4,5,6,7''')
    export('06_requested_quantities.csv', '''SELECT * FROM signal_inventory WHERE
        regexp_matches(lower(name||' '||coalesce(unit,'')), 'bedrijfsur|draaiur|run.?hour|start|trilling|vibr|mm/s|kwh|energie')''')


def logbooks(groups):
    daily = []
    for dataset in groups:
        if not dataset.startswith(('logbook','testhistorie')): continue
        cols = [r[0] for r in C.execute(f'DESCRIBE {dataset}').fetchall()]
        daily += export('05_daily_'+dataset+'.csv',f'SELECT {lit(dataset)} dataset,CAST(ts AS DATE) AS day,count(*) rows,NULL::BIGINT distinct_timestamps FROM {dataset} GROUP BY 2 ORDER BY 2')
        export('05_month_system_'+dataset+'.csv',f"SELECT strftime(ts,'%Y-%m') AS month,system_code,count(*) rows FROM {dataset} GROUP BY 1,2")
        export('05_priority_'+dataset+'.csv',f'SELECT priority,count(*) rows FROM {dataset} GROUP BY 1 ORDER BY 1')
        export('05_csa_'+dataset+'.csv',f"SELECT count(*) total_rows,count(*) FILTER(WHERE system_code='CSA') csa_rows,100.0*count(*) FILTER(WHERE system_code='CSA')/count(*) csa_pct FROM {dataset}")
        if 'uncleaned' in dataset:
            export('05_raw_sensitivity_'+dataset+'.csv',f'''SELECT count(*) rows,
                count(*) FILTER(WHERE regexp_matches(Omschrijving,'(?i)bedien|gebruiker|operator|login|inlog')) potential_operator_rows,
                count(*) FILTER(WHERE NOT regexp_matches(Omschrijving,'\\*T\\.[0-9]+=')) no_cic_rows,
                'Omschrijving' suppressed_column,
                'All raw descriptions withheld; personal names/initials cannot be reliably excluded.' privacy_note
                FROM {dataset}_source''')
            export('05_raw_parse_'+dataset+'.csv',f'''SELECT count(*) rows,
                count(*) FILTER(WHERE message IS NULL) unparsed_messages,
                count(*) FILTER(WHERE class='[unparsed]') unparsed_classes,
                count(*) FILTER(WHERE direction='[unparsed]') unparsed_directions FROM {dataset}''')
        for column in ['class','direction']:
            export('05_'+column+'_'+dataset+'.csv',f'SELECT {q(column)},count(*) rows FROM {dataset} GROUP BY 1 ORDER BY 2 DESC')
        # Only emit message values known from the reference dictionary. All others
        # remain counted without exposing potentially identifying free text.
        export('05_messages_'+dataset+'.csv',f'''SELECT CASE WHEN message IN (SELECT melding FROM dictionary_sheet_7)
            THEN left(message,80) ELSE '[unreviewed message suppressed]' END message,count(*) rows
            FROM {dataset} GROUP BY 1 ORDER BY 2 DESC LIMIT 100''')
        export('05_opc_'+dataset+'.csv',f'''SELECT strftime(ts,'%Y-%m') AS month,count(*) rows FROM {dataset}
            WHERE lower(class)='storing' AND regexp_matches(message,'(?i)\\sOPC$') GROUP BY 1''')
        export('05_tests_'+dataset+'.csv',f'''SELECT strftime(ts,'%Y-%m') AS month,system_code,object,
            message,count(*) rows FROM {dataset} WHERE lower(message) IN
            ('test actief','test geslaagd','test niet geslaagd','test onderbroken') GROUP BY 1,2,3,4''')
        export('05_bi_escalations_'+dataset+'.csv',f'''SELECT ts,event_instant,cic,object,message FROM {dataset}
            WHERE system_code='BI' AND lower(message) IN ('direct herstel','herstelperiode verlopen','sluiten tunnelbuis') ORDER BY ts''')
        transition_pairing(dataset)
    return daily


def transition_pairing(dataset):
    export('05_pairing_eligibility_'+dataset+'.csv',f'''SELECT strftime(ts,'%Y-%m') AS month,
        count(*) FILTER(WHERE lower(direction) IN ('komt','gaat','in','uit')) transition_rows,
        count(*) FILTER(WHERE lower(direction) IN ('komt','gaat','in','uit') AND cic='') transition_rows_without_cic
        FROM {dataset} GROUP BY 1''')
    # Pair across the complete available history before assigning monthly counts.
    export('05_pairing_'+dataset+'.csv',f'''
        WITH x AS (SELECT *,CASE lower(direction) WHEN 'komt' THEN 1 WHEN 'in' THEN 1
            WHEN 'gaat' THEN -1 WHEN 'uit' THEN -1 ELSE 0 END state FROM {dataset}),
        transitions AS (SELECT *,lag(state) OVER w previous_state,lead(state) OVER w next_state
            FROM x WHERE state<>0 AND cic<>'' WINDOW w AS(PARTITION BY cic,message,class,backup ORDER BY event_instant,filename,direction)),
        a AS (SELECT strftime(ts,'%Y-%m') AS month,system_code,count(*) transitions,
            count(*) FILTER(WHERE state=1 AND coalesce(next_state,0)<>-1) komt_without_next_gaat,
            count(*) FILTER(WHERE state=-1 AND coalesce(previous_state,0)<>1) gaat_without_previous_komt,
            count(*) FILTER(WHERE state=1 AND previous_state=1) consecutive_duplicate_komt
            FROM transitions GROUP BY 1,2)
        SELECT * FROM a''')
    backup_pairs(dataset)


def backup_pairs(dataset):
    # Greedy chronological one-to-one matching: each backup event consumes at most
    # one primary event with the same canonical tag, message, and direction.
    result = C.execute(f'''SELECT regexp_replace(cic,'\\*$','') canonical_cic,message,direction,
        backup,event_instant,system_code FROM {dataset} WHERE
        (system_code IN ('JPA','SGA','JLB','EFB','SGB') OR regexp_matches(lower(coalesce(object,'')),
         'pomp|rookluik|vluchtdeur|brandblus|bluswater|fire')) AND ts IS NOT NULL
        ORDER BY 1,2,3,event_instant,backup''')
    def rows():
        while batch := result.fetchmany(8192):
            yield from batch
    from matching import match_events
    matched = match_events(rows())
    write('05_backup_pairs_'+dataset+'.csv',matched,
          ['month','system_code','primary','backup','matched','only_primary','only_backup','tolerance_seconds','exact_matches','offset_min','offset_median','offset_max'])


def coverage(daily, groups):
    expanded=[]
    for dataset in groups:
        items={r['day']:r for r in daily if r['dataset']==dataset and r['day'] is not None}
        if not items:continue
        day,end=min(items),max(items)
        while day<=end:
            expanded.append(dict(dataset=dataset,day=day,rows=items.get(day,{}).get('rows',0),
                                 distinct_timestamps=items.get(day,{}).get('distinct_timestamps'),gap=day not in items))
            day+=dt.timedelta(days=1)
    write('03_rows_per_day.csv',expanded)
    dates=['2026-06-08','2026-07-15','2026-07-16','2026-08-04','2026-09-03','2026-09-09','2026-09-23',
           '2026-09-25','2026-09-26','2026-10-01','2026-10-02']+[f'2026-10-{d:02}' for d in range(15,23)]+['2026-10-25']
    known=[]
    for dataset in ['measurements_cleaned','measurements_uncleaned','logbook_cleaned','logbook_uncleaned']:
        for date in dates:
            day=dt.date.fromisoformat(date)
            rows=next((r['rows'] for r in expanded if r['dataset']==dataset and r['day']==day),0)
            priority=None
            if dataset.startswith('logbook'):
                priority=C.execute(f'SELECT count(*) FROM {dataset} WHERE CAST(ts AS DATE)=? AND priority BETWEEN 1 AND 3',[day]).fetchone()[0]
            known.append(dict(dataset=dataset,date=date,data_exists=rows>0,rows=rows,priority_1_to_3_rows=priority))
    write('08_known_events.csv',known)
    tz=[]
    for dataset in groups:
        cols=[x[0] for x in C.execute(f'DESCRIBE {dataset}').fetchall()]
        if 'ts' not in cols:continue
        tz+=export('03_dst_'+dataset+'.csv',f'''SELECT {lit(dataset)} dataset,CAST(ts AS DATE) AS day,
            extract(hour FROM ts) AS hour,count(*) rows,count(DISTINCT ts) distinct_local_timestamps
            FROM {dataset} WHERE CAST(ts AS DATE) IN ('2026-10-25','2026-03-29') GROUP BY 2,3 ORDER BY 2,3''')
        sourcecols=[x[0] for x in C.execute(f'DESCRIBE {dataset}_source').fetchall()]
        if 'tijd_utc' in sourcecols:
            export('03_clock_offsets_'+dataset+'.csv',f'''SELECT strftime(clock.ts,'%Y-%m') AS month,
                clock.local_minus_utc_hours,count(*) rows FROM {dataset}_source src
                JOIN measurement_clock clock ON src.tijd_lokaal=clock.instant GROUP BY 1,2''')
        elif 'Tijdzone' in sourcecols:
            export('03_clock_offsets_'+dataset+'.csv',f'SELECT Tijdzone,count(*) rows FROM {dataset}_source GROUP BY 1')


def linkage(groups):
    export('07_intervention_rule_matches.csv', '''SELECT count(*) rules,
        count(*) FILTER(WHERE EXISTS(SELECT 1 FROM logbook_cleaned l WHERE
          regexp_replace(upper(l.cic),'\\*$','')=upper(r."CIC-code"))) rules_with_logbook_object,
        count(*) FILTER(WHERE EXISTS(SELECT 1 FROM signal_inventory s WHERE
          regexp_replace(upper(s.cic),'\\*$','')=upper(r."CIC-code"))) rules_with_measurement_object
        FROM intervention_rules_sheet_0 r''')
    for dataset in groups:
        if dataset.startswith(('measurements','setpoints')):
            kind='measurements' if dataset.startswith('measurements') else 'setpoints'
            export('07_matches_'+dataset+'.csv',f'''SELECT month,count(DISTINCT name) observed_names,
                count(DISTINCT name) FILTER(WHERE dictionary_match) matched_names,
                100.0*count(DISTINCT name) FILTER(WHERE dictionary_match)/count(DISTINCT name) match_pct
                FROM signal_inventory WHERE dataset={lit(dataset)} GROUP BY 1''')
            export('07_unmatched_'+dataset+'.csv',f'''SELECT month,name,sum(rows) rows FROM signal_inventory
                WHERE dataset={lit(dataset)} AND NOT dictionary_match GROUP BY 1,2 ORDER BY rows DESC LIMIT 30''')
            export('07_dictionary_absent_'+dataset+'.csv',f'''SELECT m.month,d.name FROM
                (SELECT DISTINCT month FROM signal_inventory WHERE dataset={lit(dataset)}) m CROSS JOIN dictionary_keys d
                WHERE d.kind={lit(kind)} AND NOT EXISTS(SELECT 1 FROM signal_inventory s WHERE s.dataset={lit(dataset)}
                AND s.month=m.month AND upper(trim(s.name))=d.name_key)''')
        elif dataset.startswith(('logbook','testhistorie')):
            export('07_matches_'+dataset+'.csv',f'''WITH x AS (SELECT DISTINCT regexp_replace(upper(cic),'\\*$','') cic FROM {dataset}),
                d AS(SELECT DISTINCT upper(cic_code) cic FROM dictionary_sheet_6)
                SELECT count(*) observed_objects,count(*) FILTER(WHERE d.cic IS NOT NULL) matched_objects,
                100.0*count(*) FILTER(WHERE d.cic IS NOT NULL)/count(*) match_pct FROM x LEFT JOIN d USING(cic)''')
            export('07_unmatched_'+dataset+'.csv',f'''SELECT cic,count(*) rows FROM {dataset} WHERE
                regexp_replace(upper(cic),'\\*$','') NOT IN(SELECT upper(cic_code) FROM dictionary_sheet_6)
                GROUP BY 1 ORDER BY 2 DESC LIMIT 30''')
    # Prefer the revised RVO workbook; never emit its free-text fields.
    cols=[x[0] for x in C.execute('DESCRIBE rvo_revised_sheet_0').fetchall()]
    code=q('CIC-deelsysteem')
    export('07_rvo_linkage.csv',f'''WITH x AS (SELECT row_number() OVER() rvo_row,
        try_cast(Meldingsdatum AS TIMESTAMP)::DATE AS day,
        regexp_extract_all(Feiten,'\\*T\\.[0-9]{{2}}=[A-Z]{{2,}}[A-Z0-9*-]*') extracted_cics,
        {code} revised_system_code FROM rvo_revised_sheet_0)
        SELECT x.*,len(extracted_cics)>0 has_extracted_cic,
        (SELECT count(*) FROM logbook_cleaned l WHERE CAST(l.ts AS DATE) BETWEEN x.day-1 AND x.day+1
          AND list_contains(x.extracted_cics,regexp_replace(l.cic,'\\*$',''))) logbook_rows_with_exact_cic_near_date
        FROM x''')


def compare_and_benchmark(groups):
    results=[]
    for kind in ['measurements','logbook','testhistorie','setpoints']:
        a,b=kind+'_cleaned',kind+'_uncleaned'
        if a not in groups or b not in groups:
            results.append(dict(dataset=kind,comparison='Only one variant present',overlap_start=None,overlap_end=None,
                                cleaned_overlap_rows=None,uncleaned_overlap_rows=None,identical_overlap_counts=None))
            continue
        alo,ahi=C.execute(f'SELECT min(ts),max(ts) FROM {a}').fetchone()
        blo,bhi=C.execute(f'SELECT min(ts),max(ts) FROM {b}').fetchone()
        lo,hi=max(alo,blo),min(ahi,bhi)
        ac=C.execute(f'SELECT count(*) FROM {a} WHERE ts BETWEEN ? AND ?',[lo,hi]).fetchone()[0] if lo<=hi else 0
        bc=C.execute(f'SELECT count(*) FROM {b} WHERE ts BETWEEN ? AND ?',[lo,hi]).fetchone()[0] if lo<=hi else 0
        results.append(dict(dataset=kind,comparison='Exact inclusive timestamp intersection; no deduplication',
                            overlap_start=lo,overlap_end=hi,cleaned_overlap_rows=ac,uncleaned_overlap_rows=bc,
                            identical_overlap_counts=ac==bc))
        if lo>hi:
            results[-1].update(comparison='No timestamp overlap',overlap_start=None,overlap_end=None,identical_overlap_counts=None)
    write('01_cleaned_vs_uncleaned.csv',results)
    export('09_benchmark_rows_per_day.csv', '''SELECT CAST(ts AS DATE) AS day,count(*) rows FROM measurements_cleaned GROUP BY 1''',
           'benchmark: cleaned measurements rows per day')
    benchmark_one_signal()


def benchmark_one_signal():
    signal,aggregation=C.execute("SELECT name,aggregation FROM signal_inventory WHERE dataset='measurements_cleaned' ORDER BY CASE WHEN lower(aggregation)='value' THEN 0 ELSE 1 END,name LIMIT 1").fetchone()
    export('09_benchmark_one_signal.csv', f'''SELECT {lit(signal)} signal,{lit(aggregation)} aggregation,CAST(ts AS DATE) AS day,
        min(value) minimum,avg(value) mean,max(value) maximum FROM measurements_cleaned
        WHERE name={lit(signal)} AND aggregation={lit(aggregation)} GROUP BY 3''','benchmark: one cleaned signal daily min mean max')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--stage',choices=['all','inventory','schema','analysis','finalize','report'],default='all')
    parser.add_argument('--reuse-daily',action='store_true',help='Reuse daily aggregates only when source integrity and exact row totals reconcile.')
    args=parser.parse_args()
    if args.stage in ['all','inventory']:
        groups,workbooks=inventory()
        (OUT/'datasets.json').write_text(json.dumps({k:[str(p) for p in v] for k,v in groups.items()},indent=2),encoding='utf-8')
    else:
        groups={k:[Path(p) for p in v] for k,v in json.loads((OUT/'datasets.json').read_text()).items()}
        workbooks=json.loads((OUT/'workbook_sheets.json').read_text())
    if args.stage in ['all','schema']: schemas(groups,workbooks)
    if args.stage in ['all','analysis']:
        if args.reuse_daily:
            assert snapshot()==json.loads((OUT/'source_manifest_before.json').read_text(encoding='utf-8')), 'Source manifest changed; cannot reuse aggregates.'
        normalize(groups)
        daily=measurements(groups,args.reuse_daily)+logbooks(groups)
        coverage(daily,groups)
        linkage(groups)
        compare_and_benchmark(groups)
    if args.stage=='finalize':
        assert snapshot()==json.loads((OUT/'source_manifest_before.json').read_text(encoding='utf-8')), 'Source manifest changed.'
        normalize(groups)
        daily=[]
        for dataset in groups:
            filename=('03_days_' if dataset.startswith('measurements') else '05_daily_')+dataset+'.csv'
            if dataset.startswith(('measurements','logbook','testhistorie')):
                with (OUT/filename).open(encoding='utf-8-sig') as f:
                    for row in csv.DictReader(f):
                        row['day']=dt.date.fromisoformat(row['day']) if row['day'] else None
                        row['rows']=int(row['rows'])
                        daily.append(row)
        coverage(daily,groups)
        linkage(groups)
        compare_and_benchmark(groups)
    if args.stage in ['all','analysis','finalize','report']:
        before=json.loads((OUT/'source_manifest_before.json').read_text())
        after=snapshot()
        (OUT/'source_integrity.json').write_text(json.dumps(dict(unchanged=before==after,file_count=len(after),
            changed_paths=[p for p in set(before)|set(after) if before.get(p)!=after.get(p)]),indent=2),encoding='utf-8')
    versions={p:importlib.metadata.version(p) for p in ['duckdb','pyarrow','openpyxl','psutil','tzdata','pytz']}
    (ROOT/'profile_scripts'/'requirements.txt').write_text('\n'.join(f'{k}=={v}' for k,v in versions.items())+'\n',encoding='utf-8')
    C.close()


if __name__=='__main__':
    main()
