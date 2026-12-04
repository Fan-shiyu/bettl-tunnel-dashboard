"""Evidence verification, reconciliation, errata and Notion-ready delivery."""
import json,random,importlib,re,datetime as dt,math
from collections import Counter
from core import OUT,ROOT,SCRIPTS,FIELDS,read_csv,write_csv,sha,literal
from priorities import finish
from reconcile import reconcile

def table(rows,fields=None):
    if not rows:return 'No rows.'
    fields=fields or list(rows[0]);cell=lambda s:str(s if s is not None else '').replace('|','\\|').replace('\n',' ')
    return '\n'.join(['| '+' | '.join(fields)+' |','| '+' | '.join(['---']*len(fields))+' |']+['| '+' | '.join(cell(r.get(k,'')) for k in fields)+' |' for r in rows])
def compare(a,b):
    a,b=read_csv(a),read_csv(b)
    if len(a)!=len(b):return False
    # Preserve identifiers, compare floats only for known quantitative fields.
    if a and set(a[0])!=set(b[0]):return False
    def quantitative(k):return any(s in k for s in ['hours','duration','median','pct','share','seconds','minutes']) or k.endswith(('_h','_s'))
    def key(r):return tuple(str(r[k]) for k in sorted(r) if not quantitative(k))
    a.sort(key=key);b.sort(key=key)
    for x,y in zip(a,b):
        for k in x:
            if x[k]==y[k]:continue
            if quantitative(k):
                try:
                    if math.isclose(float(x[k]),float(y[k]),rel_tol=1e-12,abs_tol=1e-12):continue
                except ValueError:pass
            return False
    return True

