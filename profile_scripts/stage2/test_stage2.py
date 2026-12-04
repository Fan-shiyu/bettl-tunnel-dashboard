"""Synthetic tests for the production episode views; no challenge data is used."""
import datetime as dt
import unittest
import tempfile
from pathlib import Path
import duckdb
import pyarrow as pa
from types import SimpleNamespace
from event_model import create_episode_views


class EpisodeRules(unittest.TestCase):
    def build(self,events):
        self.c=duckdb.connect(':memory:')
        rows=[]
        for i,(seconds,edge,backup) in enumerate(events):
            instant=dt.datetime(2026,10,24,23,tzinfo=dt.timezone.utc)+dt.timedelta(seconds=seconds)
            rows.append(dict(instant=instant,local_day=instant.date(),month='2026-10',systeem='T.10',
                tag_code='JPA600-JP003',tag_dubbel=backup,zone='tube1',object='pump',melding='Storing',
                message_hash='failure',klasse='Storing',richting='komt' if edge==1 else 'gaat',
                prioklasse=4,system_code='JPA',object_key='*T.10=JPA600-JP003',edge=edge,source_file='synthetic',file_row_number=i))
        self.c.register('logbook',pa.Table.from_pylist(rows))
        create_episode_views(lambda sql:self.c.execute(sql).fetchall())

    def tearDown(self):
        if hasattr(self,'c'):self.c.close()

    def test_rules_keep_first_restart_and_keep_latest(self):
        self.build([(0,1,False),(10,1,False),(30,-1,False)])
        result=self.c.execute('SELECT rule,epoch(end_utc-start_utc) FROM episodes ORDER BY rule,start_utc').fetchall()
        self.assertEqual(result,[('R1',30.0),('R2',10.0),('R2',20.0),('R3',20.0)])

    def test_orphan_end_discarded_and_open_end_retained(self):
        self.build([(0,-1,False),(10,1,False)])
        result=self.c.execute('SELECT rule,end_utc FROM episodes ORDER BY rule').fetchall()
        self.assertEqual(result,[('R1',None),('R2',None),('R3',None)])

    def test_backups_never_share_state(self):
        self.build([(0,1,False),(5,1,True),(10,-1,False),(25,-1,True)])
        self.assertEqual(self.c.execute("SELECT tag_dubbel,epoch(end_utc-start_utc) FROM episodes WHERE rule='R1' ORDER BY tag_dubbel").fetchall(),[(False,10.0),(True,20.0)])

    def test_dst_instant_duration_and_equal_time_edges(self):
        self.build([(0,1,False),(3600,-1,False),(3600,1,False),(3620,-1,False)])
        self.assertEqual(self.c.execute("SELECT epoch(end_utc-start_utc) FROM episodes WHERE rule='R1' ORDER BY start_utc").fetchall(),[(3600.0,),(20.0,)])

    def test_filtered_episode_views_preserve_rule_results(self):
        self.build([(0,1,False),(20,-1,False)])
        create_episode_views(lambda sql:self.c.execute(sql).fetchall(),'logbook','limited_')
        self.assertEqual(self.c.execute("SELECT epoch(end_utc-start_utc) FROM limited_episodes WHERE rule='R1'").fetchall(),[(20.0,)])

    def test_backup_tolerance_sensitivity_and_conservation(self):
        from episodes import backup_compute
        self.build([(0,1,False),(20,1,True),(100,-1,False),(120,-1,True)])
        rows=backup_compute(SimpleNamespace(connection=self.c,timeout=30))
        by_tolerance={r['tolerance_s']:r for r in rows}
        self.assertEqual(by_tolerance[10]['matched'],0)
        self.assertEqual(by_tolerance[60]['matched'],2)
        self.assertEqual(by_tolerance[300]['matched'],2)
        for r in rows:
            self.assertEqual(r['primary'],r['matched']+r['primary_only'])
            self.assertEqual(r['backup'],r['matched']+r['backup_only'])


