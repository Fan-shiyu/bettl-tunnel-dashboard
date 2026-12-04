"""Document exact exported schemas, grains, keys and production semantics."""
from core import ROOT,OUT,write_csv
GRAINS={
'dim_object':('one logical source/dictionary object','object_key','Union dictionary keys and observed event keys; choose lexicographic non-null dictionary attributes and expose source lineage.'),
'dim_system':('one system code','system_code','Dictionary system name with proposed English gloss and counts of linked dimension objects.'),
'dim_rule':('one workbook rule row','rule_id','Preserve the 50 workbook rows; exact normalised CIC matching, no guessed wildcard expansion.'),
'dim_calendar':('one Amsterdam calendar day','local_date','Inclusive specified date range; factual303 days, no invented304th day.'),
'dim_priority_regime':('one observed PLC system code','system_code','First observed day whose entire remaining observed daily priority0/(0+12) tail stays below each threshold.'),
'fact_event':('one source row, both streams','event_id','Source projection, independent master signal-class lookup, 60-second nearest-primary fallback, approved failure flags.'),
'fact_episode':('one R1 interval for an eligible logbook state','episode_id','Partition by logical object, backup, message hash and class; retain first consecutive start and pair next end.'),
'fact_orphan_end_counts':('one object/copy/message/class state key','object_key, tag_dubbel, message_hash, klasse','Count ends without an open start, including repeated ends.'),
'fact_incident':('one maximal closed warning union per gap variant','incident_id','Merge closed IW/expired/OAW intervals with gaps0/10/60/300 seconds; highest active level owns each time segment.'),
'fact_incident_unknown_end':('one warning interval with unknown end','episode_id','Unclosed warning levels, kept separate from finite incident unions.'),
'link_incident_driver':('one incident/candidate/relation','incident_id, candidate_id, relation','F1 patch P-01: primary component-unavailable/storing intervals and strict events, excluding availability-indicator objects; match within 2 seconds, near within 60 seconds, or active_during for an interval episode that is open at the incident start (start before it and end after it or unknown).'),
'fact_test_run':('one Test actief start (PLC or system format)','run_id','First eligible outcome before next same-object/copy start or cap. F1 patch P-02: PLC-format starts form the default scope; system-format starts without a PLC start within 5 seconds are added as extra runs with run_format system and in_default_scope false.'),
'agg_daily_object':('one local date and logical object, including NULL unmatched bucket','local_date, object_key','Primary-analysis source rows and starts; clip closed intervals to Amsterdam midnight boundaries; unclosed hours remain unknown.'),
'agg_daily_system':('one local date/system/tube','local_date, system_code, tube','Sum object daily metrics through the unique object dimension.'),
'fact_unmatched_object':('one unmatched object key and stream, including NULL key','object_key, stream','Explicitly count source records lacking a matching logical object.'),
'state_sequence_audit':('one complete non-null-object logbook binary-state scope','single row','R2 counts every start; R1 counts initial starts of consecutive runs; difference is ignored duplicate starts, before family exclusions.')}
MEANINGS={
'object_key':'Stable *building=tag identity, with trailing backup marker removed; NULL means source identifiers are incomplete and is listed as unmatched.',
'event_id':'stream plus colon plus zero-based Parquet source file_row_number; stable while source bytes are unchanged.',
'stream':'logbook or testhistorie; testhistorie failure flags are false and its rows do not create state episodes.',
'month':'Amsterdam calendar month formatted YYYY-MM; also the fact_event Parquet partition key.',
'window':'Amsterdam local-day phase: test_history_only, pre_commissioning_partial, commissioning, operational.',
'building_part':'Dictionary/source T.nn building code; do not infer tube from a numeric range.',
'tube':'Dictionary-derived1,2,platform,other; shared/technical building codes remain other.',
'zone':'Dictionary building-part location, falling back to observed object zone only for unmapped codes; technical rooms can have multiple functions.',
'system_code':'Installation-family prefix from tag code, linked to Systeemcodes.',
'tag_code':'Object tag without the trailing backup marker.',
'description':'Dictionary object description; conflicting candidates use lexicographic minimum, not an inferred physical meaning.',
'object_class':'F1 patch P-03: first-match rule on description, typical and system code (rules in foundation_output/reports/f2_object_class_rules.csv). The seven F1 classes keep their rules; train detection objects are refined into train_standstill_detection, track_section, railway_signal and running_direction before the F1 train_detector fallback.',
'display_name_en':'F1 patch P-06 proposal: short plain-English object name from class, place (building part) and number; the tag code is appended in brackets only where needed to keep names unique.',
'direction':'F1 patch P-04: for fan_running episodes the rotation direction (clockwise for Ingeschakeld Rechtsom, anticlockwise for Ingeschakeld Linksom); NULL for other families.',
'run_format':'F1 patch P-02: plc for lowercase komt starts (default scope), system for capitalised Komt starts.',
'in_default_scope':'F1 patch P-02: true for PLC-format runs, the default analysis scope; false for system-format extra runs.',
'name_nl':'Original Dutch dictionary installation type.',
'name_en':'Proposed short English gloss; no authoritative terminology is claimed.',
'raw_cic_code':'Original structured CIC value from the rule workbook.',
'level':'Original IW or OAW rule level.',
'objects':'Number of logical dimension objects for this system.',
'logbook_rows_primary':'Logbook source-row count with is_primary_for_analysis true.',
'has_backup':'At least one observed backup-copy row exists for this logical object.',
'tag_dubbel':'True for the backup PLC delivery, false for the original delivery (in fact_test_run: the copy of the start event).',
'is_primary_for_analysis':'Original rows always retained; a backup is eligible only if no same logical object/message/class/direction original exists within inclusive60 seconds.',
'in_master_list':'Canonical object identity occurs in the dictionary master list.',
'in_rules':'At least one exact normalised rule CIC matches this object; system value is any linked object.',
'matched_in_dim_object':'Exact normalised rule object identity exists in dim_object.',
'kilometre':'Dictionary railway position; strings preserve source formatting.',
'plc':'Dictionary controller assignment; PLC means industrial control computer.',
'typical':'Dictionary reference equipment template.',
'melding':'Whitelisted dictionary-backed cleaned message; unknown text is suppressed with a stable hash.',
'klasse':'Source message class; case and original category are retained.',
'richting':'Source direction including original case; lowercase PLC and capitalised system formats remain distinct.',
'prioklasse':'Original integer priority; no recoding of0,5,8 or12.',
'treinnummer':'Original structured train number, retained without treating routine traffic as a failure.',
'message_format':'plc for lowercase komt/gaat; system for Komt/Gaat; other otherwise.',
'master_class':'Unique object+normalised dictionary description generic class; ambiguous/missing mappings are unmapped.',
'message_family':'Train number/routine and command/feedback precede pairing; text-only directions are pulse; binary comes/goes categories remain state-pair candidates even when one boundary is censored. Global start/end counts expose the Stage2 single-edge hypothesis without discarding unknown ends.',
'is_train_routine':'Routine CSA traffic/number state, excluding mapped alarm classes and priorities1-4.',
'is_test_message':'The cleaned source message contains test, independently of whether it starts a run.',
'failure_strict':'Logbook-only PLC komt priority1-4; false for test history.',
'failure_broad':'Logbook-only approved broad union of strict, mapped alarm starts, system Storing starts and component unavailable starts; routine traffic excluded.',
'failure_strict_if_included':'Strict predicate before the test-history exclusion; retained for sensitivity.',
'priority_regime':'before/after the system5% switch date, unknown if the date cannot be determined.',
'edge':'1 for comes, -1 for goes,0 otherwise, preserving format separately.',
'family_starts':'Number of observed starts for this message hash and class across both streams.',
'family_ends':'Number of observed ends for this message hash and class across both streams.',
'message_hash':'SHA-256 of cleaned message used internally for stable pairing and suppression.',
'source_file':'Repository-relative original Parquet filename for row lineage.',
'file_row_number':'Zero-based original source Parquet row position, not a generated row order.',
'state':'Cleaned message naming the paired state.',
'family_group':'pump_running, fan_running (F1 patch P-04: physical fan Ingeschakeld Rechtsom or Linksom, class actief), component_unavailable, storing, indicator_level or other_state. Indicator level includes the normal Geen actie state; other BI controls are other_state.',
'duration_s':'Elapsed UTC seconds for a closed episode; NULL for unknown end, with no duration cap.',
'end_status':'closed when a matching end exists, otherwise unknown_end.',
'duplicate_starts':'Additional consecutive comes ignored while this state is already open.',
'orphan_ends':'Goes observations without an open state, including additional consecutive ends.',
'flicker':'Closed duration below60 seconds; unknown duration is not assumed flicker.',
'long':'Closed duration above604800 seconds; no cap is imposed.',
'classification_is_alarm':'Broad failure predicate of the opening logbook event; only unflagged other_state starts are treated as no-alarm for long classification.',
'long_class':'For long states: normal_state for Geen actie/other no-alarm states, missing_end_suspect for repeated comes, outage_candidate otherwise; not a confirmed physical outage.',
'gap_seconds':'Incident union tolerance:0,10,60 or300; only10 is the default.',
'is_default':'True for the10-second incident merge variant.',
'duration_h':'Incident elapsed UTC hours, including permitted merge gaps.',
'max_level':'Highest observed warning severity: IW then expired then OAW.',
'hours_iw':'Union hours whose highest active warning is IW; merged silent gaps contribute no warning-level hours.',
'hours_expired':'Union hours whose highest active warning is expired.',
'hours_oaw':'Union hours whose highest active warning is OAW.',
'indicators':'Semicolon-delimited logical indicators participating in the merged warning.',
'expiry_reached':'At least one expired-period interval participates in this incident.',
'closure_reached':'Positive elapsed OAW warning time occurs; this is a logged warning, not proof of a physical closure.',
'iw_to_expiry_h':'Elapsed hours between earliest IW start and earliest expired start in the incident, NULL if either is absent.',
'short':'Closed incident duration below300 seconds.',
'candidate_id':'Source episode_id or event_id for this deterministic temporal candidate.',
'relation':'start_match/end_match within2 seconds, start_near/end_near within60 seconds, or active_during for an earlier overlapping state.',
'offset_s':'Signed component start minus incident start, or component end minus incident end for end relations.',
'rank_score':'Hypothesis: start_match100,end_match90,start_near50,end_near40,active_during10. Page aggregates per object with an additional200 for both boundary matches; no causal meaning.',
'outcome':'Default2-hour outcome passed/failed/interrupted/none, before the next run.',
'minutes_to_outcome':'Elapsed minutes from start to default outcome; NULL when none.',
'outcome_cap_0_5h':'First outcome at30-minute cap, or none; source outcome label is retained in the variant.',
'outcome_cap_2h':'First outcome at default2-hour cap, or none.',
'outcome_cap_6h':'First outcome at6-hour cap, or none.',
'events_total':'Count of source events from both streams eligible for primary analysis on this local day.',
'failure_strict':'Count/flag of strict failure candidates according to this table grain; test history excluded.',
'failure_broad':'Count/flag of broad failure candidates according to this table grain; test history excluded.',
 'test_runs':'Number of eligible test starts on the local day, both streams; F1 patch: default scope (PLC format) only.',
 'test_failed':'Number of eligible default-cap runs explicitly marked failed.',
 'component_unavailable_hours':'Sum of closed component-unavailable intervals clipped to the day; overlaps between distinct states are not silently unioned.',
 'rows':'Source row count for this unmatched key/stream.',
 'scope_note':'Explicit scope and exclusions of the sequence arithmetic.',
 'r1_starts':'Start observations after collapsing consecutive repeated starts.',
 'r2_starts':'All observed binary start rows before collapsing repeats.'}
