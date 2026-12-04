"""Test runs, drainage classifications and ventilation diagnostics."""
import datetime as dt
from core import OUT,ROOT,read_csv,literal
from priorities import finish
from episodes import date

def tests(p):
    p.begin('FX-09.a')
    for table in ['logbook','testhistorie']:
        p.query(f'f00_09_sequences_{table}.csv',f'''SELECT system_code,melding,richting,klasse,count(*) rows FROM {table} WHERE norm(message_original) LIKE '%test%' GROUP BY 1,2,3,4 ORDER BY 1,5 DESC''')
    p.query('f00_09_test_sequences.csv',"""WITH t AS(SELECT 'logbook' dataset,system_code,melding,richting,klasse,instant,object_key,source_file,file_row_number FROM logbook WHERE norm(message_original) IN('test actief','test geslaagd','test niet geslaagd','test onderbroken') UNION ALL SELECT 'testhistorie',system_code,melding,richting,klasse,instant,object_key,source_file,file_row_number FROM testhistorie WHERE norm(message_original) IN('test actief','test geslaagd','test niet geslaagd','test onderbroken')),x AS(SELECT dataset,system_code,melding,richting,klasse,lead(melding) OVER(PARTITION BY dataset,object_key ORDER BY instant,source_file,file_row_number) next_message FROM t)
      SELECT dataset,system_code,melding,richting,klasse,next_message,count(*) transitions FROM x GROUP BY 1,2,3,4,5,6 ORDER BY 1,2,7 DESC""")
    finish(p,'Observed test message vocabulary and within-object transition sequences are enumerated in both streams; missing start vocabulary remains visible.')
    p.begin('FX-09.b')
    p.query('f00_09_test_runs.csv',"""WITH t AS(SELECT 'logbook' dataset,system_code,object_key,tag_dubbel,month,instant,melding,edge,source_file,file_row_number FROM logbook WHERE norm(message_original) IN('test actief','test geslaagd','test niet geslaagd','test onderbroken') UNION ALL SELECT 'testhistorie',system_code,object_key,tag_dubbel,month,instant,melding,edge,source_file,file_row_number FROM testhistorie WHERE norm(message_original) IN('test actief','test geslaagd','test niet geslaagd','test onderbroken')),
      starts AS(SELECT dataset,system_code,object_key,tag_dubbel,month,instant start_utc,source_file,file_row_number,lead(instant) OVER w next_start,lead(source_file) OVER w next_start_file,lead(file_row_number) OVER w next_start_row FROM t WHERE norm(melding)='test actief' AND edge=1 WINDOW w AS(PARTITION BY dataset,object_key,tag_dubbel ORDER BY instant,source_file,file_row_number)),caps AS(SELECT unnest([.5,2.0,6.0]) cap_hours)
      SELECT s.dataset,s.system_code,s.object_key,s.tag_dubbel,s.month,s.start_utc,s.next_start,s.source_file,s.file_row_number,c.cap_hours,o.instant outcome_utc,o.melding outcome,epoch(o.instant-s.start_utc)/60 outcome_minutes
      FROM starts s CROSS JOIN caps c LEFT JOIN LATERAL(SELECT instant,melding FROM t WHERE t.dataset=s.dataset AND t.object_key=s.object_key AND t.tag_dubbel=s.tag_dubbel AND t.edge=1 AND norm(t.melding) IN('test geslaagd','test niet geslaagd','test onderbroken') AND (t.instant,t.source_file,t.file_row_number)>(s.start_utc,s.source_file,s.file_row_number) AND t.instant<=s.start_utc+c.cap_hours*INTERVAL 1 HOUR AND (s.next_start IS NULL OR (t.instant,t.source_file,t.file_row_number)<(s.next_start,s.next_start_file,s.next_start_row)) ORDER BY instant,source_file,file_row_number LIMIT 1)o ON true""",parameters=dict(default_cap_hours=2,sensitivity_hours=[.5,6],no_outcome='unknown, never counted as failed'))
    p.query('f00_09_test_summary.csv',f"""SELECT dataset,system_code,object_key,tag_dubbel,month,cap_hours,coalesce(outcome,'unknown') outcome,count(*) runs,median(outcome_minutes) median_outcome_minutes FROM read_csv({literal((OUT/'f00_09_test_runs.csv').as_posix())},header=true) GROUP BY 1,2,3,4,5,6,7 ORDER BY 1,2,3,5,6""")
    finish(p,'Test runs use explicit Test actief starts and the first outcome before the next start or cap; absent outcomes remain unknown.','Supported','Confirm actual test boundaries and whether alternate observed vocabulary should start a run.')
    p.begin('FX-09.c')
    p.query('f00_09_october_fans.csv',f"SELECT dataset,system_code,object_key,tag_dubbel,start_utc,cap_hours,outcome_utc,outcome,outcome_minutes FROM read_csv({literal((OUT/'f00_09_test_runs.csv').as_posix())},header=true) WHERE system_code='JLA' AND month='2026-10' ORDER BY dataset,object_key,start_utc,cap_hours")
    finish(p,'October fan test runs retain per-fan timestamps, caps and explicit failed/interrupted/unknown outcomes.','Supported','Check October failures against test procedure; outcome labels are not physical failure labels.')

