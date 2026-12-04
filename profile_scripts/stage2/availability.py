"""Availability escalation reconstruction and explicitly non-causal comparisons."""
from core import OUT,literal
from episodes import known_values


def setup(p):
    p.execute(f'''CREATE VIEW indicator_objects AS SELECT DISTINCT object_key FROM logbook WHERE
        system_code IN(SELECT systeemcode FROM {p.systems} WHERE norm(installatietype) LIKE '%beschikbaar%')
        OR norm(object) LIKE '%beschik%indicator%' ''')
    p.execute('CREATE VIEW indicator_logbook AS SELECT * FROM logbook WHERE object_key IN(SELECT object_key FROM indicator_objects)')
    from event_model import create_episode_views
    create_episode_views(p.execute,'indicator_logbook','indicator_model_')
    level="CASE WHEN norm(melding) LIKE 'sluiten tunnelbuis%' THEN 'OAW closure' WHEN norm(melding) LIKE 'herstelperiode verlopen%' THEN 'expired repair period' WHEN norm(melding) LIKE 'direct herstel%' THEN 'IW repair within 36 hours' WHEN norm(melding) LIKE 'geen actie%' THEN 'no action' ELSE 'other' END"
    p.execute(f'''CREATE VIEW indicator_episodes AS SELECT sha256(object_key||'|'||start_source_file||'|'||cast(start_file_row_number AS VARCHAR)) episode_id,
        *,{level} level FROM indicator_model_episodes WHERE rule='R1' ''')
    p.execute('''CREATE VIEW escalation_episodes AS SELECT * FROM indicator_episodes WHERE level IN
        ('OAW closure','expired repair period','IW repair within 36 hours')''')


