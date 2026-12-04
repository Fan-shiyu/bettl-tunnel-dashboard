"""EV-VF2: independent verifier spot checks for round F2 (loop 1).

Written by the verifier with a fresh context. Does not import producer modules.
Reads the exported Parquet tables and the read-only source files directly with DuckDB.
Output: foundation_output/verification/f2_verifier_spot_checks.csv (10 seeded spot checks)
and foundation_output/verification/f2_verifier_extra_checks.csv (whole-table checks).
Never prints raw free text: only IDs, codes, timestamps and numbers.
"""
from __future__ import annotations

import csv
import json
import math
import random
import statistics
import tempfile
from datetime import timedelta
from pathlib import Path

import duckdb

SEED = 7307
ROOT = Path(__file__).resolve().parents[2]
T = (ROOT / 'foundation_output/tables').as_posix()
OUTDIR = ROOT / 'foundation_output/verification'
DATA = ROOT / 'data/Data Challenge - Spoortunnel Best/opgeschoonde data'
MEAS = (DATA / 'meetwaarden').as_posix()
LOGBOOK = {'logbook': (DATA / 'logboek/bedrijfsvoering_plus.parquet').as_posix(),
           'testhistorie': (DATA / 'logboek/testhistorie.parquet').as_posix()}
STATS = [('Value', 'v_value', 1), ('Average', 'v_avg', 2), ('Min', 'v_min', 4), ('Max', 'v_max', 8)]

rng = random.Random(SEED)
con = duckdb.connect()
con.execute(f"SET memory_limit='9GB'; SET threads=12; SET TimeZone='UTC'; SET temp_directory='{Path(tempfile.gettempdir()).as_posix()}/ev_vf2_duck'")
# Views on exported tables only (folders whose names contain a dot are excluded by the glob)
con.execute(f"CREATE VIEW fm AS SELECT * FROM read_parquet('{T}/fact_measurement/month=*/*.parquet', hive_partitioning=true)")
con.execute(f"CREATE VIEW hourly AS SELECT * FROM read_parquet('{T}/agg_signal_hourly/month=*/*.parquet', hive_partitioning=true)")
for name in ['dim_signal', 'dim_placeholder', 'dim_object', 'agg_signal_daily', 'measurement_window', 'measurement_window_index',
             'fact_test_run', 'fact_incident', 'fact_episode', 'link_incident_driver', 'link_incident_driver_v1']:
    con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{T}/{name}.parquet')")

results, extras = [], []


def record(table, sample, passed, observed, method):
    results.append(dict(spot_check_id=f'EV-VF2-S{len(results) + 1:02d}', table=table, sample_id=sample, method=method,
                        passed=bool(passed), observed=json.dumps(observed, default=str)))
    print(results[-1]['spot_check_id'], table, sample, 'PASS' if passed else 'FAIL')


def same(a, b, tol=1e-9):
    if a is None or b is None:
        return a is None and b is None
    return a == b or abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def signal_meta(sid):
    return con.execute('SELECT signal_name,is_backup,plausible_low,plausible_high FROM dim_signal WHERE signal_id=?', [sid]).fetchone()


def labels(sid):
    rows = con.execute('SELECT value,label FROM dim_placeholder WHERE signal_id=?', [sid]).fetchall()
    return {v for v, l in rows if l == 'placeholder'}, {v for v, l in rows if l == 'unknown'}


def source_minutes(name, lo, hi):
    """Source rows of one signal with lo < tijd_utc <= hi, pivoted per minute in Python."""
    rows = con.execute(f"SELECT CAST(tijd_utc AS TIMESTAMPTZ) ts,type_meting,Meting FROM read_parquet('{MEAS}/meetwaarden_*.parquet') "
                       "WHERE Naam=? AND CAST(tijd_utc AS TIMESTAMPTZ)>? AND CAST(tijd_utc AS TIMESTAMPTZ)<=? ORDER BY 1", [name, lo, hi]).fetchall()
    minutes = {}
    for ts, stat, val in rows:
        minutes.setdefault(ts, {})
        assert stat not in minutes[ts], 'duplicate statistic in source'
        minutes[ts][stat] = val
    return minutes


