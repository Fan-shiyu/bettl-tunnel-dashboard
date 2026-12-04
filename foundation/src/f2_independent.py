"""Compute every F2 Summary headline twice by independent paths.

Run: python foundation/src/f2_independent.py
Writes foundation_output/reports/f2_independent_checks.csv (headline, foundation value,
independent value, method, match). Independent paths read the source files directly or
use a different formulation; none reuse the producer query that built the table.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from f2_common import DATA, MEASUREMENTS, MONTHS, REPORTS, SQL, STATS, Evidence, connect, literal, posix, register_tables, write_csv

SRC = f"read_parquet('{posix(MEASUREMENTS)}/meetwaarden_*.parquet')"
LOG = DATA / 'opgeschoonde data' / 'logboek'


def main():
    con, _ = connect()
    register_tables(con)
    rows = []

    def q(eid, sql):
        (SQL / f'{eid}.sql').write_text(sql.strip() + ';\n', encoding='utf-8')
        return con.execute(sql).fetchall()

    def add(name, a, b, method, eid):
        rows.append(dict(headline=name, foundation_value=a, independent_value=b, independent_method=method, evidence_id=eid,
                         match=(a == b) if not isinstance(a, float) else abs(a - b) < 1e-6))

    footer = dict(q('EV-F2-IND-01', ' UNION ALL '.join(f"SELECT '{m}',sum(num_rows) FROM parquet_file_metadata('{posix(MEASUREMENTS / f'meetwaarden_{m}.parquet')}')" for m in MONTHS)))
    bits = dict(q('EV-F2-IND-02', 'SELECT month,' + '+'.join(f'sum((present_mask&{b}>0)::BIGINT)' for _, _, b in STATS) + ' FROM fact_measurement GROUP BY 1'))
    for m in MONTHS:
        add(f'source rows {m}', int(footer[m]), int(bits[m]), 'Parquet footer row count versus statistics stored in fact_measurement', 'EV-F2-IND-01;EV-F2-IND-02')
    add('source rows total', int(sum(footer.values())), int(sum(bits.values())), 'Footer total versus stored statistics total', 'EV-F2-IND-01;EV-F2-IND-02')
    fact = q('EV-F2-IND-03', 'SELECT count(*) FROM fact_measurement')[0][0]
    cov = q('EV-F2-IND-04', 'SELECT sum(observed_minutes) FROM measurement_coverage')[0][0]
    distinct = q('EV-F2-IND-05', f'SELECT count(*) FROM (SELECT DISTINCT Naam,tijd_utc FROM {SRC})')[0][0]
    add('fact_measurement rows', int(fact), int(distinct), 'count(*) versus distinct (signal, minute) pairs in the source files', 'EV-F2-IND-03;EV-F2-IND-05')
    add('coverage observed minutes', int(cov), int(distinct), 'Sum of coverage observed_minutes versus distinct source (signal, minute) pairs', 'EV-F2-IND-04;EV-F2-IND-05')
    sig_fact = dict(q('EV-F2-IND-06', 'SELECT month,count(DISTINCT signal_id) FROM fact_measurement GROUP BY 1'))
    sig_src = dict(q('EV-F2-IND-07', ' UNION ALL '.join(f"SELECT '{m}',count(DISTINCT Naam) FROM read_parquet('{posix(MEASUREMENTS / f'meetwaarden_{m}.parquet')}')" for m in MONTHS)))
    for m in MONTHS:
        add(f'signals {m}', int(sig_fact[m]), int(sig_src[m]), 'Distinct signal_id in fact_measurement versus distinct Naam in the source month', 'EV-F2-IND-06;EV-F2-IND-07')
    null_src = q('EV-F2-IND-08', f'SELECT count(*)-count(Meting) FROM {SRC}')[0][0]
    null_bits = q('EV-F2-IND-09', 'SELECT ' + '+'.join(f'sum((null_mask&{b}>0)::BIGINT)' for _, _, b in STATS) + ' FROM fact_measurement')[0][0]
    add('null values', int(null_bits), int(null_src), 'Null bits in fact_measurement versus empty Meting in the source', 'EV-F2-IND-08;EV-F2-IND-09')
    for label, mask in [('placeholder', 'placeholder_mask'), ('unknown', 'suspect_mask')]:
        stored = q(f'EV-F2-IND-10-{label}', 'SELECT ' + '+'.join(f'sum(({mask}&{b}>0)::BIGINT)' for _, _, b in STATS) + ' FROM fact_measurement')[0][0]
        direct = q(f'EV-F2-IND-11-{label}', f"""SELECT count(*) FROM {SRC} x JOIN dim_signal s ON s.signal_name=x.Naam JOIN dim_placeholder p ON p.signal_id=s.signal_id AND p.value=x.Meting WHERE p.label='{label}'""")[0][0]
        add(f'{"suspect" if label == "unknown" else label} values', int(stored), int(direct), f'{mask} bits versus a direct source join on dim_placeholder label {label}', f'EV-F2-IND-10-{label};EV-F2-IND-11-{label}')
    oor_bits = q('EV-F2-IND-12', 'SELECT ' + '+'.join(f'sum((out_of_range_mask&{b}>0)::BIGINT)' for _, _, b in STATS) + ' FROM fact_measurement')[0][0]
    oor_src = q('EV-F2-IND-13', f"""SELECT count(*) FROM {SRC} x JOIN dim_signal s ON s.signal_name=x.Naam
        WHERE x.Meting IS NOT NULL AND (x.Meting<s.plausible_low OR x.Meting>s.plausible_high)
        AND NOT EXISTS(SELECT 1 FROM dim_placeholder p WHERE p.signal_id=s.signal_id AND p.value=x.Meting AND p.label='placeholder')""")[0][0]
    add('out-of-range values', int(oor_bits), int(oor_src), 'Out-of-range bits versus a direct source comparison with dim_signal plausible ranges', 'EV-F2-IND-12;EV-F2-IND-13')
    sw_cov = q('EV-F2-IND-14', "SELECT sum(n) FROM (SELECT local_date,max(system_wide_missing_minutes) n FROM measurement_coverage WHERE local_date BETWEEN DATE '2026-05-31' AND DATE '2026-08-31' GROUP BY 1)")[0][0]
    sw_src = q('EV-F2-IND-15', f"""WITH g AS(SELECT unnest(generate_series(TIMESTAMP '2026-06-01 00:00' AT TIME ZONE 'Europe/Amsterdam',TIMESTAMP '2026-08-31 23:59' AT TIME ZONE 'Europe/Amsterdam',INTERVAL 1 MINUTE)) ts),
        o AS(SELECT DISTINCT CAST(tijd_utc AS TIMESTAMPTZ) ts FROM {SRC}) SELECT count(*) FROM g ANTI JOIN o USING(ts)""")[0][0]
    add('system-wide missing minutes June to August', int(sw_cov), int(sw_src), 'Coverage table (per local date of interval start) versus a minute grid minus distinct source timestamps (minute end)', 'EV-F2-IND-14;EV-F2-IND-15')
    after = q('EV-F2-IND-16', 'SELECT count(*) FROM link_incident_driver')[0][0]
    filtered = q('EV-F2-IND-17', """SELECT count(*) FROM link_incident_driver_v1 l JOIN fact_incident i USING(incident_id) LEFT JOIN fact_episode_v1 e ON e.episode_id=l.candidate_id
        WHERE coalesce(l.object_class,'')<>'availability_indicator' AND (l.relation<>'active_during' OR (e.episode_id IS NOT NULL AND e.start_utc<i.start_utc AND (e.end_utc>i.start_utc OR e.end_utc IS NULL)))""")[0][0]
    add('driver rows after P-01', int(after), int(filtered), 'Rebuilt table versus filtering the F1 v1 table with the P-01 rules', 'EV-F2-IND-16;EV-F2-IND-17')
    before = q('EV-F2-IND-18', 'SELECT count(*) FROM link_incident_driver_v1')[0][0]
    add('driver rows before P-01', int(before), 509492, 'v1 table versus the F1 reference value', 'EV-F2-IND-18')
    extra = dict(q('EV-F2-IND-19', "SELECT stream,count(*) FROM fact_test_run WHERE run_format='system' GROUP BY 1"))
    for stream, file in [('logbook', 'bedrijfsvoering_plus'), ('testhistorie', 'testhistorie')]:
        n = q(f'EV-F2-IND-20-{stream}', f"SELECT count(*) FROM read_parquet('{posix(LOG / (file + '.parquet'))}') WHERE melding='Test actief' AND richting='Komt'")[0][0]
        add(f'system-format extra test runs ({stream})', int(extra.get(stream, 0)), int(n), 'fact_test_run system rows versus raw system-format Test actief starts (none has a PLC start within 5 seconds)', f'EV-F2-IND-19;EV-F2-IND-20-{stream}')
    fan = q('EV-F2-IND-21', "SELECT count(*) FROM fact_episode WHERE family_group='fan_running'")[0][0]
    keys = [r[0] for r in q('EV-F2-IND-22', "SELECT object_key FROM dim_object WHERE object_class='physical_fan'")]
    events = q('EV-F2-IND-23', f"""SELECT upper('*'||systeem||'='||regexp_replace(tag_code,'\\*$','')) k,coalesce(tag_dubbel,false) b,melding,klasse,richting,CAST(tijd_lokaal AS TIMESTAMPTZ) t,file_row_number
        FROM read_parquet('{posix(LOG / 'bedrijfsvoering_plus.parquet')}',file_row_number=true)
        WHERE melding IN ('Ingeschakeld Rechtsom','Ingeschakeld Linksom') AND klasse='actief' AND lower(richting) IN ('komt','gaat') ORDER BY t,file_row_number""")
    state = defaultdict(lambda: None)
    count = 0
    for k, b, mel, kl, rich, t, n in events:
        if k not in keys:
            continue
        key = (k, b, mel)
        if rich.lower() == 'komt' and state[key] != 'open':
            count += 1
            state[key] = 'open'
        elif rich.lower() == 'gaat':
            state[key] = None
    add('fan_running episodes', int(fan), count, 'fact_episode fan_running versus Python pairing of raw logbook rows (first comes of a run opens an episode)', 'EV-F2-IND-21;EV-F2-IND-23')
    write_csv(REPORTS / 'f2_independent_checks.csv', rows)
    ev = Evidence(con)
    for r in rows:
        for eid in r['evidence_id'].split(';'):
            ev.record(eid, 'INDEPENDENT', f"Independent path for headline: {r['headline']}", f'foundation/sql/{eid}.sql', REPORTS / 'f2_independent_checks.csv', len(rows), 0)
    for r in rows:
        print(('OK ' if r['match'] else 'DIFF ') + f"{r['headline']}: {r['foundation_value']} / {r['independent_value']}")
    con.close()


if __name__ == '__main__':
    main()
