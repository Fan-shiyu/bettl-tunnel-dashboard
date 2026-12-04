"""Independently quantify the PLC-only test-start reference conflict."""
from pathlib import Path
import csv
import duckdb

root=Path(__file__).resolve().parents[2]
con=duckdb.connect()
rows=[]
for stream,name in [('logbook','bedrijfsvoering_plus'),('testhistorie','testhistorie')]:
    source=(root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek'/(name+'.parquet')).as_posix()
    sql=f"""SELECT count(*) FILTER(WHERE richting='komt' AND NOT coalesce(tag_dubbel,false)) plc_primary,
count(*) FILTER(WHERE richting='Komt' AND NOT coalesce(tag_dubbel,false)) system_primary,
count(*) FILTER(WHERE richting='komt' AND coalesce(tag_dubbel,false)) plc_backup,
count(*) FILTER(WHERE richting='Komt' AND coalesce(tag_dubbel,false)) system_backup
FROM read_parquet('{source}') WHERE lower(trim(melding))='test actief'"""
    (root/f'foundation/sql/EV-VTESTSTART_{stream}.sql').write_text(sql+';\n',encoding='utf-8')
    counts=con.execute(sql).fetchone()
    rows.append(dict(stream=stream,plc_primary=counts[0],system_primary=counts[1],plc_backup=counts[2],system_backup=counts[3]))
with (root/'foundation_output/verification/independent_test_starts.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['stream','plc_primary','system_primary','plc_backup','system_backup']);writer.writeheader();writer.writerows(rows)
print(rows)
