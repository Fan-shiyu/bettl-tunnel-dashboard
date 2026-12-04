"""EV-VF2-meanrange: verifier check that summary mean lies within [min, max] and placeholder contamination of Average."""
import duckdb
T = 'foundation_output/tables'
con = duckdb.connect(); con.execute("SET memory_limit='9GB'; SET threads=12; SET TimeZone='UTC'")
for name, src in [('hourly', f"read_parquet('{T}/agg_signal_hourly/month=*/*.parquet', hive_partitioning=true)"), ('daily', f"read_parquet('{T}/agg_signal_daily.parquet')")]:
    r = con.execute(f"""SELECT count(*), count(*) FILTER(WHERE mean < "min" - 1e-9 OR mean > "max" + 1e-9), count(DISTINCT signal_id) FILTER(WHERE mean < "min" - 1e-9 OR mean > "max" + 1e-9),
        count(*) FILTER(WHERE n_placeholder>0), count(*) FILTER(WHERE n_placeholder>0 AND (mean < "min" - 1e-9 OR mean > "max" + 1e-9)) FROM {src}""").fetchone()
    print(name, dict(rows=r[0], mean_outside_min_max=r[1], signals=r[2], rows_with_placeholder=r[3], outside_and_placeholder=r[4]))
# minutes where Min or Max is a placeholder but Average is kept as valid
r = con.execute(f"""SELECT count(*) FILTER(WHERE placeholder_mask & 12 > 0 AND placeholder_mask & 2 = 0 AND v_avg IS NOT NULL),
    count(*) FILTER(WHERE placeholder_mask & 12 > 0 AND placeholder_mask & 2 = 0 AND v_avg IS NOT NULL AND out_of_range_mask & 2 > 0),
    count(*) FILTER(WHERE placeholder_mask > 0) FROM read_parquet('{T}/fact_measurement/month=*/*.parquet', hive_partitioning=true)""").fetchone()
print('minutes with placeholder Min/Max but Average kept valid', r[0], 'of which Average out of range', r[1], 'minutes with any placeholder', r[2])
print(con.execute(f"SELECT signal_id,value,rows,label,candidate_kind,in_all_statistics,statistics FROM read_parquet('{T}/dim_placeholder.parquet') WHERE signal_id IN (142,193,195) ORDER BY 1,2").fetchall())
print(con.execute(f"SELECT signal_id,quantity,unit,plausible_low,plausible_high FROM read_parquet('{T}/dim_signal.parquet') WHERE signal_id IN (142,193,195)").fetchall())