def pump_predicate(prefix=''):
    return f"norm({prefix}melding)='in' AND norm({prefix}object) LIKE 'vloeistofafvoerpomp %' AND {prefix}klasse='actief'"

def pumps(p):
    from event_model import create_episode_views
    p.execute("CREATE VIEW pump_source AS SELECT instant,local_day,month,systeem,tag_code,tag_dubbel,zone,object,melding,message_hash,klasse,richting,prioklasse,system_code,object_key,edge,source_file,file_row_number FROM logbook WHERE system_code='JPA'")
    create_episode_views(p.execute,'pump_source','pump_')
    p.begin('FX-10.a')
    p.query('f00_10_jpa_families.csv',f"""WITH messages AS(SELECT object_key,object,zone,systeem,melding,klasse,richting,count(*) rows FROM logbook WHERE system_code='JPA' GROUP BY 1,2,3,4,5,6,7),ep AS(SELECT object_key,melding,klasse,count(*) r1_episodes,median(epoch(end_utc-start_utc)) median_duration_s FROM pump_episodes WHERE rule='R1' AND system_code='JPA' GROUP BY 1,2,3)
      SELECT m.object_key,m.object,m.zone,m.systeem,m.melding,m.klasse,m.richting,m.rows,e.r1_episodes,e.median_duration_s,
      CASE WHEN {pump_predicate('m.')} THEN 'pump running state' WHEN norm(m.object) LIKE '%niveau%' OR norm(m.melding) LIKE '%niveau%' OR norm(m.melding) LIKE '%water%' OR norm(m.melding) LIKE '%sensor%' THEN 'level or sensor state' WHEN m.klasse='Storing' OR norm(m.melding) LIKE '%storing%' OR norm(m.melding)='niet beschikbaar' THEN 'fault' WHEN m.klasse IN('Commando','Terugmelding') THEN 'command or feedback' ELSE 'other' END classification,
      'Literal dictionary-backed message vocabulary; unresolved names remain other' classification_basis
      FROM messages m LEFT JOIN ep e ON m.object_key=e.object_key AND m.melding=e.melding AND m.klasse=e.klasse ORDER BY 1,5,6,7""")
    finish(p,'Drainage message families separate literal running states, level/sensor states, faults and command/feedback; other vocabulary is unresolved.','Supported','Review running-state vocabulary and object descriptions before operational use.')
    p.begin('FX-10.b')
    p.query('f00_10_pump_daily.csv',f"""WITH runs AS(SELECT object_key,object,zone,systeem,tag_dubbel,start_utc,end_utc,
      CAST(start_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE) start_day,
      CAST(coalesce(end_utc,start_utc) AT TIME ZONE 'Europe/Amsterdam' AS DATE) end_day FROM pump_episodes WHERE rule='R1' AND system_code='JPA' AND {pump_predicate()}),
      days AS(SELECT object_key,object,zone,systeem,tag_dubbel,start_utc,end_utc,start_day,CAST(unnest(generate_series(start_day,end_day,INTERVAL 1 DAY)) AS DATE) local_day FROM runs)
      SELECT object_key,object,zone,systeem,tag_dubbel,local_day,count(*) FILTER(WHERE local_day=start_day) starts,
      count(*) FILTER(WHERE end_utc IS NULL AND local_day=start_day) unknown_ends,
      sum(CASE WHEN end_utc IS NOT NULL THEN greatest(0,epoch(least(end_utc,(local_day+1)::TIMESTAMP AT TIME ZONE 'Europe/Amsterdam')-greatest(start_utc,local_day::TIMESTAMP AT TIME ZONE 'Europe/Amsterdam')))/3600 END) closed_run_hours,
      median(epoch(end_utc-start_utc)) FILTER(WHERE local_day=start_day) median_run_seconds,
      regexp_extract(object,'([123])',1) pump_number,CASE zone WHEN 'PK-N' THEN 'north' WHEN 'PK-Z' THEN 'south' ELSE 'unknown' END cellar
      FROM days GROUP BY 1,2,3,4,5,6 ORDER BY 1,6""")
    finish(p,'Six named Vloeistofafvoerpomp objects use PLC In/actief as the running state; PK-N and PK-Z identify north and south cellars and labels identify pumps 1-3.','Supported','Validate pump numbers and north/south cellar mapping against dictionary descriptions.')
    p.begin('FX-10.c')
    p.query('f00_10_sep_check.csv',f"""SELECT object_key,tag_dubbel,date_trunc('hour',instant AT TIME ZONE 'Europe/Amsterdam') local_hour,count(*) FILTER(WHERE edge=1) starts,count(*) FILTER(WHERE edge=1 AND previous_edge=1) consecutive_starts_without_stop
      FROM pump_transitions WHERE system_code='JPA' AND {pump_predicate()} AND local_day IN(DATE '2026-09-23',DATE '2026-09-25') GROUP BY 1,2,3 ORDER BY 1,3""")
    finish(p,'September 23 and 25 checks count actual starts and repeated starts without intervening stops for running-state candidates.')

