"""Monthly measurement validity checks with explicit projections and bounded fallbacks."""
import datetime as dt
from zoneinfo import ZoneInfo
from core import OUT,literal


def month_of(path):return path.stem[-7:]


def projection(p,path,days=None):
    predicate=''
    if days:
        year,month=map(int,month_of(path).split('-'));conditions=[]
        for day in days:
            first=dt.datetime(year,month,day,tzinfo=ZoneInfo('Europe/Amsterdam'))
            last=first+dt.timedelta(days=1)
            conditions.append(f"(tijd_utc>=CAST({literal(first.isoformat())} AS TIMESTAMPTZ_NS) AND tijd_utc<CAST({literal(last.isoformat())} AS TIMESTAMPTZ_NS))")
        predicate='WHERE '+' OR '.join(conditions)
    return f'''SELECT Naam name,type_meting aggregation,Eenheid unit,Meting value,
        CAST(tijd_utc AS TIMESTAMPTZ) instant FROM {p.parquet([path])} {predicate}'''


def combine(p,name,files):
    return p.query(name,' UNION ALL '.join(f'SELECT * FROM read_csv({literal((OUT/f).as_posix())},all_varchar=true)' for f in files))


def run(p):
    paths=p.paths['measurements']
    p.begin('S2-05.a');matrix_files=[];check_files=[]
    for path in paths:
        month=month_of(path);m=projection(p,path)
        matrix=f's2_05_a_aggregation_matrix_{month}.csv';check=f's2_05_a_minavgmax_check_{month}.csv'
        p.query(matrix,f'''WITH m AS({m}) SELECT {literal(month)} AS month,name,aggregation,unit,count(*) rows,
            min(instant) first_utc,max(instant) last_utc FROM m GROUP BY 2,3,4 ORDER BY name,aggregation''')
        p.query(check,f'''WITH m AS({m}),pivoted AS(SELECT name,instant,
            min(value) FILTER(WHERE lower(aggregation)='min') minimum,
            min(value) FILTER(WHERE lower(aggregation)='average') average_value,
            max(value) FILTER(WHERE lower(aggregation)='max') maximum,
            count(*) FILTER(WHERE lower(aggregation)='min') min_rows,
            count(*) FILTER(WHERE lower(aggregation)='average') average_rows,
            count(*) FILTER(WHERE lower(aggregation)='max') max_rows,
            count(*) FILTER(WHERE lower(aggregation)='value') value_rows FROM m GROUP BY 1,2)
            SELECT {literal(month)} AS month,count(*) signal_instants,
              count(*) FILTER(WHERE minimum>average_value OR average_value>maximum) ordering_violations,
              count(*) FILTER(WHERE min_rows<>1 OR average_rows<>1 OR max_rows<>1) incomplete_or_duplicate_aggregation_sets,
              count(*) FILTER(WHERE value_rows<>1) incomplete_or_duplicate_value_sets,
              sum(greatest(min_rows-1,0)+greatest(average_rows-1,0)+greatest(max_rows-1,0)+greatest(value_rows-1,0)) duplicate_stream_row_excess
            FROM pivoted''',parameters=dict(comparison='Min <= Average <= Max at the same UTC instant and name',nulls='incomplete sets counted separately'))
        matrix_files.append(matrix);check_files.append(check)
    combine(p,'s2_05_a_aggregation_matrix.csv',matrix_files);combine(p,'s2_05_a_minavgmax_check.csv',check_files)
    p.finish('Aggregation types and row counts are checked per month and signal; Min/Average/Max comparisons align the same signal and UTC instant, with incomplete or duplicate sets reported separately.')

    p.begin('S2-05.b');files=[]
    for path in paths:
        month=month_of(path);m=projection(p,path,[10,17,24]);name=f's2_05_b_effective_resolution_{month}.csv'
        p.query(name,f'''WITH m AS({m}),previous AS(SELECT *,CAST(instant AT TIME ZONE 'Europe/Amsterdam' AS DATE) local_day,
            lag(value) OVER w previous_value,lag(instant) OVER w previous_instant FROM m
            WINDOW w AS(PARTITION BY name,aggregation,CAST(instant AT TIME ZONE 'Europe/Amsterdam' AS DATE) ORDER BY instant)),
            changes AS(SELECT *,value IS DISTINCT FROM previous_value changed,
              value IS NOT NULL AND previous_value IS NOT NULL AND isfinite(value) AND isfinite(previous_value) valid_pair
              FROM previous),
            intervals AS(SELECT name,aggregation,local_day,instant,
              epoch(instant-lag(instant) OVER(PARTITION BY name,aggregation,local_day ORDER BY instant)) change_interval_s
              FROM changes WHERE changed AND valid_pair AND previous_instant IS NOT NULL),
            cadence AS(SELECT name,aggregation,local_day,median(change_interval_s) median_change_interval_s FROM intervals GROUP BY 1,2,3),
            stats AS(SELECT name,aggregation,local_day,first(unit) unit,count(*) rows,
              count(*) FILTER(WHERE previous_instant IS NOT NULL) timestamp_pairs,
              count(*) FILTER(WHERE previous_instant IS NOT NULL AND valid_pair) valid_value_pairs,
              count(*) FILTER(WHERE previous_instant IS NOT NULL AND valid_pair AND changed) changed_pairs,
              count(*) FILTER(WHERE previous_instant IS NOT NULL AND (value IS NULL)<>(previous_value IS NULL)) null_transitions,
              count(*) FILTER(WHERE value IS NOT NULL AND isfinite(value) AND (changed OR previous_instant IS NULL OR previous_value IS NULL)) identical_value_runs,
              count(*) FILTER(WHERE value IS NOT NULL AND isfinite(value)) finite_rows,
              count(*) FILTER(WHERE value IS NULL) null_rows,
              min(value) minimum,max(value) maximum FROM changes GROUP BY 1,2,3),
            tolerances AS(SELECT unnest([.10,.25,.50]) tolerance_fraction)
            SELECT {literal(month)} AS month,s.*,t.tolerance_fraction,c.median_change_interval_s,
              100.0*changed_pairs/nullif(valid_value_pairs,0) changed_pair_pct,
              1.0*finite_rows/nullif(identical_value_runs,0) mean_identical_run_rows,
              d.signaalgroep signal_group,
              CASE WHEN finite_rows=0 THEN 'no finite values on sampled day'
                WHEN minimum=maximum AND null_rows=0 THEN 'constant on sampled day'
                WHEN minimum=maximum THEN 'constant finite values with missing data'
                WHEN median_change_interval_s BETWEEN 60*(1-tolerance_fraction) AND 60*(1+tolerance_fraction) THEN 'about one minute'
                WHEN median_change_interval_s BETWEEN 900*(1-tolerance_fraction) AND 900*(1+tolerance_fraction) THEN 'about fifteen minutes'
                ELSE 'other or intermittent' END effective_update_class
            FROM stats s LEFT JOIN cadence c USING(name,aggregation,local_day)
            LEFT JOIN {p.measure_dictionary} d ON s.name=d.Naam CROSS JOIN tolerances t
            ORDER BY local_day,name,aggregation,tolerance_fraction''',parameters=dict(sample_local_days=[10,17,24],target_seconds=[60,900],relative_tolerances=[.1,.25,.5],interpretation='finite-to-finite changes; NULL transitions separate; not proof of acquisition frequency'))
        files.append(name)
    combine(p,'s2_05_b_effective_resolution.csv',files)
    p.query('s2_05_b_summary.csv',f'''SELECT month,signal_group,aggregation,tolerance_fraction,effective_update_class,
        count(*) signal_days,avg(try_cast(changed_pair_pct AS DOUBLE)) mean_changed_pair_pct,
        avg(try_cast(mean_identical_run_rows AS DOUBLE)) mean_run_rows
        FROM read_csv({literal((OUT/'s2_05_b_effective_resolution.csv').as_posix())},all_varchar=true)
        GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,4,5''')
    p.assumption('A-EFFECTIVE-RESOLUTION','Observed changes cannot distinguish a truly steady sensor from a held or repeated value. Classification bands are sensitivity scenarios.','S2-05.b','Days 10/17/24; target 60/900 seconds; bands 10/25/50 percent',';'.join(p.current_evidence))
    p.finish('Effective change intervals and identical-value runs are measured on the 10th, 17th and 24th of each month across three tolerance bands; repeated-minute storage is tested as a hypothesis and constant sampled days are not treated as proof of failed sensors.',
        'Supported','medium','Hypothesis',manual='Compare changing signals and step boundaries across June-August and September; confirm the historical acquisition/export cadence with ProRail.')

    missing_slots(p,paths)
    sentinels(p,paths)
    nulls(p,paths)
    constants(p,paths)
    ranges(p,paths)
    p.begin('S2-05.h')
    def refs(*requirements):
        ids=[]
        for requirement in requirements:
            ids.extend([e['evidence_id'] for e in p.evidence if e['requirement_id']==requirement][-2:])
        return ', '.join(ids)
    p.document('s2_05_h_validity_rules.md',f'''# Proposed future validity rules

Preserve raw values and flags. Do not silently replace, interpolate, or delete source observations.

1. Keep aggregation type and UTC instant in the measurement key; flag duplicate or incomplete aggregation sets and ordering violations ({refs('S2-05.a')}).
2. Keep missing timestamps distinct from null values and physical zero; keep the DST repeated hour as two different instants ({refs('S2-05.c','S2-05.e')}).
3. Flag candidate sentinel values by signal, unit and aggregation; do not exclude them without a documented signal-specific meaning ({refs('S2-05.d')}).
4. Report sample-based effective change cadence separately from timestamp spacing; retain mostly constant signals for domain review ({refs('S2-05.b','S2-05.f')}).
5. Flag proposed physical-range violations and non-finite values for review; retain the proposed limits and sensitivity scenario ({refs('S2-05.g')}).

These rules are proposals supported by the corresponding evidence register entries, not ProRail-approved cleaning rules.
''','Future validity proposal tied to S2-05.a through S2-05.g evidence')
    p.finish('Future validity rules preserve source observations and propose flags for key integrity, gaps, nulls, non-finite values, sentinel candidates, effective cadence and range concerns; exclusion requires signal-specific documentary confirmation.',
        'Supported','medium','Hypothesis',manual='Review the proposed flags with ProRail before implementing any exclusion or resampling policy.')