class MeasurementQueries(unittest.TestCase):
    def test_monthly_queries_on_synthetic_values(self):
        import measurements
        from core import OUT,read_csv
        root=OUT/'tmp';root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as directory:
            target=Path(directory).resolve()
            self.assertTrue(target.is_relative_to(root.resolve()))
            c=duckdb.connect(':memory:')
            c.execute("SET TimeZone='UTC'")
            c.execute("CREATE MACRO norm(s) AS lower(trim(s))")
            rows=[]
            start=dt.datetime(2026,6,10,tzinfo=dt.timezone.utc)
            for i,value in enumerate([50.0,50.0,None,9999.0,49.0]):
                for agg,delta in [('Min',-1),('Average',0),('Max',1),('Value',0)]:
                    rows.append(dict(name='frequency',aggregation=agg,unit='Hz',value=None if value is None else value+delta,instant=start+dt.timedelta(minutes=i)))
            c.register('synthetic',pa.Table.from_pylist(rows))
            c.register('dictionary',pa.Table.from_pylist([dict(Naam='frequency',signaalgroep='stroom')]))
            old_out,old_projection=measurements.OUT,measurements.projection
            measurements.OUT=target
            measurements.projection=lambda *args,**kwargs:'SELECT name,aggregation,unit,value,instant FROM synthetic'
            class Fixture:
                current_evidence=[]
                evidence=[dict(requirement_id=f'S2-05.{letter}',evidence_id=f'EV-S2-05.{letter}-01') for letter in 'abcdefg']
                paths={'measurements':[Path('meetwaarden_2026-06.parquet')]}
                measure_dictionary='dictionary'
                def begin(self,*args):pass
                def assumption(self,*args):pass
                def finish(self,*args,**kwargs):pass
                def document(self,name,text,*args):(target/name).write_text(text,encoding='utf-8')
                def query(self,name,sql,*args,**kwargs):
                    escaped=str(target/name).replace('\\','/').replace("'","''")
                    c.execute(f"COPY ({sql}) TO '{escaped}' (FORMAT CSV,HEADER true)").fetchall()
                    return read_csv(target/name)
            try:
                measurements.run(Fixture())
                nulls=read_csv(target/'s2_05_e_nulls.csv')
                self.assertEqual(sum(int(r['null_rows']) for r in nulls),4)
                cadence=read_csv(target/'s2_05_b_effective_resolution.csv')
                self.assertTrue(all(int(r['valid_value_pairs'])==2 and int(r['changed_pairs'])==1 for r in cadence))
                ranges=read_csv(target/'s2_05_g_range_check.csv')
                self.assertTrue(any(r['outside_proposed_range']=='true' for r in ranges))
            finally:
                measurements.OUT=old_out;measurements.projection=old_projection;c.close()


class StreamOverlap(unittest.TestCase):
    def test_approximate_overlap_is_one_to_one_and_null_keys_never_match(self):
        from history import overlap_compute
        c=duckdb.connect(':memory:')
        start=dt.datetime(2026,7,1,tzinfo=dt.timezone.utc)
        def event(seconds,tag='JPA600-JP003',backup=False):
            return dict(systeem='T.10',tag_code=tag,message_hash='state',klasse='actief',richting='komt',
                instant=start+dt.timedelta(seconds=seconds),month='2026-07',system_code='JPA',
                tag_dubbel=backup,local_day=start.date())
        c.register('logbook',pa.Table.from_pylist([event(0),event(1,backup=True),event(0,tag=None)]))
        c.register('testhistorie',pa.Table.from_pylist([event(.5)]))
        try:
            rows=overlap_compute(SimpleNamespace(connection=c,timeout=30))
            for mode in ['specified_key','backup_flag_retained']:
                selected=[r for r in rows if r['key_handling']==mode and r['tolerance_s']==1]
                self.assertEqual(sum(r['matched_logbook_rows'] for r in selected),1)
                self.assertEqual(sum(r['logbook_only'] for r in selected),2)
                self.assertEqual(sum(r['testhistorie_only'] for r in selected),0)
        finally:c.close()


