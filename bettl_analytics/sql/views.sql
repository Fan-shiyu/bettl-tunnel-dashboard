-- Temporary views live in memory. The foundation database remains read-only.
CREATE OR REPLACE TEMP VIEW incident_primary_driver AS
WITH candidates AS (
    SELECT l.incident_id, l.object_key,
           bool_or(l.relation = 'start_match') AS start_match,
           bool_or(l.relation = 'end_match') AS end_match,
           bool_or(coalesce(o.in_rules, l.in_rules, false)) AS in_rules,
           min(abs(l.offset_s)) AS closest_offset_s,
           max(o.object_class) AS object_class,
           max(o.system_code) AS system_code,
           max(o.display_name_en) AS display_name_en
    FROM link_incident_driver l
    LEFT JOIN dim_object o USING(object_key)
    WHERE l.relation IN ('start_match', 'end_match')
    GROUP BY l.incident_id, l.object_key
), ranked AS (
    SELECT *, CASE WHEN start_match AND end_match THEN 3 WHEN start_match THEN 2 ELSE 1 END AS match_score,
           row_number() OVER (PARTITION BY incident_id ORDER BY
              CASE WHEN start_match AND end_match THEN 3 WHEN start_match THEN 2 ELSE 1 END DESC,
              in_rules DESC, coalesce(object_class <> 'other', false) DESC,
              closest_offset_s, object_key) AS driver_rank
    FROM candidates
)
SELECT i.incident_id, r.object_key AS driver_object_key,
       coalesce(r.system_code, 'Unattributed') AS driver_system_code,
       coalesce(r.display_name_en, 'Unattributed') AS driver_display_name,
       r.object_class AS driver_object_class,
       CASE WHEN r.start_match AND r.end_match THEN 'Both start and end match'
            WHEN r.start_match THEN 'Start match' WHEN r.end_match THEN 'End match'
            ELSE 'Unattributed' END AS match_type,
       coalesce(r.match_score, 0) AS match_score,
       coalesce(r.in_rules, false) AS driver_in_rules
FROM fact_incident i LEFT JOIN ranked r ON i.incident_id = r.incident_id AND r.driver_rank = 1;

CREATE OR REPLACE TEMP VIEW analytics_warnings AS
SELECT i.*, p.* EXCLUDE(incident_id),
       timezone('Europe/Amsterdam', i.start_utc) AS start_local,
       timezone('Europe/Amsterdam', i.end_utc) AS end_local,
       cast(timezone('Europe/Amsterdam', i.start_utc) AS DATE) AS start_date,
       coalesce(s.label_en, d.name_en, 'Unattributed') AS driver_system
FROM fact_incident i JOIN incident_primary_driver p USING(incident_id)
LEFT JOIN dim_system d ON p.driver_system_code = d.system_code
LEFT JOIN dim_label s ON s.label_type = 'system_code' AND s.raw_value = p.driver_system_code;

-- Topic B: outages (component unavailable episodes, plus limited availability as a variant).
-- Unknown ends stay NULL here; analysis code treats them as open until the observation end.
CREATE OR REPLACE TEMP VIEW b_outage_base AS
SELECT e.episode_id, e.object_key, e.tag_dubbel, e.start_utc, e.end_utc, e.duration_s, e.end_status,
       e."window" AS start_window,
       CASE WHEN e.family_group = 'component_unavailable' THEN 'unavailable' ELSE 'limited' END AS availability,
       o.display_name_en, o.system_code, o.object_class, o.tube, o.building_part, o.kilometre, o.tag_code,
       coalesce(ls.label_en, o.system_code) AS system_label_source,
       coalesce(lc.label_en, replace(o.object_class, '_', ' ')) AS class_label
FROM fact_episode e
JOIN dim_object o USING(object_key)
LEFT JOIN dim_label ls ON ls.label_type = 'system_code' AND ls.raw_value = o.system_code
LEFT JOIN dim_label lc ON lc.label_type = 'object_class' AND lc.raw_value = o.object_class
WHERE e.is_primary_for_analysis
  AND (e.family_group = 'component_unavailable' OR e.state = 'Beperkt beschikbaar');

-- An outage is warned when an overlapping default-merge warning was raised or cleared together with
-- this outage: the object is a start match driver and the warning starts within 2 seconds of the
-- outage start, or an end match driver and the warning ends within 2 seconds of the outage end.
-- The warning's phase (window) is kept so the app can follow the commissioning filter.
CREATE OR REPLACE TEMP VIEW b_warned_link AS
SELECT DISTINCT b.episode_id, i.incident_id, i."window" AS incident_window
FROM b_outage_base b
JOIN link_incident_driver l ON l.object_key = b.object_key AND l.relation IN ('start_match', 'end_match')
JOIN fact_incident i ON i.incident_id = l.incident_id AND i.is_default
WHERE i.start_utc < coalesce(b.end_utc, TIMESTAMPTZ '2026-10-27 23:00:00+00')
  AND i.end_utc > b.start_utc
  AND ((l.relation = 'start_match' AND abs(epoch(i.start_utc) - epoch(b.start_utc)) <= 2)
    OR (l.relation = 'end_match' AND b.end_utc IS NOT NULL AND abs(epoch(i.end_utc) - epoch(b.end_utc)) <= 2));
