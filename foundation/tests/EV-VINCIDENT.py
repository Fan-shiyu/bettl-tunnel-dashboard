"""Rebuild warning incidents directly from cleaned source, independently."""
from pathlib import Path
import csv
import datetime as dt
import duckdb

root=Path(__file__).resolve().parents[2]
source=root/'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet'
con=duckdb.connect()
con.execute("SET TimeZone='Europe/Amsterdam'")
sql="""SELECT systeem,tag_dubbel,melding,klasse,lower(richting),tijd_lokaal,file_row_number
FROM read_parquet('SOURCE',file_row_number=true)
WHERE tag_code='BI' AND lower(richting) IN ('komt','gaat')
AND (lower(melding) LIKE '%direct herstel%' OR lower(melding) LIKE '%herstelperiode verlopen%' OR lower(melding) LIKE '%sluiten tunnelbuis%')
ORDER BY tijd_lokaal,file_row_number""".replace('SOURCE',source.as_posix())
q=root/'foundation/sql/EV-VINCIDENT.sql';q.parent.mkdir(parents=True,exist_ok=True);q.write_text(sql+';\n',encoding='utf-8')
opened={};intervals=[]
for building,backup,message,klass,direction,timestamp,index in con.execute(sql).fetchall():
    key=(building,backup,message,klass)
    if direction=='komt': opened.setdefault(key,timestamp)
    elif key in opened:
        text=message.lower()
        level='expired' if 'herstelperiode verlopen' in text else 'oaw' if 'sluiten tunnelbuis' in text else 'iw'
        intervals.append((opened.pop(key),timestamp,level))
rows=[]
for gap in (0,10,60,300):
    merged=[]
    for start,end,level in sorted(intervals):
        if merged and (start-merged[-1][1]).total_seconds()<=gap: merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
        else: merged.append((start,end))
    for i,(start,end) in enumerate(merged):
        members=[(a,b,level) for a,b,level in intervals if a<=end and b>=start]
        hours={}
        for level in ('iw','expired','oaw'):
            union=[]
            for a,b,l in sorted(members):
                if l!=level: continue
                if union and a<=union[-1][1]: union[-1]=(union[-1][0],max(b,union[-1][1]))
                else: union.append((a,b))
            hours[level]=sum((b-a).total_seconds()/3600 for a,b in union)
        iw=[a for a,b,l in members if l=='iw'];expired=[a for a,b,l in members if l=='expired']
        expiry_lag=(min(expired)-min(iw)).total_seconds()/3600 if iw and expired else None
        rows.append(dict(gap_seconds=gap,incident_number=i+1,start_utc=start.astimezone(dt.timezone.utc).isoformat(),end_utc=end.astimezone(dt.timezone.utc).isoformat(),duration_h=(end-start).total_seconds()/3600,operational=start.date().isoformat()>='2026-06-08',hours_iw=hours['iw'],hours_expired=hours['expired'],hours_oaw=hours['oaw'],iw_to_expiry_h=expiry_lag))
out=root/'foundation_output/verification/independent_incidents.csv';out.parent.mkdir(parents=True,exist_ok=True)
with out.open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['gap_seconds','incident_number','start_utc','end_utc','duration_h','operational','hours_iw','hours_expired','hours_oaw','iw_to_expiry_h']);writer.writeheader();writer.writerows(rows)
print({gap:(sum(r['gap_seconds']==gap for r in rows),sum(r['gap_seconds']==gap and r['operational'] for r in rows)) for gap in (0,10,60,300)})