def missing_slots(p,paths):
    p.begin('S2-05.c');files=[];partial_files=[]
    for path in paths:
        month=month_of(path);year,number=map(int,month.split('-'))
        first=dt.datetime(year,number,1,tzinfo=ZoneInfo('Europe/Amsterdam'))
        next_month=dt.datetime(year+1,1,1,tzinfo=ZoneInfo('Europe/Amsterdam')) if number==12 else dt.datetime(year,number+1,1,tzinfo=ZoneInfo('Europe/Amsterdam'))
        m=projection(p,path)
        base=f'''WITH m AS({m}),streams AS(SELECT DISTINCT name,aggregation FROM m),
            expected AS(SELECT count(*) streams FROM streams),actual AS(SELECT instant,count(*) rows FROM m GROUP BY 1),
            bounds AS(SELECT min(instant) first_utc,max(instant) last_utc FROM actual),
            clock AS(SELECT unnest(generate_series(TIMESTAMPTZ {literal(first.isoformat())},
              TIMESTAMPTZ {literal(next_month.isoformat())}-INTERVAL 1 MINUTE,INTERVAL 1 MINUTE)) instant)'''
        name=f's2_05_c_missing_slots_{month}.csv'
        missing=p.query(name,base+f'''SELECT {literal(month)} AS month,c.instant missing_utc,
            c.instant AT TIME ZONE 'Europe/Amsterdam' missing_local,
            CAST(c.instant AT TIME ZONE 'Europe/Amsterdam' AS DATE) local_day,
            e.streams expected_signal_aggregation_streams,coalesce(a.rows,0) observed_rows,
            e.streams-coalesce(a.rows,0) missing_stream_count,
            coalesce(a.rows,0)=0 all_streams_missing,
            c.instant BETWEEN b.first_utc AND b.last_utc within_observed_timestamp_span
            FROM clock c CROSS JOIN expected e CROSS JOIN bounds b LEFT JOIN actual a USING(instant)
            WHERE coalesce(a.rows,0)<e.streams ORDER BY c.instant''',parameters=dict(calendar='whole local calendar month, including source coverage boundaries',grid_seconds=60,duplicate_check='S2-05.a'))
        partial=f's2_05_c_partial_stream_gaps_{month}.csv'
        if any(int(r['observed_rows'])>0 for r in missing):
            p.query(partial,base+'''SELECT c.instant,s.name,s.aggregation FROM clock c
                JOIN actual a USING(instant) CROSS JOIN expected e CROSS JOIN streams s
                WHERE a.rows>0 AND a.rows<e.streams AND NOT EXISTS(SELECT 1 FROM m
                  WHERE m.instant=c.instant AND m.name=s.name AND m.aggregation=s.aggregation)
                ORDER BY c.instant,s.name,s.aggregation''')
        else:
            p.query(partial,'''SELECT NULL::TIMESTAMPTZ instant,NULL::VARCHAR name,NULL::VARCHAR aggregation WHERE false''',
                parameters=dict(reason='All detected missing instants have zero observed rows; there are no partially populated instants.',checked_by=name))
        files.append(name);partial_files.append(partial)
    combine(p,'s2_05_c_missing_slots.csv',files)
    p.finish('Missing slots are checked on the full minute grid of every local calendar month, with UTC and local times, expected stream counts and partial-stream checks; missing calendar dates beyond a file endpoint are distinguished from gaps inside its observed span.')


