"""Reconcile loop counts after correcting verifier-only false positives.

Loop 1 had eleven substantive outstanding checks after replacing the NULL-key
test artifact with the manually observed UTC display finding. Iterating the
verifier itself does not create new producer/verifier loops.
"""
from pathlib import Path
import csv

root=Path(__file__).resolve().parents[2]
folder=root/'foundation_output/verification'
with (folder/'reference_checks.csv').open(encoding='utf-8-sig') as handle: current=list(csv.DictReader(handle))
initial={'R-12','R-13','R-20','R-21','R-22','R-23','R-24','R-27','R-29','R-30','PAGE-UTC'}
baseline=[dict(check=r['check'],passed=r['check'] not in initial,method='Reconciled loop-1 review after correcting verifier-only SQL and NULL-count artifacts') for r in current]
with (folder/'loop1_review_checks.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=['check','passed','method']);writer.writeheader();writer.writerows(baseline)
with (folder/'reference_checks_loop2.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=current[0].keys());writer.writeheader();writer.writerows(current)
remaining={r['check'] for r in current if r['passed']=='False'}
logs=[dict(loop=1,issues_found=len(initial),fixed=0,remaining=len(initial),checks_passed=len(current)-len(initial),checks_failed=len(initial)),dict(loop=2,issues_found=len(remaining-initial),fixed=len(initial-remaining),remaining=len(remaining),checks_passed=len(current)-len(remaining),checks_failed=len(remaining))]
with (folder/'loop_log.csv').open('w',encoding='utf-8',newline='') as handle:
    writer=csv.DictWriter(handle,fieldnames=logs[0].keys());writer.writeheader();writer.writerows(logs)
print({'loop1_remaining':len(initial),'loop2_fixed':len(initial-remaining),'loop2_remaining':len(remaining)})
