"""EV-VF2-pagenumbers: recompute 6 numbers shown on the draft F2 page directly from tables and source."""
import duckdb
T = 'foundation_output/tables'
LB = 'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek/bedrijfsvoering_plus.parquet'
con = duckdb.connect(); con.execute("SET memory_limit='9GB'; SET threads=12; SET TimeZone='UTC'")
q = lambda s: con.execute(s).fetchall()
print('hourly rows (page 2,163,961):', q(f"SELECT count(*) FROM read_parquet('{T}/agg_signal_hourly/month=*/*.parquet')"))
print('June placeholder values (page 289,015) and all out of range (page 71,384):', q(f"""SELECT sum(bit_count(placeholder_mask)) FILTER(WHERE month='2026-06'), sum(bit_count(out_of_range_mask))
    FROM read_parquet('{T}/fact_measurement/month=*/*.parquet', hive_partitioning=true)"""))
print('fan_running primary episodes and hours (page 1,586; 186.16):', q(f"SELECT count(*), round(sum(duration_s)/3600,2) FROM read_parquet('{T}/fact_episode.parquet') WHERE family_group='fan_running' AND is_primary_for_analysis"))
print('logbook June JLA system-format starts (page 102):', q(f"""SELECT count(*) FROM read_parquet('{LB}') WHERE melding='Test actief' AND richting='Komt'
    AND strftime(tijd_lokaal AT TIME ZONE 'Europe/Amsterdam','%Y-%m')='2026-06' AND tag_code LIKE 'JLA%'"""))
print('dim_label rows (page 867):', q(f"SELECT count(*) FROM read_parquet('{T}/dim_label.parquet')"))
print('15 July incident (page 2026-07-15 20:01 local, 18.44 h, IW):', q(f"""SELECT strftime(start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m-%d %H:%M'), round(duration_h,2), max_level
    FROM read_parquet('{T}/fact_incident.parquet') WHERE is_default AND start_utc BETWEEN TIMESTAMPTZ '2026-07-15 12:00:00+00' AND TIMESTAMPTZ '2026-07-15 23:00:00+00'"""))