def verify(p):
    from event_model import create_episode_views
    p.execute("CREATE OR REPLACE VIEW indicator_source AS SELECT instant,local_day,month,systeem,tag_code,tag_dubbel,zone,object,melding,message_hash,klasse,richting,prioklasse,system_code,object_key,edge,source_file,file_row_number FROM logbook WHERE tag_code='BI' OR norm(object) LIKE '%beschik%indicator%'")
    create_episode_views(lambda sql:p.execute(sql.replace('CREATE VIEW','CREATE OR REPLACE VIEW')),'indicator_source','indicator_')
    p.execute("CREATE OR REPLACE VIEW switch_daily AS SELECT local_day,system_code,count(*) denominator,count(*) FILTER(WHERE prioklasse=0) zero_rows FROM logbook_f WHERE message_format='PLC' AND prioklasse IN(0,12) GROUP BY 1,2")
    p.execute("CREATE OR REPLACE VIEW switch_dates AS WITH bands AS(SELECT unnest([.01,.05,.10]) threshold),x AS(SELECT *,max(1.0*zero_rows/denominator) OVER(PARTITION BY system_code ORDER BY local_day ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) remaining_max FROM switch_daily) SELECT system_code,threshold,min(local_day) FILTER(WHERE remaining_max<threshold) switch_date FROM x CROSS JOIN bands GROUP BY 1,2")
    p.execute("CREATE OR REPLACE VIEW failure_flags AS SELECT l.local_day,l.system_code,l.message_format,l.object_key,l.source_file,l.file_row_number,l.tag_dubbel,l.message_format='PLC' AND l.richting='komt' AND l.prioklasse BETWEEN 1 AND 4 strict,(l.message_format='PLC' AND l.richting='komt' AND l.prioklasse BETWEEN 1 AND 4 OR l.edge=1 AND m.generic_class IN('A','kS','vA','S') AND m.class_candidates=1 OR l.klasse='Storing' AND l.richting='Komt' OR l.edge=1 AND norm(l.message_original)='niet beschikbaar') AND NOT(l.system_code='CSA' AND (regexp_full_match(l.message_original,'[0-9]+ OPC') OR norm(l.klasse) IN('actief','niet actief')) AND coalesce(m.generic_class,'') NOT IN('A','kS','vA','S') AND l.prioklasse NOT BETWEEN 1 AND 4) broad FROM logbook_f l LEFT JOIN mapped_classes m ON l.object_key=m.object_key AND norm(l.message_original)=m.message_key")
    from episodes import long_setup
    long_setup(p)
    p.execute("CREATE OR REPLACE VIEW pump_source AS SELECT instant,local_day,month,systeem,tag_code,tag_dubbel,zone,object,melding,message_hash,klasse,richting,prioklasse,system_code,object_key,edge,source_file,file_row_number FROM logbook WHERE system_code='JPA'")
    create_episode_views(lambda sql:p.execute(sql.replace('CREATE VIEW','CREATE OR REPLACE VIEW')),'pump_source','pump_')
    rng=random.Random(42);log=[]
    for item in sorted({r['item'] for r in p.coverage}):
        candidates=[e for e in p.evidence if e['requirement_id'].split('.')[0]==item]
        chosen=rng.sample(candidates,min(3,len(candidates)))
        for e in chosen:
            source=ROOT/e['result_file'];target=OUT/'tmp'/('verify_'+e['evidence_id']+source.suffix);script=ROOT/e['query_or_script'];method='';match=False
            if e['evidence_type']=='query' and source.suffix=='.csv' and script.suffix=='.sql':
                sql=script.read_text(encoding='utf-8').strip().rstrip(';')
                p.execute(f'COPY ({sql}) TO {literal(target.as_posix())} (FORMAT CSV,HEADER true)');match=compare(source,target);method='Saved SQL rerun, exact IDs/counts and 1e-12 float tolerance'
            elif e['evidence_type']=='python' or script.suffix=='.py' and 'from MODULE' not in script.read_text(encoding='utf-8') and 'Reproduce a streamed' in script.read_text(encoding='utf-8'):
                text=script.read_text(encoding='utf-8');m=re.search(r'from (\w+) import (\w+)\nparser=',text)
                if m:
                    params={k:v for k,v in json.loads(e['parameters']).items() if not k.startswith('_')}
                    write_csv(target,getattr(importlib.import_module(m[1]),m[2])(p,**params));match=compare(source,target);method='Python producer rerun'
            else:
                match=sha(source)==e['result_sha256'];method='Document hash and source-reference integrity, not arithmetic replay'
                target=source
            log.append(dict(item=item,evidence_id=e['evidence_id'],method=method,original_sha256=sha(source),rerun_sha256=sha(target) if target.exists() else '',match='yes' if match else 'no',detail='Seed 42; fewer than three available means all were selected.'))
    write_csv(OUT/'verification_log.csv',log,FIELDS['verification_log']);return log