def masks(stats, ph, sus, low, high):
    present = sum(b for s, _, b in STATS if s in stats)
    null = sum(b for s, _, b in STATS if s in stats and stats[s] is None)
    p = sum(b for s, _, b in STATS if stats.get(s) is not None and stats[s] in ph)
    u = sum(b for s, _, b in STATS if stats.get(s) is not None and stats[s] in sus)
    o = sum(b for s, _, b in STATS if stats.get(s) is not None and stats[s] not in ph and
            ((low is not None and stats[s] < low) or (high is not None and stats[s] > high)))
    return present, null, p, u, o


# ---------------------------------------------------------------- 4 fact_measurement rows against the source
months = ['2026-06', '2026-07', '2026-08', '2026-09', '2026-10']
picks = []
for kind in ['uniform', 'uniform', 'placeholder_mask>0', 'out_of_range_mask>0 OR suspect_mask>0']:
    m = rng.choice(months)
    where = '' if kind == 'uniform' else f'WHERE {kind}'
    r = con.execute(f"SELECT signal_id,ts_utc FROM read_parquet('{T}/fact_measurement/month={m}/*.parquet') {where} "
                    f"ORDER BY hash(signal_id,ts_utc,{rng.randrange(2**31)}) LIMIT 1").fetchone()
    if r is None:  # no flagged row in that month: fall back to any month
        r = con.execute(f"SELECT signal_id,ts_utc,month FROM fm {where} ORDER BY hash(signal_id,ts_utc,{rng.randrange(2**31)}) LIMIT 1").fetchone()
        m = r[2]
    picks.append((kind, m, r[0], r[1]))

for kind, m, sid, ts in picks:
    name, is_backup, low, high = signal_meta(sid)
    ph, sus = labels(sid)
    src = con.execute(f"SELECT type_meting,Meting FROM read_parquet('{MEAS}/meetwaarden_{m}.parquet') WHERE Naam=? AND CAST(tijd_utc AS TIMESTAMPTZ)=?", [name, ts]).fetchall()
    stats = dict(src)
    f = con.execute(f"""SELECT v_value,v_avg,v_min,v_max,present_mask,null_mask,placeholder_mask,suspect_mask,out_of_range_mask,is_backup,
        interval_start_utc,local_date,CAST((ts_utc-INTERVAL 1 MINUTE) AT TIME ZONE 'Europe/Amsterdam' AS DATE) FROM fm WHERE signal_id=? AND ts_utc=?""", [sid, ts]).fetchall()
    exp = masks(stats, ph, sus, low, high)
    ok = len(f) == 1 and len(src) == len(stats)
    detail = dict(selection=kind, month=m, source_rows=len(src))
    if ok:
        f = f[0]
        values_ok = all((s in stats and same(stats[s], f[i]) and (stats[s] is None) == (f[i] is None)) or (s not in stats and f[i] is None)
                        for i, (s, _, _) in enumerate(STATS))
        masks_ok = tuple(f[4:9]) == exp
        time_ok = f[10] == ts - timedelta(minutes=1) and f[11] == f[12] and f[9] == is_backup
        ok = values_ok and masks_ok and time_ok
        detail.update(source={s: stats.get(s) for s, _, _ in STATS}, stored=list(f[:4]), stored_masks=list(f[4:9]),
                      expected_masks_present_null_placeholder_suspect_oor=list(exp), plausible=[low, high], time_and_backup_ok=time_ok)
    record('fact_measurement', f'{sid}@{ts.isoformat()}', ok, detail,
           'Source file row lookup by Naam and tijd_utc; values, present/null masks, placeholder/suspect masks from dim_placeholder labels, out_of_range from dim_signal plausible range')