def sentinels(p,paths):
    p.begin('S2-05.d');files=[]
    for path in paths:
        month=month_of(path);m=projection(p,path)
        candidates=f's2_05_d_candidates_{month}.csv'
        p.query(candidates,f'''WITH m AS({m}),frequencies AS(SELECT value,count(DISTINCT name) signals,
            count(DISTINCT unit) unit_types,count(*) rows FROM m WHERE value IS NOT NULL AND isfinite(value) GROUP BY 1),
            extremes AS(SELECT name,min(value) lo,max(value) hi FROM m GROUP BY 1),
            repeated_extremes AS(SELECT value,count(*) extreme_signals FROM(
              SELECT lo value FROM extremes UNION ALL SELECT hi FROM extremes) GROUP BY 1),
            thresholds AS(SELECT unnest([5,10,20]) minimum_signals)
            SELECT {literal(month)} AS month,f.*,coalesce(e.extreme_signals,0) extreme_signals,t.minimum_signals,
              value IN (327680,-1,9999,65535) fixed_candidate,
              (signals>=minimum_signals AND unit_types>=3) OR extreme_signals>=minimum_signals data_driven_candidate
            FROM frequencies f LEFT JOIN repeated_extremes e USING(value) CROSS JOIN thresholds t
            WHERE value IN (327680,-1,9999,65535) OR ((signals>=minimum_signals AND unit_types>=3) OR extreme_signals>=minimum_signals)
            QUALIFY fixed_candidate OR row_number() OVER(PARTITION BY minimum_signals ORDER BY rows DESC,value)<=14
            ORDER BY minimum_signals,rows DESC,value''',parameters=dict(fixed_values=[327680,-1,9999,65535],minimum_signals=[5,10,20],minimum_unit_types=3,maximum_ranked_candidates=14))
        candidate_path=literal((OUT/candidates).as_posix())
        name=f's2_05_d_sentinel_register_{month}.csv'
        template='''WITH m AS(SOURCE),neighbors AS(SELECT *,lag(value) OVER w before_value,lead(value) OVER w after_value
            FROM m WINDOW w AS(PARTITION BY name,aggregation ORDER BY instant)),
            candidates AS(SELECT DISTINCT try_cast(value AS DOUBLE) value FROM read_csv(CANDIDATES,all_varchar=true))
            SELECT MONTH AS month,n.name,n.aggregation,n.unit,n.value,count(*) rows,
              count(DISTINCT before_value) distinct_before_values,count(DISTINCT after_value) distinct_after_values,
              count(*) FILTER(WHERE before_value=n.value) same_before_rows,
              count(*) FILTER(WHERE after_value=n.value) same_after_rows,
              min(before_value) minimum_before,max(before_value) maximum_before,
              min(after_value) minimum_after,max(after_value) maximum_after,
              'Candidate sentinel' classification,SCOPE scope
            FROM neighbors n JOIN candidates c USING(value) GROUP BY n.name,n.aggregation,n.unit,n.value
            ORDER BY n.name,n.aggregation,n.value'''
        sql=template.replace('SOURCE',m).replace('CANDIDATES',candidate_path).replace('MONTH',literal(month)).replace('SCOPE',literal('full month'))
        try:p.query(name,sql,parameters=dict(scope='full month',verdict='candidate only; no documented invalidity verdict'))
        except Exception:
            sql=template.replace('SOURCE',projection(p,path,[10,17,24])).replace('CANDIDATES',candidate_path).replace('MONTH',literal(month)).replace('SCOPE',literal('fallback: local days 10,17,24'))
            p.query(name,sql,parameters=dict(scope='fallback local days 10/17/24',reason='full neighbor query failed or exceeded its budget'))
        files.append(name)
    combine(p,'s2_05_d_sentinel_register.csv',files)
    p.assumption('A-SENTINELS','Cross-signal common values and shared extrema identify candidates, not invalid measurements.','S2-05.d','Fixed four values plus 5/10/20-signal sensitivity; at least three units for common-value candidates',';'.join(p.current_evidence))
    p.finish('Sentinel candidates are registered by signal, unit, aggregation and month with neighboring-value summaries and sensitivity thresholds; none is declared invalid or valid without signal-specific documentation.',
        'Supported','medium','Hypothesis',manual='Ask ProRail for the engineering meanings of fixed candidates and distinguish legitimate common values, such as zero, from PLC placeholders.')


