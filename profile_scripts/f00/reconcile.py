"""Reusable source-total, scope and traceability reconciliation. Nonzero means failure."""
import argparse,json
from pathlib import Path
from core import ROOT,OUT,read_csv,write_csv,sha
TOTALS={'logbook':10192491,'testhistorie':2441360}
PRIORITIES={0:3696682,1:1756,2:2976,3:1621,4:27305,5:8,8:99,12:6462044}
def reconcile(folder,source_totals=None):
    folder=Path(folder);checks=[]
    def check(name,artifact,expected,observed):
        checks.append(dict(check=name,artefact=str(artifact),expected=str(expected),observed=str(observed),**{'pass':expected==observed}))
    ev=read_csv(folder/'evidence_register.csv');claims=read_csv(folder/'claims.csv');coverage=read_csv(folder/'coverage_matrix.csv')
    for name,rows,key in [('evidence',ev,'evidence_id'),('claims',claims,'claim_id')]:check('unique IDs',name,len(rows),len({r[key] for r in rows}))
    ids={r['evidence_id'] for r in ev}
    for c in claims:
        refs=[e.strip() for e in c['evidence_ids'].replace(',',';').split(';') if e.strip()]
        check('claim evidence exists',c['claim_id'],True,bool(refs) and all(e.strip() in ids for e in refs if e.strip()))
    for entry in ev:
        artifact=ROOT/entry['result_file']
        check('evidence result hash',entry['evidence_id'],entry['result_sha256'],sha(artifact) if artifact.is_file() else 'missing')
    for r in coverage:
        check('completed status',r['requirement_id'],True,r['status'] in {'Established','Supported','Inconclusive','Contradicted','Not testable','Not done'})
        check('coverage evidence',r['requirement_id'],True,r['status']=='Not done' or bool(r['evidence_ids']) and all(e.strip() in ids for e in r['evidence_ids'].split(';') if e.strip()))
    for dataset,total in TOTALS.items():
        files=list(folder.glob('*priority_crosstab_'+dataset+'.csv'))
        for f in files:
            rows=read_csv(f)
            # The unqualified total must not combine detail and rollup scopes.
            check('unqualified row sum',f.name,total,sum(int(r['rows']) for r in rows))
            monthly=[r for r in rows if r.get('month')!='ALL']
            check('monthly row sum',f.name,total,sum(int(r['rows']) for r in monthly))
            if dataset=='logbook':
                for priority,expected in PRIORITIES.items():check('priority '+str(priority),f.name,expected,sum(int(r['rows']) for r in monthly if int(r['prioklasse'])==priority))
    for r in ev:
        if r['requirement_id'] in ('S2-02.f','FX-08.d'):
            p=ROOT/r['result_file']
            if p.suffix=='.csv' and p.exists():
                for row in read_csv(p):
                    for key,value in row.items():
                        if 'agreement' in key and value:
                            status=next((c['status'] for c in coverage if c['requirement_id']==r['requirement_id']),'')
                            check('agreement status threshold',p.name,True,float(value)>=50 or status!='Supported')
    f=folder/'f00_03_variant_comparison.csv'
    if f.exists():
        for row in read_csv(f):
            check('strict overlap identity',f.name+':'+row['observation_window'],int(row['strict_rows']),int(row['both_rows'])+int(row['strict_only_rows']))
            check('broad overlap identity',f.name+':'+row['observation_window'],int(row['broad_rows']),int(row['both_rows'])+int(row['broad_only_rows']))
    runs=folder/'f00_09_test_runs.csv';summary=folder/'f00_09_test_summary.csv'
    if runs.exists() and summary.exists():check('test run summary identity',summary.name,len(read_csv(runs)),sum(int(r['runs']) for r in read_csv(summary)))
    if source_totals:
        for k,v in TOTALS.items():check('source total',k,v,source_totals[k])
    return checks

def main():
    p=argparse.ArgumentParser();p.add_argument('folder',type=Path);p.add_argument('--output',type=Path);a=p.parse_args()
    rows=reconcile(a.folder);write_csv(a.output or a.folder/'reconciliation_report.csv',rows)
    failed=sum(not r['pass'] for r in rows);print(json.dumps(dict(checks=len(rows),failures=failed)))
    raise SystemExit(bool(failed))
if __name__=='__main__':main()