# ---------------------------------------------------------------- 2 aggregates recomputed from the source
def recompute(name, sid, lo, hi):
    low, high = signal_meta(sid)[2:4]
    ph, sus = labels(sid)
    mins = source_minutes(name, lo, hi)
    valid = lambda st, s: st.get(s) is not None and st[s] not in ph
    ms = [masks(st, ph, sus, low, high) for st in mins.values()]
    avgs = [st['Average'] for st in mins.values() if valid(st, 'Average')]
    lows = [st['Min'] for st in mins.values() if valid(st, 'Min')]
    highs = [st['Max'] for st in mins.values() if valid(st, 'Max')]
    lastv = [st['Value'] for ts, st in sorted(mins.items()) if valid(st, 'Value')]
    return dict(n_observed=len(mins), n_valid=len(avgs), n_null=sum(m[1] > 0 for m in ms), n_placeholder=sum(m[2] > 0 for m in ms),
                n_suspect=sum(m[3] > 0 for m in ms), n_out_of_range=sum(m[4] > 0 for m in ms),
                min=min(lows) if lows else None, max=max(highs) if highs else None, mean=statistics.fmean(avgs) if avgs else None,
                last=lastv[-1] if lastv else None, std_avg=statistics.stdev(avgs) if len(avgs) > 1 else None)


COLS = ['n_observed', 'n_valid', 'n_null', 'n_placeholder', 'n_suspect', 'n_out_of_range', 'min', 'max', 'mean', 'last', 'std_avg']
h = con.execute(f"SELECT signal_id,hour_start_utc,{','.join(chr(34) + c + chr(34) for c in COLS)} FROM hourly ORDER BY hash(signal_id,hour_start_utc,{rng.randrange(2**31)}) LIMIT 1").fetchone()
d = con.execute(f"SELECT signal_id,local_date,{','.join(chr(34) + c + chr(34) for c in COLS)} FROM agg_signal_daily WHERE n_placeholder>0 OR n_null>0 OR n_out_of_range>0 "
                f"ORDER BY hash(signal_id,local_date,{rng.randrange(2**31)}) LIMIT 1").fetchone()
for table, row in [('agg_signal_hourly', h), ('agg_signal_daily', d)]:
    sid = row[0]
    name = signal_meta(sid)[0]
    if table == 'agg_signal_hourly':
        lo, hi = row[1], row[1] + timedelta(hours=1)  # interval start in [lo, hi) <=> ts_utc in (lo, hi]
    else:
        lo, hi = con.execute("SELECT timezone('Europe/Amsterdam', CAST(?::DATE AS TIMESTAMP)), timezone('Europe/Amsterdam', CAST((?::DATE + 1) AS TIMESTAMP))",
                             [row[1], row[1]]).fetchone()
    exp = recompute(name, sid, lo, hi)
    stored = dict(zip(COLS, row[2:]))
    bad = [c for c in COLS if not (same(exp[c], stored[c], 1e-6 if c == 'std_avg' else 1e-9))]
    record(table, f'{sid}@{row[1]}', not bad, dict(mismatched=bad, expected=exp, stored=stored),
           'Recomputed from source long rows: min of valid Min, max of valid Max, mean and sample std of valid Average, last valid Value; valid = not empty and not a placeholder label; flag counts per minute')