def nulls(p,paths):
    p.begin('S2-05.e');files=[]
    for path in paths:
        month=month_of(path);m=projection(p,path)
        null_signals=f's2_05_e_null_counts_{month}.csv'
        counts=p.query(null_signals,f'''WITH m AS({m}) SELECT {literal(month)} AS month,name,aggregation,
            count(*) rows,count(*) FILTER(WHERE value IS NULL) null_rows,
            count(*) FILTER(WHERE value IS NOT NULL AND NOT isfinite(value)) nonfinite_rows
            FROM m GROUP BY 2,3 ORDER BY name,aggregation''')
        total=sum(int(r['null_rows']) for r in counts)
        name=f's2_05_e_nulls_{month}.csv'
        if total:
            p.query(name,f'''WITH all_values AS({m}),m AS(SELECT * FROM all_values WHERE (name,aggregation) IN
                (SELECT name,aggregation FROM read_csv({literal((OUT/null_signals).as_posix())},all_varchar=true)
                  WHERE try_cast(null_rows AS BIGINT)>0)),x AS(SELECT *,lag(value IS NULL) OVER w previous_null
                FROM m WINDOW w AS(PARTITION BY name,aggregation ORDER BY instant)),
                runs AS(SELECT *,sum(CASE WHEN previous_null IS NULL OR previous_null<>(value IS NULL) THEN 1 ELSE 0 END)
                  OVER(PARTITION BY name,aggregation ORDER BY instant) run_id FROM x),
                null_runs AS(SELECT name,aggregation,run_id,count(*) length FROM runs WHERE value IS NULL GROUP BY 1,2,3)
                SELECT {literal(month)} AS month,name,aggregation,count(*) null_runs,max(length) maximum_null_run_rows,sum(length) null_rows
                FROM null_runs GROUP BY 2,3 ORDER BY name,aggregation''')
        else:
            p.query(name,f'''SELECT month,name,aggregation,0 null_runs,0 maximum_null_run_rows,0 null_rows
                FROM read_csv({literal((OUT/null_signals).as_posix())},all_varchar=true) ORDER BY name,aggregation''')
        p.query(f's2_05_e_simultaneous_nulls_{month}.csv',f'''WITH m AS({m}) SELECT instant,count(DISTINCT name) null_signals,
            count(*) null_streams FROM m WHERE value IS NULL GROUP BY 1 ORDER BY null_streams DESC,instant''')
        files.append(name)
    combine(p,'s2_05_e_nulls.csv',files)
    p.finish('Null values, non-finite values, consecutive null runs and simultaneous null timestamps are checked separately; a null is never conflated with a missing timestamp or physical zero.')


