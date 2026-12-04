"""Render the Notion-ready investigation from registered claims and local evidence."""
from __future__ import annotations
import csv
import datetime as dt
import json
from collections import Counter,defaultdict
from pathlib import Path
from core import FIELDS,OUT,ROOT,SCRIPTS,read_csv,relative,sha,write_csv

SOURCE='<internal Notion link>'
GLOSSARY=[
 ('tube','A tunnel tube is one of the two separate railway bores described in the supplied primer.'),
 ('plc','A PLC is an industrial control computer that produces or relays equipment states.'),
 ('scada','SCADA is supervisory monitoring and control; PSI is the control-system name used in the supplied primer.'),
 ('logbook','The logbook is the control system event diary, not a manually confirmed list of physical failures.'),
 ('direction','Richting means message direction; komt marks a state beginning and gaat marks its ending in the supplied interpretation.'),
 ('priority','Prioklasse is a numeric message category whose intended meaning must be distinguished from its observed distribution. Klasse is the message category; Storing means fault, Commando command, and Terugmelding feedback.'),
 ('key','A CIC code identifies an installation object. The original systeem column contains T.nn building-part codes, while derived system_code identifies an installation family from tag_code. Typical names a reference equipment template, and kilometrering records a railway position in kilometres.'),
 ('availability','Beschikbaar means available, Beperkt beschikbaar means limited availability (BB), and Niet beschikbaar means unavailable (NB).'),
 ('iw','IW is an intervention warning to repair within 36 hours in the supplied availability ladder.'),
 ('oaw','OAW is an immediate-action level that can require closing a tube to trains in the supplied primer.'),
 ('ups','A UPS is a battery-backed power supply; drainage pumps remove collected water and ventilation fans move air.'),
 ('test','Test history is a separate recorded event stream; its name does not establish that every record represents a real test.'),
 ('commissioning','Commissioning is the initial setup and checking period, dated 1-7 June in the supplied primer before 8 June go-live.'),
 ('rvo','An RVO is a manually entered irregularity or failure ticket whose timing is not treated as a training label.'),
 ('backup','Backup PLC copies are alternate deliveries of a state; tag_dubbel preserves that physical-copy distinction.'),
 ('time','UTC identifies an instant, while Amsterdam wall-clock times can repeat during the October clock change.'),
 ('episode','An episode is a reconstructed interval between a state beginning and ending, with unobserved boundaries kept explicit.'),
 ('detection','Train detection records train-presence states; CSA is the installation code used for that family in the supplied dictionary.'),
 ('tsd','A TSD section is a named train-detection section in these measurements; this investigation does not infer its physical boundaries.'),
 ('sentinel','A candidate sentinel is a repeated or extreme value being investigated as a possible placeholder, not an established invalid reading.'),
 ('deadline','The supplied second Q&A deadline is 19 November 2026 at 11:00 Europe/Amsterdam.')]

QUESTIONS=[
 ('Q1','S2-01.c;S2-01.d;S2-01.e;S2-01.f','What do priorities 0, 5 and 8 mean, and is the priority mapping different for komt and gaat messages?','Needed before interpreting numeric priorities as failure labels.'),
 ('Q2','S2-01.g;S2-04.a','Which priority, class and message combinations should count as a physical failure, and how should planned suppression or blocking be separated?','Determines the event population used by future failure metrics.'),
 ('Q3','S2-02.a;S2-02.e;S2-02.f','Which indicator channel represents the ventilation rule, and exactly when does the 36-hour timer start, reset and progress to closure?','Needed to distinguish a reproducible rule from a tube-wide proxy.'),
 ('Q4','S2-04.b;S2-04.c;S2-04.e','Do repeated starts mean a new event or repeated logging, and what order should be used for simultaneous starts and ends?','Controls episode counts, durations and censored boundaries.'),
 ('Q5','S2-04.d;S2-06.c','What latency should be expected between primary and backup PLC copies, and which name differences are intentional?','Controls duplicate-copy linkage without merging distinct physical streams.'),
 ('Q6','S2-03.a;S2-03.b;S2-03.c;S2-03.d;S2-03.e','What generated test history, which cleaning filters were applied, and should it duplicate or complement the operational logbook?','Needed for test/compliance coverage and avoiding double counting.'),
 ('Q7','S2-05.b;S2-05.c','Were historical measurements acquired every minute or expanded from fifteen-minute values, and why are regular clock slots absent?','Determines effective resolution and appropriate future resampling.'),
 ('Q8','S2-05.d;S2-05.e;S2-05.g;S2-05.h','Which signal-specific values are invalid placeholders, and can you confirm the units and scale factors for cosine phi and wind speed?','Needed before excluding sentinel candidates or enforcing physical ranges.'),
 ('Q9','S2-06.a;S2-06.b;S2-06.d;S2-06.f','Which reference list is authoritative for unmatched keys and multi-valued location, PLC and typical attributes?','Needed for a reliable asset dimension and installation grouping.'),
 ('Q10','S2-04.f;S2-06.e','Which structured RVO timestamp and system code are authoritative, including EK* and nvt, and how should missing ticket times be treated?','Needed for informative impact linkage without treating manual timing as ground truth.')]


