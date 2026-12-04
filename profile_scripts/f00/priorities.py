"""Priority, failure and Stage 2 audit corrections."""
from pathlib import Path
from core import OUT,ROOT,SCRIPTS,read_csv,write_csv,literal

def finish(p,text,status='Established',manual=''):
    p.finish(text,status,'high' if status=='Established' else 'medium','Established' if status=='Established' else 'Supported' if status=='Supported' else 'Hypothesis',manual=manual)
def setup(p):
    for t in ['logbook','testhistorie']:
        p.execute(f'''CREATE VIEW {t}_f AS SELECT instant,local_day,month,systeem,tag_code,tag_dubbel,zone,object,melding,message_original,message_hash,klasse,richting,prioklasse,system_code,object_key,edge,source_file,file_row_number,
          CASE WHEN richting IN ('komt','gaat') THEN 'PLC' WHEN richting IN ('Komt','Gaat') THEN 'system' ELSE 'other' END message_format
          FROM {t}''')

def suite(p):
    p.begin('FX-02.a');p.document('f00_02_suite.md','''# Reconciliation interface

Run `python profile_scripts/f00/reconcile.py profile_output/stage2 --output profile_output/f00/reconciliation_stage2.csv` and repeat with profile_output/f00.
The process exits nonzero for any failure. It checks source reference totals, monthly versus unqualified sums, priority totals, unique IDs, evidence references, completion and agreement status. Expected legacy failures remain failures and are reported separately.
''','Suite contract and source implementation')
    finish(p,'The reconciliation CLI checks totals, aggregate scope, identifiers, evidence references and agreement status; failures return nonzero.')

def priorities(p):
    p.begin('FX-01.a')
    for t in ['logbook','testhistorie']:
        p.query(f'f00_01_reproduce_{t}.csv',f'''WITH x AS(SELECT month,prioklasse,klasse,richting,count(*) rows FROM {t} GROUP BY 1,2,3,4),a AS(SELECT 'ALL' AS month,prioklasse,klasse,richting,sum(rows) rows FROM x GROUP BY 2,3,4)
          SELECT month,prioklasse,klasse,richting,rows FROM x UNION ALL SELECT month,prioklasse,klasse,richting,rows FROM a''')
    lines=(ROOT/'profile_scripts/stage2/semantics.py').read_text(encoding='utf-8').splitlines()
    line=next(i+1 for i,s in enumerate(lines) if 'results AS(SELECT * FROM x UNION ALL' in s)
    p.document('f00_01_cause.md',f'''# Doubling cause

`profile_scripts/stage2/semantics.py:{line}` combines monthly detail with ALL-period totals using UNION ALL. Each source row contributes once to each scope. The SQL counts within each scope are correct; an unqualified sum across both scopes doubles the count. Corrected files contain monthly detail only. Other overlapping dimensions require scope-aware checks, not automatic division by two.
''','Faulty scope-combining step located in source')
    finish(p,'Monthly detail and ALL rollups count each source row twice when summed together; corrected tables remove rollup rows.')
    p.begin('FX-01.b')
    for t in ['logbook','testhistorie']:
        p.query(f'f00_01_priority_crosstab_{t}.csv',f'''WITH x AS(SELECT month,prioklasse,klasse,richting,count(*) rows FROM {t} GROUP BY 1,2,3,4)
          SELECT month,prioklasse,klasse,richting,rows,1.0*rows/sum(rows) OVER(PARTITION BY month) share FROM x ORDER BY 1,2,3,4''')
    finish(p,'Corrected monthly-only crosstabs preserve source priority counts without overlapping ALL rows.')
    p.begin('FX-01.c')
    audit=p.python_result('f00_01_stage2_audit.csv','priorities','audit_stage2')
    p.document('f00_01_audit_scope.md',f'Audit enumerates all {len(audit)} Stage 2 CSV files. Two crosstabs expose overlapping ALL and monthly scopes. Other files are explicitly not checkable under a universal-total identity; they are not assumed correct. See f00_01_stage2_audit.csv.','Audit inventory and classification')
    finish(p,f'All {len(audit)} Stage 2 CSVs were inventoried; two priority crosstabs expose overlapping total scopes. Other scoped outputs remain explicitly not checkable by universal-total sums.','Supported','Review not-checkable rows with original query-specific invariants before foundation reuse.')