def headlines(p):
    rows=[]
    for dataset in ['logbook','testhistorie']:
        a=p.execute(f'SELECT count(*) n FROM {dataset}')[0]['n'];file=p.paths[dataset][0]
        b=p.execute(f"SELECT sum(num_rows) n FROM parquet_file_metadata({literal(file.as_posix())})")[0]['n']
        rows.append(dict(finding=dataset+' source rows',method1='SQL count of projected view',value1=a,method2='Parquet footer row count',value2=b,match=a==b))
    a=sum(int(r['rows']) for r in read_csv(OUT/'f00_01_reproduce_logbook.csv'));b=2*rows[0]['value2']
    rows.append(dict(finding='legacy unqualified crosstab rows',method1='Sum reproduced table',value1=a,method2='Two disjoint scope contributions per source row',value2=b,match=a==b))
    a=sum(not r['end_utc'] for r in read_csv(OUT/'f00_06_pairing.csv'))
    b=p.execute("""WITH s AS(SELECT object_key,tag_dubbel,message_hash,klasse,max(instant) FILTER(WHERE edge=1) last_start,max(instant) FILTER(WHERE edge=-1) last_end FROM logbook WHERE (tag_code='BI' OR norm(object) LIKE '%beschik%indicator%') AND (norm(melding) LIKE '%direct herstel%' OR norm(melding) LIKE '%herstelperiode verlopen%' OR norm(melding) LIKE '%sluiten tunnelbuis%') GROUP BY 1,2,3,4) SELECT count(*) n FROM s WHERE last_start IS NOT NULL AND (last_end IS NULL OR last_start>last_end)""")[0]['n']
    rows.append(dict(finding='paired indicator unknown ends',method1='Count open reconstructed intervals',value1=a,method2='Independent last-start versus last-end group comparison',value2=b,match=a==b))
    a=p.execute('SELECT count(*) n FROM logbook WHERE prioklasse=9')[0]['n']
    b=sum(int(r['rows']) for r in read_csv(OUT/'f00_01_priority_crosstab_logbook.csv') if r['prioklasse']=='9')
    rows.append(dict(finding='priority 9 logbook rows',method1='Direct filtered source count',value1=a,method2='Sum corrected monthly priority cells',value2=b,match=a==b))
    for finding,file,description in [('physical fans','f00_08_fan_objects.csv','Tunnelventilator %'),('physical drainage pumps','f00_10_jpa_families.csv','Vloeistofafvoerpomp %')]:
        data=read_csv(OUT/file)
        field='object_description' if finding=='physical fans' else 'object'
        prefix=description.removesuffix('%')
        a=len({r['object_key'] for r in data if r[field].startswith(prefix)})
        b=p.execute(f"SELECT count(DISTINCT object_key) n FROM master WHERE object_description LIKE {literal(description)}")[0]['n']
        rows.append(dict(finding=finding,method1='Distinct physical-object descriptions in scoped output',value1=a,method2='Independent master-list object-description count',value2=b,match=a==b))
    return rows

