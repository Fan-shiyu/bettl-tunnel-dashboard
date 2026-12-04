"""Verify every retained backup pump start using independent source EXISTS."""
from pathlib import Path
import csv
import duckdb

root=Path(__file__).resolve().parents[2]
con=duckdb.connect()
source=(root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet').as_posix()
episodes=(root/'foundation_output/tables/fact_episode.parquet').as_posix()
con.execute(f"CREATE VIEW s AS SELECT *,file_row_number source_row,upper('*'||systeem||'='||regexp_replace(tag_code,'\\*$','')) source_key FROM read_parquet('{source}',file_row_number=true)")
con.execute(f"CREATE VIEW e AS SELECT * FROM read_parquet('{episodes}')")
sql="""WITH retained AS (SELECT e.object_key,s.* FROM e JOIN s ON e.start_event_id='logbook:'||s.source_row WHERE e.family_group='pump_running' AND e.is_primary_for_analysis AND e.tag_dubbel), verified AS (SELECT r.*,EXISTS(SELECT 1 FROM s p WHERE NOT coalesce(p.tag_dubbel,false) AND p.source_key=r.source_key AND p.melding=r.melding AND p.klasse=r.klasse AND p.richting=r.richting AND p.tijd_lokaal BETWEEN r.tijd_lokaal-INTERVAL 60 SECOND AND r.tijd_lokaal+INTERVAL 60 SECOND) has_primary_within_60s,(SELECT min(p.tijd_lokaal) FROM s p WHERE p.source_key=r.source_key AND coalesce(p.tag_dubbel,false)=coalesce(r.tag_dubbel,false) AND p.melding=r.melding AND p.klasse=r.klasse AND lower(p.richting)='gaat' AND (p.tijd_lokaal,p.source_row)>(r.tijd_lokaal,r.source_row)) independent_end FROM retained r) SELECT object_key,count(*) retained_backup_starts,count(*) FILTER(WHERE has_primary_within_60s) invalid_fallbacks,sum(epoch(independent_end-tijd_lokaal))/3600 closed_hours FROM verified GROUP BY 1 ORDER BY 1"""
(root/'foundation/sql/EV-VPUMPFALLBACK.sql').write_text(sql+';\n',encoding='utf-8')
rows=[dict(zip(['object_key','retained_backup_starts','invalid_fallbacks','closed_hours'],r)) for r in con.execute(sql).fetchall()]
with (root/'foundation_output/verification/independent_pump_fallbacks.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['object_key','retained_backup_starts','invalid_fallbacks','closed_hours']);writer.writeheader();writer.writerows(rows)
print({'retained_backup_starts':sum(r['retained_backup_starts'] for r in rows),'invalid_fallbacks':sum(r['invalid_fallbacks'] for r in rows),'closed_hours':sum(r['closed_hours'] for r in rows)})
