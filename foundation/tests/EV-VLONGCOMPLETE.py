"""Rebuild the complete scoped long-episode population directly from source."""
from pathlib import Path
from collections import Counter
import csv
import duckdb

root=Path(__file__).resolve().parents[2]
con=duckdb.connect();con.execute("SET memory_limit='4GB'");con.execute('SET threads=4');con.execute("SET TimeZone='UTC'")
source=(root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet').as_posix()
sql=f"""WITH e AS(SELECT upper('*'||systeem||'='||regexp_replace(tag_code,'\\*$','')) object_key,coalesce(tag_dubbel,false) backup,melding,klasse,lower(richting) edge,tijd_lokaal ts,file_row_number source_row,CASE WHEN tag_code='BI' THEN 'indicator_level' ELSE 'component_unavailable' END family_group FROM read_parquet('{source}',file_row_number=true) WHERE systeem IS NOT NULL AND tag_code IS NOT NULL AND lower(richting) IN ('komt','gaat') AND (lower(trim(melding))='niet beschikbaar' OR tag_code='BI' AND (lower(trim(melding))='geen actie' OR lower(melding) LIKE '%direct herstel%' OR lower(melding) LIKE '%herstelperiode verlopen%' OR lower(melding) LIKE '%sluiten tunnelbuis%'))),p AS(SELECT *,lag(edge) OVER(PARTITION BY object_key,backup,melding,klasse ORDER BY ts,source_row) previous_edge FROM e),c AS(SELECT * FROM p WHERE edge IS DISTINCT FROM previous_edge),b AS(SELECT *,lead(ts) OVER w end_utc,lead(source_row) OVER w end_source_row FROM c WINDOW w AS(PARTITION BY object_key,backup,melding,klasse ORDER BY ts,source_row)),longs AS(SELECT *,epoch(end_utc-ts) duration_s FROM b WHERE edge='komt' AND epoch(end_utc-ts)>604800),d AS(SELECT l.*,(SELECT count(*) FROM e q WHERE q.object_key=l.object_key AND q.backup=l.backup AND q.melding=l.melding AND q.klasse IS NOT DISTINCT FROM l.klasse AND q.edge='komt' AND (q.ts,q.source_row)>(l.ts,l.source_row) AND (q.ts,q.source_row)<(l.end_utc,l.end_source_row)) duplicate_starts FROM longs l) SELECT object_key,backup,source_row,end_source_row,ts start_utc,end_utc,duration_s,family_group,duplicate_starts,CASE WHEN lower(trim(melding))='geen actie' THEN 'normal_state' WHEN duplicate_starts>0 THEN 'missing_end_suspect' ELSE 'outage_candidate' END long_class FROM d ORDER BY source_row"""
(root/'foundation/sql/EV-VLONGCOMPLETE.sql').write_text(sql+';\n',encoding='utf-8')
cur=con.execute(sql);columns=[d[0] for d in cur.description];rows=[dict(zip(columns,r)) for r in cur.fetchall()]
with (root/'foundation_output/verification/independent_long_complete.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=columns);writer.writeheader();writer.writerows(rows)
print({'episodes':len(rows),'groups':dict(Counter(r['family_group'] for r in rows)),'classes':dict(Counter(r['long_class'] for r in rows))})
