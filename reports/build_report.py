"""Build the complete round-one results page from registered analysis results.

Run from the repository root: python reports/build_report.py
The output is local Markdown. Publishing is a separate, explicit connector action.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / 'eda_output' / 'round1'
VERIFY = OUT / 'verification'


def read_csv(name):
    path = VERIFY / name
    return list(csv.DictReader(path.open(encoding='utf-8-sig'))) if path.exists() else []


def read_json(name, default=None):
    path = VERIFY / name
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def cell(value):
    if value is None:
        return 'Not available'
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, default=str)
    return re.sub(r'</?sup>', '', str(value).replace('<br>', '; ')).replace('|', '\\|').replace('\n', ' ').replace('\r', ' ')


def table(rows, columns=None, labels=None):
    """Render complete tables in chunks of at most sixty data rows."""
    if not rows:
        return 'No rows.\n'
    columns = columns or list(rows[0])
    labels = labels or {}
    chunks = []
    for offset in range(0, len(rows), 60):
        block = ['| ' + ' | '.join(labels.get(k, k.replace('_', ' ').capitalize()) for k in columns) + ' |', '| ' + ' | '.join(['---'] * len(columns)) + ' |']
        block += ['| ' + ' | '.join(cell(row.get(k)) for k in columns) + ' |' for row in rows[offset:offset + 60]]
        chunks.append('\n'.join(block))
    return '\n\n'.join(chunks) + '\n'


def result_table(result, exclude=()):
    exclude = set(exclude) | {'incident_id', 'object_key', 'driver_object_key', 'driver_system_code', 'system_code', 'raw_value'}
    columns = [column.name for column in result.columns if column.name not in exclude]
    columns = columns or [k for k in (result.data[0] if result.data else {}) if k not in exclude]
    labels = {c.name: c.label_en + (f' ({c.unit})' if c.unit else '') for c in result.columns}
    rows = [{key: (value.replace('_', ' ').capitalize() if key == 'label_type' and isinstance(value, str) else value)
             for key, value in row.items()} for row in result.data]
    return table(rows, columns, labels)


def main():
    from bettl_analytics.filters import Filters
    from bettl_analytics.registry import REGISTRY, run_analysis
    import bettl_analytics.queries.topic_a  # Register all analysis functions.
    from bettl_analytics.charts import topic_a as charts

    OUT.joinpath('report').mkdir(parents=True, exist_ok=True)
    filters = Filters()
    names = ['warnings_kpis', 'warnings_list', 'driver_summary', 'recurrence', 'recovery_curve',
             'incident_drivers', 'incident_events', 'incident_sensors', 'precursors',
             'watch_backtest', 'merge_sensitivity', 'home_info']
    results = {}
    for name in names:
        results[name] = run_analysis(name, filters)
        (OUT / 'report' / f'EV-A-REPORT-{name}.json').write_text(results[name].model_dump_json(indent=2), encoding='utf-8')
    states = {'Default': filters, 'R-A09 commissioning': Filters(include_commissioning=True),
              'R-A10 minimum five minutes': Filters(min_duration_s=300),
              'R-A11 from September': Filters(date_from='2026-09-01'),
              'R-A12 tube two': Filters(location='T.20')}
    kpi_rows = []
    for state, selected in states.items():
        result = run_analysis('warnings_kpis', selected)
        for metric in result.headline:
            row = metric.model_dump() if hasattr(metric, 'model_dump') else dict(metric)
            kpi_rows.append({'State': state, **row})
    ui = read_csv('test_results.csv')
    ui_states = {
        1: ('Overview, default filters', '18 warnings; 605.0 hours; default reference KPIs; no errors'),
        2: ('commissioning=1', '23 warnings'),
        3: ('min_dur=300', '9 warnings'),
        4: ('from=2026-09-01', '2 warnings; 573.3 hours; both expired'),
        5: ('loc=T.20', 'Count matches the registered function; 9 August is in the catalogue'),
        6: ('Drill-down, 2 October warning', 'Public address and alarm; both boundary matches; two event panels'),
        7: ('Drill-down, 15 July warning', 'Fire pump sensor signals'),
        8: ('1 to 10 September, every tab', 'Empty-state message; no errors'),
        9: ('Minimum duration slider, ArrowRight from 60 seconds', '5 minutes; 9 warnings; matching fingerprints'),
        10: ('Click each tab switcher option', 'Content renders and URL tab changes'),
        11: ('Causes, pareto=count', 'Fire alarm panel first, 6 warnings'),
        12: ('Home and Warnings link', 'Glossary entries; working navigation'),
        13: ('Type 2026-09-01 in Date from', '2 warnings; 573.3 hours'),
        14: ('Choose Tube 2 in location dropdown', 'Count matches the registered function; 9 August included'),
        15: ('Click Include commissioning', '23 warnings'),
        16: ('Causes, click Count', 'Fire alarm panel first, 6 warnings'),
        17: ('Drill-down, select the 2 October catalogue row', 'Public address and alarm; two event panels; incident URL changes'),
    }
    ui_report = []
    for row in ui:
        if row.get('test_id', '').startswith('UI-'):
            state, expected = ui_states[int(row['test_id'].split('-')[1])]
            ui_report.append({'test_id': row['test_id'], 'state': state, 'expected': expected,
                              'observed': row['observed'], 'passed': row['passed'], 'screenshot_paths': row['screenshot_paths']})
    refs = read_csv('reference_results.csv')
    visual = read_csv('visual_review.csv')
    issues = read_csv('issue_log.csv')
    open_ids = {r['issue_id'] for r in issues if r.get('status', '').lower() not in ('fixed', 'closed', 'resolved')}
    for row in ui_report:
        row['automated_passed'] = row['passed']
        if row['test_id'] == 'UI-10' and 'VERIFY-A-012' in open_ids:
            row['passed'] = 'No: screenshot readiness acceptance is open (VERIFY-A-012)'
    coverage = read_csv('coverage_matrix.csv')
    platform_notes = {
        'A0-1': 'Separate analytics, app, reports and test packages are implemented.',
        'A0-2': 'Dependencies are pinned and the foundation DuckDB version is retained.',
        'A0-3': 'Cached read-only access and temporary views work; cold browser load exceeds the target.',
        'A0-4': 'Shared filters support URL and JSON round trips, visible validation warnings and commissioning expansion.',
        'A0-5': 'Portable results include records, metrics, column metadata, caveats and provenance.',
        'A0-6': 'The registry exports descriptions, chart bindings and parameter JSON Schemas.',
        'A0-7': 'Charts use the fixed palette, local time, scope, source notes and empty states.',
        'A0-8': 'Navigation, sidebar filters, URL tabs and rerun-aware debug metadata are implemented.',
        'A0-9': 'Home coverage, gaps, glossary and filter guidance come from a registered function.',
        'A0-10': 'The unit and browser harness writes results, screenshots and measured timings.',
        'A0-11': 'The report consumes registered functions at default and required reference filter states.',
        'A0-12': 'Run instructions and the required repository chart rules are saved.',
    }
    spots = read_csv('spot_checks.csv')
    timings = read_csv('function_timings_summary.csv') or read_csv('function_timings.csv')
    summary = read_json('test_summary.json', {})
    verification = read_json('verification_summary.json', {})
    registry = []
    for name, spec in REGISTRY.items():
        meta = spec.as_dict()
        registry.append({'Function': name, 'Question': meta.get('question', ''),
                         'Parameters': ', '.join(meta['parameters']['properties']),
                         'Outputs': meta['outputs'],
                         'Test status': next((r.get('passed') for r in ui if r.get('test_id') == f'SERIALIZE-{name}'), 'Not tested'),
                         'Median milliseconds': next((r.get('median_ms') for r in timings if r.get('function_id') == name), 'Not measured')})
    metrics = {m.id: m for m in results['warnings_kpis'].headline}
    watch_totals = results['watch_backtest'].chart_hint.get('totals', [])
    watch_summary = '; '.join(
        f"{r['scope']}, k={r['k']}: {r['hits']} hits, {r['misses']} misses, "
        f"{r['false_alarms']} confirmed false alarms, {r['watch_share_pct']:.1f}% of system-days under watch"
        for r in watch_totals)
    parts = ['## 1. Summary\n',
             'Numerical checks pass. Visual acceptance and cold browser performance remain incomplete, with the open issues listed below. '
             'All numerical findings below come from registered analyses. Drivers are timing-based candidates, not proven causes. Evidence: EV-A-REPORT.\n',
             f"- Established: {metrics['A-K1'].value} warnings; {metrics['A-K2'].value:.1f} warning hours. Evidence: EV-A-REPORT-warnings_kpis.\n",
             f"- Supported: {metrics['A-K3'].label}; {metrics['A-K3'].value:.1f}%. Evidence: EV-A-REPORT-driver_summary.\n",
             f"- Established: {metrics['A-K4'].value} warnings past the repair limit; {metrics['A-K4-hours'].value:.1f} expired hours. Evidence: EV-A-REPORT-warnings_kpis.\n",
             f"- Established: median {metrics['A-K5'].value:.3f} hours; longest {metrics['A-K5-max'].value:.1f} hours; {metrics['A-K6'].value} closure warnings. Evidence: EV-A-REPORT-warnings_kpis.\n",
             '- Supported: ' + '; '.join(f'{m.label}: {cell(m.value)} {m.unit or ""}' for m in results['precursors'].headline) + '. Evidence: EV-A-REPORT-precursors.\n',
             '- Supported: indicative watch sensitivity: ' + watch_summary + '. No threshold selected. Evidence: EV-A-REPORT-watch_backtest.\n',
             f"- Automated tests: {summary.get('unit', {}).get('passed', 'Not run')} of {summary.get('unit', {}).get('total', 'Not run')} unit checks and "
             f"{summary.get('ui', {}).get('passed', 'Not run')} of {summary.get('ui', {}).get('total', 'Not run')} browser tests pass. Visual acceptance is separate. Evidence: EV-A-TESTS.\n",
             f"- Independent verification: {verification.get('loops', 'Not run')} loops; {verification.get('screenshots_reviewed', 'Not run')} screenshots reviewed, "
             f"{verification.get('visual_passed', 'Not run')} passed and {verification.get('visual_failed', 'Not run')} failed; "
             f"{verification.get('open_issues', 'Not reviewed')} open issues. Evidence: EV-A-VERIFY.\n",
             '## 2. How to run\n',
             '```powershell\npython -m pip install -r requirements-eda.txt\npython -m playwright install chromium\npython -m streamlit run eda_app/app.py --server.address 127.0.0.1 --server.port 8599\npython tests/run_eda.py\npython reports/build_report.py\n```\n',
             'Stop the app before starting the test harness, which owns port 8599. An interactive preview can use port 8598.\n',
             '## 3. Platform checklist A0-1 to A0-12\n', table([
                 {'id': r['id'], 'status': r['status'], 'note': platform_notes[r['id']]}
                 for r in coverage if r.get('id', '').startswith('A0-')]),
             '## 4. Registry\n', table(registry),
             '## 5. KPIs at default and reference filter states\n', table(kpi_rows),
             '### A-S1: default duration statistics\n',
             table([{'n': results['warnings_kpis'].n,
                     'median_duration_h': results['warnings_kpis'].data[0]['median_duration_h'],
                     'interquartile_range_h': results['warnings_kpis'].data[0]['iqr_duration_h'],
                     'maximum_duration_h': results['warnings_kpis'].data[0]['max_duration_h']}], labels={
                         'n': 'Warnings (n)', 'median_duration_h': 'Median (hours)',
                         'interquartile_range_h': 'Interquartile range (hours)', 'maximum_duration_h': 'Maximum (hours)'}),
             'Evidence: EV-A-REPORT-warnings_kpis.\n',
             '## 6. Warning catalogue, driver summary, recurrence and merge sensitivity\n']
    for label, name in [('A-T1', 'warnings_list'), ('A-T2', 'driver_summary'), ('A-T5', 'recurrence'), ('A-T6', 'merge_sensitivity')]:
        catalogue = ['start_local', 'duration_h', 'duration_readable', 'max_level', 'locations', 'driver_display_name',
                     'driver_system', 'match_type', 'expiry_reached', 'hours_expired']
        from bettl_analytics.labels import LEVEL_LABELS
        records = [{**row, 'max_level': LEVEL_LABELS.get(row.get('max_level'), row.get('max_level'))} for row in results[name].data]
        rendered = table(records, catalogue, {c.name: c.label_en + (f' ({c.unit})' if c.unit else '') for c in results[name].columns}) if name == 'warnings_list' else result_table(results[name])
        parts += [f'### {label}\n', rendered, 'Evidence: EV-A-REPORT-' + name + '.\n']
    parts += ['## 7. Precursors and indicative watch backtest\n',
              '### A-T4: precursors\n', result_table(results['precursors']),
              '\n'.join(results['precursors'].caveats),
              '### Indicative watch backtest\n', result_table(results['watch_backtest']),
              'A high ratio means more preceding activity per day than on baseline days. It does not establish a cause. '
              'A watch is a retrospective signal for investigation, not a validated operational alarm.\n',
              '\n'.join(results['watch_backtest'].caveats),
              'Each qualifying midnight extends an active watch to seven local calendar days later. A continuous episode counts once. '
              'Lead time starts at the episode start. Burden is clipped to the evaluation period; aggregate scope denominators use system-days. '
              'Incomplete lookback and follow-up are flagged. Evidence: EV-A-REPORT-precursors; EV-A-REPORT-watch_backtest.\n',
              '## 8. Charts A-C1 to A-C6\n']
    chart_descriptions = [
        ('A-C1', 'warnings_list', 'timeline', 'Start time against driver system; marker size represents duration and fill marks expiry.'),
        ('A-C2', 'warnings_list', 'durations', 'Sorted warning bars on a logarithmic hours axis, with the repair limit.'),
        ('A-C3', 'driver_summary', 'pareto', 'System bars and a cumulative percentage line.'),
        ('A-C4', 'recovery_curve', 'recovery', 'Step curves show the percentage still open by elapsed hours.'),
        ('A-C5', 'incident_events', 'events', 'Event kinds by object and local time; separate boundary panels for long warnings.'),
        ('A-C6', 'incident_sensors', 'sensors', 'Signal readings by local time with one panel per measurement unit.')]
    chart_rows = []
    default_screenshots = {'A-C1': 'UI-1/chart-1.png', 'A-C2': 'UI-1/chart-2.png',
                          'A-C3': 'UI-10/causes-chart-1.png', 'A-C4': 'UI-10/early-chart-1.png',
                          'A-C5': 'UI-10/drilldown-chart-1.png', 'A-C6': 'UI-10/drilldown-chart-2.png'}
    for chart_id, name, function, encoding in chart_descriptions:
        figure = getattr(charts, function)(results[name])
        chart_rows.append({'ID': chart_id, 'Title': figure.layout.title.text,
                           'Data': name, 'Encoding': encoding, 'Takeaway': figure.layout.title.text.split('<br>')[0],
                           'Screenshot': 'eda_output/round1/screenshots/' + default_screenshots[chart_id]})
    parts += [table(chart_rows), '## 9. UI test results UI-1 to UI-17\n',
              table(ui_report),
              '## 10. Visual review\n', table(visual), '## 11. Reference checks R-A01 to R-A14\n', table(refs),
              '## 12. Coverage matrix\n', table(coverage), table(read_csv('coverage_status_counts.csv')),
              '## 13. Verification loop log and spot checks\n', table(read_csv('verification_loops.csv')), table(spots),
              '## 14. Issues, deviations and performance\n', table(issues),
              'The catalogue click test uses the accompanying accessible start-time row buttons. The native grid also supports row selection. '
              'Screenshot capture expands Streamlit\'s internal scrolling region while retaining the specified window width. '
              'Automated assertions pass, but UI-10 visual acceptance remains open because the current wait can miss the Stop indicator and table placeholders. '
              'Cold browser navigation and server page execution are reported separately; the open performance issue records the unmet browser target.\n',
              'Setup deviation: a generic writing-style search for "ProRail results" queried connected-source metadata outside the requested network scope. '
              'No source rows were uploaded by that lookup. Analytical execution and browser tests ran locally; results publication uses Notion.\n',
              table(timings), table(read_csv('page_timings.csv')),
              '## 15. Decisions applied and assumptions\n',
              '- Given: Streamlit and Plotly, local-only operation, no other topics or AI agent.\n'
              '- Given: Warning starts select incidents; their full durations count. Driver matches are timing hypotheses.\n'
              '- Given: Watch episodes extend on each qualifying midnight; thresholds 1, 2 and 3 remain sensitivity options.\n'
              '- Assumption: The train-family flicker exclusion uses train-related object classes, including standstill detection. It is broader than excluding only routine train-message families.\n'
              '- Given: Provider training preferences remain user-managed and are not asserted as verified.\n'
              '- Supported: Python Playwright runs the required browser tests directly; Claude Code MCP configuration is not imported.\n',
              '## 16. Appendix: Given glossary and file paths\n',
              'Given: glossary entries are supplied by the foundation dictionary and prompt. Proposed translations retain their source label.\n', result_table(results['home_info']),
              'Code: bettl_analytics/, eda_app/, reports/, tests/. Outputs: eda_output/round1/report/, '
              'eda_output/round1/screenshots/, eda_output/round1/verification/. Evidence scripts: tests/ and verification/.\n']
    content = '\n\n'.join(parts)
    if '\u2014' in content:
        raise ValueError('The report contains an em dash.')
    path = OUT / 'report' / 'notion_page.md'
    path.write_text(content, encoding='utf-8')
    (OUT / 'report' / 'page_properties.json').write_text(json.dumps({'Name':
        'EDA round 1 results: platform and Topic A Warnings, ' + datetime.now(ZoneInfo('Europe/Amsterdam')).date().isoformat()}), encoding='utf-8')
    print(path.relative_to(ROOT))


if __name__ == '__main__':
    main()