def meaning(name):
 if name in MEANINGS:return MEANINGS[name]
 if name.endswith('_utc'):return 'UTC instant for '+name[:-4].replace('_',' ')+'. NULL represents an unobserved boundary; clients should SET TimeZone=UTC.'
 if name in ['start_event_id','end_event_id']:return 'Stable fact_event reference for this boundary, NULL for an unobserved end.'
 if name.endswith('_id'):return 'Stable identifier at the documented table grain, derived from source-row identity or deterministic ordered workbook/incident rows.'
 if name.endswith('_starts'):return 'Primary-analysis R1 starts for this family on the local day; each episode contributes once.'
 if name.endswith('_closed_hours'):return 'Primary-analysis closed elapsed hours for this family, clipped at Amsterdam local midnight, with unknown ends excluded.'
 if name.endswith('_open_at_day_end'):return 'Count of primary-analysis family intervals still open at local day end, including unknown ends.'
 if name.endswith('_flicker_count'):return 'Family episodes starting this day whose closed duration is below60 seconds.'
 if name.startswith('switch_date_'):return 'First observed local day whose remaining daily priority0 share stays below '+name.split('_')[-1]+'. No-data days do not establish persistence.'
 if name in ['local_date']:return 'Amsterdam local calendar date, with DST respected.'
 if name.startswith('is_'):return 'Calendar flag for '+name[3:].replace('_',' ')+', using the explicit Given date in the F1 specification.'
 if name.startswith('has_'):return 'True when at least one source row exists for this stream/day.'
 if name.endswith('_rows'):return 'Number of source rows for the named stream on this calendar day.'
 if name=='known_event_label':return 'Given official or other-team event label; no failure label is inferred.'
 if name=='known_event_provenance':return 'official ProRail versus unconfirmed other teams; empty when no known event is listed.'
 if name=='threshold_text':return 'Original structured workbook condition; no threshold value is silently selected.'
 if name=='note':return 'Observed-data scope and default/sensitivity explanation.'
 return 'See the named source expression in its saved production query; unresolved terminology is a documentation issue: '+name

