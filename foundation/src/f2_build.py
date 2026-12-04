"""Part B of F2: the measurement side of the foundation (F2-01 to F2-08).

Run after f1_patch.py:  python foundation/src/f2_build.py [--steps a,b,...]
Steps (default all, in order): schema, signals, placeholders, measurement, coverage,
aggregates, windows, labels, views.

Rules: the cleaned measurement files are read one month at a time with DuckDB; no full
table is loaded into pandas; readings are never deleted, replaced or imputed, only flagged.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from f2_common import (replace_folder, BASE, MONTHS, REPORTS, STATS, TABLES, Evidence, connect, literal, load_dictionary_sheet, month_file,
                       posix, register_arrow, register_tables, rows_of, write_csv)

FIXED_CANDIDATES = [327680, -1, 9999, 65535, 32767, -32768, 99999]
DELIVERY_END_LOCAL = '2026-10-27 23:59:00'
# Plausible ranges are proposals per quantity and unit. A tolerance of 0.1 below zero is allowed
# for non-negative electrical quantities because de-energised sensors report small negative noise.
PLAUSIBLE = {
    ('Aantal foutieve detectie', '[-]'): (0, 100, 'Non-negative count per minute; observed p99.9 below 10.'),
    ('Geen detectie', '[-]'): (0, 100, 'Non-negative count per minute; observed p99.9 at 10.'),
    ('Batterij capaciteit', 'min'): (0, 1440, 'Remaining UPS battery runtime cannot be negative; more than 24 hours is implausible for a tunnel UPS.'),
    ('Batterij capaciteit %', '%'): (0, 100, 'State of charge is a percentage.'),
    ('Blind vermogen (kVAR)', 'kvar'): (-500, 500, 'Reactive power is signed; magnitude bounded by the largest observed apparent power (about 322 kVA) with margin.'),
    ('Cosinus Phi', 'Grd'): (-1, 1, 'Power factor is a cosine and lies between -1 and 1.'),
    ('Frequentie (Hz)', 'Hz'): (-0.1, 55, 'Mains frequency is about 50 Hz when energised and 0 when off; 55 Hz is the upper band of the Stage 2 proposal.'),
    ('Inschakelduur per start', 'min'): (0, 1440, 'Run time per start is non-negative and at most one day.'),
    ('Luchtvochtigheid', '%'): (0, 100, 'Relative humidity is a percentage.'),
    ('Meetwaarde', 'bar'): (-0.1, 25, 'Fire main water pressure; observed maximum 8.4 bar; 25 bar exceeds normal fire main design pressure.'),
    ('Motorstroom', 'A'): (-0.1, 1000, 'Motor current is non-negative; 1000 A allows for start-up current of the largest fan motors.'),
    ('Schijnbaar verm. (kVA)', 'kVA'): (-0.1, 1000, 'Apparent power is non-negative; observed maximum 322 kVA.'),
    ('Snelheid', '[-]'): (-3000, 3000, 'Signed drive speed without unit; observed p0.1 and p99.9 within about 182 and maximum 2914, consistent with rpm.'),
    ('Spanning fase L1', 'V'): (-0.1, 500, 'Phase voltage of 230/400 V systems; observed maximum 426 V.'),
    ('Spanning fase L2', 'V'): (-0.1, 500, 'Phase voltage of 230/400 V systems; observed maximum 427 V.'),
    ('Spanning fase L3', 'V'): (-0.1, 500, 'Phase voltage of 230/400 V systems; observed maximum 430 V.'),
    ('Stroom fase L1', 'A'): (-0.1, 2000, 'Phase current is non-negative; 2000 A exceeds the feeder ratings.'),
    ('Stroom fase L2', 'A'): (-0.1, 2000, 'Phase current is non-negative; 2000 A exceeds the feeder ratings.'),
    ('Stroom fase L3', 'A'): (-0.1, 2000, 'Phase current is non-negative; 2000 A exceeds the feeder ratings.'),
    ('TSD sectie bezettijd', 'sec'): (0, 86400, 'Occupancy time of a standstill detection section is non-negative and at most one day.'),
    ('Temperatuur', 'grd C'): (-40, 80, 'Ambient and equipment temperatures in a Dutch tunnel; -40 to 80 degrees Celsius.'),
    ('Timer (min)', 'min'): (0, 59, 'Minutes part of a countdown timer.'),
    ('Timer (sec)', 'sec'): (0, 59, 'Seconds part of a countdown timer.'),
    ('Timer (uren)', 'h'): (0, 8760, 'Hours part of a countdown timer, at most one year.'),
    ('Verificatie Timer', 'sec'): (0, 3600, 'Alarm verification time; observed value 180 seconds.'),
    ('Vermogen', 'kW'): (-500, 1000, 'Real power is signed (negative for export or measurement direction); observed maximum 323 kW.'),
    ('Windrichting', 'Grd'): (0, 360, 'Wind direction in degrees.'),
    ('Windsnelheid', 'mm/s'): (0, 100, 'Non-negative wind speed; values look like m/s, so 100 is a generous upper bound.'),
}
QUANTITY_EN = None  # filled lazily from f2_labels


def month_bounds(month):
    """UTC bounds of the source month: minute-end timestamps whose local time falls in that month."""
    y, m = map(int, month.split('-'))
    nxt = f'{y + (m == 12)}-{(m % 12) + 1:02d}-01 00:00:00'
    end_local = min(nxt, '2026-10-28 00:00:00')
    return f'{month}-01 00:00:00', end_local


class F2:
    def __init__(self):
        self.con, self.settings = connect()
        self.ev = Evidence(self.con)
        self.ev.runtime['settings_f2_build'] = self.settings
        self.con.execute("CREATE MACRO norm(s) AS lower(regexp_replace(trim(nfc_normalize(s)), '\\s+', ' ', 'g'))")
        register_tables(self.con)

    def timed(self, name, fn):
        started = time.perf_counter()
        fn()
        self.ev.runtime[f'step_{name}'] = round(time.perf_counter() - started, 1)
        self.ev.flush()
        print(f'step {name}: {time.perf_counter() - started:.1f} s', flush=True)

    # Step 1: read the source schema before building anything (documented in README).
    def schema(self):
        parts, meta = [], []
        for m in MONTHS:
            f = literal(posix(month_file(m)))
            parts.append(f"SELECT '{m}' AS month,column_name,column_type FROM (DESCRIBE SELECT * FROM read_parquet({f}))")
            meta.append(f"SELECT '{m}' AS month,sum(num_rows) metadata_rows FROM parquet_file_metadata({f})")
        self.ev.csv('EV-F2-00-01', 'F2-01', 'Column names and types of the five cleaned measurement files', ' UNION ALL '.join(parts))
        self.ev.csv('EV-F2-00-02', 'R2-01', 'Source rows per month from Parquet footers (independent of row scans)', ' UNION ALL '.join(meta))

    # F2-01 dim_signal
    def signals(self):
        con = self.con
        con.execute('DROP TABLE IF EXISTS sig_month')
        for i, m in enumerate(MONTHS):
            sql = f"""SELECT '{m}' AS month,Naam,min(systeem) systeem,min(tag) tag,min(grootheid) quantity,min(Eenheid) unit,
                count(DISTINCT systeem) n_systeem,count(DISTINCT tag) n_tag,count(DISTINCT grootheid) n_quantity,count(DISTINCT Eenheid) n_unit,
                min(CAST(tijd_utc AS TIMESTAMPTZ)) first_ts,max(CAST(tijd_utc AS TIMESTAMPTZ)) last_ts,
                list(DISTINCT type_meting ORDER BY type_meting) stats,count(*) source_rows
                FROM read_parquet({literal(posix(month_file(m)))}) GROUP BY Naam"""
            con.execute(('CREATE TABLE sig_month AS ' if i == 0 else 'INSERT INTO sig_month ') + sql)
            self.ev.save_sql(f'EV-F2-01-0{i + 1}', sql)
        self.ev.csv('EV-F2-01-06', 'R2-02', 'Source rows and distinct signals per month (row scan)',
                    "SELECT month,count(*) signals,sum(source_rows) source_rows,max(n_systeem) max_buildings_per_name,max(n_tag) max_tags_per_name,max(n_quantity) max_quantities_per_name,max(n_unit) max_units_per_name FROM sig_month GROUP BY 1 ORDER BY 1")
        md = load_dictionary_sheet('Meetwaarden')
        register_arrow(con, 'dict_measures', [dict(Naam=r['Naam'], grootheid=r['grootheid'], Eenheid=r['Eenheid'], signaalgroep=r['signaalgroep'],
                                                   cic_code=r['cic_code'], types=r['types']) for r in md])
        rows = rows_of(con, """WITH s AS(SELECT Naam,min(systeem) systeem,min(tag) tag,min(quantity) quantity,min(unit) unit,list(month ORDER BY month) months_present,
                min(first_ts) first_ts_utc,max(last_ts) last_ts_utc,
                list({'month':month,'statistics':array_to_string(stats,'/')} ORDER BY month) statistics_present FROM sig_month GROUP BY Naam)
            SELECT row_number() OVER(ORDER BY s.Naam) signal_id,s.*,d.grootheid dict_quantity,d.Eenheid dict_unit,d.signaalgroep,d.cic_code,d.Naam IS NOT NULL in_dictionary
            FROM s LEFT JOIN dict_measures d USING(Naam) ORDER BY 1""")
        names = {r['object_key']: r['display_name_en'] for r in rows_of(con, 'SELECT object_key,display_name_en FROM dim_object')}
        from f2_labels import QUANTITIES, UNITS
        by_name = {r['Naam']: r for r in rows}
        out, conflicts = [], []
        for r in rows:
            backup = bool(re.search(r'=\S+\* ', r['Naam']))
            primary = re.sub(r'(=\S+)\* ', r'\1 ', r['Naam']) if backup else None
            key = ('*' + r['systeem'] + '=' + re.sub(r'\*$', '', r['tag'])).upper()
            quantity = r['dict_quantity'] or r['quantity']
            unit = r['dict_unit'] or r['unit']
            if r['dict_quantity'] and (r['dict_quantity'] != r['quantity'] or r['dict_unit'] != r['unit']):
                conflicts.append(dict(signal_name_hash=r['signal_id'], source_quantity=r['quantity'], dictionary_quantity=r['dict_quantity'], source_unit=r['unit'], dictionary_unit=r['dict_unit']))
            low, high, basis = PLAUSIBLE.get((quantity, unit), (None, None, 'No proposal for this quantity and unit.'))
            q_en, q_short, _ = QUANTITIES.get(quantity, (quantity, quantity, ''))
            u_short = UNITS.get(unit, (unit, unit, ''))[1]
            obj = names.get(key, key)
            display = f'{obj}, {q_en[0].lower() + q_en[1:]} ({u_short})' + (', backup copy' if backup else '')
            out.append(dict(signal_id=r['signal_id'], signal_name=r['Naam'], object_key=key, is_backup=backup,
                            primary_signal_id=by_name[primary]['signal_id'] if primary in by_name else None,
                            system_code=re.match(r'[A-Za-z]+', r['tag']).group(0).upper(), quantity=quantity, unit=unit,
                            signal_group=r['signaalgroep'], months_present=r['months_present'], first_ts_utc=r['first_ts_utc'],
                            last_ts_utc=r['last_ts_utc'], statistics_present=r['statistics_present'], plausible_low=low,
                            plausible_high=high, plausible_basis=('Proposal: ' + basis), display_name_en=display,
                            short_name_en=short_name(obj, q_short, u_short, backup), in_dictionary=r['in_dictionary']))
        import pyarrow as pa
        schema = pa.schema([('signal_id', pa.int16()), ('signal_name', pa.string()), ('object_key', pa.string()), ('is_backup', pa.bool_()),
                            ('primary_signal_id', pa.int16()), ('system_code', pa.string()), ('quantity', pa.string()), ('unit', pa.string()),
                            ('signal_group', pa.string()), ('months_present', pa.list_(pa.string())), ('first_ts_utc', pa.timestamp('us', tz='UTC')),
                            ('last_ts_utc', pa.timestamp('us', tz='UTC')),
                            ('statistics_present', pa.list_(pa.struct([('month', pa.string()), ('statistics', pa.string())]))),
                            ('plausible_low', pa.float64()), ('plausible_high', pa.float64()), ('plausible_basis', pa.string()),
                            ('display_name_en', pa.string()), ('short_name_en', pa.string()), ('in_dictionary', pa.bool_())])
        con.register('dim_signal_rows', pa.Table.from_pylist(out, schema=schema))
        self.ev.table('EV-F2-01-07', 'F2-01', 'dim_signal', 'SELECT * FROM dim_signal_rows ORDER BY signal_id', 'F2-01: one row per measurement signal name')
        write_csv(REPORTS / 'f2' / 'EV-F2-01-08.csv', conflicts or [dict(note='no conflicts between source and dictionary quantity or unit')])
        self.ev.record('EV-F2-01-08', 'F2-01', 'Source versus dictionary quantity/unit conflicts', 'foundation/src/f2_build.py (signals)', REPORTS / 'f2' / 'EV-F2-01-08.csv', len(conflicts), 0)
        self.ev.csv('EV-F2-01-09', 'R2-10', 'Signal counts by group, backup flag and link to dim_object',
                    """SELECT s.signal_group,s.is_backup,count(*) signals,count(o.object_key) linked_objects,count(*) FILTER(WHERE s.quantity='Motorstroom' AND o.object_class='physical_fan') fan_motor_current,
                       count(*) FILTER(WHERE s.quantity='Motorstroom' AND o.object_class='physical_fan' AND o.tube='1') fan_tube1,count(*) FILTER(WHERE s.quantity='Motorstroom' AND o.object_class='physical_fan' AND o.tube='2') fan_tube2
                       FROM dim_signal s LEFT JOIN dim_object o USING(object_key) GROUP BY ALL ORDER BY ALL""")

    # F2-03 dim_placeholder (built before fact_measurement because the flags use it)
    def placeholders(self):
        con = self.con
        fixed = ','.join(str(v) for v in FIXED_CANDIDATES)
        for t in ['ph_fixed', 'ph_quant', 'ph_rep']:
            con.execute(f'DROP TABLE IF EXISTS {t}')
        for i, m in enumerate(MONTHS):
            src = f'read_parquet({literal(posix(month_file(m)))})'
            q1 = f"SELECT Naam,Meting value,type_meting,count(*) n,min(CAST(tijd_utc AS TIMESTAMPTZ)) first_ts,max(CAST(tijd_utc AS TIMESTAMPTZ)) last_ts FROM {src} WHERE Meting IN ({fixed}) GROUP BY ALL"
            q2 = f"SELECT Naam,approx_quantile(Meting,0.001) p001,approx_quantile(Meting,0.999) p999,count(Meting) n FROM {src} GROUP BY Naam"
            q3 = f"SELECT Meting value,Eenheid unit,count(*) n,count(DISTINCT Naam) signals FROM {src} WHERE Meting NOT IN ({fixed}) AND (Meting<0 OR abs(Meting)>=1000) AND Meting=round(Meting) GROUP BY ALL"
            for t, q in [('ph_fixed', q1), ('ph_quant', q2), ('ph_rep', q3)]:
                con.execute((f'CREATE TABLE {t} AS ' if i == 0 else f'INSERT INTO {t} ') + q)
            self.ev.save_sql(f'EV-F2-03-0{i + 1}', q1 + ';\n' + q2 + ';\n' + q3)
        con.execute("""CREATE OR REPLACE TABLE ph_bounds AS WITH s AS(SELECT q.Naam,min(p001) p001,max(p999) p999 FROM ph_quant q GROUP BY 1),
            j AS(SELECT s.*,d.quantity,d.unit,d.signal_id,d.plausible_low,d.plausible_high FROM s JOIN dim_signal d ON d.signal_name=s.Naam),
            qr AS(SELECT quantity,unit,max(p999)-min(p001) quantity_range FROM j GROUP BY 1,2)
            SELECT j.*,greatest(j.p999-j.p001,qr.quantity_range,0.1*(j.plausible_high-j.plausible_low),1e-9) scale FROM j JOIN qr USING(quantity,unit)""")
        con.execute(f"CREATE OR REPLACE TABLE ph_repeated AS SELECT value,count(DISTINCT unit) units,sum(n) n FROM ph_rep GROUP BY 1 HAVING count(DISTINCT unit)>=3")
        repeated = [r['value'] for r in rows_of(con, 'SELECT value FROM ph_repeated')]
        rep_list = ','.join(repr(float(v)) for v in repeated) or 'NULL'
        con.execute('DROP TABLE IF EXISTS ph_other')
        for i, m in enumerate(MONTHS):
            src = f'read_parquet({literal(posix(month_file(m)))})'
            q = f"""SELECT x.Naam,x.Meting value,x.type_meting,count(*) n,min(CAST(x.tijd_utc AS TIMESTAMPTZ)) first_ts,max(CAST(x.tijd_utc AS TIMESTAMPTZ)) last_ts,
                bool_or(x.Meting IN ({rep_list})) is_repeated FROM {src} x JOIN ph_bounds b USING(Naam)
                WHERE x.Meting NOT IN ({fixed}) AND (x.Meting IN ({rep_list}) OR x.Meting<b.p001-10*b.scale OR x.Meting>b.p999+10*b.scale) GROUP BY ALL"""
            con.execute(('CREATE TABLE ph_other AS ' if i == 0 else 'INSERT INTO ph_other ') + q)
            self.ev.save_sql(f'EV-F2-03-1{i}', q)
        con.execute("""CREATE OR REPLACE TABLE ph_cand AS
            WITH a AS(SELECT Naam,value,type_meting,n,first_ts,last_ts,'fixed' kind FROM ph_fixed
                      UNION ALL SELECT Naam,value,type_meting,n,first_ts,last_ts,CASE WHEN is_repeated THEN 'repeated_across_units' ELSE 'isolated_extreme' END FROM ph_other)
            SELECT d.signal_id,a.value,min(kind) kind,sum(n) rows,min(first_ts) first_ts_utc,max(last_ts) last_ts_utc,count(DISTINCT type_meting)=4 in_all_statistics,
              string_agg(DISTINCT type_meting,'/' ORDER BY type_meting) statistics,d.plausible_low,d.plausible_high,d.signal_name
            FROM a JOIN dim_signal d ON d.signal_name=a.Naam GROUP BY d.signal_id,a.value,d.plausible_low,d.plausible_high,d.signal_name""")
        # Neighbourhood check for in-range fixed or repeated candidates: are there readings within +-1 of the value?
        con.execute("CREATE OR REPLACE TABLE ph_inrange AS SELECT signal_id,signal_name,value FROM ph_cand WHERE kind<>'isolated_extreme' AND value BETWEEN plausible_low AND plausible_high")
        con.execute('DROP TABLE IF EXISTS ph_neigh')
        for i, m in enumerate(MONTHS):
            src = f'read_parquet({literal(posix(month_file(m)))})'
            q = f"SELECT c.signal_id,c.value,count(*) n FROM {src} x JOIN ph_inrange c ON c.signal_name=x.Naam AND x.Meting>c.value-1 AND x.Meting<c.value+1 AND x.Meting<>c.value GROUP BY ALL"
            con.execute(('CREATE TABLE ph_neigh AS ' if i == 0 else 'INSERT INTO ph_neigh ') + q)
            self.ev.save_sql(f'EV-F2-03-2{i}', q)
        self.ev.table('EV-F2-03-30', 'F2-03', 'dim_placeholder', """WITH n AS(SELECT signal_id,value,sum(n) neighbour_rows FROM ph_neigh GROUP BY 1,2)
            SELECT c.signal_id,c.value,c.rows,c.first_ts_utc,c.last_ts_utc,c.in_all_statistics,
              CASE WHEN c.kind='isolated_extreme' THEN 'unknown'
                   WHEN c.value<c.plausible_low OR c.value>c.plausible_high THEN 'placeholder'
                   WHEN coalesce(n.neighbour_rows,0)>=c.rows THEN 'real' ELSE 'unknown' END label,
              CASE WHEN c.kind='isolated_extreme' THEN 'Isolated extreme: further outside the signal p0.1 to p99.9 range than 10 times the largest of the signal range, the quantity range and one tenth of the plausible range; not a known placeholder code'
                   WHEN c.value<c.plausible_low OR c.value>c.plausible_high THEN (CASE c.kind WHEN 'fixed' THEN 'Known placeholder code' ELSE 'Value repeated exactly across 3 or more units' END)||' outside the plausible range ['||c.plausible_low||', '||c.plausible_high||']'
                   WHEN coalesce(n.neighbour_rows,0)>=c.rows THEN 'Inside the plausible range and part of a continuum: '||coalesce(n.neighbour_rows,0)||' readings within plus or minus 1'
                   ELSE 'Inside the plausible range but isolated: only '||coalesce(n.neighbour_rows,0)||' readings within plus or minus 1' END basis,
              c.kind candidate_kind,c.statistics,coalesce(n.neighbour_rows,0) neighbour_rows
            FROM ph_cand c LEFT JOIN n USING(signal_id,value) ORDER BY c.signal_id,c.value""", 'F2-03: suspicious values per signal with label and basis')
        self.ev.csv('EV-F2-03-31', 'F2-03', 'Placeholder candidates by label and kind',
                    'SELECT label,candidate_kind,count(*) signal_values,sum(rows) rows FROM dim_placeholder GROUP BY ALL ORDER BY ALL')
        self.ev.csv('EV-F2-03-32', 'R2-09', 'Rows with value 327680, -1, 9999 or 65535 by label',
                    'SELECT value,label,count(*) signals,sum(rows) rows FROM dim_placeholder WHERE value IN (327680,-1,9999,65535) GROUP BY ALL ORDER BY ALL')

    # F2-02 fact_measurement (one Parquet file per source month)
    def measurement(self):
        con = self.con
        con.execute("""CREATE OR REPLACE TABLE sigmap AS SELECT d.signal_id,d.signal_name,d.is_backup,d.plausible_low lo,d.plausible_high hi,
            coalesce(list(p.value) FILTER(WHERE p.label='placeholder'),[]) ph,coalesce(list(p.value) FILTER(WHERE p.label='unknown'),[]) sus
            FROM dim_signal d LEFT JOIN dim_placeholder p USING(signal_id) GROUP BY ALL""")
        staging = TABLES / 'fact_measurement.building'
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        dups = []
        for m in MONTHS:
            started = time.perf_counter()
            src = f'read_parquet({literal(posix(month_file(m)))})'
            agg = ','.join(f"max(Meting) FILTER(WHERE type_meting='{s}') {c},count(*) FILTER(WHERE type_meting='{s}') n_{c}" for s, c, _ in STATS)
            q_pivot = f"SELECT s.signal_id,CAST(x.tijd_utc AS TIMESTAMPTZ) ts_utc,{agg},count(*) FILTER(WHERE type_meting NOT IN ('Value','Average','Min','Max')) n_other FROM {src} x JOIN sigmap s ON s.signal_name=x.Naam GROUP BY 1,2"
            con.execute('CREATE OR REPLACE TEMP TABLE piv AS ' + q_pivot)
            self.ev.save_sql(f'EV-F2-02-{m}-pivot', q_pivot)
            d = rows_of(con, f"SELECT '{m}' AS month,count(*) signal_minutes,count(*) FILTER(WHERE greatest(n_v_value,n_v_avg,n_v_min,n_v_max)>1) duplicate_keys,"
                             + ','.join(f'sum(n_{c}) rows_{c}' for _, c, _ in STATS) + ",sum(n_other) rows_other_statistic,"
                             + ','.join(f'count(*) FILTER(WHERE n_{c}=0) missing_{c}' for _, c, _ in STATS) + ' FROM piv')[0]
            dups.append(d)
            if d['duplicate_keys']:
                q_dup = f"SELECT Naam,CAST(tijd_utc AS TIMESTAMPTZ) ts_utc,type_meting,Meting,'{m}' AS month FROM {src} QUALIFY count(*) OVER(PARTITION BY Naam,tijd_utc,type_meting)>1"
                con.execute(f"COPY ({q_dup}) TO {literal(posix(staging.parent / f'fact_measurement_duplicates_{m}.parquet'))} (FORMAT PARQUET)")
            def bits(expr):
                return '+'.join(f'(coalesce({expr.format(c=c)},false))::UTINYINT*{b}' for _, c, b in STATS)
            q_out = f"""SELECT p.signal_id::SMALLINT signal_id,p.ts_utc,p.ts_utc-INTERVAL 1 MINUTE interval_start_utc,
                CAST((p.ts_utc-INTERVAL 1 MINUTE) AT TIME ZONE 'Europe/Amsterdam' AS DATE) local_date,
                p.v_value,p.v_avg,p.v_min,p.v_max,
                ({bits('p.n_{c}>0')})::UTINYINT present_mask,
                ({bits('p.n_{c}>0 AND p.{c} IS NULL')})::UTINYINT null_mask,
                ({bits('list_contains(s.ph,p.{c})')})::UTINYINT placeholder_mask,
                ({bits('list_contains(s.sus,p.{c})')})::UTINYINT suspect_mask,
                ({bits('p.{c} IS NOT NULL AND NOT coalesce(list_contains(s.ph,p.{c}),false) AND (p.{c}<s.lo OR p.{c}>s.hi)')})::UTINYINT out_of_range_mask,
                s.is_backup FROM piv p JOIN sigmap s USING(signal_id) ORDER BY p.signal_id,p.ts_utc"""
            folder = staging / f'month={m}'
            folder.mkdir(parents=True, exist_ok=True)
            con.execute(f"COPY ({q_out}) TO {literal(posix(folder / 'data_0.parquet'))} (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 1000000)")
            self.ev.save_sql(f'EV-F2-02-{m}-write', q_out)
            con.execute('DROP TABLE piv')
            self.ev.runtime[f'fact_measurement_{m}'] = round(time.perf_counter() - started, 1)
            self.ev.flush()
            print(f'fact_measurement {m}: {d["signal_minutes"]} rows, {time.perf_counter() - started:.1f} s', flush=True)
        replace_folder(staging, TABLES / 'fact_measurement')
        dup_files = sorted(TABLES.glob('fact_measurement_duplicates_*.parquet'))
        if dup_files:
            con.execute(f"COPY (SELECT * FROM read_parquet([{','.join(literal(posix(f)) for f in dup_files)}])) TO {literal(posix(TABLES / 'fact_measurement_duplicates.parquet'))} (FORMAT PARQUET)")
            for f in dup_files:
                f.unlink()
        else:
            con.execute(f"COPY (SELECT NULL::VARCHAR Naam,NULL::TIMESTAMPTZ ts_utc,NULL::VARCHAR type_meting,NULL::DOUBLE Meting,NULL::VARCHAR AS month WHERE false) TO {literal(posix(TABLES / 'fact_measurement_duplicates.parquet'))} (FORMAT PARQUET)")
        register_tables(con, ['fact_measurement', 'fact_measurement_duplicates'])
        write_csv(REPORTS / 'f2' / 'EV-F2-02-01.csv', dups)
        self.ev.record('EV-F2-02-01', 'R2-03', 'Pivot audit per month: signal-minutes, duplicate keys, rows per statistic, missing statistics',
                       'foundation/sql/EV-F2-02-<month>-pivot.sql', REPORTS / 'f2' / 'EV-F2-02-01.csv', len(dups), 0)
        n = con.execute('SELECT count(*) FROM fact_measurement').fetchone()[0]
        self.ev.record('EV-F2-02-02', 'F2-02', 'fact_measurement: one row per signal and minute, flags as bit masks',
                       'foundation/sql/EV-F2-02-<month>-write.sql', TABLES / 'fact_measurement', n, sum(v for k, v in self.ev.runtime.items() if k.startswith('fact_measurement_')))
        self.ev.csv('EV-F2-02-03', 'F2-02', 'Flag counts per month (signal-minutes with any bit set)',
                    "SELECT month,count(*) signal_minutes,count(*) FILTER(WHERE null_mask>0) null_minutes,count(*) FILTER(WHERE placeholder_mask>0) placeholder_minutes,count(*) FILTER(WHERE suspect_mask>0) suspect_minutes,count(*) FILTER(WHERE out_of_range_mask>0) out_of_range_minutes,"
                    + '+'.join(f'sum((null_mask&{b}>0)::INT)' for _, _, b in STATS) + ' null_values,'
                    + '+'.join(f'sum((placeholder_mask&{b}>0)::INT)' for _, _, b in STATS) + ' placeholder_values,'
                    + '+'.join(f'sum((suspect_mask&{b}>0)::INT)' for _, _, b in STATS) + ' suspect_values,'
                    + '+'.join(f'sum((out_of_range_mask&{b}>0)::INT)' for _, _, b in STATS) + ' out_of_range_values FROM fact_measurement GROUP BY 1 ORDER BY 1')
        self.ev.table('EV-F2-02-04', 'F2-02', 'fact_measurement_duplicates', 'SELECT * FROM fact_measurement_duplicates', 'Duplicate (signal, timestamp, statistic) source rows, if any')

    # F2-04 measurement_coverage
    def coverage(self):
        con = self.con
        grids = []
        for m in MONTHS:
            lo, hi = month_bounds(m)
            hi = min(hi, '2026-10-28 00:00:00')
            grids.append(f"""SELECT '{m}' source_month,unnest(generate_series(TIMESTAMP '{lo}' AT TIME ZONE 'Europe/Amsterdam',
                (TIMESTAMP '{hi}' AT TIME ZONE 'Europe/Amsterdam')-INTERVAL 1 MINUTE,INTERVAL 1 MINUTE)) ts_utc""")
        con.execute('CREATE OR REPLACE TABLE minute_grid AS SELECT source_month,ts_utc,CAST((ts_utc-INTERVAL 1 MINUTE) AT TIME ZONE \'Europe/Amsterdam\' AS DATE) local_date FROM (' + ' UNION ALL '.join(grids) + ')')
        con.execute('CREATE OR REPLACE TABLE observed_ts AS SELECT DISTINCT month source_month,ts_utc FROM fact_measurement')
        con.execute('CREATE OR REPLACE TABLE missing_all AS SELECT g.* FROM minute_grid g ANTI JOIN observed_ts o USING(source_month,ts_utc)')
        self.ev.csv('EV-F2-04-01', 'R2-07', 'System-wide missing minutes (absent for every signal) per month with local clock times',
                    "SELECT source_month,count(*) missing_minutes,count(DISTINCT local_date) AS days,string_agg(DISTINCT strftime(ts_utc AT TIME ZONE 'Europe/Amsterdam','%H:%M'),' ' ORDER BY strftime(ts_utc AT TIME ZONE 'Europe/Amsterdam','%H:%M')) local_clock_times_minute_end FROM missing_all GROUP BY 1 ORDER BY 1")
        self.ev.table('EV-F2-04-02', 'F2-04', 'measurement_coverage', """
            WITH sig_month AS(SELECT d.signal_id,d.signal_group,mo.source_month,list_contains(d.months_present,mo.source_month) delivered FROM dim_signal d CROSS JOIN (SELECT DISTINCT source_month FROM minute_grid) mo),
            expected AS(SELECT s.signal_id,g.local_date,count(*) FILTER(WHERE s.delivered) expected_minutes,
                bool_or(NOT s.delivered) any_not_delivered FROM sig_month s JOIN minute_grid g USING(source_month) GROUP BY 1,2),
            sysmiss AS(SELECT s.signal_id,a.local_date,count(*) n FROM sig_month s JOIN missing_all a USING(source_month) WHERE s.delivered GROUP BY 1,2),
            obs AS(SELECT signal_id,local_date,count(*) observed_minutes,count(*) FILTER(WHERE null_mask>0) null_minutes,count(*) FILTER(WHERE placeholder_mask>0) placeholder_minutes,
                count(*) FILTER(WHERE suspect_mask>0) suspect_minutes,count(*) FILTER(WHERE out_of_range_mask>0) out_of_range_minutes FROM fact_measurement GROUP BY 1,2)
            SELECT e.signal_id::SMALLINT signal_id,e.local_date,e.expected_minutes,coalesce(o.observed_minutes,0) observed_minutes,coalesce(sm.n,0) system_wide_missing_minutes,
              e.expected_minutes-coalesce(o.observed_minutes,0)-coalesce(sm.n,0) other_missing_minutes,coalesce(o.null_minutes,0) null_minutes,coalesce(o.placeholder_minutes,0) placeholder_minutes,
              coalesce(o.suspect_minutes,0) suspect_minutes,coalesce(o.out_of_range_minutes,0) out_of_range_minutes,
              CASE WHEN e.expected_minutes=0 THEN 'not delivered: the cleaned October file contains only electrical (stroom) signals; non-electrical signals end on 30 September'
                   WHEN e.any_not_delivered THEN 'partly delivered: the last minute of 30 September (minute end 1 October 00:00) belongs to the undelivered October file'
                   WHEN e.local_date=DATE '2026-05-31' THEN 'delivery starts at minute end 1 June 00:00 local, whose interval starts on 31 May'
                   WHEN e.local_date=DATE '2026-10-27' THEN 'delivery ends at minute end 27 October 23:59 local'
                   WHEN e.local_date=DATE '2026-10-25' THEN 'clock change: 25 hours'
                   ELSE NULL END reason,strftime(e.local_date,'%Y-%m') AS month
            FROM expected e LEFT JOIN obs o USING(signal_id,local_date) LEFT JOIN sysmiss sm USING(signal_id,local_date)""",
                      'F2-04: expected versus observed minutes per signal and local date', partition_by='month')
        self.ev.csv('EV-F2-04-03', 'F2-04', 'Coverage per month and signal group',
                    "SELECT c.month,d.signal_group,sum(expected_minutes) expected_minutes,sum(observed_minutes) observed_minutes,sum(system_wide_missing_minutes) system_wide_missing,sum(other_missing_minutes) other_missing,round(100.0*(1-sum(observed_minutes)/nullif(sum(expected_minutes),0)),4) missing_pct FROM measurement_coverage c JOIN dim_signal d USING(signal_id) GROUP BY ALL ORDER BY ALL")
        self.ev.csv('EV-F2-04-04', 'F2-04', 'Signals with under 95 percent coverage in any delivered month',
                    "WITH m AS(SELECT signal_id,month,sum(expected_minutes) e,sum(observed_minutes) o FROM measurement_coverage WHERE month>='2026-06' GROUP BY 1,2 HAVING sum(expected_minutes)>0) SELECT m.month,m.signal_id,d.display_name_en,d.signal_group,m.e expected_minutes,m.o observed_minutes,round(100.0*m.o/m.e,2) coverage_pct FROM m JOIN dim_signal d USING(signal_id) WHERE m.o<0.95*m.e ORDER BY coverage_pct,m.month,m.signal_id")
        self.ev.csv('EV-F2-04-05', 'R2-06', 'Daily source rows by local date of the source timestamp (minute end), deviating days only',
                    "WITH d AS(SELECT CAST(ts_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE) source_local_date,4*count(*) FILTER(WHERE present_mask=15)+count(*) FILTER(WHERE present_mask<>15) approx_rows,"
                    + '+'.join(f'sum((present_mask&{b}>0)::INT)' for _, _, b in STATS) + " source_rows FROM fact_measurement GROUP BY 1) SELECT source_local_date,source_rows,CASE WHEN source_local_date=DATE '2026-10-25' THEN 1734000 WHEN source_local_date>=DATE '2026-10-01' THEN 1664640 WHEN source_local_date>=DATE '2026-09-01' THEN 3888000 ELSE 3866400 END expected_rows FROM d ORDER BY 1")

    # F2-05 and F2-06 summaries
    def aggregates(self):
        valid = {c: f'(present_mask&{b}>0 AND null_mask&{b}=0 AND placeholder_mask&{b}=0)' for _, c, b in STATS}
        body = f"""count(*) n_observed,count(*) FILTER(WHERE {valid['v_avg']}) n_valid,count(*) FILTER(WHERE null_mask>0) n_null,
            count(*) FILTER(WHERE placeholder_mask>0) n_placeholder,count(*) FILTER(WHERE suspect_mask>0) n_suspect,count(*) FILTER(WHERE out_of_range_mask>0) n_out_of_range,
            min(v_min) FILTER(WHERE {valid['v_min']}) "min",max(v_max) FILTER(WHERE {valid['v_max']}) "max",avg(v_avg) FILTER(WHERE {valid['v_avg']}) mean,
            arg_max(v_value,ts_utc) FILTER(WHERE {valid['v_value']}) "last",stddev_samp(v_avg) FILTER(WHERE {valid['v_avg']}) std_avg"""
        self.ev.table('EV-F2-05-01', 'F2-05', 'agg_signal_hourly', f"""SELECT signal_id,date_trunc('hour',interval_start_utc) hour_start_utc,
            date_trunc('hour',interval_start_utc) AT TIME ZONE 'Europe/Amsterdam' hour_start_local,min(local_date) local_date,{body},strftime(min(local_date),'%Y-%m') AS month
            FROM fact_measurement GROUP BY 1,2 ORDER BY 1,2""", 'F2-05: hourly summary per signal (UTC hour of the interval start)', partition_by='month')
        self.ev.table('EV-F2-06-01', 'F2-06', 'agg_signal_daily', f"""SELECT signal_id,local_date,{body} FROM fact_measurement GROUP BY 1,2 ORDER BY 1,2""",
                      'F2-06: daily summary per signal and local date, from minute data')

    # F2-07 window function and pre-cut windows
    def windows(self):
        con = self.con
        from windows import MACRO_SQL, install_macros
        install_macros(con)
        (Path(__file__).resolve().parents[1] / 'sql' / 'F2-07_window_macro.sql').write_text(MACRO_SQL, encoding='utf-8')
        con.execute("""CREATE OR REPLACE TABLE win_def AS
          WITH ranked AS(SELECT l.incident_id,l.object_key,max(l.rank_score)+CASE WHEN bool_or(l.relation='start_match') AND bool_or(l.relation='end_match') THEN 200 ELSE 0 END score
                         FROM link_incident_driver l GROUP BY 1,2),
               top3 AS(SELECT r.*,row_number() OVER(PARTITION BY incident_id ORDER BY score DESC,d.in_rules DESC,r.object_key) driver_rank FROM ranked r LEFT JOIN dim_object d USING(object_key)),
               tests AS(SELECT t.run_id,t.object_key,t.start_utc,coalesce(t.outcome_utc,t.start_utc+INTERVAL 10 MINUTE) end_anchor,d.tube FROM fact_test_run t JOIN dim_object d USING(object_key)
                        WHERE t.system_code='JLA' AND t.in_default_scope AND t.is_primary_for_analysis AND t.stream='logbook' AND strftime(t.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m')='2026-10'),
               inc AS(SELECT * FROM fact_incident WHERE is_default AND "window"='operational' AND duration_h*3600>=60)
          SELECT 'test_run:'||run_id window_id,'test_run' window_type,run_id anchor_id,start_utc-INTERVAL 10 MINUTE start_utc,end_anchor+INTERVAL 10 MINUTE end_utc,[object_key]||coalesce((SELECT list(v.object_key) FROM dim_object v WHERE v.object_class='ventilation_system' AND v.tube=tests.tube),[]) object_keys FROM tests
          UNION ALL SELECT 'incident:'||i.incident_id||CASE WHEN i.duration_h>24 THEN ':start' ELSE '' END,'incident',i.incident_id,i.start_utc-INTERVAL 60 MINUTE,
              CASE WHEN i.duration_h>24 THEN i.start_utc+INTERVAL 60 MINUTE ELSE i.end_utc+INTERVAL 60 MINUTE END,(SELECT list(object_key ORDER BY driver_rank) FROM top3 WHERE top3.incident_id=i.incident_id AND driver_rank<=3) FROM inc i
          UNION ALL SELECT 'incident:'||i.incident_id||':end','incident',i.incident_id,i.end_utc-INTERVAL 60 MINUTE,i.end_utc+INTERVAL 60 MINUTE,(SELECT list(object_key ORDER BY driver_rank) FROM top3 WHERE top3.incident_id=i.incident_id AND driver_rank<=3) FROM inc i WHERE i.duration_h>24
          UNION ALL SELECT 'outage_15jul','outage_15jul','2026-07-15 mains power loss',TIMESTAMPTZ '2026-07-15 17:00:00+00',TIMESTAMPTZ '2026-07-16 14:00:00+00',
              (SELECT list(DISTINCT object_key) FROM dim_signal WHERE system_code LIKE 'E%' OR system_code IN ('EUE','SGA','JLA'))""")
        # Fan runs: P-04 found running states, so draw 20 runs (seed 42): 2 per tube and month.
        con.execute('SELECT setseed(0.42)')
        con.execute("""INSERT INTO win_def SELECT 'fan_run:'||episode_id,'fan_run',episode_id,start_utc-INTERVAL 10 MINUTE,end_utc+INTERVAL 10 MINUTE,[object_key] FROM (
            SELECT e.*,d.tube,strftime(e.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m') AS month,row_number() OVER(PARTITION BY d.tube,strftime(e.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m') ORDER BY hash(e.episode_id,42)) rn
            FROM fact_episode e JOIN dim_object d USING(object_key) WHERE e.family_group='fan_running' AND e.is_primary_for_analysis AND e.end_utc IS NOT NULL) WHERE rn<=2""")
        self.ev.csv('EV-F2-07-01', 'F2-07', 'Window definitions (anchor, time range, object keys)', 'SELECT window_id,window_type,anchor_id,start_utc,end_utc,array_to_string(object_keys,\';\') object_keys FROM win_def ORDER BY window_type,start_utc')
        con.execute("""CREATE OR REPLACE TABLE win_sig AS SELECT w.window_id,w.window_type,w.anchor_id,w.start_utc,w.end_utc,s.object_key,s.signal_id
            FROM win_def w CROSS JOIN unnest(coalesce(w.object_keys,[])) k(object_key) JOIN dim_signal s ON s.object_key=k.object_key""")
        self.ev.table('EV-F2-07-02', 'F2-07', 'measurement_window', """SELECT w.window_id,w.window_type,w.anchor_id,w.object_key,f.*
            FROM win_sig w JOIN fact_measurement f ON f.signal_id=w.signal_id AND f.ts_utc BETWEEN w.start_utc AND w.end_utc ORDER BY w.window_id,f.signal_id,f.ts_utc""",
                      'F2-07: pre-cut minute windows with flags')
        self.ev.table('EV-F2-07-03', 'F2-07', 'measurement_window_index', """SELECT d.window_id,d.window_type,d.anchor_id,d.start_utc,d.end_utc,
            coalesce(len(d.object_keys),0) objects,(SELECT count(DISTINCT signal_id) FROM win_sig s WHERE s.window_id=d.window_id) signals,
            (SELECT count(*) FROM measurement_window m WHERE m.window_id=d.window_id) "rows" FROM win_def d ORDER BY d.window_type,d.start_utc""",
                      'F2-07: header row per window')

    # F2-08 dim_label
    def labels(self):
        from f2_labels import build_labels
        rows = build_labels(self.con)
        register_arrow(self.con, 'label_rows', rows)
        self.ev.table('EV-F2-08-01', 'F2-08', 'dim_label', 'SELECT * FROM label_rows ORDER BY label_type,raw_value', 'F2-08: plain-English labels for codes')
        self.ev.csv('EV-F2-08-02', 'R2-17', 'Label rows per type and untranslated count',
                    "SELECT label_type,count(*) rows,count(*) FILTER(WHERE label_en LIKE 'Untranslated%') untranslated,max(length(short_label_en)) max_short_length FROM dim_label GROUP BY 1 ORDER BY 1")

    # Views for every F1 and F2 table in foundation_output/bettl.duckdb (bettl_f1.duckdb untouched).
    def views(self):
        import duckdb
        from f2_common import table_scan
        from windows import MACRO_SQL
        path = BASE / 'bettl.duckdb'
        db = duckdb.connect(str(path))
        names = []
        for p in sorted(TABLES.iterdir()):
            name = p.stem if p.suffix == '.parquet' else p.name if p.is_dir() else None
            if not name or '.' in name:
                continue
            db.execute(f'CREATE OR REPLACE VIEW {name} AS SELECT * FROM {table_scan(name)}')
            names.append(name)
        db.execute(MACRO_SQL)
        db.close()
        write_csv(REPORTS / 'f2' / 'EV-F2-VIEWS.csv', [dict(view=n) for n in names])
        self.ev.record('EV-F2-VIEWS', 'F2-07', 'Views created in foundation_output/bettl.duckdb', 'foundation/src/f2_build.py (views)', REPORTS / 'f2' / 'EV-F2-VIEWS.csv', len(names), 0)


def short_name(obj, q_short, u_short, backup):
    """At most 30 characters, for chart axes."""
    s = obj
    for a, b in [('Tube ', 'T'), (' track ', ' '), ('train standstill detection', 'TSD'), ('Technical room ', 'TR'), ('Bicycle shed', 'Bike shed'),
                 ('Emergency exit ', 'Exit '), ('North pump cellar, pump ', 'N pump '), ('South pump cellar, pump ', 'S pump '),
                 ('Fire main, fire pump ', 'Fire pump '), ('Fire main, ', ''), ('linear heat detector', 'LHD'), ('Station building', 'Station'),
                 ('availability indicator', 'avail.'), ('operator alarm timer', 'OA timer'), ('energy monitor', 'E-mon'), ('voltage presence signal', 'V-pres'),
                 ('weather sensor', 'weather'), ('Tunnel-wide', 'Tunnel'), ('Platform ', 'P'), ('UPS (battery backup power)', 'UPS'), ('mains monitor', 'mains mon')]:
        s = s.replace(a, b)
    s = re.sub(r'\s*\(([^)]*)\)', r' \1', s).strip()
    tail = f' {q_short} {u_short}'.replace(' count', '') + ('*' if backup else '')
    if len(s) + len(tail) > 30:
        # Keep whole words of the object part; drop words from the end (no truncation marker).
        words = s.split(' ')
        keep = {0} | {i for i, w in enumerate(words) if any(ch.isdigit() for ch in w)}
        for i in range(1, len(words)):
            if i in keep:
                continue
            trial = ' '.join(w for j, w in enumerate(words) if j in keep or j == i)
            if len(trial) + len(tail) <= 30:
                keep.add(i)
        s = ' '.join(w for j, w in enumerate(words) if j in keep)
        if len(s) + len(tail) > 30:
            s = s[:max(1, 30 - len(tail))].rstrip()
    return (s + tail)[:30].strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--steps', default='schema,signals,placeholders,measurement,coverage,aggregates,windows,labels,views')
    args = parser.parse_args()
    b = F2()
    try:
        for step in args.steps.split(','):
            b.timed(step, getattr(b, step))
    finally:
        b.ev.flush()
        b.con.close()


if __name__ == '__main__':
    main()