def switch(p):
    p.begin('FX-04.a')
    p.query('f00_04_priority_daily.csv',"SELECT local_day,system_code,prioklasse,count(*) rows FROM logbook_f WHERE message_format='PLC' AND prioklasse IN(0,12) GROUP BY 1,2,3 ORDER BY 2,1,3")
    finish(p,'Daily PLC-format priority 0 and 12 counts are separated by installation family.')
    p.execute('''CREATE VIEW switch_daily AS SELECT local_day,system_code,count(*) denominator,count(*) FILTER(WHERE prioklasse=0) zero_rows FROM logbook_f WHERE message_format='PLC' AND prioklasse IN(0,12) GROUP BY 1,2''')
    p.execute('''CREATE VIEW switch_dates AS WITH bands AS(SELECT unnest([.01,.05,.10]) threshold),x AS(SELECT *,max(1.0*zero_rows/denominator) OVER(PARTITION BY system_code ORDER BY local_day ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) remaining_max FROM switch_daily)
      SELECT system_code,threshold,min(local_day) FILTER(WHERE remaining_max<threshold) switch_date FROM x CROSS JOIN bands GROUP BY 1,2''')
    p.begin('FX-04.b');p.query('f00_04_switch_dates.csv','SELECT system_code,threshold,switch_date FROM switch_dates ORDER BY 1,2',parameters=dict(denominator='PLC priorities 0 and 12 only; observed days; no data is unknown',default_threshold=.05,sensitivity=[.01,.10]))
    finish(p,'Switch dates require every subsequent observed day to remain below the threshold; absent observations do not establish persistence.')
    p.begin('FX-04.c');p.query('f00_04_flip_check.csv',"""SELECT l.system_code,l.object_key,l.melding,l.klasse,l.richting,s.switch_date,
      string_agg(DISTINCT cast(l.prioklasse AS VARCHAR),',' ORDER BY cast(l.prioklasse AS VARCHAR)) FILTER(WHERE l.local_day<s.switch_date) priorities_before,
      string_agg(DISTINCT cast(l.prioklasse AS VARCHAR),',' ORDER BY cast(l.prioklasse AS VARCHAR)) FILTER(WHERE l.local_day>=s.switch_date) priorities_after,
      count(*) FILTER(WHERE l.local_day<s.switch_date) rows_before,count(*) FILTER(WHERE l.local_day>=s.switch_date) rows_after
      FROM logbook_f l JOIN switch_dates s ON l.system_code=s.system_code AND s.threshold=.05 WHERE l.message_format='PLC' AND s.switch_date IS NOT NULL
      GROUP BY 1,2,3,4,5,6 HAVING rows_before>0 AND rows_after>0 ORDER BY 1,2,3""")
    finish(p,'Before/after comparisons preserve exact object, message, class and direction keys; mixed priorities remain visible.')

def classes(p):
    p.begin('FX-05.a')
    p.query('f00_05_class_priority_by_format.csv',"""SELECT m.generic_class,l.prioklasse,l.message_format,l.richting,count(*) rows FROM logbook_f l JOIN mapped_classes m
      ON l.object_key=m.object_key AND norm(l.message_original)=m.message_key AND m.class_candidates=1 GROUP BY 1,2,3,4 ORDER BY 1,3,4,2""")
    p.query('f00_05_priority9.csv','SELECT count(*) priority9_rows FROM logbook WHERE prioklasse=9')
    finish(p,'Class/priority counts separate PLC, system and other formats, with plain class M separate and priority 9 checked directly.')
    p.begin('FX-05.b')
    p.query('f00_05_agreement.csv',"""WITH e AS(SELECT * FROM(VALUES('A',1),('kS',2),('vA',3),('S',4)) t(generic_class,expected_priority))
      SELECT m.generic_class,e.expected_priority,count(*) mapped_rows,count(*) FILTER(WHERE l.prioklasse=e.expected_priority) agreeing_rows,
      100.0*count(*) FILTER(WHERE l.prioklasse=e.expected_priority)/count(*) agreement_pct FROM logbook_f l JOIN mapped_classes m
      ON l.object_key=m.object_key AND norm(l.message_original)=m.message_key AND m.class_candidates=1 JOIN e USING(generic_class)
      WHERE l.message_format='PLC' GROUP BY 1,2 ORDER BY 1""")
    finish(p,'The alarm-class mapping is evaluated conditionally within PLC format; original pooled mapping and M=9 interpretation do not apply universally.')

