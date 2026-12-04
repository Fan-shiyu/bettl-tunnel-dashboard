"""F2-07 window function: minute rows with flags for chosen signals or objects and a UTC time range.

Python:
    import duckdb, sys; sys.path.insert(0, 'foundation/src')
    from windows import get_window
    con = duckdb.connect('foundation_output/bettl.duckdb', read_only=True)
    rows = get_window(con, '2026-10-01 08:00', '2026-10-01 09:00', object_keys=['*T.10=JLA100JL02'])

SQL (macros are stored in foundation_output/bettl.duckdb and in foundation/sql/F2-07_window_macro.sql):
    SELECT * FROM measurement_window_by_signal([12, 13], TIMESTAMPTZ '2026-10-01 08:00+00', TIMESTAMPTZ '2026-10-01 09:00+00');
    SELECT * FROM measurement_window_by_object(['*T.10=JLA100JL02'], TIMESTAMPTZ '2026-10-01 08:00+00', TIMESTAMPTZ '2026-10-01 09:00+00');

Boundaries: rows whose minute-end timestamp ts_utc lies in [start_utc, end_utc], inclusive.
The views fact_measurement and dim_signal must exist on the connection.
"""
from __future__ import annotations

MACRO_SQL = """CREATE OR REPLACE MACRO measurement_window_by_signal(signal_ids, start_utc, end_utc) AS TABLE
    SELECT f.* FROM fact_measurement f
    WHERE list_contains(signal_ids, f.signal_id) AND f.ts_utc BETWEEN start_utc AND end_utc
    ORDER BY f.signal_id, f.ts_utc;
CREATE OR REPLACE MACRO measurement_window_by_object(object_keys, start_utc, end_utc) AS TABLE
    SELECT s.object_key, f.* FROM fact_measurement f JOIN dim_signal s USING(signal_id)
    WHERE list_contains(object_keys, s.object_key) AND f.ts_utc BETWEEN start_utc AND end_utc
    ORDER BY f.signal_id, f.ts_utc;
"""


def install_macros(con):
    con.execute(MACRO_SQL)


def get_window(con, start_utc, end_utc, signal_ids=None, object_keys=None, as_dicts=True):
    """Return minute rows (with flag masks) for signal IDs and/or object keys between two UTC instants.

    start_utc and end_utc are strings or datetimes interpreted as UTC. At least one of
    signal_ids and object_keys must be given; when both are given the union of signals is used.
    """
    if not signal_ids and not object_keys:
        raise ValueError('Give signal_ids or object_keys.')
    ids = list(signal_ids or [])
    if object_keys:
        ids += [r[0] for r in con.execute('SELECT signal_id FROM dim_signal WHERE list_contains(?, object_key)', [list(object_keys)]).fetchall()]
    ids = sorted(set(int(i) for i in ids))
    cur = con.execute("""SELECT s.object_key, f.* FROM fact_measurement f JOIN dim_signal s USING(signal_id)
        WHERE list_contains(?, f.signal_id) AND f.ts_utc BETWEEN CAST(? AS TIMESTAMP) AT TIME ZONE 'UTC' AND CAST(? AS TIMESTAMP) AT TIME ZONE 'UTC'
        ORDER BY f.signal_id, f.ts_utc""", [ids, str(start_utc).replace('+00:00', ''), str(end_utc).replace('+00:00', '')])
    if not as_dicts:
        return cur
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]
