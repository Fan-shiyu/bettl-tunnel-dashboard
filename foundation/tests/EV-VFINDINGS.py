"""Persist manual loop-1 findings without modifying producer artifacts."""
from pathlib import Path
import csv
import re

root=Path(__file__).resolve().parents[2]
path=root/'foundation_output/verification/issue_log.csv'
with path.open(encoding='utf-8-sig') as handle: rows=list(csv.DictReader(handle))
rows=list({r['issue_id']:r for r in rows}.values())
for row in rows:
    if row['check']=='KEY-dim_priority_regime':
        row['status']='fixed';row['fix']='The verifier was counting a single NULL scalar as a duplicate. DISTINCT row(system_code) preserves the unique NULL category.'
draft=(root/'foundation_output/reports/results_page_draft.md').read_text(encoding='utf-8')
count=0;indices=[]
for line in draft.splitlines():
    if not line.startswith('|'): indices=[];continue
    cells=[c.strip() for c in line.strip('|').split('|')]
    if any(c.endswith('_utc') for c in cells): indices=[i for i,c in enumerate(cells) if c.endswith('_utc')]
    elif indices: count+=sum(i<len(cells) and bool(re.search(r'\+0[12]:00',cells[i])) for i in indices)
record=dict(issue_id='V1-PAGEUTC',loop=1,check='PAGE-UTC',severity='medium',description=f'{count} UTC-labelled timestamp cells show Europe/Amsterdam offsets instead of UTC.',fix='Format UTC columns in UTC and retain separate local timestamp columns.',status='open')
rows=[r for r in rows if r['issue_id']!=record['issue_id']]+[record]
with path.open('w',newline='',encoding='utf-8') as handle:
    writer=csv.DictWriter(handle,fieldnames=['issue_id','loop','check','severity','description','fix','status']);writer.writeheader();writer.writerows(rows)
print({'utc_cells_with_local_offsets':count,'unique_issues':len(rows)})
