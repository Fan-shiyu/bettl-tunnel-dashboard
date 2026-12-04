"""Incident unions, deterministic links, test runs and daily aggregates."""
import ast,datetime as dt
from pathlib import Path
import pyarrow as pa
from core import ROOT
# Reuse interval-union implementation, never prior result files.
src=(ROOT/'profile_scripts/f00/episodes.py').read_text(encoding='utf-8-sig');tree=ast.parse(src)
for node in tree.body:
 if isinstance(node,ast.FunctionDef) and node.name in ['date','seconds','make_incidents']:
  exec(compile(ast.Module(body=[node],type_ignores=[]),str(ROOT/'profile_scripts/f00/episodes.py'),'exec'))
LEVELS={'IW':1,'expired':2,'OAW':3}
def build(b):
 p=b.p
 levels="CASE WHEN lower(state) LIKE '%direct herstel%' THEN 'IW' WHEN lower(state) LIKE '%herstelperiode verlopen%' THEN 'expired' WHEN lower(state) LIKE '%sluiten tunnelbuis%' THEN 'OAW' ELSE 'none' END"
 p.execute(f"CREATE VIEW indicator_warnings AS SELECT *,{levels} level FROM fact_episode WHERE family_group='indicator_level'")
 b.emit('fact_incident_unknown_end',"SELECT * FROM indicator_warnings WHERE level<>'none' AND end_utc IS NULL",'F1-08')
 episodes=p.execute("SELECT object_key,tag_dubbel,level,start_utc,end_utc FROM indicator_warnings WHERE level<>'none'")
 rows=[dict(model='pairing',tag_dubbel=str(r['tag_dubbel']).lower(),object_key=r['object_key'],level=r['level'],start=r['start_utc'].isoformat(),end=r['end_utc'].isoformat() if r['end_utc'] else '') for r in episodes]
 records=[]
 for gap in [0,10,60,300]:
  for i,r in enumerate(make_incidents(rows,'pairing',gap)):
   records.append(dict(incident_id=f'INC:{gap}:{i}',gap_seconds=gap,is_default=gap==10,start_utc=dt.datetime.fromisoformat(r['start']),end_utc=dt.datetime.fromisoformat(r['end']),duration_h=r['duration_h'],max_level=r['maximum_level'],hours_iw=r['hours_IW'],hours_expired=r['hours_expired'],hours_oaw=r['hours_OAW'],indicators=r['indicators'],expiry_reached=r['expiry_reached'],closure_reached=r['closure_reached'],iw_to_expiry_h=r['iw_to_expiry_h']))
 b.db.register('incident_records',pa.Table.from_pylist(records))
 b.emit('fact_incident',"SELECT *,phase(CAST(start_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE)) window,duration_h*3600<60 flicker,duration_h*3600<300 short FROM incident_records",'F1-08')
 b.emit('link_incident_driver',"""WITH candidates AS(SELECT episode_id candidate_id,object_key,family_group,start_utc,end_utc FROM fact_episode WHERE is_primary_for_analysis AND family_group IN('component_unavailable','storing') UNION ALL SELECT event_id,object_key,'strict_failure_event',ts_utc,NULL::TIMESTAMPTZ FROM fact_event WHERE failure_strict AND is_primary_for_analysis),pairs AS(SELECT i.incident_id,c.*,epoch(c.start_utc-i.start_utc) start_offset,epoch(c.end_utc-i.end_utc) end_offset,c.start_utc<i.start_utc AND coalesce(c.end_utc,i.end_utc)>i.start_utc interval_overlaps FROM fact_incident i JOIN candidates c ON i.is_default AND (abs(epoch(c.start_utc-i.start_utc))<=60 OR abs(epoch(c.end_utc-i.end_utc))<=60 OR c.start_utc<i.start_utc AND coalesce(c.end_utc,i.end_utc)>i.start_utc)),relations AS(SELECT *,unnest(list_filter([CASE WHEN abs(start_offset)<=2 THEN 'start_match' WHEN abs(start_offset)<=60 THEN 'start_near' END,CASE WHEN abs(end_offset)<=2 THEN 'end_match' WHEN abs(end_offset)<=60 THEN 'end_near' END,CASE WHEN interval_overlaps THEN 'active_during' END],lambda x:x IS NOT NULL)) relation FROM pairs)
 SELECT r.incident_id,r.candidate_id,r.object_key,d.object_class,d.system_code,r.family_group,r.relation,CASE WHEN relation IN('end_match','end_near') THEN end_offset ELSE start_offset END offset_s,d.in_rules,CASE relation WHEN 'start_match' THEN 100 WHEN 'end_match' THEN 90 WHEN 'start_near' THEN 50 WHEN 'end_near' THEN 40 ELSE 10 END rank_score FROM relations r LEFT JOIN dim_object d USING(object_key)""",'F1-09')
 text=(ROOT/'profile_scripts/f00/equipment.py').read_text(encoding='utf-8-sig');tree=ast.parse(text)
 query=next(n.args[1].value for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='query' and n.args and isinstance(n.args[0],ast.Constant) and n.args[0].value=='f00_09_test_runs.csv')
 query=query.replace('instant,melding,edge,source_file','instant,melding,richting,edge,source_file').replace("norm(melding)='test actief' AND edge=1","norm(melding)='test actief' AND richting='komt'")
 p.execute('CREATE VIEW test_variants AS '+query)
 b.emit('fact_test_run',"""WITH t AS(SELECT dataset,object_key,source_file,file_row_number,min(system_code) system_code,min(start_utc) start_utc,max(outcome) FILTER(WHERE cap_hours=2) default_outcome,max(outcome_utc) FILTER(WHERE cap_hours=2) outcome_utc,max(outcome_minutes) FILTER(WHERE cap_hours=2) minutes_to_outcome,
 max(outcome) FILTER(WHERE cap_hours=.5) outcome_cap_0_5h,max(outcome) FILTER(WHERE cap_hours=2) outcome_cap_2h,max(outcome) FILTER(WHERE cap_hours=6) outcome_cap_6h FROM test_variants GROUP BY 1,2,3,4)
 SELECT 'RUN:'||t.dataset||':'||t.file_row_number run_id,t.dataset stream,t.object_key,d.object_class,t.system_code,t.start_utc,CASE lower(default_outcome) WHEN 'test geslaagd' THEN 'passed' WHEN 'test niet geslaagd' THEN 'failed' WHEN 'test onderbroken' THEN 'interrupted' ELSE 'none' END outcome,t.outcome_utc,t.minutes_to_outcome,coalesce(t.outcome_cap_0_5h,'none') outcome_cap_0_5h,coalesce(t.outcome_cap_2h,'none') outcome_cap_2h,coalesce(t.outcome_cap_6h,'none') outcome_cap_6h,phase(CAST(t.start_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE)) window,e.is_primary_for_analysis FROM t LEFT JOIN dim_object d USING(object_key) LEFT JOIN fact_event e ON e.event_id=t.dataset||':'||t.file_row_number""",'F1-10')
 daily(b)