def ventilation(p):
    p.begin('FX-08.a')
    p.query('f00_08_fan_objects.csv',"""SELECT object_key,location,object_description,typical,plc,string_agg(DISTINCT description,'; ' ORDER BY description) descriptions FROM master WHERE system_code='JLA' AND regexp_extract(object_key,'\\*T\\.([0-9]+)=',1) IN('10','20') GROUP BY 1,2,3,4,5 ORDER BY 1""")
    finish(p,'Each tube has 16 physical Tunnelventilator objects and one Tunnelventilatie system object; the extra JLA object is the collective system.')
    p.begin('FX-08.b')
    p.query('f00_08_fan_states.csv',"""WITH states AS(SELECT object_key,systeem,tag_dubbel,melding,instant,edge,lead(instant) OVER(PARTITION BY object_key,tag_dubbel ORDER BY instant,source_file,file_row_number) next_instant FROM logbook WHERE system_code='JLA' AND norm(message_original)='niet beschikbaar' AND edge<>0),bounds AS(SELECT min(instant) first_utc,max(instant) last_utc FROM logbook),months AS(SELECT local_month AT TIME ZONE 'Europe/Amsterdam' month_start,(local_month+INTERVAL 1 MONTH) AT TIME ZONE 'Europe/Amsterdam' month_end FROM(SELECT unnest(generate_series(TIMESTAMP '2026-06-01',TIMESTAMP '2026-10-01',INTERVAL 1 MONTH)) local_month)),clipped AS(SELECT object_key,systeem,tag_dubbel,melding,edge,month_start,greatest(instant,month_start,first_utc) a,least(coalesce(next_instant,last_utc),month_end,last_utc) b,epoch(least(month_end,last_utc)-greatest(month_start,first_utc)) observed_month_seconds FROM states CROSS JOIN bounds CROSS JOIN months)
      SELECT object_key,systeem,tag_dubbel,melding,month_start,edge,sum(epoch(b-a)) state_seconds,100.0*sum(epoch(b-a))/max(observed_month_seconds) observed_month_pct FROM clipped WHERE b>a GROUP BY 1,2,3,4,5,6 ORDER BY 1,5,6""")
    p.query('f00_08_high_unavailability.csv',f"SELECT object_key,systeem,tag_dubbel,month_start,observed_month_pct FROM read_csv({literal((OUT/'f00_08_fan_states.csv').as_posix())},header=true) WHERE edge=1 AND observed_month_pct>50 ORDER BY object_key,month_start")
    finish(p,'Monthly fan availability shares use explicit observed transitions and report backup copies separately; pre-first-observation time stays unknown.')
    p.begin('FX-08.c')
    p.query('f00_08_fan_boundaries.csv',"""SELECT object_key,tag_dubbel,start_utc,end_utc,epoch(end_utc-start_utc)/86400 duration_days,end_utc IS NULL unknown_end FROM episodes WHERE rule='R1' AND system_code='JLA' AND norm(melding)='niet beschikbaar' AND (end_utc IS NULL OR end_utc>start_utc+INTERVAL 7 DAY) ORDER BY 1,3""")
    finish(p,'Fan unavailability intervals with unknown ends or durations above seven days are explicitly listed.')
    p.begin('FX-08.d')
    p.document('f00_08_diagnosis.md','''# Ventilation reproduction diagnosis

Stage 2 counts all JLA master objects as fans and compares unavailable-fan states with a tube-wide warning proxy. A tube-wide indicator can respond to installations other than ventilation, so agreement is not a validated reproduction of the ventilation rule. Stage 2 availability.py labels Supported whenever evaluable minutes exist, regardless of agreement. This violates F-00's 50% status rule. Corrected status is Inconclusive until the physical-fan roster and dedicated ventilation output are confirmed. No speculative corrected definition is imposed. Monthly state shares and long/open boundaries expose further possible distortion.
''','Definition and status diagnosis based on Stage 2 source and scoped F-00 evidence')
    p.query('f00_08_reproduction_v2.csv',f"""WITH fans AS(SELECT DISTINCT object_key,regexp_extract(object_key,'\\*T\\.([0-9]+)=',1) building FROM master WHERE system_code='JLA' AND object_description LIKE 'Tunnelventilator %'),
      states AS(SELECT object_key,instant,arg_max(edge,file_row_number)=1 unavailable FROM logbook WHERE NOT tag_dubbel AND system_code='JLA' AND norm(message_original)='niet beschikbaar' AND edge<>0 GROUP BY 1,2),
      bounds AS(SELECT date_trunc('minute',min(instant)) first_utc,date_trunc('minute',max(instant)) last_utc FROM logbook),
      clock AS(SELECT unnest(generate_series(first_utc,last_utc,INTERVAL 1 MINUTE)) instant FROM bounds),
      fan_clock AS(SELECT c.instant,f.object_key,f.building FROM clock c CROSS JOIN fans f),
      observed AS(SELECT c.instant,c.building,c.object_key,s.unavailable FROM fan_clock c ASOF LEFT JOIN states s ON c.object_key=s.object_key AND c.instant>=s.instant),
      tube AS(SELECT instant,building,count(*) fans,count(unavailable) known_fans,count(*) FILTER(WHERE unavailable) unavailable_fans FROM observed GROUP BY 1,2),
      predictions AS(SELECT instant,building,fans,known_fans,unavailable_fans>=3 predicted,
        EXISTS(SELECT 1 FROM read_csv({literal((OUT/'f00_06_models.csv').as_posix())},all_varchar=true) e WHERE e.model='pairing' AND e.tag_dubbel='false' AND e.building='T.'||tube.building AND e.end<>'' AND tube.instant>=try_cast(e.start AS TIMESTAMPTZ) AND tube.instant<try_cast(e.end AS TIMESTAMPTZ)) actual FROM tube)
      SELECT building,min(fans) physical_fans,count(*) FILTER(WHERE known_fans=fans) evaluable_minutes,
        100.0*count(*) FILTER(WHERE known_fans=fans AND predicted=actual)/nullif(count(*) FILTER(WHERE known_fans=fans),0) agreement_pct,
        count(*) FILTER(WHERE known_fans=fans AND predicted AND NOT actual) false_positive_minutes,
        count(*) FILTER(WHERE known_fans=fans AND NOT predicted AND actual) false_negative_minutes,
        'Inconclusive: tube-wide output remains a proxy' corrected_status FROM predictions GROUP BY 1 ORDER BY 1""")
    finish(p,'The collective ventilation object is excluded, leaving 16 physical fans per tube; corrected proxy agreement is measured but remains Inconclusive because the output is tube-wide.','Inconclusive','Confirm dedicated ventilation rule output and whether unavailable-state logic matches the intervention rules.')