def run(p):
    setup(p)
    p.begin('S2-02.a')
    p.query('s2_02_a_indicator_objects.csv','''SELECT system_code,systeem,tag_code,tag_dubbel,zone,object,melding,klasse,richting,
        count(*) rows,min(instant) first_utc,max(instant) last_utc,
        CASE WHEN lower(zone) LIKE '%buis%1%' THEN 'tube 1 candidate'
          WHEN lower(zone) LIKE '%buis%2%' THEN 'tube 2 candidate' ELSE 'perron or tunnel-wide; verify reference' END scope
        FROM logbook WHERE object_key IN(SELECT object_key FROM indicator_objects) GROUP BY 1,2,3,4,5,6,7,8,9 ORDER BY systeem,tag_code,melding,richting''')
    p.query('s2_02_a_escalation_episodes.csv','''SELECT episode_id,level,system_code,systeem,tag_code,tag_dubbel,zone,object,
        start_utc,end_utc,epoch(end_utc-start_utc)/3600 duration_h,false open_start,end_utc IS NULL open_end,
        start_source_file,start_file_row_number,end_source_file,end_file_row_number
        FROM escalation_episodes ORDER BY start_utc,episode_id''',parameters=dict(rule='R1 default',level_matching='normalized message prefix'))
    p.finish('Availability indicators are identified using dictionary installation types and observed vocabulary; escalation intervals use R1 start/end pairing, retaining open boundaries and exact source-row identities.',
        'Supported','medium',manual='Check whether indicator levels are independently paired states or replacements in a single warning ladder; verify platform versus tube scope.')

    p.begin('S2-02.b')
    p.query('s2_02_b_rule_coverage.csv',f'''WITH rules AS(SELECT row_number() OVER() rule_row,"CIC-code" supplied_cic,
        upper(regexp_replace(trim("CIC-code"),'\\*$','')) object_key FROM {p.rules})
        SELECT r.*,EXISTS(SELECT 1 FROM master m WHERE m.object_key=r.object_key) found_in_master,
          count(l.instant)>0 found_in_logbook,count(l.instant) logbook_rows,
          count(l.instant) FILTER(WHERE l.edge=1 AND norm(l.message_original)='niet beschikbaar') unavailable_starts,
          min(l.instant) first_utc,max(l.instant) last_utc,count(l.instant) FILTER(WHERE l.tag_dubbel) backup_rows,
          'Logical key strips backup suffix; physical flag remains available' backup_handling
        FROM rules r LEFT JOIN logbook l USING(object_key) GROUP BY r.rule_row,r.supplied_cic,r.object_key ORDER BY rule_row''')
    p.finish('All intervention-rule rows retain their supplied and normalized keys, observed counts, unavailable starts and physical-backup counts; a matching object alone does not establish that its threshold rule was exercised.')

    p.begin('S2-02.c')
    p.query('s2_02_c_driver_candidates.csv','''WITH windows AS(SELECT unnest([5,15,60]) AS minutes),
        bounds AS(SELECT max(instant) observation_end FROM logbook)
        SELECT e.episode_id,e.level,e.start_utc escalation_start_utc,e.end_utc escalation_end_utc,w.minutes lookback_minutes,
          l.instant candidate_start_utc,l.system_code,l.systeem,l.tag_code,l.tag_dubbel,l.object_key,l.zone,l.object,
          epoch(l.instant-e.start_utc)/60 offset_minutes,
          CASE WHEN l.instant<e.start_utc THEN 'look-back candidate' ELSE 'during-episode candidate' END candidate_timing,
          l.source_file,l.file_row_number
        FROM escalation_episodes e CROSS JOIN windows w CROSS JOIN bounds
        JOIN logbook l ON l.edge=1 AND norm(l.message_original)='niet beschikbaar'
          AND l.instant BETWEEN e.start_utc-w.minutes*INTERVAL 1 MINUTE AND coalesce(e.end_utc,observation_end)
        ORDER BY e.episode_id,w.minutes,l.instant,l.source_file,l.file_row_number''',parameters=dict(lookback_minutes=[5,15,60],candidate_definition='message-level Niet beschikbaar starts; no causal claim'))
    candidates=literal((OUT/'s2_02_c_driver_candidates.csv').as_posix())
    p.query('s2_02_c_driver_sensitivity.csv',f'''WITH windows AS(SELECT unnest([5,15,60]) AS minutes),
        candidates AS(SELECT * FROM read_csv({candidates},all_varchar=true)),
        counts AS(SELECT e.episode_id,w.minutes,count(c.candidate_start_utc) candidate_rows,
          count(DISTINCT c.object_key) candidate_objects FROM escalation_episodes e CROSS JOIN windows w
          LEFT JOIN candidates c ON e.episode_id=c.episode_id AND w.minutes=try_cast(c.lookback_minutes AS INT) GROUP BY 1,2)
        SELECT 'episode_candidate_buckets' metric,minutes lookback_minutes,
          CASE WHEN candidate_objects=0 THEN '0' WHEN candidate_objects=1 THEN '1' ELSE '2 or more' END category,
          count(*) count FROM counts GROUP BY 2,3
        UNION ALL SELECT 'candidate_systems',try_cast(lookback_minutes AS INT),system_code,count(*) FROM candidates GROUP BY 2,3
        ORDER BY 1,2,4 DESC''')
    p.assumption('A-DRIVERS','Unavailable component starts near an escalation are candidates, never established causes. Open episodes end at the observation boundary for candidate enumeration.','S2-02.c','5/15/60-minute look-backs plus observed episode duration',';'.join(p.current_evidence))
    p.finish('Candidate unavailable-state starts are enumerated for 5, 15 and 60-minute look-backs and during each observed escalation; summaries distinguish event rows from distinct logical objects and do not claim causes.',
        'Supported','medium',manual='Review plausible drivers against the intervention rules and ask ProRail which indicator inputs were active.')

    p.begin('S2-02.d')
    p.query('s2_02_d_known_events.csv',f'''WITH known AS(SELECT * FROM(VALUES {known_values()}) t(day_text,event,provenance)),
        bounds AS(SELECT max(instant) observation_end FROM logbook)
        SELECT k.*,e.episode_id,e.level,e.start_utc,e.end_utc,e.systeem,e.tag_code,
          CASE WHEN e.episode_id IS NULL THEN 'no match' ELSE 'match' END overlap
        FROM known k CROSS JOIN bounds LEFT JOIN escalation_episodes e
          ON e.start_utc<(CAST(k.day_text AS DATE)+1)::TIMESTAMP AT TIME ZONE 'Europe/Amsterdam'
          AND coalesce(e.end_utc,observation_end)>=CAST(k.day_text AS DATE)::TIMESTAMP AT TIME ZONE 'Europe/Amsterdam'
        ORDER BY day_text,e.start_utc''')
    p.finish('Known-date checks report only escalation overlap or no overlap and preserve the distinction between ProRail-reported dates in the supplied primer and unconfirmed reports from other teams.')

    p.begin('S2-02.e')
    p.query('s2_02_e_expiry_and_closure.csv','''WITH all_indicator AS MATERIALIZED(SELECT * FROM indicator_episodes),
        bounds AS(SELECT max(instant) observation_end FROM logbook),
        expired AS(SELECT e.*,
          (SELECT max(i.start_utc) FROM all_indicator i WHERE i.object_key=e.object_key AND i.tag_dubbel=e.tag_dubbel
            AND i.level='IW repair within 36 hours' AND i.start_utc<=e.start_utc) preceding_iw_start_utc
          FROM all_indicator e WHERE level='expired repair period')
        SELECT e.episode_id,e.systeem,e.tag_code,e.start_utc,e.end_utc,e.preceding_iw_start_utc,
          epoch(e.start_utc-e.preceding_iw_start_utc)/3600 elapsed_from_iw_h,
          epoch(e.end_utc-e.start_utc)/3600 expired_state_duration_h,36 documented_limit_h,
          EXISTS(SELECT 1 FROM all_indicator c WHERE c.object_key=e.object_key AND c.tag_dubbel=e.tag_dubbel
            AND c.level='OAW closure' AND c.start_utc BETWEEN e.start_utc AND coalesce(e.end_utc,observation_end)) closure_within_expired_state,
          (SELECT count(*) FROM all_indicator c WHERE c.level='OAW closure') all_closure_episodes
        FROM expired e CROSS JOIN bounds ORDER BY e.start_utc''',parameters=dict(same_episode='same logical indicator and backup variant, closure starts within expired-state interval, inclusive end',limit_hours=36))
    p.finish('Expired-state intervals are compared with preceding IW starts and closure starts within the same observed expired-state interval; the 36-hour comparison is arithmetic and does not establish the controller timer-reset logic.',
        'Supported','medium',manual='Check no-action resets between IW and expiry and confirm which states define one complete escalation chain.')

    p.begin('S2-02.f')
    ventilation(p)


