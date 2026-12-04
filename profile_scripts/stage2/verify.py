"""Evidence replay, privacy limits, reconciliation, and source integrity checks."""
from __future__ import annotations
import csv
import hashlib
import json
import math
import random
import subprocess
import sys
from pathlib import Path
import pyarrow.parquet as pq
from core import FIELDS,OUT,ROOT,SCRIPTS,ORDER,read_csv,relative,sha,write_csv,literal


def context(p,entry):
    requirement=entry['requirement_id']
    names={r['table_name'] for r in p.execute("SELECT table_name FROM information_schema.views WHERE table_schema='main'")}
    if requirement.startswith('S2-02'):
        import availability
        if 'indicator_episodes' not in names:availability.setup(p)
        if requirement=='S2-02.f' and 'ventilation_minutes' not in names:availability.setup_ventilation(p)
    if requirement=='S2-03.d' and 'raw_test_structure' not in names:
        from history import setup_raw_structure
        setup_raw_structure(p)
    if requirement=='S2-06.c' and 'setpoint_names' not in names:
        from keys import setup_setpoint_names
        setup_setpoint_names(p)


def csv_semantically_equal(left,right):
    a,b=read_csv(left),read_csv(right)
    if len(a)!=len(b):return False,'Row counts differ.'
    if a and b and set(a[0])!=set(b[0]):return False,'Column names differ.'
    if not a:return True,'Both results contain zero rows.'
    columns=sorted(a[0])
    def numeric(column):return any(token in column.lower() for token in
        ['rows','count','pct','share','duration','lag','offset','minimum','maximum','mean','median','p95','p99','p0_1','lower_bound','upper_bound'])
    identifiers=[k for k in columns if not numeric(k)]
    def groups(rows):
        result={}
        for row in rows:result.setdefault(tuple(row[k] for k in identifiers),[]).append(row)
        return result
    ga,gb=groups(a),groups(b)
    if ga.keys()!=gb.keys():return False,'Exact identifier groups differ.'
    def order(row):return tuple(row[k] for k in columns)
    for key,arows in ga.items():
        brows=gb[key]
        if len(arows)!=len(brows):return False,'Identifier-group row counts differ.'
        for x,y in zip(sorted(arows,key=order),sorted(brows,key=order)):
            for field in columns:
                if x[field]==y[field]:continue
                if not numeric(field):return False,'An identifier or categorical value differs.'
                try:
                    u,v=float(x[field]),float(y[field])
                    if math.isnan(u) and math.isnan(v):continue
                    if not math.isclose(u,v,rel_tol=1e-12,abs_tol=1e-12):return False,'A numeric aggregate differs beyond 1e-12 relative/absolute tolerance.'
                except (TypeError,ValueError):return False,'A missing or nonnumeric aggregate differs.'
    return True,'Exact identifiers and row counts; elementwise numeric comparison uses rel_tol=1e-12 and abs_tol=1e-12 for parallel floating-point aggregates.'


def parquet_fingerprint(p,path):
    columns=[r['column_name'] for r in p.execute(f'DESCRIBE SELECT * FROM read_parquet({literal(Path(path).as_posix())})')]
    hashes=','.join('"'+c.replace('"','""')+'"' for c in columns)
    return p.execute(f'''SELECT count(*) rows,bit_xor(hash({hashes})) unordered_row_hash
        FROM read_parquet({literal(Path(path).as_posix())})''')[0]