def constants(p,paths):
    p.begin('S2-05.f')
    union=' UNION ALL '.join(f"SELECT name,aggregation,unit,value,{literal(month_of(path))} AS month FROM ({projection(p,path)}) projected" for path in paths)
    p.query('s2_05_f_constant_signals.csv',f'''WITH m AS({union}),freq AS(SELECT name,aggregation,value,count(*) rows
        FROM m WHERE value IS NOT NULL AND isfinite(value) GROUP BY 1,2,3),
        modal AS(SELECT name,aggregation,sum(rows) finite_rows,max(rows) modal_rows,count(*) distinct_finite_values,
          min(value) minimum,max(value) maximum FROM freq GROUP BY 1,2),
        totals AS(SELECT name,aggregation,first(unit) unit,count(*) total_rows,count(DISTINCT month) AS months
          FROM m GROUP BY 1,2)
        SELECT t.*,f.finite_rows,f.modal_rows,f.distinct_finite_values,f.minimum,f.maximum,
          100.0*modal_rows/nullif(finite_rows,0) modal_finite_pct,
          CASE WHEN finite_rows IS NULL THEN 'no finite observations'
            WHEN distinct_finite_values=1 THEN 'constant for whole observed period'
            WHEN modal_rows>=.99*finite_rows THEN 'mostly constant, at least 99 percent'
            ELSE 'changing' END classification
        FROM totals t LEFT JOIN modal f USING(name,aggregation) ORDER BY name,aggregation''',
        parameters=dict(mostly_constant_threshold=.99,denominator='finite observations',scope='whole observed period; aggregate only, no file merge'))
    p.finish('Whole-period constancy and at-least-99-percent modal-value dominance are evaluated over finite observations for each signal and aggregation; steady values are not interpreted as a sensor failure.')


