"""Independently reconstruct PLC test runs and October outcomes in Python."""
from pathlib import Path
from collections import defaultdict,Counter
import csv
import datetime as dt
import re
import duckdb

root=Path(__file__).resolve().parents[2]
con=duckdb.connect();con.execute("SET TimeZone='Europe/Amsterdam'")
source=(root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet').as_posix()
sql=f"""SELECT systeem,tag_code,coalesce(tag_dubbel,false),lower(trim(melding)),richting,tijd_lokaal,file_row_number FROM read_parquet('{source}',file_row_number=true) WHERE lower(trim(melding)) IN ('test actief','test geslaagd','test niet geslaagd','test onderbroken') AND lower(richting)='komt' ORDER BY tijd_lokaal,file_row_number"""
(root/'foundation/sql/EV-VTESTSOURCE.sql').write_text(sql+';\n',encoding='utf-8')
groups=defaultdict(list)
for building,tag,backup,message,direction,ts,index in con.execute(sql).fetchall(): groups[(building,tag,backup)].append((ts,index,message,direction))
counts=Counter()
for (building,tag,backup),events in groups.items():
    if backup: continue
    starts=[i for i,event in enumerate(events) if event[2]=='test actief' and event[3]=='komt']
    for j,i in enumerate(starts):
        start=events[i][0];stop=events[starts[j+1]][0] if j+1<len(starts) else start+dt.timedelta(hours=2,seconds=1)
        outcome='none'
        for ts,index,message,direction in events[i+1:]:
            if ts>=stop or ts>start+dt.timedelta(hours=2): break
            if message!='test actief':
                outcome={'test geslaagd':'passed','test niet geslaagd':'failed','test onderbroken':'interrupted'}[message];break
        system=re.match('[A-Za-z]+',tag).group(0) if tag else 'unmapped'
        counts[(start.strftime('%Y-%m'),system,outcome)]+=1
rows=[dict(month=month,system_code=system,outcome=outcome,runs=count) for (month,system,outcome),count in sorted(counts.items())]
with (root/'foundation_output/verification/independent_monthly_test_outcomes.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['month','system_code','outcome','runs']);writer.writeheader();writer.writerows(rows)
print({'all_runs':sum(counts.values()),'october_runs':sum(r['runs'] for r in rows if r['month']=='2026-10'),'october_jla':sum(r['runs'] for r in rows if r['month']=='2026-10' and r['system_code']=='JLA')})
