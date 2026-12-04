"""EV-VF2-backup: backup to primary pairing check; agreement of each backup with every primary signal of the same object."""
import duckdb
T = 'foundation_output/tables'
con = duckdb.connect(); con.execute("SET memory_limit='9GB'; SET threads=12; SET TimeZone='UTC'")
con.execute(f"CREATE VIEW fm AS SELECT * FROM read_parquet('{T}/fact_measurement/month=*/*.parquet', hive_partitioning=true)")
con.execute(f"CREATE VIEW s AS SELECT * FROM read_parquet('{T}/dim_signal.parquet')")
print(con.execute("SELECT b.signal_id,b.primary_signal_id,b.display_name_en,b.months_present,p.months_present FROM s b JOIN s p ON p.signal_id=b.primary_signal_id WHERE b.is_backup ORDER BY 1").fetchall())
rows = con.execute("""WITH pairs AS(SELECT b.signal_id bid,c.signal_id cid,b.primary_signal_id=c.signal_id assigned FROM s b JOIN s c ON c.object_key=b.object_key AND NOT c.is_backup AND c.unit=b.unit WHERE b.is_backup)
  SELECT bid,cid,assigned,count(*),round(100.0*count(*) FILTER(WHERE fb.v_avg IS NOT DISTINCT FROM fc.v_avg)/count(*),2),
         round(100.0*count(*) FILTER(WHERE abs(fb.v_avg-fc.v_avg)<=0.01*greatest(abs(fc.v_avg),1))/count(*),2), round(corr(fb.v_avg,fc.v_avg),4)
  FROM pairs JOIN fm fb ON fb.signal_id=bid JOIN fm fc ON fc.signal_id=cid AND fc.ts_utc=fb.ts_utc GROUP BY 1,2,3 ORDER BY 1,5 DESC""").fetchall()
for r in rows: print(r)
