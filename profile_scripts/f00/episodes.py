"""Indicator pairing, ladder reconstruction and incident sensitivity."""
import datetime as dt
from core import OUT,ROOT,read_csv,literal
from priorities import finish
from event_model import create_episode_views
LEVELS={'IW':1,'expired':2,'OAW':3}
def date(s):return dt.datetime.fromisoformat(s.replace('Z','+00:00')) if s else None
def seconds(a,b):return (date(b)-date(a)).total_seconds() if b else None
def level(message):
    s=message.lower()
    if 'sluiten tunnelbuis' in s:return 'OAW'
    if 'herstelperiode verlopen' in s:return 'expired'
    if 'direct herstel' in s:return 'IW'
    return 'none'
def indicators(p):
    p.begin('FX-06.a')
    p.query('f00_06_indicator_messages.csv',"""SELECT instant,local_day,systeem,object_key,tag_dubbel,melding,klasse,richting,edge,source_file,file_row_number FROM logbook
      WHERE tag_code='BI' OR norm(object) LIKE '%beschik%indicator%' ORDER BY object_key,tag_dubbel,instant,source_file,file_row_number""")
    p.execute(f"CREATE VIEW indicator_source AS SELECT instant,local_day,month,systeem,tag_code,tag_dubbel,zone,object,melding,message_hash,klasse,richting,prioklasse,system_code,object_key,edge,source_file,file_row_number FROM logbook WHERE tag_code='BI' OR norm(object) LIKE '%beschik%indicator%'")
    create_episode_views(p.execute,'indicator_source','indicator_')
    p.query('f00_06_pairing.csv',"""SELECT object_key,tag_dubbel,systeem,melding,start_utc,end_utc,start_source_file,start_file_row_number FROM indicator_episodes WHERE rule='R1' AND (norm(melding) LIKE '%direct herstel%' OR norm(melding) LIKE '%herstelperiode verlopen%' OR norm(melding) LIKE '%sluiten tunnelbuis%') ORDER BY 1,2,5""")
    p.python_result('f00_06_open_episodes.csv','episodes','open_episodes')
    finish(p,'Open indicator intervals and their next observed indicator transitions are listed without assuming an end.')
    p.begin('FX-06.b');p.python_result('f00_06_models.csv','episodes','models')
    p.python_result('f00_06_model_comparison.csv','episodes','model_comparison')
    p.document('f00_06_vocabulary.md','''# Indicator vocabulary and boundary rules

IW: Direct herstel < 36 uur. Expired: Herstelperiode verlopen. OAW: Sluiten tunnelbuis. Other observed messages are retained in f00_06_indicator_messages.csv.
Pairing keeps each level as its own comes/goes stream. Ladder replaces the current level at the next start of a different level, a no-action start, or a matching end. Unrecognised messages do not imply no-action. No-action vocabulary is restricted to explicit geen actie or geen herstel text. A same-level repeated start preserves the initial start. Backup copies remain separate. Equal instants follow source filename and row number. Unknown ends remain unknown.
''','Model definitions and observed vocabulary')
    finish(p,'Pairing and ladder models retain unknown ends and explicit copy identity; the choice remains open.','Supported','Confirm no-action vocabulary and replacement semantics with ProRail.')
    p.begin('FX-06.c');p.python_result('f00_06_known_events.csv','episodes','known_events')
    finish(p,'Known-event checks exclude unknown ends and compare 0, 60 and 300 second minimum durations. Coincidence is not incident validation.','Supported','Review provenance and calendar-day interpretation of known dates.')
def open_episodes(p):
    messages=read_csv(OUT/'f00_06_indicator_messages.csv');out=[]
    for r in read_csv(OUT/'f00_06_pairing.csv'):
        if r['end_utc']:continue
        following=[m for m in messages if m['object_key']==r['object_key'] and m['tag_dubbel']==r['tag_dubbel'] and date(m['instant'])>date(r['start_utc'])]
        nxt=following[0] if following else {}
        out.append(dict(**r,next_instant=nxt.get('instant',''),next_message=nxt.get('melding',''),next_direction=nxt.get('richting','')))
    return out

