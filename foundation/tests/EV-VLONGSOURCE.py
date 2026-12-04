"""Verify every scoped long episode against source boundaries and repeats."""
from pathlib import Path
import csv
from collections import Counter
import duckdb

root=Path(__file__).resolve().parents[2]
con=duckdb.connect();con.execute("SET memory_limit='4GB'");con.execute('SET threads=4')
source=(root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet').as_posix()
episodes=(root/'foundation_output/tables/fact_episode.parquet').as_posix()
con.execute(f"CREATE VIEW source AS SELECT *,file_row_number source_row,upper('*'||systeem||'='||regexp_replace(tag_code,'\\*$','')) source_key FROM read_parquet('{source}',file_row_number=true)")
con.execute(f"CREATE VIEW episodes AS SELECT * FROM read_parquet('{episodes}')")
sql="""WITH selected AS (SELECT e.*,s.source_row,s.tijd_lokaal,s.klasse,s.melding,s.richting FROM episodes e JOIN source s ON e.start_event_id='logbook:'||s.source_row WHERE e.duration_s>604800 AND e.family_group IN ('component_unavailable','indicator_level')), verified AS (SELECT e.*,z.independent_end,z.independent_end_row FROM selected e LEFT JOIN LATERAL(SELECT p.tijd_lokaal independent_end,p.source_row independent_end_row FROM source p WHERE p.source_key=e.object_key AND coalesce(p.tag_dubbel,false)=e.tag_dubbel AND p.melding=e.melding AND p.klasse IS NOT DISTINCT FROM e.klasse AND lower(p.richting)='gaat' AND (p.tijd_lokaal,p.source_row)>(e.tijd_lokaal,e.source_row) ORDER BY p.tijd_lokaal,p.source_row LIMIT 1)z ON true), counted AS (SELECT e.*,(SELECT count(*) FROM source p WHERE p.source_key=e.object_key AND coalesce(p.tag_dubbel,false)=e.tag_dubbel AND p.melding=e.melding AND p.klasse IS NOT DISTINCT FROM e.klasse AND lower(p.richting)='komt' AND (p.tijd_lokaal,p.source_row)>(e.tijd_lokaal,e.source_row) AND (p.tijd_lokaal,p.source_row)<(e.independent_end,e.independent_end_row)) independent_duplicates FROM verified e) SELECT episode_id,family_group,start_utc=tijd_lokaal AND lower(richting)='komt' start_matches,end_utc=independent_end end_matches,abs(duration_s-epoch(independent_end-tijd_lokaal))<0.001 duration_matches,duplicate_starts=independent_duplicates duplicates_match,long_class,CASE WHEN lower(state)='geen actie' THEN 'normal_state' WHEN independent_duplicates>0 THEN 'missing_end_suspect' ELSE 'outage_candidate' END independent_long_class FROM counted ORDER BY episode_id"""
(root/'foundation/sql/EV-VLONGSOURCE.sql').write_text(sql+';\n',encoding='utf-8')
columns=['episode_id','family_group','start_matches','end_matches','duration_matches','duplicates_match','long_class','independent_long_class']
rows=[]
for record in con.execute(sql).fetchall():
    row=dict(zip(columns,record));row['passed']=all(row[k] for k in ['start_matches','end_matches','duration_matches','duplicates_match']) and row['long_class']==row['independent_long_class'];rows.append(row)
with (root/'foundation_output/verification/independent_long_episodes.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=columns+['passed']);writer.writeheader();writer.writerows(rows)
print({'episodes':len(rows),'passed':sum(r['passed'] for r in rows),'classes':dict(Counter(r['independent_long_class'] for r in rows))})