def table(rows,fields):
    lines=['| '+' | '.join(fields)+' |','| '+' | '.join('---' for _ in fields)+' |']
    for row in rows:
        lines.append('| '+' | '.join(str(row.get(k,'')).replace('|','\\|').replace('\n',' ') for k in fields)+' |')
    return '\n'.join(lines)


def claim_line(claim):
    ids=claim['evidence_ids'].split(';')
    shown=ids if len(ids)<=3 else [ids[0],ids[-1]]
    prefix=f'[{claim["claim_id"]} | {claim["label"]} | '+', '.join(shown)+'] '
    import re
    sentences=re.split(r'(?<=[.!?])\s+(?=[A-Z])',claim['claim_text'])
    return ' '.join(prefix+s for s in sentences)


def enrich(coverage,evidence,claims):
    # Document-only evidence does not alter the population of query replays.
    context_path=OUT/'domain_context.md'
    context_path.write_text('# Supplied domain context\n\nSource: '+SOURCE+'\n\n'+
        '\n\n'.join(text for _,text in GLOSSARY)+'\n',encoding='utf-8')
    existing=next((e for e in evidence if e['result_file']==relative(context_path)),None)
    if existing:eid=existing['evidence_id'];existing['result_sha256']=sha(context_path)
    else:
        numbers=[int(e['evidence_id'].rsplit('-',1)[1]) for e in evidence if e['requirement_id']=='S2-01.a']
        eid='EV-S2-01.a-'+f'{max(numbers,default=0)+1:02}'
        wrapper=SCRIPTS/'queries'/(eid+'.py')
        wrapper.write_text('"""Document evidence: supplied Stage 2 primer and plain-language terminology."""\n',encoding='utf-8')
        evidence.append(dict(evidence_id=eid,requirement_id='S2-01.a',evidence_type='document',
            description='Domain primer supplied in the Stage 2 specification; dictionary overrides are retained as open interpretation checks.',
            source_files=SOURCE,query_or_script=relative(wrapper),parameters='{}',result_file=relative(context_path),
            result_row_count=len(GLOSSARY),created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),result_sha256=sha(context_path),extract_note='No data extract.'))
    first=next(r for r in coverage if r['requirement_id']=='S2-01.a')
    if eid not in first['evidence_ids'].split(';'):first['evidence_ids']+=';'+eid
    if relative(context_path) not in first['output_artifacts'].split(';'):first['output_artifacts']+=';'+relative(context_path)
    glossary_ids={f'C-S2-01.a-{i:02}' for i in range(70,70+len(GLOSSARY))}
    claims=[c for c in claims if c['claim_id'] not in glossary_ids]
    glossary={}
    for i,(term,text) in enumerate(GLOSSARY,70):
        cid=f'C-S2-01.a-{i:02}'
        record=dict(claim_id=cid,requirement_id='S2-01.a',claim_text=text,evidence_ids=eid,label='Established',manual_check='Dictionary terminology overrides the supplied primer where they conflict.')
        glossary[term]=record;claims.append(record)
    # Quantitative highlights cite existing primary evidence, not unregistered leads.
    quantitative=[]
    def add(req,number,text,highlight=True):
        cid=f'C-{req}-{number:02}';old=next((c for c in claims if c['claim_id']==cid),None)
        claim=dict(claim_id=cid,requirement_id=req,claim_text=text,
            evidence_ids=next(r['evidence_ids'] for r in coverage if r['requirement_id']==req),label='Established',manual_check='Recompute from the named registered result.')
        if old:claims.remove(old)
        claims.append(claim)
        if highlight:quantitative.append(claim)
    matches=read_csv(OUT/'s2_06_a_logbook_match.csv')
    r=next(r for r in matches if r['dataset']=='logbook' and r['handling']=='logical_backup_stripped')
    add('S2-06.a',2,f"The full master list matches {r['matched_keys']} of {r['eligible_distinct_keys']} eligible logical logbook keys ({float(r['distinct_key_match_pct']):.2f}%), with {float(r['row_weighted_match_pct']):.2f}% row-weighted coverage including unkeyed rows in the denominator.")
    mapping=read_csv(OUT/'s2_01_c_mapping_coverage.csv')
    r=next(r for r in mapping if r['scope']=='non_train_rows')
    add('S2-01.c',2,f"Exact normalized object-and-description mapping covers {float(r['mapped_row_pct']):.2f}% of non-train logbook rows; the registered agreement matrix contains counterexamples to the proposed one-to-one priority map.")
    rules=read_csv(OUT/'s2_04_c_rule_comparison.csv')
    counts={rule:sum(int(r['episodes']) for r in rules if r['rule']==rule) for rule in ['R1','R2','R3']}
    add('S2-04.c',2,f"The candidate rules produce {counts['R1']:,} R1 episodes, {counts['R2']:,} R2 episodes and {counts['R3']:,} R3 episodes across the observed logbook, before any authoritative failure definition is selected.")
    loss=read_csv(OUT/'s2_03_d_cleaning_loss.csv')
    raw=sum(int(r['raw_rows']) for r in loss);clean=sum(int(r['cleaned_rows']) for r in loss)
    add('S2-03.d',2,f"Raw weekly test history contains {raw:,} rows and cleaned test history contains {clean:,}, a difference of {raw-clean:,} rows ({100*(raw-clean)/raw:.2f}%); structural aggregates alone do not prove which exact cleaning filters produced that difference.")
    missing=read_csv(OUT/'s2_05_c_missing_slots.csv')
    early=[r for r in missing if r['month'] in {'2026-06','2026-07','2026-08'}]
    add('S2-05.c',2,f"The complete June-August minute-grid check finds {len(early)} missing instants, of which {sum(r['all_streams_missing']=='true' for r in early)} have zero rows across every expected signal/aggregation stream.")
    assets=read_csv(OUT/'s2_06_f_asset_dimension_draft.csv')
    complete=sum(r['complete_unique_attributes']=='true' for r in assets)
    add('S2-06.f',2,f'The draft contains {len(assets)} logical object keys; {complete} have exactly one non-null location, kilometre, PLC and typical value for every required attribute.',False)
    nulls=read_csv(OUT/'s2_05_e_nulls.csv')
    add('S2-05.e',2,f"Monthly null-run evidence accounts for {sum(int(r['null_rows']) for r in nulls):,} null measurement rows; its run lengths count stored observations rather than assuming that absent timestamps were null.",False)
    cadence=read_csv(OUT/'s2_05_b_summary.csv')
    rates={}
    for label,months in [('June-August',{'2026-06','2026-07','2026-08'}),('September',{'2026-09'})]:
        per_band=[]
        for band in sorted({r['tolerance_fraction'] for r in cadence}):
            relevant=[r for r in cadence if r['month'] in months and r['tolerance_fraction']==band and
                      not r['effective_update_class'].startswith(('constant','no finite'))]
            denominator=sum(int(r['signal_days']) for r in relevant)
            numerator=sum(int(r['signal_days']) for r in relevant if r['effective_update_class']=='about fifteen minutes')
            if denominator:per_band.append(100*numerator/denominator)
        rates[label]=(min(per_band),max(per_band)) if per_band else (0,0)
    a,b=rates['June-August'],rates['September']
    add('S2-05.b',2,f"Across the tested tolerance bands, {a[0]:.2f}-{a[1]:.2f}% of changing sampled signal/aggregation/day cases in June-August and {b[0]:.2f}-{b[1]:.2f}% in September are classified around fifteen-minute value changes; this is observed change behavior, not proof of acquisition frequency.",False)
    return glossary,quantitative,claims


