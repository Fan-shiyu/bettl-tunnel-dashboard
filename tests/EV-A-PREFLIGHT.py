"""Capture read-only inputs, validate required columns, and reconcile reference totals."""
from pathlib import Path
import hashlib
import json
import duckdb

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'eda_output/round1/verification'
REQUIRED = {
    'fact_incident': 'incident_id gap_seconds is_default start_utc end_utc duration_h max_level hours_iw hours_expired hours_oaw indicators expiry_reached closure_reached window',
    'link_incident_driver': 'incident_id object_key relation offset_s in_rules rank_score',
    'fact_event': 'ts_utc object_key stream is_primary_for_analysis failure_strict failure_broad melding klasse richting edge',
    'fact_episode': 'object_key family_group start_utc end_utc flicker duration_s is_primary_for_analysis start_event_id',
    'dim_object': 'object_key display_name_en system_code object_class in_rules',
    'dim_label': 'label_type raw_value label_en short_label_en explanation_en',
    'dim_signal': 'signal_id object_key display_name_en unit',
}


def snapshot():
    return {str(p.relative_to(ROOT)): [p.stat().st_size, p.stat().st_mtime_ns]
            for folder in ['data', 'foundation_output'] for p in (ROOT / folder).rglob('*') if p.is_file()}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    marker = OUT / 'EV-A-PROTECTED-INPUTS.json'
    observed = snapshot()
    if marker.exists():
        before = json.loads(marker.read_text(encoding='utf-8'))
        changed = [p for p in before.keys() | observed.keys() if before.get(p) != observed.get(p)]
    else:
        marker.write_text(json.dumps(observed, indent=2), encoding='utf-8')
        changed = []
    c = duckdb.connect(str(ROOT / 'foundation_output/bettl.duckdb'), read_only=True)
    mapping = {}
    for table, fields in REQUIRED.items():
        columns = {r[0]: r[1] for r in c.execute('DESCRIBE ' + table).fetchall()}
        mapping[table] = {name: columns.get(name, 'MISSING') for name in fields.split()}
    totals = c.execute('''SELECT count(*) AS warnings, sum(duration_h) AS hours,
        sum(hours_expired) AS expired_hours, count(*) FILTER (WHERE expiry_reached) AS expired_count
        FROM fact_incident WHERE is_default AND "window"='operational' AND duration_h * 3600 >= 60''').fetchone()
    gap_counts = c.execute('''SELECT gap_seconds, "window", count(*) FROM fact_incident
        WHERE duration_h*3600>=60 GROUP BY ALL ORDER BY 1,2''').fetchall()
    result = {'evidence_id': 'EV-A-PREFLIGHT', 'mapping': mapping, 'reference_totals': totals,
              'merge_counts': gap_counts, 'protected_files': len(observed), 'changed_inputs': changed,
              'database_sha256': hashlib.file_digest((ROOT / 'foundation_output/bettl.duckdb').open('rb'), 'sha256').hexdigest()}
    (OUT / 'EV-A-PREFLIGHT.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k != 'mapping'}))
    assert not changed, f'Protected input files changed: {changed}'
    assert not any(t == 'MISSING' for columns in mapping.values() for t in columns.values())


if __name__ == '__main__':
    main()