def replay(p,entry):
    context(p,entry)
    original=ROOT/entry['result_file'];query=ROOT/entry['query_or_script']
    target=OUT/'tmp'/('verification_'+entry['evidence_id']+original.suffix)
    oldhash=sha(original)
    if oldhash!=entry['result_sha256']:
        return dict(item=entry['requirement_id'][:5],evidence_id=entry['evidence_id'],method='Original result integrity',
            original_sha256=entry['result_sha256'],rerun_sha256=oldhash,match='no',detail='Result changed before replay.')
    import threading,time
    started=time.perf_counter();timeout=threading.Event()
    def interrupt():timeout.set();p.connection.interrupt()
    timer=threading.Timer(p.timeout,interrupt);timer.daemon=True;timer.start()
    try:
        if query.suffix=='.sql':
            sql=query.read_text(encoding='utf-8').strip().rstrip(';')
            if entry['evidence_type']=='extract':sql=f'SELECT * FROM ({sql}) checked_extract LIMIT 200'
            format_clause='FORMAT PARQUET' if target.suffix=='.parquet' else 'FORMAT CSV,HEADER true'
            p.execute(f'COPY ({sql}) TO {literal(target.as_posix())} ({format_clause})')
        else:
            result=subprocess.run([sys.executable,str(query),'--output',str(target)],cwd=ROOT,
                capture_output=True,text=True,timeout=p.timeout)
            if result.returncode:raise RuntimeError('The saved evidence script did not complete; no source text retained.')
        newhash=sha(target)
        if newhash==oldhash:matched=True;method='SHA-256';detail='Byte-identical result.'
        elif target.suffix=='.csv':
            matched,detail=csv_semantically_equal(original,target);method='Canonical values and row counts'
        else:
            matched=parquet_fingerprint(p,original)==parquet_fingerprint(p,target)
            method='Row count and order-independent row hash';detail='Parquet container metadata may vary.'
        detail+=f' Replay runtime: {time.perf_counter()-started:.3f} s.'
        return dict(item=entry['requirement_id'][:5],evidence_id=entry['evidence_id'],method=method,
            original_sha256=oldhash,rerun_sha256=newhash,match='yes' if matched else 'no',detail=detail)
    except Exception as exc:
        return dict(item=entry['requirement_id'][:5],evidence_id=entry['evidence_id'],method='Replay exception',
            original_sha256=oldhash,rerun_sha256='',match='no',detail=f'{type(exc).__name__}; timed_out={timeout.is_set()}; source values omitted.')
    finally:timer.cancel()


