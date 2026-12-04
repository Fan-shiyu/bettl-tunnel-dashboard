"""F-00 synthetic invariants for reconciliation and interval reconstruction."""
import unittest,tempfile
from pathlib import Path
from episodes import make_incidents
class Intervals(unittest.TestCase):
    def row(self,start,end,level='IW',key='one'):
        return dict(model='pairing',tag_dubbel='false',start='2026-07-15T'+start+'+00:00',end='2026-07-15T'+end+'+00:00' if end else '',level=level,object_key=key)
    def test_overlapping_indicators_do_not_double_hours(self):
        rows=[self.row('10:00:00','12:00:00'),self.row('11:00:00','13:00:00',key='two')]
        r=make_incidents(rows,'pairing');self.assertEqual(len(r),1);self.assertEqual(r[0]['hours_IW'],3)
    def test_maximum_level_hours(self):
        rows=[self.row('10:00:00','13:00:00'),self.row('11:00:00','12:00:00','OAW')]
        r=make_incidents(rows,'pairing')[0];self.assertEqual(r['hours_IW'],2);self.assertEqual(r['hours_OAW'],1)
    def test_unknown_ends_excluded_from_finite_union(self):
        self.assertEqual(make_incidents([self.row('10:00:00','')],'pairing'),[])
    def test_gap_and_minimum(self):
        rows=[self.row('10:00:00','10:01:00'),self.row('10:01:10','10:02:00')]
        self.assertEqual(len(make_incidents(rows,'pairing',0)),2);self.assertEqual(len(make_incidents(rows,'pairing',10)),1)
        self.assertEqual(len(make_incidents(rows,'pairing',0,61)),0)
class Replay(unittest.TestCase):
    def test_identifier_and_count_mismatches_fail(self):
        from core import write_csv
        from delivery import compare
        with tempfile.TemporaryDirectory() as folder:
            a,b=Path(folder)/'a.csv',Path(folder)/'b.csv'
            write_csv(a,[dict(object_key='001',rows=1,duration_h=1.0)])
            write_csv(b,[dict(object_key='1',rows=1,duration_h=1.0)])
            self.assertFalse(compare(a,b))
            write_csv(b,[dict(object_key='001',rows=2,duration_h=1.0)])
            self.assertFalse(compare(a,b))
            write_csv(b,[dict(object_key='001',rows=1,duration_h=1.0000000000001)])
            self.assertTrue(compare(a,b))
    def test_empty_claim_evidence_is_rejected(self):
        from core import write_csv
        from reconcile import reconcile
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder)
            write_csv(folder/'evidence_register.csv',[],['evidence_id','result_file','result_sha256','requirement_id'])
            write_csv(folder/'claims.csv',[dict(claim_id='C-FX-01.a-01',evidence_ids='')])
            write_csv(folder/'coverage_matrix.csv',[],['requirement_id','status','evidence_ids'])
            self.assertTrue(any(not r['pass'] and r['check']=='claim evidence exists' for r in reconcile(folder)))
    def test_all_rollup_doubles_unqualified_total(self):
        import duckdb
        db=duckdb.connect(':memory:')
        self.assertEqual(db.execute("WITH x AS(SELECT * FROM (VALUES('June',2),('July',3)) t(month,n)),a AS(SELECT 'ALL' AS month,sum(n) n FROM x) SELECT sum(n) FROM(SELECT * FROM x UNION ALL SELECT * FROM a)").fetchone()[0],10)
        db.close()
if __name__=='__main__':unittest.main()