# ---------------------------------------------------------------- 2 windows against the definition and the source
def check_window(wid):
    wtype, anchor, a, b, nsig, nrows = con.execute('SELECT window_type,anchor_id,start_utc,end_utc,signals,"rows" FROM measurement_window_index WHERE window_id=?', [wid]).fetchone()
    det = dict(window_type=wtype, start=a, end=b, signals=nsig, rows=nrows)
    if wtype == 'test_run':
        okey, start, outcome_utc = con.execute('SELECT object_key,start_utc,outcome_utc FROM fact_test_run WHERE run_id=?', [anchor]).fetchone()
        ea = start - timedelta(minutes=10)
        eb = (outcome_utc + timedelta(minutes=10)) if outcome_utc else start + timedelta(minutes=20)
        tube = con.execute('SELECT tube FROM dim_object WHERE object_key=?', [okey]).fetchone()[0]
        objs = [okey] + [r[0] for r in con.execute("SELECT object_key FROM dim_object WHERE object_class='ventilation_system' AND tube=?", [tube]).fetchall()]
        sids = sorted(r[0] for r in con.execute('SELECT signal_id FROM dim_signal WHERE list_contains(?,object_key)', [objs]).fetchall())
    else:  # incident
        start, end = con.execute('SELECT start_utc,end_utc FROM fact_incident WHERE incident_id=?', [anchor]).fetchone()
        if wid.endswith(':end'):
            ea, eb = end - timedelta(minutes=60), end + timedelta(minutes=60)
        elif wid.endswith(':start'):
            ea, eb = start - timedelta(minutes=60), start + timedelta(minutes=60)
        else:
            ea, eb = start - timedelta(minutes=60), end + timedelta(minutes=60)
        drivers = [r[0] for r in con.execute('SELECT DISTINCT object_key FROM measurement_window WHERE window_id=?', [wid]).fetchall()]
        linked = {r[0] for r in con.execute('SELECT DISTINCT object_key FROM link_incident_driver WHERE incident_id=?', [anchor]).fetchall()}
        det['window_objects_in_driver_table'] = all(o in linked for o in drivers)
        sids = sorted(r[0] for r in con.execute('SELECT signal_id FROM dim_signal WHERE list_contains(?,object_key)', [drivers]).fetchall())
    names = [r[0] for r in con.execute('SELECT signal_name FROM dim_signal WHERE list_contains(?,signal_id) ORDER BY signal_id', [sids]).fetchall()]
    src_n = con.execute(f"SELECT count(DISTINCT (Naam,tijd_utc)) FROM read_parquet('{MEAS}/meetwaarden_*.parquet') WHERE list_contains(?,Naam) AND CAST(tijd_utc AS TIMESTAMPTZ)>=? AND CAST(tijd_utc AS TIMESTAMPTZ)<=?",
                        [names, ea, eb]).fetchone()[0]
    win_sids = sorted(r[0] for r in con.execute('SELECT DISTINCT signal_id FROM measurement_window WHERE window_id=?', [wid]).fetchall())
    win_n = con.execute('SELECT count(*) FROM measurement_window WHERE window_id=?', [wid]).fetchone()[0]
    # one random minute of the window compared value by value with the source
    probe = con.execute(f'SELECT signal_id,ts_utc,v_value,v_avg,v_min,v_max FROM measurement_window WHERE window_id=? ORDER BY hash(signal_id,ts_utc,{rng.randrange(2**31)}) LIMIT 1', [wid]).fetchone()
    probe_ok = True
    if probe:
        st = dict(con.execute(f"SELECT type_meting,Meting FROM read_parquet('{MEAS}/meetwaarden_*.parquet') WHERE Naam=? AND CAST(tijd_utc AS TIMESTAMPTZ)=?", [signal_meta(probe[0])[0], probe[1]]).fetchall())
        probe_ok = all(same(st.get(s), probe[2 + i]) for i, (s, _, _) in enumerate(STATS))
    range_ok = abs((a - ea).total_seconds()) < 1 and abs((b - eb).total_seconds()) < 1
    det.update(expected_start=ea, expected_end=eb, range_ok=range_ok, expected_signals=len(sids), window_signals=len(win_sids),
               signals_with_data_subset=set(win_sids) <= set(sids), source_signal_minutes=src_n, window_rows=win_n, index_rows=nrows, probe_minute_ok=probe_ok)
    ok = range_ok and set(win_sids) <= set(sids) and src_n == win_n == nrows and probe_ok and det.get('window_objects_in_driver_table', True)
    record('measurement_window', wid, ok, det, 'Window range from fact_test_run/fact_incident definition; signal set from dim_signal; source signal-minute count and one minute value check')


