"""Part A of F2: patch the F1 event foundation (P-01 to P-04, P-06; P-05 lives in tests/run_all.py).

Run after `python foundation/src/build.py`. The patch reads the pristine F1 copies
(<name>_v1.parquet, created on first run) and rewrites only the patched tables:
dim_object, fact_episode, link_incident_driver, fact_test_run, agg_daily_object and
agg_daily_system. Source data and every other F1 output stay untouched.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from f2_common import (PATCHED_F1, REPORTS, TABLES, Evidence, connect, literal, posix, register_arrow, rows_of,
                       sha, write_csv)

MANIFEST = REPORTS / 'f1_patch_manifest.json'
TYP = "regexp_replace(coalesce(typical,''),'^DI-[0-9A-Z-]+ MMI Specificatie - ','')"

# P-03 object classes. First match wins; the seven F1 classes keep their F1 rules, and
# train-detection (CSA) objects are refined by typical before the F1 train_detector fallback.
# Columns available: description, typ (typical without its document prefix), system_code, object_key.
CLASS_RULES = [
    ('physical_fan', "description LIKE 'Tunnelventilator %'", 'F1 rule: description Tunnelventilator n'),
    ('ventilation_system', "description='Tunnelventilatie'", 'F1 rule: description Tunnelventilatie'),
    ('drainage_pump', "description LIKE 'Vloeistofafvoerpomp %'", 'F1 rule: description Vloeistofafvoerpomp n'),
    ('availability_indicator', "object_key LIKE '%=BI'", 'F1 rule: tag BI'),
    ('train_standstill_detection', "system_code='CSA' AND typ IN ('TSD sectie','Treinstilstanddetectiesysteem')", 'Typical TSD sectie or Treinstilstanddetectiesysteem (train standstill detection)'),
    ('track_section', "system_code='CSA' AND typ='Spoorsectie'", 'Typical Spoorsectie (track section)'),
    ('railway_signal', "system_code='CSA' AND typ LIKE 'Sein %'", 'Typical Sein A or Sein B (trackside signal)'),
    ('running_direction', "system_code='CSA' AND typ='Rijrichting'", 'Typical Rijrichting (running direction of a track)'),
    ('train_detector', "system_code='CSA'", 'F1 rule: remaining system CSA objects (Treindetector, tube train detection)'),
    ('public_address', "system_code='PJA' OR lower(description) LIKE '%omroep%'", 'F1 rule: system PJA or description contains omroep'),
    ('fire_pump', "system_code='SGA' AND typ='Pomp'", 'System SGA, typical Pomp (Brandblus pomp)'),
    ('fire_main_system', "typ='Blusleiding Systeem'", 'Typical Blusleiding Systeem'),
    ('fire_main_valve', "system_code='SGA' AND lower(typ) LIKE '%klep%'", 'System SGA, typical hand- or motor-operated valve (klep)'),
    ('fire_main_pressure_sensor', "system_code='SGA' AND typ='Analoge meting'", 'System SGA, typical Analoge meting (pressure measurement)'),
    ('smoke_hatch', "typ='Registerklep' OR description LIKE 'Rookluik%'", 'Typical Registerklep or description Rookluik'),
    ('smoke_exhaust_system', "system_code='JLB' AND description='Rook Warmte Afvoer'", 'System JLB, description Rook Warmte Afvoer'),
    ('overpressure_ventilation', "system_code='JLB' AND description='Overdrukventilatie'", 'System JLB, description Overdrukventilatie'),
    ('fire_alarm_panel', "typ='Brandmeldcentrale'", 'Typical Brandmeldcentrale'),
    ('manual_call_point', "typ='Handbrandmelder'", 'Typical Handbrandmelder'),
    ('fire_detector', "typ='Automatische melder'", 'Typical Automatische melder (automatic fire detector)'),
    ('heat_detector', "typ='Lineaire thermische melder'", 'Typical Lineaire thermische melder (linear heat detector)'),
    ('heat_detector_unit', "typ='Lineaire thermische melder unit'", 'Typical Lineaire thermische melder unit'),
    ('lighting_system', "typ='Tunnelverlichting systeem'", 'Typical Tunnelverlichting systeem'),
    ('lighting_group', "typ IN ('Verlichting','Verlichting Algemeen','Contour- en accentverlichting')", 'Typical Verlichting, Verlichting Algemeen or Contour- en accentverlichting'),
    ('escape_door', "typ LIKE 'Vluchtdeur%'", 'Typical Vluchtdeur met vergrendeling'),
    ('lift', "system_code='SMC'", 'System SMC (lifts)'),
    ('ups', "system_code='EUE' OR typ='UPS'", 'System EUE or typical UPS'),
    ('energy_monitor', "typ='Energiemonitor'", 'Typical Energiemonitor'),
    ('energy_manager', "system_code='XZK'", 'System XZK (Energiemanager)'),
    ('mains_monitor', "description LIKE 'Netwachter%'", 'Description Netwachter'),
    ('arc_flash_detector', "description LIKE 'Vlamboogdet%'", 'Description Vlamboogdet. (arc flash detection)'),
    ('voltage_presence', "description LIKE 'Span%Aanw%' OR description LIKE 'Spanning aanwezig%'", 'Description Span. Aanw. or Spanning aanwezig'),
    ('switchgear', "typ IN ('EV schakel systeem','Vermogenschakelaar vertikaal')", 'Typical EV schakel systeem or Vermogenschakelaar'),
    ('electrical_protection', "system_code='EFB'", 'System EFB (protection signals)'),
    ('weather_sensor', "system_code='CUA'", 'System CUA (weather installation)'),
    ('water_level_sensor', "system_code='JPA' AND description LIKE 'Niveau%'", 'System JPA, description Niveau'),
    ('drainage_cellar', "system_code='JPA' AND typ LIKE 'Vloeistofkelder%'", 'System JPA, typical Vloeistofkelder'),
    ('escape_route_sign', "system_code='PHZ'", 'System PHZ (escape route signs)'),
    ('warning_signal', "typ='Waarschuwingssignalering'", 'Typical Waarschuwingssignalering'),
    ('network_switch', "system_code='EWG'", 'System EWG (network switches)'),
    ('control_computer', "system_code IN ('ZAB','KETENTEST','ZKA')", 'Systems ZAB, KETENTEST, ZKA (PLC, remote I/O, server cabinet)'),
    ('tube_mode', "system_code='BUISMODE'", 'System BUISMODE'),
    ('operator_alarm', "system_code='OA'", 'System OA (operator alarm timers)'),
    ('test_planning', "system_code='ZHC'", 'System ZHC (automatic test planning)'),
    ('communication', "system_code IN ('EWC','EWD','EWF','PZA')", 'Systems EWC, EWD, EWF, PZA (radio, telephone, CCTV, intercom)'),
]
CLASS_LABEL = {
    'physical_fan': 'fan', 'ventilation_system': 'tunnel ventilation system', 'drainage_pump': 'pump',
    'availability_indicator': 'availability indicator', 'train_standstill_detection': 'train standstill detection',
    'track_section': 'track section', 'railway_signal': 'signal', 'running_direction': 'running direction',
    'train_detector': 'train detector', 'public_address': 'public address and alarm system', 'fire_pump': 'fire pump',
    'fire_main_system': 'fire main system', 'fire_main_valve': 'fire main valve', 'fire_main_pressure_sensor': 'fire main pressure sensor',
    'smoke_hatch': 'smoke hatch', 'smoke_exhaust_system': 'smoke and heat exhaust system', 'overpressure_ventilation': 'overpressure ventilation',
    'fire_alarm_panel': 'fire alarm panel', 'manual_call_point': 'manual fire call point', 'fire_detector': 'automatic fire detector',
    'heat_detector': 'linear heat detector', 'heat_detector_unit': 'linear heat detector unit', 'lighting_system': 'lighting system',
    'lighting_group': 'lighting group', 'escape_door': 'door', 'lift': 'lift', 'ups': 'UPS (battery backup power)',
    'energy_monitor': 'energy monitor', 'energy_manager': 'energy manager', 'mains_monitor': 'mains monitor',
    'arc_flash_detector': 'arc flash detector', 'voltage_presence': 'voltage presence signal', 'switchgear': 'switchgear',
    'electrical_protection': 'electrical protection signal', 'weather_sensor': 'weather sensor', 'water_level_sensor': 'water level sensor',
    'drainage_cellar': 'pump cellar', 'escape_route_sign': 'escape route sign', 'warning_signal': 'warning signal',
    'network_switch': 'network switch', 'control_computer': 'control computer', 'tube_mode': 'tube operating mode',
    'operator_alarm': 'operator alarm timer', 'test_planning': 'test planning', 'communication': 'communication system', 'other': 'object'}
PLACE = {'T.00': 'Tunnel-wide', 'T.01': 'Platform 1', 'T.02': 'Platform 2/3', 'T.03': 'Platform 4', 'T.10': 'Tube 1',
         'T.11': 'Tube 1 track AB', 'T.12': 'Tube 1 track BB', 'T.20': 'Tube 2', 'T.21': 'Tube 2 track CB', 'T.22': 'Tube 2 track DB',
         'T.81': 'North pump cellar', 'T.91': 'Station building', 'T.92': 'Bicycle shed', 'T.93': 'Technical room 1',
         'T.94': 'Technical room 2', 'T.95': 'Technical room 3', 'T.96': 'Emergency exit 5', 'T.97': 'Emergency exit 2',
         'T.98': 'Emergency exit 3', 'T.99': 'Emergency exit 4'}
FAN_STATES = {'ingeschakeld rechtsom': 'clockwise', 'ingeschakeld linksom': 'anticlockwise'}


def class_case():
    return 'CASE ' + ' '.join(f'WHEN {cond} THEN {literal(name)}' for name, cond, _ in CLASS_RULES) + " ELSE 'other' END"


def display_name(row, system_names):
    """Proposal: short plain-English object name from class, place and number."""
    cls, part, desc = row['object_class'], row['building_part'] or '', row['description'] or ''
    number = re.search(r'(\d+)\s*$', desc)
    number = str(int(number.group(1))) if number else ''
    place = PLACE.get(part, part or 'Unknown location')
    if cls == 'physical_fan':
        return f"Tube {row['tube']} fan {number}"
    if cls == 'ventilation_system':
        return f"Tube {row['tube']} tunnel ventilation system"
    if cls == 'drainage_pump':
        cellar = 'North pump cellar' if part == 'T.81' else 'South pump cellar' if part == 'T.95' else place
        return f'{cellar}, pump {number}'
    if cls == 'drainage_cellar':
        return 'North pump cellar' if part == 'T.81' else 'South pump cellar' if part == 'T.95' else f'{place} pump cellar'
    if cls == 'public_address':
        return 'Public address and alarm system'
    if cls == 'fire_pump':
        return f'Fire main, fire pump {number}'
    if cls == 'fire_main_system':
        return 'Fire main system'
    if cls == 'fire_main_valve':
        kind = 'hand-operated valve' if 'hand' in desc.lower() else 'motor-operated valve' if 'motor' in desc.lower() else 'shut-off valve'
        return f'Fire main, {kind}' + (f' {number}' if number else '')
    if cls == 'fire_main_pressure_sensor':
        return 'Fire main, inlet pressure' if 'voordruk' in desc.lower() else f'Fire main, outlet pressure {number}'
    if cls == 'availability_indicator':
        return f'{place} availability indicator'
    if cls == 'track_section' or cls == 'train_standstill_detection' or cls == 'train_detector' or cls == 'railway_signal':
        track = re.search(r'\b([A-D]B)\b', desc)
        label = CLASS_LABEL[cls]
        tube = 'Tube 1' if part in ('T.10', 'T.11', 'T.12') else 'Tube 2' if part in ('T.20', 'T.21', 'T.22') else place
        ident = re.search(r'(sectie|sein)\s+(\S+)\s*$', desc) or re.search(r'()\b(\d+)\b', desc)
        ident = str(int(ident.group(2))) if ident and ident.group(2).isdigit() else ident.group(2) if ident else number
        return f"{tube} {'track ' + track.group(1) + ' ' if track else ''}{label}" + (f' {ident}' if ident else '')
    if cls == 'running_direction':
        track = re.search(r'\b([A-D]B)\b', desc)
        return f"Track {track.group(1) if track else part} running direction"
    label = CLASS_LABEL.get(cls)
    if cls == 'other':
        label = (system_names.get(row['system_code']) or 'object').lower()
    return f'{place} {label}' + (f' {number}' if number else '')


def ensure_backups():
    """Keep a pristine copy of every patched F1 table; refuse to patch over an unrecognised table."""
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8')) if MANIFEST.exists() else {}
    for name in PATCHED_F1:
        current, backup = TABLES / f'{name}.parquet', TABLES / f'{name}_v1.parquet'
        if not backup.exists():
            shutil.copy2(current, backup)
            print(f'backup {backup.name}', flush=True)
        elif manifest.get(name) and sha(current) != manifest[name]:
            raise SystemExit(f'{name}.parquet differs from the last patched output. If F1 was rebuilt, delete '
                             f'{backup.name} so the new F1 table becomes the baseline, then rerun the patch.')


def main():
    ensure_backups()
    con, settings = connect()
    ev = Evidence(con)
    ev.runtime['settings_f1_patch'] = settings
    for name in PATCHED_F1:
        con.execute(f"CREATE VIEW {name}_v1 AS SELECT * FROM read_parquet({literal(posix(TABLES / (name + '_v1.parquet')))})")
    for name in ['fact_incident', 'dim_calendar', 'dim_system']:
        con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet({literal(posix(TABLES / (name + '.parquet')))})")
    con.execute(f"CREATE VIEW fact_event AS SELECT * FROM read_parquet({literal(posix(TABLES / 'fact_event' / '**/*.parquet'))},hive_partitioning=true)")
    con.execute("CREATE MACRO norm(s) AS lower(regexp_replace(trim(nfc_normalize(s)), '\\s+', ' ', 'g'))")
    started = time.perf_counter()

    # P-03 and P-06: object classes and display names.
    write_csv(REPORTS / 'f2_object_class_rules.csv', [dict(order=i + 1, object_class=n, rule_sql=c, basis=b) for i, (n, c, b) in enumerate(CLASS_RULES)]
              + [dict(order=len(CLASS_RULES) + 1, object_class='other', rule_sql='no rule above matches', basis='Fallback')])
    classified = rows_of(con, f"SELECT object_key,building_part,tube,system_code,description,{class_case()} object_class FROM (SELECT *,{TYP} typ FROM dim_object_v1)")
    systems = {r['system_code']: re.sub(r'^Proposed: ', '', r['name_en'] or '') for r in rows_of(con, 'SELECT system_code,name_en FROM dim_system')}
    names = {}
    for row in classified:
        names[row['object_key']] = display_name(row, systems)
    counts = {}
    for key, name in names.items():
        counts[name] = counts.get(name, 0) + 1
    tags = {r['object_key']: r['object_key'].split('=', 1)[-1] for r in classified}
    register_arrow(con, 'display_names', [dict(object_key=k, display_name_en=(v if counts[v] == 1 else f'{v} ({tags[k]})')) for k, v in names.items()])
    ev.table('EV-F2-P03-01', 'P-03', 'dim_object', f"""SELECT o.* EXCLUDE(object_class,typ),{class_case()} object_class,n.display_name_en
        FROM (SELECT *,{TYP} typ FROM dim_object_v1) o LEFT JOIN display_names n USING(object_key)""",
             'P-03 and P-06: rule-based object classes and proposed English display names')
    ev.csv('EV-F2-P03-02', 'P-03', 'Object class counts with primary logbook rows and share of rows',
           "SELECT object_class,count(*) objects,sum(logbook_rows_primary) logbook_rows_primary,round(100.0*sum(logbook_rows_primary)/(SELECT sum(logbook_rows_primary) FROM dim_object),3) pct_rows FROM dim_object GROUP BY 1 ORDER BY 2 DESC,1")
    ev.csv('EV-F2-P03-03', 'P-03', 'Class change matrix F1 class to patched class',
           "SELECT v.object_class f1_class,n.object_class patched_class,count(*) objects FROM dim_object_v1 v JOIN dim_object n USING(object_key) GROUP BY 1,2 ORDER BY 1,2")
    ev.csv('EV-F2-P06-01', 'P-06', 'Display name completeness and uniqueness',
           "SELECT count(*) objects,count(display_name_en) named,count(DISTINCT display_name_en) distinct_names,max(length(display_name_en)) max_length FROM dim_object")

    # P-04: fan running state (R1 episodes of the fan's own Ingeschakeld Rechtsom/Linksom state, class actief).
    ev.csv('EV-F2-P04-01', 'P-04', 'Physical fan message vocabulary with counts (stream, message, class, direction)',
           "SELECT e.stream,e.melding,e.klasse,e.richting,count(*) rows,count(*) FILTER(WHERE e.is_primary_for_analysis) primary_rows,count(DISTINCT e.object_key) fans FROM fact_event e JOIN dim_object d USING(object_key) WHERE d.object_class='physical_fan' GROUP BY ALL ORDER BY rows DESC,2,3,4")
    fan_case = ' '.join(f"WHEN norm(e.state)={literal(k)} THEN {literal(v)}" for k, v in FAN_STATES.items())
    ev.table('EV-F2-P04-02', 'P-04', 'fact_episode', f"""WITH fans AS(SELECT e.episode_id,CASE {fan_case} END direction FROM fact_episode_v1 e
        JOIN dim_object d USING(object_key) JOIN fact_event s ON s.event_id=e.start_event_id
        WHERE d.object_class='physical_fan' AND s.klasse='actief' AND norm(e.state) IN ({','.join(literal(k) for k in FAN_STATES)}))
        SELECT e.* REPLACE(CASE WHEN f.episode_id IS NOT NULL THEN 'fan_running' ELSE e.family_group END AS family_group,
          CASE WHEN f.episode_id IS NULL THEN e.long_class WHEN e.duration_s<=604800 OR e.duration_s IS NULL THEN NULL
               WHEN e.duplicate_starts>0 THEN 'missing_end_suspect' ELSE 'outage_candidate' END AS long_class),
          f.direction FROM fact_episode_v1 e LEFT JOIN fans f USING(episode_id)""",
             'P-04: fact_episode with family_group fan_running and direction for physical fans')
    ev.csv('EV-F2-P04-03', 'P-04', 'Fan runs and running hours per fan per month (primary episodes)',
           "SELECT d.display_name_en fan,d.object_key,strftime(e.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m') AS month,count(*) runs,count(*) FILTER(WHERE direction='clockwise') runs_clockwise,count(*) FILTER(WHERE direction='anticlockwise') runs_anticlockwise,round(sum(duration_s)/3600,3) running_hours,count(*) FILTER(WHERE end_utc IS NULL) unknown_end FROM fact_episode e JOIN dim_object d USING(object_key) WHERE family_group='fan_running' AND is_primary_for_analysis GROUP BY ALL ORDER BY 2,3")
    ev.csv('EV-F2-P04-04', 'P-04', 'Fan runs and running hours per tube and month (primary episodes)',
           "SELECT d.tube,strftime(e.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m') AS month,count(DISTINCT e.object_key) fans,count(*) runs,round(sum(duration_s)/3600,3) running_hours,round(median(duration_s)/60,2) median_run_minutes FROM fact_episode e JOIN dim_object d USING(object_key) WHERE family_group='fan_running' AND is_primary_for_analysis GROUP BY ALL ORDER BY 1,2")

    # P-01: driver table cleanup.
    ev.table('EV-F2-P01-01', 'P-01', 'link_incident_driver', """WITH candidates AS(
          SELECT episode_id candidate_id,object_key,family_group,start_utc,end_utc,true is_interval FROM fact_episode WHERE is_primary_for_analysis AND family_group IN('component_unavailable','storing')
          UNION ALL SELECT event_id,object_key,'strict_failure_event',ts_utc,NULL::TIMESTAMPTZ,false FROM fact_event WHERE failure_strict AND is_primary_for_analysis),
        eligible AS(SELECT c.* FROM candidates c LEFT JOIN dim_object d USING(object_key) WHERE coalesce(d.object_class,'')<>'availability_indicator'),
        pairs AS(SELECT i.incident_id,c.*,epoch(c.start_utc-i.start_utc) start_offset,epoch(c.end_utc-i.end_utc) end_offset,
          c.is_interval AND c.start_utc<i.start_utc AND (c.end_utc>i.start_utc OR c.end_utc IS NULL) open_at_start
          FROM fact_incident i JOIN eligible c ON i.is_default AND (abs(epoch(c.start_utc-i.start_utc))<=60 OR abs(epoch(c.end_utc-i.end_utc))<=60
            OR c.is_interval AND c.start_utc<i.start_utc AND (c.end_utc>i.start_utc OR c.end_utc IS NULL))),
        relations AS(SELECT *,unnest(list_filter([CASE WHEN abs(start_offset)<=2 THEN 'start_match' WHEN abs(start_offset)<=60 THEN 'start_near' END,
          CASE WHEN abs(end_offset)<=2 THEN 'end_match' WHEN abs(end_offset)<=60 THEN 'end_near' END,
          CASE WHEN open_at_start THEN 'active_during' END],lambda x:x IS NOT NULL)) relation FROM pairs)
        SELECT r.incident_id,r.candidate_id,r.object_key,d.object_class,d.system_code,r.family_group,r.relation,
          CASE WHEN relation IN('end_match','end_near') THEN end_offset ELSE start_offset END offset_s,d.in_rules,
          CASE relation WHEN 'start_match' THEN 100 WHEN 'end_match' THEN 90 WHEN 'start_near' THEN 50 WHEN 'end_near' THEN 40 ELSE 10 END rank_score
        FROM relations r LEFT JOIN dim_object d USING(object_key)""",
             'P-01: drivers without availability indicators; active_during only for episodes open at incident start')
    ev.csv('EV-F2-P01-02', 'P-01', 'Driver rows before and after P-01 per relation',
           "SELECT relation,(SELECT count(*) FROM link_incident_driver_v1 v WHERE v.relation=r.relation) rows_before,(SELECT count(*) FROM link_incident_driver n WHERE n.relation=r.relation) rows_after FROM (SELECT DISTINCT relation FROM link_incident_driver_v1 UNION SELECT DISTINCT relation FROM link_incident_driver) r UNION ALL SELECT 'total',(SELECT count(*) FROM link_incident_driver_v1),(SELECT count(*) FROM link_incident_driver) ORDER BY 1")
    ranking = """WITH g AS(SELECT l.incident_id,l.object_key,max(l.rank_score)+CASE WHEN bool_or(l.relation='start_match') AND bool_or(l.relation='end_match') THEN 200 ELSE 0 END score,
        string_agg(DISTINCT l.relation,',' ORDER BY l.relation) relations FROM {t} l GROUP BY 1,2)
        SELECT g.*,row_number() OVER(PARTITION BY incident_id ORDER BY score DESC,d.in_rules DESC,object_key) driver_rank FROM g LEFT JOIN dim_object d USING(object_key)"""
    con.execute('CREATE VIEW ranked_v1 AS ' + ranking.format(t='link_incident_driver_v1'))
    con.execute('CREATE VIEW ranked_new AS ' + ranking.format(t='link_incident_driver'))
    ev.csv('EV-F2-P01-03', 'P-01', 'Top driver per operational incident (at least 60 seconds, default variant) before and after P-01',
           """SELECT i.incident_id,strftime(i.start_utc AT TIME ZONE 'Europe/Amsterdam','%Y-%m-%d %H:%M') start_local,round(i.duration_h,2) duration_h,i.max_level,
             o.object_key top_driver_before,ob.display_name_en top_driver_before_name,o.score score_before,
             n.object_key top_driver_after,nb.display_name_en top_driver_after_name,n.score score_after,n.relations relations_after,
             o.object_key IS DISTINCT FROM n.object_key top_driver_changed
           FROM fact_incident i LEFT JOIN ranked_v1 o ON o.incident_id=i.incident_id AND o.driver_rank=1 LEFT JOIN dim_object ob ON ob.object_key=o.object_key
           LEFT JOIN ranked_new n ON n.incident_id=i.incident_id AND n.driver_rank=1 LEFT JOIN dim_object nb ON nb.object_key=n.object_key
           WHERE i.is_default AND i."window"='operational' AND i.duration_h*3600>=60 ORDER BY i.start_utc""")
    con.execute('CREATE TABLE ranked_top3 AS SELECT * FROM ranked_new WHERE driver_rank<=3')

    # P-02: system-format test starts versus PLC-format starts.
    ev.csv('EV-F2-P02-01', 'P-02', 'System-format Test actief starts classified as duplicate_of_plc or extra_run, per stream, month, system code and copy',
           """WITH s AS(SELECT * FROM fact_event WHERE melding='Test actief' AND richting='Komt'),p AS(SELECT * FROM fact_event WHERE melding='Test actief' AND richting='komt')
           SELECT s.stream,s.month,s.system_code,s.tag_dubbel backup_copy,CASE WHEN EXISTS(SELECT 1 FROM p WHERE p.stream=s.stream AND p.object_key=s.object_key AND abs(epoch(p.ts_utc-s.ts_utc))<=5) THEN 'duplicate_of_plc' ELSE 'extra_run' END classification,count(*) starts
           FROM s GROUP BY ALL ORDER BY ALL""")
    ev.table('EV-F2-P02-02', 'P-02', 'fact_test_run', """WITH t AS(SELECT stream,object_key,tag_dubbel,system_code,ts_utc,melding,richting,edge,file_row_number,source_file,event_id,is_primary_for_analysis
            FROM fact_event WHERE norm(melding) IN('test actief','test geslaagd','test niet geslaagd','test onderbroken')),
          plc AS(SELECT * FROM t WHERE norm(melding)='test actief' AND richting='komt'),
          sys_starts AS(SELECT t.*,lead(ts_utc) OVER w next_start,lead(source_file) OVER w next_file,lead(file_row_number) OVER w next_row FROM t
            WHERE norm(melding)='test actief' AND richting='Komt' WINDOW w AS(PARTITION BY stream,object_key,tag_dubbel ORDER BY ts_utc,source_file,file_row_number)),
          extra AS(SELECT s.* FROM sys_starts s WHERE NOT EXISTS(SELECT 1 FROM plc p WHERE p.stream=s.stream AND p.object_key=s.object_key AND abs(epoch(p.ts_utc-s.ts_utc))<=5)),
          caps AS(SELECT unnest([.5,2.0,6.0]) cap_hours),
          outcomes AS(SELECT s.event_id,c.cap_hours,o.ts_utc outcome_utc,o.melding outcome FROM extra s CROSS JOIN caps c LEFT JOIN LATERAL(
            SELECT ts_utc,melding FROM t WHERE t.stream=s.stream AND t.object_key=s.object_key AND t.tag_dubbel=s.tag_dubbel AND t.edge=1
              AND norm(t.melding) IN('test geslaagd','test niet geslaagd','test onderbroken') AND (t.ts_utc,t.source_file,t.file_row_number)>(s.ts_utc,s.source_file,s.file_row_number)
              AND t.ts_utc<=s.ts_utc+c.cap_hours*INTERVAL 1 HOUR AND (s.next_start IS NULL OR (t.ts_utc,t.source_file,t.file_row_number)<(s.next_start,s.next_file,s.next_row))
            ORDER BY ts_utc,source_file,file_row_number LIMIT 1) o ON true),
          extra_runs AS(SELECT 'RUN:'||s.stream||':'||s.file_row_number run_id,s.stream,s.object_key,d.object_class,s.system_code,s.ts_utc start_utc,
            CASE lower(max(o.outcome) FILTER(WHERE o.cap_hours=2)) WHEN 'test geslaagd' THEN 'passed' WHEN 'test niet geslaagd' THEN 'failed' WHEN 'test onderbroken' THEN 'interrupted' ELSE 'none' END outcome,
            max(o.outcome_utc) FILTER(WHERE o.cap_hours=2) outcome_utc,epoch(max(o.outcome_utc) FILTER(WHERE o.cap_hours=2)-s.ts_utc)/60 minutes_to_outcome,
            coalesce(max(o.outcome) FILTER(WHERE o.cap_hours=.5),'none') outcome_cap_0_5h,coalesce(max(o.outcome) FILTER(WHERE o.cap_hours=2),'none') outcome_cap_2h,
            coalesce(max(o.outcome) FILTER(WHERE o.cap_hours=6),'none') outcome_cap_6h,
            CASE WHEN CAST(s.ts_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE)<DATE '2026-06-01' THEN 'test_history_only' WHEN CAST(s.ts_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE)=DATE '2026-06-01' THEN 'pre_commissioning_partial' WHEN CAST(s.ts_utc AT TIME ZONE 'Europe/Amsterdam' AS DATE)<=DATE '2026-06-07' THEN 'commissioning' ELSE 'operational' END "window",
            s.is_primary_for_analysis,'system' run_format,false in_default_scope,s.tag_dubbel
            FROM extra s JOIN outcomes o USING(event_id) LEFT JOIN dim_object d USING(object_key) GROUP BY s.stream,s.file_row_number,s.object_key,d.object_class,s.system_code,s.ts_utc,s.is_primary_for_analysis,s.tag_dubbel)
        SELECT r.* EXCLUDE(object_class),d.object_class,'plc' run_format,true in_default_scope,e.tag_dubbel FROM fact_test_run_v1 r LEFT JOIN fact_event e ON e.event_id=replace(r.run_id,'RUN:','') LEFT JOIN dim_object d ON d.object_key=r.object_key
        UNION ALL BY NAME SELECT * FROM extra_runs""",
             'P-02: PLC-format runs (default scope) plus system-format extra runs outside the default scope')
    ev.csv('EV-F2-P02-03', 'P-02', 'Test runs per stream, format, scope and copy',
           "SELECT stream,run_format,in_default_scope,tag_dubbel backup_copy,is_primary_for_analysis,count(*) runs FROM fact_test_run GROUP BY ALL ORDER BY ALL")

    # Daily aggregates, rebuilt with the F1 implementation (fan_running added; tests in default scope only).
    import incidents
    for name in ['fact_episode', 'fact_test_run']:
        con.execute(f'CREATE OR REPLACE VIEW {name} AS SELECT * FROM read_parquet({literal(posix(TABLES / (name + ".parquet")))})')
    builder = SimpleNamespace(p=SimpleNamespace(execute=lambda sql: rows_of(con, sql)),
                              emit=lambda name, sql, req: ev.table(f"EV-F2-P04-AGG-{name}", 'P-04', name, sql, f'P-04/P-02: {name} rebuilt with fan_running and default-scope test runs'))
    groups = incidents.GROUPS[:1] + ['fan_running'] + incidents.GROUPS[1:]
    incidents.daily(builder, groups=groups, test_scope='is_primary_for_analysis AND in_default_scope')

    patched = {name: sha(TABLES / f'{name}.parquet') for name in PATCHED_F1}
    MANIFEST.write_text(json.dumps(patched, indent=2), encoding='utf-8')
    ev.runtime['f1_patch_total'] = round(time.perf_counter() - started, 1)
    ev.flush()
    con.close()


if __name__ == '__main__':
    main()
