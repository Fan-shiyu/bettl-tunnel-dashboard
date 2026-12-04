"""Independently pair original-primary physical pump source states in Python."""
from pathlib import Path
import csv
import datetime as dt
import duckdb

root=Path(__file__).resolve().parents[2]
con=duckdb.connect();con.execute("SET TimeZone='Europe/Amsterdam'")
source=(root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet').as_posix()
sql=f"""SELECT upper('*'||systeem||'='||tag_code) object_key,richting,tijd_lokaal,file_row_number FROM read_parquet('{source}',file_row_number=true) WHERE regexp_full_match(tag_code,'JPA[67]00-JP00[123]') AND NOT coalesce(tag_dubbel,false) AND lower(trim(melding))='in' AND klasse='actief' AND richting IN ('komt','gaat') ORDER BY tijd_lokaal,file_row_number"""
(root/'foundation/sql/EV-VPUMPSOURCE.sql').write_text(sql+';\n',encoding='utf-8')
opened={};totals={}
for obj,direction,ts,index in con.execute(sql).fetchall():
    total=totals.setdefault(obj,dict(starts=0,closed_s=0.0,duplicate_starts=0))
    if direction=='komt':
        if obj in opened: total['duplicate_starts']+=1
        else: opened[obj]=ts;total['starts']+=1
    elif obj in opened: total['closed_s']+=(ts-opened.pop(obj)).total_seconds()
rows=[dict(object_key=obj,starts=value['starts'],closed_hours=value['closed_s']/3600,duplicate_starts=value['duplicate_starts']) for obj,value in sorted(totals.items())]
with (root/'foundation_output/verification/independent_pump_original_primary.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['object_key','starts','closed_hours','duplicate_starts']);writer.writeheader();writer.writerows(rows)
print({'pumps':len(rows),'starts':sum(r['starts'] for r in rows),'closed_hours':sum(r['closed_hours'] for r in rows)})
