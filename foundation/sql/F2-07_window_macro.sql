CREATE OR REPLACE MACRO measurement_window_by_signal(signal_ids, start_utc, end_utc) AS TABLE
    SELECT f.* FROM fact_measurement f
    WHERE list_contains(signal_ids, f.signal_id) AND f.ts_utc BETWEEN start_utc AND end_utc
    ORDER BY f.signal_id, f.ts_utc;
CREATE OR REPLACE MACRO measurement_window_by_object(object_keys, start_utc, end_utc) AS TABLE
    SELECT s.object_key, f.* FROM fact_measurement f JOIN dim_signal s USING(signal_id)
    WHERE list_contains(object_keys, s.object_key) AND f.ts_utc BETWEEN start_utc AND end_utc
    ORDER BY f.signal_id, f.ts_utc;
