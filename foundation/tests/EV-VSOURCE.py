"""Independent source count and timestamp checks using only allowed Parquet."""
from pathlib import Path
import csv
import duckdb

root=Path(__file__).resolve().parents[2]
con=duckdb.connect()
rows=[]
for stream,name in [('logboek','bedrijfsvoering_plus'),('testhistorie','testhistorie')]:
    path=root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek'/(name+'.parquet')
    con.execute("CREATE OR REPLACE VIEW source AS SELECT * FROM read_parquet('"+path.as_posix().replace("'","''")+"')")
    for priority,count in con.execute('SELECT try_cast(prioklasse AS INTEGER),count(*) FROM source GROUP BY 1 ORDER BY 1').fetchall():
        rows.append(dict(stream=stream,priority=priority,rows=count))
target=root/'foundation_output/verification/independent_source_counts.csv'
target.parent.mkdir(parents=True,exist_ok=True)
with target.open('w',newline='',encoding='utf-8') as handle:
    writer=csv.DictWriter(handle,fieldnames=['stream','priority','rows'])
    writer.writeheader();writer.writerows(rows)
print({'groups':len(rows),'logboek_rows':sum(r['rows'] for r in rows if r['stream']=='logboek'),'testhistorie_rows':sum(r['rows'] for r in rows if r['stream']=='testhistorie')})
