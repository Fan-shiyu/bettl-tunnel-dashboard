"""Episode sensitivity, backup matching, and structured ticket lag checks."""
from collections import defaultdict,deque
import statistics
import time
from core import OUT,literal

KNOWN=[('2026-06-08','go-live','Official, as reported in supplied ProRail primer'),
 ('2026-07-15','UPS mains loss','Official, as reported in supplied ProRail primer'),
 ('2026-09-09','strike','Official, as reported in supplied ProRail primer'),
 ('2026-08-04','public address outage','Other teams, unconfirmed'),
 ('2026-09-26','public address outage','Other teams, unconfirmed'),
 ('2026-10-02','public address outage','Other teams, unconfirmed'),
 ('2026-09-03','fan 14 tube 1','Other teams, unconfirmed'),
 ('2026-10-01','fan 2 tube 1 test','Other teams, unconfirmed'),
 ('2026-09-23','pump repeated starts','Other teams, unconfirmed'),
 ('2026-09-25','pump repeated starts','Other teams, unconfirmed')]


def known_values():return ','.join('('+','.join(literal(x) for x in r)+')' for r in KNOWN)


def backup_compute(p,tolerances=(10,60,300)):
    query='''SELECT object_key,message_hash,klasse,richting,instant,tag_dubbel,system_code
        FROM logbook WHERE object_key IS NOT NULL AND edge<>0 AND system_code IN
        (SELECT DISTINCT system_code FROM logbook WHERE tag_dubbel)
        ORDER BY object_key,message_hash,klasse,richting,instant,source_file,file_row_number'''
    cursor=p.connection.execute(query)
    summaries=defaultdict(lambda:dict(primary=0,backup=0,matched=0,primary_only=0,backup_only=0,offsets=[]))
    queues={t:{False:deque(),True:deque()} for t in tolerances}
    previous=None;deadline=time.monotonic()+p.timeout
    def flush():
        for t in tolerances:
            for side in [False,True]:
                while queues[t][side]:
                    instant,system=queues[t][side].popleft()
                    summaries[(t,system)]['backup_only' if side else 'primary_only']+=1
    while batch:=cursor.fetchmany(8192):
        if time.monotonic()>deadline:raise TimeoutError('Backup matching exceeded the configured query budget.')
        for obj,msg,cl,direction,instant,side,system in batch:
            key=(obj,msg,cl,direction)
            if key!=previous:flush();previous=key
            for t in tolerances:
                s=summaries[(t,system)];s['backup' if side else 'primary']+=1
                for old_side in [False,True]:
                    queue=queues[t][old_side]
                    while queue and (instant-queue[0][0]).total_seconds()>t:
                        _,old_system=queue.popleft()
                        summaries[(t,old_system)]['backup_only' if old_side else 'primary_only']+=1
                opposite=queues[t][not side]
                if opposite:
                    old,_=opposite.popleft();offset=(instant-old).total_seconds()*(1 if side else -1)
                    s['matched']+=1;s['offsets'].append(offset)
                else:queues[t][side].append((instant,system))
    flush();result=[]
    for (t,system),s in sorted(summaries.items()):
        offsets=s.pop('offsets');ordered=sorted(abs(x) for x in offsets)
        result.append(dict(tolerance_s=t,system_code=system,**s,
            median_offset_s=statistics.median(offsets) if offsets else None,
            p95_absolute_offset_s=ordered[min(len(ordered)-1,int(.95*(len(ordered)-1)))] if ordered else None))
    return result