w1 = con.execute(f"SELECT window_id FROM measurement_window_index WHERE window_type='test_run' AND \"rows\">0 ORDER BY hash(window_id,{rng.randrange(2**31)}) LIMIT 1").fetchone()[0]
w2 = con.execute(f"SELECT window_id FROM measurement_window_index WHERE window_type='incident' AND \"rows\">0 ORDER BY hash(window_id,{rng.randrange(2**31)}) LIMIT 1").fetchone()[0]
for w in (w1, w2):
    try:
        check_window(w)
    except Exception as e:  # reported, never skipped
        record('measurement_window', w, False, dict(error=type(e).__name__ + ': ' + str(e).splitlines()[0]), 'error')


# ---------------------------------------------------------------- 2 patched F1 rows
# (a) fact_test_run system-format extra run against the raw logbook / test history
run = con.execute(f"SELECT run_id,stream,object_key,start_utc,run_format,in_default_scope,tag_dubbel FROM fact_test_run WHERE run_format='system' ORDER BY hash(run_id,{rng.randrange(2**31)}) LIMIT 1").fetchone()
rid, stream, okey, start, fmt, scope, dubbel = run
rownum = int(rid.split(':')[-1])
lb = LOGBOOK[stream]
srow = con.execute(f"SELECT melding,richting,klasse,tag,tag_dubbel,CAST(tijd_lokaal AS TIMESTAMPTZ) FROM read_parquet('{lb}',file_row_number=true) WHERE file_row_number=?", [rownum]).fetchone()
plc = con.execute(f"""SELECT count(*), min(abs(epoch(CAST(tijd_lokaal AS TIMESTAMPTZ)-?))) FROM read_parquet('{lb}')
    WHERE melding='Test actief' AND richting='komt' AND rtrim(tag,'*')=rtrim(?,'*')""", [srow[5], srow[3]]).fetchone()
within5 = con.execute(f"""SELECT count(*) FROM read_parquet('{lb}') WHERE melding='Test actief' AND richting='komt' AND rtrim(tag,'*')=rtrim(?,'*')
    AND abs(epoch(CAST(tijd_lokaal AS TIMESTAMPTZ)-?))<=5""", [srow[3], srow[5]]).fetchone()[0]
ok = srow[0] == 'Test actief' and srow[1] == 'Komt' and srow[3].rstrip('*') == okey \
    and abs((srow[5] - start).total_seconds()) < 0.002 and bool(srow[4]) == bool(dubbel) and within5 == 0 and fmt == 'system' and scope is False
record('fact_test_run', rid, ok, dict(source_richting=srow[1], source_klasse=srow[2], tag_matches_object_key=srow[3].rstrip('*') == okey,
                                      source_ts=srow[5], table_start=start, plc_starts_same_object=plc[0], nearest_plc_start_s=plc[1], plc_within_5s=within5,
                                      in_default_scope=scope), 'Raw logbook row by file_row_number; PLC-format start (richting komt) on the same object within 5 seconds must be absent for an extra_run')

