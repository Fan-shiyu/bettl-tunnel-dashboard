"""EV-VF2-fanlink: does each fan motor current signal carry current during its own fan's logbook fan_running episodes (signal-to-object linkage)?"""
import duckdb
T = 'foundation_output/tables'
con = duckdb.connect(); con.execute("SET memory_limit='9GB'; SET threads=12; SET TimeZone='UTC'")
con.execute(f"CREATE VIEW fm AS SELECT signal_id,ts_utc,v_avg,v_max FROM read_parquet('{T}/fact_measurement/month=*/*.parquet', hive_partitioning=true)")
rows = con.execute(f"""WITH sig AS(SELECT s.signal_id,s.object_key,o.display_name_en FROM read_parquet('{T}/dim_signal.parquet') s JOIN read_parquet('{T}/dim_object.parquet') o USING(object_key)
      WHERE o.object_class='physical_fan' AND s.quantity='Motorstroom' AND NOT s.is_backup),
    ep AS(SELECT object_key,start_utc,end_utc FROM read_parquet('{T}/fact_episode.parquet') WHERE family_group='fan_running' AND is_primary_for_analysis AND end_utc IS NOT NULL AND duration_s>=180),
    m AS(SELECT sig.signal_id,sig.display_name_en,f.ts_utc,f.v_max,EXISTS(SELECT 1 FROM ep WHERE ep.object_key=sig.object_key AND f.ts_utc>ep.start_utc+INTERVAL 1 MINUTE AND f.ts_utc<=ep.end_utc) own
      FROM sig JOIN fm f USING(signal_id))
    SELECT signal_id,display_name_en,count(*) FILTER(WHERE own) own_min,round(avg((v_max>1)::INT) FILTER(WHERE own),3) on_share_own,round(avg((v_max>1)::INT) FILTER(WHERE NOT own),4) on_share_other,max(v_max)
    FROM m GROUP BY 1,2 ORDER BY 1""").fetchall()
for r in rows: print(r)
