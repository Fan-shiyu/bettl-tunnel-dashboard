"""Verify the requested inclusive calendar span by two independent paths."""
from pathlib import Path
import csv
import datetime as dt
import duckdb

root=Path(__file__).resolve().parents[2]
python_days=(dt.date(2026,10,27)-dt.date(2025,12,29)).days+1
sql="SELECT count(*) FROM generate_series(DATE '2025-12-29',DATE '2026-10-27',INTERVAL 1 DAY)"
(root/'foundation/sql/EV-VCALENDAR.sql').write_text(sql+';\n',encoding='utf-8')
duckdb_days=duckdb.connect().execute(sql).fetchone()[0]
out=root/'foundation_output/verification/independent_calendar.csv'
with out.open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['python_days','duckdb_days','spec_expected_days']);writer.writeheader();writer.writerow(dict(python_days=python_days,duckdb_days=duckdb_days,spec_expected_days=304))
print({'python_days':python_days,'duckdb_days':duckdb_days,'spec_expected_days':304})
