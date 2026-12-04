"""Collect exported table schemas without reading or emitting row values."""
from pathlib import Path
import csv
import duckdb

root=Path(__file__).resolve().parents[2]
tables=root/'foundation_output/tables'
con=duckdb.connect()
rows=[]
paths={p.stem:p.as_posix() for p in tables.glob('*.parquet')}
if (tables/'fact_event').exists(): paths['fact_event']=(tables/'fact_event/**/*.parquet').as_posix()
for table,path in paths.items():
    for column,type_,*rest in con.execute("DESCRIBE SELECT * FROM read_parquet('"+path+"',hive_partitioning=true)").fetchall():
        rows.append(dict(table=table,column=column,type=type_))
with (root/'foundation_output/verification/exported_table_columns.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['table','column','type']);writer.writeheader();writer.writerows(rows)
print({'tables':len(paths),'columns':len(rows)})
