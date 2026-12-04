"""EV-VF2-privacy: every message text in F2 reports and dim_label must be a value that F1 fact_event exposes (F1 suppresses free text)."""
import csv, glob, duckdb
con = duckdb.connect()
safe = {r[0] for r in con.execute("SELECT DISTINCT melding FROM read_parquet('foundation_output/tables/fact_event/*/*/*.parquet', hive_partitioning=true)").fetchall()}
safe |= {r[0] for r in con.execute("SELECT DISTINCT state FROM read_parquet('foundation_output/tables/fact_episode.parquet')").fetchall()}
bad = {}
files = glob.glob('foundation_output/reports/f2/*.csv') + glob.glob('foundation_output/reports/f2*.csv')
for f in files:
    rows = list(csv.DictReader(open(f, encoding='utf-8-sig')))
    for col in ('melding', 'state', 'message'):
        for r in rows:
            v = r.get(col)
            if v and v not in safe:
                bad.setdefault(f, set()).add(col)
lab = con.execute("SELECT count(*) FROM read_parquet('foundation_output/tables/dim_label.parquet') WHERE label_type='melding'").fetchone()[0]
labbad = [v for (v,) in con.execute("SELECT raw_value FROM read_parquet('foundation_output/tables/dim_label.parquet') WHERE label_type='melding'").fetchall() if v not in safe]
page = open('foundation_output/reports/f2_notion_page.md', encoding='utf-8').read()
print('files', len(files), 'files with unknown message values', {k: sorted(v) for k, v in bad.items()})
print('dim_label melding rows', lab, 'not in fact_event vocabulary', len(labbad))
print('page suppressed markers', page.count('[suppressed category'), 'em dash', page.count(chr(8212)))
