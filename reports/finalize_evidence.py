"""Reconcile coverage and validate the generated round-one report contract."""
from __future__ import annotations
import csv
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / 'eda_output/round1/verification'


def read(name):
    path = VERIFY / name
    return list(csv.DictReader(path.open(encoding='utf-8-sig'))) if path.exists() else []


def write(name, rows, fields):
    with (VERIFY / name).open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main():
    coverage = read('coverage_matrix.csv')
    tests = {r['test_id']: r for r in read('test_results.csv') + read('reference_results.csv')}
    review = json.loads((VERIFY / 'verification_summary.json').read_text()) if (VERIFY / 'verification_summary.json').exists() else {}
    open_issues = [r for r in read('issue_log.csv') if r.get('status', '').lower() not in ('fixed', 'closed', 'resolved')]
    for row in coverage:
        identity = row['id']
        result = tests.get(identity)
        if result:
            row.update(status='Established' if str(result['passed']).lower() == 'true' else 'Contradicted',
                       output=result.get('observed', ''), evidence_ids='EV-A-TESTS:' + identity,
                       confidence='High', manual_verification='Reference or browser assertion')
        elif review.get('completed'):
            row.update(status='Supported', output='Implemented and independently reviewed', evidence_ids='EV-A-VERIFY',
                       confidence='High', manual_verification='Fresh-context verifier')
        else:
            row.update(status='Not done', output='Awaiting independent verification', evidence_ids='EV-A-VERIFY',
                       confidence='Unassessed', manual_verification='Pending')
        related = [issue for issue in open_issues if identity == issue.get('check', '')
                   or issue.get('check', '').startswith(identity + ' ')
                   or (issue.get('issue_id') == 'VERIFY-A-012' and identity in {'A0-10', 'UI-10', 'visual review'})]
        if related:
            row.update(status='Inconclusive', output='; '.join(issue['description'] for issue in related),
                       evidence_ids='EV-A-VERIFY;' + ';'.join(issue['issue_id'] for issue in related),
                       confidence='Limited', manual_verification='Open issue identified by the independent verifier')
    write('coverage_matrix.csv', coverage, list(coverage[0]))
    counts = Counter(r['status'] for r in coverage)
    write('coverage_status_counts.csv', [{'status': key, 'requirements': value} for key, value in sorted(counts.items())], ['status', 'requirements'])
    print(json.dumps({'requirements': len(coverage), 'status_counts': counts, 'open_issues': len(open_issues)}))


def check_report():
    text = (ROOT / 'eda_output/round1/report/notion_page.md').read_text(encoding='utf-8')
    headings = [line for line in text.splitlines() if line.startswith('## ')]
    assert len(headings) == 16, headings
    assert '\u2014' not in text
    lengths, current = [], 0
    for line in text.splitlines() + ['']:
        if line.startswith('|'):
            current += 1
        elif current:
            lengths.append(max(0, current - 2))
            current = 0
    assert max(lengths, default=0) <= 60
    for identity in [*[f'R-A{i:02}' for i in range(1,15)], *[f'UI-{i}' for i in range(1,18)]]:
        assert identity in text, identity
    result = {'evidence_id': 'EV-A-REPORT-CONTRACT', 'sections': len(headings), 'maximum_table_rows': max(lengths),
              'reference_ids': 14, 'ui_ids': 17, 'passed': True}
    (VERIFY / 'EV-A-REPORT-CONTRACT.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    import sys
    check_report() if '--check-report' in sys.argv else main()
