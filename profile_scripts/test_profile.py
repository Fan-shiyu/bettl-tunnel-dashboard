"""Synthetic checks for the analytical linkage rules; no source data required."""
import datetime as dt
import unittest
import duckdb
from matching import match_events


class MatchingTests(unittest.TestCase):
    def test_backup_across_repeated_dst_hour(self):
        primary=dt.datetime.fromisoformat('2026-10-25T02:59:50+02:00')
        backup=dt.datetime.fromisoformat('2026-10-25T02:00:10+01:00')
        rows=match_events([('tag','a','komt',False,primary,'JPA'),('tag','a','komt',True,backup,'JPA')])
        self.assertEqual(rows[0]['matched'],1)
        self.assertEqual(rows[0]['offset_median'],20)

    def test_backup_one_to_one_and_tolerance(self):
        t=dt.datetime(2026,10,31,23,59,50)
        events=[('tag','message','komt',False,t,'JPA'),
                ('tag','message','komt',False,t+dt.timedelta(seconds=1),'JPA'),
                ('tag','message','komt',True,t+dt.timedelta(seconds=20),'JPA'),
                ('tag','message','komt',True,t+dt.timedelta(seconds=100),'JPA')]
        rows=match_events(events)
        self.assertEqual(sum(r['matched'] for r in rows),1)
        self.assertEqual(sum(r['only_primary'] for r in rows),1)
        self.assertEqual(sum(r['only_backup'] for r in rows),1)
        self.assertEqual(sum(r['primary'] for r in rows),2)
        self.assertEqual(sum(r['backup'] for r in rows),2)

    def test_backup_equal_timestamps_and_separate_messages(self):
        t=dt.datetime(2026,10,1)
        rows=match_events([('tag','a','komt',False,t,'JPA'),('tag','a','komt',True,t,'JPA'),
                           ('tag','b','komt',True,t,'JPA')])
        self.assertEqual(sum(r['exact_matches'] for r in rows),1)
        self.assertEqual(sum(r['only_backup'] for r in rows),1)

    def test_duplicate_transitions_across_month_boundary(self):
        c=duckdb.connect()
        result=c.execute('''WITH x AS (SELECT * FROM (VALUES
            ('2026-09-30 23:59:00'::TIMESTAMP,-1),
            ('2026-09-30 23:59:30'::TIMESTAMP,1),
            ('2026-10-01 00:00:00'::TIMESTAMP,1),
            ('2026-10-01 00:00:30'::TIMESTAMP,-1)) t(ts,state)),
            transitions AS(SELECT *,lag(state) OVER(ORDER BY ts) previous_state,
                lead(state) OVER(ORDER BY ts) next_state FROM x)
            SELECT count(*) FILTER(WHERE state=1 AND coalesce(next_state,0)<>-1),
                count(*) FILTER(WHERE state=-1 AND coalesce(previous_state,0)<>1),
                count(*) FILTER(WHERE state=1 AND previous_state=1) FROM transitions''').fetchall()
        self.assertEqual(result,[(1,1,1)])
        c.close()

    def test_cic_backup_normalization(self):
        c=duckdb.connect()
        result=c.execute("SELECT regexp_replace(upper('*T.10=JPA600-JP003*'),'\\*$','')").fetchall()
        self.assertEqual(result,[('*T.10=JPA600-JP003',)])
        c.close()


if __name__=='__main__':unittest.main()