# (b) link_incident_driver after P-01 for one random operational incident: v1 minus availability_indicator minus not-open active_during
inc = con.execute(f"SELECT incident_id,start_utc FROM fact_incident WHERE is_default AND duration_h*3600>=60 AND \"window\"='operational' ORDER BY hash(incident_id,{rng.randrange(2**31)}) LIMIT 1").fetchone()
q = """WITH v1 AS(SELECT l.incident_id,l.candidate_id,l.relation FROM link_incident_driver_v1 l LEFT JOIN dim_object o USING(object_key)
        LEFT JOIN fact_episode e ON e.episode_id=l.candidate_id JOIN fact_incident i USING(incident_id)
        WHERE l.incident_id=? AND coalesce(o.object_class,'')<>'availability_indicator'
          AND (l.relation<>'active_during' OR (e.start_utc<i.start_utc AND (e.end_utc>i.start_utc OR e.end_utc IS NULL)))),
      v2 AS(SELECT incident_id,candidate_id,relation FROM link_incident_driver WHERE incident_id=?)
    SELECT (SELECT count(*) FROM link_incident_driver_v1 WHERE incident_id=?),(SELECT count(*) FROM v1),(SELECT count(*) FROM v2),
      (SELECT count(*) FROM (SELECT * FROM v1 EXCEPT SELECT * FROM v2)),(SELECT count(*) FROM (SELECT * FROM v2 EXCEPT SELECT * FROM v1)),
      (SELECT count(*) FROM link_incident_driver WHERE incident_id=? AND rank_score<>CASE relation WHEN 'start_match' THEN 100 WHEN 'end_match' THEN 90
         WHEN 'start_near' THEN 50 WHEN 'end_near' THEN 40 WHEN 'active_during' THEN 10 END)"""
r = con.execute(q, [inc[0]] * 4).fetchone()
record('link_incident_driver', inc[0], r[3] == 0 and r[4] == 0 and r[5] == 0 and r[2] > 0,
       dict(v1_rows=r[0], expected_after_p01=r[1], table_rows=r[2], missing=r[3], unexpected=r[4], rank_score_off_mapping=r[5]),
       'Recompute P-01 from link_incident_driver_v1: drop availability_indicator objects and active_during episodes not open at incident start; set equality')

with (OUTDIR / 'f2_verifier_spot_checks.csv').open('w', newline='', encoding='utf-8') as fh:
    w = csv.DictWriter(fh, fieldnames=list(results[0]))
    w.writeheader()
    w.writerows(results)


# ---------------------------------------------------------------- whole-table extra checks (not part of the 10)
def extra(cid, observed, passed, note):
    extras.append(dict(check=cid, observed=json.dumps(observed, default=str), passed=bool(passed), note=note))
    print(cid, 'PASS' if passed else 'FAIL', json.dumps(observed, default=str)[:300])


r = con.execute(q.replace('l.incident_id=?', 'TRUE').replace('WHERE incident_id=?', 'WHERE TRUE').replace(',(SELECT count(*) FROM link_incident_driver_v1 WHERE TRUE)', ',(SELECT count(*) FROM link_incident_driver_v1)'),).fetchone()
extra('X-P01-all', dict(v1_rows=r[0], expected=r[1], table=r[2], missing=r[3], unexpected=r[4], rank_off=r[5]), r[3] == 0 and r[4] == 0 and r[5] == 0,
      'P-01 recomputed for every incident')

# Outage window completeness: every signal of systems E*, SGA, JLA with data in the window
r = con.execute(f"""WITH want AS(SELECT DISTINCT s.signal_id FROM dim_signal s JOIN fm f USING(signal_id)
      WHERE (s.system_code LIKE 'E%' OR s.system_code LIKE 'SGA%' OR s.system_code LIKE 'JLA%') AND f.ts_utc BETWEEN TIMESTAMPTZ '2026-07-15 17:00:00+00' AND TIMESTAMPTZ '2026-07-16 14:00:00+00'),
    got AS(SELECT DISTINCT signal_id FROM measurement_window WHERE window_type='outage_15jul')
    SELECT (SELECT count(*) FROM want),(SELECT count(*) FROM got),(SELECT count(*) FROM (SELECT * FROM want EXCEPT SELECT * FROM got)),(SELECT count(*) FROM (SELECT * FROM got EXCEPT SELECT * FROM want)),
      (SELECT count(*) FROM fm WHERE ts_utc BETWEEN TIMESTAMPTZ '2026-07-15 17:00:00+00' AND TIMESTAMPTZ '2026-07-16 14:00:00+00' AND signal_id IN (SELECT signal_id FROM want)),
      (SELECT count(*) FROM measurement_window WHERE window_type='outage_15jul')""").fetchone()