class Reporting(unittest.TestCase):
    def test_requirement_rerun_marks_old_results_incomplete(self):
        from core import Investigation
        p=object.__new__(Investigation)
        p.coverage=[dict(requirement_id='S2-01.a',status='Established',evidence_ids='old',output_artifacts='old')]
        p.evidence=[dict(requirement_id='S2-01.a')];p.claims=[dict(requirement_id='S2-01.a')]
        p.checkpoint=lambda:None
        p.begin('S2-01.a')
        self.assertEqual(p.coverage[0]['status'],'Not started')
        self.assertEqual(p.coverage[0]['evidence_ids'],'')
        self.assertEqual(p.evidence,[])

    def test_replay_comparison_preserves_identifiers(self):
        from verify import csv_semantically_equal
        from core import OUT,write_csv
        with tempfile.TemporaryDirectory(dir=OUT/'tmp') as directory:
            target=Path(directory).resolve()
            self.assertTrue(target.is_relative_to((OUT/'tmp').resolve()))
            a,b=target/'a.csv',target/'b.csv'
            write_csv(a,[dict(ticket_id='001',rows=1,mean=1.00000000000001)])
            write_csv(b,[dict(ticket_id='001',rows=1,mean=1.00000000000002)])
            self.assertTrue(csv_semantically_equal(a,b)[0])
            write_csv(a,[dict(rule='R1',system_code='CSA',completed_duration_h=203707.00547147033)])
            write_csv(b,[dict(rule='R1',system_code='CSA',completed_duration_h=203707.00547151102)])
            self.assertTrue(csv_semantically_equal(a,b)[0])
            write_csv(a,[dict(ticket_id='001',rows=1,mean=1.00000000000001)])
            write_csv(b,[dict(ticket_id='1',rows=1,mean=1.00000000000001)])
            self.assertFalse(csv_semantically_equal(a,b)[0])

    def test_render_is_idempotent_with_complete_synthetic_coverage(self):
        import report,json
        from core import OUT,SCRIPTS,FIELDS,write_csv,read_csv
        requirements=json.loads((SCRIPTS/'requirements.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory(dir=OUT/'tmp') as directory:
            target=Path(directory).resolve()
            self.assertTrue(target.is_relative_to((OUT/'tmp').resolve()))
            script_dir=target/'scripts';(script_dir/'queries').mkdir(parents=True)
            coverage=[];evidence=[];claims=[]
            for r in requirements:
                req=r['requirement_id'];eid=f'EV-{req}-01'
                coverage.append({**{k:'' for k in FIELDS['coverage_matrix']},**r,'status':'Established','confidence':'high','evidence_ids':eid,'output_artifacts':'synthetic.csv'})
                evidence.append({**{k:'' for k in FIELDS['evidence_register']},'evidence_id':eid,'requirement_id':req,'result_file':'synthetic.csv'})
                claims.append(dict(claim_id=f'C-{req}-01',requirement_id=req,claim_text='Synthetic fixture only.',evidence_ids=eid,label='Established',manual_check=''))
            for name,rows in [('coverage_matrix',coverage),('evidence_register',evidence),('claims',claims),('assumptions',[]),('verification_log',[])]:
                write_csv(target/(name+'.csv'),rows,FIELDS[name])
            write_csv(target/'s2_06_a_logbook_match.csv',[dict(dataset='logbook',handling='logical_backup_stripped',matched_keys=1,eligible_distinct_keys=1,distinct_key_match_pct=100,row_weighted_match_pct=100)])
            write_csv(target/'s2_01_c_mapping_coverage.csv',[dict(scope='non_train_rows',mapped_row_pct=100)])
            write_csv(target/'s2_04_c_rule_comparison.csv',[dict(rule=r,episodes=1) for r in ['R1','R2','R3']])
            write_csv(target/'s2_03_d_cleaning_loss.csv',[dict(raw_rows=2,cleaned_rows=1)])
            write_csv(target/'s2_05_c_missing_slots.csv',[dict(month='2026-06',all_streams_missing='true')])
            write_csv(target/'s2_06_f_asset_dimension_draft.csv',[dict(complete_unique_attributes='true')])
            write_csv(target/'s2_05_e_nulls.csv',[dict(null_rows=0)])
            write_csv(target/'s2_05_b_summary.csv',[dict(month=month,tolerance_fraction=.25,effective_update_class='about fifteen minutes',signal_days=1) for month in ['2026-06','2026-09']])
            (target/'runtime_settings.json').write_text('{}',encoding='utf-8')
            old_out,old_scripts=report.OUT,report.SCRIPTS
            report.OUT,report.SCRIPTS=target,script_dir
            try:
                from contextlib import redirect_stdout
                from io import StringIO
                with redirect_stdout(StringIO()):
                    report.render();first=(target/'notion_page.md').read_text(encoding='utf-8')
                    report.render();second=(target/'notion_page.md').read_text(encoding='utf-8')
                self.assertEqual(first,second)
                ids=[r['claim_id'] for r in read_csv(target/'claims.csv')]
                self.assertEqual(len(ids),len(set(ids)))
                self.assertNotIn('\u2014',second)
                self.assertEqual(sum(line.startswith('- ') for line in second.split('## 2.')[0].splitlines()),15)
            finally:report.OUT,report.SCRIPTS=old_out,old_scripts


if __name__=='__main__':unittest.main()