def document(b):
 inventory=[];parts=['# Event foundation data dictionary','Run `python foundation/src/build.py` to rebuild from source. `--reuse-events` reuses only byte-unchanged-source event partitions when the saved event SQL is identical. Then run `python foundation/src/independent.py`, `python foundation/src/report.py`, and `python foundation/tests/run_all.py --loop 1`. Publication follows at most3 reviewer loops.','UTC timestamps are instants. Set DuckDB TimeZone to UTC for UTC-labelled displays. Local grouping and midnight clipping use Europe/Amsterdam. Original source files and Stage2/F-00 outputs remain read-only. Unknown object keys are listed explicitly, never invented. Dictionary attribute conflicts use lexicographic non-null minima and are surfaced for review.']
 for name,(grain,key,rule) in GRAINS.items():
  cols=b.p.execute('DESCRIBE '+name);n=b.p.execute('SELECT count(*) n FROM '+name)[0]['n'];inventory.append(dict(table=name,grain=grain,key=key,rows=n,columns=len(cols),tests_passed='pending',tests_failed='pending'))
  relevant={'dim_object':[7,8,9,23],'dim_rule':[10],'dim_calendar':[24],'dim_priority_regime':[11],'fact_event':[1,2,3,4,5,6,7,23],'fact_episode':[12,13,14,15,29],'fact_incident':[16,17],'link_incident_driver':[18,19],'fact_test_run':[20,21],'agg_daily_object':[22],'agg_daily_system':[22]}.get(name,[23])
  parts+=['\n## '+name,'Grain: '+grain+'. Key: '+key+'. Rule: '+rule,'Tests: KEY-'+name+', SCHEMA, '+', '.join('R-'+str(n).zfill(2) for n in relevant)+' in foundation/tests/run_all.py.','| Column | Type | Meaning |','| --- | --- | --- |']
  for c in cols:parts.append('| '+c['column_name']+' | '+c['column_type']+' | '+meaning(c['column_name']).replace('|','/')+' |')
 (ROOT/'foundation/README.md').write_text(__import__('re').sub(r'(?m)(^\|[^\n]*\|)\n\n(?=\|)',r'\1\n','\n\n'.join(parts)),encoding='utf-8');write_csv(OUT/'table_inventory.csv',inventory)


if __name__=='__main__':
 import duckdb
 from types import SimpleNamespace
 db=duckdb.connect(str(ROOT/'foundation_output/bettl_f1.duckdb'),read_only=True)
 def execute(sql):
  cur=db.execute(sql);cols=[c[0] for c in cur.description];return [dict(zip(cols,r)) for r in cur.fetchall()]
 document(SimpleNamespace(p=SimpleNamespace(execute=execute)))
 db.close()
