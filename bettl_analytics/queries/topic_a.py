"""Topic A: warning descriptions and indicative early-warning analyses.

All source access is parameterised. Only in-memory aggregates are cached.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from bisect import bisect_left
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import math
import re
from statistics import median
from typing import Literal
from zoneinfo import ZoneInfo

from ..db import query
from ..filters import Filters
from ..format import fmt_hours, infer_format
from ..labels import SYSTEM_LABELS
from ..registry import register
from ..style import unit_display
from ..result import AnalysisResult, Column, Metric, json_safe

LOCAL = ZoneInfo("Europe/Amsterdam")
EMPTY = "No warnings in this period. Try a wider date range or a lower minimum duration."
TABLES = ["fact_incident", "link_incident_driver", "dim_object", "dim_system", "dim_label"]
EVENT_TYPES = ("strict_failures", "broad_failures", "unavailable_starts", "fault_starts", "flickers")


def _name(value):
    text = re.sub(r"\s*\[[^]]*\]", "", value or "Unknown component")
    text = re.sub(r"\s*\([A-Z]{2,}\d[A-Z0-9_.-]*\)", "", text)
    text = re.sub(r"\*?T\.\d{2}=[A-Z0-9_-]+", "", text)
    text = re.sub(r"\(\s*\)", "", text)
    return text.strip(" -") or "Unknown component"


def _duration(hours):
    return fmt_hours(hours)


def _scope(filters):
    location = {"all": "all locations", "T.00": "platform", "T.10": "tube 1", "T.20": "tube 2"}.get(filters.location, "all locations")
    phase = "including commissioning" if filters.include_commissioning else "operational period"
    return f"{filters.date_from:%d %b} to {filters.date_to:%d %b %Y}; {location}; at least {filters.min_duration_s} seconds; {phase}"


def _result(id, title, filters, data=None, *, headline=None, n=None, caveats=None, tables=None, hint=None):
    records = json_safe(data or [])
    names = list(records[0]) if records else []
    labels = {"driver_system": "System", "driver_display_name": "Component", "start_local": "Start (local time)",
              "end_local": "End (local time)", "duration_h": "Duration", "hours": "Warning hours",
              "share_pct": "Share of hours", "cumulative_pct": "Cumulative share", "incident_id": "Warning ID",
              "duration_readable": "Duration", "median_duration_h": "Median duration", "max_duration_h": "Longest duration",
              "hours_expired": "Time past the 36-hour limit", "display_name_en": "Component", "class_label": "Component type",
              "match_type": "Match", "offset_s": "Offset to the warning", "in_rules": "In a safety rule",
              "rank_score": "Evidence score", "days_since_previous": "Time since previous warning",
              "same_day_cluster": "Within 24 hours of previous", "max_level": "Highest level",
              "expiry_reached": "Past the 36-hour limit", "expired_warnings": "Past the 36-hour limit",
              "median_lead_h": "Median lead time", "watch_share_pct": "Share of days under watch"}
    formats = {"days_since_previous": "duration_d", "rank_score": "number", "hours_expired": "duration_h"}
    columns = [Column(name=name, label_en=labels.get(name, name.replace("_", " ").capitalize()),
                      unit="hours" if name.endswith("_h") or name == "hours" else "percent" if name.endswith("_pct") else None,
                      format=formats.get(name) or infer_format(name)) for name in names]
    return AnalysisResult(id=id, title=title, data=records, columns=columns,
                          headline=[Metric(**item) for item in (headline or [])], n=len(records) if n is None else n,
                          caveats=caveats or [], provenance={"tables": tables or TABLES,
                              "labels": "Foundation dictionary labels with the prompt's standard display names for the six warning-driver systems."},
                          chart_hint={"scope": _scope(filters),
                                      "source_note": f"Source: BETTL control-system logbook (cleaned), {filters.date_from:%d %B} to {filters.date_to:%d %B %Y}",
                                      **(hint or {})})


@lru_cache(maxsize=128)
def _warnings(filters: Filters, all_gaps=False):
    rows = query("""SELECT * FROM analytics_warnings
        WHERE (? OR is_default) AND start_date BETWEEN ? AND ?
          AND ("window" = 'operational' OR (? AND "window" = 'commissioning')) AND duration_h * 3600 >= ?
          AND (? = 'all' OR contains(indicators, ?))
        ORDER BY start_utc, incident_id""",
                 [all_gaps, filters.date_from, filters.date_to, filters.include_commissioning,
                  filters.min_duration_s, filters.location, filters.location])
    for row in rows:
        row["driver_system_source_label"] = row["driver_system"]
        row["driver_system"] = SYSTEM_LABELS.get(row["driver_system_code"], row["driver_system"])
        row["driver_display_name"] = _name(row["driver_display_name"])
        row["duration_readable"] = _duration(row["duration_h"])
        row["locations"] = ", ".join(label for code, label in (("T.00", "Platform"), ("T.10", "Tube 1"), ("T.20", "Tube 2")) if code in row["indicators"])
        row["bar_label"] = f"{row['start_local']:%d %b %H:%M} · {row['driver_display_name']}"
        row["dot_size"] = 8 + 7 * math.log10(1 + row["duration_h"] * 60)
    return rows


def _selected(filters):
    rows = _warnings(filters)
    if not rows:
        return None
    return next((row for row in rows if row["incident_id"] == filters.selected_id), max(rows, key=lambda row: row["duration_h"]))


def _summary(rows, pareto="hours"):
    groups = defaultdict(list)
    for row in rows:
        groups[(row["driver_system_code"], row["driver_system"])].append(row)
    total = sum(row["duration_h"] for row in rows)
    result = []
    for (code, label), group in groups.items():
        hours = sum(row["duration_h"] for row in group)
        result.append({"driver_system_code": code, "driver_system": label, "warnings": len(group),
                       "n": len(group),
                       "hours": hours, "share_pct": hours / total * 100 if total else 0,
                       "median_duration_h": median(row["duration_h"] for row in group),
                       "max_duration_h": max(row["duration_h"] for row in group),
                       "expired_warnings": sum(row["expiry_reached"] for row in group)})
    result.sort(key=lambda row: (-row["hours" if pareto == "hours" else "warnings"], row["driver_system"]))
    cumulative, denominator = 0, total if pareto == "hours" else len(rows)
    for row in result:
        cumulative += row["hours" if pareto == "hours" else "warnings"]
        row["cumulative_pct"] = cumulative / denominator * 100 if denominator else 0
    return result


def _quantile(values, q):
    if not values:
        return None
    values = sorted(values)
    index = (len(values) - 1) * q
    low = int(index)
    return values[low] + (values[min(low + 1, len(values) - 1)] - values[low]) * (index - low)


@register(id="warnings_kpis", question="How many availability warnings occurred, and how long did they last?",
          when_to_use="Use for the overview and to compare date ranges, locations, or minimum durations.",
          how_to_read="Counts describe closed warning incidents. Hours include each incident's full duration, including permitted merge gaps. Drivers are temporal candidates.",
          outputs="One summary row and metric records A-K1 to A-K6, with quartiles and sample size.")
def warnings_kpis(filters: Filters):
    rows = _warnings(filters)
    summary = _summary(rows)
    durations = [row["duration_h"] for row in rows]
    values = {"warnings": len(rows), "warning_hours": sum(durations),
              "top_system": summary[0]["driver_system"] if summary else None,
              "top_system_share_pct": summary[0]["share_pct"] if summary else 0,
              "expired_warnings": sum(row["expiry_reached"] for row in rows),
              "expired_hours": sum(row["hours_expired"] for row in rows),
              "median_duration_h": median(durations) if durations else None,
              "max_duration_h": max(durations) if durations else None,
              "q1_duration_h": _quantile(durations, .25), "q3_duration_h": _quantile(durations, .75),
              "closure_warnings": sum(row["closure_reached"] for row in rows)}
    values["iqr_duration_h"] = values["q3_duration_h"] - values["q1_duration_h"] if durations else None
    metrics = [("A-K1", "Warnings", "warnings", "warnings"), ("A-K2", "Warning hours", "warning_hours", "hours"),
               ("A-K3", f"Largest driver share: {values['top_system'] or 'none'}", "top_system_share_pct", "percent"),
               ("A-K4", "Past the 36-hour limit", "expired_warnings", "warnings"),
               ("A-K4-hours", "Hours after the repair limit", "expired_hours", "hours"),
               ("A-K5", "Typical warning", "median_duration_h", "hours"),
               ("A-K5-max", "Longest warning", "max_duration_h", "hours"),
               ("A-K6", "Tube closure warnings reached", "closure_warnings", "warnings")]
    return _result("warnings_kpis", f"{len(rows)} warnings account for {sum(durations):,.1f} hours", filters, [values],
                   n=len(rows), headline=[dict(id=id, label=label, value=values[key], unit=unit) for id, label, key, unit in metrics],
                   caveats=["A logged warning is not evidence of a physical tube closure.", "Drivers are timing-based candidates, not proven causes."])


@register(id="warnings_list", question="When did each warning start, how long did it last, and which component matched its boundaries?",
          when_to_use="Use for the warning catalogue, time overview, and duration comparison.",
          how_to_read="Warnings are included by local start date. Each row retains its full duration. Both boundary matches outrank a start-only or end-only match.",
          outputs="A-T1 catalogue rows, including local timestamps, duration, warning levels, locations, and primary driver.")
def warnings_list(filters: Filters):
    rows = _warnings(filters)
    selected = _selected(filters)
    title = f"{len(rows)} warnings last from {_duration(min(r['duration_h'] for r in rows))} to {_duration(max(r['duration_h'] for r in rows))}" if rows else EMPTY
    return _result("warnings_list", title, filters, rows,
                   hint={"selected_id": selected["incident_id"] if selected else None,
                         "duration_title": f"{sum(r['expiry_reached'] for r in rows)} warnings passed the 36-hour repair limit" if rows else EMPTY,
                         "timeline_title": f"{len(rows)} warnings are concentrated in {len({r['start_date'].month for r in rows})} months" if rows else EMPTY})


@register(id="driver_summary", question="Which equipment systems account for the most warning hours or warnings?",
          when_to_use="Use to compare warning burden between systems and to build the Pareto chart.",
          how_to_read="The share is based on warning hours. The cumulative line follows the selected hours or count ordering. Attribution is based on timing, not causation.",
          outputs="A-T2 system totals, warning counts, duration statistics, hours shares, and cumulative selected-metric percentages.")
def driver_summary(filters: Filters, pareto: Literal["hours", "count"] = "hours"):
    rows = _warnings(filters)
    summary = _summary(rows, pareto)
    if summary:
        top = summary[0]
        title = f"{top['driver_system']} accounts for {top['share_pct']:.1f}% of warning hours" if pareto == "hours" else f"{top['driver_system']} has the most warnings ({top['warnings']})"
    else:
        title = EMPTY
    return _result("driver_summary", title, filters, summary, n=len(rows), hint={"pareto": pareto},
                   caveats=["System attribution is a timing-based hypothesis.",
                            *[f"{row['driver_system']}: n = {row['warnings']}; small system samples may be unstable." for row in summary if row["warnings"] < 5]])


@register(id="recurrence", question="How often do warnings recur within the same equipment system?",
          when_to_use="Use to identify repeated warnings and clusters less than 24 hours apart.",
          how_to_read="Dates are local. Gaps use elapsed UTC seconds between consecutive starts, so daylight saving time is respected. The first warning has no previous gap.",
          outputs="A-T5: one row per system warning, with previous-start gap and a same-day cluster flag.")
def recurrence(filters: Filters):
    rows, previous, output = _warnings(filters), {}, []
    for row in rows:
        code = row["driver_system_code"]
        last = previous.get(code)
        gap = (row["start_utc"] - last).total_seconds() / 86400 if last else None
        output.append({"driver_system_code": code, "driver_system": row["driver_system"],
                       "incident_id": row["incident_id"], "start_local": row["start_local"],
                       "days_since_previous": gap, "same_day_cluster": gap is not None and gap < 1})
        previous[code] = row["start_utc"]
    clusters = sum(row["same_day_cluster"] for row in output)
    return _result("recurrence", f"{clusters} warnings recur within 24 hours in the same system", filters, output, n=len(rows),
                   headline=[dict(id="recurrence_clusters", label="Warnings within 24 hours of a previous warning", value=clusters, unit="warnings")])


@register(id="recovery_curve", question="What fraction of warnings remain open after a given time?",
          when_to_use="Use to compare typical repair durations with the long-duration tail and the 36-hour limit.",
          how_to_read="Each step is the empirical percentage with a duration greater than the elapsed time. All incidents are closed. System curves require at least three warnings.",
          outputs="A-C4 step-curve rows with group, elapsed hours, percentage still open, and group sample size.")
def recovery_curve(filters: Filters, show_systems: bool = True):
    rows = _warnings(filters)
    groups = {"All warnings": rows}
    if show_systems:
        for label in sorted({row["driver_system"] for row in rows}):
            group = [row for row in rows if row["driver_system"] == label]
            if len(group) >= 3:
                groups[label] = group
    output = []
    for label, group in groups.items():
        if not group:
            continue
        durations = [row["duration_h"] for row in group]
        code = "all" if label == "All warnings" else group[0]["driver_system_code"]
        times = sorted({1 / 60, 1000., *durations})
        for elapsed in times:
            output.append({"group": label, "driver_system_code": code, "elapsed_h": elapsed,
                           "still_open_pct": sum(duration > elapsed for duration in durations) / len(group) * 100,
                           "n": len(group)})
    if not rows:
        title = EMPTY
    elif median(row["duration_h"] for row in rows) < 1 and max(row["duration_h"] for row in rows) >= 48:
        title = "Most warnings clear within an hour; a few last days"
    else:
        title = f"Half of {len(rows)} warnings clear within {_duration(median(row['duration_h'] for row in rows))}"
    return _result("recovery_curve", title,
                   filters, output, n=len(rows), hint={"show_systems": show_systems},
                   caveats=[f"{label}: n = {len(group)}; small system samples may be unstable."
                            for label, group in groups.items() if 0 < len(group) < 5])


@lru_cache(maxsize=256)
def _drivers(incident_id):
    return query("""SELECT l.object_key, o.display_name_en, o.object_class,
        coalesce(c.label_en, o.object_class) AS class_label, o.system_code,
        l.relation, l.offset_s, l.in_rules, l.rank_score,
        coalesce(r.label_en, replace(l.relation, '_', ' ')) AS match_type
        FROM link_incident_driver l LEFT JOIN dim_object o USING(object_key)
        LEFT JOIN dim_label c ON c.label_type='object_class' AND c.raw_value=o.object_class
        LEFT JOIN dim_label r ON r.label_type='relation' AND r.raw_value=l.relation
        WHERE l.incident_id=? ORDER BY l.rank_score DESC, abs(l.offset_s), l.object_key, l.relation""", [incident_id])


def _drill_objects(incident):
    if not incident:
        return []
    drivers = _drivers(incident["incident_id"])
    scores = defaultdict(int)
    exact = set()
    for row in drivers:
        scores[row["object_key"]] += row["rank_score"]
        if row["relation"] in ("start_match", "end_match"):
            exact.add(row["object_key"])
    ranked = sorted(scores, key=lambda key: (-scores[key], key))[:5]
    return sorted(set(ranked) | exact | ({incident["driver_object_key"]} if incident["driver_object_key"] else set()))


def _ranges(incident, window):
    delta = timedelta(minutes={"60m": 60, "6h": 360, "24h": 1440}[window])
    if incident["duration_h"] > 24:
        return [("Start", incident["start_utc"] - delta, incident["start_utc"] + delta),
                ("End", incident["end_utc"] - delta, incident["end_utc"] + delta)]
    return [("Warning", incident["start_utc"] - delta, incident["end_utc"] + delta)]


def _drill_hint(incident, window):
    if not incident:
        return {"incident": None, "window": window, "panels": []}
    return {"incident": json_safe(incident), "incident_id": incident["incident_id"],
            "start_local": incident["start_local"].isoformat(), "end_local": incident["end_local"].isoformat(),
            "duration_h": incident["duration_h"], "window": window,
            "panels": [{"panel": label, "start_local": left.astimezone(LOCAL).isoformat(), "end_local": right.astimezone(LOCAL).isoformat()}
                       for label, left, right in _ranges(incident, window)]}


@register(id="incident_drivers", question="Which components have timing-based links to the selected warning?",
          when_to_use="Use to inspect the evidence behind the primary driver and competing candidates.",
          how_to_read="Start or end match means a boundary falls within two seconds. Near means within 60 seconds. Active during is weaker evidence. The score ranks hypotheses.",
          outputs="A-T3 candidate relation rows with plain component and class labels, signed offsets, escalation-rule membership, and score.")
def incident_drivers(filters: Filters):
    incident = _selected(filters)
    rows, relation_count = [], 0
    if incident:
        strongest = {}
        relations = defaultdict(list)
        # _drivers is ordered by score, then closest offset: the first row per component is its strongest relation.
        for row in _drivers(incident["incident_id"]):
            relation_count += 1
            relations[row["object_key"]].append(row["match_type"])
            strongest.setdefault(row["object_key"], row)
        for key, row in strongest.items():
            rows.append(dict(row, display_name_en=_name(row["display_name_en"]),
                             match_type=str(row["match_type"]).capitalize(),
                             relations=", ".join(dict.fromkeys(relations[key])).capitalize()))
    return _result("incident_drivers", f"Timing links for the warning on {incident['start_local']:%d %B}" if incident else EMPTY,
                   filters, rows, n=len(rows), hint={**_drill_hint(incident, "60m"), "relation_rows": relation_count},
                   caveats=["A temporal match is not proof that the component caused the warning.",
                            "One row per component: the strongest timing relation is shown; all relations are listed in the relations column."])


@register(id="incident_events", question="What state changes occurred around the selected warning's start and end?",
          when_to_use="Use to inspect a warning's primary driver, exact-match candidates, and five highest-scoring objects.",
          how_to_read="Only primary logbook rows are shown. Long warnings have separate start and end panels. Markers distinguish failure flags and unavailable or fault episode boundaries. Raw messages are suppressed.",
          outputs="A-C5 timeline records with local timestamp, component, event kind, panel and source identifier.")
def incident_events(filters: Filters, window: Literal["60m", "6h", "24h"] = "60m"):
    incident = _selected(filters)
    output = []
    if incident:
        objects = _drill_objects(incident)
        for panel, left, right in _ranges(incident, window):
            rows = query("""SELECT e.event_id, e.ts_utc, e.object_key, o.display_name_en, o.system_code,
                  e.failure_strict, e.failure_broad, e.edge,
                  p.family_group AS start_family, q.family_group AS end_family
                FROM fact_event e LEFT JOIN dim_object o USING(object_key)
                LEFT JOIN fact_episode p ON p.start_event_id=e.event_id AND p.is_primary_for_analysis
                LEFT JOIN fact_episode q ON q.end_event_id=e.event_id AND q.is_primary_for_analysis
                WHERE e.stream='logbook' AND e.is_primary_for_analysis
                  AND list_contains(?, e.object_key) AND e.ts_utc BETWEEN ? AND ?
                ORDER BY e.ts_utc, e.event_id""", [objects, left, right])
            for row in rows:
                kinds = []
                if row["failure_strict"]:
                    kinds.append("Strict failure")
                elif row["failure_broad"]:
                    kinds.append("Broad failure only")
                for boundary, suffix in (("start_family", "start"), ("end_family", "end")):
                    if row[boundary] == "component_unavailable":
                        kinds.append(f"Unavailable {suffix}")
                    elif row[boundary] == "storing":
                        kinds.append(f"Fault {suffix}")
                for kind in kinds or ["Other state change"]:
                    output.append({"event_id": row["event_id"], "ts_local": row["ts_utc"].astimezone(LOCAL),
                                   "object_key": row["object_key"], "display_name_en": _name(row["display_name_en"]),
                                   "system_code": row["system_code"], "event_kind": kind, "panel": panel})
    return _result("incident_events", (f"Warning on {incident['start_local']:%d %B}: {len(output)} events on {len({r['object_key'] for r in output})} component{'' if len({r['object_key'] for r in output}) == 1 else 's'} around it" if incident else EMPTY),
                   filters, output, hint=_drill_hint(incident, window), tables=TABLES + ["fact_event", "fact_episode"])


@register(id="incident_sensors", question="What did available sensors record around the selected warning?",
          when_to_use="Use alongside the event timeline to inspect measured values on the candidate components.",
          how_to_read="Minute means use the delivered Average statistic, excluding empty and known placeholder readings. Suspect and out-of-range readings remain flagged. Signals are grouped by their delivered unit.",
          outputs="A-C6 minute series records from the foundation window macro, with local time, signal display name, unit and quality flags.")
def incident_sensors(filters: Filters, window: Literal["60m", "6h", "24h"] = "60m"):
    incident, output = _selected(filters), []
    if incident:
        objects = _drill_objects(incident)
        for panel, left, right in _ranges(incident, window):
            rows = query("""SELECT f.signal_id, f.ts_utc, s.display_name_en, s.system_code, s.unit, s.quantity,
                       f.v_avg, f.present_mask, f.null_mask, f.placeholder_mask, f.suspect_mask, f.out_of_range_mask
                    FROM measurement_window_by_object(?, ?, ?) f
                    JOIN dim_signal s USING(signal_id)
                    WHERE NOT s.is_backup ORDER BY f.signal_id, f.ts_utc""", [objects, left, right])
            for row in rows:
                valid = row["present_mask"] & 2 and not row["null_mask"] & 2 and not row["placeholder_mask"] & 2
                output.append({"signal_id": row["signal_id"], "ts_local": row["ts_utc"].astimezone(LOCAL),
                               "display_name_en": _name(row["display_name_en"]).replace("(count)", "(Hz)").replace("(mm/s)", "(m/s)"),
                               "unit": unit_display(row["unit"], row["display_name_en"]),
                               "system_code": row["system_code"],
                               "value": row["v_avg"] if valid else None,
                               "suspect": bool(row["suspect_mask"] & 2), "out_of_range": bool(row["out_of_range_mask"] & 2), "panel": panel})
    result = _result("incident_sensors", "Sensor readings around the warning" if output else "These components have no sensor data.",
                   filters, output, hint=_drill_hint(incident, window), tables=["fact_measurement", "dim_signal", *TABLES])
    result.chart_hint["source_note"] = f"Source: BETTL minute sensor measurements (cleaned), {filters.date_from:%d %B} to {filters.date_to:%d %B %Y}"
    return result


@lru_cache(maxsize=1)
def _activity():
    """Keep sorted event times and local-day counts for the five event types."""
    rows = query("""WITH observations AS (
        SELECT e.object_key, o.system_code, e.ts_utc,
          CASE WHEN e.failure_strict THEN 'strict_failures' ELSE 'broad_failures' END AS event_type,
          e.failure_strict AS add_broad
        FROM fact_event e JOIN dim_object o USING(object_key)
        WHERE e.stream='logbook' AND e.is_primary_for_analysis AND e.failure_broad
        UNION ALL
        SELECT p.object_key, o.system_code, p.start_utc,
          CASE WHEN p.family_group='component_unavailable' THEN 'unavailable_starts'
               WHEN p.family_group='storing' THEN 'fault_starts' ELSE 'flickers' END,
          false
        FROM fact_episode p JOIN dim_object o USING(object_key)
        WHERE p.is_primary_for_analysis AND
          (p.family_group IN ('component_unavailable','storing') OR
           (p.flicker AND p.family_group <> 'indicator_level' AND
            o.object_class NOT IN ('train_detector','train_standstill_detection','track_section','railway_signal','running_direction')))
        UNION ALL
        SELECT p.object_key, o.system_code, p.start_utc, 'flickers', false
        FROM fact_episode p JOIN dim_object o USING(object_key)
        WHERE p.is_primary_for_analysis AND p.flicker
          AND p.family_group IN ('component_unavailable','storing')
          AND o.object_class NOT IN ('train_detector','train_standstill_detection','track_section','railway_signal','running_direction')
        ), expanded AS (
          SELECT object_key, system_code, ts_utc, event_type FROM observations
          UNION ALL
          SELECT object_key, system_code, ts_utc, 'broad_failures' FROM observations WHERE add_broad
        )
        SELECT object_key, system_code, event_type,
            list(epoch(ts_utc) ORDER BY ts_utc) AS times,
            histogram(cast(timezone('Europe/Amsterdam', ts_utc) AS DATE)) AS daily
        FROM expanded GROUP BY object_key,system_code,event_type""")
    times, daily, system_times = defaultdict(list), defaultdict(Counter), defaultdict(list)
    for row in rows:
        kind = row["event_type"]
        times[(row["object_key"], kind)] = row["times"]
        daily[(row["object_key"], kind)] = row["daily"]
        system_times[(row["system_code"], kind)].extend(row["times"])
    for values in system_times.values():
        values.sort()
    return times, daily, system_times


def _count(times, left, right):
    return bisect_left(times, right) - bisect_left(times, left)


@lru_cache(maxsize=1)
def _calendar():
    return [row["local_date"] for row in query("SELECT local_date FROM dim_calendar WHERE \"window\"='operational' ORDER BY local_date")]


@lru_cache(maxsize=1)
def _all_warning_days():
    result = defaultdict(set)
    # Quiet days use every default-merge operational warning, including flickers.
    for row in _warnings(Filters(min_duration_s=0)):
        last = (row["end_utc"] - timedelta(microseconds=1)).astimezone(LOCAL).date()
        cursor = row["start_date"]
        while cursor <= last:
            result[row["driver_system_code"]].add(cursor)
            cursor += timedelta(days=1)
    return result


@lru_cache(maxsize=1)
def _observation_start():
    return query("SELECT min(ts_utc) AS first FROM fact_event WHERE stream='logbook' AND is_primary_for_analysis")[0]["first"].timestamp()


EPISODE_GAP_S = 24 * 3600
EXCLUSION_AFTER_S = 24 * 3600
SUMMARY_TYPES = ("broad_failures", "unavailable_starts", "fault_starts")


@lru_cache(maxsize=1)
def _system_warning_intervals():
    """All default-merge warnings per driver system (any phase, any duration), chained into episodes.

    Warnings of one system less than 24 hours apart (previous end to next start) form one
    episode; every warning in an episode uses the first warning's start as its anchor.
    """
    rows = query("""SELECT incident_id, driver_system_code, start_utc, end_utc FROM analytics_warnings
        WHERE is_default ORDER BY start_utc, incident_id""")
    by_system = defaultdict(list)
    for row in rows:
        by_system[row["driver_system_code"]].append(row)
    anchors = {}
    for items in by_system.values():
        episode_start, previous_end = None, None
        for row in items:
            if previous_end is None or (row["start_utc"] - previous_end).total_seconds() >= EPISODE_GAP_S:
                episode_start = row["start_utc"]
            anchors[row["incident_id"]] = episode_start
            previous_end = max(previous_end, row["end_utc"]) if previous_end else row["end_utc"]
    return by_system, anchors


def _subtract(left, right, blocks):
    """Parts of [left, right) not covered by any block interval."""
    parts = [(left, right)]
    for block_left, block_right in sorted(blocks):
        next_parts = []
        for a, b in parts:
            if block_right <= a or block_left >= b:
                next_parts.append((a, b))
                continue
            if block_left > a:
                next_parts.append((a, block_left))
            if block_right < b:
                next_parts.append((block_right, b))
        parts = next_parts
    return parts


def _count_parts(times, parts):
    return sum(_count(times, a, b) for a, b in parts)


def _ratio_label(count, rate, effective_days):
    if effective_days <= 0:
        return "Excluded (overlaps a previous warning)"
    if count > 0 and not rate:
        return "New behaviour"
    if not rate:
        return "No events in window or baseline"
    return f"{count / effective_days / rate:,.1f} times baseline"


@register(id="precursors", question="Did failure activity rise before a warning compared with the driver's quiet-day baseline?",
          when_to_use="Use to explore possible precursors over 1, 7 and 30 days without treating them as validated predictors.",
          how_to_read="Each row compares five event types on the driver and the rest of its system. Look-back time that overlaps an earlier warning of the same system, or the 24 hours after it, is removed; warnings of one system less than 24 hours apart count as one episode that starts at the first warning. The baseline uses operational days at least 30 days from that system's warnings; fewer than 14 days triggers a flagged fallback. A positive count with zero baseline is new behaviour, not an infinite ratio.",
          outputs="A-T4: one row per warning and lookback window, with the episode anchor, effective window length, shortened and excluded flags, separate event counts, daily baseline rates, rate ratios, baseline sample size and flags.")
def precursors(filters: Filters):
    warnings = _warnings(filters)
    times, daily, systems = _activity() if warnings else ({}, {}, {})
    output = []
    calendar = _calendar()
    system_days = _all_warning_days()
    by_system, anchors = _system_warning_intervals()
    for warning in warnings:
        code, driver = warning["driver_system_code"], warning["driver_object_key"]
        days = system_days.get(code, set())
        quiet = [day for day in calendar if all(abs((day - warning_day).days) > 30 for warning_day in days)]
        fallback = len(quiet) < 14
        baseline_days = [day for day in calendar if day not in days] if fallback else quiet
        baseline_n = len(baseline_days)
        anchor = anchors.get(warning["incident_id"], warning["start_utc"])
        right = anchor.timestamp()
        blocks = [(item["start_utc"].timestamp(), item["end_utc"].timestamp() + EXCLUSION_AFTER_S)
                  for item in by_system.get(code, []) if item["start_utc"] < anchor]
        for window_days in (1, 7, 30):
            left = right - window_days * 86400
            parts = _subtract(left, right, blocks)
            effective_days = sum(b - a for a, b in parts) / 86400
            row = {"incident_id": warning["incident_id"], "start_local": warning["start_local"],
                   "driver_display_name": warning["driver_display_name"], "driver_system": warning["driver_system"],
                   "driver_system_code": code, "window_days": window_days,
                   "episode_start_local": anchor.astimezone(LOCAL), "episode_follower": anchor != warning["start_utc"],
                   "window_effective_days": effective_days,
                   "shortened": 0 < effective_days < window_days - 1e-9, "excluded": effective_days <= 0,
                   "baseline_days": baseline_n, "baseline_fallback": fallback,
                   "incomplete_lookback": left < _observation_start()}
            total_count, total_rate = 0, 0.0
            for kind in EVENT_TYPES:
                count = _count_parts(times.get((driver, kind), []), parts)
                system_count = _count_parts(systems.get((code, kind), []), parts)
                baseline_count = sum(daily.get((driver, kind), {}).get(day, 0) for day in baseline_days)
                rate = baseline_count / baseline_n if baseline_n else None
                ratio = count / effective_days / rate if rate and effective_days > 0 else None
                row[f"driver_{kind}"] = count
                row[f"other_{kind}"] = system_count - count
                row[f"baseline_{kind}_per_day"] = rate
                row[f"ratio_{kind}"] = ratio
                row[f"new_{kind}"] = bool(count > 0 and rate == 0)
                if kind in SUMMARY_TYPES:
                    total_count += count
                    total_rate += rate or 0
            row["window_label"] = (f"{window_days} day{'s' if window_days > 1 else ''}"
                                   + (" (excluded)" if row["excluded"] else f" (shortened to {effective_days:.1f} days)" if row["shortened"] else ""))
            row["driver_events"] = total_count
            row["baseline_events_per_day"] = total_rate
            row["ratio_label"] = _ratio_label(total_count, total_rate, effective_days)
            output.append(row)
    new_count = sum(any(row[f"new_{kind}"] for kind in EVENT_TYPES) for row in output)
    fallback_count = sum(row["baseline_fallback"] for row in output)
    shortened = sum(row["shortened"] for row in output)
    excluded = sum(row["excluded"] for row in output)
    return _result("precursors", f"{new_count} warning windows show activity absent from the baseline" if warnings else EMPTY,
                   filters, output, n=len(warnings), tables=TABLES + ["fact_event", "fact_episode", "dim_calendar"],
                   headline=[dict(id="precursor_windows", label="Warning and lookback windows", value=len(output), unit="windows"),
                             dict(id="precursor_new_behaviour", label="Windows with new behaviour", value=new_count, unit="windows"),
                             dict(id="precursor_fallback", label="Windows using the fallback baseline", value=fallback_count, unit="windows"),
                             dict(id="precursor_shortened", label="Windows shortened by an earlier warning", value=shortened, unit="windows"),
                             dict(id="precursor_excluded", label="Windows fully inside an earlier warning period", value=excluded, unit="windows"),
                             dict(id="precursor_episode_followers", label="Warnings that join an earlier episode", value=sum(row["episode_follower"] for row in output if row["window_days"] == 1), unit="warnings")],
                   caveats=["Exploratory retrospective comparison; no predictive claim is established.",
                            "Look-back time inside an earlier warning of the same system, or within 24 hours after it ends, is removed. Ratios use the remaining (effective) days.",
                            "Warnings of the same system less than 24 hours apart (end to next start) form one episode; their windows start from the first warning.",
                            "Train-family flickers are excluded by train-related object class, including train standstill detection, rather than by message-family text.",
                            "Baseline activity is measured on the primary driver object only. Counts on other system objects are reported separately.",
                            "Quiet-day baselines exclude every local day when any operational warning of the system was active, including short warnings, plus a 30-day margin. Fallback excludes active warning days without the margin.",
                            "The lookback uses elapsed 24-hour days; midnight watch calculations use Amsterdam calendar days."])


def _midnight(day):
    return datetime.combine(day, datetime.min.time(), tzinfo=LOCAL)


def _watch_episodes(event_times, days, threshold):
    """Extend a watch at every qualifying midnight; touching intervals merge."""
    intervals = []
    for day in days:
        midnight = _midnight(day)
        left = _midnight(day - timedelta(days=7)).timestamp()
        if _count(event_times, left, midnight.timestamp()) >= threshold:
            right = _midnight(day + timedelta(days=7))
            if intervals and midnight <= intervals[-1][1]:
                intervals[-1] = (intervals[-1][0], max(intervals[-1][1], right))
            else:
                intervals.append((midnight, right))
    return intervals


@register(id="watch_backtest", question="How would an indicative seven-day failure-activity watch have performed?",
          when_to_use="Use to compare thresholds 1, 2 and 3 across warning systems and all systems with broad failures. Do not select a final threshold from this backtest alone.",
          how_to_read="Every local midnight counts broad failure starts in the previous seven calendar days. A qualifying midnight opens or extends a seven-day watch. Touching intervals form one episode. Lead time is measured from that episode's start. False alarms require no warning during the watch or seven days after it and complete follow-up.",
          outputs="Per-threshold, per-system rows and scope totals: watch episodes, hits, misses, false alarms, incomplete follow-up, median lead hours, watch days, and system-day burden share.")
def watch_backtest(filters: Filters):
    first_day = max(filters.date_from, date(2026, 6, 8))
    last_day = min(filters.date_to, date(2026, 10, 27))
    if first_day > last_day:
        return _result("watch_backtest", "No operational days in the selected period.", filters, [], n=0)
    operational_filters = Filters(date_from=first_day,
                                  date_to=last_day,
                                  location=filters.location, min_duration_s=filters.min_duration_s)
    selected = _warnings(operational_filters)
    _, _, times = _activity()
    warning_systems = {row["driver_system_code"] for row in selected if row["driver_system_code"] != "Unattributed"}
    all_systems = {code for code, kind in times if kind == "broad_failures" and
                   _count(times[(code, kind)], _midnight(first_day).timestamp(),
                          _midnight(last_day + timedelta(days=1)).timestamp()) > 0}
    # Broad-failure counts include all logged primary starts in the trailing window.
    # Availability indicator objects have no broad failure flags in the foundation.
    days = []
    cursor = operational_filters.date_from
    while cursor <= operational_filters.date_to:
        days.append(cursor)
        cursor += timedelta(days=1)
    if not days:
        return _result("watch_backtest", EMPTY, filters, [], n=0)
    start, finish = _midnight(days[0]), _midnight(days[-1] + timedelta(days=1))
    observed_finish = _midnight(date(2026, 10, 28))
    label_map = {row["system_code"]: SYSTEM_LABELS.get(row["system_code"], row["label"]) for row in query("""SELECT d.system_code, coalesce(l.label_en,d.name_en,d.system_code) AS label
                    FROM dim_system d LEFT JOIN dim_label l ON l.label_type='system_code' AND l.raw_value=d.system_code""")}
    all_warnings = _warnings(Filters(date_from=days[0], date_to=date(2026, 10, 27),
                                     include_commissioning=False,
                                     min_duration_s=filters.min_duration_s, location=filters.location))
    future_by_system = defaultdict(list)
    selected_by_system = defaultdict(list)
    for warning in all_warnings:
        future_by_system[warning["driver_system_code"]].append(warning["start_utc"])
    for warning in selected:
        selected_by_system[warning["driver_system_code"]].append(warning["start_utc"])
    output = []
    for scope, codes in (("Warning systems", warning_systems), ("All broad-failure systems", all_systems)):
        for threshold in (1, 2, 3):
            totals = Counter()
            total_leads = []
            for code in sorted(codes):
                episodes = _watch_episodes(times.get((code, "broad_failures"), []), days, threshold)
                leads = []
                for instant in selected_by_system[code]:
                    episode = next(((left, right) for left, right in episodes if left <= instant < right), None)
                    if episode:
                        leads.append((instant - episode[0]).total_seconds() / 3600)
                false_alarms, incomplete = 0, 0
                for left, right in episodes:
                    followup = _midnight(right.astimezone(LOCAL).date() + timedelta(days=7))
                    has_warning = any(left <= instant < followup for instant in future_by_system[code])
                    if not has_warning:
                        if followup > observed_finish:
                            incomplete += 1
                        else:
                            false_alarms += 1
                # Burden uses calendar-day fractions, so daylight-saving days do not distort it.
                watch_days = sum((min(right, finish).astimezone(LOCAL).replace(tzinfo=None) -
                                  max(left, start).astimezone(LOCAL).replace(tzinfo=None)).total_seconds() / 86400
                                 for left, right in episodes if right > start and left < finish)
                n_warnings = len(selected_by_system[code])
                row = {"scope": scope, "k": threshold, "row_type": "system", "driver_system_code": code,
                       "driver_system": label_map.get(code, "Unlabelled system"), "systems": 1,
                       "watches": len(episodes), "hits": len(leads), "misses": n_warnings - len(leads),
                       "false_alarms": false_alarms, "incomplete_followup": incomplete,
                       "median_lead_h": median(leads) if leads else None, "watch_days": watch_days,
                       "operational_system_days": len(days), "watch_share_pct": watch_days / len(days) * 100,
                       "n": n_warnings}
                output.append(row)
                for key in ("watches", "hits", "misses", "false_alarms", "incomplete_followup", "watch_days", "operational_system_days", "n"):
                    totals[key] += row[key]
                total_leads.extend(leads)
            output.append({"scope": scope, "k": threshold, "row_type": "total", "driver_system_code": "all",
                           "driver_system": "All systems in scope", "systems": len(codes), **dict(totals),
                           "watches": totals["watches"], "hits": totals["hits"], "misses": totals["misses"],
                           "false_alarms": totals["false_alarms"], "incomplete_followup": totals["incomplete_followup"],
                           "watch_days": totals["watch_days"], "operational_system_days": totals["operational_system_days"],
                           "n": totals["n"], "median_lead_h": median(total_leads) if total_leads else None,
                           "watch_share_pct": totals["watch_days"] / totals["operational_system_days"] * 100 if totals["operational_system_days"] else 0})
    totals_only = [row for row in output if row["row_type"] == "total"]
    title = "Indicative watches trade missed warnings against time under watch"
    return _result("watch_backtest", title, filters, output, n=len(selected),
                   tables=TABLES + ["fact_event", "dim_calendar"], hint={"totals": totals_only},
                   headline=[dict(id="watch_thresholds", label="Thresholds compared", value=3, unit="thresholds"),
                             dict(id="watch_scopes", label="System scopes compared", value=2, unit="scopes"),
                             *[dict(id=f"watch_{row['scope']}_{row['k']}_{key}".replace(" ", "_"),
                                    label=f"{row['scope']}, threshold {row['k']}: {key.replace('_', ' ')}", value=row[key],
                                    unit="percent" if key == "watch_share_pct" else "hours" if key == "median_lead_h" else "days" if key == "watch_days" else "count")
                               for row in totals_only for key in ("watches", "hits", "misses", "false_alarms", "incomplete_followup", "median_lead_h", "watch_days", "watch_share_pct")]],
                   caveats=["Indicative retrospective backtest; thresholds 1, 2 and 3 are compared without choosing one.",
                            "Watch episode starts are left-truncated at the selected period's first midnight; prior failure history is retained for the count.",
                            "The backtest uses operational days only, bounded by 8 June and 27 October, even when commissioning warnings are included elsewhere.",
                            "Incomplete follow-up is reported separately and is not counted as a confirmed false alarm.",
                            "Watch burden is the fraction of selected system-calendar-days under watch. It is not a causal effect."])


@register(id="merge_sensitivity", question="How much does warning count depend on the incident merge tolerance?",
          when_to_use="Use to compare gaps of 0, 10, 60 and 300 seconds before interpreting warning counts.",
          how_to_read="The table compares the complete commissioning-plus-operational period and the operational period, using warnings lasting at least 60 seconds. These fixed reference scopes do not follow the page filters.",
          outputs="A-T6 counts per merge gap for the full period and operational period, with fixed scope metadata.")
def merge_sensitivity(filters: Filters):
    rows = query("""SELECT gap_seconds,
            count(*) FILTER (WHERE \"window\" IN ('commissioning','operational')) AS full_period,
            count(*) FILTER (WHERE \"window\"='operational') AS operational
        FROM fact_incident WHERE duration_h * 3600 >= 60
        GROUP BY gap_seconds ORDER BY gap_seconds""")
    return _result("merge_sensitivity", "Warning counts are compared across four merge tolerances", filters, rows,
                   n=sum(row["operational"] for row in rows), tables=["fact_incident"],
                   hint={"scope": "1 June to 27 October 2026; all locations; at least 60 seconds; four merge tolerances"},
                   caveats=["The 10-second variant is the predefined default, not an optimised choice."])


@register(id="home_info", question="What data and railway terms are available in this explorer?",
          when_to_use="Use for the Home page, glossary and coverage notes.",
          how_to_read="Glossary labels are proposed plain-English translations from the foundation. Known coverage gaps are retained, not imputed.",
          outputs="Label glossary rows plus source period and measurement coverage notes.")
def home_info(filters: Filters):
    rows = query("""SELECT label_type, raw_value, label_en, explanation_en, source FROM dim_label
            WHERE label_type IN ('system_code','object_class','family_group')
            ORDER BY label_type,label_en""")
    for row in rows:
        raw = row.pop("raw_value")
        if row["label_type"] == "system_code":
            row["label_en"] = SYSTEM_LABELS.get(raw, row["label_en"])
    rows.extend([{"label_type": "warning_level", "label_en": "Repair warning (IW)", "explanation_en": "Safety equipment needs repair within 36 hours.", "source": "Given"},
                 {"label_type": "warning_level", "label_en": "Expired repair period", "explanation_en": "The 36-hour repair period has passed without repair.", "source": "Given"},
                 {"label_type": "warning_level", "label_en": "Closure warning (OAW)", "explanation_en": "The control system indicates the tube must be closed to trains; the log alone does not prove a physical closure.", "source": "Given"}])
    return _result("home_info", "Explore equipment warnings in the Best railway tunnel", filters, rows,
                   tables=["dim_label", "dim_calendar"],
                   hint={"period": "8 June to 27 October 2026", "sources": ["Control-system logbook", "Test history", "Minute sensor measurements"],
                         "known_gaps": ["October contains only electrical signals.", "Eight measurement minutes are missing per day from June to August."],
                         "filter_help": "Warnings are included by their local start date. Their complete duration counts. Include commissioning to add 1 to 7 June."})
