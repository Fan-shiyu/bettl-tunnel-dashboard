"""Build the event foundation from the four approved source files."""
from pathlib import Path
import sys,json,re,datetime as dt,threading
sys.path.insert(0,str(Path(__file__).resolve().parent))
from core import Investigation,ROOT,OUT,literal,write_csv,read_csv,sha
BASE=ROOT/'foundation_output';TABLES=BASE/'tables';SQL=ROOT/'foundation/sql'
class Builder:
 def __init__(self):
  for d in [TABLES,BASE/'verification',OUT,SQL]:d.mkdir(parents=True,exist_ok=True)
  self.coverage=[dict(requirement_id=f'F1-{i:02}',text='Foundation table requirement',outputs='',evidence_ids='',status='Not started',confidence='low',manual_verification='') for i in range(1,12)]+[dict(requirement_id=f'R-{i:02}',text='Reference check',outputs='',evidence_ids='',status='Not started',confidence='low',manual_verification='') for i in range(1,31)]
  texts={r['requirement_id']:r['text'] for r in json.loads((ROOT/'foundation/requirements.json').read_text(encoding='utf-8'))}
  for row in self.coverage:row['text']=texts.get(row['requirement_id'],row['text'])
  write_csv(OUT/'coverage_matrix.csv',self.coverage)
  self.cached=read_csv(OUT/'evidence_register.csv') if (OUT/'evidence_register.csv').exists() else []
  self.p=Investigation();self.db=self.p.connection;self.evidence=[]
 def emit(self,name,sql,req):
  sql=re.sub(r"\bwindow(?=,| FROM|\s*$)",chr(34)+"window"+chr(34),sql)
  eid=f'EV-{req}-{len(self.evidence)+1:03}';query_path=SQL/(eid+'.sql');old_sql=query_path.read_text(encoding='utf-8') if query_path.exists() else '';query_path.write_text(sql+';\n',encoding='utf-8');path=TABLES/(name+'.parquet')
  if name=='fact_event':
   path=TABLES/name;path.mkdir(exist_ok=True)
   cached='--reuse-events' in sys.argv and old_sql==sql+';\n' and any(e['result_file']==str(path.relative_to(ROOT)) for e in self.cached)
   if cached:
    for entry in json.loads((OUT/'source_manifest.json').read_text(encoding='utf-8')):assert sha(ROOT/entry['path'])==entry['sha256'],'Source changed; cache rejected.'
   else:
    for old in path.rglob('*.parquet'):
     assert old.resolve().is_relative_to((ROOT/'foundation_output').resolve())
     old.unlink()
    self.p.execute(f"COPY ({sql}) TO {literal(path.as_posix())} (FORMAT PARQUET,PARTITION_BY(stream,month),OVERWRITE_OR_IGNORE true)")
   scan=f"read_parquet({literal((path/'**/*.parquet').as_posix())},hive_partitioning=true)"
  else:
   temp=path.with_suffix('.building.parquet');self.p.execute(f"COPY ({sql}) TO {literal(temp.as_posix())} (FORMAT PARQUET)");temp.replace(path);scan=f'read_parquet({literal(path.as_posix())})'
  self.p.execute(f'CREATE OR REPLACE VIEW {name} AS SELECT * FROM {scan}')
  n=self.p.execute(f'SELECT count(*) n FROM {name}')[0]['n'];self.evidence.append(dict(evidence_id=eid,requirement_id=req,query_or_script=str((SQL/(eid+'.sql')).relative_to(ROOT)),result_file=str(path.relative_to(ROOT)),rows=n))
  write_csv(OUT/'evidence_register.csv',self.evidence)
  row=next(r for r in self.coverage if r['requirement_id']==req);row.update(status='Supported',confidence='medium',outputs=str(path.relative_to(ROOT)),evidence_ids=eid)
  write_csv(OUT/'coverage_matrix.csv',self.coverage);print(name,n,flush=True)
 def build(self):
  p=self.p
  p.execute("CREATE MACRO phase(d) AS CASE WHEN d<DATE '2026-06-01' THEN 'test_history_only' WHEN d=DATE '2026-06-01' THEN 'pre_commissioning_partial' WHEN d<=DATE '2026-06-07' THEN 'commissioning' ELSE 'operational' END")
  raw=' UNION ALL '.join(f"SELECT '{t}' stream,instant,local_day,month,systeem,tag_code,tag_dubbel,zone,object,melding,message_original,message_hash,klasse,richting,prioklasse,treinnummer,system_code,object_key,edge,source_file,file_row_number FROM {t}" for t in ['logbook','testhistorie'])
  p.execute('CREATE VIEW events_source AS '+raw)
  self.emit('dim_priority_regime',"""WITH d AS(SELECT system_code,local_day,count(*) n,count(*) FILTER(WHERE prioklasse=0) z FROM logbook WHERE richting IN('komt','gaat') AND prioklasse IN(0,12) GROUP BY 1,2),x AS(SELECT *,max(1.0*z/n) OVER(PARTITION BY system_code ORDER BY local_day ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) tail FROM d) SELECT system_code,min(local_day) FILTER(WHERE tail<.05) switch_date_5pct,min(local_day) FILTER(WHERE tail<.01) switch_date_1pct,min(local_day) FILTER(WHERE tail<.1) switch_date_10pct,'Observed PLC priority 0/(0+12) days; 5% default' note FROM x GROUP BY 1""",'F1-05')
  p.execute("CREATE VIEW family_presence AS SELECT message_hash,klasse,count(*) FILTER(WHERE edge=1) starts,count(*) FILTER(WHERE edge=-1) ends FROM events_source GROUP BY 1,2")
  # The EXISTS condition retains backup events only when no equivalent primary exists within 60 seconds.
  self.emit('fact_event',"""WITH classified AS(SELECT e.stream||':'||e.file_row_number event_id,e.stream,e.instant ts_utc,e.local_day local_date,e.month,phase(e.local_day) window,e.object_key,e.tag_dubbel,
    NOT e.tag_dubbel OR (coalesce(epoch(e.instant-max(e.instant) FILTER(WHERE NOT e.tag_dubbel) OVER(PARTITION BY e.stream,e.object_key,e.message_hash,e.klasse,e.richting ORDER BY e.instant,e.file_row_number ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)),1e20)>60 AND coalesce(epoch(min(e.instant) FILTER(WHERE NOT e.tag_dubbel) OVER(PARTITION BY e.stream,e.object_key,e.message_hash,e.klasse,e.richting ORDER BY e.instant,e.file_row_number ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING)-e.instant),1e20)>60) is_primary_for_analysis,
    e.system_code,e.systeem building_part,e.zone,e.melding,e.klasse,e.richting,e.prioklasse,e.treinnummer,coalesce(f.starts,0) family_starts,coalesce(f.ends,0) family_ends,
    CASE WHEN e.richting IN('komt','gaat') THEN 'plc' WHEN e.richting IN('Komt','Gaat') THEN 'system' ELSE 'other' END message_format,
    CASE WHEN m.class_candidates=1 THEN m.generic_class ELSE 'unmapped' END master_class,
    e.system_code='CSA' AND (regexp_full_match(e.message_original,'[0-9]+ OPC') OR norm(e.klasse) IN('actief','niet actief')) AND coalesce(m.generic_class,'') NOT IN('A','kS','vA','S') AND coalesce(e.prioklasse,12) NOT BETWEEN 1 AND 4 is_train_routine,
    norm(e.message_original) LIKE '%test%' is_test_message,e.edge,e.message_hash,e.source_file,e.file_row_number,
    CASE WHEN s.switch_date_5pct IS NULL THEN 'unknown' WHEN e.local_day<s.switch_date_5pct THEN 'before' ELSE 'after' END priority_regime
    FROM events_source e LEFT JOIN mapped_classes m ON e.object_key=m.object_key AND norm(e.message_original)=m.message_key LEFT JOIN dim_priority_regime s ON e.system_code=s.system_code LEFT JOIN family_presence f ON e.message_hash=f.message_hash AND e.klasse IS NOT DISTINCT FROM f.klasse),flags AS(SELECT *,message_format='plc' AND richting='komt' AND prioklasse BETWEEN 1 AND 4 failure_strict_if_included,
    CASE WHEN is_train_routine AND regexp_full_match(melding,'[0-9]+ OPC') THEN 'train_number' WHEN is_train_routine THEN 'train_routine' WHEN norm(klasse)='commando' THEN 'command' WHEN norm(klasse)='terugmelding' THEN 'feedback' WHEN richting='tekst' THEN 'pulse' WHEN edge<>0 THEN 'strict_pair' ELSE 'other' END message_family FROM classified)
    SELECT *,stream='logbook' AND coalesce(failure_strict_if_included,false) failure_strict,
    stream='logbook' AND NOT coalesce(is_train_routine,false) AND coalesce((failure_strict_if_included OR edge=1 AND master_class IN('A','kS','vA','S') OR klasse='Storing' AND richting='Komt' OR edge=1 AND norm(melding)='niet beschikbaar'),false) failure_broad FROM flags""",'F1-06')
  # Building-part assignments come from explicit dictionary rows, not numeric ranges.
  zones=[];book=self.p.books['Bouwdeelcodes'];rows=p.execute(f'SELECT * FROM {book}')
  for row in rows:
   code,location=list(row.values())[:2]
   for part in re.findall(r'T\.\d+',code or ''):
    tube='1' if 'westbuis' in (location or '').lower() or 'buis 1' in (location or '').lower() else '2' if 'oostbuis' in (location or '').lower() or 'buis 2' in (location or '').lower() else 'platform' if 'perron' in (location or '').lower() or part=='T.00' else 'other'
    zones.append(dict(building_part=part,tube=tube,dictionary_location=location))
  import pyarrow as pa
  self.db.register('building_mapping',pa.Table.from_pylist(zones))
  rbook=self.p.rules;cols=[r['column_name'] for r in p.execute(f'DESCRIBE {rbook}')];levelcol=next(c for c in cols if 'Leidt tot' in c)
  p.execute('CREATE VIEW rules_source AS '+f'''SELECT 'RULE-'||row_number() OVER(ORDER BY "CIC-code",{literal(levelcol)}) rule_id,upper(regexp_replace("CIC-code",'\\*$','')) object_key,"CIC-code" raw_cic_code,"{levelcol}" level,"ObjectOmschrijving(max24)" description,"Grenswaarde" threshold_text,false matched_in_dim_object FROM {rbook}''')
  self.emit('dim_object',"""WITH observed AS(SELECT object_key,min(building_part) building_part,min(split_part(object_key,'=',2)) tag_code,min(system_code) system_code,min(zone) zone,bool_or(tag_dubbel) has_backup,min(ts_utc) first_seen_utc,max(ts_utc) last_seen_utc,count(*) FILTER(WHERE stream='logbook' AND is_primary_for_analysis) logbook_rows_primary FROM fact_event WHERE object_key IS NOT NULL GROUP BY 1),m AS(SELECT object_key,min(object_description) description,min(typical) typical,min(kilometre) kilometre,min(plc) plc FROM master GROUP BY 1),keys AS(SELECT object_key FROM observed UNION SELECT object_key FROM m)
    SELECT k.object_key,coalesce(o.building_part,regexp_extract(k.object_key,'^\\*(T\\.[0-9]+)=',1)) building_part,coalesce(b.tube,'other') tube,coalesce(b.dictionary_location,o.zone) zone,coalesce(o.system_code,regexp_extract(k.object_key,'=([A-Za-z]+)',1)) system_code,coalesce(o.tag_code,split_part(k.object_key,'=',2)) tag_code,m.description,m.typical,
    CASE WHEN m.description LIKE 'Tunnelventilator %' THEN 'physical_fan' WHEN m.description='Tunnelventilatie' THEN 'ventilation_system' WHEN m.description LIKE 'Vloeistofafvoerpomp %' THEN 'drainage_pump' WHEN k.object_key LIKE '%=BI' THEN 'availability_indicator' WHEN coalesce(o.system_code,'')='CSA' THEN 'train_detector' WHEN coalesce(o.system_code,'')='PJA' OR lower(m.description) LIKE '%omroep%' THEN 'public_address' ELSE 'other' END object_class,m.kilometre,m.plc,coalesce(o.has_backup,false) has_backup,m.object_key IS NOT NULL in_master_list,EXISTS(SELECT 1 FROM rules_source r WHERE r.object_key=k.object_key) in_rules,o.first_seen_utc,o.last_seen_utc,coalesce(o.logbook_rows_primary,0) logbook_rows_primary
    FROM keys k LEFT JOIN observed o USING(object_key) LEFT JOIN m USING(object_key) LEFT JOIN building_mapping b ON b.building_part=coalesce(o.building_part,regexp_extract(k.object_key,'^\\*(T\\.[0-9]+)=',1))""",'F1-01')
  self.emit('dim_rule',"SELECT r.* EXCLUDE(matched_in_dim_object),d.object_key IS NOT NULL matched_in_dim_object FROM rules_source r LEFT JOIN dim_object d USING(object_key)",'F1-03')
  systems=self.p.systems
  self.emit('dim_system',f'''SELECT d.system_code,min(s.installatietype) name_nl,'Proposed: '||CASE d.system_code WHEN 'BI' THEN 'Availability indicator' WHEN 'CSA' THEN 'Train detection' WHEN 'JLA' THEN 'Tunnel ventilation' WHEN 'JLB' THEN 'Smoke exhaust and pressurisation' WHEN 'JPA' THEN 'Drainage' WHEN 'PJA' THEN 'Public address and evacuation' WHEN 'SGA' THEN 'Fire suppression' WHEN 'SMC' THEN 'Lifts' WHEN 'EUE' THEN 'Battery-backed power' WHEN 'CUA' THEN 'Weather sensors' WHEN 'BUISMODE' THEN 'Tube operating mode' WHEN 'CTA' THEN 'Linear heat detection' WHEN 'EFB' THEN 'Electrical protection' WHEN 'EHA' THEN 'Fire alarms' WHEN 'EKB' THEN '690 volt distribution' WHEN 'EKC' THEN '400 volt distribution and station lighting' WHEN 'EKE' THEN 'Tunnel and service-room lighting' WHEN 'EWC' THEN 'Radio communications' WHEN 'EWD' THEN 'Telephone exchange' WHEN 'EWF' THEN 'Cameras' WHEN 'EWG' THEN 'Control network switches' WHEN 'KETENTEST' THEN 'Control-chain tests' WHEN 'OA' THEN 'Operator alarm timers' WHEN 'PHZ' THEN 'Evacuation route signs' WHEN 'PZA' THEN 'Intercom' WHEN 'SCA' THEN 'Escape doors and access' WHEN 'XZK' THEN 'Energy management' WHEN 'ZAB' THEN 'Tunnel control computers' WHEN 'ZHC' THEN 'Automatic test planning' WHEN 'ZKA' THEN 'Control server cabinet' ELSE 'Unmapped installation' END name_en,count(*) objects,sum(d.logbook_rows_primary) logbook_rows_primary,bool_or(d.in_rules) in_rules FROM dim_object d LEFT JOIN {systems} s ON d.system_code=s.systeemcode GROUP BY 1''','F1-02')
  self.emit('dim_calendar',"""WITH days AS(SELECT CAST(unnest(generate_series(DATE '2025-12-29',DATE '2026-10-27',INTERVAL 1 DAY)) AS DATE) local_date),counts AS(SELECT local_date,count(*) FILTER(WHERE stream='logbook') logbook_rows,count(*) FILTER(WHERE stream='testhistorie') test_history_rows FROM fact_event GROUP BY 1)
    SELECT d.local_date,phase(d.local_date) window,d.local_date=DATE '2026-06-08' is_go_live,d.local_date=DATE '2026-09-09' is_strike,d.local_date=DATE '2026-10-25' is_clock_change,
    CASE WHEN d.local_date=DATE '2026-06-08' THEN 'go-live' WHEN d.local_date=DATE '2026-07-15' THEN 'mains power loss' WHEN d.local_date=DATE '2026-09-09' THEN 'strike' WHEN d.local_date=DATE '2026-10-25' THEN 'clock change' WHEN d.local_date IN(DATE '2026-08-04',DATE '2026-09-03',DATE '2026-09-23',DATE '2026-09-25',DATE '2026-09-26',DATE '2026-10-01',DATE '2026-10-02') THEN 'other-team report' ELSE '' END known_event_label,
    CASE WHEN known_event_label='other-team report' THEN 'unconfirmed other teams' WHEN known_event_label<>'' THEN 'official ProRail' ELSE '' END known_event_provenance,coalesce(c.logbook_rows,0)>0 has_logbook,coalesce(c.test_history_rows,0)>0 has_test_history,coalesce(c.logbook_rows,0) logbook_rows,coalesce(c.test_history_rows,0) test_history_rows FROM days d LEFT JOIN counts c USING(local_date)""",'F1-04')
  self.emit('fact_unmatched_object',"SELECT e.object_key,e.stream,count(*) rows FROM fact_event e LEFT JOIN dim_object d USING(object_key) WHERE d.object_key IS NULL GROUP BY 1,2",'F1-01')
  self.emit('state_sequence_audit',"WITH x AS(SELECT edge,lag(edge) OVER(PARTITION BY object_key,tag_dubbel,message_hash,klasse ORDER BY ts_utc,file_row_number) previous_edge FROM fact_event WHERE stream='logbook' AND edge<>0 AND object_key IS NOT NULL) SELECT count(*) FILTER(WHERE edge=1 AND previous_edge=1) duplicate_starts,count(*) FILTER(WHERE edge=1) r2_starts,count(*) FILTER(WHERE edge=1 AND (previous_edge IS NULL OR previous_edge<>1)) r1_starts,'All logbook state keys including routine traffic, commands and feedback' scope_note FROM x",'F1-07')
  self.episodes()
 def episodes(self):
  p=self.p
  p.execute("CREATE VIEW state_edges AS SELECT *,lag(edge) OVER w previous_edge FROM fact_event WHERE stream='logbook' AND message_family='strict_pair' AND object_key IS NOT NULL WINDOW w AS(PARTITION BY object_key,tag_dubbel,message_hash,klasse ORDER BY ts_utc,file_row_number)")
  p.execute("CREATE VIEW runs AS WITH x AS(SELECT *,sum(CASE WHEN previous_edge IS NULL OR previous_edge<>edge THEN 1 ELSE 0 END) OVER(PARTITION BY object_key,tag_dubbel,message_hash,klasse ORDER BY ts_utc,file_row_number) run_group FROM state_edges) SELECT object_key,tag_dubbel,message_hash,klasse,run_group,first(edge ORDER BY ts_utc,file_row_number) edge,first(ts_utc ORDER BY ts_utc,file_row_number) instant,first(event_id ORDER BY ts_utc,file_row_number) event_id,first(is_primary_for_analysis ORDER BY ts_utc,file_row_number) is_primary_for_analysis,first(melding) state,first(failure_broad ORDER BY ts_utc,file_row_number) broad_start,count(*) n FROM x GROUP BY 1,2,3,4,5")
  self.emit('fact_orphan_end_counts',"SELECT object_key,tag_dubbel,message_hash,klasse,count(*) orphan_ends FROM state_edges WHERE edge=-1 AND (previous_edge IS NULL OR previous_edge=-1) GROUP BY 1,2,3,4",'F1-07')
  self.emit('fact_episode',"""WITH paired AS(SELECT *,lead(instant) OVER w end_utc,lead(event_id) OVER w end_event_id FROM runs WINDOW w AS(PARTITION BY object_key,tag_dubbel,message_hash,klasse ORDER BY run_group)),x AS(SELECT 'EP:'||event_id episode_id,r.object_key,r.tag_dubbel,r.is_primary_for_analysis,r.state,r.broad_start classification_is_alarm,CASE WHEN d.object_class='drainage_pump' AND norm(r.state)='in' AND r.klasse='actief' THEN 'pump_running' WHEN norm(r.state)='niet beschikbaar' THEN 'component_unavailable' WHEN d.object_class='availability_indicator' AND norm(r.state) IN('direct herstel < 36 uur','herstelperiode verlopen','sluiten tunnelbuis','geen actie') THEN 'indicator_level' WHEN r.klasse='Storing' THEN 'storing' ELSE 'other_state' END family_group,r.instant start_utc,r.end_utc,epoch(r.end_utc-r.instant) duration_s,CASE WHEN r.end_utc IS NULL THEN 'unknown_end' ELSE 'closed' END end_status,r.event_id start_event_id,r.end_event_id,r.n-1 duplicate_starts,phase(CAST(r.instant AT TIME ZONE 'Europe/Amsterdam' AS DATE)) window FROM paired r LEFT JOIN dim_object d USING(object_key) WHERE r.edge=1)
    SELECT *,duration_s<60 flicker,duration_s>604800 long,CASE WHEN duration_s<=604800 OR duration_s IS NULL THEN NULL WHEN norm(state)='geen actie' OR family_group='other_state' AND NOT classification_is_alarm THEN 'normal_state' WHEN duplicate_starts>0 THEN 'missing_end_suspect' ELSE 'outage_candidate' END long_class FROM x""",'F1-07')
  self.incidents()
 def incidents(self):
  from incidents import build
  build(self)
 def finish(self):
  import duckdb
  db=duckdb.connect(str(BASE/'bettl_f1.duckdb'))
  for row in self.p.execute('SHOW TABLES'):
   name=row['name'];f=TABLES/(name+'.parquet');folder=TABLES/name
   if f.exists() or folder.exists():
    scan=f"read_parquet({literal((folder/'**/*.parquet').as_posix())},hive_partitioning=true)" if folder.exists() else f'read_parquet({literal(f.as_posix())})'
    db.execute(f'CREATE OR REPLACE VIEW {name} AS SELECT * FROM {scan}')
  db.close()
  from delivery import document
  document(self)
if __name__=='__main__':
 b=Builder()
 try:b.build();b.finish()
 finally:b.p.close()
