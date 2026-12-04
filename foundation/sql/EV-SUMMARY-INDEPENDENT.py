"""Record the independent numeric path for every Summary claim."""
from pathlib import Path
import sys,json,math,collections
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import ROOT,OUT,read_csv,write_csv
v=ROOT/'foundation_output/verification';rows=[]
def add(cid,a,b,source):rows.append(dict(claim_id=cid,foundation_value=json.dumps(a,sort_keys=True),independent_value=json.dumps(b,sort_keys=True),independent_evidence=source,match=a==b))
a={r['table']:int(r['rows']) for r in read_csv(OUT/'table_inventory.csv')};b={r['table']:int(r['footer_rows']) for r in read_csv(v/'independent_table_counts.csv')};add('C-F1-SUM-01',a,b,'EV-VTABLECOUNTS;EV-INDEPENDENT-FOOTERS-RANKING')
head=read_csv(OUT/'independent_headline_checks.csv');add('C-F1-SUM-02',int(head[1]['foundation_value']),int(head[1]['independent_value']),'EV-INDEPENDENT-MAPPING')
fail=[r for r in head if r['headline'].startswith('operational')];add('C-F1-SUM-03',{r['headline']:int(r['foundation_value']) for r in fail},{r['headline']:int(r['independent_value']) for r in fail},'EV-INDEPENDENT-MAPPING;EV-INDEPENDENT-PRIMARY')
a=next(r for r in read_csv(OUT/'incident_counts.csv') if r['gap_seconds']=='10');ind=[r for r in read_csv(v/'independent_incidents.csv') if r['gap_seconds']=='10'];add('C-F1-SUM-04',[int(a[k]) for k in ['all_incidents','at_least_60_seconds','at_least_300_seconds']],[len(ind),sum(float(r['duration_h'])*3600>=60 for r in ind),sum(float(r['duration_h'])*3600>=300 for r in ind)],'EV-VINCIDENT')
drivers=read_csv(OUT/'independent_driver_ranking.csv');add('C-F1-SUM-05',[r['foundation_top'] for r in drivers],[r['independent_python_top'] for r in drivers],'EV-INDEPENDENT-FOOTERS-RANKING;EV-VINCIDENT')
pumps=read_csv(OUT/'pump_totals.csv');original=read_csv(v/'independent_pump_original_primary.csv');fallback=read_csv(v/'independent_pump_fallbacks.csv');a=[sum(int(r['starts']) for r in pumps),round(sum(float(r['closed_run_hours']) for r in pumps),6)];b=[sum(int(r['starts']) for r in original)+sum(int(r['retained_backup_starts']) for r in fallback),round(sum(float(r['closed_hours']) for r in original+fallback),6)];add('C-F1-SUM-06',a,b,'EV-VPUMPSOURCE;EV-VPUMPFALLBACK')
a=dict(collections.Counter(r['outcome'] for r in read_csv(OUT/'october_test_runs.csv')));b=collections.Counter()
for r in read_csv(v/'independent_monthly_test_outcomes.csv'):
 if r['month']=='2026-10':b[r['outcome']]+=int(r['runs'])
add('C-F1-SUM-07',a,dict(b),'EV-VTESTSOURCE')
a={r['long_class']:int(r['episodes']) for r in read_csv(OUT/'summary_long_classes.csv')};b=dict(collections.Counter(r['long_class'] for r in read_csv(v/'independent_long_complete.csv')));add('C-F1-SUM-08',a,b,'EV-VLONGCOMPLETE;EV-VLONGSOURCE')
issues=read_csv(v/'issue_log.csv');refs=read_csv(v/'reference_checks.csv');loops=read_csv(v/'loop_log.csv');add('C-F1-SUM-09',[len(loops),len({r['check'] for r in issues if r['status']=='open'})],[max(int(r['loop']) for r in loops),sum(r['check'].startswith('R-') and r['passed'].lower()=='false' for r in refs)],'EV-VLOOP_RECONCILE')
write_csv(OUT/'summary_independent_checks.csv',rows);print(json.dumps(dict(checks=len(rows),passed=sum(r['match'] for r in rows),failed=[r for r in rows if not r['match']])))
