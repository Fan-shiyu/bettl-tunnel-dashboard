"""Topic C: failure landscape. Which systems and components fail most, do the failures matter,
which components are repeat offenders, and where should maintenance look first.

A failure is a chained failure episode: an alarm or fault that starts on a component (strict: alarm
priorities 1 to 4; broad: also fault and not-available starts), with flickers removed and repeats of the
same alarm within the data-driven chaining gap counted once. Mass events are excluded by default.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
import math
from statistics import median
from typing import Literal

import numpy as np

from ..config.rule_groups import RULE_GROUPS
from ..cache import disk_cached
from ..db import query
from ..filters import Filters
from ..format import fmt_duration, fmt_number
from ..labels import SYSTEM_LABELS, display_name
from ..registry import register
from ..stats import (benjamini_hochberg, chi2_uniform, kde_valley, percentile_rank, poisson_sf, poisson_trend,
                     rate_ratio_test, spearman)
from . import shared_events as se
from . import topic_b as b

DAY = 86400.0
Definition = Literal["strict", "broad"]
MinFailure = Literal["auto", "0", "60", "300"]
Impact = Literal["unavailable", "warning"]
Level = Literal["system", "component"]
MIN_FAILURE_LABELS = {"auto": "Proposal (data-driven)", "0": "No minimum", "60": "60 seconds", "300": "5 minutes"}
FLICKER_FALLBACK_S = 60
CHAIN_FALLBACK_S = 300
READABLE_FLICKER = (2, 5, 10, 20, 30, 60, 120, 300)
READABLE_CHAIN = (60, 120, 300, 600, 900, 1800, 3600)
TOP_SYSTEMS = 8
TABLES = ["fact_event", "fact_episode", "dim_object", "dim_label", "dim_rule", "fact_incident"]
# CP-5: systems that are not equipment. BI is the availability indicator (the Topic A warnings); OA are the operator alarm
# timers ("Timers used to verify and escalate alarms that the operator must handle", dim_label system_code OA).
NON_EQUIPMENT_SYSTEMS = ("BI", "OA")
NON_EQUIPMENT_CLASSES = ("availability_indicator", "operator_alarm")
SOURCE = "Source: BETTL control-system logbook (cleaned)"
EMPTY = "No failures qualify in this selection. Try a wider date range, more systems or the broad definition."
RECENT_DAYS = 28
TREND_MONTHS = (7, 8, 9, 10)
FORWARD_FROM, FORWARD_TO = date(2026, 7, 6), date(2026, 10, 13)


# ---------------------------------------------------------------- raw failures and cut-offs

@lru_cache(maxsize=2)
@disk_cached
def _raw(definition="strict"):
    flag = "failure_strict" if definition == "strict" else "failure_broad"
    return query(f"""SELECT e.event_id, e.object_key, epoch(e.ts_utc) AS ts, e.melding, e."window",
            ep.episode_id, epoch(ep.end_utc) AS ep_end, ep.end_status
        FROM fact_event e
        LEFT JOIN fact_episode ep ON ep.start_event_id = e.event_id AND ep.is_primary_for_analysis
        WHERE e.stream = 'logbook' AND e.is_primary_for_analysis AND e.{flag}
          AND NOT coalesce(e.is_test_message, false) AND NOT coalesce(e.is_train_routine, false)
        ORDER BY e.object_key, e.melding, e.ts_utc, e.event_id""")


def _episodes(definition):
    """Raw failure episodes: start, end (None for an open episode), duration (None when unknown)."""
    out = []
    for row in _raw(definition):
        if row["episode_id"] is None:
            end, duration = row["ts"], 0.0      # an alarm event without an episode counts as zero-length
        elif row["ep_end"] is None:
            end, duration = None, None          # open episode: duration unknown, never a flicker
        else:
            end, duration = row["ep_end"], row["ep_end"] - row["ts"]
        out.append({"object_key": row["object_key"], "alarm": row["melding"], "start": row["ts"], "end": end,
                    "duration": duration, "has_episode": row["episode_id"] is not None, "window": row["window"]})
    return out


@lru_cache(maxsize=2)
def _cutoffs(definition="strict"):
    episodes = _episodes(definition)
    durations = [e["duration"] for e in episodes if e["has_episode"] and e["duration"] is not None and e["window"] == "operational" and e["duration"] > 0]
    flicker = kde_valley(durations, split_s=10, fallback_s=FLICKER_FALLBACK_S, readable=READABLE_FLICKER)
    flicker_s = flicker["proposal_s"]
    kept = [e for e in episodes if not (e["has_episode"] and e["duration"] is not None and e["duration"] < flicker_s)]
    gaps = []
    previous = {}
    for e in kept:
        key = (e["object_key"], e["alarm"])
        if key in previous and e["window"] == "operational":
            last_end = previous[key]
            if last_end is not None:
                gap = e["start"] - last_end
                if gap >= 0:
                    gaps.append(gap)
        previous[key] = e["end"] if e["end"] is not None else e["start"]
    chain = kde_valley(gaps, split_s=60, fallback_s=CHAIN_FALLBACK_S, readable=READABLE_CHAIN)
    for result, name, fallback in ((flicker, "flicker cut-off", FLICKER_FALLBACK_S), (chain, "failure chaining gap", CHAIN_FALLBACK_S)):
        if result.get("clear"):
            result["basis"] = (f"First valley of the density at {fmt_duration(result['valley_s'])} (valley {result['valley_ratio'] * 100:.0f}% of the lower peak), "
                               f"rounded to {fmt_duration(result['proposal_s'])}; n = {result['n']:,}.")
        else:
            valley = result.get("valley_s")
            result["basis"] = ((f"No clear valley (at {fmt_duration(valley)}, {result.get('valley_ratio', 0) * 100:.0f}% of the lower peak; clear means below 50%); "
                                if valley else "No valley found; ") + f"the fallback {name} of {fmt_duration(fallback)} is used; n = {result['n']:,}.")
    return {"flicker": flicker, "chain": chain}


def _min_failure_s(definition, min_failure):
    return _cutoffs(definition)["flicker"]["proposal_s"] if min_failure == "auto" else int(min_failure)


@lru_cache(maxsize=1)
def _objects():
    rows = query("""SELECT o.object_key, o.display_name_en, o.system_code, o.object_class, o.tube, o.building_part,
            epoch(o.first_seen_utc) AS first_seen, epoch(o.last_seen_utc) AS last_seen,
            coalesce(ls.label_en, o.system_code) AS system_source, coalesce(lc.label_en, replace(o.object_class, '_', ' ')) AS class_label
        FROM dim_object o
        LEFT JOIN dim_label ls ON ls.label_type = 'system_code' AND ls.raw_value = o.system_code
        LEFT JOIN dim_label lc ON lc.label_type = 'object_class' AND lc.raw_value = o.object_class""")
    names = defaultdict(set)
    for row in rows:
        names[display_name(row["display_name_en"])].add(row["object_key"])
    unique = {}
    for name, keys in names.items():
        for index, key in enumerate(sorted(keys), 1):
            unique[key] = name if len(keys) == 1 else f"{name}, unit {index}"
    out = {}
    for row in rows:
        out[row["object_key"]] = {**row, "component": unique[row["object_key"]],
                                  "system": SYSTEM_LABELS.get(row["system_code"]) or row["system_source"] or "Unlabelled system",
                                  "class_label": str(row["class_label"]).capitalize(),
                                  "location_code": b.LOCATION_OF_TUBE.get(row["tube"], "other")}
    return out


@lru_cache(maxsize=8)
@disk_cached
def _failures(definition="strict", min_failure="auto"):
    """Chained failure episodes (all periods), with the mass-event flag."""
    minimum = _min_failure_s(definition, min_failure)
    gap = _cutoffs(definition)["chain"]["proposal_s"]
    objects = _objects()
    out = []
    current = {}
    for e in _episodes(definition):
        if e["has_episode"] and e["duration"] is not None and e["duration"] < minimum:
            continue
        key = (e["object_key"], e["alarm"])
        chain = current.get(key)
        end = e["end"] if e["end"] is not None else math.inf
        if chain and e["start"] - (chain["end"] if chain["end"] != math.inf else e["start"]) <= gap and chain["end"] != math.inf:
            chain["end"] = max(chain["end"], end)
            chain["episodes"] += 1
            continue
        if chain:
            out.append(chain)
        current[key] = {"object_key": e["object_key"], "alarm": e["alarm"], "start": e["start"], "end": end, "episodes": 1}
    out.extend(current.values())
    rows = []
    for chain in out:
        obj = objects.get(chain["object_key"])
        if obj is None:
            continue
        end = None if chain["end"] == math.inf else chain["end"]
        rows.append({"object_key": chain["object_key"], "alarm": chain["alarm"], "start": chain["start"],
                     "end": end, "episodes": chain["episodes"],
                     # CP-2: mass-related only when the failure also ended within the recovery period after the window.
                     "in_mass_event": se.mass_related(chain["start"], end, end is None),
                     "in_mass_window": se.in_mass_event(chain["start"]),
                     # CP-6: failures that are part of a scheduled switch-off are not failures.
                     "scheduled": se.failure_in_scheduled(chain["object_key"], chain["start"]),
                     "in_maintenance": se.maintenance_related(chain["start"], end, obj["location_code"], end is None),
                     "night_window": se.in_night_window(chain["start"]),
                     "non_equipment": obj["object_class"] in NON_EQUIPMENT_CLASSES or obj["system_code"] in NON_EQUIPMENT_SYSTEMS,
                     "component": obj["component"],
                     "system_code": obj["system_code"], "system": obj["system"], "object_class": obj["object_class"],
                     "class_label": obj["class_label"], "location_code": obj["location_code"]})
    rows.sort(key=lambda r: (r["start"], r["object_key"]))
    return rows


def _keep(row, filters, systems, include_non_equipment=True):
    if filters.location != "all" and row["location_code"] != filters.location:
        return False
    if not include_non_equipment and (row["object_class"] in NON_EQUIPMENT_CLASSES or row["system_code"] in NON_EQUIPMENT_SYSTEMS):
        return False
    return not systems or row["system_code"] in systems


def _counted(r, include_mass, include_non_equipment, include_maintenance):
    """A failure counts unless it is mass-related, scheduled, non-equipment or in maintenance mode (each with its toggle)."""
    return ((include_mass or not r["in_mass_event"]) and not r["scheduled"] and (include_non_equipment or not r["non_equipment"])
            and (include_maintenance or not r["in_maintenance"]))


@lru_cache(maxsize=128)
def _select(filters, definition, include_mass, min_failure, systems, include_non_equipment=False, include_maintenance=False):
    start, end = b._period(filters)
    return [r for r in _failures(definition, min_failure) if start <= r["start"] < end
            and _counted(r, include_mass, include_non_equipment, include_maintenance) and _keep(r, filters, systems)]


@lru_cache(maxsize=64)
def _exposure(filters, systems, include_non_equipment=False):
    """Days each component was observable in the selection (first to last seen, clipped)."""
    start, end = b._period(filters)
    out = {}
    for key, obj in _objects().items():
        if obj["first_seen"] is None or obj["last_seen"] is None or not _keep(obj, filters, systems, include_non_equipment):
            continue
        days = (min(obj["last_seen"], end) - max(obj["first_seen"], start)) / DAY
        if days > 0:
            out[key] = days
    return out


# ---------------------------------------------------------------- impact, rule relevance, relapses

@lru_cache(maxsize=32)
def _impact(filters, include_mass, include_maintenance=False):
    unavailable = defaultdict(float)
    for row in b._filtered(filters, None, "all", "0", False, True, include_mass, include_maintenance):
        unavailable[row["object_key"]] += row["clipped_s"] / DAY
    from .topic_a import _warnings
    warning = defaultdict(float)
    for row in _warnings(filters):
        if row["driver_object_key"]:
            warning[row["driver_object_key"]] += row["duration_h"]
    return dict(unavailable), dict(warning), {}


@lru_cache(maxsize=16)
def _near_miss_hours(filters, include_mass):
    """Hours each rule-group member was unavailable while its group was at headroom 1 or less."""
    near = defaultdict(float)
    start, end = b._period(filters)
    for group_id in b.HEADROOM_GROUPS:
        if group_id not in b._active_groups("all"):
            continue
        close = [(l, r) for l, r, _, h, _ in b._hr(group_id, "all", False, start, end, include_mass) if h <= 1]
        if not close:
            continue
        for member in b._members(group_id):
            for left, right in b._member_intervals(group_id, False, include_mass).get(member["object_key"], []):
                near[member["object_key"]] += sum(b._overlap(left, right, a, c) for a, c in close) / 3600
    return dict(near)


@lru_cache(maxsize=1)
def _rule_relevance():
    group_rules = {rule for group in RULE_GROUPS for rule in group.rule_ids}
    singles = {row["object_key"].rstrip("*") for row in query("SELECT rule_id, object_key FROM dim_rule") if row["rule_id"] not in group_rules}
    members = {m["object_key"] for group in RULE_GROUPS for m in b._members(group.id)}
    return singles, members


def _relevance(key):
    singles, members = _rule_relevance()
    return 1.0 if key in singles else 0.5 if key in members else 0.0


def _relapse_counts(filters, include_mass, include_maintenance=False):
    start, end = b._period(filters)
    counts = Counter()
    for row in se.relapse_rows(False, "auto"):
        if start <= row["restart"] < end and (include_mass or not row["in_mass_event"]) and (include_maintenance or not row["in_maintenance"]):
            counts[row["object_key"]] += 1
    return counts


# ---------------------------------------------------------------- result helper

def _scope(filters, definition, include_mass, min_failure, systems=None, extra=None, include_non_equipment=False, include_maintenance=False):
    location = {"all": "All locations", "T.00": "Station platform", "T.10": "Tube 1", "T.20": "Tube 2",
                "T.81": "North pump cellar", "T.95": "South pump cellar"}[filters.location]
    minimum = _min_failure_s(definition, min_failure)
    parts = [f"{filters.date_from:%d %b} to {filters.date_to:%d %b %Y}", location,
             f"{'Strict' if definition == 'strict' else 'Broad'} failures", "Mass events included" if include_mass else "Mass events excluded",
             f"Flickers under {fmt_duration(minimum)} removed" + (" (proposal)" if min_failure == "auto" else "") if minimum else "No flicker removal"]
    if systems:
        parts.append(f"{len(systems)} system{'s' if len(systems) > 1 else ''}")
    if extra:
        parts.append(extra)
    parts.append("Non-equipment included" if include_non_equipment else "Equipment only")
    parts.append("Maintenance mode included" if include_maintenance else "Maintenance mode excluded")
    parts.append("Commissioning included" if filters.include_commissioning else "Operational period")
    parts.append("Local time")
    return " | ".join(parts)


LABELS = {"system": "System", "components": "Components", "failures": "Failures", "rate_30d": "Failures per component per 30 days",
          "share_pct": "Share of failures", "unavailable_days": "Unavailable days", "warning_hours": "Warning hours", "trend": "Trend",
          "component": "Component", "class_label": "Component type", "observed": "Observed failures", "expected": "Expected failures",
          "ratio": "Observed / expected", "p": "p-value", "q": "q-value (false discovery rate)", "flag": "Repeat offender",
          "relapses": "Relapses", "last_failure_local": "Last failure", "priority_rank": "Priority rank", "recent": "Failures in the last 28 days",
          "baseline_rate_28d": "Earlier rate per 28 days", "rate_ratio": "Rate ratio", "outage_end_local": "Outage end", "restart_local": "Restart",
          "gap_s": "Gap", "in_mass_event": "In a system-wide event", "messages": "Messages", "strict_events": "Strict failure events",
          "episodes": "Failure episodes", "chained": "Chained episodes without flickers", "rank": "Rank", "score": "Priority score",
          "part_rate": "Failure rate part", "part_impact": "Unavailable days part", "part_margin": "Safety margin part", "part_rule": "Rule relevance part",
          "fault_reporting_suppressed": "Fault reporting suppressed (counter 99)", "common_cause_group": "Common-cause group",
          "independent": "Independent repeat offender", "rank_range": "Rank range across alternatives",
          "near_miss_hours": "Near-miss hours", "start_local": "Start", "end_local": "End", "label": "Label", "systems_n": "Systems", "week_start": "Week starting", "fallback": "Uses the system rate"}
FORMATS = {"p": "pvalue", "q": "pvalue", "ratio": "number", "rate_ratio": "number", "rate_30d": "number", "expected": "number",
           "score": "number", "part_rate": "number", "part_impact": "number", "part_margin": "number", "part_rule": "number", "near_miss_hours": "number", "baseline_rate_28d": "number",
           "unavailable_days": "number", "warning_hours": "number", "week_start": "timestamp"}


def _result(id, title, filters, data, *, scope, headline=None, n=None, caveats=None, hint=None, tables=None):
    from ..format import infer_format
    from ..result import AnalysisResult, Column, Metric, json_safe
    records = json_safe(data or [])
    names = list(records[0]) if records else []
    columns = [Column(name=name, label_en=LABELS.get(name, name.replace("_", " ").capitalize()),
                      unit="percent" if name.endswith("_pct") else "seconds" if name.endswith("_s") else None,
                      format=FORMATS.get(name) or infer_format(name)) for name in names]
    return AnalysisResult(id=id, title=title, data=records, columns=columns, headline=[Metric(**item) for item in (headline or [])],
                          n=len(records) if n is None else n, caveats=caveats or [],
                          provenance={"tables": tables or TABLES, "labels": "Foundation dictionary labels; round 1 display names for warning-driver systems."},
                          chart_hint={"scope_caption": scope, "empty_message": EMPTY,
                                      "source_note": f"{SOURCE}, {filters.date_from:%d %B} to {filters.date_to:%d %B %Y}", **json_safe(hint or {})})


def _args(systems):
    return tuple(sorted(systems)) if systems else None


def _local(epoch):
    return datetime.fromtimestamp(epoch, b.LOCAL)


COMMON = dict(definition="strict", include_mass=False, min_failure="auto")


# ---------------------------------------------------------------- system summary, trends

def _system_rows(filters, definition, include_mass, min_failure, systems, include_non_equipment=False, include_maintenance=False):
    rows = _select(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    exposure = _exposure(filters, _args(systems), include_non_equipment)
    unavailable, warning, _ = _impact(filters, include_mass, include_maintenance)
    objects = _objects()
    per_system = defaultdict(lambda: {"failures": 0, "components": set(), "exposure": 0.0})
    for key, days in exposure.items():
        code = objects[key]["system_code"]
        per_system[code]["components"].add(key)
        per_system[code]["exposure"] += days
    for row in rows:
        per_system[row["system_code"]]["failures"] += 1
    return rows, per_system, unavailable, warning


@lru_cache(maxsize=32)
def _trends(filters, definition, include_mass, min_failure, systems, include_non_equipment=False, include_maintenance=False):
    """Poisson regression of monthly failures (July to October) per system, offset log exposure days (C-S3)."""
    rows = _select(filters, definition, include_mass, min_failure, systems, include_non_equipment, include_maintenance)
    start, end = b._period(filters)
    months = []
    for month in TREND_MONTHS:
        left = max(b._midnight(date(2026, month, 1)), start)
        right = min(b._midnight(date(2026, month + 1, 1)) if month < 12 else end, end)
        if right > left:
            months.append((month, left, right))
    counts = defaultdict(lambda: Counter())
    names = {}
    for row in rows:
        month = _local(row["start"]).month
        if month in TREND_MONTHS:
            counts[row["system_code"]][month] += 1
            names[row["system_code"]] = row["system"]
    out = {}
    for code, counter in counts.items():
        if len(months) < 3 or sum(counter.values()) < 5:
            out[code] = {"system": names[code], "label": "not tested", "p": None, "slope": None, "ratio_per_month": None,
                         "monthly": [{"month": m, "failures": counter.get(m, 0), "days": (r - l) / DAY} for m, l, r in months]}
            continue
        y = [counter.get(m, 0) for m, _, _ in months]
        days = [(r - l) / DAY for _, l, r in months]
        slope, se_, p, ratio = poisson_trend(y, [m for m, _, _ in months], days)
        if slope is None:
            out[code] = {"system": names[code], "label": "not tested", "p": None, "slope": None, "ratio_per_month": None,
                         "monthly": [{"month": m, "failures": c, "days": d, "rate_30d": c / d * 30} for (m, _, _), c, d in zip(months, y, days)]}
            continue
        label = ("rising" if slope > 0 else "falling") if p < 0.05 else "stable"
        out[code] = {"system": names[code], "label": label, "p": p, "slope": slope, "ratio_per_month": ratio,
                     "monthly": [{"month": m, "failures": c, "days": d, "rate_30d": c / d * 30} for (m, _, _), c, d in zip(months, y, days)]}
    return out


@register(id="system_failure_summary", question="Which systems fail most, per component, and are their failures costly?",
          when_to_use="Use for the system summary table (C-T1).",
          how_to_read="Failures are chained failure episodes (repeats of the same alarm close together count once, flickers removed). The rate divides failures by the components' observable days, per 30 days, because systems differ in size. Unavailable days come from Topic B outage chains; warning hours from Topic A warnings this system triggered. The trend label comes from a Poisson regression of monthly counts (a regression for count data).",
          outputs="C-T1: one row per system plus a total row; system, components, failures, rate per component per 30 days, share, unavailable days, warning hours, trend label.")
def system_failure_summary(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                           systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    rows, per_system, unavailable, warning = _system_rows(filters, definition, include_mass, min_failure, systems, include_non_equipment, include_maintenance)
    trends = _trends(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    objects = _objects()
    total = len(rows)
    data = []
    for code, item in per_system.items():
        if item["failures"] == 0:
            continue
        keys = item["components"]
        data.append({"system_code": code, "system": objects[next(iter(keys))]["system"] if keys else code, "components": len(keys),
                     "failures": item["failures"], "rate_30d": item["failures"] / item["exposure"] * 30 if item["exposure"] else None,
                     "share_pct": item["failures"] / total * 100 if total else 0,
                     "unavailable_days": sum(unavailable.get(k, 0) for k in keys), "warning_hours": sum(warning.get(k, 0) for k in keys),
                     "trend": trends.get(code, {}).get("label", "not tested")})
    data.sort(key=lambda r: (-r["failures"], r["system"]))
    if data:
        all_exposure = sum(item["exposure"] for item in per_system.values())
        data.append({"system_code": "all", "system": "All systems", "components": sum(r["components"] for r in data), "failures": total,
                     "rate_30d": total / all_exposure * 30 if all_exposure else None, "share_pct": 100.0, "unavailable_days": sum(r["unavailable_days"] for r in data),
                     "warning_hours": sum(r["warning_hours"] for r in data), "trend": ""})
    top = data[0] if data else None
    title = f"{top['system']} has the most failures: {top['share_pct']:.1f}% of all" if top else EMPTY
    return _result("system_failure_summary", title, filters, data, n=total, scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance),
                   caveats=["Components counts include every observable component of the system in the selection, also those without a failure."])


@register(id="failure_kpis", question="How many failures were there, where are they concentrated, and how many components need attention?",
          when_to_use="Use for the headline numbers of the Failure landscape overview: failures, components affected, concentration, repeat offenders, rising trends and relapses.",
          how_to_read="A failure is one failure episode: an alarm or fault that starts on a component, with repeats close together counted once and flickers of a few seconds removed (strict means alarm priorities 1 to 4, broad also includes fault and not-available starts). Repeat offenders fail significantly more often than similar components; this uses a Poisson test (a test of whether a count is higher than chance explains) and a correction that keeps the share of false alarms among flagged components near 5%. Rising trends come from monthly Poisson regressions (a regression for counts). Relapses are outages that came back soon after they ended, so the repair did not hold.",
          outputs="Metrics C-K1 to C-K6 with the names of the three largest systems.")
def failure_kpis(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                 systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    rows = _select(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    by_system = Counter(r["system"] for r in rows)
    top3 = by_system.most_common(3)
    offenders = _offenders(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    trends = _trends(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    relapse = _relapse_counts(filters, include_mass, include_maintenance)
    keep = {r["object_key"] for r in rows} | set(_exposure(filters, _args(systems), include_non_equipment))
    values = {"failures": len(rows), "components": len({r["object_key"] for r in rows}),
              "top3_share_pct": sum(c for _, c in top3) / len(rows) * 100 if rows else 0, "top3": ", ".join(name for name, _ in top3),
              "repeat_offenders": sum(1 for r in offenders["rows"] if r["flag"]),
              "rising_systems": sum(1 for t in trends.values() if t["label"] == "rising"),
              "relapse_2plus": sum(1 for key, count in relapse.items() if count >= 2 and key in keep)}
    headline = [("C-K1", "Failures", "failures", "failures"), ("C-K2", "Components with a failure", "components", "components"),
                ("C-K3", f"Share of the top 3 systems ({values['top3'] or 'none'})", "top3_share_pct", "percent"),
                ("C-K4", "Repeat offenders", "repeat_offenders", "components"), ("C-K5", "Systems with a rising trend", "rising_systems", "systems"),
                ("C-K6", "Components with 2 or more relapses", "relapse_2plus", "components")]
    return _result("failure_kpis", f"{values['failures']:,} failures on {values['components']} components" if rows else EMPTY, filters, [values],
                   n=len(rows), scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance),
                   headline=[dict(id=i, label=label, value=values[key], unit=unit) for i, label, key, unit in headline],
                   hint={"top3": [name for name, _ in top3]})


@register(id="failure_weekly", question="How did the number of failures change week by week, per system?",
          when_to_use="Use for the weekly failure chart (C-C1).",
          how_to_read="Bars count failures per local week (weeks start on Monday), stacked by system: the 8 largest systems and Other. The go-live (8 June) and system-wide events are marked.",
          outputs="One row per week and system group with failures; the go-live date and mass-event windows in the hint.")
def failure_weekly(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                   systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    rows = _select(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    top = [name for name, _ in Counter(r["system"] for r in rows).most_common(TOP_SYSTEMS)]
    codes = {r["system"]: r["system_code"] for r in rows}
    cells = Counter()
    for row in rows:
        day = _local(row["start"]).date()
        week = day - timedelta(days=day.weekday())
        cells[(week, row["system"] if row["system"] in top else "Other")] += 1
    data = [{"week_start": week, "system": system, "system_code": codes.get(system, "Other"), "failures": count}
            for (week, system), count in sorted(cells.items())]
    weekly = Counter()
    for row in data:
        weekly[row["week_start"]] += row["failures"]
    if len(weekly) >= 4:
        first = sum(c for w, c in sorted(weekly.items())[:2]) / 2
        later = sum(c for w, c in sorted(weekly.items())[2:]) / max(1, len(weekly) - 2)
        title = ("Failures dropped sharply after the first weeks" if first > 1.5 * later else
                 "Failures rose over the period" if later > 1.5 * first else "Failures stayed at a similar level week by week")
    else:
        title = "Failures per week" if data else EMPTY
    start, end = b._period(filters)
    windows = [{"start_local": _local(w["start"]).isoformat(), "end_local": _local(w["end"]).isoformat(), "label": w["label"]}
               for w in se.mass_event_windows()["windows"] if w["end"] > start and w["start"] < end]
    return _result("failure_weekly", title, filters, data, n=len(rows), scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance),
                   hint={"go_live": "2026-06-08", "mass_events": windows, "systems_order": top + (["Other"] if any(r["system"] == "Other" for r in data) else [])})


@register(id="frequency_impact", question="Which systems or components are both frequent and costly when they fail?",
          when_to_use="Use for the frequency against impact scatter (C-C2).",
          how_to_read="Each point is a system (failures on the x axis) or a component (failure rate per 30 days). The y axis is impact: unavailable days (Topic B outage chains) or warning hours it triggered (Topic A). Dashed lines are the medians and split the plot into four quadrants. Points with zero impact sit on a separate strip at the bottom of the log axis.",
          outputs="One row per point: label, system, failures or rate, impact, component count; medians in the hint.")
def frequency_impact(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                     impact: Impact = "unavailable", level: Level = "system", systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    rows = _select(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    unavailable, warning, _ = _impact(filters, include_mass, include_maintenance)
    source = unavailable if impact == "unavailable" else warning
    exposure = _exposure(filters, _args(systems), include_non_equipment)
    objects = _objects()
    failures = Counter(r["object_key"] for r in rows)
    data = []
    if level == "system":
        groups = defaultdict(set)
        for key in set(failures) | {k for k in exposure if source.get(k, 0) > 0}:
            if key in objects:
                groups[objects[key]["system_code"]].add(key)
        for code, keys in groups.items():
            count = sum(failures.get(k, 0) for k in keys)
            if count == 0:
                continue
            data.append({"label": objects[next(iter(keys))]["system"], "system_code": code, "system": objects[next(iter(keys))]["system"],
                         "x": count, "y": sum(source.get(k, 0) for k in keys), "components": sum(1 for k in exposure if objects[k]["system_code"] == code)})
    else:
        for key, count in failures.items():
            days = exposure.get(key)
            if not days:
                continue
            obj = objects[key]
            data.append({"label": obj["component"], "system_code": obj["system_code"], "system": obj["system"],
                         "x": count / days * 30, "y": source.get(key, 0), "components": 1, "object_key": key})
    med_x = median([r["x"] for r in data]) if data else None
    med_y = median([r["y"] for r in data]) if data else None
    both = [r for r in data if med_x is not None and r["x"] > med_x and r["y"] > med_y]
    title = (f"Few {'systems' if level == 'system' else 'components'} are both frequent and costly: {len(both)} in the top-right quadrant" if data else EMPTY)
    return _result("frequency_impact", title, filters, data, n=len(data),
                   scope=_scope(filters, definition, include_mass, min_failure, systems, f"Impact: {'unavailable days' if impact == 'unavailable' else 'warning hours'}",
                                include_non_equipment, include_maintenance),
                   hint={"median_x": med_x, "median_y": med_y, "impact": impact, "level": level,
                         "x_title": "Failures (count)" if level == "system" else "Failure rate (failures per 30 days)",
                         "y_title": "Unavailable days (days)" if impact == "unavailable" else "Warning hours (hours)"})


# ---------------------------------------------------------------- repeat offenders (C-S2)

@lru_cache(maxsize=32)
def _offenders(filters, definition, include_mass, min_failure, systems, include_non_equipment=False, include_maintenance=False):
    rows = _select(filters, definition, include_mass, min_failure, systems, include_non_equipment, include_maintenance)
    exposure = _exposure(filters, systems, include_non_equipment)
    objects = _objects()
    failures = Counter(r["object_key"] for r in rows)
    by_class = defaultdict(list)
    by_system = defaultdict(list)
    for key in exposure:
        by_class[objects[key]["object_class"]].append(key)
        by_system[objects[key]["system_code"]].append(key)
    out = []
    for key, days in exposure.items():
        obj = objects[key]
        observed = failures.get(key, 0)
        peers = [k for k in by_class[obj["object_class"]] if k != key]
        fallback = len(by_class[obj["object_class"]]) < 3
        if fallback:
            peers = [k for k in by_system[obj["system_code"]] if k != key]
        peer_days = sum(exposure[k] for k in peers)
        if not peers or peer_days <= 0:
            out.append({"object_key": key, "observed": observed, "expected": None, "p": None, "testable": False, "fallback": fallback})
            continue
        rate = sum(failures.get(k, 0) for k in peers) / peer_days
        expected = days * rate
        p = poisson_sf(observed, expected) if expected > 0 else (0.0 if observed > 0 else 1.0)
        out.append({"object_key": key, "observed": observed, "expected": expected, "p": p, "testable": True, "fallback": fallback})
    tested = [r for r in out if r["testable"]]
    for r, q in zip(tested, benjamini_hochberg([r["p"] for r in tested])):
        r["q"] = q
        r["flag"] = q < 0.05 and r["observed"] >= 3
    for r in out:
        r.setdefault("q", None)
        r.setdefault("flag", False)
    return {"rows": out, "tested": len(tested), "not_testable": len(out) - len(tested)}


@register(id="repeat_offenders", question="Which components fail far more often than similar components?",
          when_to_use="Use for the repeat-offender table (C-T2) and chart (C-C3).",
          how_to_read="For each component, the expected number of failures is its observable days times the failure rate of other components of the same type (leaving the component itself out). A one-sided Poisson test (the probability of seeing this many failures by chance) gives a p-value; the Benjamini-Hochberg correction controls the share of false alarms when many components are tested (q-value). A repeat offender has q below 0.05 and at least 3 failures. Types with fewer than 3 components use the system rate (flagged).",
          outputs="C-T2 rows sorted by excess failures: component, system, type, observed, expected, ratio, p, q, flag; tested and not-testable counts in the headline.")
def repeat_offenders(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                     systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    result = _offenders(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    objects = _objects()
    groups = se.common_cause(definition)["member"]
    suppressed = se.suppressed_map()
    data = []
    for r in result["rows"]:
        if not r["testable"] or r["observed"] == 0:
            continue
        obj = objects[r["object_key"]]
        data.append({"component": obj["component"], "system": obj["system"], "class_label": obj["class_label"], "observed": r["observed"],
                     "expected": r["expected"], "ratio": r["observed"] / r["expected"] if r["expected"] else None, "p": r["p"], "q": r["q"],
                     "flag": r["flag"], "fallback": r["fallback"], "excess": r["observed"] - r["expected"],
                     "common_cause_group": groups.get(r["object_key"], ""), "fault_reporting_suppressed": r["object_key"] in suppressed,
                     "system_code": obj["system_code"], "object_key": r["object_key"]})
    data.sort(key=lambda r: (-r["excess"], r["object_key"]))
    flagged = [r for r in data if r["flag"]]
    # CP-8: flagged members of one common-cause group count once (the first in the excess order).
    seen = set()
    for r in data:
        group = r["common_cause_group"]
        r["independent"] = bool(r["flag"]) and (not group or group not in seen)
        if r["flag"] and group:
            seen.add(group)
    independent = sum(r["independent"] for r in data)
    title = f"These components fail far more than similar ones: {len(flagged)} repeat offenders" if flagged else ("No component fails significantly more than similar ones" if data else EMPTY)
    return _result("repeat_offenders", title, filters, data, n=result["tested"], scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance),
                   headline=[dict(id="C-S2-flagged", label="Repeat offenders", value=len(flagged), unit="components"),
                             dict(id="C-S2-independent", label="Independent repeat offenders (a common-cause group counts once)", value=independent, unit="components"),
                             dict(id="C-S2-tested", label="Components tested", value=result["tested"], unit="components"),
                             dict(id="C-S2-not-testable", label="Components without a valid comparison", value=result["not_testable"], unit="components")],
                   caveats=["Failures of one component are not independent (a fault can repeat), so p-values are indicative.",
                            "Expected counts assume similar components share one failure rate."])


# ---------------------------------------------------------------- time patterns

@register(id="failure_heatmap", question="At which hours and weekdays do failures happen?",
          when_to_use="Use for the hour by weekday heatmap (C-C4).",
          how_to_read="Each cell is the average number of failures per week at that local hour and weekday: the count divided by the number of weeks in the selection.",
          outputs="One row per weekday and hour with average failures per week; the number of weeks in the hint.")
def failure_heatmap(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                    systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    rows = _select(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    start, end = b._period(filters)
    weeks = (end - start) / (7 * DAY)
    cells = Counter()
    for row in rows:
        moment = _local(row["start"])
        cells[(moment.weekday(), moment.hour)] += 1
    data = [{"weekday": d, "hour": h, "failures_per_week": cells.get((d, h), 0) / weeks} for d in range(7) for h in range(24)] if rows else []
    peak = max(data, key=lambda r: r["failures_per_week"]) if data else None
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    title = f"When failures happen: most often on {days[peak['weekday']]} around {peak['hour']:02d}:00" if peak else EMPTY
    return _result("failure_heatmap", title, filters, data, n=len(rows), scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance),
                   hint={"weeks": weeks, "total": len(rows)})


@register(id="time_pattern_test", question="Are failures spread evenly over the hours of the day, per system?",
          when_to_use="Use for the time-pattern statistic (C-S4).",
          how_to_read="A chi-square test compares each system's failures per hour of day with an even spread; a small p-value means the failures cluster at certain hours. Only systems with at least 50 failures are tested. The three busiest hours are listed.",
          outputs="One row per tested system: failures, chi-square statistic, p-value, top 3 hours.")
def time_pattern_test(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                      systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    rows = _select(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    by_system = defaultdict(lambda: [0] * 24)
    names = {}
    for row in rows:
        by_system[row["system_code"]][_local(row["start"]).hour] += 1
        names[row["system_code"]] = row["system"]
    data = []
    for code, counts in by_system.items():
        if sum(counts) < 50:
            continue
        statistic, df, p = chi2_uniform(counts)
        top = sorted(range(24), key=lambda h: -counts[h])[:3]
        data.append({"system": names[code], "failures": sum(counts), "chi_square": statistic, "p": p,
                     "top_hours": ", ".join(f"{h:02d}:00" for h in top), "system_code": code})
    data.sort(key=lambda r: r["p"])
    clustered = [r for r in data if r["p"] < 0.05]
    return _result("time_pattern_test", f"{len(clustered)} of {len(data)} systems cluster their failures at certain hours" if data else EMPTY,
                   filters, data, n=len(data), scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance),
                   caveats=["Indicative: failures of one component are not independent."])


@register(id="failure_trends", question="Is each system's failure rate rising, stable or falling from July to October?",
          when_to_use="Use for the trend small multiples (C-C5) and the trend statistic (C-S3).",
          how_to_read="Monthly failure rates per system (failures per 30 days) with a fitted Poisson regression line (a regression for counts, with the number of days in each month as exposure; October has 27 days). Rising or falling when the p-value is below 0.05, otherwise stable. Indicative.",
          outputs="One row per system and month with failures, days, rate and fitted rate; the label, slope and p-value per system.")
def failure_trends(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                   systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    trends = _trends(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    order = sorted(trends, key=lambda code: -sum(m["failures"] for m in trends[code]["monthly"]))[:9]
    data = []
    for code in order:
        t = trends[code]
        months = t["monthly"]
        total = sum(m["failures"] for m in months)
        total_days = sum(m["days"] for m in months)
        for m in months:
            fitted = None
            if t["slope"] is not None:
                base = math.log(total / total_days) if total else 0
                mean_month = sum(mm["month"] * mm["days"] for mm in months) / total_days
                fitted = math.exp(base + t["slope"] * (m["month"] - mean_month)) * 30
            data.append({"system": t["system"], "system_code": code, "month": m["month"], "failures": m["failures"], "days": m["days"],
                         "rate_30d": m["failures"] / m["days"] * 30 if m["days"] else None, "fitted_30d": fitted, "trend": t["label"], "p": t["p"]})
    labels = Counter(t["label"] for code, t in trends.items() if code in order)
    title = (f"Failure trends per system: {labels.get('falling', 0)} falling, {labels.get('rising', 0)} rising, {labels.get('stable', 0)} stable" if data else EMPTY)
    return _result("failure_trends", title, filters, data, n=len(trends), scope=_scope(filters, definition, include_mass, min_failure, systems, "July to October"),
                   hint={"labels": {code: t["label"] for code, t in trends.items()}, "shown": order},
                   caveats=["Indicative: four monthly points per system; failures of one component are not independent."])


def _n(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


@lru_cache(maxsize=1)
def _train_hours():
    return query("""SELECT epoch(date_trunc('hour', ts_utc)) AS hour, count(DISTINCT treinnummer) AS trains
        FROM fact_event WHERE stream = 'logbook' AND treinnummer IS NOT NULL AND treinnummer <> '' GROUP BY 1""")


@register(id="traffic_context", question="Do failures follow train traffic?",
          when_to_use="Use for the optional failures against traffic chart (C-C6) and statistic (C-S7).",
          how_to_read="Train passages are the distinct train numbers logged per hour. The Spearman rank correlation (how similarly two series rise and fall) compares hourly failures with hourly passages. The strike day (9 September) is compared with the other weekdays of the same weeks.",
          outputs="One row per hour with failures and train passages; the correlation and the strike comparison in the headline.")
def traffic_context(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                    systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    rows = _select(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    start, end = b._period(filters)
    trains = {r["hour"]: r["trains"] for r in _train_hours() if start <= r["hour"] < end}
    failures = Counter(int(r["start"] // 3600 * 3600) for r in rows)
    hours = sorted(set(trains) | set(failures))
    data = [{"hour_local": _local(h), "failures": failures.get(h, 0), "trains": trains.get(h, 0)} for h in hours]
    rho = spearman([r["failures"] for r in data], [r["trains"] for r in data]) if len(data) > 2 else None
    strike = date(2026, 9, 9)
    by_day = defaultdict(lambda: [0, 0])
    for r in data:
        day = datetime.fromisoformat(str(r["hour_local"])).date() if isinstance(r["hour_local"], str) else r["hour_local"].date()
        by_day[day][0] += r["failures"]
        by_day[day][1] += r["trains"]
    week_days = [d for d in by_day if d != strike and abs((d - strike).days) <= 7 and d.weekday() < 5]
    strike_row = by_day.get(strike)
    comparison = {"strike_failures": strike_row[0] if strike_row else None, "strike_trains": strike_row[1] if strike_row else None,
                  "weekday_failures_mean": float(np.mean([by_day[d][0] for d in week_days])) if week_days else None,
                  "weekday_trains_mean": float(np.mean([by_day[d][1] for d in week_days])) if week_days else None}
    title = (f"Failures and train traffic: rank correlation {rho:.2f} per hour" if rho is not None else EMPTY)
    return _result("traffic_context", title, filters, data, n=len(data), scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance),
                   headline=[dict(id="C-S7-rho", label="Spearman correlation, hourly failures and passages", value=rho, unit=None),
                             *[dict(id=f"C-S7-{k}", label=k.replace("_", " ").capitalize(), value=v, unit=None) for k, v in comparison.items()]],
                   hint={"strike": strike.isoformat(), **comparison}, tables=["fact_event"],
                   caveats=["Train passages are distinct train numbers in the logbook per hour; a proxy, not a timetable."])


# ---------------------------------------------------------------- priority score (C-S6)

PARTS = ("rate", "impact", "margin", "rule")
PART_NAMES = {"rate": "failure rate", "impact": "unavailable days", "margin": "safety margin consumed", "rule": "rule relevance"}
# CP-7: four equal parts by default; each alternative gives one part 0.4 and the others 0.2; plus warning hours instead of unavailable days.
WEIGHTS = {"default": (0.25, 0.25, 0.25, 0.25), **{f"{PART_NAMES[part]} 0.4": tuple(0.4 if q == part else 0.2 for q in PARTS) for part in PARTS}}


@lru_cache(maxsize=32)
def _priority(filters, definition, include_mass, min_failure, systems, include_non_equipment=False, include_maintenance=False, lens="margin"):
    """CP-7: percentile ranks among components with at least one failure or outage in the selection.

    lens="warning" (production Failures and priorities page): the safety-margin part is replaced by warning hours (hours of
    warnings the component drove), and components that drove warnings are added to the candidates.
    """
    rows = _select(filters, definition, include_mass, min_failure, systems, include_non_equipment, include_maintenance)
    exposure = _exposure(filters, systems, include_non_equipment)
    unavailable, warning, _ = _impact(filters, include_mass, include_maintenance)
    near = _near_miss_hours(filters, include_mass)
    objects = _objects()
    failures = Counter(r["object_key"] for r in rows)
    candidates = set(failures) | {k for k, v in unavailable.items() if v > 0}
    if lens == "warning":
        candidates |= {k for k, v in warning.items() if v > 0}
    keys = sorted(k for k in candidates if k in objects and _keep(objects[k], filters, systems, include_non_equipment))
    if not keys:
        return []
    rates = [failures.get(k, 0) / exposure[k] * 30 if exposure.get(k) else 0.0 for k in keys]
    pr = {"rate": percentile_rank(rates), "impact": percentile_rank([unavailable.get(k, 0) for k in keys]),
          "margin": percentile_rank([near.get(k, 0) for k in keys]), "rule": percentile_rank([_relevance(k) for k in keys])}
    pr_warning = percentile_rank([warning.get(k, 0) for k in keys])
    if lens == "warning":
        pr["margin"] = pr_warning
    variants = {name: [sum(w * pr[part][i] for w, part in zip(weights, PARTS)) for i in range(len(keys))] for name, weights in WEIGHTS.items()}
    variants["warning hours instead of unavailable days"] = [(pr["rate"][i] + pr_warning[i] + pr["margin"][i] + pr["rule"][i]) / 4 for i in range(len(keys))]
    ranks = {}
    for name, scores in variants.items():
        order = sorted(range(len(keys)), key=lambda i: (-scores[i], keys[i]))
        ranks[name] = {keys[i]: position + 1 for position, i in enumerate(order)}
    out = []
    for i, key in enumerate(keys):
        all_ranks = [ranks[name][key] for name in ranks]
        out.append({"object_key": key, "rate": rates[i], "failures": failures.get(key, 0), "unavailable_days": unavailable.get(key, 0),
                    "warning_hours": warning.get(key, 0), "near_miss_hours": near.get(key, 0), "rule_relevance": _relevance(key),
                    **{f"part_{part}": pr[part][i] / 4 for part in PARTS},
                    "score": variants["default"][i], "rank": ranks["default"][key], "rank_min": min(all_ranks), "rank_max": max(all_ranks)})
    out.sort(key=lambda r: r["rank"])
    stability = []
    for name in variants:
        if name == "default":
            continue
        rho = spearman(variants["default"], variants[name])
        top_default = {k for k, r in ranks["default"].items() if r <= 10}
        top_other = {k for k, r in ranks[name].items() if r <= 10}
        stability.append({"alternative": name, "spearman": rho, "top10_overlap": len(top_default & top_other)})
    return out, stability


@register(id="priority_ranking", question="Where should maintenance look first?",
          when_to_use="Use to decide where maintenance should look first, with a check of how stable the ranking is.",
          how_to_read="Among components with at least one failure or outage, the priority score is the equal-weight mean of four percentile ranks (a percentile rank is the share of components with a lower value, 0 to 1, higher is worse): failure rate, unavailable days (Topic B outage chains), safety margin consumed (near-miss hours: hours the component was unavailable while its rule group was one failure or less from a warning) and rule relevance (1 if the component alone can trigger a warning, 0.5 if it counts in a multi-component rule, 0 otherwise). Components with outages but no failures are included. The stability check recomputes the ranking with each part at weight 0.4 (others 0.2) and with warning hours instead of unavailable days; the Spearman rank correlation and the top-10 overlap show how much the ranking changes.",
          outputs="C-T7 rows sorted by rank: component, system, score, four score parts, rank range across the alternatives; stability rows in the hint.")
def priority_ranking(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                     systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False, lens: Literal["margin", "warning"] = "margin",
        mark_repeat: bool = False):
    result = _priority(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance, lens)
    rows, stability = result if result else ([], [])
    objects = _objects()
    suppressed = se.suppressed_map()
    data = [{"rank": r["rank"], "component": objects[r["object_key"]]["component"], "system": objects[r["object_key"]]["system"],
             "score": r["score"], "part_rate": r["part_rate"], "part_impact": r["part_impact"], "part_margin": r["part_margin"],
             "part_rule": r["part_rule"], "rank_range": f"{r['rank_min']} to {r['rank_max']}", "failures": r["failures"], "rate_30d": r["rate"],
             "unavailable_days": r["unavailable_days"], "near_miss_hours": r["near_miss_hours"], "warning_hours": r["warning_hours"],
             "rule_relevance": r["rule_relevance"], "fault_reporting_suppressed": r["object_key"] in suppressed,
             "system_code": objects[r["object_key"]]["system_code"], "object_key": r["object_key"]} for r in rows]
    top = data[0]["component"] if data else None
    extra_hint = {}
    if lens == "warning":
        extra_hint["lens"] = "warning"
        extra_hint["part_labels"] = {"part_margin": "Warning hours it drove"}
    if mark_repeat:
        offenders = repeat_offenders(filters, definition=definition, include_mass=include_mass, min_failure=min_failure, systems=systems,
                                     include_non_equipment=include_non_equipment, include_maintenance=include_maintenance)
        extra_hint["repeat_offenders"] = sorted({r["object_key"] for r in offenders.data if r.get("flag")})
    return _result("priority_ranking", f"Where maintenance should look first: {top}" if data else EMPTY, filters, data, n=len(data),
                   scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance),
                   headline=[dict(id=f"C-S6-{s['alternative']}", label=f"Spearman with alternative '{s['alternative']}'", value=s["spearman"], unit=None) for s in stability]
                   + [dict(id=f"C-S6-top10-{s['alternative']}", label=f"Top-10 overlap with '{s['alternative']}'", value=s["top10_overlap"], unit="components") for s in stability],
                   hint={"stability": stability, **extra_hint},
                   caveats=["Equal weights are a transparent default, not a validated model; the rank range shows how sensitive each position is.",
                            "Components with outages but no failures are ranked too (CP-7)."])


# ---------------------------------------------------------------- component views

@register(id="component_list", question="Which components fail, how often do their repairs not hold, and how do they rank?",
          when_to_use="Use for the component list (C-T3) and to choose a component for the drill-down.",
          how_to_read="One row per component with at least one failure: failures, unavailable days (Topic B chains), relapses (outages that came back within the relapse window), last failure and priority rank.",
          outputs="C-T3 rows sorted by priority rank.")
def component_list(filters: Filters, definition: Definition = "strict", include_mass: bool = False, min_failure: MinFailure = "auto",
                   systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    rows = _select(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    result = _priority(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    ranks = {r["object_key"]: r["rank"] for r in (result[0] if result else [])}
    relapse = _relapse_counts(filters, include_mass, include_maintenance)
    unavailable, _, _ = _impact(filters, include_mass, include_maintenance)
    near = _near_miss_hours(filters, include_mass)
    objects = _objects()
    failures = Counter(r["object_key"] for r in rows)
    last = {}
    for r in rows:
        last[r["object_key"]] = max(last.get(r["object_key"], 0), r["start"])
    suppressed = se.suppressed_map()
    data = [{"component": objects[k]["component"], "system": objects[k]["system"], "failures": failures[k],
             "unavailable_days": unavailable.get(k, 0), "near_miss_hours": near.get(k, 0), "relapses": relapse.get(k, 0), "last_failure_local": _local(last[k]),
             "priority_rank": ranks.get(k), "fault_reporting_suppressed": k in suppressed,
             "system_code": objects[k]["system_code"], "object_key": k} for k in failures]
    data.sort(key=lambda r: (r["priority_rank"] or 10 ** 6, r["object_key"]))
    return _result("component_list", f"{len(data)} components failed in this selection" if data else EMPTY, filters, data, n=len(data),
                   scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance))


@register(id="component_history", question="What happened to one component over time: failures, outages, relapses, warnings and system-wide events?",
          when_to_use="Use for the component drill-down timeline (C-C7).",
          how_to_read="Markers are failures; bars are outage segments and the chain they form; relapse marks show restarts within the relapse window; shaded bands are warnings this component triggered and system-wide events (grey).",
          outputs="Rows of kind failure, segment, chain, relapse, warning and mass_event for the chosen component (default: the top-ranked component).")
def component_history(filters: Filters, component: str | None = None, definition: Definition = "strict", include_mass: bool = False,
                      min_failure: MinFailure = "auto", systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    result = _priority(filters, definition, include_mass, min_failure, _args(systems), include_non_equipment, include_maintenance)
    if not component:
        component = result[0][0]["object_key"] if result and result[0] else None
    objects = _objects()
    if component not in objects:
        return _result("component_history", EMPTY, filters, [], scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance), hint={"component": None})
    start, end = b._period(filters)
    data = []
    for r in _failures(definition, min_failure):
        if r["object_key"] == component and start <= r["start"] < end and _counted(r, include_mass, True, include_maintenance):
            data.append({"kind": "failure", "start_local": _local(r["start"]), "end_local": None, "label": r["alarm"]})
    for c in se.chains(False):
        if c["object_key"] == component and c["end"] > start and c["start"] < end:
            data.append({"kind": "chain", "start_local": _local(max(c["start"], start)), "end_local": _local(min(c["end"], end)),
                         "label": "ongoing" if c["ongoing"] else f"{c['segments']} segments"})
    # CP-6: segments are marked by pattern, so scheduled switch-offs and flapping are visible in the drill-down.
    for (key, availability), items in se._segments_by_object(False).items():
        if key != component:
            continue
        for seg in items:
            if seg["end"] > start and seg["start"] < end:
                pattern = se.pattern_of(seg["episode_id"])
                kind = {"scheduled": "scheduled", "flapping": "flapping"}.get(pattern, "segment")
                data.append({"kind": kind, "start_local": _local(max(seg["start"], start)), "end_local": _local(min(seg["end"], end)),
                             "label": f"{fmt_duration(seg['end'] - seg['start'])}, {pattern}", "pattern": pattern})
    for r in se.relapse_rows(False, "auto"):
        if r["object_key"] == component and start <= r["restart"] < end:
            data.append({"kind": "relapse", "start_local": _local(r["restart"]), "end_local": None, "label": f"after {fmt_duration(r['gap_s'])}"})
    from .topic_a import _warnings
    for w in _warnings(filters.model_copy(update={"min_duration_s": 0})):
        if w["driver_object_key"] == component:
            data.append({"kind": "warning", "start_local": w["start_utc"].astimezone(b.LOCAL), "end_local": w["end_utc"].astimezone(b.LOCAL), "label": w["max_level"]})
    for w in se.mass_event_windows()["windows"]:
        if w["end"] > start and w["start"] < end:
            data.append({"kind": "mass_event", "start_local": _local(w["start"]), "end_local": _local(w["end"]), "label": w["label"]})
    obj = objects[component]
    scheduled = sum(1 for r in data if r["kind"] == "scheduled")
    title = (f"{obj['component']}: {_n(sum(1 for r in data if r['kind'] == 'failure'), 'failure')}, {_n(sum(1 for r in data if r['kind'] == 'chain'), 'outage chain')}, "
             f"{_n(sum(1 for r in data if r['kind'] == 'relapse'), 'relapse')}" + (f", {scheduled} scheduled switch-offs (not counted)" if scheduled else ""))
    return _result("component_history", title, filters, data, n=sum(1 for r in data if r["kind"] == "failure"),
                   scope=_scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance),
                   hint={"component": component, "component_name": obj["component"], "system": obj["system"]})


# ---------------------------------------------------------------- rising rate (C-S5)

@lru_cache(maxsize=4)
def _component_times(definition, min_failure, include_mass, include_non_equipment=False, include_maintenance=False):
    out = defaultdict(list)
    for r in _failures(definition, min_failure):
        if _counted(r, include_mass, include_non_equipment, include_maintenance):
            out[r["object_key"]].append(r["start"])
    return out


def _history_start(obj):
    return max(obj["first_seen"] or b.OBS_START, b.OBS_START)


def _rising_counts(moments, times, objects, keys):
    """Vectorised counts per component and moment: failures in the last 28 days and before, and earlier days."""
    moments = np.asarray(moments, dtype=float)
    window_starts = moments - RECENT_DAYS * DAY
    out = {}
    for key in keys:
        history = _history_start(objects[key])
        before_days = (window_starts - history) / DAY
        series = np.asarray(times.get(key, []), dtype=float)
        recent = np.searchsorted(series, moments) - np.searchsorted(series, window_starts)
        before = np.searchsorted(series, window_starts) - np.searchsorted(series, history)
        out[key] = (recent, before, before_days)
    return out


def _rising_flags(recent, before, before_days):
    """Flag rule: ratio at least 2 and exact rate-ratio p below 0.01; tests only candidates whose ratio can reach 2."""
    if before_days < RECENT_DAYS or recent == 0:
        return None
    ratio = (recent / RECENT_DAYS) / (before / before_days) if before > 0 else math.inf
    if ratio < 2:
        return {"ratio": ratio, "p": None, "flag": False}
    from ..stats import binom_sf
    p = binom_sf(int(recent), int(recent + before), RECENT_DAYS / (RECENT_DAYS + before_days))
    return {"ratio": ratio, "p": p, "flag": p < 0.01}


def _rising_at(moment, times, objects, keys):
    """Flagged components at `moment` with the full rate-ratio test and confidence interval."""
    counts = _rising_counts([moment], times, objects, keys)
    rows = []
    for key, (recent, before, before_days) in counts.items():
        r, bf, bd = int(recent[0]), int(before[0]), float(before_days[0])
        check = _rising_flags(r, bf, bd)
        if check is None:
            continue
        ratio, p, low, high = rate_ratio_test(r, RECENT_DAYS, bf, bd)
        rows.append({"object_key": key, "recent": r, "before": bf, "before_days": bd, "baseline_rate_28d": bf / bd * RECENT_DAYS,
                     "rate_ratio": ratio, "p": p, "ci_low": low, "ci_high": high, "flag": ratio is not None and ratio >= 2 and p < 0.01})
    return rows


@lru_cache(maxsize=4)
def _forward_check(definition, min_failure, include_mass, include_non_equipment=False, include_maintenance=False):
    times = _component_times(definition, min_failure, include_mass, include_non_equipment, include_maintenance)
    objects = _objects()
    days = []
    day = FORWARD_FROM
    while day <= FORWARD_TO:
        days.append(day)
        day += timedelta(days=1)
    moments = [b._midnight(d) for d in days]
    eligible_keys = [k for k in objects if objects[k]["first_seen"] is not None]
    failing = [k for k in eligible_keys if times.get(k)]
    counts = _rising_counts(moments, times, objects, failing)
    long_starts = defaultdict(list)
    for c in se.chains(False):
        if c["full_s"] >= DAY and (include_mass or not c["in_mass_event"]):
            long_starts[c["object_key"]].append(c["start"])
    starts = {k: np.asarray(sorted(v)) for k, v in long_starts.items()}
    history = np.asarray([_history_start(objects[k]) for k in eligible_keys])
    hits = flags = base_hits = evaluated = 0
    burden = []
    for i, moment in enumerate(moments):
        eligible_mask = (moment - RECENT_DAYS * DAY - history) / DAY >= RECENT_DAYS
        eligible = {k for k, ok in zip(eligible_keys, eligible_mask) if ok}
        flagged = set()
        for key in failing:
            if key not in eligible:
                continue
            recent, before, before_days = counts[key]
            check = _rising_flags(int(recent[i]), int(before[i]), float(before_days[i]))
            if check and check["flag"]:
                flagged.add(key)
        horizon = moment + 14 * DAY
        outcome = {k for k in eligible if k in starts and np.searchsorted(starts[k], horizon) - np.searchsorted(starts[k], moment) > 0}
        hits += len(flagged & outcome)
        flags += len(flagged)
        base_hits += len(outcome)
        evaluated += len(eligible)
        burden.append(len(flagged) / len(eligible) if eligible else 0)
    hit_rate = hits / flags if flags else None
    base_rate = base_hits / evaluated if evaluated else None
    return {"flags": flags, "hits": hits, "hit_rate": hit_rate, "base_rate": base_rate,
            "lift": hit_rate / base_rate if hit_rate is not None and base_rate else None,
            "burden_pct": float(np.mean(burden)) * 100 if burden else None, "days": len(days)}


@register(id="rising_rate", question="Which components fail much more in the last 4 weeks than before (as of a date), and does that predict outages?",
          when_to_use="Use to find components whose failures recently increased, and to see whether such an increase predicted outages in the past.",
          how_to_read="For each component with at least 28 days of earlier history, the failures in the last 28 days before the date are compared with its own earlier rate using an exact rate-ratio test (it asks whether the split of failures between the two periods is more uneven than chance, given the total, and gives a p-value and a 95% confidence interval). Flagged when the ratio is at least 2 and p is below 0.01 (a proposal). The forward check replays every day from 6 July to 13 October: did flagged components start an outage of at least 1 day within the next 14 days more often than all components (base rate)?",
          outputs="C-T4 rows for flagged components: failures in the last 28 days, earlier rate, ratio with 95% confidence interval, p; forward check hit rate, base rate, lift and alert burden in the headline.")
def rising_rate(filters: Filters, as_of: date = date(2026, 10, 27), definition: Definition = "strict", include_mass: bool = False,
                min_failure: MinFailure = "auto", systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    objects = _objects()
    times = _component_times(definition, min_failure, include_mass, include_non_equipment, include_maintenance)
    keys = [k for k in objects if objects[k]["first_seen"] is not None and times.get(k) and _keep(objects[k], filters, _args(systems), include_non_equipment)]
    rows = _rising_at(b._midnight(as_of), times, objects, keys)
    data = [{"component": objects[r["object_key"]]["component"], "system": objects[r["object_key"]]["system"], "recent": r["recent"],
             "baseline_rate_28d": r["baseline_rate_28d"], "rate_ratio": r["rate_ratio"] if r["rate_ratio"] != math.inf else None,
             "ci_low": r["ci_low"], "ci_high": r["ci_high"] if r["ci_high"] != math.inf else None, "p": r["p"],
             "system_code": objects[r["object_key"]]["system_code"], "object_key": r["object_key"]} for r in rows if r["flag"]]
    data.sort(key=lambda r: (r["p"], r["object_key"]))
    check = _forward_check(definition, min_failure, include_mass, include_non_equipment, include_maintenance)
    title = (f"Components with a rising failure rate (as of {as_of.day} {as_of:%B}): {len(data)}" if data
             else f"No component has a rising failure rate as of {as_of.day} {as_of:%B}")
    return _result("rising_rate", title, filters, data, n=len(rows),
                   scope=f"As of {as_of:%d %b %Y} 00:00 | last 28 days against the component's own earlier rate | "
                         + _scope(filters, definition, include_mass, min_failure, systems, None, include_non_equipment, include_maintenance).split(" | ", 1)[1],
                   headline=[dict(id="C-S5-flagged", label="Flagged components", value=len(data), unit="components"),
                             dict(id="C-S5-hit-rate", label="Forward check: hit rate", value=check["hit_rate"] * 100 if check["hit_rate"] is not None else None, unit="percent"),
                             dict(id="C-S5-base-rate", label="Forward check: base rate", value=check["base_rate"] * 100 if check["base_rate"] is not None else None, unit="percent"),
                             dict(id="C-S5-lift", label="Forward check: lift", value=check["lift"], unit=None),
                             dict(id="C-S5-burden", label="Alert burden (share of components flagged per day)", value=check["burden_pct"], unit="percent"),
                             dict(id="C-S5-flags", label="Forward check: component-days flagged", value=check["flags"], unit="flags")],
                   hint={"as_of": as_of.isoformat(), "forward": check, "empty_message": "No component has a rising failure rate on this date (ratio at least 2 and p below 0.01)."},
                   caveats=["Indicative: the thresholds (ratio at least 2, p below 0.01) are proposals and were not tuned on the forward check."])


# ---------------------------------------------------------------- counting comparison and cut-offs (C-T6, C-S1)

@lru_cache(maxsize=32)
def _messages_per_system(filters):
    start, end = b._period(filters)
    rows = query("""SELECT o.system_code, count(*) AS n FROM fact_event e JOIN dim_object o USING(object_key)
        WHERE e.stream = 'logbook' AND e.is_primary_for_analysis AND e.ts_utc >= to_timestamp(?) AND e.ts_utc < to_timestamp(?)
        GROUP BY 1""", [start, end])
    return {r["system_code"]: r["n"] for r in rows}


@register(id="counting_comparison", question="How much does the way we count change the number of failures, and where are the cut-offs?",
          when_to_use="Use for the counting method comparison (C-T6) and the data-driven cut-offs (C-S1).",
          how_to_read="Per system: all logbook messages, strict failure events, failure episodes (the same events, flickers kept), and chained episodes without flickers (the unit used on this page). Each step can only remove items. The flicker cut-off and the chaining gap are the first dips in the duration and gap distributions (kernel density estimates, a smoothed histogram), labelled proposals.",
          outputs="C-T6 rows per system; the two proposals with their basis and a sensitivity of failure counts at 0, 60 s and 5 min in the headline.")
def counting_comparison(filters: Filters, definition: Definition = "strict", include_mass: bool = False, systems: list[str] | None = None,
        include_non_equipment: bool = False, include_maintenance: bool = False):
    start, end = b._period(filters)
    objects = _objects()
    messages = _messages_per_system(filters)
    events = Counter()
    for e in _episodes(definition):
        obj = objects.get(e["object_key"])
        if (obj and start <= e["start"] < end and _keep(obj, filters, _args(systems), include_non_equipment)
                and (include_mass or not se.mass_related(e["start"], e["end"], e["end"] is None))
                and not se.failure_in_scheduled(e["object_key"], e["start"])
                and (include_maintenance or not se.maintenance_related(e["start"], e["end"], obj["location_code"], e["end"] is None))):
            events[obj["system_code"]] += 1
    chained = Counter(r["system_code"] for r in _select(filters, definition, include_mass, "auto", _args(systems), include_non_equipment, include_maintenance))
    names = {code: next((o["system"] for o in objects.values() if o["system_code"] == code), code) for code in events}
    data = [{"system": names[code], "messages": messages.get(code, 0), "strict_events": count, "episodes": count, "chained": chained.get(code, 0),
             "system_code": code} for code, count in events.items()]
    data.sort(key=lambda r: -r["strict_events"])
    cut = _cutoffs(definition)
    sensitivity = {option: len(_select(filters, definition, include_mass, option, _args(systems), include_non_equipment, include_maintenance)) for option in ("0", "60", "300", "auto")}
    return _result("counting_comparison", f"Chaining and flicker removal turn {sum(events.values()):,} failure events into {sum(chained.values()):,} failures" if data else EMPTY,
                   filters, data, n=len(data), scope=_scope(filters, definition, include_mass, "auto", systems, None, include_non_equipment, include_maintenance),
                   headline=[dict(id="C-S1-flicker", label="Flicker cut-off (proposal)", value=cut["flicker"]["proposal_s"], unit="seconds"),
                             dict(id="C-S1-chain", label="Failure chaining gap (proposal)", value=cut["chain"]["proposal_s"], unit="seconds"),
                             *[dict(id=f"C-S1-min-{k}", label=f"Failures with minimum {MIN_FAILURE_LABELS[k].lower()}", value=v, unit="failures") for k, v in sensitivity.items()]],
                   hint={"flicker_basis": cut["flicker"]["basis"], "chain_basis": cut["chain"]["basis"], "sensitivity": sensitivity},
                   caveats=["Episodes equal strict events here because every failure event starts at most one episode; events without an episode count as zero-length episodes."])


WARM_CALLS = [("failure_kpis", {}), ("failure_weekly", {}), ("frequency_impact", {}), ("system_failure_summary", {}),
              ("repeat_offenders", {}), ("failure_heatmap", {}), ("time_pattern_test", {}), ("failure_trends", {}),
              ("traffic_context", {}), ("component_list", {}), ("component_history", {}), ("rising_rate", {}),
              ("counting_comparison", {}), ("priority_ranking", {})]