def render():
    coverage=read_csv(OUT/'coverage_matrix.csv');evidence=read_csv(OUT/'evidence_register.csv');claims=read_csv(OUT/'claims.csv')
    assert len(coverage)==39 and all(r['status']!='Not started' for r in coverage),'Complete all requirements or explicitly record why they were not done before rendering.'
    glossary,highlights,claims=enrich(coverage,evidence,claims)
    for qid,requirements,question,why in QUESTIONS:
        reqs=requirements.split(';')
        for row in coverage:
            if row['requirement_id'] in reqs:
                existing=set(filter(None,row['question_for_prorail_id'].split(';')));existing.add(qid);row['question_for_prorail_id']=';'.join(sorted(existing))
    write_csv(OUT/'coverage_matrix.csv',coverage,FIELDS['coverage_matrix'])
    write_csv(OUT/'evidence_register.csv',evidence,FIELDS['evidence_register'])
    write_csv(OUT/'claims.csv',claims,FIELDS['claims'])
    status_counts=Counter(r['status'] for r in coverage)
    (OUT/'status_counts.json').write_text(json.dumps(dict(status_counts),indent=2),encoding='utf-8')
    parts=['## 1. Summary','']
    groups=[['tube'],['plc','scada'],['logbook','direction','priority'],['key'],['availability'],['iw','oaw'],
            ['ups','detection','tsd'],['test','commissioning'],['rvo'],['backup','time','episode','sentinel']]
    for group in groups:parts.append('- '+' '.join(claim_line(glossary[t]) for t in group))
    parts += ['- '+claim_line(c) for c in highlights]
    parts+=['','## 2. Full coverage matrix','','Status counts','',table([dict(status=k,requirements=v) for k,v in sorted(status_counts.items())],['status','requirements']),'']
    compact=[]
    for row in coverage:
        display=dict(row)
        for field in ['input_files','output_artifacts']:
            values=[Path(v).name for v in row[field].split(';') if v]
            display[field]='; '.join(values)
        display['evidence_ids']=row['evidence_ids'].replace(';',', ')
        compact.append(display)
    parts += [table(compact,FIELDS['coverage_matrix']),'','Complete paths: `profile_output/stage2/coverage_matrix.csv`.','',
        '## 3. Decisions and assumptions','',
        '- Approved scope: S2-01 through S2-06; cleaned data and explicitly scoped raw structural/name checks.',
        '- Full observation window; commissioning and partial first-day flags retained.',
        '- Source files remain read-only; local extracts are bounded; no prediction model, causal claim or source cleaning.',
        '- Parameter comparisons remain proposals; R1 is the explicitly marked prototype default.',
        '- Later user instruction permits small implementation commits and pushes; generated evidence remains local.','',
        table(read_csv(OUT/'assumptions.csv'),FIELDS['assumptions']),'','## 4. Findings by item','']
    for item in ['S2-01','S2-02','S2-03','S2-04','S2-05','S2-06']:
        parts+=['### '+item,'']
        for c in claims:
            if c['requirement_id'].startswith(item) and c['label']!='Hypothesis' and int(c['claim_id'].rsplit('-',1)[1])<10:
                parts.append('- '+claim_line(c))
        parts.append('')
    parts+=['## 5. Hypotheses and proposals','']
    parts+=['- Hypothesis/proposal: '+claim_line(c) for c in claims if c['label']=='Hypothesis']
    parts+=['','## 6. Questions for ProRail','',claim_line(glossary['deadline']),'']
    parts.append(table([dict(priority=i,question_id=qid,requirement_ids=reqs,question=question,why_it_matters=why)
        for i,(qid,reqs,question,why) in enumerate(QUESTIONS,1)],['priority','question_id','requirement_ids','question','why_it_matters']))
    manual=read_csv(OUT/'manual_verification.csv') if (OUT/'manual_verification.csv').exists() else [
        dict(requirement_id=r['requirement_id'],what_to_check=r['manual_verification'],file=r['output_artifacts'],expected_result='Review registered results and stated assumptions.')
        for r in coverage if r['status'] in {'Supported','Inconclusive'} or r['confidence']=='low']
    parts+=['','## 7. Manual verification','',table([{**r,'file':'; '.join(Path(f).name for f in r['file'].split(';')[:2])} for r in manual],FIELDS['manual_verification']),
        '','Complete checklist: `profile_output/stage2/manual_verification.csv`.','','## 8. Verification pass','']
    verifications=read_csv(OUT/'verification_log.csv')
    parts.append(table(verifications,FIELDS['verification_log']))
    if (OUT/'validation.json').exists():
        validation=json.loads((OUT/'validation.json').read_text(encoding='utf-8'))
        parts+=['',table([dict(check='validation checks',value=validation['checks']),dict(check='overall pass',value=validation['passed']),
                         dict(check='replay mismatches',value=', '.join(validation['replay_mismatches']) or 'none')],['check','value'])]
        if validation.get('initial_comparison_flags'):
            parts+=['',table([dict(evidence_id=e,initial_flag='rounded-string comparison',resolution='Exact keys/counts match; elementwise numeric comparison passed; original log preserved')
                for e in validation['initial_comparison_flags']],['evidence_id','initial_flag','resolution']),
                '', 'Audit paths: `verification_initial_log.csv`, `verification_resolutions.csv`.']
    settings=json.loads((OUT/'runtime_settings.json').read_text(encoding='utf-8'))
    parts+=['','Runtime settings','',table([dict(setting=k,value=v) for k,v in settings.items()],['setting','value']),
        '','## 9. Evidence register and local paths','']
    key_evidence=[]
    for r in coverage:
        ids=r['evidence_ids'].split(';')
        e=next(e for e in evidence if e['evidence_id']==ids[-1])
        key_evidence.append({k:e[k] for k in ['evidence_id','requirement_id','evidence_type','description','result_file','result_row_count','result_sha256']})
    parts.append(table(key_evidence,['evidence_id','requirement_id','evidence_type','description','result_file','result_row_count','result_sha256']))
    parts+=['','- Tracking: `coverage_matrix.csv`, `evidence_register.csv`, `claims.csv`, `assumptions.csv`, `verification_log.csv`, `manual_verification.csv`.',
        '- All tracking and result files: `profile_output/stage2/`.',
        '- Source integrity and result hashes: `source_manifest.json`, `source_integrity.json`, `artifact_manifest.csv`.',
        '- Query runtime and memory: `query_runtime.csv`; query scripts: `profile_scripts/stage2/queries/`.',
        '- Rerun commands: `profile_scripts/stage2/README.md`.',
        '- Proposed guidance: `profile_output/stage2/AGENTS.proposed.md`; existing root guidance remains preserved.',
        '- Prototype episodes: `s2_04_g_prototype_episodes.parquet` (local only).']
    text='\n'.join(parts).replace('\u2014',',').rstrip()+'\n'
    assert '\u2014' not in text
    assert all(c['evidence_ids'] for c in claims)
    (OUT/'notion_page.md').write_text(text,encoding='utf-8')
    (OUT/'stage2_report.md').write_text(text,encoding='utf-8')
    write_csv(OUT/'artifact_manifest.csv',[dict(path=relative(f),size_bytes=f.stat().st_size,sha256=sha(f))
        for f in sorted(OUT.iterdir()) if f.is_file() and f.name!='artifact_manifest.csv'])
    print(json.dumps(dict(requirements=len(coverage),status_counts=dict(status_counts),report_characters=len(text),report_lines=len(text.splitlines()))))