def models(p):
    out=[]
    for r in read_csv(OUT/'f00_06_pairing.csv'):
        out.append(dict(model='pairing',object_key=r['object_key'],tag_dubbel=r['tag_dubbel'],building=r['systeem'],level=level(r['melding']),start=r['start_utc'],end=r['end_utc']))
    messages=read_csv(OUT/'f00_06_indicator_messages.csv');states={}
    for m in messages:
        k=(m['object_key'],m['tag_dubbel']);current=states.get(k);lev=level(m['melding']);edge=int(m['edge']);msg=m['melding'].lower()
        no_action='geen actie' in msg or 'geen herstel' in msg
        terminate=current and ((edge==1 and lev!='none' and lev!=current['level']) or (edge==1 and no_action) or (edge==-1 and lev==current['level']))
        if terminate:current['end']=m['instant'];out.append(current);states.pop(k,None)
        if edge==1 and lev!='none' and k not in states:
            states[k]=dict(model='ladder',object_key=k[0],tag_dubbel=k[1],building=m['systeem'],level=lev,start=m['instant'],end='')
    out.extend(states.values())
    return out

def model_comparison(p):
    rows=read_csv(OUT/'f00_06_models.csv');out=[]
    from zoneinfo import ZoneInfo
    operational_start=dt.datetime(2026,6,8,tzinfo=ZoneInfo('Europe/Amsterdam'))
    operational_end=dt.datetime(2026,10,28,tzinfo=ZoneInfo('Europe/Amsterdam'))
    for model in ['pairing','ladder']:
        for backup in ['false','true']:
            subset=[r for r in rows if r['model']==model and (backup=='true' or r['tag_dubbel']=='false')]
            out.append(dict(model=model,include_backup=backup,episodes=len(subset),open_ends=sum(not r['end'] for r in subset),closed_hours=sum(seconds(r['start'],r['end']) or 0 for r in subset)/3600))
    return out

def known_events(p):
    days=['2026-06-08','2026-07-15','2026-08-04','2026-09-03','2026-09-09','2026-09-23','2026-09-25','2026-09-26','2026-10-01','2026-10-02']
    # Provenance comes from Stage 2 evidence, not inferred from a date.
    old=list((ROOT/'profile_output/stage2').glob('*known*csv'));provenance={}
    for f in old:
        for r in read_csv(f):
            for value in r.values():
                if value in days:provenance[value]=r.get('provenance',r.get('source','unspecified in available Stage 2 row'))
    from zoneinfo import ZoneInfo
    out=[];rows=read_csv(OUT/'f00_06_models.csv')
    for day in days:
        begin=dt.datetime.fromisoformat(day).replace(tzinfo=ZoneInfo('Europe/Amsterdam'));end=begin+dt.timedelta(days=1)
        for model in ['pairing','ladder']:
            for minimum in [0,60,300]:
                hits=[r for r in rows if r['model']==model and r['tag_dubbel']=='false' and r['end'] and seconds(r['start'],r['end'])>=minimum and date(r['start'])<end and date(r['end'])>begin]
                out.append(dict(day=day,model=model,minimum_seconds=minimum,matching_closed_episodes=len(hits),provenance=provenance.get(day,'Given in F-00; original provenance needs manual verification')))
    return out