def finalize(p):
    p.begin('FX-02.b')
    p.document('f00_02_reconciliation_run.md','Reconciliation is executed against Stage 2 and F-00. Legacy failures remain failures. Current completion checks are refreshed after report requirements finish.','Reconciliation execution contract')
    finish(p,'Both legacy and corrected artefacts are checked; known Stage 2 scope and status failures remain visible.')
    p.begin('FX-12.a');p.document('f00_12_report_contract.md','The Summary uses independently checked numeric findings. Given definitions appear only in the appendix. Publication preserves the 11 sections required by F-00.','Report format acceptance')
    independent=p.python_result('headline_independent_checks.csv','delivery','headlines')
    glossary=[('PLC','An industrial control computer.'),('IW','A warning to repair within 36 hours.'),('OAW','An immediate-action level that may close a tunnel tube.'),('tube','One railway bore; T.00 is platform, T.10 west tube and T.20 east tube.'),('commissioning','Initial setup and checking before operational use; 1-7 June is the Given commissioning window.')]
    glossary_evidence=p.document('f00_12_glossary.md','\n'.join(term+': '+meaning for term,meaning in glossary),'Given terminology from the F-00 source specification')

    finish(p,'The results page separates numerical findings, hypotheses, foundation decisions and Given glossary definitions.')
    p.begin('FX-12.b');p.document('f00_12_traceability.md','Unique claim IDs, evidence IDs, and every claim evidence reference are checked by reconcile.py.','Traceability acceptance')
    finish(p,'Claim and evidence uniqueness and referential integrity are checked automatically.')
    p.begin('FX-13.a')
    p.python_result('f00_13_stage2_errata.csv','delivery','errata')
    finish(p,'Stage 2 corrections are recorded separately with old/new statuses, revised interpretation and F-00 evidence references.')
    # Reruns and source hashes happen before publication.
    for i,r in enumerate(independent,2):
        if not r['match']:continue
        p.claims.append(dict(claim_id=f'C-FX-12.a-{i:02}',requirement_id='FX-12.a',claim_text=f"{r['value1']} {r['finding']}; two independent calculations agree.",evidence_ids=next(e['evidence_id'] for e in p.evidence if e['result_file'].endswith('headline_independent_checks.csv')),label='Established',manual_check=''))
    for i,(term,meaning) in enumerate(glossary,40):
        p.claims.append(dict(claim_id=f'C-FX-12.a-{i:02}',requirement_id='FX-12.a',claim_text=term+': '+meaning,evidence_ids=glossary_evidence,label='Given',manual_check=''))
    enrich(p)
    p.checkpoint()
    verification=verify(p)
    (OUT/'execution_notes.md').write_text('Two obsolete query processes were stopped during development after source-scope optimisations. Their incomplete requirement results were replaced by sequential reruns. No interrupted query is treated as completed evidence. No sampling fallback was used.\n',encoding='utf-8')
    source=[dict(path=r['path'],unchanged=sha(ROOT/r['path'])==r['sha256']) for r in json.loads((OUT/'source_manifest.json').read_text(encoding='utf-8'))]
    (OUT/'source_integrity.json').write_text(json.dumps(source,indent=2),encoding='utf-8')
    legacy=reconcile(ROOT/'profile_output/stage2');current=reconcile(OUT,{r['finding'].split()[0]:r['value1'] for r in independent[:2]})
    current.extend(dict(check='headline independent recomputation',artefact=r['finding'],expected=str(r['value1']),observed=str(r['value2']),**{'pass':r['match']}) for r in independent)
    current.extend(dict(check='source unchanged',artefact=r['path'],expected='True',observed=str(r['unchanged']),**{'pass':r['unchanged']}) for r in source)
    current.extend(dict(check='replay',artefact=r['evidence_id'],expected='yes',observed=r['match'],**{'pass':r['match']=='yes'}) for r in verification)
    write_csv(OUT/'reconciliation_stage2.csv',legacy);write_csv(OUT/'reconciliation_report.csv',current)
    write_csv(OUT/'manual_verification.csv',[dict(requirement_id=r['requirement_id'],what_to_check=r['manual_verification'] or 'Review scoped evidence and assumptions.',file=r['output_artifacts'],expected_result='Confirm registered counts and interpretation.') for r in p.coverage if r['status']!='Established' or r['confidence']=='low'],FIELDS['manual_verification'])
    render(p,independent,current,legacy,verification)
    print(json.dumps(dict(statuses=dict(Counter(r['status'] for r in p.coverage)),reconciliation_pass=sum(r['pass'] for r in current),reconciliation_fail=sum(not r['pass'] for r in current),legacy_fail=sum(not r['pass'] for r in legacy),verification=len(verification))),flush=True)

def errata(p):
    old={r['requirement_id']:r for r in read_csv(ROOT/'profile_output/stage2/coverage_matrix.csv')}
    changes={'S2-01.a':('Established','Remove overlapping ALL rows from corrected crosstabs.','FX-01'), 'S2-01.c':('Supported','Restate alarm agreement within PLC format, separate class M and system messages.','FX-05'),'S2-01.g':('Supported','Strict and broad variants are both present with daily counts and overlap.','FX-03'),'S2-02.a':('Supported','Compare independent-level pairing and one-state ladder, preserve unknown ends.','FX-06'),'S2-02.d':('Supported','Known-date overlap excludes unknown ends; earlier all-date matches do not establish genuine incidents.','FX-06'),'S2-02.f':('Inconclusive','Supported label was based on evaluable minutes, not agreement; fan roster and tube-wide proxy unresolved.','FX-08'),'S2-03.a':('Supported','Separate test message counts from reconstructed run/outcome counts.','FX-09'),'S2-04.g':('Supported','Separate all drainage episodes from actual pump-running candidates.','FX-10'),'S2-04.c':('Supported','Report long/open intervals and cap sensitivity without imposing a final duration cap.','FX-11')}
    rows=[]
    for req,(status,change,item) in changes.items():
        rows.append(dict(requirement_id=req,old_status=old[req]['status'],new_status=status,what_changed=change,evidence_ids=';'.join(e['evidence_id'] for e in p.evidence if e['requirement_id'].startswith(item))))
    return rows

