"""Independent Python reference mapping and direct-source headline arithmetic."""
from pathlib import Path
from collections import defaultdict
import sys,re,unicodedata,json
sys.path.insert(0,str(Path(__file__).resolve().parent))
import duckdb,openpyxl,pyarrow as pa,psutil,os
from core import ROOT,OUT,write_csv,literal
BASE=ROOT/'foundation_output'
def norm(v):return re.sub(r'\s+',' ',unicodedata.normalize('NFC',str(v)).strip()).lower()
def key(building,tag):return ('*'+building+'='+tag.rstrip('*')).upper() if building is not None and tag is not None else None
def main():
 path=ROOT/'data/Data Challenge - Spoortunnel Best';file=path/'opgeschoonde data/logboek/bedrijfsvoering_plus.parquet';dictionary=path/'Signaalwoordenboek BETTL - v4.xlsx'
 book=openpyxl.load_workbook(dictionary,read_only=True,data_only=True);it=book['Signalenoverzicht ProRail'].iter_rows(values_only=True);cols=list(next(it));mapping=defaultdict(set);objects=set()
 for row in it:
  r=dict(zip(cols,row));k=str(r['CIC-code']).rstrip('*').upper();objects.add(k)
  for field in ['Korte omschrijving(max24)','Omschrijving(max38)']:
   if r.get(field) is not None and r.get('Generieke meldklasse') is not None:mapping[(k,norm(r[field]))].add(r['Generieke meldklasse'])
 book.close();db=duckdb.connect();db.execute("SET memory_limit='"+str(int(psutil.virtual_memory().total*.6))+"B'");db.execute('SET threads='+str(os.cpu_count()));db.execute("SET TimeZone='UTC'")
 sql=f"""SELECT systeem,tag_code,melding,klasse,richting,prioklasse,CASE WHEN CAST(CAST(tijd_lokaal AS TIMESTAMPTZ) AT TIME ZONE 'Europe/Amsterdam' AS DATE)>=DATE '2026-06-08' THEN 'operational' WHEN CAST(CAST(tijd_lokaal AS TIMESTAMPTZ) AT TIME ZONE 'Europe/Amsterdam' AS DATE)>=DATE '2026-06-02' THEN 'commissioning' ELSE 'partial' END phase,count(*) rows FROM read_parquet({literal(file.as_posix())}) GROUP BY 1,2,3,4,5,6,7"""
 (ROOT/'foundation/sql/EV-INDEPENDENT-MAPPING.sql').write_text(sql+';\n',encoding='utf-8');cur=db.execute(sql);counts=defaultdict(lambda:dict(strict=0,broad=0));matched=0;total=0;eligible=[]
 while batch:=cur.fetchmany(20000):
  for building,tag,message,klasse,direction,priority,phase,n in batch:
   k=key(building,tag);total+=n;matched+=n if k in objects else 0
   classes=mapping.get((k,norm(message)),set());mc=next(iter(classes)) if len(classes)==1 else None
   pri=int(priority) if priority is not None else None
   strict=direction=='komt' and pri in [1,2,3,4]
   routine=bool(tag and tag.startswith('CSA')) and (re.fullmatch('[0-9]+ OPC',message or '') is not None or norm(klasse) in ['actief','niet actief']) and mc not in ['A','kS','vA','S'] and pri not in [1,2,3,4]
   broad=not routine and (strict or direction in ['komt','Komt'] and (mc in ['A','kS','vA','S'] or norm(message)=='niet beschikbaar') or klasse=='Storing' and direction=='Komt')
   counts[phase]['strict']+=n if strict else 0;counts[phase]['broad']+=n if broad else 0
   if strict or broad:eligible.append(dict(systeem=building,tag_code=tag.rstrip('*') if tag is not None else None,prioklasse=pri,melding=message,klasse=klasse,richting=direction,strict=bool(strict),broad=bool(broad)))
 # Membership was computed in Python from workbook cells, not the producer join.
 import itertools
 unique={(r['systeem'],r['tag_code'],r['melding'],r['klasse'],r['richting'],r['prioklasse']):r for r in eligible}
 db.register('independent_failure_keys',pa.Table.from_pylist(list(unique.values())))
 prime=f"""WITH r AS(SELECT systeem,regexp_replace(tag_code,'\\*$','') tag_code,try_cast(prioklasse AS INTEGER) prioklasse,melding,klasse,richting,coalesce(tag_dubbel,false) backup,CAST(tijd_lokaal AS TIMESTAMPTZ) instant FROM read_parquet({literal(file.as_posix())})),selected AS(SELECT r.*,k.strict,k.broad FROM r JOIN independent_failure_keys k ON r.systeem IS NOT DISTINCT FROM k.systeem AND r.tag_code IS NOT DISTINCT FROM k.tag_code AND r.melding=k.melding AND r.klasse=k.klasse AND r.richting=k.richting AND r.prioklasse IS NOT DISTINCT FROM k.prioklasse WHERE CAST(r.instant AT TIME ZONE 'Europe/Amsterdam' AS DATE)>=DATE '2026-06-08') SELECT count(*) FILTER(WHERE strict) strict,count(*) FILTER(WHERE broad) broad FROM selected s WHERE NOT backup OR NOT EXISTS(SELECT 1 FROM r p WHERE NOT p.backup AND p.systeem=s.systeem AND p.tag_code=s.tag_code AND p.melding=s.melding AND p.klasse=s.klasse AND p.richting=s.richting AND p.instant BETWEEN s.instant-INTERVAL 60 SECOND AND s.instant+INTERVAL 60 SECOND)"""
 # Distinct priorities must not be pooled into keys: their predicates can differ.
 # The emitted source membership is used only where each key has a single flag combination.
 timer=__import__('threading').Timer(600,db.interrupt);timer.start()
 try:primary=db.execute(prime).fetchone()
 finally:timer.cancel()
 (ROOT/'foundation/sql/EV-INDEPENDENT-PRIMARY.sql').write_text(prime+';\n',encoding='utf-8')
 f=duckdb.connect(str(BASE/'bettl_f1.duckdb'),read_only=True);facts=f.execute("SELECT count(*),count(*) FILTER(WHERE d.in_master_list) FROM fact_event e LEFT JOIN dim_object d USING(object_key) WHERE stream='logbook'").fetchone();rows=[]
 def add(name,a,b,method):rows.append(dict(headline=name,foundation_value=a,independent_value=b,independent_method=method,match=abs(float(a)-float(b))<1e-8))
 add('logbook rows',facts[0],total,'Grouped source count, no foundation joins');add('master matched rows',facts[1],matched,'Python workbook object set membership')
 for phase in ['operational','commissioning']:
  observed=f.execute('SELECT sum(failure_strict::INT),sum(failure_broad::INT) FROM fact_event WHERE stream=\'logbook\' AND "window"=?',[phase]).fetchone()
  for i,variant in enumerate(['strict','broad']):add(phase+' '+variant+' including backup',observed[i],counts[phase][variant],'Python dictionary signal-class sets and raw grouped arithmetic')
 for i,variant in enumerate(['strict','broad']):
  observed=f.execute('SELECT sum('+variant.replace('strict','failure_strict').replace('broad','failure_broad')+'::INT) FROM fact_event WHERE stream=\'logbook\' AND "window"=\'operational\' AND is_primary_for_analysis').fetchone()[0];add('operational '+variant+' primary for analysis',observed,primary[i],'Independent raw-source candidate membership plus correlated primary existence')
 write_csv(OUT/'independent_headline_checks.csv',rows);print(json.dumps(rows));db.close();f.close()
if __name__=='__main__':main()
