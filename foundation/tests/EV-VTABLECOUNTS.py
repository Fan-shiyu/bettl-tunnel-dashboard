"""Compare independent per-file metadata counts with table scan counts."""
from pathlib import Path
import csv
import duckdb

root=Path(__file__).resolve().parents[2]
folder=root/'foundation_output/tables'
con=duckdb.connect();rows=[]
groups={p.stem:[p] for p in folder.glob('*.parquet')}
if (folder/'fact_event').exists(): groups['fact_event']=list((folder/'fact_event').rglob('*.parquet'))
for table,files in sorted(groups.items()):
    footer=sum(con.execute('SELECT num_rows FROM parquet_file_metadata(?)',[p.as_posix()]).fetchone()[0] for p in files)
    paths='['+','.join("'"+p.as_posix().replace("'","''")+"'" for p in files)+']'
    first=con.execute(f'DESCRIBE SELECT * FROM read_parquet({paths})').fetchone()[0]
    sql=f'SELECT sum(CASE WHEN "{first}" IS NULL THEN 1 ELSE length(cast("{first}" AS VARCHAR))*0+1 END) FROM read_parquet({paths})'
    (root/f'foundation/sql/EV-VTABLECOUNTS_{table}.sql').write_text(sql+';\n',encoding='utf-8')
    scan=con.execute(sql).fetchone()[0]
    rows.append(dict(table=table,scan_rows=scan,footer_rows=footer,passed=scan==footer))
with (root/'foundation_output/verification/independent_table_counts.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['table','scan_rows','footer_rows','passed']);writer.writeheader();writer.writerows(rows)
print({'tables':len(rows),'rows':sum(r['scan_rows'] for r in rows),'disagreements':sum(not r['passed'] for r in rows)})
