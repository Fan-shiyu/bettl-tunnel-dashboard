"""Topic B: silent outages and distance to escalation (headroom).

An outage is a component unavailable episode. It is silent when no overlapping warning has the
component as a start or end match driver, and warned otherwise. Headroom is the number of further
failures a multi-component safety rule needs before it fires. Rule thresholds come from the
IW-OAW workbook (dim_rule) and are never tuned; analysis cut-offs are data-driven proposals.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import math
import re
from statistics import median
from typing import Literal
from zoneinfo import ZoneInfo

import numpy as np

from ..config.rule_groups import DEFAULT_GROUP, GROUPS, RULE_GROUPS
from ..cache import disk_cached
from ..db import query
from ..filters import Filters
from ..format import fmt_duration, fmt_pct, infer_format
from ..labels import SYSTEM_LABELS, display_name
from ..registry import register
from ..result import AnalysisResult, Column, Metric, json_safe

LOCAL = ZoneInfo("Europe/Amsterdam")
DAY = 86400.0
OBS_START = datetime(2026, 6, 1, tzinfo=LOCAL).timestamp()
OP_START = datetime(2026, 6, 8, tzinfo=LOCAL).timestamp()
OBS_END = datetime(2026, 10, 28, tzinfo=LOCAL).timestamp()
LONG_FIXED_S = 7 * DAY
MIN_OUTAGE_OPTIONS = ("auto", "0", "60", "3600", "86400", "604800")
MIN_OUTAGE_LABELS = {"auto": "Proposal (data-driven)", "0": "No minimum", "60": "60 seconds", "3600": "1 hour",
                     "86400": "1 day", "604800": "7 days"}
READABLE_CUTOFFS = (60, 120, 300, 600, 900, 1800, 3600, 7200, 21600, 43200, 86400)
LOCATION_OF_TUBE = {"1": "T.10", "2": "T.20", "platform": "T.00"}
LOCATION_TEXT = {"T.10": "Tube 1", "T.20": "Tube 2", "T.00": "Station platform", "other": "Other building"}
TABLES = ["fact_episode", "dim_object", "dim_label", "link_incident_driver", "fact_incident", "dim_rule"]
HEADROOM_GROUPS = ("RG-1", "RG-2", "RG-3", "RG-5a", "RG-5b")   # near-miss and alert scope (count and consecutive rules)
COUNT_GROUPS = ("RG-1", "RG-2", "RG-3")
EMPTY = "No outages qualify in this period. Try a wider date range, more systems or a lower minimum outage duration."
SOURCE = "Source: BETTL control-system logbook (cleaned) and IW-OAW rule workbook"

OutageType = Literal["all", "silent", "warned"]
MinOutage = Literal["auto", "0", "60", "3600", "86400", "604800"]


# ---------------------------------------------------------------- time helpers

def _midnight(day):
    return datetime.combine(day, time(), tzinfo=LOCAL).timestamp()


def _period(filters):
    start = _midnight(filters.date_from)
    if not filters.include_commissioning:
        start = max(start, OP_START)
    return max(start, OBS_START), min(_midnight(filters.date_to + timedelta(days=1)), OBS_END)


def _local(epoch):
    return datetime.fromtimestamp(epoch, LOCAL)


def _days(start, end):
    """Local calendar days overlapping [start, end)."""
    day, last = _local(start).date(), _local(end - 1e-6).date()
    out = []
    while day <= last:
        out.append(day)
        day += timedelta(days=1)
    return out


def _overlap(a, b, c, d):
    return max(0.0, min(b, d) - max(a, c))


def _union(intervals):
    merged = []
    for left, right in sorted(intervals):
        if merged and left <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], right)
        else:
            merged.append([left, right])
    return [tuple(item) for item in merged]


def _quantile(values, q):
    return float(np.quantile(np.asarray(values, dtype=float), q)) if len(values) else None


def mann_whitney(a, b):
    """Two-sided Mann-Whitney U test, normal approximation with tie and continuity correction.

    Matches scipy.stats.mannwhitneyu(method='asymptotic'); returns (U of a, p-value).
    Implemented with numpy to avoid a slow scipy import in the app.
    """
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    n1, n2 = len(a), len(b)
    values = np.concatenate([a, b])
    order = values.argsort(kind="mergesort")
    ranks = np.empty(len(values))
    sorted_values = values[order]
    _, first, counts = np.unique(sorted_values, return_index=True, return_counts=True)
    average = first + (counts + 1) / 2
    ranks[order] = np.repeat(average, counts)
    u1 = ranks[:n1].sum() - n1 * (n1 + 1) / 2
    n = n1 + n2
    tie_term = (counts ** 3 - counts).sum()
    sigma = math.sqrt(n1 * n2 / 12 * ((n + 1) - tie_term / (n * (n - 1))))
    if sigma == 0:
        return float(u1), 1.0
    u = max(u1, n1 * n2 - u1)
    z = (u - n1 * n2 / 2 - 0.5) / sigma
    return float(u1), float(min(1.0, math.erfc(z / math.sqrt(2))))


# ---------------------------------------------------------------- core outage table

def _system_label(code, source):
    return SYSTEM_LABELS.get(code) or source or "Unlabelled system"


@lru_cache(maxsize=1)
@disk_cached
def _first_later_events():
    return query("""WITH u AS (SELECT episode_id, object_key, start_utc FROM b_outage_base WHERE end_utc IS NULL)
        SELECT u.episode_id, epoch(min(v.ts_utc)) AS first_later FROM u
        LEFT JOIN fact_event v ON v.object_key = u.object_key AND v.stream = 'logbook' AND v.is_primary_for_analysis
             AND v.ts_utc > u.start_utc + INTERVAL 5 SECOND
        GROUP BY u.episode_id""")


@lru_cache(maxsize=2)
@disk_cached
def _core(include_limited=False):
    rows = query("""SELECT b.* EXCLUDE (start_utc, end_utc), epoch(b.start_utc) AS start_s, epoch(b.end_utc) AS end_s,
            w.incidents, w.incidents_op
        FROM b_outage_base b
        LEFT JOIN (SELECT episode_id, list(incident_id ORDER BY incident_id) AS incidents,
                          list(incident_id ORDER BY incident_id) FILTER (WHERE incident_window = 'operational') AS incidents_op
                   FROM b_warned_link GROUP BY 1) w USING(episode_id)
        WHERE ? OR b.availability = 'unavailable'
        ORDER BY start_s, b.episode_id""", [include_limited])
    names = defaultdict(set)
    for row in rows:
        names[display_name(row["display_name_en"])].add(row["object_key"])
    unique = {}
    for name, keys in names.items():
        for index, key in enumerate(sorted(keys), 1):
            unique[key] = name if len(keys) == 1 else f"{name}, unit {index}"
    membership = defaultdict(list)
    for group_id in GROUPS:
        for member in _members(group_id):
            membership[member["object_key"]].append(group_id)
    # An unknown end followed by a later episode of the same object and kind cannot still be open:
    # the state was raised again. Its end is inferred as the object's first later logbook event
    # (evidence of renewed activity), capped at that next start (the latest possible end).
    next_start = {}
    by_object = defaultdict(list)
    for row in rows:
        by_object[(row["object_key"], row["availability"])].append(row)
    for items in by_object.values():
        for current, following in zip(items, items[1:]):
            next_start[current["episode_id"]] = following["start_s"]
    first_later = {row["episode_id"]: row["first_later"] for row in _first_later_events()
                   if row["first_later"] is not None}
    out = []
    for row in rows:
        start = row["start_s"]
        unknown = row["end_s"] is None
        inferred = unknown and row["episode_id"] in next_start
        ongoing = unknown and not inferred
        upper = next_start.get(row["episode_id"])
        end = (OBS_END if ongoing else min(first_later.get(row["episode_id"], upper), upper) if inferred
               else row["end_s"])
        location = LOCATION_OF_TUBE.get(row["tube"], "other")
        out.append({
            "episode_id": row["episode_id"], "object_key": row["object_key"], "component": unique[row["object_key"]],
            "system_code": row["system_code"], "system": _system_label(row["system_code"], row["system_label_source"]),
            "object_class": row["object_class"], "class_label": str(row["class_label"]).capitalize(),
            "location_code": location, "location": LOCATION_TEXT[location], "building_part": row["building_part"],
            "start": start, "end": end, "ongoing": ongoing, "end_inferred": inferred, "full_s": end - start,
            "upper_end": upper if inferred else end,
            "availability": row["availability"], "start_window": row["start_window"], "backup_copy": bool(row["tag_dubbel"]),
            "warned_all": bool(row["incidents"]), "warned_op": bool(row["incidents_op"]),
            "incidents": sorted(row["incidents"] or []),
            "groups": membership.get(row["object_key"], []),
        })
    return out


# ---------------------------------------------------------------- data-driven thresholds (B-S1)

@lru_cache(maxsize=1)
def _proposal():
    """KDE valley between the flicker peak and the main body of log10(duration), operational period."""
    durations = np.array([row["full_s"] for row in _core(False)
                          if row["start_window"] == "operational" and not row["ongoing"] and not row["end_inferred"]])
    x = np.log10(np.clip(durations, 0.1, None))
    # Gaussian kernel density with Scott's rule (same as scipy.stats.gaussian_kde defaults).
    factor = len(x) ** (-1 / 5)
    bandwidth = float(np.std(x, ddof=1) * factor)
    grid = np.linspace(-1, math.log10(durations.max()) + 0.2, 1200)
    density = np.exp(-0.5 * ((grid[:, None] - x[None, :]) / bandwidth) ** 2).sum(axis=1) / (len(x) * bandwidth * math.sqrt(2 * math.pi))
    maxima = [i for i in range(1, len(grid) - 1) if density[i - 1] < density[i] > density[i + 1]]
    minima = [i for i in range(1, len(grid) - 1) if density[i - 1] > density[i] < density[i + 1]]
    flicker = [i for i in maxima if grid[i] < math.log10(60)]
    body = [i for i in maxima if grid[i] >= math.log10(60)]
    result = {"n": int(len(durations)), "bandwidth": bandwidth, "method": "Gaussian kernel density of log10(duration in seconds), Scott bandwidth",
              "curve": [{"duration_s": float(10 ** g), "density": float(d)} for g, d in zip(grid[::6], density[::6])]}
    if flicker and body:
        peak_f = max(flicker, key=lambda i: density[i])
        peak_b = max(body, key=lambda i: density[i])
        valleys = [i for i in minima if peak_f < i < peak_b]
        if valleys:
            valley = valleys[0]
            clear = density[valley] < 0.5 * min(density[peak_f], density[peak_b])
            result.update(flicker_peak_s=float(10 ** grid[peak_f]), main_peak_s=float(10 ** grid[peak_b]),
                          valley_s=float(10 ** grid[valley]), valley_density_ratio=float(density[valley] / min(density[peak_f], density[peak_b])))
            if clear:
                proposal = min(READABLE_CUTOFFS, key=lambda c: abs(math.log10(c) - grid[valley]))
                result.update(proposal_s=proposal, clear=True,
                              basis=f"First valley of the duration density at {fmt_duration(10 ** grid[valley])}, between the flicker peak "
                                    f"({fmt_duration(10 ** grid[peak_f])}) and the main body ({fmt_duration(10 ** grid[peak_b])}); rounded to "
                                    f"{fmt_duration(proposal)}. Valley density is {density[valley] / min(density[peak_f], density[peak_b]) * 100:.0f}% of the lower peak.")
                return result
    result.update(proposal_s=3600, clear=False,
                  basis="No clear valley between the flicker peak and the main body (valley not below 50% of the lower peak); the fallback of 1 hour is proposed.")
    return result


def _min_seconds(min_outage):
    return _proposal()["proposal_s"] if min_outage == "auto" else int(min_outage)


def _source(include_limited, chain):
    """Outage rows: chains (BP-2, default) or the original segments."""
    if chain:
        from .shared_events import chains
        return chains(include_limited)
    return _core(include_limited)


@lru_cache(maxsize=2)
def _system_p90(chain=True):
    """Long outage cut-off per system: 90th percentile of full durations (chain span or segment), operational period, proposal minimum."""
    minimum = _proposal()["proposal_s"]
    rows = [row for row in _source(False, chain) if row["start"] >= OP_START and row["full_s"] >= minimum]
    overall = _quantile([row["full_s"] for row in rows], 0.9)
    by_system = defaultdict(list)
    for row in rows:
        by_system[row["system_code"]].append(row["full_s"])
    out = {"_overall": {"p90_s": overall, "n": len(rows), "fallback": False}}
    for code, values in by_system.items():
        out[code] = ({"p90_s": _quantile(values, 0.9), "n": len(values), "fallback": False} if len(values) >= 5
                     else {"p90_s": overall, "n": len(values), "fallback": True})
    return out


def _p90_of(code, chain=True):
    table = _system_p90(chain)
    return table.get(code, {**table["_overall"], "fallback": True})


# ---------------------------------------------------------------- filtered outages

def _flags(row):
    """CP-2, CP-3, CP-6, CP-9 flags for an outage chain or segment."""
    from . import shared_events as se
    if "pattern" in row:
        return {k: row[k] for k in ("in_mass_event", "pattern", "scheduled", "cascade", "in_maintenance", "night_window")}
    pattern = se.pattern_of(row["episode_id"])
    return {"in_mass_event": se.mass_related(row["start"], row["end"], row["ongoing"]), "pattern": pattern,
            "scheduled": pattern == "scheduled", "cascade": se.cascade_of(row["start"], row["system_code"], row["object_key"]),
            "in_maintenance": se.maintenance_related(row["start"], row["end"], row["location_code"], row["ongoing"]),
            "night_window": se.in_night_window(row["start"])}


@lru_cache(maxsize=128)
def _filtered(filters, systems, outage_type, min_outage, include_limited, chain=True, include_mass=False,
              include_maintenance=False, include_scheduled=False):
    start, end = _period(filters)
    minimum = _min_seconds(min_outage)
    out = []
    for row in _source(include_limited, chain):
        if row["end"] <= start or row["start"] >= end or row["full_s"] < minimum:
            continue
        flags = _flags(row)
        mass = flags["in_mass_event"]
        if mass and not include_mass:
            continue
        # CP-9: outages that start in maintenance mode are left out by default; CP-6: scheduled outages are not counted.
        if flags["in_maintenance"] and not include_maintenance:
            continue
        if flags["scheduled"] and not include_scheduled:
            continue
        if filters.location != "all" and row["location_code"] != filters.location:
            continue
        if systems and row["system_code"] not in systems:
            continue
        warned = _warned(row, filters, include_mass)
        if outage_type != "all" and (outage_type == "warned") != warned:
            continue
        clipped_start, clipped_end = max(row["start"], start), min(row["end"], end)
        spans = row.get("segment_spans") or [(row["start"], row["end"])]
        clipped_s = sum(_overlap(a, c, start, end) for a, c in spans)  # unavailable time inside the period (chain gaps excluded)
        p90 = _p90_of(row["system_code"], chain)
        out.append({**row, **flags, "warned": warned, "clipped_start": clipped_start, "clipped_end": clipped_end, "clipped_s": clipped_s,
                    "long": row["full_s"] > p90["p90_s"], "long_fixed": row["full_s"] > LONG_FIXED_S,
                    "p90_fallback": p90["fallback"]})
    return out


def _warned(row, filters, include_mass=True):
    """Warned by a warning in the selected phase: operational only, or also commissioning when included.
    Without mass events, a chain is warned only by a warning that named one of its non-mass-related segments (CP-2)."""
    suffix = "" if include_mass or "warned_op_real" not in row else "_real"
    return row["warned_all" + suffix] if filters.include_commissioning else row["warned_op" + suffix]


def _args(systems, outage_type, min_outage, include_limited, chain=True, include_mass=False, include_maintenance=False, include_scheduled=False):
    return (tuple(sorted(systems)) if systems else None, outage_type, min_outage, include_limited, chain, include_mass,
            include_maintenance, include_scheduled)


def _hr(group_id, location, include_limited, start, end, include_mass=False):
    """Headroom intervals on true segments (BP-5): unless included, member outages that started in a
    system-wide event (mass event) are left out, so the rule state reflects individual failures only."""
    return _headroom(group_id, location, include_limited, start, end, include_mass)


def _usable_seconds(start, end, include_mass):
    return end - start


# ---------------------------------------------------------------- rule groups and headroom

def _number(tag):
    found = re.search(r"(\d+)$", tag or "")
    return int(found.group(1)) if found else 0


@lru_cache(maxsize=16)
def _members(group_id):
    group = GROUPS[group_id]
    rows = query(f"""SELECT o.object_key, o.display_name_en, o.tag_code, o.building_part, o.tube, o.kilometre
        FROM dim_object o WHERE {group.member_filter} ORDER BY o.object_key""")
    members = []
    for row in rows:
        segment = row[group.segment_by] if group.segment_by else "all"
        try:
            km = float(row["kilometre"]) if row["kilometre"] not in (None, "") else None
        except ValueError:
            km = None
        members.append({"object_key": row["object_key"], "component": display_name(row["display_name_en"]),
                        "segment": segment, "order": _number(row["tag_code"]), "km": km,
                        "location_code": LOCATION_OF_TUBE.get(row["tube"], "other")})
    members.sort(key=lambda m: (m["segment"], m["order"] if group.rule_type == "consecutive" else (m["km"] or 0), m["object_key"]))
    return members


@lru_cache(maxsize=16)
def _group_status(group_id):
    group = GROUPS[group_id]
    members = _members(group_id)
    segments = Counter(member["segment"] for member in members)
    evidence = [f"{len(members)} members resolved with: {group.member_filter}",
                f"Segments: {', '.join(f'{segment} ({count})' for segment, count in sorted(segments.items()))}"]
    status = group.status
    if group.expected_members is not None:
        evidence.append(f"Expected {group.expected_members} members; found {len(members)}.")
    if group.rule_type == "count" and segments and max(segments.values()) < group.threshold:
        status = "not_testable"
        evidence.append(f"No segment has {group.threshold} members, so the rule can never fire with this data.")
    if group.rule_type == "distance":
        share = sum(member["km"] is not None for member in members) / len(members) if members else 0
        evidence.append(f"{share * 100:.0f}% of lighting groups have a kilometre position (build requires at least 90%).")
        if share < 0.9:
            status = "not_testable"
    rules = query("SELECT rule_id, level, description, threshold_text FROM dim_rule WHERE list_contains(?, rule_id) ORDER BY rule_id",
                  [list(group.rule_ids)])
    return {"status": status, "evidence": evidence + list(group.notes), "rules": rules,
            "rule_text": " | ".join(dict.fromkeys(rule["threshold_text"].replace("\n", " ").strip() for rule in rules))}


def _distance_layout(members):
    """Positions per segment: sorted kilometres, member keys and covered length (metres) per position."""
    positions = defaultdict(list)
    for member in members:
        if member["km"] is not None:
            positions[member["km"]].append(member["object_key"])
    kms = sorted(positions)
    lengths = []
    for index, km in enumerate(kms):
        left = (km + kms[index - 1]) / 2 if index else km - (kms[1] - km) / 2
        right = (km + kms[index + 1]) / 2 if index < len(kms) - 1 else km + (km - kms[index - 1]) / 2
        lengths.append((right - left) * 1000)
    return kms, [positions[km] for km in kms], lengths


def _segment_state(group, members, down):
    """failures and headroom of one segment given the set of unavailable member keys."""
    if group.rule_type == "count":
        failures = sum(member["object_key"] in down for member in members)
        return failures, group.threshold - failures
    if group.rule_type == "consecutive":
        longest = run = 0
        for member in members:
            run = run + 1 if member["object_key"] in down else 0
            longest = max(longest, run)
        return longest, group.threshold - longest
    kms, keys, lengths = _distance_layout(members)
    best = None
    for i in range(len(kms)):
        span = 0.0
        for j in range(i, len(kms)):
            span += lengths[j]
            if span >= group.threshold - 1e-6:
                window = [key for k in range(i, j + 1) for key in keys[k]]
                missing = sum(key not in down for key in window)
                failures = len(window) - missing
                if best is None or missing < best[1]:
                    best = (failures, missing)
                break
    return best if best else (0, len(members))


@lru_cache(maxsize=64)
def _member_intervals(group_id, include_limited, include_mass=True):
    keys = {member["object_key"] for member in _members(group_id)}
    by_member = defaultdict(list)
    from .shared_events import mass_related
    for row in _core(include_limited):
        # CP-2: only mass-related outages (started in a window and ended within the recovery period) are removed.
        if row["object_key"] in keys and (include_mass or not mass_related(row["start"], row["end"], row["ongoing"])):
            by_member[row["object_key"]].append((row["start"], row["end"]))
    return {key: _union(intervals) for key, intervals in by_member.items()}


@lru_cache(maxsize=128)
def _headroom_segment(group_id, segment, include_limited, include_mass=True):
    """Exact sweep over member outage boundaries: intervals (start, end, failures, headroom)."""
    group = GROUPS[group_id]
    members = [member for member in _members(group_id) if member["segment"] == segment]
    intervals = _member_intervals(group_id, include_limited, include_mass)
    events = []
    for member in members:
        for left, right in intervals.get(member["object_key"], []):
            events.append((max(left, OBS_START), 1, member["object_key"]))
            events.append((min(right, OBS_END), -1, member["object_key"]))
    events.sort()
    down = Counter()
    out = []
    cursor = OBS_START
    state = _segment_state(group, members, set())
    index = 0
    while index < len(events):
        moment = events[index][0]
        if moment > cursor:
            out.append([cursor, moment, *state])
            cursor = moment
        while index < len(events) and events[index][0] == moment:
            _, delta, key = events[index]
            down[key] += delta
            index += 1
        state = _segment_state(group, members, {key for key, value in down.items() if value > 0})
    if cursor < OBS_END:
        out.append([cursor, OBS_END, *state])
    merged = []
    for item in out:
        if merged and merged[-1][2:] == item[2:] and merged[-1][1] == item[0]:
            merged[-1][1] = item[1]
        elif item[1] > item[0]:
            merged.append(item)
    return tuple(tuple(item) for item in merged)


def _segments(group_id, location):
    segments = {}
    for member in _members(group_id):
        segments.setdefault(member["segment"], member["location_code"])
    return [segment for segment, code in sorted(segments.items()) if location == "all" or code == location]


@lru_cache(maxsize=256)
def _headroom(group_id, location, include_limited, start, end, include_mass=True):
    """Group headroom = minimum over its segments, clipped to [start, end). Rows: start, end, failures, headroom, segment."""
    series = {segment: _headroom_segment(group_id, segment, include_limited, include_mass) for segment in _segments(group_id, location)}
    if not series:
        return ()
    bounds = sorted({start, end, *[t for items in series.values() for item in items for t in item[:2] if start < t < end]})
    starts = {segment: [item[0] for item in items] for segment, items in series.items()}
    out = []
    for left, right in zip(bounds, bounds[1:]):
        middle = (left + right) / 2
        worst = None
        for segment, items in series.items():
            position = bisect_right(starts[segment], middle) - 1
            item = items[position]
            if worst is None or item[3] < worst[1] or (item[3] == worst[1] and item[2] > worst[0]):
                worst = (item[2], item[3], segment)
        if out and tuple(out[-1][2:]) == worst and out[-1][1] == left:
            out[-1][1] = right
        else:
            out.append([left, right, *worst])
    return tuple(tuple(item) for item in out)


def _active_groups(location):
    return [group.id for group in RULE_GROUPS if _group_status(group.id)["status"] != "not_testable" and _segments(group.id, location)]


@lru_cache(maxsize=1)
def _group_incidents():
    """Default warnings whose start or end match driver is a member or the rule object of a group."""
    links = query("""SELECT DISTINCT l.incident_id, l.object_key, i.start_utc, i.end_utc, i.max_level
        FROM link_incident_driver l JOIN fact_incident i USING(incident_id)
        WHERE i.is_default AND l.relation IN ('start_match', 'end_match')""")
    out = defaultdict(dict)
    for group in RULE_GROUPS:
        keys = {member["object_key"] for member in _members(group.id)} | set(group.rule_object_keys)
        for link in links:
            if link["object_key"] in keys:
                out[group.id][link["incident_id"]] = (link["start_utc"].timestamp(), link["end_utc"].timestamp(), link["max_level"])
    return out


def _near_miss_days(filters, include_limited, include_mass=False):
    start, end = _period(filters)
    days = set()
    for group_id in HEADROOM_GROUPS:
        if group_id not in _active_groups(filters.location):
            continue
        for left, right, failures, headroom, segment in _hr(group_id, filters.location, include_limited, start, end, include_mass):
            if headroom <= 1 and right - left >= 60:
                days.update(_minute_days(left, right))
    return sorted(days)


def _minute_days(left, right):
    """Local days that contain at least one minute of [left, right)."""
    out = []
    for day in _days(left, right):
        if _overlap(left, right, _midnight(day), _midnight(day + timedelta(days=1))) >= 60:
            out.append(day)
    return out


# ---------------------------------------------------------------- results

def _scope(filters, min_outage=None, systems=None, outage_type=None, include_limited=False, chain=None, include_mass=False, include_maintenance=None):
    location = {"all": "All locations", "T.00": "Station platform", "T.10": "Tube 1", "T.20": "Tube 2",
                "T.81": "North pump cellar", "T.95": "South pump cellar"}[filters.location]
    parts = [f"{filters.date_from:%d %b} to {filters.date_to:%d %b %Y}", location]
    if min_outage is not None:
        minimum = _min_seconds(min_outage)
        parts.append(f"Outages of at least {fmt_duration(minimum)}" + (" (proposal)" if min_outage == "auto" else "") if minimum else "All outage durations")
    if systems:
        parts.append(f"{len(systems)} system{'s' if len(systems) > 1 else ''}")
    if outage_type and outage_type != "all":
        parts.append(f"{outage_type.capitalize()} outages only")
    if include_limited:
        parts.append("Including limited availability")
    if chain is not None:
        parts.append("Outage chains" if chain else "Outage segments")
    parts.append("Mass events included" if include_mass else "Mass events excluded")
    if include_maintenance is not None:
        parts.append("Maintenance mode included" if include_maintenance else "Maintenance mode excluded")
    parts.append("Commissioning included" if filters.include_commissioning else "Operational period")
    parts.append("Local time")
    return " | ".join(parts)


LABELS = {"component": "Component", "system": "System", "class_label": "Component type", "location": "Location",
          "start_local": "Start", "end_local": "End", "end_text": "End", "full_duration_s": "Duration", "clipped_duration_s": "Duration in period",
          "outage_type": "Silent or warned", "rule_groups": "Rule group", "long": "Long (system 90th percentile)",
          "long_fixed": "Longer than 7 days", "repair_day": "Ended on a repair day", "components": "Components with outages",
          "outages": "Outages", "component_days": "Unavailable component-days", "median_s": "Median duration",
          "p90_s": "90th percentile duration", "silent_share_pct": "Silent share", "members": "Members",
          "threshold_text": "Threshold (rule text)", "lowest_headroom": "Lowest headroom reached",
          "time_at_1_s": "Time at headroom 1", "time_at_0_s": "Time at headroom 0 or less", "first_at_1": "First date at headroom 1 or less",
          "related_warnings": "Related warnings", "date": "Date", "outages_ended": "Outages ended", "systems_involved": "Systems involved",
          "days_open": "Days open", "headroom": "Headroom", "rule_group_label": "Rule group", "alert_reason": "Alert reason",
          "minimum": "Minimum outage duration", "basis": "Basis", "failures": "Failures", "share_pct": "Share of time",
          "gap_s": "Gap", "outage_end_local": "Outage end", "restart_local": "Restart", "in_mass_event": "In a system-wide event",
          "duration_s": "Duration", "span_s": "Span", "unavailable_s": "Total unavailable time", "segments": "Segments",
          "mass_event_id": "Event", "systems": "Systems", "label": "Label",
          "pattern": "Pattern", "scheduled": "Scheduled (not counted)", "cascade": "Cascade", "in_maintenance": "In maintenance mode",
          "night_window": "In the night test window (01:00 to 03:00)",
          "headroom_band": "Margin", "headroom_text": "Headroom of the rule group", "lowest_headroom_text": "Lowest headroom in the 7 days before", "rule_text": "Rule text", "status": "Status", "segment": "Segment"}
FORMATS = {"days_open": "duration_d", "component_days": "number", "headroom": "number", "lowest_headroom": "number",
           "first_at_1": "timestamp", "date": "timestamp"}


def _result(id, title, filters, data=None, *, headline=None, n=None, caveats=None, hint=None, scope=None, tables=None):
    records = json_safe(data or [])
    names = list(records[0]) if records else []
    columns = [Column(name=name, label_en=LABELS.get(name, name.replace("_", " ").capitalize()),
                      unit="percent" if name.endswith("_pct") else "seconds" if name.endswith("_s") else None,
                      format=FORMATS.get(name) or infer_format(name)) for name in names]
    return AnalysisResult(id=id, title=title, data=records, columns=columns,
                          headline=[Metric(**item) for item in (headline or [])], n=len(records) if n is None else n,
                          caveats=caveats or [], provenance={"tables": tables or TABLES,
                              "labels": "Foundation dictionary labels; the round 1 display names for warning-driver systems."},
                          chart_hint={"scope_caption": scope or _scope(filters), "empty_message": EMPTY,
                                      "source_note": f"{SOURCE}, {filters.date_from:%d %B} to {filters.date_to:%d %B %Y}",
                                      **json_safe(hint or {})})


REPAIR_MIN_SPAN_S = DAY
REPAIR_MIN_COUNT = 2


def _repair_ends(filters, include_limited=False):
    """BP-4: ends of outage chains longer than 1 day that end inside the range and outside mass events."""
    from .shared_events import chains, in_mass_event
    start, end = _period(filters)
    return [c for c in chains(include_limited) if not c["ongoing"] and c["full_s"] > REPAIR_MIN_SPAN_S and start <= c["end"] < end
            and not in_mass_event(c["end"]) and (filters.location == "all" or c["location_code"] == filters.location)]


def _repair_threshold(filters, include_limited=False):
    start, end = _period(filters)
    days = [day for day in _days(start, end)]
    ends = _repair_ends(filters, include_limited)
    counts = Counter(_local(c["end"]).date() for c in ends)
    values = [counts.get(day, 0) for day in days]
    threshold = _quantile(values, 0.95) if values else None
    repair = {day for day, count in counts.items() if threshold is not None and count > threshold and count >= REPAIR_MIN_COUNT}
    return threshold, counts, days, repair, ends


def _catalogue_rows(rows, filters, include_limited=False):
    _, _, _, repair, _ = _repair_threshold(filters, include_limited)
    out = []
    for row in rows:
        out.append({"component": row["component"], "system": row["system"], "class_label": row["class_label"], "location": row["location"],
                    "start_local": _local(row["start"]), "end_local": None if row["ongoing"] else _local(row["end"]),
                    "end_text": "ongoing" if row["ongoing"] else _local(row["end"]).strftime("%Y-%m-%d %H:%M"),
                    "full_duration_s": row["full_s"], "clipped_duration_s": row["clipped_s"],
                    "outage_type": "warned" if row["warned"] else "silent",
                    "rule_groups": ", ".join(row["groups"]) or "None",
                    "long": row["long"], "long_fixed": row["long_fixed"],
                    "repair_day": (not row["ongoing"]) and row["full_s"] > REPAIR_MIN_SPAN_S and _local(row["end"]).date() in repair,
                    "segments": row.get("segments", 1), "in_mass_event": row.get("in_mass_event", False),
                    "pattern": row.get("pattern", "single"), "scheduled": row.get("scheduled", False),
                    "cascade": row.get("cascade") or "", "in_maintenance": row.get("in_maintenance", False),
                    "night_window": row.get("night_window", False),
                    "ongoing": row["ongoing"], "availability": row["availability"], "p90_fallback": row["p90_fallback"],
                    "system_code": row["system_code"], "object_key": row["object_key"], "episode_id": row["episode_id"]})
    out.sort(key=lambda item: (-item["full_duration_s"], item["object_key"], item["episode_id"]))
    return out


TOPIC = dict(when="Use on the Silent outages page and in the round 2 report.")


@register(id="outage_catalogue", question="Which components were out of service, for how long, and did any warning name them?",
          when_to_use="Use for the outage catalogue (B-T1) and the outage timeline (B-C1).",
          how_to_read="One row per outage (a period when the control system reported a component as not available). Silent means no warning named this component as its trigger; warned means one did. Long means longer than 90% of outages of the same system. Durations are full durations; the 'duration in period' column shows only the part inside the selected dates.",
          outputs="B-T1 rows sorted by duration, with component, system, type, location, local start and end (or ongoing), full and in-period duration, silent or warned, rule group, long flags and repair-day flag.")
def outage_catalogue(filters: Filters, systems: list[str] | None = None, outage_type: OutageType = "all",
                     min_outage: MinOutage = "auto", include_limited: bool = False,
                     chain: bool = True, include_mass: bool = False, include_maintenance: bool = False, include_scheduled: bool = False,
                     top: int | None = None):
    rows = _filtered(filters, *_args(systems, outage_type, min_outage, include_limited, chain, include_mass, include_maintenance, include_scheduled))
    data = _catalogue_rows(rows, filters, include_limited)
    scheduled_n = len(_filtered(filters, *_args(systems, outage_type, min_outage, include_limited, chain, include_mass, include_maintenance, True))) - len(
        _filtered(filters, *_args(systems, outage_type, min_outage, include_limited, chain, include_mass, include_maintenance, False)))
    totals = defaultdict(float)
    for row in data:
        totals[row["object_key"]] += row["clipped_duration_s"]
    ranked = sorted(totals, key=lambda key: (-totals[key], key))
    shown = ranked[:top] if top else ranked if systems else ranked[:40]
    longest = max((row for row in data if row["outage_type"] == "silent"), key=lambda row: row["clipped_duration_s"], default=None)
    title = (f"Some components were out for months without a warning: {longest['component']} for {fmt_duration(longest['full_duration_s'])}"
             if longest and longest["clipped_duration_s"] >= 30 * DAY else
             f"{len(data)} outages on {len(totals)} components" if data else EMPTY)
    return _result("outage_catalogue", title, filters, data, n=len(data),
                   scope=_scope(filters, min_outage, systems, outage_type, include_limited, chain, include_mass, include_maintenance),
                   headline=[dict(id="CP-6-scheduled", label="Scheduled outages (planned switch-offs, not counted)", value=scheduled_n, unit="outages")],
                   hint={"chart_components": shown, "components_total": len(totals), "top_n": top or (None if systems else 40),
                         "scheduled_not_counted": scheduled_n, "include_scheduled": include_scheduled},
                   caveats=["An outage is a logged 'not available' state; it is not proof of a physical failure.",
                            "Ongoing outages have no logged end and are treated as open until the end of the observation period (28 October 00:00).",
                            "Outages that started before the selected range are included with their full duration; the in-period column is clipped."])


@register(id="outage_kpis", question="How much unavailability was there, and how much of it was silent?",
          when_to_use="Use for the Silent outages overview KPIs (B-K1 to B-K6).",
          how_to_read="Component-days add up the time each component was unavailable inside the selected dates. A near-miss day is a day on which a multi-component safety rule was one failure (or less) away from a warning for at least a minute. Full margin means no component of the counted rule groups was unavailable.",
          outputs="Metrics B-K1 to B-K6 with the longest silent outage's component name.")
def outage_kpis(filters: Filters, systems: list[str] | None = None, outage_type: OutageType = "all",
                min_outage: MinOutage = "auto", include_limited: bool = False,
                     chain: bool = True, include_mass: bool = False, include_maintenance: bool = False):
    rows = _filtered(filters, *_args(systems, outage_type, min_outage, include_limited, chain, include_mass, include_maintenance))
    start, end = _period(filters)
    silent = [row for row in rows if not row["warned"]]
    longest = max(silent, key=lambda row: row["clipped_s"], default=None)
    longest_full = max(silent, key=lambda row: row["full_s"], default=None)
    near = _near_miss_days(filters, include_limited, include_mass)
    full_margin = None
    groups = [group for group in COUNT_GROUPS if group in _active_groups(filters.location)]
    usable = _usable_seconds(start, end, include_mass)
    if groups and usable > 0:
        busy = _union([(left, right) for group in groups
                       for left, right, failures, *_ in _hr(group, filters.location, include_limited, start, end, include_mass) if failures > 0])
        full_margin = (1 - sum(right - left for left, right in busy) / usable) * 100
    values = {"components": len({row["object_key"] for row in rows}),
              "component_days": sum(row["clipped_s"] for row in rows) / DAY,
              "silent_over_7_days": sum(row["full_s"] > LONG_FIXED_S for row in silent),
              "longest_silent_s": longest["clipped_s"] if longest else None,
              "longest_silent_component": longest["component"] if longest else None,
              "near_miss_days": len(near), "full_margin_pct": full_margin, "outages": len(rows)}
    # Production headline (B-K4-full): kept out of the data row so the EDA output is unchanged.
    full = {"longest_silent_full_s": longest_full["full_s"] if longest_full else None,
            "longest_silent_full_component": longest_full["component"] if longest_full else None,
            "longest_silent_full_ongoing": bool(longest_full.get("ongoing")) if longest_full else None}
    headline = [("B-K1", "Components with an outage", "components", "components"),
                ("B-K2", "Unavailable component-days", "component_days", None),
                ("B-K3", "Silent outages longer than 7 days", "silent_over_7_days", "outages"),
                ("B-K4", "Longest silent outage (time inside the selected dates)", "longest_silent_s", "seconds"),
                ("B-K5", "Near-miss days", "near_miss_days", "days"),
                ("B-K6", "Time with full margin", "full_margin_pct", "percent")]
    return _result("outage_kpis", f"{values['components']} components were unavailable for {values['component_days']:,.1f} component-days" if rows else EMPTY,
                   filters, [values], n=len(rows), scope=_scope(filters, min_outage, systems, outage_type, include_limited, chain, include_mass, include_maintenance),
                   headline=[dict(id=i, label=label, value=values[key], unit=unit) for i, label, key, unit in headline]
                   + [dict(id="B-K4-full", label="Longest silent outage (full duration, marked ongoing when it has not ended)",
                           value=full["longest_silent_full_s"], unit="seconds")],
                   hint={"near_miss_dates": [day.isoformat() for day in near], "full_margin_groups": groups,
                         "longest_silent_component": values["longest_silent_component"],
                         "longest_silent_full_component": full["longest_silent_full_component"],
                         "longest_silent_full_ongoing": full["longest_silent_full_ongoing"]},
                   caveats=["Near-miss days and full margin use the rule groups' own members, independent of the system, type and minimum filters.",
                            "Outages are counted as chains (repeats within the chaining gap form one outage) unless segments are chosen; mass events are excluded unless included.",
                            "Full margin covers the count rules (tube 1 and tube 2 ventilation, smoke hatches)."])


@register(id="outage_backlog", question="How many components were unavailable at the same time, day by day?",
          when_to_use="Use for the daily backlog chart (B-C2).",
          how_to_read="Each value is the average number of components unavailable during that local day, split by system. The area under the curve equals the unavailable component-days KPI. The dotted line counts silent outages only.",
          outputs="One row per local day and system with average unavailable components, component-days and the silent-only average.")
def outage_backlog(filters: Filters, systems: list[str] | None = None, outage_type: OutageType = "all",
                   min_outage: MinOutage = "auto", include_limited: bool = False,
                     chain: bool = True, include_mass: bool = False, include_maintenance: bool = False):
    rows = _filtered(filters, *_args(systems, outage_type, min_outage, include_limited, chain, include_mass, include_maintenance))
    start, end = _period(filters)
    cells = defaultdict(lambda: [0.0, 0.0])
    labels = {}
    for row in rows:
        labels[row["system_code"]] = row["system"]
        # Chains count only their unavailable segments (gaps between segments are available time).
        for left, right in row.get("segment_spans") or [(row["start"], row["end"])]:
            left, right = max(left, start), min(right, end)
            if right <= left:
                continue
            for day in _days(left, right):
                seconds = _overlap(left, right, _midnight(day), _midnight(day + timedelta(days=1)))
                cells[(day, row["system_code"])][0] += seconds
                if not row["warned"]:
                    cells[(day, row["system_code"])][1] += seconds
    data = []
    for (day, code), (seconds, silent) in sorted(cells.items()):
        length = min(_midnight(day + timedelta(days=1)), end) - max(_midnight(day), start)
        data.append({"date": day, "system_code": code, "system": labels[code], "avg_unavailable": seconds / length,
                     "silent_avg_unavailable": silent / length, "component_days": seconds / DAY})
    peak = max(data, key=lambda r: r["avg_unavailable"], default=None)
    return _result("outage_backlog", (f"On the worst day {peak['system']} had {peak['avg_unavailable']:.1f} components unavailable on average ({peak['date']})" if peak else EMPTY), filters, data, n=len(rows),
                   scope=_scope(filters, min_outage, systems, outage_type, include_limited, chain, include_mass, include_maintenance),
                   hint={"area_component_days": sum(r["component_days"] for r in data)},
                   caveats=["Days at the edge of the selected range use only the part inside the range as the day length."])


@register(id="system_outage_summary", question="Which systems had the most outages and unavailable time, and how much of it was silent?",
          when_to_use="Use for the system summary table (B-T3).",
          how_to_read="Durations are full outage durations. Component-days are clipped to the selected dates. Silent share is the share of the system's outages that no warning named.",
          outputs="B-T3 rows per system plus a total row: components, outages, component-days, median and 90th percentile duration, silent share.")
def system_outage_summary(filters: Filters, systems: list[str] | None = None, outage_type: OutageType = "all",
                          min_outage: MinOutage = "auto", include_limited: bool = False,
                     chain: bool = True, include_mass: bool = False, include_maintenance: bool = False):
    rows = _filtered(filters, *_args(systems, outage_type, min_outage, include_limited, chain, include_mass, include_maintenance))
    groups = defaultdict(list)
    for row in rows:
        groups[(row["system_code"], row["system"])].append(row)
    data = []
    for (code, label), items in groups.items():
        durations = [row["full_s"] for row in items]
        data.append({"system_code": code, "system": label, "components": len({row["object_key"] for row in items}),
                     "outages": len(items), "component_days": sum(row["clipped_s"] for row in items) / DAY,
                     "median_s": median(durations), "p90_s": _quantile(durations, 0.9),
                     "silent_share_pct": sum(not row["warned"] for row in items) / len(items) * 100})
    data.sort(key=lambda row: (-row["component_days"], row["system"]))
    if rows:
        durations = [row["full_s"] for row in rows]
        data.append({"system_code": "all", "system": "All systems", "components": len({row["object_key"] for row in rows}),
                     "outages": len(rows), "component_days": sum(row["clipped_s"] for row in rows) / DAY,
                     "median_s": median(durations), "p90_s": _quantile(durations, 0.9),
                     "silent_share_pct": sum(not row["warned"] for row in rows) / len(rows) * 100})
    return _result("system_outage_summary", f"{data[0]['system']} accounts for the most unavailable time" if data else EMPTY,
                   filters, data, n=len(rows), scope=_scope(filters, min_outage, systems, outage_type, include_limited, chain, include_mass, include_maintenance),
                   caveats=[f"{row['system']}: n = {row['outages']}; small samples may be unstable." for row in data if row["outages"] < 5])


@register(id="rule_groups", question="Which safety rules need several failures before they warn, and which components count for each?",
          when_to_use="Use to show the rule-group configuration, its evidence and resolved members.",
          how_to_read="Each rule group is one of ProRail's safety rules (from the IW-OAW workbook, ProRail's list of safety rules and their thresholds) that only raises a repair warning (repair within 36 hours) when several components fail together. Thresholds are copied from the workbook and never tuned. Status 'not testable' means the data cannot show the rule's condition.",
          outputs="One row per group member, plus a per-group summary in the hint: rule ids and text, threshold, type, member count, status and resolution evidence.")
def rule_groups(filters: Filters):
    data, summary = [], []
    for group in RULE_GROUPS:
        status = _group_status(group.id)
        members = _members(group.id)
        summary.append({"rule_group": group.id, "rule_group_label": group.label, "rule_type": group.rule_type,
                        "threshold": group.threshold, "threshold_text": group.threshold_text,
                        "second_threshold": group.second_threshold, "rule_ids": ", ".join(group.rule_ids),
                        "rule_text": status["rule_text"], "members": len(members), "status": status["status"],
                        "evidence": " ".join(status["evidence"])})
        for index, member in enumerate(members, 1):
            data.append({"rule_group": group.id, "rule_group_label": group.label, "segment": member["segment"],
                         "position": index, "component": member["component"], "kilometre": member["km"],
                         "object_key": member["object_key"]})
    return _result("rule_groups", f"{len(RULE_GROUPS)} rule groups with {len(data)} members", filters, data,
                   n=len(RULE_GROUPS), hint={"groups": summary}, tables=["dim_object", "dim_rule"])


def _headroom_rows(group_ids, filters, include_limited, include_mass=False):
    start, end = _period(filters)
    rows = []
    for group_id in group_ids:
        for left, right, failures, headroom, segment in _hr(group_id, filters.location, include_limited, start, end, include_mass):
            rows.append({"rule_group": group_id, "rule_group_label": GROUPS[group_id].label, "segment": segment,
                         "start_local": _local(left), "end_local": _local(right), "duration_s": right - left,
                         "failures": failures, "headroom": headroom})
    return rows


def _warning_marks(group_ids, filters):
    start, end = _period(filters)
    marks = []
    for group_id in group_ids:
        for incident, (left, right, level) in sorted(_group_incidents().get(group_id, {}).items(), key=lambda item: item[1]):
            if left < end and right > start:
                marks.append({"rule_group": group_id, "start_local": _local(left).isoformat(), "level": level})
    return marks


@register(id="headroom_series", question="How close did each safety rule come to raising a warning over time?",
          when_to_use="Use for the headroom step chart (B-C3) and for comparing rule groups.",
          how_to_read="Headroom is how many more failures it takes before the rule fires. Headroom 1 is a near miss; 0 or below means the rule condition is met. Groups split into segments (tracks, tubes, platforms) show their worst segment. Headroom uses every outage of the members, whatever the outage filters; outages that started in a system-wide event (mass event, such as a power loss) are left out unless included.",
          outputs="Exact intervals per rule group: local start and end, failures, headroom and worst segment; plus warnings tied to each group.")
def headroom_series(filters: Filters, include_limited: bool = False, include_mass: bool = False, only_dipped: bool = False):
    groups = _active_groups(filters.location)
    data = _headroom_rows(groups, filters, include_limited, include_mass)
    lowest = {group: min((row["headroom"] for row in data if row["rule_group"] == group), default=None) for group in groups}
    close = [group for group, value in lowest.items() if value is not None and value <= 1]
    if only_dipped:
        # Production view: only the rule groups that came within one failure of firing (headroom 1 or less).
        all_groups = groups
        groups = [group for group in groups if group in close]
        data = [row for row in data if row["rule_group"] in groups]
        title = (f"{len(groups)} of {len(all_groups)} safety rules came within one failure of a warning" if groups
                 else "No safety rule came within one failure of a warning")
        return _result("headroom_series", title, filters, data, n=len(groups), scope=_scope(filters, include_limited=include_limited, include_mass=include_mass),
                       hint={"groups": [{"rule_group": g, "label": GROUPS[g].label, "threshold": GROUPS[g].threshold,
                                         "rule_type": GROUPS[g].rule_type, "lowest": lowest[g]} for g in groups],
                             "warnings": [m for m in _warning_marks(groups, filters)], "only_dipped": True, "groups_total": len(all_groups)},
                       caveats=["Rule thresholds are ProRail's and are not tuned.",
                                "Only rule groups that reached headroom 1 or less are shown."])
    title = (f"{len(close)} of {len(groups)} safety rules came within one failure of a warning" if close
             else "No safety rule came within one failure of a warning") if data else EMPTY
    return _result("headroom_series", title, filters, data, n=len(groups), scope=_scope(filters, include_limited=include_limited, include_mass=include_mass),
                   hint={"groups": [{"rule_group": g, "label": GROUPS[g].label, "threshold": GROUPS[g].threshold,
                                     "rule_type": GROUPS[g].rule_type, "lowest": lowest[g]} for g in groups],
                         "warnings": _warning_marks(groups, filters)},
                   caveats=["Rule thresholds are ProRail's and are not tuned.",
                            "RG-5a and RG-5b are two readings of the standstill detection rule; RG-6 rests on a stated geometry hypothesis."])


def _band(headroom):
    return "3 or more" if headroom >= 3 else "0 or less (rule met)" if headroom <= 0 else str(headroom)


@register(id="headroom_time_share", question="What share of the time did each safety rule spend at each margin?",
          when_to_use="Use for the stacked margin bars (B-C4).",
          how_to_read="Each bar splits the selected period into time at headroom 3 or more, 2, 1 (near miss) and 0 or less (rule met). Every bar sums to 100%.",
          outputs="One row per rule group and margin band with time and share of time.")
def headroom_time_share(filters: Filters, include_limited: bool = False, include_mass: bool = False):
    groups = _active_groups(filters.location)
    rows = _headroom_rows(groups, filters, include_limited, include_mass)
    data = []
    for group in groups:
        items = [row for row in rows if row["rule_group"] == group]
        total = sum(row["duration_s"] for row in items)
        for band in ("3 or more", "2", "1", "0 or less (rule met)"):
            seconds = sum(row["duration_s"] for row in items if _band(row["headroom"]) == band)
            data.append({"rule_group": group, "rule_group_label": GROUPS[group].label, "headroom_band": band,
                         "time_s": seconds, "share_pct": seconds / total * 100 if total else 0})
    worst = max(groups, key=lambda g: sum(r["share_pct"] for r in data if r["rule_group"] == g and r["headroom_band"] in ("1", "0 or less (rule met)")), default=None)
    title = f"{GROUPS[worst].label} spent the most time one failure or less from a warning" if worst and any(
        r["share_pct"] > 0 for r in data if r["headroom_band"] in ("1", "0 or less (rule met)")) else ("Time spent at each safety margin" if data else EMPTY)
    return _result("headroom_time_share", title, filters, data, n=len(groups), scope=_scope(filters, include_limited=include_limited, include_mass=include_mass))


@register(id="rule_summary", question="For each safety rule, what was the lowest margin and how long was it a near miss?",
          when_to_use="Use for the rule summary table (B-T2).",
          how_to_read="Lowest headroom is the fewest further failures needed at any moment. Time at headroom 1 is near-miss time; time at 0 or less is time the rule condition was met. Related warnings are warnings whose trigger component belongs to the group.",
          outputs="B-T2 rows per rule group: members, threshold with rule text, lowest headroom, time at 1, time at 0 or less, first date at 1 or less, related warnings, status.")
def rule_summary(filters: Filters, include_limited: bool = False, include_mass: bool = False):
    start, end = _period(filters)
    data = []
    for group in RULE_GROUPS:
        status = _group_status(group.id)
        rows = _headroom_rows([group.id], filters, include_limited, include_mass) if status["status"] != "not_testable" else []
        first = min((row["start_local"] for row in rows if row["headroom"] <= 1), default=None)
        related = [i for i, (left, right, _) in _group_incidents().get(group.id, {}).items() if left < end and right > start]
        data.append({"rule_group": group.id, "rule_group_label": group.label, "members": len(_members(group.id)),
                     "threshold_text": f"{group.threshold_text} (workbook {', '.join(group.rule_ids)})",
                     "lowest_headroom": min((row["headroom"] for row in rows), default=None),
                     "time_at_1_s": sum(row["duration_s"] for row in rows if row["headroom"] == 1),
                     "time_at_0_s": sum(row["duration_s"] for row in rows if row["headroom"] <= 0),
                     "first_at_1": first, "related_warnings": len(related), "status": status["status"].replace("_", " ")})
    reached = [row for row in data if row["lowest_headroom"] is not None and row["lowest_headroom"] <= 1]
    return _result("rule_summary", f"{len(reached)} rule groups reached headroom 1 or less" if data else EMPTY, filters, data,
                   n=len(data), scope=_scope(filters, include_limited=include_limited, include_mass=include_mass))


@register(id="outage_durations", question="How long do outages last, and where is the natural cut-off between flickers and real outages?",
          when_to_use="Use for the duration histogram (B-C5) and to understand the proposed minimum outage duration.",
          how_to_read="Durations are on a logarithmic axis. Many outages last seconds (flickers). The proposed minimum is the first dip in the duration density after the flicker peak, rounded to a readable value. Dashed lines mark candidate cut-offs and per-system 90th percentiles.",
          outputs="Histogram bins of full outage durations under the current filters without the minimum, plus the density curve, proposal and 90th percentiles in the hint.")
def outage_durations(filters: Filters, systems: list[str] | None = None, outage_type: OutageType = "all", include_limited: bool = False,
                     chain: bool = True, include_mass: bool = False, include_maintenance: bool = False):
    rows = _filtered(filters, *_args(systems, outage_type, "0", include_limited, chain, include_mass, include_maintenance))
    edges = np.logspace(-1, 7.2, 42)
    counts, _ = np.histogram(np.clip([row["full_s"] for row in rows], 0.1, None), bins=edges) if rows else (np.zeros(41), edges)
    data = [{"bin_left_s": float(edges[i]), "bin_right_s": float(edges[i + 1]), "outages": int(counts[i])} for i in range(len(counts)) if counts[i]]
    proposal = _proposal()
    p90 = [{"system_code": code, "p90_s": item["p90_s"], "n": item["n"], "fallback": item["fallback"]}
           for code, item in sorted(_system_p90(chain).items()) if code != "_overall" and (not systems or code in systems)]
    return _result("outage_durations", f"Most outages are flickers of seconds; the proposed minimum is {fmt_duration(proposal['proposal_s'])}" if rows else EMPTY,
                   filters, data, n=len(rows), scope=_scope(filters, None, systems, outage_type, include_limited, chain, include_mass, include_maintenance),
                   hint={"proposal_s": proposal["proposal_s"], "valley_s": proposal.get("valley_s"), "basis": proposal["basis"],
                         "curve": proposal["curve"], "cutoffs_s": [60, 3600, 86400, 604800], "p90": p90,
                         "overall_p90_s": _system_p90(chain)["_overall"]["p90_s"]},
                   caveats=["The proposal is computed on closed outages that started in the operational period (8 June to 27 October)."])


@register(id="threshold_sensitivity", question="How do outage counts change with the minimum outage duration, and what is the data-driven proposal?",
          when_to_use="Use for the threshold sensitivity table (B-T6) and the proposed cut-offs (B-S1).",
          how_to_read="Each row applies one minimum outage duration to the current filters. The proposal row uses the data-driven minimum. Its basis explains how it was derived. These are analysis choices, not ProRail rules.",
          outputs="B-T6 rows: minimum, outages, components and component-days; headline proposals with their basis (minimum duration, long-outage percentile).")
def threshold_sensitivity(filters: Filters, systems: list[str] | None = None, outage_type: OutageType = "all", include_limited: bool = False,
                          chain: bool = True, include_mass: bool = False, include_maintenance: bool = False):
    proposal = _proposal()
    data = []
    for option in ("0", "60", "3600", "86400", "604800", "auto"):
        rows = _filtered(filters, *_args(systems, outage_type, option, include_limited, chain, include_mass, include_maintenance))
        data.append({"minimum": f"{MIN_OUTAGE_LABELS[option]}" + (f": {fmt_duration(proposal['proposal_s'])}" if option == "auto" else ""),
                     "minimum_s": _min_seconds(option), "outages": len(rows), "components": len({r["object_key"] for r in rows}),
                     "component_days": sum(r["clipped_s"] for r in rows) / DAY,
                     "basis": proposal["basis"] if option == "auto" else "Fixed candidate cut-off"})
    p90 = _system_p90(chain)
    fallback = sorted(code for code, item in p90.items() if code != "_overall" and item["fallback"])
    return _result("threshold_sensitivity", f"Proposed minimum outage duration: {fmt_duration(proposal['proposal_s'])} (data-driven)",
                   filters, data, n=proposal["n"], scope=_scope(filters, None, systems, outage_type, include_limited, chain, include_mass, include_maintenance),
                   headline=[dict(id="B-S1-min", label="Proposed minimum outage duration", value=proposal["proposal_s"], unit="seconds"),
                             dict(id="B-S1-valley", label="Density valley", value=proposal.get("valley_s"), unit="seconds"),
                             dict(id="B-S1-n", label="Outages used", value=proposal["n"], unit="outages"),
                             dict(id="B-S1-long", label="Overall 90th percentile (long outage)", value=p90["_overall"]["p90_s"], unit="seconds")],
                   hint={"basis": proposal["basis"], "clear": proposal["clear"], "flicker_peak_s": proposal.get("flicker_peak_s"),
                         "main_peak_s": proposal.get("main_peak_s"), "valley_density_ratio": proposal.get("valley_density_ratio"),
                         "p90": {code: item for code, item in p90.items()}, "p90_fallback_systems": fallback,
                         "long_basis": "Long outage = longer than the 90th percentile of full durations of the same system (outages starting in the operational period, at least the proposed minimum). Systems with fewer than 5 outages use the overall 90th percentile (flagged). A fixed 7-day variant is reported alongside."},
                   caveats=["Proposals are analysis choices derived from the data distribution. ProRail rule thresholds are never changed."])


@register(id="silent_vs_warned", question="Do silent outages last longer than outages that a warning named?",
          when_to_use="Use for the silent against warned comparison (B-C6, B-S3).",
          how_to_read="Each point is one outage's full duration. The Mann-Whitney U test is a rank-based comparison of the two groups; it is indicative only, because outages of one component are not independent and the warned group is small.",
          outputs="One row per outage (type, duration, component, system); headline n, median and 90th percentile per group, U statistic and p-value.")
def silent_vs_warned(filters: Filters, systems: list[str] | None = None, min_outage: MinOutage = "auto", include_limited: bool = False,
                     chain: bool = True, include_mass: bool = False, include_maintenance: bool = False):
    rows = _filtered(filters, *_args(systems, "all", min_outage, include_limited, chain, include_mass, include_maintenance))
    data = [{"outage_type": "warned" if row["warned"] else "silent", "full_duration_s": row["full_s"], "component": row["component"],
             "system": row["system"], "system_code": row["system_code"], "episode_id": row["episode_id"]} for row in rows]
    groups = {kind: [row["full_duration_s"] for row in data if row["outage_type"] == kind] for kind in ("silent", "warned")}
    stats = {kind: {"n": len(values), "median_s": median(values) if values else None, "p90_s": _quantile(values, 0.9)} for kind, values in groups.items()}
    u = p = None
    if groups["silent"] and groups["warned"]:
        u, p = mann_whitney(groups["silent"], groups["warned"])
    missing = [kind for kind in ("silent", "warned") if not groups[kind]]
    if data and missing:
        present = "silent" if missing == ["warned"] else "warned"
        title = f"Only {present} outages in this selection (n = {len(groups[present])}): no comparison is possible"
    elif p is not None and p < 0.05 and stats["silent"]["median_s"] > stats["warned"]["median_s"]:
        title = "Silent outages last longer than warned outages"
    elif p is not None and p < 0.05:
        title = "Silent outages are shorter than warned outages"
    else:
        title = "Silent and warned outages show no clear difference in duration" if data else EMPTY
    caveats = ["Indicative: the warned group is small and outages of the same component are not independent."]
    caveats += [f"{kind.capitalize()} outages: n = {item['n']}; below 5, the comparison is not meaningful." for kind, item in stats.items() if item["n"] < 5]
    return _result("silent_vs_warned", title, filters, data, n=len(data), scope=_scope(filters, min_outage, systems, None, include_limited, chain, include_mass, include_maintenance),
                   headline=[dict(id=f"B-S3-{kind}-{key}", label=f"{kind.capitalize()} outages: {label}", value=item[key], unit=unit)
                             for kind, item in stats.items() for key, label, unit in (("n", "n", "outages"), ("median_s", "median", "seconds"), ("p90_s", "90th percentile", "seconds"))]
                            + [dict(id="B-S3-U", label="Mann-Whitney U", value=u, unit=None), dict(id="B-S3-p", label="p-value (two-sided)", value=p, unit=None)],
                   hint={"stats": stats, "u": u, "p": p}, caveats=caveats)


@register(id="repair_days", question="On which days were many long outages repaired together?",
          when_to_use="Use for the repair-day bar chart (B-C7), the repair-day table (B-T4) and the repair-day statistic (B-S6, BP-4).",
          how_to_read="Bars count outage chains longer than 1 day that ended on each local day outside system-wide events (mass events). A repair day has more such ends than 95% of days in the range and at least 2, which often marks a maintenance visit.",
          outputs="One row per local day: long outages ended, systems involved and the repair-day flag; the 95th percentile threshold in the hint.")
def repair_days(filters: Filters, systems: list[str] | None = None, outage_type: OutageType = "all",
                min_outage: MinOutage = "auto", include_limited: bool = False,
                     chain: bool = True, include_mass: bool = False, include_maintenance: bool = False):
    threshold, counts, days, repair, ends = _repair_threshold(filters, include_limited)
    if systems:
        ends = [c for c in ends if c["system_code"] in systems]
        counts = Counter(_local(c["end"]).date() for c in ends)
    involved = defaultdict(set)
    for chain_row in ends:
        involved[_local(chain_row["end"]).date()].add(chain_row["system"])
    data = [{"date": day, "outages_ended": counts.get(day, 0), "systems_involved": ", ".join(sorted(involved.get(day, ()))),
             "repair_day": day in repair and counts.get(day, 0) > 0} for day in days]
    flagged = [row for row in data if row["repair_day"]]
    title = f"Long outages are often repaired on the same days: {len(flagged)} repair days" if flagged else ("No repair days stand out" if ends else EMPTY)
    return _result("repair_days", title, filters, data if ends else [], n=len(days),
                   scope=_scope(filters, min_outage, systems, outage_type, include_limited, chain, include_mass, include_maintenance),
                   headline=[dict(id="B-S6-threshold", label="Daily ends of long outages, 95th percentile", value=threshold, unit="outages"),
                             dict(id="B-S6-days", label="Repair days", value=len(flagged), unit="days")],
                   hint={"threshold": threshold, "minimum_count": REPAIR_MIN_COUNT},
                   caveats=["Counts outage chains longer than 1 day that end outside system-wide events (BP-4); this replaces the round 2 definition."])


@register(id="rule_group_detail", question="Within one safety rule, which components were out and how did the margin change?",
          when_to_use="Use for the rule-group drill-down (B-C8).",
          how_to_read="The top panel repeats the group's headroom line from the overview. Below, one row per member shows its outages in the selected period on the same time axis.",
          outputs="Rows of kind 'headroom' (same values as B-C3 for this group) and kind 'outage' (one row per member outage, clipped to the period), plus the member list.")
def rule_group_detail(filters: Filters, rule_group: Literal["RG-1", "RG-2", "RG-3", "RG-4", "RG-5a", "RG-5b", "RG-6"] = DEFAULT_GROUP,
                      include_limited: bool = False, include_mass: bool = False):
    status = _group_status(rule_group)
    start, end = _period(filters)
    data = []
    if status["status"] != "not_testable" and _segments(rule_group, filters.location):
        data += [{"kind": "headroom", **row} for row in _headroom_rows([rule_group], filters, include_limited, include_mass)]
    members = [m for m in _members(rule_group) if filters.location == "all" or m["location_code"] == filters.location]
    keys = {member["object_key"]: member for member in members}
    for row in _core(include_limited):
        if row["object_key"] in keys and row["end"] > start and row["start"] < end:
            data.append({"kind": "outage", "rule_group": rule_group, "segment": keys[row["object_key"]]["segment"],
                         "component": row["component"], "start_local": _local(max(row["start"], start)),
                         "end_local": _local(min(row["end"], end)), "duration_s": min(row["end"], end) - max(row["start"], start),
                         "outage_type": "warned" if _warned(row, filters) else "silent", "ongoing": row["ongoing"], "object_key": row["object_key"]})
    group = GROUPS[rule_group]
    return _result("rule_group_detail", (f"{group.label}: {sum(1 for r in data if r['kind'] == 'outage')} member outages across {len({r['object_key'] for r in data if r['kind'] == 'outage'})} of {len(members)} components" if data or members else EMPTY), filters, data,
                   n=len(members), scope=_scope(filters, include_limited=include_limited, include_mass=include_mass),
                   hint={"rule_group": rule_group, "label": group.label, "status": status["status"], "threshold": group.threshold,
                         "members": [m["component"] for m in members], "evidence": status["evidence"]},
                   caveats=([f"Not testable: {status['evidence'][-1]}"] if status["status"] == "not_testable" else []))


def _headroom_at(group_id, location, include_limited, moment):
    items = _headroom(group_id, location, include_limited, OBS_START, OBS_END)
    if not items:
        return None
    index = bisect_right([item[0] for item in items], moment) - 1
    return items[max(index, 0)][3]


@register(id="watchlist", question="What would an inspector have seen on a given date: which outages were open, and which needed attention?",
          when_to_use="Use for the early-warning watchlist (B-T5, B-C9) at a chosen date.",
          how_to_read="All outages open at 00:00 local time on the chosen date. An alert means the component's rule group was one failure or less from a warning, or the outage had been open longer than 90% of its system's outages.",
          outputs="B-T5 rows: component, system, days open, rule group and its headroom, alert flag and reason.")
def watchlist(filters: Filters, as_of: date = date(2026, 8, 1), systems: list[str] | None = None,
              outage_type: OutageType = "all", min_outage: MinOutage = "auto", include_limited: bool = False,
                     chain: bool = True, include_mass: bool = False, include_maintenance: bool = False):
    moment = _midnight(as_of)
    minimum = _min_seconds(min_outage)
    data = []
    from .shared_events import is_scheduled_segment, maintenance_related, mass_related
    for row in _source(include_limited, chain):
        if not (row["start"] <= moment < row["end"]) or moment - row["start"] < minimum:
            continue
        if not include_mass and mass_related(row["start"], row["end"], row["ongoing"]):
            continue
        if not include_maintenance and maintenance_related(row["start"], row["end"], row["location_code"], row["ongoing"]):
            continue
        if is_scheduled_segment(row["episode_id"]):
            continue
        if filters.location != "all" and row["location_code"] != filters.location:
            continue
        if systems and row["system_code"] not in systems:
            continue
        if outage_type != "all" and (outage_type == "warned") != _warned(row, filters):
            continue
        open_s = moment - row["start"]
        p90 = _p90_of(row["system_code"], chain)
        heads = {g: _headroom_at(g, "all", include_limited, moment) for g in row["groups"] if g in HEADROOM_GROUPS}
        heads = {g: h for g, h in heads.items() if h is not None}
        reasons = []
        if open_s > p90["p90_s"]:
            reasons.append(f"Open longer than 90% of {row['system']} outages ({fmt_duration(p90['p90_s'])})")
        close = [g for g, h in heads.items() if h <= 1]
        if close:
            reasons.append(f"{', '.join(GROUPS[g].label for g in close)} at headroom {min(heads[g] for g in close)}")
        data.append({"component": row["component"], "system": row["system"], "days_open": open_s / DAY,
                     "rule_group_label": ", ".join(GROUPS[g].label for g in row["groups"]) or "None",
                     "headroom": min(heads.values()) if heads else None,
                     "headroom_text": str(min(heads.values())) if heads else "No rule group", "alert": bool(reasons),
                     "alert_reason": "; ".join(reasons) or "No alert", "start_local": _local(row["start"]),
                     "outage_type": "warned" if _warned(row, filters) else "silent",
                     "system_code": row["system_code"], "object_key": row["object_key"], "episode_id": row["episode_id"]})
    data.sort(key=lambda r: (not r["alert"], -r["days_open"], r["object_key"]))
    alerts = sum(row["alert"] for row in data)
    return _result("watchlist", f"What an inspector would have seen on {as_of.day} {as_of:%B %Y}: {len(data)} open outages, {alerts} alerts" if data else EMPTY,
                   filters, data, n=len(data),
                   scope=f"As of {as_of:%d %b %Y} 00:00 | " + _scope(filters, min_outage, systems, outage_type, include_limited, chain, include_mass, include_maintenance).split(" | ", 1)[1],
                   hint={"as_of": as_of.isoformat(), "alerts": alerts},
                   caveats=["The watchlist uses the full outage history up to the chosen date; the date range filter does not apply."])


@register(id="rule_check", question="Does our headroom calculation agree with the warnings the control system actually raised?",
          when_to_use="Use to validate the headroom logic against the logged warnings (B-S4).",
          how_to_read="For each rule group: minutes our calculation says the rule condition was met (headroom 0 or less), minutes the control system showed a warning triggered by a member or by the group's rule object (the control-system object that stands for the whole group, for example a tube's ventilation system), and the overlap. Differences point at members, timing or definitions to check.",
          outputs="One row per rule group: our minutes, indicator minutes, both, ours only, indicator only.")
def rule_check(filters: Filters, include_limited: bool = False, include_mass: bool = False):
    start, end = _period(filters)
    data = []
    for group_id in _active_groups(filters.location):
        from .shared_events import in_mass_event
        ours = _union([(left, right) for left, right, failures, headroom, _ in _hr(group_id, filters.location, include_limited, start, end, include_mass) if headroom <= 0])
        indicator = _union([(max(left, start), min(right, end)) for left, right, _ in _group_incidents().get(group_id, {}).values()
                            if left < end and right > start and (include_mass or not in_mass_event(left))])
        both = sum(_overlap(a, b, c, d) for a, b in ours for c, d in indicator)
        ours_total = sum(b - a for a, b in ours)
        ind_total = sum(b - a for a, b in indicator)
        data.append({"rule_group": group_id, "rule_group_label": GROUPS[group_id].label, "ours_min": ours_total / 60,
                     "indicator_min": ind_total / 60, "both_min": both / 60, "ours_only_min": (ours_total - both) / 60,
                     "indicator_only_min": (ind_total - both) / 60})
    return _result("rule_check", "Our rule conditions compared with logged warnings" if data else EMPTY, filters, data, n=len(data),
                   scope=_scope(filters, include_limited=include_limited, include_mass=include_mass),
                   caveats=["Indicator minutes count any default-merge warning (repair level or higher) whose start or end matched a member or the group's rule object."])


@register(id="watchlist_evaluation", question="How often would the watchlist have raised an alert, and what did the margins look like before real warnings?",
          when_to_use="Use to judge the watchlist's alert burden and its relation to Topic A warnings (B-S5).",
          how_to_read="An alert day has at least one minute with a rule group at headroom 1 or less, or an outage open longer than its system's 90th percentile. Alert burden is the share of days in the range with an alert. For each warning, the lowest headroom of its related rule groups in the 7 days before is shown.",
          outputs="Rows of kind 'warning' (one per Topic A warning with related groups and lowest prior headroom) and headline alert days, operational days and alert burden.")
def watchlist_evaluation(filters: Filters, include_limited: bool = False, include_mass: bool = False):
    from .topic_a import _warnings
    start, end = _period(filters)
    headroom_days = set(_near_miss_days(filters, include_limited, include_mass))
    long_days = set()
    for row in _core(include_limited):
        threshold = _p90_of(row["system_code"])["p90_s"]
        if row["full_s"] > threshold and row["end"] > start:
            begin = max(row["start"] + threshold, start)
            if begin < min(row["end"], end):
                long_days.update(_minute_days(begin, min(row["end"], end)))
    alert_days = headroom_days | long_days
    days = _days(start, end) if end > start else []
    data = []
    for warning in _warnings(filters):
        moment = warning["start_utc"].timestamp()
        related = [g for g in HEADROOM_GROUPS if warning["incident_id"] in _group_incidents().get(g, {})]
        lowest = {g: min((item[3] for item in _headroom(g, "all", include_limited, max(moment - 7 * DAY, OBS_START), moment)), default=None) for g in related}
        data.append({"kind": "warning", "start_local": warning["start_local"], "driver_system": warning["driver_system"],
                     "related_groups": ", ".join(GROUPS[g].label for g in related) or "No related rule group",
                     "lowest_headroom_7d": min((v for v in lowest.values() if v is not None), default=None),
                     "lowest_headroom_text": str(min((v for v in lowest.values() if v is not None), default="No related rule group")),
                     "incident_id": warning["incident_id"]})
    burden = len(alert_days & set(days)) / len(days) * 100 if days else None
    return _result("watchlist_evaluation", f"An alert on {burden:.1f}% of days" if burden is not None else EMPTY, filters, data,
                   n=len(days), scope=_scope(filters, include_limited=include_limited, include_mass=include_mass),
                   headline=[dict(id="B-S5-alert-days", label="Alert days", value=len(alert_days & set(days)), unit="days"),
                             dict(id="B-S5-days", label="Days in range", value=len(days), unit="days"),
                             dict(id="B-S5-burden", label="Alert burden", value=burden, unit="percent"),
                             dict(id="B-S5-headroom-days", label="Days with a rule group at headroom 1 or less", value=len(headroom_days & set(days)), unit="days"),
                             dict(id="B-S5-long-days", label="Days with an outage open longer than its system's 90th percentile", value=len(long_days & set(days)), unit="days"),
                             dict(id="B-S5-warnings", label="Topic A warnings evaluated", value=len(data), unit="warnings")],
                   hint={"alert_dates": sorted(day.isoformat() for day in alert_days & set(days))},
                   caveats=["Indicative retrospective evaluation; alerts were not tuned against the warnings."])


WARM_CALLS = [("system_outage_summary", {"min_outage": "0"}), ("outage_kpis", {}), ("outage_catalogue", {}), ("outage_backlog", {}), ("system_outage_summary", {}),
              ("headroom_series", {}), ("headroom_time_share", {}), ("rule_summary", {}), ("outage_durations", {}),
              ("threshold_sensitivity", {}), ("silent_vs_warned", {}), ("repair_days", {}), ("rule_group_detail", {}),
              ("watchlist", {}), ("rule_check", {}), ("watchlist_evaluation", {}), ("rule_groups", {})]
