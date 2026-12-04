"""Refresh coverage, review-derived inventory and explicit assumptions without changing data tables."""
from pathlib import Path
import sys,json,collections
sys.path.insert(0,str(Path(__file__).resolve().parent))
from core import ROOT,OUT,read_csv,write_csv
from delivery import GRAINS
BASE=ROOT/'foundation_output'
def refresh():
 refs=read_csv(BASE/'verification/reference_checks.csv') if (BASE/'verification/reference_checks.csv').exists() else []
 by={r['check']:r for r in refs};coverage=read_csv(OUT/'coverage_matrix.csv');texts={r['requirement_id']:r['text'] for r in json.loads((ROOT/'foundation/requirements.json').read_text(encoding='utf-8'))}
 ev=read_csv(OUT/'evidence_register.csv')
 for row in coverage:
  rid=row['requirement_id'];row['text']=texts[rid]
  if rid.startswith('R-'):
   result=by.get(rid)
   if result:row.update(status='Established' if str(result['passed']).lower()=='true' else 'Contradicted',confidence='high',outputs='foundation_output/verification/reference_checks.csv',evidence_ids=result['evidence_id'],manual_verification='' if str(result['passed']).lower()=='true' else result['observed'])
   else:row.update(status='Not done',confidence='low',manual_verification='Independent reference check has not been executed.')
  else:row.update(status='Supported',confidence='medium',manual_verification='Review the independent reference checks and documented scope/specification deviations before downstream use.')
 write_csv(OUT/'coverage_matrix.csv',coverage)
 inventory=read_csv(OUT/'table_inventory.csv')
 bindings={'dim_object':[7,8,9,23],'dim_system':[23],'dim_rule':[10],'dim_calendar':[24],'dim_priority_regime':[11],'fact_event':[1,2,3,4,5,6,7,23],'fact_episode':[12,13,14,15,23,29],'fact_incident':[16,17],'link_incident_driver':[18,19],'fact_test_run':[20,21,23],'agg_daily_object':[22],'agg_daily_system':[22]}
 for row in inventory:
  name=row['table'];row['grain']=GRAINS[name][0];row['key']=GRAINS[name][1]
  tests=[r for r in refs if r['check'] in ['R-'+str(n).zfill(2) for n in bindings.get(name,[])]+['KEY-'+name,'SCHEMA']]
  row['tests_passed']=sum(str(r['passed']).lower()=='true' for r in tests);row['tests_failed']=sum(str(r['passed']).lower()!='true' for r in tests)
 write_csv(OUT/'table_inventory.csv',inventory)
 assumptions=[dict(assumption_id=k,description=d,default_value=v,evidence_ids=e) for k,d,v,e in [
 ('A-BACKUP','Approved inclusive60-second fallback; all original and backup rows retained','60 seconds','F1-06'),('A-INCIDENT','Closed indicator warning unions only; retain all gap variants','10 seconds; variants0/10/60/300','F1-08'),('A-TEST','Explicit PLC-only start rule wins over broader reference counts; caps0.5/2/6 stored','2 hours','F1-10'),('A-LONG','No duration cap; long threshold7days','604800 seconds','F1-07'),('A-FAMILY','Text direction is pulse; binary comes/goes states retain censored boundaries, with recomputed family start/end statistics','Binary state-pair candidates','F1-06'),('A-ATTRIBUTES','Dictionary wins; conflicting non-null dictionary values use a documented lexicographic minimum','lexicographic non-null minimum','F1-01'),('A-RANK','Temporal score is a proposal; both boundary matches gain200 in page ranking, no causal interpretation','Hypothesis','F1-09')]]
 write_csv(OUT/'assumptions.csv',assumptions)
if __name__=='__main__':refresh()