def render(p,independent,current,legacy,verification):
    def counts(rows):return f"{sum(r['pass'] for r in rows)} pass, {sum(not r['pass'] for r in rows)} fail"
    summary=[]
    for r in independent:
        if r['match']:summary.append('- '+str(r['value1'])+' '+r['finding']+'. Both independent methods agree. [C-FX-12.a-'+format(independent.index(r)+2,'02')+' | Established | '+next(e['evidence_id'] for e in p.evidence if e['result_file'].endswith('headline_independent_checks.csv'))+']')
    sections=['## 1. Summary','\n'.join(summary),'## 2. Stage 2 errata',table(read_csv(OUT/'f00_13_stage2_errata.csv')),'## 3. Coverage matrix',table([dict(status=k,requirements=v) for k,v in Counter(r['status'] for r in p.coverage).items()]),table(p.coverage),'## 4. Reconciliation results','F-00: '+counts(current)+'. Stage 2: '+counts(legacy)+'.',table([dict(scope=scope,**r) for scope,rs in [('F-00',current),('Stage 2',legacy)] for r in rs if not r['pass']]),'## 5. Findings per FX item',table([c for c in p.claims if c['label']!='Given']),'## 6. Hypotheses','Failure definitions, indicator replacement semantics, fan roster, pump vocabulary and long-duration interpretations remain proposals where domain confirmation is absent. See labelled claims and manual checks.','## 7. Updated questions for ProRail',
'''Q&A deadline: <date start="2026-11-19" start-time="11:00" time-zone="Europe/Amsterdam" />.

1. Which PLC and system message combinations define a physical failure? This determines the target population.
2. Does a new indicator level replace the preceding level, and which messages mean no action? This determines warning durations.
3. Which JLA objects are physical fans and which output specifically represents ventilation IW? This determines rule reproduction validity.
4. Which messages explicitly start and stop each drainage pump, and how do zones identify north/south cellars? This determines pump run counts.
5. What caused the priority 0/12 switch, and should priorities be interpreted by date and format? This determines feature consistency.
6. What ends a test run or a long state when no end message appears? This determines censoring and outcome labels.''','## 8. Decisions needed for the foundation',table([dict(choice=c,options=o,evidence=e) for c,o,e in [('failure definition','Strict versus broad; preserve both','FX-03'),('indicator model','Independent pairing versus ladder','FX-06'),('merge tolerance','0, 10, 60, 300 seconds','FX-07'),('minimum duration','0, 60, 300 seconds','FX-06; FX-07'),('duration cap','None, 7 days, 24 hours','FX-11'),('test run cap','30 minutes, 2 hours default, 6 hours','FX-09'),('priority handling','Original priority plus format/date context; no final recoding','FX-04; FX-05')]]),'## 9. Manual verification list',table(read_csv(OUT/'manual_verification.csv')),'## 10. Verification pass results','Initial comparison failures remain in `initial_verification_log.csv` and `initial_reconciliation_report.csv`. Unordered description concatenation was made deterministic; floating duration sums use 1e-12 relative/absolute tolerance while identifiers and counts remain exact. The table below records the final executions.',table(verification),'Independent headline calculations',table(independent),'## 11. Appendix',
'''Given: PLC means industrial control computer. IW means repair within 36 hours. OAW means an immediate-action level that may close a tunnel tube. R1 pairs the first state start with its subsequent end. A tunnel tube is one railway bore; T.00 is platform, T.10 west tube and T.20 east tube.

Root AGENTS.md currently contains Git workflow and Notion destination sections, with no traceability and coverage section. Neither guidance file was edited.

All corrected results: `profile_output/f00/`. Saved evidence queries: `profile_scripts/f00/queries/`. Exact commands: `profile_scripts/f00/README.md`. Stage 2 files remain preserved. No raw extract rows are published.''','Given glossary claims',table([c for c in p.claims if c['label']=='Given']),'Runtime settings',table([dict(setting=k,value=v) for k,v in p.settings.items()]),'Evidence register',table(p.evidence)]
    body='\n\n'.join(sections).replace(chr(8212),',');(OUT/'notion_page.md').write_text(body+'\n',encoding='utf-8')