def ventilation(p):
    setup_ventilation(p)
    rows=p.query('s2_02_f_ventilation_reproduction.csv','''SELECT building,count(*) observed_minutes,
        count(predicted_iw) evaluable_minutes,count(*) FILTER(WHERE predicted_iw IS NULL) unknown_state_minutes,
        max(expected_fans) reference_fans,min(known_fans) minimum_known_fans,max(known_fans) maximum_known_fans,
        100.0*count(*) FILTER(WHERE predicted_iw=observed_tube_iw_or_higher)/nullif(count(predicted_iw),0) proxy_agreement_pct,
        count(*) FILTER(WHERE predicted_iw<>observed_tube_iw_or_higher) proxy_counterexample_minutes
        FROM ventilation_minutes GROUP BY 1 ORDER BY 1''',parameters=dict(unavailable_threshold=3,comparison='tube-wide indicator proxy; other installation drivers are not excluded',initial_state='unknown until explicit observation'))
    p.query('s2_02_f_counterexamples.csv','''SELECT instant,building,expected_fans,known_fans,unavailable_fans,
        predicted_iw,observed_tube_iw_or_higher FROM ventilation_minutes
        WHERE predicted_iw<>observed_tube_iw_or_higher ORDER BY instant,building LIMIT 200''')
    p.query('s2_02_f_start_offsets.csv','''WITH x AS(SELECT *,lag(predicted_iw) OVER(PARTITION BY building ORDER BY instant) previous FROM ventilation_minutes),
        offsets AS(SELECT building,instant,(SELECT min(abs(epoch(e.start_utc-x.instant))) FROM escalation_episodes e
          WHERE e.systeem='T.'||x.building AND NOT e.tag_dubbel) nearest_tube_indicator_start_offset_s
          FROM x WHERE predicted_iw AND NOT coalesce(previous,false))
        SELECT building,count(*) predicted_starts,median(nearest_tube_indicator_start_offset_s) median_nearest_offset_s,
          quantile_cont(nearest_tube_indicator_start_offset_s,.95) p95_nearest_offset_s FROM offsets GROUP BY 1''')
    evaluable=sum(int(r['evaluable_minutes']) for r in rows)
    p.finish(f'Ventilation reconstruction has {evaluable} evaluable tube-minutes with fully observed component states; comparison uses a tube-wide indicator proxy that may also respond to other installations.',
        'Supported' if evaluable else 'Not testable','low',manual='Confirm that the selected tube-wide indicator channel is the ventilation IW output and review unknown initial fan states before treating proxy agreement as rule reproduction.')


def setup_ventilation(p):
    p.execute('''CREATE VIEW fan_objects AS SELECT DISTINCT object_key,regexp_extract(object_key,'\\*T\\.([0-9]+)=',1) building
        FROM master WHERE system_code='JLA' AND regexp_extract(object_key,'\\*T\\.([0-9]+)=',1) IN ('10','20')''')
    p.execute('''CREATE VIEW fan_states AS SELECT object_key,instant,
        arg_max(edge,file_row_number)=1 unavailable FROM logbook WHERE NOT tag_dubbel AND system_code='JLA'
        AND norm(message_original)='niet beschikbaar' AND edge<>0 GROUP BY 1,2''')
    p.execute('''CREATE VIEW ventilation_minutes AS WITH bounds AS(SELECT date_trunc('minute',min(instant)) first_utc,
        date_trunc('minute',max(instant)) last_utc FROM logbook),
        clock AS(SELECT unnest(generate_series(first_utc,last_utc,INTERVAL 1 MINUTE)) instant FROM bounds),
        fan_clock AS(SELECT c.instant,f.object_key,f.building FROM clock c CROSS JOIN fan_objects f),
        states AS(SELECT c.instant,c.building,c.object_key,s.unavailable FROM fan_clock c ASOF LEFT JOIN fan_states s
          ON c.object_key=s.object_key AND c.instant>=s.instant),
        tube AS(SELECT instant,building,count(*) expected_fans,count(unavailable) known_fans,
          count(*) FILTER(WHERE unavailable) unavailable_fans FROM states GROUP BY 1,2)
        SELECT *,CASE WHEN known_fans=expected_fans THEN unavailable_fans>=3 ELSE NULL END predicted_iw,
          EXISTS(SELECT 1 FROM escalation_episodes e WHERE NOT e.tag_dubbel AND e.systeem='T.'||tube.building
            AND tube.instant>=e.start_utc AND tube.instant<coalesce(e.end_utc,(SELECT max(instant) FROM logbook))) observed_tube_iw_or_higher
        FROM tube''')