def ranges(p,paths):
    p.begin('S2-05.g');files=[]
    p.query('s2_05_g_plausibility_table.csv','''SELECT * FROM(VALUES
        ('frequency','Hz or frequency name',45.0,55.0,'proposed broad band'),
        ('frequency','Hz or frequency name',49.0,51.0,'proposed narrow sensitivity band'),
        ('cosine_phi','Cosinus Phi name',-1.0,1.0,'proposed dimensionless physical range; reported unit retained'),
        ('percentage','percent unit',0.0,100.0,'proposed physical range'),
        ('current','A unit',0.0,NULL,'proposed nonnegative current'),
        ('wind_speed','wind-speed name',0.0,NULL,'proposed nonnegative speed; reported unit is not silently corrected'))
        t(rule,quantity_basis,lower_bound,upper_bound,status)''')
    for path in paths:
        month=month_of(path);name=f's2_05_g_range_check_{month}.csv'
        p.query(name,f'''WITH m AS({projection(p,path)}),stats AS(SELECT name,aggregation,first(unit) unit,
            min(value) minimum,max(value) maximum,quantile_cont(value,.001) p0_1,quantile_cont(value,.999) p99_9,
            count(*) FILTER(WHERE value IS NOT NULL AND NOT isfinite(value)) nonfinite_rows FROM m GROUP BY 1,2),
            classified AS(SELECT *,CASE WHEN lower(name) LIKE '%cosinus phi%' THEN 'cosine_phi'
              WHEN unit='Hz' OR lower(name) LIKE '%frequentie%' THEN 'frequency'
              WHEN unit='%' THEN 'percentage' WHEN unit='A' THEN 'current'
              WHEN lower(name) LIKE '%windsnelheid%' THEN 'wind_speed' ELSE 'no proposed limit' END proposed_rule FROM stats),
            rules AS(SELECT * FROM read_csv({literal((OUT/'s2_05_g_plausibility_table.csv').as_posix())}))
            SELECT {literal(month)} AS month,c.*,r.lower_bound,r.upper_bound,r.status proposal,
              (coalesce(minimum<lower_bound,false) OR coalesce(maximum>upper_bound,false)) outside_proposed_range,
              (coalesce(p0_1<lower_bound,false) OR coalesce(p99_9>upper_bound,false)) central_range_outside_proposal
            FROM classified c LEFT JOIN rules r ON c.proposed_rule=r.rule ORDER BY name,aggregation,r.lower_bound''')
        files.append(name)
    combine(p,'s2_05_g_range_check.csv',files)
    p.assumption('A-RANGES','Physical plausibility limits are proposals, not documented alarm thresholds; frequency bands are compared.','S2-05.g','45-55 and 49-51 Hz; cosine -1..1; percentage 0..100; current and wind speed nonnegative',';'.join(p.current_evidence))
    p.finish('Exact min/max and p0.1/p99.9 statistics are compared with explicitly proposed physical ranges and alternate frequency bands; the original units remain visible, and range flags do not automatically exclude observations.',
        'Supported','medium','Hypothesis',manual='Confirm scale factors, engineering units and intended physical limits, especially cosine-phi and wind-speed quantities.')
