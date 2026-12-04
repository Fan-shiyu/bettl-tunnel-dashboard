"""Reference completeness without collapsing physical backup identities."""
from core import literal


def run(p):
    p.begin('S2-06.a')
    p.query('s2_06_a_logbook_match.csv','''WITH observed AS(
        SELECT 'logbook' dataset,object_key,tag_dubbel,system_code,count(*) rows FROM logbook GROUP BY 1,2,3,4
        UNION ALL SELECT 'testhistorie',object_key,tag_dubbel,system_code,count(*) FROM testhistorie GROUP BY 1,2,3,4),
        variants AS(SELECT 'physical_suffix_preserved' handling,*,object_key||CASE WHEN tag_dubbel THEN '*' ELSE '' END join_key FROM observed
          UNION ALL SELECT 'logical_backup_stripped',*,object_key FROM observed),
        matches AS(SELECT *,EXISTS(SELECT 1 FROM master m WHERE
          CASE WHEN handling='logical_backup_stripped' THEN m.object_key ELSE upper(m.cic) END=join_key) matched FROM variants)
        SELECT dataset,handling,count(DISTINCT join_key) eligible_distinct_keys,
          count(DISTINCT join_key) FILTER(WHERE matched) matched_keys,sum(rows) rows,
          sum(rows) FILTER(WHERE object_key IS NULL) rows_without_structured_key,
          sum(rows) FILTER(WHERE matched) matched_rows,
          100.0*count(DISTINCT join_key) FILTER(WHERE matched)/nullif(count(DISTINCT join_key),0) distinct_key_match_pct,
          100.0*sum(rows) FILTER(WHERE matched)/sum(rows) row_weighted_match_pct
        FROM matches GROUP BY 1,2 ORDER BY 1,2''')
    p.query('s2_06_a_system_code_verification.csv',f'''WITH observed AS(
        SELECT system_code,count(*) rows FROM logbook GROUP BY 1)
        SELECT o.*,d.installatietype dictionary_installation_type,d.systeemcode IS NOT NULL dictionary_code_found
        FROM observed o LEFT JOIN {p.systems} d ON upper(o.system_code)=upper(d.systeemcode) ORDER BY rows DESC''')
    p.finish('Object matching is evaluated against the complete master signal list, with separate physical-suffix and logical-backup handling; row-weighted coverage includes rows without structured keys in its denominator.')

    p.begin('S2-06.b')
    p.query('s2_06_b_unmatched_logbook_keys.csv','''WITH observed AS(
        SELECT 'logbook' dataset,object_key,system_code,tag_code,count(*) rows FROM logbook GROUP BY 1,2,3,4
        UNION ALL SELECT 'testhistorie',object_key,system_code,tag_code,count(*) FROM testhistorie GROUP BY 1,2,3,4),
        classified AS(SELECT *,CASE
          WHEN object_key IS NULL THEN 'other: no structured key'
          WHEN EXISTS(SELECT 1 FROM master m WHERE norm(m.object_key)=norm(o.object_key)) THEN 'formatting difference'
          WHEN system_code='CSA' THEN 'train detection section'
          WHEN system_code IN ('ZHC','ZKA') THEN 'test object'
          WHEN regexp_matches(object_key,'^\\*T\\.[0-9]+=[A-Z]') THEN 'not in master list'
          ELSE 'other' END unmatched_reason,
          row_number() OVER(PARTITION BY dataset ORDER BY rows DESC,object_key) rank
          FROM observed o WHERE NOT EXISTS(SELECT 1 FROM master m WHERE m.object_key=o.object_key))
        SELECT * FROM classified WHERE rank<=50 ORDER BY dataset,rank''')
    p.finish('Unmatched structured keys are classified and ranked separately for each cleaned stream; an unmatched key is not treated as proof of a nonexistent physical asset.')

    p.begin('S2-06.c')
    setup_setpoint_names(p)
    p.query('s2_06_c_setpoints_unmatched.csv',f'''WITH d AS(
        SELECT norm(concat('Bettl ',zone,' ',object,' ',cic_code,' ',grootheid)) name_key,
          upper(regexp_replace(cic_code,'\\*$','')) object_key,norm(grootheid) quantity,
          lower(backup_plc) IN ('ja','true','1') backup FROM {p.setpoint_dictionary}),
        x AS(SELECT s.*,
          EXISTS(SELECT 1 FROM d WHERE d.name_key=norm(s.name)) strict_name_match,
          EXISTS(SELECT 1 FROM d WHERE d.object_key=s.object_key AND d.quantity=s.quantity) logical_quantity_match,
          EXISTS(SELECT 1 FROM d WHERE d.object_key=s.object_key AND d.quantity=s.quantity AND d.backup=s.backup) physical_quantity_match,
          EXISTS(SELECT 1 FROM master m WHERE m.object_key=s.object_key) object_in_master FROM setpoint_names s)
        SELECT *,CASE WHEN logical_quantity_match AND backup THEN 'backup variant'
          WHEN logical_quantity_match THEN 'formatting difference'
          WHEN object_in_master THEN 'object exists, quantity unresolved' ELSE 'absent or unparsed' END reason
        FROM x WHERE NOT strict_name_match ORDER BY reason,name''',description='Only distinct Naam is projected from the six raw setpoint files')
    p.query('s2_06_c_setpoints_summary.csv',f'''SELECT count(*) distinct_names,
        count(*) FILTER(WHERE backup) backup_names,
        count(*) FILTER(WHERE EXISTS(SELECT 1 FROM master m WHERE m.object_key=s.object_key)) objects_found_names
        FROM setpoint_names s''')
    p.finish('Distinct setpoint names are checked against reference names, logical object/quantity keys, physical backup flags and master objects; backup handling is exposed instead of silently merging copies.')

    p.begin('S2-06.d')
    p.query('s2_06_d_iw_oaw_keys.csv',f'''WITH rules AS(SELECT row_number() OVER() rule_row,
        "CIC-code" supplied_cic,upper(regexp_replace(trim("CIC-code"),'\\*$','')) object_key FROM {p.rules})
        SELECT *,EXISTS(SELECT 1 FROM master m WHERE m.object_key=r.object_key) found_in_master,
          EXISTS(SELECT 1 FROM logbook l WHERE l.object_key=r.object_key) found_in_logbook,
          (SELECT count(*) FROM logbook l WHERE l.object_key=r.object_key) logbook_rows
        FROM rules r ORDER BY rule_row''')
    p.finish('Every intervention-workbook row is checked independently against normalized master and observed logbook keys; the supplied CIC and normalized logical key are retained for manual comparison.')

    p.begin('S2-06.e')
    p.query('s2_06_e_rvo_system_map.csv',f'''WITH codes AS(SELECT DISTINCT trim("CIC-deelsysteem") rvo_code FROM {p.rvo}),
        installations AS(SELECT DISTINCT system_code FROM master WHERE system_code IS NOT NULL)
        SELECT rvo_code,contains(rvo_code,'*') wildcard,
          CASE WHEN lower(rvo_code)='nvt' THEN 'unmatched: not applicable'
               WHEN contains(rvo_code,'*') THEN 'wildcard expansion' ELSE 'exact code' END handling,
          (SELECT string_agg(DISTINCT i.system_code,',' ORDER BY i.system_code) FROM installations i
             WHERE i.system_code=upper(c.rvo_code) OR (c.rvo_code='EK*' AND starts_with(i.system_code,'EK'))) dictionary_matches,
          (SELECT string_agg(DISTINCT l.system_code,',' ORDER BY l.system_code) FROM logbook l
             WHERE l.system_code=upper(c.rvo_code) OR (c.rvo_code='EK*' AND starts_with(l.system_code,'EK'))) logbook_matches
        FROM codes c ORDER BY rvo_code''')
    p.finish('RVO installation codes are linked using exact dictionary codes, explicit EK* expansion and an unmatched nvt category; no free-text ticket field is read or exported.')

    p.begin('S2-06.f')
    p.query('s2_06_f_asset_dimension_draft.csv','''WITH reference AS(
        SELECT object_key,string_agg(DISTINCT system_code,',' ORDER BY system_code) system_code,
          string_agg(DISTINCT location,',' ORDER BY location) location,
          string_agg(DISTINCT kilometre,',' ORDER BY kilometre) kilometre,
          string_agg(DISTINCT plc,',' ORDER BY plc) plc,string_agg(DISTINCT typical,',' ORDER BY typical) typical,
          count(DISTINCT location) location_candidates,count(DISTINCT kilometre) kilometre_candidates,
          count(DISTINCT plc) plc_candidates,count(DISTINCT typical) typical_candidates
        FROM master WHERE object_key IS NOT NULL GROUP BY 1),
        keys AS(SELECT DISTINCT object_key FROM reference UNION SELECT DISTINCT object_key FROM logbook
          WHERE object_key IS NOT NULL UNION SELECT DISTINCT object_key FROM testhistorie WHERE object_key IS NOT NULL)
        SELECT k.object_key,regexp_extract(k.object_key,'\\*T\\.([0-9]+)=',1) building_part_code,r.* EXCLUDE(object_key),
          r.location IS NOT NULL AND r.kilometre IS NOT NULL AND r.plc IS NOT NULL AND r.typical IS NOT NULL AND
          r.location_candidates=1 AND r.kilometre_candidates=1 AND r.plc_candidates=1 AND r.typical_candidates=1 complete_unique_attributes,
          r.object_key IS NOT NULL in_master FROM keys k LEFT JOIN reference r USING(object_key) ORDER BY k.object_key''')
    p.document('s2_06_f_rules.md','''# Asset dimension proposal

Use uppercase *T.nn=tag_code as the logical object key after trimming outer whitespace and stripping only a trailing backup marker. Keep tag_dubbel as a separate physical-stream key. Preserve the building-part code and the derived installation system code as different attributes.

Retain every observed key, including keys outside the master list. Do not invent location, kilometre, PLC or typical values. Multiple reference values remain explicit candidates; complete_unique_attributes requires exactly one non-null value for every required attribute. Missing kilometre values do not imply a defective asset. This is a proposed dimension, not a production transformation.
''','Draft key and attribute rules; underlying counts are in the associated CSV')
    p.finish('The asset-dimension draft retains reference and observed objects with missing or ambiguous attributes explicitly; its logical-object and physical-backup keys are proposals for a future pipeline.',
        'Supported','medium','Hypothesis',manual='Confirm whether multiple PLC/location/typical values are legitimate multi-valued attributes or reference inconsistencies.')


def setup_setpoint_names(p):
    p.execute(f'''CREATE VIEW setpoint_names AS WITH x AS(SELECT DISTINCT Naam name FROM {p.parquet(p.paths['raw_setpoints'])})
        SELECT name,upper(regexp_replace(regexp_extract(name,'(\\*T\\.[0-9]+=[A-Za-z0-9*_-]+)',1),'\\*$','')) object_key,
          norm(regexp_extract(name,'\\*T\\.[0-9]+=[A-Za-z0-9*_-]+\\s+(.*)$',1)) quantity,
          regexp_matches(name,'\\*T\\.[0-9]+=[A-Za-z0-9_-]+\\* ') backup
        FROM x''')
