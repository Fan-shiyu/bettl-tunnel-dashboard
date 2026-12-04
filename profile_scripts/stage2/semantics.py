"""Priority and structured message semantics, with explicit hypotheses."""
from core import OUT, literal


def run(p):
    p.begin('S2-01.a')
    for table in ['logbook','testhistorie']:
        p.query(f's2_01_a_priority_crosstab_{table}.csv',f'''
            WITH x AS(SELECT month,prioklasse,klasse,richting,count(*) rows FROM {table} GROUP BY 1,2,3,4),
            all_period AS(SELECT 'ALL' AS month,prioklasse,klasse,richting,sum(rows) rows FROM x GROUP BY 2,3,4),
            results AS(SELECT * FROM x UNION ALL SELECT * FROM all_period)
            SELECT *,100.0*rows/sum(rows) OVER(PARTITION BY month) share_pct FROM results
            ORDER BY month,prioklasse,klasse,richting''', 'Priority, class and direction counts and shares; commissioning retained')
    p.finish('Priority, class and direction distributions are tabulated separately for the operational logbook and test history; the original observation window and commissioning rows are retained.')

    p.begin('S2-01.b')
    for table in ['logbook','testhistorie']:
        p.query(f's2_01_b_priority_profile_{table}.csv',f'''
            WITH categories AS(SELECT prioklasse,'melding' dimension,melding value,zone,object,tag_code FROM {table}
                UNION ALL SELECT prioklasse,'systeem',systeem,zone,object,tag_code FROM {table}
                UNION ALL SELECT prioklasse,'system_code',system_code,zone,object,tag_code FROM {table}),
            counts AS(SELECT prioklasse,dimension,value,count(*) rows,
                count(DISTINCT (zone,object,tag_code)) distinct_objects FROM categories GROUP BY 1,2,3),
            ranked AS(SELECT *,100.0*rows/sum(rows) OVER(PARTITION BY prioklasse,dimension) share_pct,
                row_number() OVER(PARTITION BY prioklasse,dimension ORDER BY rows DESC,value) rank FROM counts)
            SELECT * FROM ranked WHERE rank<=CASE WHEN dimension='melding' THEN 25 ELSE 15 END
            ORDER BY prioklasse,dimension,rank''','Ranked structured categories; unknown message text is represented by a suppressed stable hash')
    p.finish('Priority profiles include the top 25 message categories, top 15 original building-part codes, and top 15 derived installation codes; suppressed categories remain counted without exposing their text.')

    p.begin('S2-01.c')
    coverage=p.query('s2_01_c_mapping_coverage.csv','''
        WITH x AS(SELECT l.system_code,l.object_key,l.message_hash,m.generic_class,m.class_candidates
          FROM logbook l LEFT JOIN mapped_classes m ON l.object_key=m.object_key AND norm(l.message_original)=m.message_key),
        groups AS(SELECT 'all_rows' scope,* FROM x UNION ALL SELECT 'non_train_rows',* FROM x WHERE coalesce(system_code,'')<>'CSA')
        SELECT scope,count(*) rows,count(*) FILTER(WHERE class_candidates=1) unambiguous_mapped_rows,
          count(*) FILTER(WHERE class_candidates>1) ambiguous_class_rows,
          100.0*count(*) FILTER(WHERE class_candidates=1)/count(*) mapped_row_pct,
          count(DISTINCT (object_key,message_hash)) distinct_object_message_pairs,
          count(DISTINCT (object_key,message_hash)) FILTER(WHERE class_candidates=1) mapped_pairs
        FROM groups GROUP BY 1 ORDER BY 1''')
    agreement=p.query('s2_01_c_class_hypothesis.csv','''
        WITH expected AS(SELECT * FROM (VALUES ('A',1),('kS',2),('vA',3),('S',4),('M',9)) t(generic_class,expected_priority)),
        x AS(SELECT m.generic_class,l.prioklasse,count(*) rows FROM logbook l JOIN mapped_classes m
          ON l.object_key=m.object_key AND norm(l.message_original)=m.message_key WHERE m.class_candidates=1 GROUP BY 1,2)
        SELECT x.*,e.expected_priority,100.0*rows/sum(rows) OVER(PARTITION BY x.generic_class) observed_priority_share_pct,
          100.0*coalesce(sum(rows) FILTER(WHERE prioklasse=expected_priority) OVER(PARTITION BY x.generic_class),0)/
          sum(rows) OVER(PARTITION BY x.generic_class) hypothesised_pair_agreement_pct
        FROM x LEFT JOIN expected e USING(generic_class) ORDER BY x.generic_class,prioklasse''',
        'Object plus exact normalized short/full signal description; ambiguous generic classes excluded',
        dict(normalization='Unicode NFC, lowercase, trim, collapse whitespace',hypothesis='A=1,kS=2,vA=3,S=4,M=9'))
    p.query('s2_01_c_directional_agreement.csv','''WITH expected AS(
        SELECT * FROM(VALUES ('A',1),('kS',2),('vA',3),('S',4),('M',9)) t(generic_class,expected_priority)),
        x AS(SELECT m.generic_class,l.prioklasse,l.richting,count(*) rows FROM logbook l JOIN mapped_classes m
          ON l.object_key=m.object_key AND norm(l.message_original)=m.message_key WHERE m.class_candidates=1 GROUP BY 1,2,3)
        SELECT x.*,e.expected_priority,100.0*rows/sum(rows) OVER(PARTITION BY x.generic_class,richting) observed_share_pct,
          100.0*coalesce(sum(rows) FILTER(WHERE prioklasse=expected_priority) OVER(PARTITION BY x.generic_class,richting),0)/
          sum(rows) OVER(PARTITION BY x.generic_class,richting) pair_agreement_pct
        FROM x LEFT JOIN expected e USING(generic_class) ORDER BY x.generic_class,richting,prioklasse''')
    rate=float(next(r['mapped_row_pct'] for r in coverage if r['scope']=='non_train_rows'))
    counterexamples=sum(int(r['rows']) for r in agreement if r['prioklasse']!=r['expected_priority'])
    status='Inconclusive' if rate<50 else 'Contradicted' if counterexamples else 'Supported'
    p.finish(f'Exact normalized description matching covers {rate:.2f}% of non-train logbook rows; {counterexamples} mapped rows contradict the proposed one-to-one generic-class to priority map. This conditional comparison does not establish the intended domain meaning of each priority.',
        status,'low' if rate<50 else 'high','Established' if rate>=50 and counterexamples else 'Hypothesis',manual='Inspect dictionary descriptions and unmapped message families; confirm the generic-class mapping with ProRail.')

    p.begin('S2-01.d')
    comparison=[]
    for table in ['logbook','testhistorie']:
        comparison+=p.query(f's2_01_d_prio0_vs_12_{table}.csv',f'''
            WITH dimensions AS(SELECT prioklasse,'klasse' dimension,klasse value FROM {table} WHERE prioklasse IN (0,12)
              UNION ALL SELECT prioklasse,'richting',richting FROM {table} WHERE prioklasse IN (0,12)
              UNION ALL SELECT prioklasse,'train_detection',CASE WHEN system_code='CSA' THEN 'CSA' ELSE 'other' END FROM {table} WHERE prioklasse IN (0,12)
              UNION ALL SELECT prioklasse,'tag_type',tag_type FROM {table} WHERE prioklasse IN (0,12)
              UNION ALL SELECT prioklasse,'systeem',systeem FROM {table} WHERE prioklasse IN (0,12)
              UNION ALL SELECT prioklasse,'system_code',system_code FROM {table} WHERE prioklasse IN (0,12)
              UNION ALL SELECT prioklasse,'month',month FROM {table} WHERE prioklasse IN (0,12)),
            counts AS(SELECT prioklasse,dimension,value,count(*) rows FROM dimensions GROUP BY 1,2,3)
            SELECT {literal(table)} dataset,*,100.0*rows/sum(rows) OVER(PARTITION BY prioklasse,dimension) share_pct
            FROM counts ORDER BY dimension,value,prioklasse''')
    from core import write_csv
    write_csv(OUT/'s2_01_d_prio0_vs_12.csv',comparison)
    # Register the combined result with a saved query as well.
    p.query('s2_01_d_prio0_vs_12.csv',f"SELECT * FROM read_csv({literal((OUT/'s2_01_d_prio0_vs_12_logbook.csv').as_posix())},all_varchar=true) UNION ALL SELECT * FROM read_csv({literal((OUT/'s2_01_d_prio0_vs_12_testhistorie.csv').as_posix())},all_varchar=true)")
    p.query('s2_01_d_separating_features.csv',f'''WITH x AS(SELECT dataset,dimension,value,
        sum(try_cast(rows AS BIGINT)) FILTER(WHERE prioklasse='0') priority0_rows,
        sum(try_cast(rows AS BIGINT)) FILTER(WHERE prioklasse='12') priority12_rows,
        coalesce(max(try_cast(share_pct AS DOUBLE)) FILTER(WHERE prioklasse='0'),0)-
        coalesce(max(try_cast(share_pct AS DOUBLE)) FILTER(WHERE prioklasse='12'),0) priority0_minus_priority12_percentage_points
        FROM read_csv({literal((OUT/'s2_01_d_prio0_vs_12.csv').as_posix())},all_varchar=true) GROUP BY 1,2,3)
        SELECT * FROM x ORDER BY dataset,abs(priority0_minus_priority12_percentage_points) DESC,dimension,value''')
    p.finish('Priorities 0 and 12 are compared by class, direction, train-detection membership, tag type, building part, installation code and month; frequency differences do not establish the undocumented priority meanings.')

    p.begin('S2-01.e')
    rows=p.query('s2_01_e_prio5_8_rows.csv','''SELECT instant,systeem,tag_code,tag_dubbel,zone,object,melding,klasse,
        richting,prioklasse,treinnummer,source_file,file_row_number FROM logbook WHERE prioklasse IN (5,8)
        ORDER BY instant,source_file,file_row_number''',extract=True)
    summary=p.query('s2_01_e_prio5_8_summary.csv','''SELECT system_code,systeem,melding,klasse,month,prioklasse,count(*) rows
        FROM logbook WHERE prioklasse IN (5,8) GROUP BY 1,2,3,4,5,6 ORDER BY 5,6,1,3''')
    total=sum(int(r['rows']) for r in summary)
    p.finish(f'The cleaned logbook contains {total} rows with priorities 5 or 8; the local structured extract contains {len(rows)} rows and exposes no raw description text.',
        'Established' if total<=200 else 'Inconclusive','high' if total<=200 else 'low',manual='' if total<=200 else 'The extract limit prevents a single evidence item from containing all rare-priority rows.')

    p.begin('S2-01.f')
    comparison=p.query('s2_01_f_testhistorie_vs_logbook.csv','''WITH counts AS(
        SELECT 'logbook' dataset,melding,prioklasse,klasse,richting,count(*) rows FROM logbook GROUP BY 1,2,3,4,5
        UNION ALL SELECT 'testhistorie',melding,prioklasse,klasse,richting,count(*) FROM testhistorie GROUP BY 1,2,3,4,5)
        ,shares AS(SELECT *,100.0*rows/sum(rows) OVER(PARTITION BY dataset,melding) share_pct FROM counts),
        a AS(SELECT * FROM shares WHERE dataset='logbook'),b AS(SELECT * FROM shares WHERE dataset='testhistorie')
        SELECT coalesce(a.melding,b.melding) melding,coalesce(a.prioklasse,b.prioklasse) prioklasse,
          coalesce(a.klasse,b.klasse) klasse,coalesce(a.richting,b.richting) richting,
          coalesce(a.rows,0) logbook_rows,coalesce(b.rows,0) testhistorie_rows,
          coalesce(a.share_pct,0) logbook_share_pct,coalesce(b.share_pct,0) testhistorie_share_pct,
          coalesce(a.share_pct,0)-coalesce(b.share_pct,0) share_difference_percentage_points
        FROM a FULL JOIN b ON a.melding=b.melding AND a.prioklasse IS NOT DISTINCT FROM b.prioklasse
          AND a.klasse IS NOT DISTINCT FROM b.klasse AND a.richting IS NOT DISTINCT FROM b.richting
        ORDER BY 1,2,3,4''')
    differing=len({r['melding'] for r in comparison if abs(float(r.get('share_difference_percentage_points',0)))>1e-8})
    p.finish(f'{differing} message categories have different observed conditional priority, class or direction distributions across the two streams; distribution differences alone do not establish that the intended priority semantics changed.',
        'Supported','medium',manual='Check shared messages with different conditional distributions and ask ProRail whether test-history priority semantics changed.')

    p.begin('S2-01.g')
    p.query('s2_01_g_failure_definition.csv','''WITH definitions AS(
        SELECT 'strict' variant,* FROM logbook WHERE edge=1 AND prioklasse IN (1,2,4) AND norm(klasse)='storing'
        UNION ALL SELECT 'broad',* FROM logbook WHERE edge=1 AND
          (prioklasse IN (1,2,3,4) OR norm(klasse)='storing' OR norm(message_original) IN ('niet beschikbaar','beperkt beschikbaar'))
          AND norm(klasse) NOT IN ('commando','terugmelding','info'))
        SELECT variant,month,system_code,systeem,count(*) candidate_starts,count(DISTINCT object_key) objects
        FROM definitions GROUP BY 1,2,3,4 ORDER BY 2,3,4,1''',parameters=dict(strict='start, priority 1/2/4 and Storing',broad='start, priority 1/2/3/4 or Storing or unavailability; exclude command/feedback/info'))
    p.assumption('A-FAILURE','Operational filters are proposals; routine traffic is excluded by state/priority/class rather than excluding genuine CSA faults.','S2-01.g','Compare strict and broad; no final selection',';'.join(p.current_evidence))
    p.finish('Strict and broad failure-candidate filters have been compared by month and installation; these are operational proposals and do not define confirmed physical failures.',
        'Supported','medium','Hypothesis',manual='Confirm which alarm, pre-alarm and availability transitions should count as failures, including planned suppression.')
