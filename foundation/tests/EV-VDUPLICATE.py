"""Independently recompute full-scope R2 minus R1 from cleaned source."""
from pathlib import Path
import csv
import duckdb

root=Path(__file__).resolve().parents[2]
source=(root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet').as_posix()
sql=f"""WITH edges AS (SELECT systeem,regexp_replace(tag_code,'\\*$','') tag_code,coalesce(tag_dubbel,false) backup,melding,klasse,lower(richting) edge,tijd_lokaal,file_row_number FROM read_parquet('{source}',file_row_number=true) WHERE lower(richting) IN ('komt','gaat')), previous AS (SELECT *,lag(edge) OVER(PARTITION BY systeem,tag_code,backup,melding,klasse ORDER BY tijd_lokaal,file_row_number) previous_edge FROM edges) SELECT count(*) FILTER(WHERE edge='komt') r2_starts,count(*) FILTER(WHERE edge='komt' AND previous_edge IS DISTINCT FROM 'komt') r1_starts,count(*) FILTER(WHERE edge='komt' AND previous_edge='komt') duplicate_starts FROM previous"""
(root/'foundation/sql/EV-VDUPLICATE.sql').write_text(sql+';\n',encoding='utf-8')
con=duckdb.connect();con.execute("SET memory_limit='4GB'");con.execute('SET threads=4')
rows=[dict(scope='all_binary_source',**dict(zip(['r2_starts','r1_starts','duplicate_starts'],con.execute(sql).fetchone())))]
keyed_sql=sql+' WHERE systeem IS NOT NULL AND tag_code IS NOT NULL'
(root/'foundation/sql/EV-VDUPLICATE_keyed.sql').write_text(keyed_sql+';\n',encoding='utf-8')
rows.append(dict(scope='nonnull_object_key',**dict(zip(['r2_starts','r1_starts','duplicate_starts'],con.execute(keyed_sql).fetchone()))))
with (root/'foundation_output/verification/independent_duplicate_starts.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['scope','r2_starts','r1_starts','duplicate_starts']);writer.writeheader();writer.writerows(rows)
print(rows)
