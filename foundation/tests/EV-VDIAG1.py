"""Numerical diagnostics for verifier loop 1, without raw message output."""
from pathlib import Path
import csv
import duckdb

root=Path(__file__).resolve().parents[2]
con=duckdb.connect()
for name in ('fact_episode','fact_test_run','dim_priority_regime'):
    path=(root/f'foundation_output/tables/{name}.parquet').as_posix()
    con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path}')")
source=(root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet').as_posix()
con.execute(f"CREATE VIEW source AS SELECT *,file_row_number source_row FROM read_parquet('{source}',file_row_number=true)")
queries={
'indicator_levels':"SELECT CASE WHEN state='Geen actie' THEN 'normal' WHEN lower(state) LIKE '%direct herstel%' THEN 'iw' WHEN lower(state) LIKE '%herstelperiode verlopen%' THEN 'expired' WHEN lower(state) LIKE '%sluiten tunnelbuis%' THEN 'oaw' ELSE 'outside_defined_levels' END category,count(*),count(*) FILTER(WHERE end_status='unknown_end') FROM fact_episode WHERE family_group='indicator_level' GROUP BY 1 ORDER BY 1",
'pump_classes':"SELECT e.object_key,s.klasse='actief' AS active_class,count(*) FROM fact_episode e JOIN source s ON e.start_event_id='logbook:'||s.source_row WHERE e.family_group='pump_running' AND e.is_primary_for_analysis GROUP BY 1,2 ORDER BY 1,2",
'october_runs':"SELECT system_code,count(*),count(*) FILTER(WHERE outcome='passed'),count(*) FILTER(WHERE outcome='failed'),count(*) FILTER(WHERE outcome='none') FROM fact_test_run WHERE is_primary_for_analysis AND cast(start_utc AS DATE)>=DATE '2026-10-01' GROUP BY 1 ORDER BY 1",
'null_regime':"SELECT count(*) FILTER(WHERE system_code IS NULL),count(*) FILTER(WHERE system_code=''),count(DISTINCT system_code),count(*) FROM dim_priority_regime",
}
rows=[]
for name,sql in queries.items():
    (root/f'foundation/sql/EV-VDIAG1_{name}.sql').write_text(sql+';\n',encoding='utf-8')
    result=con.execute(sql).fetchall()
    rows.append(dict(diagnostic=name,result=repr(result)))
with (root/'foundation_output/verification/loop1_diagnostics.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['diagnostic','result']);writer.writeheader();writer.writerows(rows)
print(rows)