GROUPS=['pump_running','component_unavailable','storing','indicator_level','other_state']
def daily(b,groups=None,test_scope='is_primary_for_analysis'):
 # F1 patch (P-02, P-04): the patch passes fan_running and restricts test runs to the default PLC scope.
 p=b.p
 p.execute("CREATE VIEW event_daily AS SELECT local_date,object_key,count(*) events_total,count(*) FILTER(WHERE failure_strict) failure_strict,count(*) FILTER(WHERE failure_broad) failure_broad FROM fact_event WHERE is_primary_for_analysis GROUP BY 1,2")
 p.execute("CREATE VIEW test_daily AS SELECT CAST(start_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE) local_date,object_key,count(*) test_runs,count(*) FILTER(WHERE outcome='failed') test_failed FROM fact_test_run WHERE "+test_scope+" GROUP BY 1,2")
 p.execute("CREATE VIEW episode_days AS SELECT e.*,c.local_date,greatest(e.start_utc,c.local_date::TIMESTAMP AT TIME ZONE 'Europe/Amsterdam') clipped_start,least(e.end_utc,(c.local_date+1)::TIMESTAMP AT TIME ZONE 'Europe/Amsterdam') clipped_end FROM fact_episode e JOIN dim_calendar c ON c.local_date>=CAST(e.start_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE) AND c.local_date<=CAST(coalesce(e.end_utc,TIMESTAMPTZ '2026-10-27 23:59:59+01') AT TIME ZONE 'Europe/Amsterdam' AS DATE) WHERE e.is_primary_for_analysis")
 groups=groups or GROUPS;fields=[]
 for g in groups:
  fields.extend([f"count(*) FILTER(WHERE family_group='{g}' AND CAST(start_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE)=local_date) {g}_starts",f"sum(CASE WHEN family_group='{g}' AND end_utc IS NOT NULL THEN greatest(0,epoch(clipped_end-clipped_start))/3600 ELSE 0 END) {g}_closed_hours",f"count(*) FILTER(WHERE family_group='{g}' AND (end_utc IS NULL OR end_utc>(local_date+1)::TIMESTAMP AT TIME ZONE 'Europe/Amsterdam')) {g}_open_at_day_end",f"count(*) FILTER(WHERE family_group='{g}' AND flicker AND CAST(start_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE)=local_date) {g}_flicker_count"])
 p.execute('CREATE VIEW episode_daily AS SELECT local_date,object_key,'+','.join(fields)+' FROM episode_days GROUP BY 1,2')
 names=[f'{g}_{m}' for g in groups for m in ['starts','closed_hours','open_at_day_end','flicker_count']]
 b.emit('agg_daily_object',"WITH keys AS(SELECT local_date,object_key FROM event_daily UNION SELECT local_date,object_key FROM test_daily UNION SELECT local_date,object_key FROM episode_daily) SELECT k.local_date,k.object_key,coalesce(e.events_total,0) events_total,coalesce(e.failure_strict,0) failure_strict,coalesce(e.failure_broad,0) failure_broad,coalesce(t.test_runs,0) test_runs,coalesce(t.test_failed,0) test_failed,"+','.join('coalesce(p.'+n+',0) '+n for n in names)+",coalesce(p.component_unavailable_closed_hours,0) component_unavailable_hours FROM keys k LEFT JOIN event_daily e ON k.local_date=e.local_date AND k.object_key IS NOT DISTINCT FROM e.object_key LEFT JOIN test_daily t ON k.local_date=t.local_date AND k.object_key IS NOT DISTINCT FROM t.object_key LEFT JOIN episode_daily p ON k.local_date=p.local_date AND k.object_key IS NOT DISTINCT FROM p.object_key",'F1-11')
 metrics=['events_total','failure_strict','failure_broad','test_runs','test_failed']+names+['component_unavailable_hours']
 b.emit('agg_daily_system','SELECT a.local_date,d.system_code,d.tube,'+','.join('sum(a.'+n+') '+n for n in metrics)+' FROM agg_daily_object a LEFT JOIN dim_object d USING(object_key) GROUP BY 1,2,3','F1-11')
