"""Independent footer counts and Python temporal-driver ranking."""
from pathlib import Path
import sys,collections
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import duckdb,pyarrow.parquet as pq
from core import ROOT,OUT,read_csv,write_csv
base=ROOT/'foundation_output';db=duckdb.connect(str(base/'bettl_f1.duckdb'),read_only=True);db.execute("SET TimeZone='UTC'")
rows=[]
for r in read_csv(OUT/'table_inventory.csv'):
 name=r['table'];files=list((base/'tables'/name).rglob('*.parquet')) if name=='fact_event' else [base/'tables'/(name+'.parquet')]
 actual=db.execute('SELECT count(*) FROM '+name).fetchone()[0];footer=sum(pq.ParquetFile(f).metadata.num_rows for f in files)
 rows.append(dict(table=name,foundation_rows=actual,parquet_footer_rows=footer,match=actual==footer))
write_csv(OUT/'independent_table_footer_checks.csv',rows)
rank={}
for incident,obj,relation,score,offset,inrules in db.execute('SELECT incident_id,object_key,relation,rank_score,offset_s,in_rules FROM link_incident_driver').fetchall():
 k=(incident,obj)
 if k not in rank:rank[k]=dict(max_score=score,relations=set(),in_rules=bool(inrules))
 v=rank[k];v['max_score']=max(v['max_score'],score);v['relations'].add(relation)
tops={}
for (incident,obj),r in rank.items():
 score=r['max_score']+(200 if {'start_match','end_match'}<=r['relations'] else 0);candidate=(-score,-int(r['in_rules']),obj)
 if incident not in tops or candidate<tops[incident]:tops[incident]=candidate
out=[]
for r in read_csv(OUT/'reference_drivers.csv'):
 instant=r['start_utc'];incident=db.execute('SELECT incident_id FROM fact_incident WHERE is_default AND start_utc=CAST(? AS TIMESTAMPTZ)',[instant]).fetchone()[0];obj=tops[incident][2]
 out.append(dict(start_utc=instant,foundation_top=r['object_key'],independent_python_top=obj,match=obj==r['object_key']))
write_csv(OUT/'independent_driver_ranking.csv',out);print('Footer and Python ranking comparisons:',all(r['match'] for r in rows+out));db.close()
