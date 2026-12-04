"""Local, traceable investigation utilities. Importing this module has no side effects."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

import duckdb
import openpyxl
import psutil
import pyarrow as pa

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'profile_scripts' / 'stage2'
OUT = ROOT / 'profile_output' / 'stage2'
ORDER = ['S2-01','S2-06','S2-04','S2-02','S2-03','S2-05']
FIELDS = {
    'coverage_matrix': 'requirement_id,item,requirement_text,input_files,method,output_artifacts,evidence_ids,status,confidence,manual_verification,impact_on_analysis,question_for_prorail_id'.split(','),
    'evidence_register': 'evidence_id,requirement_id,evidence_type,description,source_files,query_or_script,parameters,result_file,result_row_count,created_utc,result_sha256,extract_note'.split(','),
    'claims': 'claim_id,requirement_id,claim_text,evidence_ids,label,manual_check'.split(','),
    'assumptions': 'assumption_id,description,affects,default_value,sensitivity_evidence_id'.split(','),
    'verification_log': 'item,evidence_id,method,original_sha256,rerun_sha256,match,detail'.split(','),
    'manual_verification': 'requirement_id,what_to_check,file,expected_result'.split(',')}


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        while chunk:=f.read(2**20):h.update(chunk)
    return h.hexdigest()


def literal(value):return "'"+str(value).replace("'","''")+"'"
def identifier(value):return '"'+str(value).replace('"','""')+'"'
def relative(path):return Path(path).resolve().relative_to(ROOT).as_posix()


def write_csv(path, rows, fields=None):
    rows=list(rows)
    fields=fields or (list(rows[0]) if rows else [])
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))


def initialize():
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'tmp').mkdir(exist_ok=True)
    (SCRIPTS/'queries').mkdir(exist_ok=True)
    for name in ['AGENTS.md','CLAUDE.md']:
        template=SCRIPTS/'templates'/name
        if template.exists():
            target=OUT/(name.removesuffix('.md')+'.proposed.md') if (ROOT/name).exists() else ROOT/name
            target.write_text(template.read_text(encoding='utf-8'),encoding='utf-8')
    ignore=ROOT/'.gitignore'
    text=ignore.read_text(encoding='utf-8') if ignore.exists() else ''
    missing=[line for line in ['data/','profile_output/'] if line not in text.splitlines()]
    if missing:ignore.write_text(text.rstrip()+'\n'+'\n'.join(missing)+'\n',encoding='utf-8')
    requirements=json.loads((SCRIPTS/'requirements.json').read_text(encoding='utf-8'))
    for name,fields in FIELDS.items():
        path=OUT/(name+'.csv')
        if path.exists():continue
        rows=[]
        if name=='coverage_matrix':
            rows=[{**{k:'' for k in fields},**r,'status':'Not started','confidence':'low'} for r in requirements]
        write_csv(path,rows,fields)
    return requirements


class Investigation:
    def __init__(self, timeout=600):
        initialize()
        self.coverage=read_csv(OUT/'coverage_matrix.csv')
        self.evidence=read_csv(OUT/'evidence_register.csv')
        self.claims=read_csv(OUT/'claims.csv')
        self.assumptions=read_csv(OUT/'assumptions.csv')
        self.timeout=timeout
        self.connection=duckdb.connect(':memory:')
        self.current=''
        self.current_evidence=[]
        self.current_outputs=[]
        self.runtime=read_csv(OUT/'query_runtime.csv') if (OUT/'query_runtime.csv').exists() else []
        ram=psutil.virtual_memory().total
        self.settings=dict(logical_cores=os.cpu_count(),ram_bytes=ram,
            duckdb_memory_limit_bytes=int(ram*.60),duckdb_threads=os.cpu_count(),
            free_disk_bytes=shutil.disk_usage(OUT).free,temp_directory=relative(OUT/'tmp'),
            query_timeout_seconds=timeout,duckdb_version=duckdb.__version__)
        (OUT/'runtime_settings.json').write_text(json.dumps(self.settings,indent=2),encoding='utf-8')
        self.execute(f"SET memory_limit='{int(ram*.60)}B'")
        self.execute(f"SET threads={os.cpu_count()}")
        self.execute("SET TimeZone='UTC'")
        self.execute(f"SET temp_directory={literal((OUT/'tmp').as_posix())}")
        self.paths=self.discover()
        manifest=OUT/'source_manifest.json'
        if not manifest.exists():
            manifest.write_text(json.dumps([dict(path=relative(f),size_bytes=f.stat().st_size,sha256=sha(f))
                for paths in self.paths.values() for f in paths],indent=2),encoding='utf-8')
        snapshot=OUT/'source_snapshot_before.json'
        if not snapshot.exists():snapshot.write_text(json.dumps(self.source_snapshot(),indent=2),encoding='utf-8')
        self.setup_views()

    def execute(self, sql):
        result=self.connection.execute(sql)
        names=[c[0] for c in result.description] if result.description else []
        return [dict(zip(names,r)) for r in result.fetchall()]

    def discover(self):
        root=ROOT/'data'/'Data Challenge - Spoortunnel Best'
        cleaned=root/'opgeschoonde data'
        return dict(logbook=[cleaned/'logboek'/'bedrijfsvoering_plus.parquet'],
            testhistorie=[cleaned/'logboek'/'testhistorie.parquet'],
            measurements=[cleaned/'meetwaarden'/f'meetwaarden_2026-{month:02}.parquet' for month in range(6,11)],
            raw_test=[root/'niet opgeschoonde data'/'Testhistorie'/f'Weekrapport_Testhistorie_BETTL-{week:02}.parquet' for week in range(1,42)],
            raw_setpoints=[root/'niet opgeschoonde data'/'Setpoints'/f'{day}_SP_BETTL_{part}.parquet'
                for day in ['2026_08_05','2026_08_20','2026_11_01'] for part in [1,2]],
            dictionary=[root/'Signaalwoordenboek BETTL - v4.xlsx'],
            rules=[ROOT/'data'/'Prorail Q&A 1'/'Bttl - IW-OAW  overzicht - 12-11-2026.xlsx'],
            rvo=[ROOT/'data'/'Prorail Q&A 1'/'meldingenlijst-Best-DataChallenge.xlsx'])

    def parquet(self,paths,trace=False):
        names=','.join(literal(p.as_posix()) for p in paths)
        return f"read_parquet([{names}],union_by_name=true"+(',filename=true,file_row_number=true)' if trace else ')')

    def workbook(self,path,prefix,allowed=None):
        book=openpyxl.load_workbook(path,read_only=True,data_only=True)
        result={}
        for index,sheet in enumerate(book):
            if allowed is not None and sheet.title not in allowed:continue
            iterator=sheet.iter_rows(values_only=True)
            headers=[str(v).strip() if v is not None else f'column_{j}' for j,v in enumerate(next(iterator))]
            selected=list(range(len(headers)))
            if prefix=='rvo':
                permitted={'Melding','Prio','Meldingsdatum','Meldingstijd','omschijving systeem','CIC-deelsysteem'}
                selected=[j for j,h in enumerate(headers) if h in permitted or
                          re.search(r'(Faalvorm code$|Oorzaak code$|Faaloorz/cond code$|Faaloorz/cond codegroep$)',h)]
            used={};names=[]
            for j in selected:
                h=headers[j];used[h]=used.get(h,0)+1
                names.append(h if used[h]==1 else h+'_'+str(used[h]))
            records=[]
            projected=zip(*(sheet.iter_rows(min_row=2,min_col=j+1,max_col=j+1,values_only=True) for j in selected)) if prefix=='rvo' else iterator
            for row in projected:
                values=[cell[0] for cell in row] if prefix=='rvo' else [row[j] for j in selected]
                if not any(v is not None for v in values):continue
                records.append({h:None if v is None else str(v) for h,v in zip(names,values)})
            table=f'{prefix}_{index}'
            arrow=pa.Table.from_pylist(records,schema=pa.schema([(h,pa.string()) for h in names]))
            self.connection.register(table,arrow)
            result[sheet.title]=table
        book.close()
        return result

    def setup_views(self):
        self.books=self.workbook(self.paths['dictionary'][0],'dictionary',
            {'Systeemcodes','Signalenoverzicht ProRail','Logboek objecten','Logboek meldingen','Meetwaarden','Setpoints','Toelichting'})
        self.rule_books=self.workbook(self.paths['rules'][0],'rules')
        self.rvo_books=self.workbook(self.paths['rvo'][0],'rvo',{'meldingenlijst-Best'})
        self.master=self.books['Signalenoverzicht ProRail']
        self.messages=self.books['Logboek meldingen']
        self.measure_dictionary=self.books['Meetwaarden']
        self.setpoint_dictionary=self.books['Setpoints']
        self.objects=self.books['Logboek objecten']
        self.systems=self.books['Systeemcodes']
        self.rules=next(iter(self.rule_books.values()))
        self.rvo=next(iter(self.rvo_books.values()))
        self.execute("CREATE MACRO norm(s) AS lower(regexp_replace(trim(nfc_normalize(s)), '\\s+', ' ', 'g'))")
        self.execute("CREATE MACRO object_key(building,tag) AS CASE WHEN building IS NOT NULL AND tag IS NOT NULL THEN upper('*'||building||'='||regexp_replace(tag,'\\*$','')) ELSE NULL END")
        self.execute(f'''CREATE VIEW master AS SELECT "CIC-code" cic,upper(regexp_replace("CIC-code",'\\*$','')) object_key,
            "Generieke meldklasse" generic_class,"Korte omschrijving(max24)" short_description,
            "Omschrijving(max38)" description,"ObjectOmschrijving(max24)" object_description,
            "Signaal-ID" signal_id,"Locatie" location,"kilometrering" kilometre,
            "Object is gekoppeld aan PLC" plc,"Maakt gebruik van Typical" typical,
            "systeemcode (afgeleid)" system_code FROM {self.master}''')
        self.execute(f'''CREATE VIEW safe_messages AS SELECT DISTINCT norm(melding) key FROM {self.messages}
            UNION SELECT DISTINCT norm(short_description) FROM master
            UNION SELECT DISTINCT norm(description) FROM master''')
        for dataset in ['logbook','testhistorie']:
            p=self.paths[dataset]
            self.execute(f'''CREATE VIEW {dataset} AS SELECT
                CAST(tijd_lokaal AS TIMESTAMPTZ) instant,
                CAST(CAST(tijd_lokaal AS TIMESTAMPTZ) AT TIME ZONE 'Europe/Amsterdam' AS DATE) local_day,
                strftime(CAST(tijd_lokaal AS TIMESTAMPTZ) AT TIME ZONE 'Europe/Amsterdam','%Y-%m') AS month,
                systeem,tag_code,coalesce(tag_dubbel,false) tag_dubbel,zone,object,
                melding message_original,sha256(coalesce(melding,'')) message_hash,
                CASE WHEN norm(melding) IN (SELECT key FROM safe_messages) OR
                  regexp_full_match(melding,'[0-9]+ OPC') THEN left(melding,160)
                  ELSE '[suppressed category '||substr(sha256(coalesce(melding,'')),1,12)||']' END melding,
                klasse,richting,try_cast(prioklasse AS INTEGER) prioklasse,treinnummer,
                regexp_extract(tag_code,'^([A-Za-z]+)',1) system_code,tag_type,
                object_key(systeem,tag_code) object_key,
                CASE lower(richting) WHEN 'komt' THEN 1 WHEN 'gaat' THEN -1 ELSE 0 END edge,
                replace(filename,{literal(ROOT.as_posix()+'/')},'') source_file,file_row_number,
                local_day BETWEEN DATE '2026-06-01' AND DATE '2026-06-07' commissioning,
                local_day=DATE '2026-06-01' partial_first_day
                FROM {self.parquet(p,True)}''')
        self.execute(f'''CREATE VIEW reference_descriptions AS SELECT DISTINCT object_key,norm(short_description) message_key,generic_class FROM master
            UNION SELECT DISTINCT object_key,norm(description),generic_class FROM master''')
        self.execute('''CREATE VIEW mapped_classes AS SELECT object_key,message_key,
            min(generic_class) generic_class,count(DISTINCT generic_class) class_candidates
            FROM reference_descriptions WHERE message_key IS NOT NULL GROUP BY 1,2''')
        # Keep boundary and commissioning rows. No source records are dropped.
        from event_model import create_episode_views
        create_episode_views(self.execute)

    def source_snapshot(self):
        return {relative(p):dict(size_bytes=p.stat().st_size,mtime_ns=p.stat().st_mtime_ns)
                for paths in self.paths.values() for p in paths}

    def input_paths(self):
        item=self.current[:5]
        keys={'S2-01':['logbook','testhistorie','dictionary'],
              'S2-02':['logbook','dictionary','rules'],
              'S2-03':['logbook','testhistorie','dictionary'],
              'S2-04':['logbook','dictionary'],
              'S2-05':['measurements','dictionary'],
              'S2-06':['logbook','testhistorie','dictionary']}[item]
        if self.current=='S2-03.d':keys=['raw_test','testhistorie']
        if self.current=='S2-03.c':keys=['testhistorie','raw_test']
        if self.current=='S2-04.f':keys+=['rvo']
        if self.current=='S2-06.c':keys=['raw_setpoints','dictionary']
        if self.current=='S2-06.d':keys+=['rules']
        if self.current=='S2-06.e':keys+=['rvo']
        if self.current=='S2-06.f':keys+=['measurements']
        return [p for key in keys for p in self.paths[key]]

    def begin(self,requirement):
        self.current=requirement;self.current_evidence=[];self.current_outputs=[]
        self.skip_current=bool(getattr(self,'only_requirement',None) and self.only_requirement!=requirement)
        self.skip_reason='other requirement' if self.skip_current else ''
        row=next(r for r in self.coverage if r['requirement_id']==requirement)
        if getattr(self,'resume_completed',False) and not self.skip_current and row['status'] not in ('Not started','Not done'):
            self.skip_current=True;self.skip_reason='resume'
        if self.skip_current:return
        row.update(status='Not started',confidence='low',evidence_ids='',output_artifacts='',manual_verification='Requirement execution is in progress.')
        self.evidence=[e for e in self.evidence if e['requirement_id']!=requirement]
        self.claims=[c for c in self.claims if c['requirement_id']!=requirement]
        self.checkpoint()

    def query(self,name,sql,description='',parameters=None,extract=False):
        if getattr(self,'skip_current',False):
            path=OUT/name
            if self.skip_reason=='resume':
                old=next((e for e in self.evidence if e['requirement_id']==self.current and e['result_file']==relative(path)),None)
                assert old and path.exists() and sha(path)==old['result_sha256'],f'Resume result mismatch: {self.current}'
                saved=(ROOT/old['query_or_script']).read_text(encoding='utf-8').strip().rstrip(';')
                assert saved==sql.strip().rstrip(';'),f'Resume query changed; rerun {self.current} explicitly.'
                assert json.loads(old['parameters'])==(parameters or {}),f'Resume parameters changed: {self.current}'
            return read_csv(path) if path.exists() and path.suffix=='.csv' and path.stat().st_size<20_000_000 else []
        eid=f'EV-{self.current}-{len(self.current_evidence)+1:02}'
        query_path=SCRIPTS/'queries'/(eid+'.sql')
        query_path.write_text(sql.strip().rstrip(';')+';\n',encoding='utf-8')
        path=OUT/name
        started=time.perf_counter();peak=[psutil.Process().memory_info().rss];stopped=threading.Event();timed_out=threading.Event()
        def cancel():timed_out.set();self.connection.interrupt()
        def monitor():
            while not stopped.wait(.1):peak[0]=max(peak[0],psutil.Process().memory_info().rss)
        timer=threading.Timer(self.timeout,cancel);timer.daemon=True;timer.start()
        watcher=threading.Thread(target=monitor,daemon=True);watcher.start()
        try:
            if extract:sql=f'SELECT * FROM ({sql}) limited_extract LIMIT 200'
            if path.suffix=='.parquet':
                self.execute(f'COPY ({sql}) TO {literal(path.as_posix())} (FORMAT PARQUET)')
                rows=self.execute(f'SELECT count(*) n FROM read_parquet({literal(path.as_posix())})')[0]['n']
            else:
                self.execute(f'COPY ({sql}) TO {literal(path.as_posix())} (FORMAT CSV,HEADER true)')
                rows=self.execute(f'SELECT count(*) n FROM read_csv({literal(path.as_posix())},header=true,all_varchar=true)')[0]['n']
        except Exception as exc:
            error_path=OUT/(eid+'_query_failure.json')
            error_path.write_text(json.dumps(dict(evidence_id=eid,error_type=type(exc).__name__,timed_out=timed_out.is_set(),
                message='The query did not complete. No source values are retained in this error record.'),indent=2),encoding='utf-8')
            self.evidence.append(dict(evidence_id=eid,requirement_id=self.current,evidence_type='query',description='Failed full query; see error record and any registered fallback evidence',
                source_files=';'.join(relative(f) for f in self.input_paths()),query_or_script=relative(query_path),parameters=json.dumps(parameters or {}),
                result_file=relative(error_path),result_row_count=0,created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),result_sha256=sha(error_path),extract_note='No data extract; query failure metadata only.'))
            self.current_evidence.append(eid);self.current_outputs.append(relative(error_path));self.checkpoint()
            raise
        finally:
            stopped.set();timer.cancel();watcher.join()
            self.runtime.append(dict(evidence_id=eid,seconds=round(time.perf_counter()-started,3),peak_process_rss_mb=round(peak[0]/2**20,1),timed_out=timed_out.is_set()))
            write_csv(OUT/'query_runtime.csv',self.runtime)
        entry=dict(evidence_id=eid,requirement_id=self.current,evidence_type='extract' if extract else 'query',
            description=description or name,source_files=';'.join(relative(p) for p in self.input_paths()),
            query_or_script=relative(query_path),parameters=json.dumps(parameters or {},sort_keys=True),
            result_file=relative(path),result_row_count=rows,created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
            result_sha256=sha(path),extract_note='Cleaned structured fields only; at most 200 rows.' if extract else 'Derived aggregate or episode result; not a raw evidence extract.')
        self.evidence.append(entry);self.current_evidence.append(eid);self.current_outputs.append(relative(path))
        self.checkpoint()
        print(f'{eid}: {rows} result rows, {self.runtime[-1]["seconds"]} s',flush=True)
        return read_csv(path) if path.suffix=='.csv' and rows<100000 else []

    def document(self,name,text,description):
        if getattr(self,'skip_current',False):
            if self.skip_reason=='resume':assert (OUT/name).read_text(encoding='utf-8')==text.rstrip()+'\n',f'Resume document changed: {self.current}'
            return ''
        eid=f'EV-{self.current}-{len(self.current_evidence)+1:02}'
        path=OUT/name;path.write_text(text.rstrip()+'\n',encoding='utf-8')
        wrapper=SCRIPTS/'queries'/(eid+'.py')
        wrapper.write_text('"""Document evidence verification: verify its recorded SHA-256 and source references."""\n',encoding='utf-8')
        self.evidence.append(dict(evidence_id=eid,requirement_id=self.current,evidence_type='document',description=description,
            source_files='Source specification and registered query evidence',query_or_script=relative(wrapper),parameters='{}',
            result_file=relative(path),result_row_count=1,created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),result_sha256=sha(path),extract_note='No source row extract.'))
        self.current_evidence.append(eid);self.current_outputs.append(relative(path));self.checkpoint()
        return eid

    def python_result(self,name,module,function,parameters=None,description=''):
        import importlib
        producer_module=importlib.import_module(module)
        fingerprints=dict(_producer_sha256=sha(Path(producer_module.__file__)),_runtime_sha256=sha(Path(__file__)))
        if getattr(self,'skip_current',False):
            path=OUT/name
            if self.skip_reason=='resume':
                old=next((e for e in self.evidence if e['requirement_id']==self.current and e['result_file']==relative(path)),None)
                assert old and path.exists() and sha(path)==old['result_sha256'],f'Resume result mismatch: {self.current}'
                saved=json.loads(old['parameters'])
                assert all(saved.get(k)==v for k,v in fingerprints.items()),f'Producer fingerprint changed or missing; rerun {self.current} explicitly.'
                assert {k:v for k,v in saved.items() if not k.startswith('_')}==(parameters or {}),f'Resume parameters changed: {self.current}'
            return read_csv(path) if path.exists() and path.stat().st_size<20_000_000 else []
        eid=f'EV-{self.current}-{len(self.current_evidence)+1:02}'
        wrapper=SCRIPTS/'queries'/(eid+'.py')
        parameters=parameters or {}
        wrapper.write_text('''"""Reproduce a streamed, structured aggregate without exporting source rows."""
import argparse,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import Investigation,write_csv
from MODULE import FUNCTION
parser=argparse.ArgumentParser()
parser.add_argument('--output',required=True)
args=parser.parse_args()
p=Investigation()
try:write_csv(args.output,FUNCTION(p,**PARAMETERS))
finally:p.close()
'''.replace('MODULE',module).replace('FUNCTION',function).replace('PARAMETERS',repr(parameters)),encoding='utf-8')
        started=time.perf_counter();stop=threading.Event();peak=[psutil.Process().memory_info().rss]
        def monitor():
            while not stop.wait(.1):peak[0]=max(peak[0],psutil.Process().memory_info().rss)
        watcher=threading.Thread(target=monitor,daemon=True);watcher.start()
        timer=threading.Timer(self.timeout,self.connection.interrupt);timer.daemon=True;timer.start()
        try:rows=getattr(importlib.import_module(module),function)(self,**parameters)
        finally:stop.set();timer.cancel();watcher.join()
        path=OUT/name;write_csv(path,rows)
        self.runtime.append(dict(evidence_id=eid,seconds=round(time.perf_counter()-started,3),peak_process_rss_mb=round(peak[0]/2**20,1),timed_out=False))
        write_csv(OUT/'query_runtime.csv',self.runtime)
        self.evidence.append(dict(evidence_id=eid,requirement_id=self.current,evidence_type='query',description=description or name,
            source_files=';'.join(relative(f) for f in self.input_paths()),query_or_script=relative(wrapper),parameters=json.dumps({**parameters,**fingerprints},sort_keys=True),
            result_file=relative(path),result_row_count=len(rows),created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),result_sha256=sha(path),extract_note='Streamed cleaned structured rows are aggregated in memory; no source row extract is written.'))
        self.current_evidence.append(eid);self.current_outputs.append(relative(path));self.checkpoint()
        print(f'{eid}: {len(rows)} result rows (streamed aggregate)',flush=True)
        return rows

    def finish(self,text,status='Established',confidence='high',label=None,method='',manual=''):
        if getattr(self,'skip_current',False):return
        label=label or ('Established' if status in {'Established','Contradicted'} else 'Supported' if status=='Supported' else 'Question')
        claim=dict(claim_id=f'C-{self.current}-01',requirement_id=self.current,claim_text=text,
            evidence_ids=';'.join(self.current_evidence),label=label,manual_check=manual)
        self.claims.append(claim)
        row=next(r for r in self.coverage if r['requirement_id']==self.current)
        row.update(input_files=';'.join(relative(p) for p in self.input_paths()),method=method or 'Saved local SQL and registered evidence',
            output_artifacts=';'.join(self.current_outputs),evidence_ids=';'.join(self.current_evidence),status=status,confidence=confidence,
            manual_verification=manual,impact_on_analysis=row['requirement_text'].split('Output')[0][:250])
        self.checkpoint()

    def assumption(self,key,description,affects,default_value,evidence=''):
        if getattr(self,'skip_current',False):return
        self.assumptions=[a for a in self.assumptions if a['assumption_id']!=key]
        self.assumptions.append(dict(assumption_id=key,description=description,affects=affects,default_value=default_value,sensitivity_evidence_id=evidence))
        self.checkpoint()

    def checkpoint(self):
        for name,rows in [('coverage_matrix',self.coverage),('evidence_register',self.evidence),('claims',self.claims),('assumptions',self.assumptions)]:
            write_csv(OUT/(name+'.csv'),rows,FIELDS[name])

    def close(self):self.connection.close()