def run(p):
    p.begin('S2-04.a')
    p.query('s2_04_a_message_families.csv','''WITH stats AS(SELECT message_hash,klasse,
        count(*) FILTER(WHERE edge=1) starts,count(*) FILTER(WHERE edge=-1) ends,
        count(*) FILTER(WHERE edge=1 AND next_edge=-1) adjacent_paired_starts,
        count(*) FILTER(WHERE edge=1 AND previous_edge=1) duplicate_starts,
        median(epoch(next_instant-instant)) FILTER(WHERE edge=1 AND next_edge=-1) median_pair_gap_s
        FROM transitions GROUP BY 1,2),
        combinations AS(SELECT message_hash,melding,klasse,richting,system_code,count(*) rows
            FROM logbook GROUP BY 1,2,3,4,5)
        SELECT c.*,s.starts,s.ends,s.adjacent_paired_starts,s.duplicate_starts,s.median_pair_gap_s,
            CASE WHEN norm(c.klasse)='commando' THEN 'command'
              WHEN norm(c.klasse)='terugmelding' THEN 'feedback'
              WHEN c.system_code='CSA' AND norm(c.klasse) IN ('actief','niet actief') THEN 'train number or traffic state'
              WHEN norm(c.klasse)='info' THEN 'info'
              WHEN s.starts>0 AND s.ends>0 AND s.starts=s.adjacent_paired_starts AND s.duplicate_starts=0 THEN 'strict pair'
              WHEN (s.starts=0 OR s.ends=0) THEN 'pulse or single edge candidate'
              ELSE 'other: imperfect or unclassified state family' END family,
            100.0*s.adjacent_paired_starts/nullif(s.starts,0) adjacent_pair_pct
        FROM combinations c LEFT JOIN stats s ON c.message_hash=s.message_hash AND c.klasse=s.klasse
        ORDER BY c.system_code,c.melding,c.klasse,c.richting''')
    p.finish('Message-family assignments combine documented class categories with observed alternation and pairing statistics; single-edge behavior is a candidate interpretation because observation boundaries can hide the opposite edge.',
        'Supported','medium',manual='Review command, traffic and imperfect state families before using them as physical failure episodes.')

    p.begin('S2-04.b')
    p.query('s2_04_b_unmatched_analysis.csv',f'''WITH bounds AS(SELECT min(instant) first_utc,max(instant) last_utc FROM logbook),
        known AS(SELECT * FROM (VALUES {known_values()}) t(day_text,event,provenance)),
        flagged AS(SELECT *,CASE WHEN edge=1 AND previous_edge=1 THEN 'duplicate start'
            WHEN edge=-1 AND coalesce(previous_edge,-1)=-1 THEN 'orphan end'
            WHEN edge=1 AND next_edge IS NULL THEN 'open end' ELSE NULL END issue FROM transitions),
        enriched AS(SELECT f.*,instant<=first_utc+INTERVAL 24 HOUR OR instant>=last_utc-INTERVAL 24 HOUR near_observation_edge,
            EXISTS(SELECT 1 FROM logbook o WHERE norm(o.klasse)='storing' AND regexp_matches(o.message_original,'(?i)\\sOPC$')
              AND o.instant BETWEEN f.instant-INTERVAL 5 MINUTE AND f.instant+INTERVAL 5 MINUTE) near_opc_5min,
            EXISTS(SELECT 1 FROM known k WHERE f.local_day=CAST(k.day_text AS DATE)) on_known_event_day,
            EXISTS(SELECT 1 FROM known k WHERE f.local_day=CAST(k.day_text AS DATE) AND starts_with(k.provenance,'Official')) on_official_event_day,
            EXISTS(SELECT 1 FROM known k WHERE f.local_day=CAST(k.day_text AS DATE) AND starts_with(k.provenance,'Other teams')) on_unconfirmed_event_day,
            (SELECT any_value(a.family) FROM read_csv({literal((OUT/'s2_04_a_message_families.csv').as_posix())},all_varchar=true) a
              WHERE a.message_hash=f.message_hash AND a.klasse=f.klasse AND a.richting=f.richting
                AND coalesce(a.system_code,'')=coalesce(f.system_code,'')) family,
            abs(date_diff('day',DATE '2026-06-08',f.local_day))<=1 near_go_live_1day,
            abs(date_diff('day',DATE '2026-06-08',f.local_day))<=3 near_go_live_3days,
            least(extract(hour FROM instant AT TIME ZONE 'Europe/Amsterdam')*60+extract(minute FROM instant AT TIME ZONE 'Europe/Amsterdam'),
              1440-extract(hour FROM instant AT TIME ZONE 'Europe/Amsterdam')*60-extract(minute FROM instant AT TIME ZONE 'Europe/Amsterdam')) minutes_to_midnight
            FROM flagged f CROSS JOIN bounds WHERE issue IS NOT NULL)
        SELECT month,system_code,systeem,tag_code,melding,klasse,issue,family,zone,object,count(*) rows,
            count(*) FILTER(WHERE near_observation_edge) near_first_last_24h,
            count(*) FILTER(WHERE minutes_to_midnight<=5) near_midnight_5min,
            count(*) FILTER(WHERE minutes_to_midnight<=15) near_midnight_15min,
            count(*) FILTER(WHERE minutes_to_midnight<=60) near_midnight_60min,
            count(*) FILTER(WHERE near_opc_5min) near_opc_5min,
            count(*) FILTER(WHERE on_known_event_day) on_known_event_day,
            count(*) FILTER(WHERE on_official_event_day) on_official_event_day,
            count(*) FILTER(WHERE on_unconfirmed_event_day) on_unconfirmed_event_day,
            count(*) FILTER(WHERE near_go_live_1day) near_go_live_1day,
            count(*) FILTER(WHERE near_go_live_3days) near_go_live_3days
        FROM enriched GROUP BY 1,2,3,4,5,6,7,8,9,10 ORDER BY month,system_code,tag_code,issue''',
        parameters=dict(boundary_hours=24,midnight_minutes=[5,15,60],opc_minutes=5,go_live_days=[1,3],known_dates_provenance='retained from source primer'))
    p.finish('Unmatched transitions and duplicate starts are counted against observation edges, local midnight, known dates, go-live and nearby OPC messages; temporal proximity is not interpreted as causality.')

    p.begin('S2-04.c')
    p.query('s2_04_c_rule_comparison.csv','''SELECT rule,system_code,count(*) episodes,
        count(*) FILTER(WHERE end_utc IS NULL) right_censored,
        sum(epoch(end_utc-start_utc))/3600 completed_duration_h,
        median(epoch(end_utc-start_utc)) median_completed_duration_s,
        quantile_cont(epoch(end_utc-start_utc),.95) p95_completed_duration_s,
        100.0*count(*) FILTER(WHERE epoch(end_utc-start_utc)<1)/nullif(count(end_utc),0) completed_below_1s_pct,
        count(*) FILTER(WHERE duplicate_closed) duplicate_closed
        FROM episodes GROUP BY 1,2 ORDER BY system_code,rule''',parameters=dict(R1='keep earliest duplicate start',R2='close and restart',R3='replace with latest start',duration_denominator='completed episodes only'))
    p.assumption('A-EPISODE-RULE','No final episode rule is selected; R1 is the prototype default. Source row order breaks equal-instant ties.','S2-04;S2-02','R1 prototype, compare R1/R2/R3',';'.join(p.current_evidence))
    p.finish('Episode counts and completed-duration summaries are compared under all three duplicate-start rules; right-censored episodes are retained but excluded from completed-duration statistics.',
        'Supported','medium',manual='Confirm whether duplicate starts mean repeated logging, a restart or a missing end.')

    p.begin('S2-04.d')
    p.python_result('s2_04_d_backup_matching.csv','episodes','backup_compute',description='Chronological one-to-one matching for every installation family with observed backup rows; tolerances 10/60/300 seconds')
    p.assumption('A-BACKUP','A physical copy is matched one-to-one by logical object, message, class and direction.','S2-04.d','Compare 10,60,300 seconds',';'.join(p.current_evidence))
    p.finish('Backup matching reports matched and unmatched counts plus offsets at 10, 60 and 300 seconds for every observed backup installation family; no final latency tolerance is selected.',
        'Supported','medium',manual='Ask ProRail for expected primary/backup latency and whether any copied messages legitimately differ.')

    p.begin('S2-04.e')
    p.query('s2_04_e_edges.csv','''WITH starts AS(SELECT system_code,count(*) possible_left_censored FROM transition_runs
        WHERE edge=-1 AND run_id=1 GROUP BY 1),ends AS(SELECT system_code,count(*) right_censored FROM episodes
        WHERE rule='R1' AND end_utc IS NULL GROUP BY 1)
        SELECT coalesce(s.system_code,e.system_code) system_code,coalesce(possible_left_censored,0) possible_left_censored,
            coalesce(right_censored,0) right_censored FROM starts s FULL JOIN ends e USING(system_code) ORDER BY 1''')
    p.finish('Initial orphan ends are reported as possible left-censored states, not fabricated completed episodes; starts without an observed end are reported as right-censored states.')

    p.begin('S2-04.f')
    p.query('s2_04_f_rvo_lag.csv',f'''WITH tickets AS(SELECT "Melding" ticket_id,trim("CIC-deelsysteem") system_code,
        (try_cast("Meldingsdatum" AS DATE)+coalesce(try_cast("Meldingstijd" AS TIME),TIME '00:00:00')) AT TIME ZONE 'Europe/Amsterdam' ticket_utc
        FROM {p.rvo}), eligible AS(SELECT * FROM episodes WHERE rule='R1' AND (prioklasse BETWEEN 1 AND 4 OR norm(melding)='niet beschikbaar')),
        nearby AS(SELECT t.*,
          (SELECT max(e.start_utc) FROM eligible e WHERE (e.system_code=t.system_code OR (t.system_code='EK*' AND starts_with(e.system_code,'EK')))
            AND e.start_utc<=t.ticket_utc) preceding_start_utc,
          (SELECT min(e.start_utc) FROM eligible e WHERE (e.system_code=t.system_code OR (t.system_code='EK*' AND starts_with(e.system_code,'EK')))
            AND e.start_utc>=t.ticket_utc) following_start_utc
          FROM tickets t WHERE CAST(ticket_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE) BETWEEN DATE '2026-06-01' AND DATE '2026-10-27')
        SELECT *,epoch(ticket_utc-preceding_start_utc)/60 preceding_lag_minutes,
            epoch(following_start_utc-ticket_utc)/60 following_lag_minutes,
            CASE WHEN lower(system_code)='nvt' THEN 'unmatched nvt' ELSE 'informative timing only' END interpretation
        FROM nearby ORDER BY ticket_utc,ticket_id''')
    p.finish('Structured RVO ticket times are compared with nearest preceding and following eligible R1 starts in the same installation family, including explicit EK* expansion; the lags are informative and are not training labels.',
        'Supported','medium',manual='Confirm ticket timestamp conventions and investigate missing or midnight-only ticket times.')

    p.begin('S2-04.g')
    p.query('s2_04_g_prototype_episodes.parquet','''WITH grouped AS(
        SELECT e.*,unnest(list_filter([CASE WHEN system_code='JPA' THEN 'drainage pumps' END,
            CASE WHEN norm(melding)='niet beschikbaar' THEN 'component unavailability' END,
            CASE WHEN norm(klasse)='storing' THEN 'Storing' END],lambda x: x IS NOT NULL)) group_name
        FROM episodes e WHERE rule='R1')
        SELECT sha256(group_name||'|'||start_source_file||'|'||cast(start_file_row_number AS VARCHAR)) episode_id,
            group_name AS "group",systeem,tag_code,tag_dubbel,start_utc,end_utc,
            epoch(end_utc-start_utc) duration_s,false open_start,end_utc IS NULL open_end,rule,
            start_source_file,start_file_row_number,end_source_file,end_file_row_number
        FROM grouped ORDER BY group_name,start_utc,start_file_row_number''',parameters=dict(default_rule='R1',local_only=True))
    p.query('s2_04_g_summary.csv',f'''SELECT "group",rule,count(*) episodes,count(*) FILTER(WHERE open_end) open_end,
        sum(duration_s)/3600 completed_duration_h,min(duration_s) minimum_s,max(duration_s) maximum_s
        FROM read_parquet({literal((OUT/'s2_04_g_prototype_episodes.parquet').as_posix())}) GROUP BY 1,2 ORDER BY 1''')
    p.finish('The local-only prototype contains R1 episodes for drainage pumps, component unavailability and Storing; overlapping group membership is explicit, and source row numbers identify each observed boundary.',
        'Supported','medium',manual='Inspect source boundary rows for a sample of each prototype group and compare R2/R3 sensitivity before production use.')