def run(p):
    write_csv(OUT/'coverage_before_verification.csv',p.coverage,FIELDS['coverage_matrix'])
    checks=[]
    def check(name,passed,detail=''):
        checks.append(dict(check=name,passed=bool(passed),detail=detail))
        write_csv(OUT/'validation_checks.csv',checks,['check','passed','detail'])
    check('coverage_has_39_unique_rows',len(p.coverage)==39 and len({r['requirement_id'] for r in p.coverage})==39)
    allowed={'Established','Supported','Inconclusive','Contradicted','Not testable','Not done'}
    check('no_unfinished_statuses',all(r['status'] in allowed for r in p.coverage))
    check('evidence_for_all_completed_rows',all(r['evidence_ids'] or r['status']=='Not done' for r in p.coverage))
    check('no_duplicate_evidence_ids',len(p.evidence)==len({r['evidence_id'] for r in p.evidence}))
    # The ventilation counterexample is a derived per-minute table, not a source-row extract.
    for e in p.evidence:
        if e['result_file'].endswith('s2_02_f_counterexamples.csv'):
            e['evidence_type']='query';e['extract_note']='Derived per-minute comparison, capped at 200 rows; not a raw event extract.'
    entries={e['evidence_id']:e for e in p.evidence}
    for row in p.coverage:
        check('coverage_links_'+row['requirement_id'],all(e in entries for e in row['evidence_ids'].split(';') if e))
    for e in p.evidence:
        path=ROOT/e['result_file'];query=ROOT/e['query_or_script']
        check('result_hash_'+e['evidence_id'],path.exists() and sha(path)==e['result_sha256'])
        check('query_exists_'+e['evidence_id'],query.exists())
        if e['evidence_type']=='extract':
            check('extract_limit_'+e['evidence_id'],int(e['result_row_count'])<=200)
            permitted={'instant','systeem','tag_code','tag_dubbel','zone','object','melding','klasse','richting','prioklasse','treinnummer','source_file','file_row_number'}
            with path.open(encoding='utf-8-sig',newline='') as f:columns=next(csv.reader(f))
            check('extract_columns_'+e['evidence_id'],set(columns)<=permitted)
    for claim in p.claims:
        check('claim_links_'+claim['claim_id'],bool(claim['evidence_ids']) and all(e in entries for e in claim['evidence_ids'].split(';') if e))
    source=[]
    for entry in json.loads((OUT/'source_manifest.json').read_text(encoding='utf-8')):
        actual=sha(ROOT/entry['path']);source.append(dict(path=entry['path'],unchanged=actual==entry['sha256']))
    check('approved_source_hashes_unchanged',all(x['unchanged'] for x in source),len(source))
    check('approved_source_metadata_unchanged',p.source_snapshot()==json.loads((OUT/'source_snapshot_before.json').read_text(encoding='utf-8')))
    (OUT/'source_integrity.json').write_text(json.dumps(dict(unchanged=all(x['unchanged'] for x in source),files=source),indent=2),encoding='utf-8')

    overlaps=read_csv(OUT/'s2_03_b_overlap.csv')
    expected={}
    for dataset in ['logbook','testhistorie']:
        expected[dataset]=sum(int(r['rows']) for r in read_csv(OUT/f's2_01_a_priority_crosstab_{dataset}.csv') if '2026-06'<=r['month']<='2026-09')
    for mode,tol in sorted({(r['key_handling'],r['tolerance_s']) for r in overlaps}):
        rows=[r for r in overlaps if r['key_handling']==mode and r['tolerance_s']==tol]
        for dataset in ['logbook','testhistorie']:
            actual=sum(int(r[dataset+'_only'])+int(r['matched_'+dataset+'_rows']) for r in rows)
            check(f'overlap_conservation_{mode}_{tol}_{dataset}',actual==expected[dataset],f'{actual} versus {expected[dataset]}')
    for row in read_csv(OUT/'s2_04_d_backup_matching.csv'):
        check('backup_balance_'+row['tolerance_s']+'_'+row['system_code'],int(row['primary'])==int(row['matched'])+int(row['primary_only']) and int(row['backup'])==int(row['matched'])+int(row['backup_only']))
    proto=OUT/'s2_04_g_prototype_episodes.parquet'
    check('prototype_summary_rows',pq.ParquetFile(proto).metadata.num_rows==sum(int(r['episodes']) for r in read_csv(OUT/'s2_04_g_summary.csv')))
    priority=read_csv(OUT/'s2_01_e_prio5_8_summary.csv')
    check('rare_priority_extract_complete',sum(int(r['rows']) for r in priority)==len(read_csv(OUT/'s2_01_e_prio5_8_rows.csv')))
    aggregation=read_csv(OUT/'s2_05_a_minavgmax_check.csv')
    check('measurement_key_uniqueness_checked',all('duplicate_stream_row_excess' in r for r in aggregation))
    if any(int(r.get('duplicate_stream_row_excess') or 0)>0 for r in aggregation):
        affected=next(r for r in p.coverage if r['requirement_id']=='S2-05.c')
        affected.update(status='Inconclusive',confidence='low',manual_verification='Duplicate stream rows can conceal partially missing streams; inspect the per-signal key counts before accepting uniform-gap conclusions.')
    write_csv(OUT/'manual_verification.csv',[
        dict(requirement_id=r['requirement_id'],what_to_check=r['manual_verification'] or 'Review the saved evidence and its stated assumptions.',
             file=r['output_artifacts'],expected_result='Reproduce the registered statistics and source-row identities; confirm the domain interpretation before treating a supported proposal as authoritative.')
        for r in p.coverage if r['status'] in {'Supported','Inconclusive'} or r['confidence']=='low'],FIELDS['manual_verification'])
    # Validate all files written by this task, while allowing retained Stage 1 artifacts.
    written=list(SCRIPTS.rglob('*.py'))+list(SCRIPTS.rglob('*.md'))+[ROOT/'CLAUDE.md']
    check('no_em_dashes_in_written_code_or_guidance',all('\u2014' not in f.read_text(encoding='utf-8-sig') for f in written if f.exists()))
    check('stage2_output_is_git_ignored',subprocess.run(['git','check-ignore',str(OUT)],cwd=ROOT,capture_output=True).returncode==0)
    p.checkpoint()

    rng=random.Random(42);selected=[]
    for item in ORDER:
        candidates=sorted([e for e in p.evidence if e['requirement_id'].startswith(item) and
            e['evidence_type'] in {'query','table','extract'} and Path(e['result_file']).suffix in {'.csv','.parquet'}],key=lambda e:e['evidence_id'])
        assert len(candidates)>=3,f'Insufficient reproducible evidence for {item}'
        selected.extend(rng.sample(candidates,3))
    write_csv(OUT/'verification_selection.csv',[dict(item=e['requirement_id'][:5],evidence_id=e['evidence_id'],query=e['query_or_script']) for e in selected])
    replay_log=[]
    for i,e in enumerate(selected,1):
        print(f'Replay {i}/18: {e["evidence_id"]}',flush=True)
        result=replay(p,e);replay_log.append(result)
        write_csv(OUT/'verification_log.csv',replay_log,FIELDS['verification_log'])
        print(f'Replay result: {result["match"]}',flush=True)
        if result['match']=='no':
            row=next(r for r in p.coverage if r['requirement_id']==e['requirement_id'])
            row.update(status='Inconclusive',confidence='low',manual_verification='Evidence replay mismatch: '+result['detail'])
            p.checkpoint()
    check('eighteen_seed42_replays',len(replay_log)==18)
    check('all_replays_match',all(r['match']=='yes' for r in replay_log))
    write_csv(OUT/'manual_verification.csv',[
        dict(requirement_id=r['requirement_id'],what_to_check=r['manual_verification'] or 'Review registered evidence and stated assumptions.',
             file=r['output_artifacts'],expected_result='Reproduce registered counts and source-row identities, then confirm the domain interpretation before accepting a supported proposal.')
        for r in p.coverage if r['status'] in {'Supported','Inconclusive'} or r['confidence']=='low'],FIELDS['manual_verification'])
    result=dict(passed=all(c['passed'] for c in checks),checks=len(checks),failed=[c for c in checks if not c['passed']],
        replay_count=len(replay_log),replay_mismatches=[r['evidence_id'] for r in replay_log if r['match']=='no'])
    (OUT/'validation.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    write_csv(OUT/'artifact_manifest.csv',[dict(path=relative(f),size_bytes=f.stat().st_size,sha256=sha(f))
        for f in sorted(OUT.iterdir()) if f.is_file() and f.name!='artifact_manifest.csv'])
    print(json.dumps(result),flush=True)
    if not result['passed']:raise RuntimeError('Stage 2 verification has failed checks; inspect validation.json before publishing.')