extra('X-OUTAGE-complete', dict(expected_signals=r[0], window_signals=r[1], missing=r[2], unexpected=r[3], expected_rows=r[4], window_rows=r[5]),
      r[2] == 0 and r[3] == 0 and r[4] == r[5], 'outage_15jul covers all E*, SGA, JLA signals with data')

# P-02 global: nearest PLC start for every system-format start (timezone sanity of the 5-second rule)
for stream, path in LOGBOOK.items():
    rows = con.execute(f"""WITH s AS(SELECT rtrim(tag,'*') k,CAST(tijd_lokaal AS TIMESTAMPTZ) t FROM read_parquet('{path}') WHERE melding='Test actief' AND richting='Komt'),
        p AS(SELECT rtrim(tag,'*') k,CAST(tijd_lokaal AS TIMESTAMPTZ) t FROM read_parquet('{path}') WHERE melding='Test actief' AND richting='komt')
        SELECT count(*),count(*) FILTER(WHERE d<=5),count(*) FILTER(WHERE d IS NULL),count(*) FILTER(WHERE d BETWEEN 3595 AND 3605 OR d BETWEEN 7195 AND 7205),min(d)
        FROM (SELECT s.k,s.t,(SELECT min(abs(epoch(p.t-s.t))) FROM p WHERE p.k=s.k) d FROM s)""").fetchone()
    n_table = con.execute("SELECT count(*) FROM fact_test_run WHERE run_format='system' AND stream=?", [stream]).fetchone()[0]
    extra(f'X-P02-{stream}', dict(system_starts=rows[0], plc_within_5s=rows[1], object_without_plc_start=rows[2], plc_at_1h_or_2h_offset=rows[3],
                                  min_offset_s=rows[4], system_runs_in_fact_test_run=n_table), rows[3] == 0 and rows[0] - rows[1] == n_table,
          'extra runs in fact_test_run equal system starts without a PLC start within 5 s; no 1 h or 2 h offsets (timezone check)')

# Placeholder masks globally consistent with dim_placeholder (placeholder rows by label equal flagged statistics)
r = con.execute("""SELECT (SELECT sum(rows) FROM dim_placeholder WHERE label='placeholder'),
    (SELECT sum(bit_count(placeholder_mask)) FROM fm),(SELECT sum(rows) FROM dim_placeholder WHERE label='unknown'),(SELECT sum(bit_count(suspect_mask)) FROM fm)""").fetchone()
extra('X-MASK-totals', dict(placeholder_rows_dim=r[0], placeholder_bits_fact=r[1], unknown_rows_dim=r[2], suspect_bits_fact=r[3]), r[0] == r[1] and r[2] == r[3],
      'dim_placeholder rows per label equal the statistic bits set in fact_measurement')

# Chart table in section 9: tube 1 fan 2 motor current daily values 2026-10-06 to 2026-10-14
r = con.execute("""SELECT s.signal_id,s.display_name_en,count(*),max(d."max") FROM dim_signal s JOIN dim_object o USING(object_key) JOIN agg_signal_daily d USING(signal_id)
    WHERE o.object_class='physical_fan' AND o.display_name_en='Tube 1 fan 2' AND s.quantity='Motorstroom' AND NOT s.is_backup AND d.local_date BETWEEN DATE '2026-10-06' AND DATE '2026-10-14' GROUP BY 1,2""").fetchall()
extra('X-CHART-fan2', r, len(r) == 1, 'signal for page section 9 resolves to exactly one non-backup signal')

with (OUTDIR / 'f2_verifier_extra_checks.csv').open('w', newline='', encoding='utf-8') as fh:
    w = csv.DictWriter(fh, fieldnames=list(extras[0]))
    w.writeheader()
    w.writerows(extras)
print('spot checks passed', sum(x['passed'] for x in results), 'of', len(results), '| extra passed', sum(x['passed'] for x in extras), 'of', len(extras))