def make_incidents(rows,model,gap=0,minimum=0):
    rows=[r for r in rows if r['model']==model and r['tag_dubbel']=='false'];closed=[r for r in rows if r['end'] and seconds(r['start'],r['end'])>=0];out=[]
    # Open intervals are excluded from finite incident reconstruction and separately counted.
    for r in sorted(closed,key=lambda r:date(r['start'])):
        if out and date(r['start'])<=out[-1]['end_dt']+dt.timedelta(seconds=gap):out[-1]['members'].append(r);out[-1]['end_dt']=max(out[-1]['end_dt'],date(r['end']))
        else:out.append(dict(start_dt=date(r['start']),end_dt=date(r['end']),members=[r]))
    result=[]
    for incident in out:
        start,end,members=incident['start_dt'],incident['end_dt'],incident['members'];duration=(end-start).total_seconds()
        if duration<minimum:continue
        points=sorted({date(r[k]) for r in members for k in ['start','end']});hours={k:0 for k in LEVELS}
        for a,b in zip(points,points[1:]):
            active=[r['level'] for r in members if date(r['start'])<=a<date(r['end'])]
            if active:hours[max(active,key=LEVELS.get)]+=(b-a).total_seconds()/3600
        iw=[date(r['start']) for r in members if r['level']=='IW'];expired=[date(r['start']) for r in members if r['level']=='expired'];lag=(min(expired)-min(iw)).total_seconds()/3600 if iw and expired else None
        result.append(dict(model=model,gap_seconds=gap,minimum_seconds=minimum,start=start.isoformat(),end=end.isoformat(),duration_h=duration/3600,maximum_level=max((r['level'] for r in members),key=LEVELS.get),hours_IW=hours['IW'],hours_expired=hours['expired'],hours_OAW=hours['OAW'],indicators=';'.join(sorted({r['object_key'] for r in members})),expiry_reached=bool(expired),closure_reached=hours['OAW']>0,iw_to_expiry_h=lag,unknown_end_policy='excluded; see open episodes'))
    return result

def incident_rows(p):
    rows=read_csv(OUT/'f00_06_models.csv');return sum([make_incidents(rows,m) for m in ['pairing','ladder']],[])
def incident_sensitivity(p):
    rows=read_csv(OUT/'f00_06_models.csv');out=[]
    from zoneinfo import ZoneInfo
    operational_start=dt.datetime(2026,6,8,tzinfo=ZoneInfo('Europe/Amsterdam'))
    operational_end=dt.datetime(2026,10,28,tzinfo=ZoneInfo('Europe/Amsterdam'))
    for model in ['pairing','ladder']:
        for gap in [0,10,60,300]:
            for minimum in [0,60,300]:
                incidents=make_incidents(rows,model,gap,minimum)
                out.append(dict(model=model,gap_seconds=gap,minimum_seconds=minimum,full_period=len(incidents),operational=sum(min(date(r['end']),operational_end)>max(date(r['start']),operational_start) and (min(date(r['end']),operational_end)-max(date(r['start']),operational_start)).total_seconds()>=minimum for r in incidents),unknown_end_episodes_excluded=sum(r['model']==model and not r['end'] and r['tag_dubbel']=='false' for r in rows)))
    return out

def reference_check(p):
    rows=read_csv(OUT/'f00_07_incidents.csv');out=[]
    for model in ['pairing','ladder']:
        for day,hours in [('2026-07-15',18.4),('2026-08-04',7.85),('2026-09-26',92.6),('2026-10-02',480.7)]:
            matched=[r for r in rows if r['model']==model and r['start'][:10]==day]
            out.append(dict(model=model,reference_day=day,given_approx_duration_h=hours,matched_incidents=len(matched),observed_duration_h=';'.join(r['duration_h'] for r in matched),difference_h=';'.join(str(float(r['duration_h'])-hours) for r in matched)))
    return out

def incidents(p):
    for suffix,name,function,text in [('a','incidents','incident_rows','Finite incidents merge overlapping indicator warnings across platform and tubes; unknown ends remain separately reported.'),('b','sensitivity','incident_sensitivity','Incident counts compare four merge gaps and three duration minima for both indicator models.'),('c','reference_check','reference_check','Four supplied reference incidents are checked against reconstructed start dates and approximate durations.')]:
        p.begin('FX-07.'+suffix);p.python_result('f00_07_'+name+'.csv','episodes',function);finish(p,text,'Supported','Review unknown ends and reference differences; incident model remains a proposal.')

