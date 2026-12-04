"""EV-VF2-macro: the bettl.duckdb window macros reproduce 3 pre-cut windows exactly (rows and content hash)."""
import duckdb
con = duckdb.connect('foundation_output/bettl.duckdb', read_only=True)
con.execute("SET TimeZone='UTC'; SET threads=12; SET memory_limit='9GB'")
for wid in ['incident:INC:10:14', 'test_run:RUN:logbook:8372754', 'incident:INC:10:21']:
    a, b = con.execute('SELECT start_utc,end_utc FROM measurement_window_index WHERE window_id=?', [wid]).fetchone()
    objs = [r[0] for r in con.execute('SELECT DISTINCT object_key FROM measurement_window WHERE window_id=?', [wid]).fetchall()]
    sids = [r[0] for r in con.execute('SELECT DISTINCT signal_id FROM measurement_window WHERE window_id=?', [wid]).fetchall()]
    h = 'sum(hash(signal_id,ts_utc,v_value,v_avg,v_min,v_max,null_mask,placeholder_mask,suspect_mask,out_of_range_mask))'
    w = con.execute(f'SELECT count(*),{h} FROM measurement_window WHERE window_id=?', [wid]).fetchone()
    m1 = con.execute(f'SELECT count(*),{h} FROM measurement_window_by_object(?,?,?)', [objs, a, b]).fetchone()
    m2 = con.execute(f'SELECT count(*),{h} FROM measurement_window_by_signal(?,?,?)', [sids, a, b]).fetchone()
    print(wid, 'window', w[0], 'by_object', m1[0], 'by_signal', m2[0], 'same', w == m1 == m2)
