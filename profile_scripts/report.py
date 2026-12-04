"""Build the human-readable report from locally computed aggregates only."""
import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'profile_output'


def read(name):
    with (OUT/name).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def table(rows,fields,limit=20):
    result=['| '+' | '.join(fields)+' |','| '+' | '.join('---' for _ in fields)+' |']
    for r in rows[:limit]:
        result.append('| '+' | '.join(str(r.get(k,'' )).replace('|','\\|').replace('\n',' ') for k in fields)+' |')
    return '\n'.join(result)


def section(title,text):
    return f'## {title}\n\n{text}\n\n'


def main():
    inv=read('01_inventory.csv')
    schema=json.loads((OUT/'schema.json').read_text(encoding='utf-8'))
    sums=defaultdict(lambda:dict(files=0,rows=0,bytes=0,first='',last=''))
    for r in inv:
        s=sums[r['dataset']]
        s['files']+=1;s['rows']+=int(r['rows'] or 0);s['bytes']+=int(r['size_bytes'])
        if r['min_timestamp']:
            s['first']=min(s['first'] or r['min_timestamp'],r['min_timestamp'])
            s['last']=max(s['last'],r['max_timestamp'])
    report='# ProRail data profile\n\n'
    report+='Profile date: 2026-11-14 (Europe/Amsterdam). Branch: `dev`. Scope: schema, coverage, quality, linkage and feasibility only.\n\n'
    report+=section('Inventory summary',
        f"There are {len(inv)} files totaling {sum(int(r['size_bytes']) for r in inv):,} bytes. "
        'The archive is counted as a physical file, not as another logical copy of its extracted tables. '
        'Workbook row totals include all sheets; each RVO main sheet has 45 records and its auxiliary sheet has 73 rows.\n\n'+
        table([dict(dataset=k,**v) for k,v in sums.items()],['dataset','files','rows','bytes','first','last'])+
        '\n\nFull file inventory and filename patterns: `01_inventory.csv`. No connection-loss CSV is present. '
        'PDFs, text notes, the MP4 and archive are inventoried as supporting material; their contents are not treated as tabular records.')
    compare=read('01_cleaned_vs_uncleaned.csv')
    report+=section('Cleaned vs uncleaned',table(compare,['dataset','overlap_start','overlap_end','cleaned_overlap_rows','uncleaned_overlap_rows','identical_overlap_counts'])+
        '\n\nCounts refer to the exact inclusive intersection of observed timestamps, not just dates. Equal counts do not establish row identity. '
        'Cleaned measurements and logbook provide June-onward coverage and structured fields; raw versions retain original text and priority representations. '
        'Cleaned measurements end on October 27, while raw October files extend through October 31 and include a separate 15-minute stream. '
        'Both cleaned and uncleaned testhistorie are present. Setpoints are available only in the uncleaned folder. '
        'Do not concatenate variants without defining provenance and deduplication. Side-by-side names/types are in `02_schema_*.csv` and `schema.json`.')
    text=[]
    for dataset,info in schema.items():
        cols=info['columns']
        nonzero=[f"{c['column']}: {float(c['null_pct'] or 0):.2f}%" for c in cols if float(c['null_pct'] or 0)>0]
        text += [f'### {dataset}', '',f"Rows: {info['rows']:,}; columns: {len(cols)}. Sheet: {info.get('sheet') or 'Parquet dataset'}.",'',
                 'Columns: '+', '.join(f"`{c['column']}` ({c['dtype']})" for c in cols)+'.','',
                 'Nulls: '+('; '.join(nonzero) if nonzero else 'no null values')+'.','',
                 f'Exact column statistics: `02_schema_{dataset}.csv`.','']
    text += ['### connection_losses','','No matching source file exists; schema and quality are unavailable.','',
             'All schema distinct counts are exact. Low-cardinality means at most 50 distinct non-null values; top 10 include nulls. '
             'Potentially sensitive text and personal identifiers are counted but their values and extrema are suppressed. No raw samples are included. '
             'Raw logbook `Omschrijving` may contain operator information; automated absence of names or initials cannot be established. '
             'The complete column is withheld. Native Arrow timestamp units and timezone annotations are in `storage_schemas.json`.']
    text+=['Excel sheets have no fixed column schema: statistics use a VARCHAR projection. '
           '`workbook_storage_types.json` and source_excel_types in `schema.json` record observed native cached-value cell types. '
           'Raw string minima/maxima are lexical; numeric measurement quality uses a separate local numeric projection.']
    report+=section('Schemas','\n'.join(text))
    days=read('03_rows_per_day.csv')
    counts=[]
    for dataset in sorted({r['dataset'] for r in days}):
        rs=[r for r in days if r['dataset']==dataset]
        counts.append(dict(dataset=dataset,first=rs[0]['day'],last=rs[-1]['day'],days=len(rs),
                           gap_days=sum(r['gap']=='True' for r in rs)))
    missing=read('03_missing_timestamps_measurements_cleaned.csv')
    misscounts=defaultdict(int)
    for r in missing:misscounts[r['day']]+=1
    offsets=read('03_clock_offsets_measurements_cleaned.csv')
    report+=section('Time coverage and time zone',table(counts,['dataset','first','last','days','gap_days'])+
        '\n\n`03_rows_per_day.csv` includes every date between the first and last observed dates, including zero-row gaps. '
        'Distinct measurement timestamps per day are computed separately from row counts.\n\n'
        'Cleaned June–August measurements have exactly 1,432 timestamps per signal/aggregation/day, versus 1,440 in September. '
        'The daily signal tables establish eight missing timestamps per day in June–August; the sampled missing-slot files locate them. '
        'Missing quarter-hour timestamps on first/middle/last observed days per month:\n\n'+
        table([dict(day=k,missing_quarter_hours=v) for k,v in sorted(misscounts.items())],['day','missing_quarter_hours'],15)+
        '\n\nAll sampled missing timestamps: `03_missing_timestamps_*.csv`. '
        'These files check the quarter-hour grid only. `03_cadence_*.csv` contains observed per-signal intervals on the middle observed day of each month; '
        '`03_signal_daily_*.csv` contains exact daily per-signal/per-aggregation timestamp counts. Partial first/last days are not silently treated as full days.\n\n'+
        table(offsets,['month','local_minus_utc_hours','rows'])+
        '\n\nCleaned measurements store both UTC and Europe/Amsterdam-aware timestamps. Cleaned logbook stores Amsterdam-aware timestamps '
        'plus an original text timestamp with an explicit offset. Raw measurements/setpoints store naive timestamp text and a separate Tijdzone field; '
        'raw logbook/testhistorie timestamp text includes offsets. Parsing preserves those offsets before producing local calendar dates. '
        'Cleaned annotations establish stored conventions, not the physical acquisition clock. '+
        'A contradictory +0000 raw measurement field cannot independently prove UTC acquisition. '
        'DST evidence is in `03_dst_*.csv`, `03_dst_offsets_*.csv` and `03_raw_offsets_*.csv`; absent March coverage is not a negative DST finding. '
        'On October 25, cleaned measurements contain both +02 and +01 versions of hour 02:00: each has 60 distinct instants. '
        'Daily wall-clock timestamp counts collapse that repeated hour; the DST offset table retains all 1,500 instants for that date. '
        'Timezone interpretation remains provisional where raw text and cleaned annotations disagree.')
    signals=read('04_signal_inventory.csv')
    counts=read('04_signal_counts.csv')
    summary=[]
    for dataset in sorted({r['dataset'] for r in signals}):
        rs=[r for r in signals if r['dataset']==dataset]
        summary.append(dict(dataset=dataset,signal_months=len(rs),parse_failures=sum(r['parse_success']=='False' for r in rs),
                            entirely_null=sum(r['entirely_null']=='True' for r in rs),constant_all_aggregations=sum(r['all_aggregations_constant']=='True' for r in rs),
                            sentinel_rows=sum(int(r['sentinel_rows']) for r in rs)))
    report+=section('Signal inventory',table(counts,['dataset','month','distinct_names','names_without_backup_marker','backup_names','parse_failure_names'],12)+
        '\n\n'+table(summary,['dataset','signal_months','parse_failures','entirely_null','constant_all_aggregations','sentinel_rows'])+
        '\n\n`04_signal_inventory.csv` has one row per dataset/name/month, with parsed bouwdeel, object, building code, system, component and quantity. '
        '`04_signal_aggregations.csv` preserves statistics separately for each aggregation. Constant flags never imply sensor failure. '
        'Sentinels 327680, -1, 9999 and 65535 are candidates only; their counts are not quality verdicts. '
        'Negative-value candidates are limited to explicitly nonnegative physical units. '
        'System/building counts, parse-failure examples, validity distribution and sentinel breakdowns are in `04_*.csv`.')
    log=[]
    for dataset in ['logbook_cleaned','logbook_uncleaned','testhistorie_cleaned','testhistorie_uncleaned']:
        a=read('05_csa_'+dataset+'.csv')[0]
        opc=read('05_opc_'+dataset+'.csv')
        pairing=read('05_pairing_'+dataset+'.csv')
        log.append(dict(dataset=dataset,**a,opc_storing_rows=sum(int(r['rows']) for r in opc),
                        unmatched_komt=sum(int(r['komt_without_next_gaat']) for r in pairing),
                        unmatched_gaat=sum(int(r['gaat_without_previous_komt']) for r in pairing),
                        duplicate_komt=sum(int(r['consecutive_duplicate_komt']) for r in pairing)))
    priorities=read('05_priority_logbook_cleaned.csv')
    raw_parse=[dict(dataset=d,**read('05_raw_parse_'+d+'.csv')[0]) for d in ['logbook_uncleaned','testhistorie_uncleaned']]
    report+=section('Logbook profile',table(log,['dataset','total_rows','csa_pct','opc_storing_rows','unmatched_komt','unmatched_gaat','duplicate_komt'])+
        '\n\nCleaned logbook priorities:\n\n'+table(priorities,['priority','rows'])+
        '\n\nFull distributions, top messages, monthly OPC counts, daily/monthly/system counts, test outcomes and every BI escalation are in `05_*.csv`. '
        'Message exports allow only dictionary-reviewed message strings; unreviewed text is counted under a suppression label. '
        'Raw descriptions are split on repeated whitespace; unparsed counts are explicit in `05_raw_parse_*.csv`. '
        'Raw object labels are dictionary-derived rather than invented from free text.\n\n'+
        table(raw_parse,['dataset','rows','unparsed_messages','unparsed_classes','unparsed_directions'])+
        '\n\nDerived raw message/class profiles cover parsed descriptions only; original source schema and row counts cover every row.\n\n'
        'Transition pairing uses canonical object, message and class, keeping backup variants separate and ordering by timezone-aware instants. It applies adjacent alternating transitions over the full history '
        'before assigning counts to months. Duplicate starts leave the earlier start unmatched. Open edges are observation-boundary limitations. '
        'Rows without a CIC cannot be paired and are counted separately in `05_pairing_eligibility_*.csv`; they are never merged into one artificial object. '
        'Backup matching uses chronological one-to-one matching within 60 seconds, by canonical tag/message/direction, for relevant asset groups. '
        'Matched, primary-only, backup-only and offset summaries are in `05_backup_pairs_*.csv`; the tolerance is an analytical default, not a PLC guarantee.')
    asset_rows=read('06_asset_feasibility.csv')
    assets=[]
    for code in ['JLA','JPA','SGA','EUE','EKB','EKC','EKE','CSA','CTA']:
        rs=[r for r in asset_rows if r['dataset']=='measurements_cleaned' and r['system_code']==code]
        assets.append(dict(system_code=code,asset_types='; '.join(sorted({r['asset_type'] for r in rs})),
                           quantities='; '.join(sorted({r['quantity'] or '[unmatched dictionary]' for r in rs})),
                           units='; '.join(sorted({r['unit'] for r in rs})),months='; '.join(sorted({r['month'] for r in rs}))))
    requested=read('06_requested_quantities.csv')
    requested_summary=defaultdict(set)
    for r in requested:
        if r['dataset']=='measurements_cleaned': requested_summary[r['system_code']].add((r['quantity'] or r['name'])+' ['+r['unit']+']')
    report+=section('Key asset measurement feasibility',table(assets,['system_code','asset_types','quantities','units','months'])+
        '\n\nDictionary typicals and system labels identify asset groups; system-code presence alone is not an installation diagnosis. '
        'The complete quantities, units, resolution range, constant share, minimum, maximum and weighted mean per month are in `06_asset_feasibility.csv`. '
        'Observed cadence is authoritative; daily timestamp-count ranges include incomplete days.\n\n'
        'Run-hour, start-count, vibration and energy-counter candidate quantities:\n\n'+
        table([dict(system_code=k,quantities='; '.join(sorted(v))) for k,v in requested_summary.items()],['system_code','quantities'],12)+
        '\n\n`06_requested_quantities.csv` retains the exact signal definitions; name matching identifies candidates rather than proving counter semantics. '
        'JLA tunnel fans have motor current only. JPA drainage pumps have no measured-value streams in this package; '
        'their reviewed logbook message distributions are in `06_asset_log_messages.csv`. '
        'No run-hour, start-count, vibration (mm/s), or kWh-counter measurement quantity is identified. '
        'SGA has duration per start, which is not a number-of-starts counter; energy monitors have kW power, which is not a kWh counter. '
        'The unit mm/s occurs on CUA wind-speed quantities; those are not vibration measurements. '
        'CTA linear heat detectors have temperature measurements. '
        'An absent measurement quantity is reported as absent from this package, not absent from the physical asset.')
    matches=[]
    for dataset in ['measurements_cleaned','measurements_uncleaned','setpoints_uncleaned','logbook_cleaned','logbook_uncleaned']:
        for r in read('07_matches_'+dataset+'.csv'):matches.append(dict(dataset=dataset,**r))
    rvos=read('07_rvo_linkage.csv')
    report+=section('Join keys and match rates',
        '| Source | Stored representation | Matching procedure |\n| --- | --- | --- |\n'
        '| Measurements | Full Bettl name containing *T.nn=tag and quantity | Trim outer whitespace and uppercase full name for strict dictionary match; parse CIC and quantity for a second linkage check. |\n'
        '| Setpoints | Full Bettl name; dictionary stores zone/object/CIC/quantity separately | Reconstruct full dictionary name; trim and uppercase. |\n'
        '| Logbook | systeem is T.nn; tag_code is the parsed component code; tag_dubbel marks backup | Build *systeem=tag_code; append backup marker when tag_dubbel is true; uppercase and strip backup marker for logical object joins only. Do not substitute the original tag field for tag_code. |\n'
        '| RVO | Revised CIC-deelsysteem plus Feiten text | Prefer revised system field; extract explicit CIC tags locally for exact object linkage. |\n\n'+
        table(matches,['dataset','month','observed_names','matched_names','observed_objects','matched_objects','match_pct'],15)+
        f'\n\nThe revised RVO main sheet has {len(rvos)} rows and 45 columns, including system description and CIC-deelsysteem. '
        f"Explicit CIC tags are extracted from Feiten in {sum(r['has_extracted_cic']=='True' for r in rvos)} rows; "
        f"{sum(int(r['logbook_rows_with_exact_cic_near_date'])>0 for r in rvos)} rows have an exact extracted tag in the logbook within ±1 day. "
        'This is a temporal linkage check, not causal analysis. RVO free text is never exported. '
        '`07_matches_*.csv`, `07_unmatched_*.csv`, `07_dictionary_absent_*.csv`, `07_rvo_linkage.csv` and `07_intervention_rule_matches.csv` contain supporting results. '
        'Strict name matching intentionally exposes formatting mismatches; unmatched names do not automatically mean unknown assets. '
        '`07_normalized_signal_matches.csv` additionally joins on uppercase CIC plus quantity after stripping the backup suffix. '
        'That logical join may merge primary/backup candidates; ambiguous reference counts are explicit and the original backup flag must remain part of any physical-stream key.')
    known=read('08_known_events.csv')
    clean=[r for r in known if r['dataset'] in ['measurements_cleaned','logbook_cleaned']]
    pivot=defaultdict(dict)
    for r in clean:
        pivot[r['date']]['date']=r['date']
        pivot[r['date']][r['dataset']+'_rows']=r['rows']
        if r['dataset']=='logbook_cleaned':pivot[r['date']]['priority_1_to_3_rows']=r['priority_1_to_3_rows']
    report+=section('Known-event coverage',table(list(pivot.values()),['date','measurements_cleaned_rows','logbook_cleaned_rows','priority_1_to_3_rows'],25)+
        '\n\n`08_known_events.csv` additionally separates uncleaned coverage. Dates are local calendar dates; no event interpretation is performed.')
    runtimes=read('09_query_runtime.csv')
    benchmarks=list({r['query']:r for r in runtimes if r['query'].startswith('benchmark:')}.values())
    measure_bytes=sum(int(r['size_bytes']) for r in inv if r['dataset']=='measurements_cleaned')
    measure_rows=sum(int(r['rows']) for r in inv if r['dataset']=='measurements_cleaned')
    report+=section('Scale and storage',f'Cleaned measurements contain {measure_rows:,} physical rows in {measure_bytes:,} compressed bytes '
        f'({measure_bytes/measure_rows:.3f} bytes per row). This unusual compression ratio reflects repeated/encoded columns; '
        'it must not be extrapolated to arbitrary storage formats. Raw measurements are a separate overlapping representation.\n\n'+
        table(benchmarks,['query','seconds','peak_process_rss_mb'])+
        '\n\nMemory is sampled process RSS at 100 ms intervals, not an isolated query allocation. Runtime is a warm/local observation, not a service SLA. '
        'Benchmarks use the canonical profiling view, including a local distinct-instant clock helper that avoids repeating timezone conversion for each signal. '
        'The full timing ledger is `09_query_runtime.csv`.\n\n'
        'Recommended future layout: one local DuckDB catalog over typed, month-partitioned Parquet, with source provenance retained and UTC instants plus local display time. '
        'Keep measurement aggregation type in its key. Use one curated representation, not an unchecked union of raw and cleaned data. '
        f'One logical cleaned measurement table would retain {measure_rows:,} rows; retaining the existing Parquet encoding gives a '
        f'{measure_bytes/2**20:.1f} MiB baseline. A rewritten table is codec/order dependent; allow 0.5–2 GiB for an initial measurement copy and verify empirically. '
        'Allow additional space for the logbook, indexes, temporary spill and aggregates. '
        'Pre-aggregate measurements hourly/daily by signal and aggregation; pre-aggregate logbook counts daily by system/class/priority and keep filtered event detail. '
        'Monthly signal summaries support initial dashboard pages. This task builds profiling intermediates only, not the proposed production layout.')
    opc=sum(int(r['rows']) for r in read('05_opc_logbook_cleaned.csv'))
    priority0=sum(int(r['rows']) for r in priorities if r['priority']=='0')
    report+=section('Contradictions with documentation',
        '- Measurements extend into June, rather than starting only on 31 August.\n'
        '- Cleaned June–August signals have minute-resolution timestamps with eight missing slots per day, rather than a 15-minute timestamp grid. '
        'This establishes timestamp cadence, not independent physical acquisition at every minute.\n'
        '- The cleaned October measurement file ends October 27 and contains a narrower signal set; raw October files extend through October 31.\n'
        '- Cleaned October has 289 distinct signal names compared with 675 through September; raw October still contains 675.\n'
        '- Testhistorie exists in the cleaned folder as well as the uncleaned folder.\n'
        '- A revised RVO workbook is present: 45 columns rather than 43, including system fields.\n'
        f'- Cleaned logbook priority 0 occurs in {priority0:,} rows, outside the documented list. Its meaning is not inferred from the numeric value.\n'
        '- Priorities 5 and 8 also occur in the cleaned logbook, outside the documented list.\n'
        f'- Cleaned OPC/Storing messages occur in {opc:,} rows despite the claim that OPC messages were removed.\n'
        '- Cleaned measurement timestamps are explicitly timezone-aware; raw measurement strings and their separate timezone field must not be treated as equivalent evidence.\n'
        '- The connection-loss CSV is absent from the actual inventory.\n'
        '- Detailed cadence, signal cardinality and daily missing-slot evidence are reported in the CSVs; documentation is not substituted for observations.')
    report+=section('Open questions for ProRail (max 10)',
        '1. Which physical clock convention generated raw measurement DatumTijd, and how was cleaned tijd_utc derived?\n'
        '2. Are repeated DST-hour records complete, and how should raw naive measurement times be disambiguated?\n'
        '3. What creates the observed missing timestamp slots and partial days?\n'
        '4. What distinguishes cleaned and raw overlap records beyond the observed schema and count differences?\n'
        '5. What are the authoritative meanings of priorities 0, 5 and 8?\n'
        '6. Which OPC messages were intended to be removed?\n'
        '7. Are sentinel candidates valid engineering values, PLC defaults or invalid readings for each quantity?\n'
        '8. What maximum primary/backup PLC event latency should linkage use?\n'
        '9. When will the PLC-to-PSI connection-loss file be supplied?\n'
        '10. Which RVO date and system fields are authoritative for linkage, and is an object-level CIC revision available?\n\n'
        'Validation and output manifest: `validation.json`, `output_manifest.csv`, `source_integrity.json`. '
        'Reproduction: `profile_scripts/README.md`. No source files are changed; no raw data is uploaded.')
    assert len(report.splitlines())<600, len(report.splitlines())
    (OUT/'data_profile_report.md').write_text(report.rstrip()+'\n',encoding='utf-8')
    print(f'Report: {len(report.splitlines())} lines')


if __name__=='__main__':main()
