"""Test-history vocabulary, overlap, and aggregate-only raw structure checks."""
import datetime as dt
import time
from collections import defaultdict
from core import OUT,ROOT,literal,relative


def overlap_compute(p,tolerances=(0,1,5)):
    deadline=time.monotonic()+p.timeout
    sql='''WITH streams AS(
        SELECT 'logbook' dataset,systeem,tag_code,message_hash,klasse,richting,instant,month,system_code,tag_dubbel FROM logbook
          WHERE local_day BETWEEN DATE '2026-06-01' AND DATE '2026-09-30'
        UNION ALL SELECT 'testhistorie',systeem,tag_code,message_hash,klasse,richting,instant,month,system_code,tag_dubbel FROM testhistorie
          WHERE local_day BETWEEN DATE '2026-06-01' AND DATE '2026-09-30')
        SELECT * FROM streams ORDER BY systeem,tag_code,message_hash,klasse,richting,instant,dataset'''
    result=p.connection.execute(sql)
    summary=defaultdict(lambda:dict(logbook_only=0,testhistorie_only=0,matched_logbook_rows=0,matched_testhistorie_rows=0))
    previous=None;group=[]
    def process():
        for mode in ['specified_key','backup_flag_retained']:
            subgroups=defaultdict(lambda:{'logbook':[],'testhistorie':[]})
            for dataset,building,tag,msg,cl,direction,instant,month,system,backup in group:
                key=backup if mode=='backup_flag_retained' else 'all'
                if building is None or tag is None:
                    for tol in tolerances:summary[(mode,tol,month,system)][dataset+'_only']+=1
                else:subgroups[key][dataset].append((instant,month,system))
            for sides in subgroups.values():
                a,b=sides['logbook'],sides['testhistorie']
                for tol in tolerances:
                    i=j=0
                    while i<len(a) and j<len(b):
                        offset=(a[i][0]-b[j][0]).total_seconds()
                        if abs(offset)<=tol:
                            summary[(mode,tol,a[i][1],a[i][2])]['matched_logbook_rows']+=1
                            summary[(mode,tol,b[j][1],b[j][2])]['matched_testhistorie_rows']+=1;i+=1;j+=1
                        elif offset<0:summary[(mode,tol,a[i][1],a[i][2])]['logbook_only']+=1;i+=1
                        else:summary[(mode,tol,b[j][1],b[j][2])]['testhistorie_only']+=1;j+=1
                    for _,month,system in a[i:]:summary[(mode,tol,month,system)]['logbook_only']+=1
                    for _,month,system in b[j:]:summary[(mode,tol,month,system)]['testhistorie_only']+=1
    while batch:=result.fetchmany(8192):
        if time.monotonic()>deadline:raise TimeoutError('Overlap matching exceeded the query budget.')
        for row in batch:
            key=tuple(row[1:6])
            if key!=previous:
                if group:process()
                group=[];previous=key
            group.append(row)
    if group:process()
    return [dict(key_handling=mode,tolerance_s=tol,month=month,system_code=system,**counts)
            for (mode,tol,month,system),counts in sorted(summary.items(),key=lambda x:str(x[0]))]


