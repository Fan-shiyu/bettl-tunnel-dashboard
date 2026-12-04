"""Run the local Stage 2 investigation without Git or network side effects."""
import argparse
import importlib
import json
import traceback
from core import Investigation,OUT,ORDER,ROOT,sha,initialize,read_csv

MODULES={'S2-01':'semantics','S2-06':'keys','S2-04':'episodes','S2-02':'availability','S2-03':'history','S2-05':'measurements'}


def main():
    parser=argparse.ArgumentParser()
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--all',action='store_true')
    group.add_argument('--item',choices=ORDER)
    group.add_argument('--requirement',choices=[r['requirement_id'] for r in json.loads((__import__('core').SCRIPTS/'requirements.json').read_text(encoding='utf-8'))])
    group.add_argument('--verify',action='store_true')
    group.add_argument('--resolve-numeric-flags',action='store_true')
    group.add_argument('--render',action='store_true')
    group.add_argument('--init',action='store_true')
    parser.add_argument('--timeout-seconds',type=int,default=600)
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args()
    initialize()
    if args.init:return
    if args.render:
        import report
        report.render();return
    p=Investigation(args.timeout_seconds)
    p.only_requirement=args.requirement
    p.resume_completed=args.resume
    if args.resume:
        for entry in json.loads((OUT/'source_manifest.json').read_text(encoding='utf-8')):
            assert sha(ROOT/entry['path'])==entry['sha256'],'Source changed; resume is disabled.'
    try:
        if args.verify:
            import verify
            verify.run(p);return
        if args.resolve_numeric_flags:
            import verify
            verify.resolve_numeric_flags(p);return
        for item in ORDER if args.all else [args.item or args.requirement[:5]]:
            print('Starting '+item,flush=True)
            module=importlib.import_module(MODULES[item])
            try:module.run(p)
            except Exception:
                (OUT/(item+'_error.log')).write_text(traceback.format_exc().replace('\u2014',','),encoding='utf-8')
                print('Item failed: '+item+'; see local error log.',flush=True)
                raise
            print('Completed '+item,flush=True)
            (OUT/(item+'_error.log')).unlink(missing_ok=True)
        if args.all:
            import verify,report
            report.render()
            p.coverage=read_csv(OUT/'coverage_matrix.csv');p.claims=read_csv(OUT/'claims.csv');p.evidence=read_csv(OUT/'evidence_register.csv')
            verify.run(p)
            report.render()
    finally:p.close()


if __name__=='__main__':main()