def resolve_numeric_flags(p):
    """Recompare existing, hash-verified replay outputs after a comparator fix.

    This does not replace source results or manufacture another query execution.
    The original replay log is preserved and every resolution remains explicit.
    """
    log=read_csv(OUT/'verification_log.csv')
    original_log=OUT/'verification_initial_log.csv'
    if not original_log.exists():original_log.write_bytes((OUT/'verification_log.csv').read_bytes())
    entries={e['evidence_id']:e for e in p.evidence}
    resolutions=[]
    for row in log:
        if row['match']!='no' or row['method']!='Canonical values and row counts':continue
        entry=entries[row['evidence_id']]
        source=ROOT/entry['result_file'];target=OUT/'tmp'/('verification_'+entry['evidence_id']+source.suffix)
        assert sha(source)==row['original_sha256']==entry['result_sha256'],'Original result changed.'
        assert sha(target)==row['rerun_sha256'],'Stored replay output changed.'
        equal,detail=csv_semantically_equal(source,target)
        if equal:
            resolutions.append(dict(evidence_id=row['evidence_id'],initial_match='no',resolved_match='yes',
                original_sha256=row['original_sha256'],rerun_sha256=row['rerun_sha256'],
                reason='Rounded-string equality can cross a rounding boundary despite an acceptable numeric difference. '+detail))
            row.update(match='yes',method='Exact identifiers plus elementwise numeric aggregate comparison',
                detail='Initial rounded-string comparison flag resolved against the same saved replay output. '+detail)
    write_csv(OUT/'verification_resolutions.csv',resolutions,
        ['evidence_id','initial_match','resolved_match','original_sha256','rerun_sha256','reason'])
    write_csv(OUT/'verification_log.csv',log,FIELDS['verification_log'])
    baseline={r['requirement_id']:r for r in read_csv(OUT/'coverage_before_verification.csv')}
    resolved_requirements={entries[r['evidence_id']]['requirement_id'] for r in resolutions}
    for req in resolved_requirements:
        unresolved=any(r['match']=='no' and entries[r['evidence_id']]['requirement_id']==req for r in log)
        if not unresolved:
            row=next(r for r in p.coverage if r['requirement_id']==req)
            for field in ['status','confidence','manual_verification']:row[field]=baseline[req][field]
    p.checkpoint()
    checks=read_csv(OUT/'validation_checks.csv')
    for c in checks:
        c['passed']=c['passed'].lower()=='true'
        if c['check']=='all_replays_match':
            c['passed']=all(r['match']=='yes' for r in log)
            c['detail']='Precision-only comparison flags resolved with exact keys/counts and elementwise numeric tolerance; original log retained.'
    write_csv(OUT/'validation_checks.csv',checks,['check','passed','detail'])
    result=json.loads((OUT/'validation.json').read_text(encoding='utf-8'))
    result.update(passed=all(c['passed'] for c in checks),failed=[c for c in checks if not c['passed']],
        replay_mismatches=[r['evidence_id'] for r in log if r['match']=='no'],
        initial_comparison_flags=[r['evidence_id'] for r in resolutions],
        resolution='The original 18 query executions are unchanged; only the aggregate comparison method was corrected and its prior flags remain auditable.')
    (OUT/'validation.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    write_csv(OUT/'manual_verification.csv',[
        dict(requirement_id=r['requirement_id'],what_to_check=r['manual_verification'] or 'Review registered evidence and assumptions.',
             file=r['output_artifacts'],expected_result='Reproduce the registered counts and source boundaries, and confirm the domain interpretation.')
        for r in p.coverage if r['status'] in {'Supported','Inconclusive'} or r['confidence']=='low'],FIELDS['manual_verification'])
    print(json.dumps(result))