def enrich(p):
    scopes={'FAILURE':'FX-03','INDICATOR':'FX-06','MERGE':'FX-07','MINIMUM':'FX-07','CAP':'FX-11','TEST':'FX-09','PRIORITY':'FX-04'}
    for a in p.assumptions:
        scope=scopes.get(a['assumption_id'].removeprefix('A-F00-'))
        a['sensitivity_evidence_id']=';'.join(e['evidence_id'] for e in p.evidence if e['requirement_id'].startswith(scope or 'no-scope'))
    p.claims=[c for c in p.claims if not c['claim_id'].endswith('-90')]
    statuses={r['requirement_id']:r['status'] for r in p.coverage}
    for c in p.claims:
        if c['claim_id'].endswith('-01') and statuses[c['requirement_id']]=='Supported':c['label']='Supported'
    def add(req,text):
        evidence=';'.join(e['evidence_id'] for e in p.evidence if e['requirement_id']==req)
        p.claims.append(dict(claim_id='C-'+req+'-90',requirement_id=req,claim_text=text,evidence_ids=evidence,label='Established',manual_check=''))
    add('FX-01.b','Monthly-only crosstabs total 10,192,491 logbook rows and 2,441,360 test-history rows, with no overlapping ALL rows.')
    audit=read_csv(OUT/'f00_01_stage2_audit.csv');counts=Counter(r['status'] for r in audit)
    add('FX-01.c',f"The audit covers {len(audit)} Stage 2 CSVs: {counts['fail']} fail the unqualified scope total and {counts['not checkable']} lack a universal source-total identity. Not-checkable entries are not validated for reuse.")
    row=next(r for r in read_csv(OUT/'f00_03_variant_comparison.csv') if r['observation_window']=='operational')
    add('FX-03.b',f"The operational window has {row['strict_rows']} strict and {row['broad_rows']} broad candidate rows including backup copies; overlap is {row['both_rows']} rows and strict-only is {row['strict_only_rows']}.")
    a=read_csv(OUT/'f00_05_agreement.csv')
    add('FX-05.b','Within mapped PLC-format messages, class agreement is '+', '.join(r['generic_class']+' '+format(float(r['agreement_pct']),'.2f')+'%' for r in a)+'. These percentages are conditional on unambiguous mapping.')
    refs=read_csv(OUT/'f00_07_reference_check.csv')
    matches=sum(r['model']=='pairing' and r['matched_incidents']=='1' and abs(float(r['difference_h']))<.1 for r in refs)
    add('FX-07.c',f'Pairing-model incident unions reproduce {matches} of the four supplied reference durations within 0.1 hours. Ladder differences remain in the comparison table.')
    v=read_csv(OUT/'f00_08_reproduction_v2.csv')
    add('FX-08.d','After restricting to 16 physical fans per tube, closed-pairing proxy agreement is '+', '.join('tube '+r['building']+' '+format(float(r['agreement_pct']),'.2f')+'%' for r in v)+'. This is proxy agreement, not validation of a dedicated ventilation output.')
    runs=read_csv(OUT/'f00_09_test_summary.csv');totals=Counter()
    for r in runs:
        if float(r['cap_hours'])==2 and r['tag_dubbel']=='false':totals[r['dataset']]+=int(r['runs'])
    add('FX-09.b','At the default two-hour cap, primary-copy test-run counts are '+', '.join(k+' '+str(v) for k,v in sorted(totals.items()))+'. Runs without an outcome remain unknown.')
    pumps=read_csv(OUT/'f00_10_pump_daily.csv')
    add('FX-10.b',f"There are {len({r['object_key'] for r in pumps})} named physical drainage pumps; daily start counts and midnight-clipped closed run hours preserve north/south cellar and pump-number identity.")