def long_setup(p):
    p.execute("CREATE OR REPLACE VIEW long_source AS SELECT instant,local_day,month,systeem,tag_code,tag_dubbel,zone,object,melding,message_hash,klasse,richting,prioklasse,system_code,object_key,edge,source_file,file_row_number FROM logbook WHERE system_code='JPA' OR klasse='Storing' OR norm(melding)='niet beschikbaar' OR tag_code='BI'")
    create_episode_views(lambda sql:p.execute(sql.replace('CREATE VIEW','CREATE OR REPLACE VIEW')),'long_source','long_')
def longs(p):
    long_setup(p)
    p.begin('FX-11.a')
    p.query('f00_11_long_episodes.csv',"""WITH x AS(SELECT object_key,tag_dubbel,melding,system_code,klasse,start_utc,end_utc,message_hash,
      unnest(list_filter([CASE WHEN system_code='JPA' AND norm(object) LIKE 'vloeistofafvoerpomp %' AND norm(melding)='in' AND klasse='actief' THEN 'drainage pumps' END,CASE WHEN norm(melding)='niet beschikbaar' THEN 'component unavailability' END,CASE WHEN klasse='Storing' THEN 'Storing' END,CASE WHEN tag_code='BI' THEN 'indicator' END],lambda item:item IS NOT NULL)) episode_group
      FROM long_episodes WHERE rule='R1' AND (system_code='JPA' OR norm(melding)='niet beschikbaar' OR klasse='Storing' OR tag_code='BI'))
      SELECT object_key,tag_dubbel,melding,episode_group,start_utc,end_utc,epoch(end_utc-start_utc)/86400 duration_days,
      CASE WHEN EXISTS(SELECT 1 FROM logbook l WHERE l.object_key=x.object_key AND l.tag_dubbel=x.tag_dubbel AND l.message_hash=x.message_hash AND l.klasse=x.klasse AND l.edge=1 AND l.instant>x.start_utc AND l.instant<x.end_utc) THEN 'likely missing end' ELSE 'unknown' END classification
      FROM x WHERE end_utc>start_utc+INTERVAL 7 DAY ORDER BY duration_days DESC""")
    finish(p,'Long closed R1 intervals are classified as likely missing ends only when a repeated start occurs inside the interval; otherwise interpretation remains unknown.','Supported','Dictionary and maintenance confirmation needed before calling any long state plausible.')
    p.begin('FX-11.b')
    p.query('f00_11_cap_sensitivity.csv',"""WITH g AS(SELECT start_utc,end_utc,unnest(list_filter([CASE WHEN system_code='JPA' AND norm(object) LIKE 'vloeistofafvoerpomp %' AND norm(melding)='in' AND klasse='actief' THEN 'drainage pumps' END,CASE WHEN norm(melding)='niet beschikbaar' THEN 'component unavailability' END,CASE WHEN klasse='Storing' THEN 'Storing' END,CASE WHEN tag_code='BI' THEN 'indicator' END],lambda x: x IS NOT NULL)) episode_group FROM long_episodes WHERE rule='R1'),caps AS(SELECT unnest([NULL::DOUBLE,168.0,24.0]) cap_hours)
      SELECT episode_group,cap_hours,count(*) episodes,count(*) FILTER(WHERE end_utc IS NULL) unknown_ends,sum(CASE WHEN cap_hours IS NULL THEN epoch(end_utc-start_utc)/3600 WHEN end_utc IS NULL THEN NULL ELSE least(epoch(end_utc-start_utc)/3600,cap_hours) END) closed_total_h FROM g CROSS JOIN caps GROUP BY 1,2 ORDER BY 1,2""")
    finish(p,'Duration-cap sensitivity reports finite hours and unknown-end counts separately; no cap is selected.')