def run(p):
    p.begin('S2-03.a')
    p.query('s2_03_a_vocabulary_comparison.csv','''WITH streams AS(
        SELECT 'logbook' dataset,* FROM logbook UNION ALL SELECT 'testhistorie',* FROM testhistorie),
        categories AS(SELECT dataset,CASE WHEN local_day<DATE '2026-06-08' THEN 'before_go_live' ELSE 'after_go_live' END period,
          'melding' dimension,melding value FROM streams
          UNION ALL SELECT dataset,CASE WHEN local_day<DATE '2026-06-08' THEN 'before_go_live' ELSE 'after_go_live' END,'klasse',klasse FROM streams
          UNION ALL SELECT dataset,CASE WHEN local_day<DATE '2026-06-08' THEN 'before_go_live' ELSE 'after_go_live' END,'richting',richting FROM streams
          UNION ALL SELECT dataset,CASE WHEN local_day<DATE '2026-06-08' THEN 'before_go_live' ELSE 'after_go_live' END,'systeem',systeem FROM streams
          UNION ALL SELECT dataset,CASE WHEN local_day<DATE '2026-06-08' THEN 'before_go_live' ELSE 'after_go_live' END,'system_code',system_code FROM streams
          UNION ALL SELECT dataset,CASE WHEN local_day<DATE '2026-06-08' THEN 'before_go_live' ELSE 'after_go_live' END,'prioklasse',cast(prioklasse AS VARCHAR) FROM streams),
        counts AS(SELECT dataset,period,dimension,value,count(*) rows FROM categories GROUP BY 1,2,3,4)
        SELECT *,100.0*rows/sum(rows) OVER(PARTITION BY dataset,period,dimension) share_pct
        FROM counts ORDER BY dimension,value,dataset,period''')
    p.finish('Test-history vocabulary and priority distributions are compared before and after 8 June and against the operational logbook; commissioning records remain included rather than being silently removed.')

    p.begin('S2-03.b')
    p.python_result('s2_03_b_overlap.csv','history','overlap_compute',description='One-to-one chronological stream overlap at 0/1/5 seconds, with requested key and backup-aware sensitivity')
    p.assumption('A-OVERLAP','Missing building/tag keys never match; each record can participate in only one match. Cross-month matches count in each source row month.','S2-03.b','0/1/5 seconds and both backup modes',';'.join(p.current_evidence))
    p.finish('Overlap between June and September is matched one-to-one at exact, one-second and five-second tolerances, both with the specified key and with backup identity retained; rows lacking structured keys remain unmatched.',
        'Supported','medium',manual='Inspect a bounded sample of approximate matches and verify whether near-simultaneous copies represent duplicate records or separate states.')

    # Structural raw checks run before the gap calendar so that the calendar uses
    # observed weekly-file coverage, not an assumed interpretation of week numbers.
    p.begin('S2-03.d')
    setup_raw_structure(p)
    p.query('s2_03_d_cleaning_loss.csv','''WITH raw AS(SELECT local_day,priority,count(*) raw_rows,
        count(*) FILTER(WHERE NOT has_cic OR token_count<5) unsplit_by_stage1_shape,
        min(description_length) min_length,max(description_length) max_length,avg(description_length) mean_length,
        count(*) FILTER(WHERE instant IS NULL) invalid_timestamp_rows,
        count(*) FILTER(WHERE NOT explicit_offset) missing_offset_rows
        FROM raw_test_structure GROUP BY 1,2),clean AS(SELECT local_day,prioklasse priority,count(*) cleaned_rows
        FROM testhistorie GROUP BY 1,2)
        SELECT coalesce(r.local_day,c.local_day) local_day,coalesce(r.priority,c.priority) priority,
          coalesce(raw_rows,0) raw_rows,coalesce(cleaned_rows,0) cleaned_rows,
          coalesce(raw_rows,0)-coalesce(cleaned_rows,0) difference_rows,unsplit_by_stage1_shape,min_length,max_length,mean_length,
          invalid_timestamp_rows,missing_offset_rows
        FROM raw r FULL JOIN clean c ON r.local_day=c.local_day AND r.priority IS NOT DISTINCT FROM c.priority
        ORDER BY 1,2''',description='Aggregate raw structure only; Omschrijving and ticket free text are never emitted')
    file_values=','.join('('+literal(relative(f))+')' for f in p.paths['raw_test'])
    p.query('s2_03_d_weekly_files.csv',f'''WITH files AS(SELECT * FROM(VALUES {file_values}) t(source_file)),
        stats AS(SELECT source_file,count(*) raw_rows,min(instant) first_utc,max(instant) last_utc,
        count(*) FILTER(WHERE NOT has_cic OR token_count<5) unsplit_by_stage1_shape,
        count(*) FILTER(WHERE instant IS NULL) invalid_timestamp_rows
        FROM raw_test_structure GROUP BY 1)
        SELECT f.source_file,coalesce(s.raw_rows,0) raw_rows,s.first_utc,s.last_utc,
          coalesce(s.unsplit_by_stage1_shape,0) unsplit_by_stage1_shape,coalesce(s.invalid_timestamp_rows,0) invalid_timestamp_rows
        FROM files f LEFT JOIN stats s USING(source_file) ORDER BY f.source_file''')
    p.query('s2_03_d_structure_buckets.csv','''SELECT priority,token_count,has_cic,explicit_offset,count(*) rows,
        min(description_length) min_length,max(description_length) max_length,avg(description_length) mean_length
        FROM raw_test_structure GROUP BY 1,2,3,4 ORDER BY 1,2,3,4''')
    p.finish('Raw-versus-cleaned row differences are decomposed by day, priority, weekly file and structural shape without retaining raw descriptions; these aggregate associations do not prove the exact row-removal rules.',
        'Supported','medium',manual='Ask for the original cleaning procedure and compare structural buckets with its documented filters.')

    p.begin('S2-03.c')
    weekly=literal((OUT/'s2_03_d_weekly_files.csv').as_posix())
    loss=literal((OUT/'s2_03_d_cleaning_loss.csv').as_posix())
    p.query('s2_03_c_gap_calendar.csv',f'''WITH bounds AS(SELECT min(local_day) first_day,max(local_day) last_day FROM testhistorie),
        calendar AS(SELECT CAST(unnest(generate_series(first_day,last_day,INTERVAL 1 DAY)) AS DATE) AS day FROM bounds),
        clean AS(SELECT local_day,count(*) rows FROM testhistorie GROUP BY 1),
        raw AS(SELECT local_day,sum(raw_rows) raw_rows FROM read_csv({loss}) GROUP BY 1),
        files AS(SELECT source_file,CAST(CAST(first_utc AS TIMESTAMPTZ) AT TIME ZONE 'Europe/Amsterdam' AS DATE) first_day,
          CAST(CAST(last_utc AS TIMESTAMPTZ) AT TIME ZONE 'Europe/Amsterdam' AS DATE) last_day FROM read_csv({weekly}))
        SELECT c.day,week(c.day) iso_week,coalesce(r.raw_rows,0) raw_rows,
          (SELECT count(*) FROM files f WHERE c.day BETWEEN f.first_day AND f.last_day) observed_file_ranges_covering_day,
          EXISTS(SELECT 1 FROM files f WHERE c.day IN (f.first_day,f.last_day)) is_observed_file_boundary,
          CASE WHEN r.raw_rows>0 THEN 'raw records present, cleaned zero'
            WHEN EXISTS(SELECT 1 FROM files f WHERE c.day BETWEEN f.first_day AND f.last_day) THEN 'quiet day within an observed file range'
            ELSE 'outside observed raw-file ranges' END gap_context
        FROM calendar c LEFT JOIN clean d ON c.day=d.local_day LEFT JOIN raw r ON c.day=r.local_day
        WHERE coalesce(d.rows,0)=0 ORDER BY c.day''')
    p.finish('The zero-row calendar is compared with actual weekly-file date ranges and raw day counts from structural evidence; filename week numbers are not assumed to be a reliable calendar partition.')

    p.begin('S2-03.e')
    p.query('s2_03_e_test_outcomes.csv','''WITH x AS(SELECT 'logbook' dataset,* FROM logbook
        UNION ALL SELECT 'testhistorie',* FROM testhistorie)
        SELECT dataset,month,system_code,systeem,melding,count(*) rows,count(DISTINCT object_key) objects,
          count(DISTINCT object_key) FILTER(WHERE norm(message_original) LIKE 'test niet geslaagd%') objects_with_failed_test
        FROM x WHERE norm(message_original) LIKE '%test%' GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,5''')
    p.finish('Test-related messages and distinct objects with an explicit unsuccessful-test message are counted by stream, month and installation; interrupted tests are kept separate from unsuccessful tests.')


def setup_raw_structure(p):
    raw=p.parquet(p.paths['raw_test'],True)
    timestamp='try_strptime(replace("Datum Tijd",\',\',\'.\'),\'%d.%m.%Y %H:%M:%S.%f%z\')'
    p.execute(f'''CREATE VIEW raw_test_structure AS SELECT {timestamp} instant,
        CAST({timestamp} AT TIME ZONE 'Europe/Amsterdam' AS DATE) local_day,
        try_cast(Prioklasse AS INT) priority,length(Omschrijving) description_length,
        len(regexp_split_to_array(trim(Omschrijving),'\\s{{2,}}')) token_count,
        regexp_matches(Omschrijving,'\\*T\\.[0-9]+=') has_cic,
        regexp_matches("Datum Tijd",'[+-][0-9]{{4}}$') explicit_offset,
        replace(filename,{literal(ROOT.as_posix()+'/')},'') source_file
        FROM {raw}''')