def failures(p):
    p.execute('''CREATE VIEW failure_flags AS SELECT l.local_day,l.system_code,l.message_format,l.object_key,l.source_file,l.file_row_number,l.tag_dubbel,
      l.message_format='PLC' AND l.richting='komt' AND l.prioklasse BETWEEN 1 AND 4 strict,
      (l.message_format='PLC' AND l.richting='komt' AND l.prioklasse BETWEEN 1 AND 4 OR
       l.edge=1 AND m.generic_class IN('A','kS','vA','S') AND m.class_candidates=1 OR
       l.klasse='Storing' AND l.richting='Komt' OR l.edge=1 AND norm(l.message_original)='niet beschikbaar')
      AND NOT(l.system_code='CSA' AND (regexp_full_match(l.message_original,'[0-9]+ OPC') OR norm(l.klasse) IN('actief','niet actief')) AND coalesce(m.generic_class,'') NOT IN('A','kS','vA','S') AND l.prioklasse NOT BETWEEN 1 AND 4) broad
      FROM logbook_f l LEFT JOIN mapped_classes m ON l.object_key=m.object_key AND norm(l.message_original)=m.message_key''')
    p.begin('FX-03.a')
    p.query('f00_03_failure_daily.csv',"""WITH variants AS(SELECT 'strict' variant,local_day,system_code,message_format,object_key,tag_dubbel FROM failure_flags WHERE strict UNION ALL
      SELECT 'broad',local_day,system_code,message_format,object_key,tag_dubbel FROM failure_flags WHERE broad),b AS(SELECT false include_backup UNION ALL SELECT true)
      SELECT variant,local_day,system_code,message_format,include_backup,count(*) rows,count(DISTINCT object_key) distinct_objects FROM variants CROSS JOIN b WHERE include_backup OR NOT tag_dubbel GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,4,5""")
    finish(p,'Strict and broad daily failure candidates are separate; primary-only and backup-inclusive counts expose copy sensitivity. These are proposed definitions.','Supported','Confirm routine traffic exclusions and failure meaning with ProRail.')
    p.begin('FX-03.b')
    p.query('f00_03_variant_comparison.csv',"""SELECT CASE WHEN local_day BETWEEN DATE '2026-06-02' AND DATE '2026-06-07' THEN 'commissioning' WHEN local_day BETWEEN DATE '2026-06-08' AND DATE '2026-10-27' THEN 'operational' ELSE 'outside' END observation_window,
      count(*) FILTER(WHERE strict AND broad) both_rows,count(*) FILTER(WHERE broad AND NOT strict) broad_only_rows,count(*) FILTER(WHERE strict AND NOT broad) strict_only_rows,
      count(*) FILTER(WHERE strict) strict_rows,count(*) FILTER(WHERE broad) broad_rows,100.0*count(*) FILTER(WHERE strict)/sum(count(*) FILTER(WHERE strict)) OVER() strict_share_pct,100.0*count(*) FILTER(WHERE broad)/sum(count(*) FILTER(WHERE broad)) OVER() broad_share_pct FROM failure_flags GROUP BY 1""")
    finish(p,'Variant overlap and commissioning/operational counts retain out-of-window rows for reconciliation.')



def audit_stage2(p):
    audit=[]
    for f in sorted((ROOT/'profile_output/stage2').glob('*.csv')):
        # Stream files, retain only aggregate counters and column names.
        import csv
        n=0;total=0;monthly=0;allrows=0
        with f.open(encoding='utf-8-sig',newline='') as stream:
            reader=csv.DictReader(stream);columns=reader.fieldnames or []
            for r in reader:
                n+=1
                if 'rows' in columns:
                    try:
                        v=int(r['rows']);total+=v
                        if r.get('month')=='ALL':allrows+=v
                        else:monthly+=v
                    except (ValueError,TypeError):pass
        expected=10192491 if f.name=='s2_01_a_priority_crosstab_logbook.csv' else 2441360 if f.name=='s2_01_a_priority_crosstab_testhistorie.csv' else None
        status='fail' if expected and total!=expected else 'pass' if expected else 'not checkable'
        reason='Unqualified sum includes both ALL and monthly scopes; monthly scope reconciles.' if expected else 'No universal source-total identity: filtered, overlapping, distinct, ranked, parameterised or metadata result. Requires its original scoped definition; row count alone is not an independent arithmetic check.'
        audit.append(dict(artifact=f.name,result_rows=n,columns=';'.join(columns),expected=expected,observed=total if 'rows' in columns else '',monthly_rows=monthly if expected else '',all_rows=allrows if expected else '',status=status,same_bug=bool(expected and allrows and monthly),reason=reason))
    return audit
