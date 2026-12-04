"""Shared event logic for Topics B and C: mass events (BP-1), outage chains (BP-2) and relapses (BP-3).

A mass event (system-wide event) is a short period in which many components across several systems
start an outage or fault at once, for example a power loss. Outages of the same component that follow
each other within the data-driven chaining gap form one chain; a restart soon after an end is a relapse.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

import numpy as np

from ..cache import disk_cached
from ..db import query
from ..filters import Filters
from ..format import fmt_duration
from ..registry import register
from ..stats import kde_valley
from . import topic_b as b

LOCAL = ZoneInfo("Europe/Amsterdam")
MASS_MIN_COMPONENTS = 10
MASS_MIN_SYSTEMS = 3
MASS_MERGE_S = 600
MASS_MARGIN_S = 120
CHAIN_FALLBACK_S = 3600
RELAPSE_FALLBACK_S = 86400
READABLE_GAPS = (60, 120, 300, 600, 900, 1800, 3600, 7200)
READABLE_WINDOWS = (3600, 6 * 3600, 12 * 3600, 86400, 2 * 86400, 3 * 86400, 7 * 86400)
RELAPSE_OPTIONS = ("auto", "3600", "86400", "604800")
TABLES = ["fact_episode", "dim_object", "dim_label"]


def _local(epoch):
    return datetime.fromtimestamp(epoch, LOCAL)


# ---------------------------------------------------------------- BP-1 mass events

@lru_cache(maxsize=1)
@disk_cached
def _minutes():
    """Per minute: distinct components (and their systems) starting an unavailable or fault episode."""
    return query("""SELECT epoch(date_trunc('minute', e.start_utc)) AS minute,
            list(DISTINCT e.object_key) AS objects, list(DISTINCT o.system_code) AS systems
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.is_primary_for_analysis AND e.family_group IN ('component_unavailable', 'storing')
        GROUP BY 1 ORDER BY 1""")


@lru_cache(maxsize=1)
@disk_cached
def mass_event_windows():
    """Data-driven threshold and merged mass-event windows (all periods)."""
    rows = _minutes()
    op_minutes = int((b.OBS_END - b.OP_START) // 60)
    counts = np.zeros(op_minutes)
    for row in rows:
        index = int((row["minute"] - b.OP_START) // 60)
        if 0 <= index < op_minutes:
            counts[index] = len(row["objects"])
    p999 = float(np.quantile(counts, 0.999))
    threshold = max(MASS_MIN_COMPONENTS, int(np.ceil(p999)))
    qualifying = [row for row in rows if len(row["objects"]) >= threshold and len(row["systems"]) >= MASS_MIN_SYSTEMS]
    windows = []
    for row in qualifying:
        start, end = row["minute"], row["minute"] + 60
        if windows and start - windows[-1]["end"] < MASS_MERGE_S:
            current = windows[-1]
            current["end"] = end
            current["objects"].update(row["objects"])
            current["systems"].update(row["systems"])
        else:
            windows.append({"start": start, "end": end, "objects": set(row["objects"]), "systems": set(row["systems"])})
    for index, window in enumerate(windows, 1):
        window["id"] = f"ME-{index:02d}"
        window.update(_window_label(window))
    basis = (f"N = max({MASS_MIN_COMPONENTS}, 99.9th percentile of components starting an outage or fault per minute over all "
             f"{op_minutes:,} operational minutes) = {threshold} (99.9th percentile {p999:.1f}); at least {MASS_MIN_SYSTEMS} systems; "
             f"minutes less than {MASS_MERGE_S // 60} minutes apart are merged.")
    return {"threshold": threshold, "p999": p999, "basis": basis, "windows": windows,
            "starts": [w["start"] - MASS_MARGIN_S for w in windows], "intervals": [(w["start"], w["end"]) for w in windows]}


# ---------------------------------------------------------------- CP-4 mass-event labels

CONTROL_WIDE_SYSTEMS = 20
CONTROL_WIDE_SHARE = 0.5
POWER_FIRST_SHARE = 0.10


@lru_cache(maxsize=1)
@disk_cached
def _observed_per_day():
    """Distinct components with any primary logbook event per local day."""
    return query("""SELECT CAST(timezone('Europe/Amsterdam', ts_utc) AS DATE) AS day, count(DISTINCT object_key) AS components
        FROM fact_event WHERE stream = 'logbook' AND is_primary_for_analysis GROUP BY 1""")


@lru_cache(maxsize=1)
@disk_cached
def _window_starts():
    """Every unavailable or fault start (with system and class), ordered, for the label of each window."""
    return query("""SELECT epoch(e.start_utc) AS ts, e.object_key, o.system_code, o.object_class
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.is_primary_for_analysis AND e.family_group IN ('component_unavailable', 'storing')
        ORDER BY e.start_utc, e.object_key""")


def _window_label(window):
    """CP-4: control-system-wide (at least 20 systems or half the components observed that day), power-related
    (energy or UPS components among the first 10% of starts), otherwise unknown. All labels are hypotheses."""
    day = _local(window["start"]).date()
    observed = next((r["components"] for r in _observed_per_day() if r["day"] == day), None)
    share = len(window["objects"]) / observed if observed else 0.0
    starts = [r for r in _window_starts() if window["start"] - MASS_MARGIN_S <= r["ts"] <= window["end"] + MASS_MARGIN_S]
    first = starts[:max(1, int(np.ceil(len(starts) * POWER_FIRST_SHARE)))]
    power = [r["system_code"] for r in first if str(r["system_code"]).startswith("E") or r["object_class"] == "ups"]
    if len(window["systems"]) >= CONTROL_WIDE_SYSTEMS or share >= CONTROL_WIDE_SHARE:
        label = "control-system-wide (hypothesis)"
        basis = (f"{len(window['systems'])} systems (rule: at least {CONTROL_WIDE_SYSTEMS}) and {len(window['objects'])} of {observed or 0} components "
                 f"observed that day ({share * 100:.1f}%; rule: at least {CONTROL_WIDE_SHARE * 100:.0f}%).")
    elif power:
        label = "power-related (hypothesis)"
        basis = (f"{len(power)} of the first {len(first)} starts (first 10%) are energy or UPS components ({', '.join(sorted(set(power)))}); "
                 f"{len(window['systems'])} systems, {share * 100:.1f}% of the components observed that day.")
    else:
        label = "unknown"
        basis = (f"{len(window['systems'])} systems, {share * 100:.1f}% of the components observed that day, and no energy or UPS "
                 f"component among the first {len(first)} starts.")
    return {"label": label, "label_basis": basis, "observed_components": observed, "observed_share": share}


def in_mass_event(moment):
    """True when a start time falls in a mass-event window (plus or minus 2 minutes)."""
    data = mass_event_windows()
    index = bisect_right(data["starts"], moment) - 1
    if index < 0:
        return False
    window = data["windows"][index]
    return window["start"] - MASS_MARGIN_S <= moment <= window["end"] + MASS_MARGIN_S


def mask_intervals(items, include_mass):
    """Remove mass-event time from interval tuples (start, end, *rest); returns new tuples."""
    if include_mass:
        return list(items)
    windows = mass_event_windows()["intervals"]
    out = []
    for item in items:
        parts = [(item[0], item[1])]
        for left, right in windows:
            if right <= item[0] or left >= item[1]:
                continue
            next_parts = []
            for a, c in parts:
                if right <= a or left >= c:
                    next_parts.append((a, c))
                    continue
                if left > a:
                    next_parts.append((a, left))
                if right < c:
                    next_parts.append((right, c))
            parts = next_parts
        out.extend((a, c, *item[2:]) for a, c in parts if c > a)
    return out


def mass_time(start, end):
    """Seconds of [start, end) covered by mass-event windows."""
    return sum(max(0.0, min(right, end) - max(left, start)) for left, right in mass_event_windows()["intervals"])


# ---------------------------------------------------------------- CP-2 mass-event recovery

RECOVERY_FALLBACK_S = 6 * 3600
READABLE_RECOVERY = (3600, 2 * 3600, 6 * 3600, 12 * 3600, 86400, 2 * 86400, 3 * 86400, 7 * 86400, 14 * 86400)


def window_of(moment):
    """The mass-event window whose span (plus or minus 2 minutes) contains the moment, or None."""
    data = mass_event_windows()
    index = bisect_right(data["starts"], moment) - 1
    if index < 0:
        return None
    window = data["windows"][index]
    return window if window["start"] - MASS_MARGIN_S <= moment <= window["end"] + MASS_MARGIN_S else None


@lru_cache(maxsize=1)
@disk_cached
def recovery_values():
    """Seconds from the window end to the outage end, for closed outages that started in a mass-event window."""
    out = []
    for row in b._core(False):
        window = window_of(row["start"])
        if window is None or row["ongoing"]:
            continue
        out.append({"value_s": row["end"] - window["end"], "object_key": row["object_key"], "window": window["id"]})
    return out


def first_clear_valley(values, fallback_s, readable, clear_ratio=0.5, grid_points=1200):
    """First valley of a Gaussian KDE (Scott bandwidth) of log10(values) whose density is below `clear_ratio`
    times the lower of its two neighbouring peaks. Returns the proposal rounded to a readable value, or the fallback."""
    x = np.log10(np.clip(np.asarray(values, dtype=float), 1.0, None))
    out = {"n": int(len(x)), "fallback_s": fallback_s, "curve": []}
    if len(x) < 20:
        out.update(proposal_s=fallback_s, clear=False, skipped=[])
        return out
    bandwidth = float(np.std(x, ddof=1) * len(x) ** (-1 / 5)) or 0.1
    grid = np.linspace(x.min() - 0.5, x.max() + 0.5, grid_points)
    density = np.zeros_like(grid)
    for chunk in np.array_split(x, max(1, len(x) // 5000 + 1)):
        density += np.exp(-0.5 * ((grid[:, None] - chunk[None, :]) / bandwidth) ** 2).sum(axis=1)
    density /= len(x) * bandwidth * np.sqrt(2 * np.pi)
    maxima = [i for i in range(1, len(grid) - 1) if density[i - 1] < density[i] >= density[i + 1]]
    minima = [i for i in range(1, len(grid) - 1) if density[i - 1] > density[i] <= density[i + 1]]
    out.update(bandwidth=bandwidth, curve=[{"value_s": float(10 ** g), "density": float(d)} for g, d in zip(grid[::8], density[::8])])
    candidates = []
    for valley in minima:
        left = [i for i in maxima if i < valley]
        right = [i for i in maxima if i > valley]
        if not left or not right:
            continue
        peak_left, peak_right = max(left, key=lambda i: density[i]), max(right, key=lambda i: density[i])
        ratio = float(density[valley] / min(density[peak_left], density[peak_right]))
        if ratio < clear_ratio:
            proposal = float(min(readable, key=lambda c: abs(np.log10(c) - grid[valley]))) if readable else float(10 ** grid[valley])
            out.update(valley_s=float(10 ** grid[valley]), valley_ratio=ratio, proposal_s=proposal, clear=True,
                       skipped=[{"valley_s": float(10 ** grid[v]), "ratio": r} for v, r in candidates])
            return out
        candidates.append((valley, ratio))
    out.update(proposal_s=fallback_s, clear=False, skipped=[{"valley_s": float(10 ** grid[v]), "ratio": r} for v, r in candidates])
    return out


@lru_cache(maxsize=1)
def recovery_period():
    """CP-2: the recovery period after a mass-event window (data-driven proposal, fallback 6 hours)."""
    values = [r["value_s"] for r in recovery_values() if r["value_s"] > 0]
    result = first_clear_valley(values, RECOVERY_FALLBACK_S, READABLE_RECOVERY)
    inside = sum(1 for r in recovery_values() if r["value_s"] <= 0)
    if result.get("clear"):
        skipped = result.get("skipped", [])
        result["basis"] = (f"First clear valley of the density of log10(outage end minus window end) at {fmt_duration(result['valley_s'])} "
                           f"(valley {result['valley_ratio'] * 100:.0f}% of the lower neighbouring peak; clear means below 50%"
                           + (f"; {len(skipped)} shallower dips before it are not clear" if skipped else "")
                           + f"), rounded to {fmt_duration(result['proposal_s'])}. Based on {result['n']:,} closed outages that started in a "
                             f"mass-event window and ended after it; {inside:,} more ended inside the window.")
    else:
        result["basis"] = f"No clear valley in the recovery distribution; the fallback of {fmt_duration(RECOVERY_FALLBACK_S)} is used (n = {result['n']:,})."
    result["inside_window"] = inside
    result["sensitivity"] = [{"recovery_s": int(option), "mass_related": sum(1 for r in recovery_values() if r["value_s"] <= option),
                              "kept": sum(1 for r in recovery_values() if r["value_s"] > option)}
                             for option in sorted({RECOVERY_FALLBACK_S, 86400, 3 * 86400, int(result["proposal_s"])})]
    return result


def mass_related(start, end, ongoing=False, recovery_s=None):
    """CP-2: an outage is mass-related when it started in a mass-event window (plus or minus 2 minutes) and
    ended within the recovery period after the window end. Longer outages are real failures."""
    window = window_of(start)
    if window is None or ongoing or end is None:
        return False
    limit = recovery_period()["proposal_s"] if recovery_s is None else recovery_s
    return end - window["end"] <= limit


# ---------------------------------------------------------------- CP-9 maintenance mode and the night test window

NIGHT_START_H, NIGHT_END_H = 1, 3
MAINTENANCE_STATES = ("Mode Onderhoud", "Mode Onderhoud (T)")


@lru_cache(maxsize=1)
@disk_cached
def _maintenance_raw():
    return query("""SELECT o.tube, e.state, epoch(e.start_utc) AS start_s, epoch(e.end_utc) AS end_s
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE o.object_class = 'tube_mode' AND o.tag_code = 'BUISMODE' AND e.is_primary_for_analysis
          AND e.state IN ('Mode Onderhoud', 'Mode Onderhoud (T)')
        ORDER BY e.start_utc""")


@lru_cache(maxsize=1)
def maintenance_intervals():
    """Merged maintenance-mode intervals per location code (T.10 tube 1, T.20 tube 2, T.00 tunnel-wide)."""
    by = defaultdict(list)
    for row in _maintenance_raw():
        location = b.LOCATION_OF_TUBE.get(row["tube"], "other")
        end = row["end_s"] if row["end_s"] is not None else row["start_s"]
        if end > row["start_s"]:
            by[location].append((row["start_s"], end))
    return {location: b._union(items) for location, items in by.items()}


def in_maintenance(moment, location):
    """True when the moment falls in maintenance mode of the component's tube, or in tunnel-wide maintenance mode (T.00)."""
    intervals = maintenance_intervals()
    lefts = _maintenance_lefts()
    for code in {location, "T.00"}:
        items = intervals.get(code, [])
        index = bisect_right(lefts.get(code, []), moment) - 1
        if index >= 0 and items[index][0] <= moment < items[index][1]:
            return True
    return False


def maintenance_interval_of(moment, location):
    """The maintenance-mode interval (of the component's tube or tunnel-wide) that contains the moment, or None."""
    intervals = maintenance_intervals()
    lefts = _maintenance_lefts()
    found = None
    for code in {location, "T.00"}:
        items = intervals.get(code, [])
        index = bisect_right(lefts.get(code, []), moment) - 1
        if index >= 0 and items[index][0] <= moment < items[index][1]:
            if found is None or items[index][1] > found[1]:
                found = items[index]
    return found


def maintenance_related(start, end, location, ongoing=False):
    """CP-9 (with the CP-2 principle): an outage or failure is maintenance-related when it starts in maintenance mode
    and ends within the recovery period after that maintenance period ends; longer outages are real failures."""
    interval = maintenance_interval_of(start, location)
    if interval is None or ongoing or end is None:
        return False
    return end - interval[1] <= recovery_period()["proposal_s"]


@lru_cache(maxsize=1)
def _maintenance_lefts():
    return {code: [left for left, _ in items] for code, items in maintenance_intervals().items()}


def in_night_window(moment):
    """Night test window (Given): 01:00 to 03:00 local time."""
    return NIGHT_START_H <= _local(moment).hour < NIGHT_END_H


# ---------------------------------------------------------------- CP-3 single-system cascades

CASCADE_MIN_K = 5
CASCADE_MERGE_S = 600


@lru_cache(maxsize=1)
@disk_cached
def cascade_windows():
    """Minutes in which at least k components of one system start an outage; k = max(5, 99.9th percentile of
    per-system per-minute outage starts over all operational minutes of the systems with outages)."""
    starts = defaultdict(lambda: defaultdict(set))
    labels = {}
    for row in b._core(False):
        labels[row["system_code"]] = row["system"]
        if row["start"] >= b.OP_START:
            starts[row["system_code"]][int(row["start"] // 60 * 60)].add(row["object_key"])
    op_minutes = int((b.OBS_END - b.OP_START) // 60)
    counts = [len(v) for minutes in starts.values() for v in minutes.values()]
    padded = np.concatenate([np.asarray(counts, dtype=float), np.zeros(max(0, op_minutes * len(starts) - len(counts)))])
    p999 = float(np.quantile(padded, 0.999)) if len(padded) else 0.0
    k = max(CASCADE_MIN_K, int(np.ceil(p999)))
    windows = []
    for code, minutes in starts.items():
        current = None
        for minute in sorted(m for m, objs in minutes.items() if len(objs) >= k):
            if current and minute - current["end"] < CASCADE_MERGE_S:
                current["end"] = minute + 60
                current["objects"] |= minutes[minute]
            else:
                if current:
                    windows.append(current)
                current = {"system_code": code, "system": labels.get(code, code), "start": minute, "end": minute + 60, "objects": set(minutes[minute])}
        if current:
            windows.append(current)
    windows.sort(key=lambda w: (w["start"], w["system_code"]))
    for index, window in enumerate(windows, 1):
        window["id"] = f"CA-{index:02d}"
        window["in_mass_event"] = window_of(window["start"]) is not None or window_of(window["end"] - 1) is not None
    basis = (f"k = max({CASCADE_MIN_K}, 99.9th percentile of per-system per-minute outage starts) = {k} (99.9th percentile {p999:.2f}, "
             f"over {op_minutes:,} operational minutes for each of {len(starts)} systems with outages); cascade minutes less than "
             f"{CASCADE_MERGE_S // 60} minutes apart are merged.")
    return {"k": k, "p999": p999, "basis": basis, "windows": windows}


def cascade_of(moment, system_code, object_key=None):
    """Id of the cascade of this system that contains the moment (and the component, when given), or None."""
    for window in cascade_windows()["windows"]:
        if window["system_code"] == system_code and window["start"] <= moment < window["end"] and (object_key is None or object_key in window["objects"]):
            return window["id"]
    return None


# ---------------------------------------------------------------- CP-6 patterns in repeated outages

SCHEDULED_TOLERANCE_MIN = 15
SCHEDULED_SHARE = 0.6
SCHEDULED_MIN_DAYS = 14
FLAP_COUNT = 4
FLAP_WINDOW_S = 86400
FLAP_GAP_S = 3600
RELAPSE_MIN_CHAIN_S = 3600


def _minute_distance(a, c):
    return min(abs(a - c), 1440 - abs(a - c))


def _scheduled_times(items, tolerance=SCHEDULED_TOLERANCE_MIN, share=SCHEDULED_SHARE, min_days=SCHEDULED_MIN_DAYS):
    """Clock times (minute of day) at which a component's outages start on most days of a span of at least
    `min_days` days. Returns up to two tuples (minute, first_day, last_day, days_with_start)."""
    starts = []
    for s in items:
        moment = _local(s["start"])
        starts.append((moment.date(), moment.hour * 60 + moment.minute))
    if len({d for d, _ in starts}) < min_days * share:
        return []
    found, remaining = [], list(starts)
    for _ in range(2):
        best = None
        for minute in sorted({m for _, m in remaining}):
            days = sorted({d for d, m in remaining if _minute_distance(m, minute) <= tolerance})
            if len(days) < 2:
                continue
            span = (days[-1] - days[0]).days + 1
            if span >= min_days and len(days) >= share * span and (best is None or len(days) > best[3]):
                best = (minute, days[0], days[-1], len(days))
        if best is None:
            break
        found.append(best)
        remaining = [(d, m) for d, m in remaining if _minute_distance(m, best[0]) > tolerance]
    return found


def _is_scheduled(segment, times, tolerance=SCHEDULED_TOLERANCE_MIN):
    moment = _local(segment["start"])
    minute = moment.hour * 60 + moment.minute
    return any(first <= moment.date() <= last and _minute_distance(minute, t) <= tolerance for t, first, last, _ in times)


def _flapping_ids(items, count=FLAP_COUNT, window=FLAP_WINDOW_S, gap=FLAP_GAP_S):
    out = set()
    for i in range(len(items) - count + 1):
        group = items[i:i + count]
        if group[-1]["start"] - group[0]["start"] <= window and all(c["start"] - p["end"] < gap for p, c in zip(group, group[1:])):
            out.update(s["episode_id"] for s in group)
    return out


@lru_cache(maxsize=16)
@disk_cached
def pattern_classes(tolerance=SCHEDULED_TOLERANCE_MIN, share=SCHEDULED_SHARE, min_days=SCHEDULED_MIN_DAYS,
                    flap_count=FLAP_COUNT, flap_gap=FLAP_GAP_S):
    """CP-6: class per outage segment (episode id): scheduled, flapping, true relapse; anything else is single.
    Precedence: scheduled, then flapping, then true relapse."""
    gap = chain_gap()["proposal_s"]
    window = relapse_window()["proposal_s"]
    classes, times_by = {}, {}
    for (key, availability), items in _segments_by_object(False).items():
        if availability != "unavailable":
            continue
        times = _scheduled_times(items, tolerance, share, min_days)
        if times:
            times_by[key] = times
        flapping = _flapping_ids(items, flap_count, FLAP_WINDOW_S, flap_gap)
        for s in items:
            if times and _is_scheduled(s, times, tolerance):
                classes[s["episode_id"]] = "scheduled"
            elif s["episode_id"] in flapping:
                classes[s["episode_id"]] = "flapping"
        # True relapse: a restart (new outage segment) within the relapse window after the previous segment ended,
        # when the outage chain up to that end lasted at least 1 hour, and the restart is neither scheduled nor flapping.
        # The previous end is the latest end so far (short segments nested inside a long outage do not end it).
        chain_start = chain_end = None
        chain_ongoing = False
        for s in items:
            if chain_end is not None and not chain_ongoing and s["episode_id"] not in classes:
                restart_gap = s["start"] - chain_end
                if chain_end - chain_start >= RELAPSE_MIN_CHAIN_S and 0 <= restart_gap <= window:
                    classes[s["episode_id"]] = "true relapse"
            if chain_end is None or s["start"] - chain_end > gap:
                chain_start, chain_end, chain_ongoing = s["start"], s["end"], s["ongoing"]
            elif s["end"] >= chain_end:
                chain_end, chain_ongoing = s["end"], s["ongoing"]
    return {"classes": classes, "times": times_by}


def pattern_of(episode_id):
    return pattern_classes()["classes"].get(episode_id, "single")


def is_scheduled_segment(episode_id):
    return pattern_classes()["classes"].get(episode_id) == "scheduled"


@lru_cache(maxsize=1)
def _scheduled_starts():
    """object_key -> sorted starts of scheduled outage segments (to drop failures that are part of a scheduled switch-off)."""
    classes = pattern_classes()["classes"]
    out = defaultdict(list)
    for (key, availability), items in _segments_by_object(False).items():
        for s in items:
            if classes.get(s["episode_id"]) == "scheduled":
                out[key].append((s["start"], s["end"]))
    return {k: sorted(v) for k, v in out.items()}


@lru_cache(maxsize=1)
def _scheduled_lefts():
    return {k: [left for left, _ in v] for k, v in _scheduled_starts().items()}


def failure_in_scheduled(object_key, moment, margin_s=120):
    """True when a failure start of the component falls inside (or within 2 minutes of the start of) a scheduled outage."""
    items = _scheduled_starts().get(object_key)
    if not items:
        return False
    index = bisect_right(_scheduled_lefts()[object_key], moment + margin_s) - 1
    return index >= 0 and items[index][0] - margin_s <= moment <= items[index][1]


# ---------------------------------------------------------------- CP-8 common-cause groups

CC_WINDOW_S = 60
CC_JACCARD = 0.8
CC_MIN_FAILURES = 5


def _matched(a, c):
    """Greedy one-to-one matching of two sorted start lists within the coincidence window."""
    i = j = m = 0
    while i < len(a) and j < len(c):
        if abs(a[i] - c[j]) <= CC_WINDOW_S:
            m, i, j = m + 1, i + 1, j + 1
        elif a[i] < c[j]:
            i += 1
        else:
            j += 1
    return m


@lru_cache(maxsize=4)
@disk_cached
def common_cause(definition="strict", jaccard=CC_JACCARD):
    """CP-8: components whose failure starts coincide within 60 seconds with Jaccard similarity of at least 0.8
    (matched starts divided by all starts of both), each with at least 5 failures, are linked; groups are the
    connected sets. Uses all periods, without mass-related and scheduled failures."""
    from . import topic_c as c
    times = defaultdict(list)
    for r in c._failures(definition, "auto"):
        if not r["in_mass_event"] and not r["scheduled"]:
            times[r["object_key"]].append(r["start"])
    keys = sorted(k for k, v in times.items() if len(v) >= CC_MIN_FAILURES)
    for k in keys:
        times[k].sort()
    events = sorted((t, k) for k in keys for t in times[k])
    moments = [t for t, _ in events]
    co = Counter()
    for t, k in events:
        lo, hi = bisect_right(moments, t - CC_WINDOW_S - 1e-9), bisect_right(moments, t + CC_WINDOW_S)
        for other in {o for _, o in events[lo:hi]}:
            if other > k:
                co[(k, other)] += 1
    parent = {k: k for k in keys}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    links = []
    for (a, other), count in sorted(co.items()):
        if count < jaccard * min(len(times[a]), len(times[other])) * 0.5:
            continue
        m = _matched(times[a], times[other])
        score = m / (len(times[a]) + len(times[other]) - m)
        if score >= jaccard:
            links.append({"a": a, "b": other, "matched": m, "jaccard": score})
            parent[find(a)] = find(other)
    groups = defaultdict(list)
    for key in {x for link in links for x in (link["a"], link["b"])}:
        groups[find(key)].append(key)
    ordered = sorted((sorted(v) for v in groups.values()), key=lambda g: (-len(g), g))
    member = {key: f"CC-{index:02d}" for index, group in enumerate(ordered, 1) for key in group}
    return {"groups": ordered, "member": member, "links": links, "candidates": len(keys),
            "failures": {k: len(times[k]) for k in keys}}


# ---------------------------------------------------------------- CP-10 fault reporting suppressed (counter 99)

SETPOINT_DIR = ("data", "Data Challenge - Spoortunnel Best", "niet opgeschoonde data", "Setpoints")
SUPPRESSED_VALUE = 99.0
SETPOINT_SQL = r"""SELECT regexp_extract(filename, '(\d{4}_\d{2}_\d{2})', 1) AS snapshot,
        regexp_extract(Naam, '(\*T\.\d+=[A-Z0-9-]+)', 1) AS object_key,
        regexp_extract(Naam, '\*T\.\d+=[A-Z0-9-]+ (.*)$', 1) AS parameter, try_cast(Meting AS DOUBLE) AS value
    FROM read_parquet('{pattern}', filename = true)
    WHERE Naam ILIKE '%Treindetect%' AND Naam ILIKE '%storing%'"""


@lru_cache(maxsize=1)
@disk_cached
def setpoint_detectors():
    """Read-only scan of the six raw setpoint files: train detector fault-limit parameters per snapshot."""
    import duckdb
    from ..db import DATA_ROOT
    folder = DATA_ROOT.joinpath(*SETPOINT_DIR)
    if not folder.exists():
        return []
    connection = duckdb.connect()
    try:
        cursor = connection.execute(SETPOINT_SQL.replace("{pattern}", str(folder / "*.parquet").replace("\\", "/")))
        return [dict(zip(("snapshot", "object_key", "parameter", "value"), row)) for row in cursor.fetchall()]
    finally:
        connection.close()


@lru_cache(maxsize=1)
def suppressed_map():
    """object_key -> sorted snapshot dates in which a fault limit of the detector was set to 99."""
    out = defaultdict(set)
    for row in setpoint_detectors():
        if row["value"] == SUPPRESSED_VALUE and row["object_key"]:
            out[row["object_key"]].add(row["snapshot"].replace("_", "-"))
    return {k: sorted(v) for k, v in out.items()}


# ---------------------------------------------------------------- BP-2 chains and BP-3 relapses

@lru_cache(maxsize=2)
def _segments_by_object(include_limited):
    by = defaultdict(list)
    for row in b._core(include_limited):
        by[(row["object_key"], row["availability"])].append(row)
    for items in by.values():
        items.sort(key=lambda r: (r["start"], r["episode_id"]))
    return by


@lru_cache(maxsize=1)
@disk_cached
def gap_distribution():
    """Gaps (end of one outage to start of the next, same component) for outages starting in the operational period."""
    gaps = []
    for items in _segments_by_object(False).values():
        for previous, current in zip(items, items[1:]):
            gap = current["start"] - previous["end"]
            if gap >= 0 and current["start"] >= b.OP_START:
                gaps.append(gap)
    return gaps


@lru_cache(maxsize=1)
def chain_gap():
    result = kde_valley(gap_distribution(), split_s=60, fallback_s=CHAIN_FALLBACK_S, readable=READABLE_GAPS)
    valley = result.get("valley_s")
    if result.get("clear"):
        basis = f"First valley of the gap density at {fmt_duration(valley)}, rounded to {fmt_duration(result['proposal_s'])}."
    else:
        basis = (f"No clear first valley in the gap density (valley at {fmt_duration(valley)} is {result.get('valley_ratio', 0) * 100:.0f}% of the lower peak; "
                 f"clear means below 50%), so the fallback of {fmt_duration(CHAIN_FALLBACK_S)} is used." if valley else
                 f"No valley in the gap density; the fallback of {fmt_duration(CHAIN_FALLBACK_S)} is used.")
    result["basis"] = basis + f" Based on {result['n']:,} gaps between outages of the same component in the operational period."
    return result


@lru_cache(maxsize=1)
def relapse_window():
    upper = [gap for gap in gap_distribution() if gap > 3600]
    result = kde_valley(upper, split_s=86400, fallback_s=RELAPSE_FALLBACK_S, readable=READABLE_WINDOWS)
    if result.get("clear"):
        basis = (f"Upper valley of the gap density at {fmt_duration(result['valley_s'])}, between the peak at "
                 f"{fmt_duration(result['lower_peak_s'])} and the peak at {fmt_duration(result['upper_peak_s'])}; rounded to {fmt_duration(result['proposal_s'])}.")
    else:
        basis = f"No clear upper valley in the gap density; the fallback of {fmt_duration(RELAPSE_FALLBACK_S)} is used."
    result["basis"] = basis + f" Based on {result['n']:,} gaps longer than 1 hour."
    return result


def _union_s(segments):
    """Seconds covered by the segments, counting overlaps once."""
    total, last_end = 0, None
    for seg in sorted(segments, key=lambda s: s["start"]):
        begin = seg["start"] if last_end is None else max(seg["start"], last_end)
        if seg["end"] > begin:
            total += seg["end"] - begin
        last_end = seg["end"] if last_end is None else max(last_end, seg["end"])
    return total


@lru_cache(maxsize=2)
@disk_cached
def chains(include_limited=False):
    """Outage chains: consecutive outages of one component with gaps at or below the chaining gap."""
    gap = chain_gap()["proposal_s"]
    out = []
    for items in _segments_by_object(include_limited).values():
        current = None
        for segment in items:
            if current and segment["start"] - current["end"] <= gap:
                current["segments"].append(segment)
                current["end"] = max(current["end"], segment["end"])
                current["ongoing"] = current["ongoing"] or segment["ongoing"]
                continue
            if current:
                out.append(current)
            current = {"segments": [segment], "start": segment["start"], "end": segment["end"], "ongoing": segment["ongoing"]}
        if current:
            out.append(current)
    rows = []
    for chain in out:
        first = chain["segments"][0]
        rows.append({**{k: first[k] for k in ("object_key", "component", "system_code", "system", "object_class", "class_label",
                                               "location_code", "location", "building_part", "availability", "start_window", "groups")},
                     "episode_id": first["episode_id"], "chain_id": first["episode_id"], "start": chain["start"], "end": chain["end"],
                     "ongoing": chain["ongoing"], "end_inferred": any(s["end_inferred"] for s in chain["segments"]),
                     "full_s": chain["end"] - chain["start"], "unavailable_s": _union_s(chain["segments"]),
                     "segments": len(chain["segments"]), "segment_spans": [(s["start"], s["end"]) for s in chain["segments"]],
                     "warned_all": any(s["warned_all"] for s in chain["segments"]), "warned_op": any(s["warned_op"] for s in chain["segments"]),
                     # CP-2: warnings that named only a mass-related segment do not make the chain warned when mass events are excluded.
                     "warned_all_real": any(s["warned_all"] for s in chain["segments"] if not mass_related(s["start"], s["end"], s["ongoing"])),
                     "warned_op_real": any(s["warned_op"] for s in chain["segments"] if not mass_related(s["start"], s["end"], s["ongoing"])),
                     "incidents": sorted({i for s in chain["segments"] for i in s["incidents"]}),
                     "backup_copy": first["backup_copy"], "upper_end": chain["end"],
                     "in_mass_window": in_mass_event(chain["start"]),
                     "in_mass_event": mass_related(chain["start"], chain["end"], chain["ongoing"]),
                     "pattern": pattern_of(first["episode_id"]), "scheduled": is_scheduled_segment(first["episode_id"]),
                     "cascade": cascade_of(chain["start"], first["system_code"], first["object_key"]),
                     "in_maintenance": maintenance_related(chain["start"], chain["end"], first["location_code"], chain["ongoing"]),
                     "starts_in_maintenance": in_maintenance(chain["start"], first["location_code"]),
                     "night_window": in_night_window(chain["start"])})
    rows.sort(key=lambda r: (r["start"], r["episode_id"]))
    return rows


def relapse_seconds(option):
    return relapse_window()["proposal_s"] if option == "auto" else int(option)


@lru_cache(maxsize=8)
@disk_cached
def relapse_rows(include_limited=False, window="auto"):
    """A restart (outage of at least the proposed minimum) within the relapse window after an outage of that size ended."""
    limit = relapse_seconds(window)
    minimum = b._proposal()["proposal_s"]
    rows = []
    for items in _segments_by_object(include_limited).values():
        # CP-6: scheduled outages (planned switch-offs) are not failures, so they neither start nor end a relapse.
        kept = [s for s in items if s["full_s"] >= minimum and not is_scheduled_segment(s["episode_id"])]
        for previous, current in zip(kept, kept[1:]):
            gap = current["start"] - previous["end"]
            if previous["ongoing"] or gap < 0 or gap > limit:
                continue
            rows.append({"component": current["component"], "system": current["system"], "system_code": current["system_code"],
                         "location_code": current["location_code"], "outage_end": previous["end"], "restart": current["start"],
                         "gap_s": gap, "in_mass_event": (mass_related(previous["start"], previous["end"], previous["ongoing"])
                                                         or mass_related(current["start"], current["end"], current["ongoing"])),
                         "in_maintenance": maintenance_related(current["start"], current["end"], current["location_code"], current["ongoing"]),
                         "pattern": pattern_of(current["episode_id"]),
                         "previous_s": previous["full_s"], "object_key": current["object_key"], "episode_id": current["episode_id"]})
    rows.sort(key=lambda r: (r["restart"], r["object_key"]))
    return rows


# ---------------------------------------------------------------- registered functions

def _in_period(filters, moment):
    start, end = b._period(filters)
    return start <= moment < end


@register(id="mass_events", question="When did many components across several systems fail at the same moment (system-wide events such as power losses)?",
          when_to_use="Use to see the system-wide events (moments when many components fail at once, such as a power loss) and the recovery period after them; outages that end within the recovery period are excluded by default from counts and rule metrics.",
          how_to_read="A mass-event minute has at least N components (a data-driven threshold) across at least 3 systems starting an outage or fault; N is the 99.9th percentile of components per minute (the value exceeded in only 0.1% of minutes), with a minimum of 10. Minutes less than 10 minutes apart form one window. An outage is mass-related only when it started in a window (plus or minus 2 minutes) and ended within the recovery period after the window end; the recovery period is the first clear dip (density below half of the lower neighbouring peak; shallower dips are skipped) in the distribution of the time from window end to outage end (a kernel density estimate, a smoothed histogram, on a log scale). Labels are hypotheses: control-system-wide (at least 20 systems or half of the components seen that day), power-related (energy or battery-backed power components among the first 10% of starts) or unknown.",
          outputs="C-T8: one row per window with local start and end, components, systems, label and label basis; the threshold N, the recovery period and their bases in the headline and hint.")
def mass_events(filters: Filters):
    data = mass_event_windows()
    recovery = recovery_period()
    start, end = b._period(filters)
    rows = [{"mass_event_id": w["id"], "start_local": _local(w["start"]), "end_local": _local(w["end"]), "duration_s": w["end"] - w["start"],
             "components": len(w["objects"]), "systems": len(w["systems"]), "label": w["label"], "label_basis": w["label_basis"],
             "system_codes": ", ".join(sorted(w["systems"]))}
            for w in data["windows"] if w["end"] > start and w["start"] < end]
    labels = Counter(r["label"] for r in rows)
    return b._result("mass_events", f"{len(rows)} system-wide events in the selected period" if rows else "No system-wide events in the selected period",
                     filters, rows, n=len(rows), tables=TABLES,
                     headline=[dict(id="BP-1-N", label="Mass-event threshold (components per minute)", value=data["threshold"], unit="components"),
                               dict(id="BP-1-windows", label="Mass-event windows in the period", value=len(rows), unit="windows"),
                               dict(id="CP-2-recovery", label="Recovery period after a window (proposal)", value=recovery["proposal_s"], unit="seconds"),
                               *[dict(id=f"CP-4-{label.split(' ')[0]}", label=f"Windows labelled {label}", value=count, unit="windows") for label, count in sorted(labels.items())]],
                     hint={"basis": data["basis"], "threshold": data["threshold"], "recovery_basis": recovery["basis"],
                           "recovery_s": recovery["proposal_s"], "recovery_valley_s": recovery.get("valley_s"),
                           "recovery_sensitivity": recovery["sensitivity"], "label_counts": dict(labels),
                           "empty_message": "No system-wide events in the selected period."},
                     caveats=["Labels are hypotheses from the systems involved; the data has no direct power-loss signal.",
                              "Outages that last beyond the recovery period are treated as real failures and stay in Topics B and C."])


@register(id="outage_chains", question="Which outages of the same component follow each other so closely that they are one continuous problem?",
          when_to_use="Use to see outage chains (outages of one component that follow each other closely and are one continuous problem) and the chaining gap; Silent outages counts chains by default.",
          how_to_read="Outages of one component whose gap (end of one to start of the next) is at or below the chaining gap form one chain. Total unavailable time adds the segments; the span runs from the first start to the last end.",
          outputs="One row per chain with more than one segment: component, local start and end (or ongoing), segments, total unavailable time, span; the chaining gap and its basis in the headline.")
def outage_chains(filters: Filters, include_limited: bool = False):
    start, end = b._period(filters)
    gap = chain_gap()
    rows = [{"component": c["component"], "system": c["system"], "start_local": _local(c["start"]),
             "end_text": "ongoing" if c["ongoing"] else _local(c["end"]).strftime("%Y-%m-%d %H:%M"), "segments": c["segments"],
             "unavailable_s": c["unavailable_s"], "span_s": c["full_s"], "in_mass_event": c["in_mass_event"],
             "object_key": c["object_key"], "chain_id": c["chain_id"]}
            for c in chains(include_limited) if c["segments"] > 1 and c["end"] > start and c["start"] < end]
    rows.sort(key=lambda r: (-r["span_s"], r["object_key"]))
    return b._result("outage_chains", f"{len(rows)} chains join repeated outages of the same component (gap at most {fmt_duration(gap['proposal_s'])})",
                     filters, rows, n=len(rows), tables=TABLES,
                     headline=[dict(id="BP-2-gap", label="Chaining gap (proposal)", value=gap["proposal_s"], unit="seconds"),
                               dict(id="BP-2-chains", label="Chains with more than one outage", value=len(rows), unit="chains")],
                     hint={"basis": gap["basis"], "valley_s": gap.get("valley_s"), "curve": gap.get("curve", [])})


@register(id="relapses", question="Which repairs did not hold: outages that came back soon after they ended?",
          when_to_use="Use to see repairs that did not hold, and which components keep coming back.",
          how_to_read="A relapse is an outage of the same component (at least the proposed minimum outage duration) that starts within the relapse window after an outage ended, whether or not the two are chained. The window is found from the data: the gaps between outages are plotted on a log scale and the window is placed at the dip (valley) after the cluster of short gaps; if there is no clear dip, 24 hours is used. 1 hour, 24 hours and 7 days are shown as a sensitivity.",
          outputs="C-T5: component, outage end, restart, gap and mass-event flag; the relapse window, its basis and the sensitivity in the headline.")
def relapses(filters: Filters, window: Literal["auto", "3600", "86400", "604800"] = "auto", include_mass: bool = False, include_limited: bool = False,
             include_maintenance: bool = False):
    start, end = b._period(filters)
    rows = [r for r in relapse_rows(include_limited, window) if start <= r["restart"] < end and (include_mass or not r["in_mass_event"])
            and (include_maintenance or not r["in_maintenance"])
            and (filters.location == "all" or r["location_code"] == filters.location)]
    data = [{"component": r["component"], "system": r["system"], "outage_end_local": _local(r["outage_end"]),
             "restart_local": _local(r["restart"]), "gap_s": r["gap_s"], "in_mass_event": r["in_mass_event"], "pattern": r["pattern"],
             "object_key": r["object_key"], "system_code": r["system_code"]} for r in rows]
    per_component = defaultdict(int)
    for r in rows:
        per_component[r["object_key"]] += 1
    sensitivity = {option: sum(1 for r in relapse_rows(include_limited, option) if start <= r["restart"] < end and (include_mass or not r["in_mass_event"]))
                   for option in ("3600", "86400", "604800")}
    rw = relapse_window()
    return b._result("relapses", f"{len(rows)} repairs did not hold: the outage came back within {fmt_duration(relapse_seconds(window))}" if rows else "No relapses in this selection",
                     filters, data, n=len(rows), tables=TABLES,
                     headline=[dict(id="BP-3-window", label="Relapse window", value=relapse_seconds(window), unit="seconds"),
                               dict(id="BP-3-relapses", label="Relapses", value=len(rows), unit="relapses"),
                               dict(id="BP-3-components-2plus", label="Components with 2 or more relapses", value=sum(v >= 2 for v in per_component.values()), unit="components"),
                               *[dict(id=f"BP-3-sens-{k}", label=f"Relapses with a {fmt_duration(int(k))} window", value=v, unit="relapses") for k, v in sensitivity.items()]],
                     hint={"basis": rw["basis"], "proposal_s": rw["proposal_s"], "per_component": dict(per_component)},
                     caveats=["Both outages must last at least the proposed minimum outage duration (5 minutes), so flickers do not count as relapses."])




# ---------------------------------------------------------------- round 4 shared registered functions

@register(id="cascades", question="When did many components of one system go out within the same minute (a cascade inside one system)?",
          when_to_use="Use to see cascades: many components of a single system (for example all fans of one tube) starting an outage in the same minute. Cascades are flagged, not excluded, because they can breach safety rules.",
          how_to_read="A cascade minute has at least k components of one system starting an outage. k is data-driven: the 99.9th percentile of per-system per-minute outage starts (the value exceeded in only 0.1% of system-minutes), with a minimum of 5. Cascade minutes less than 10 minutes apart are merged. Cascades that coincide with a system-wide event are marked.",
          outputs="Table cascade: id, local start and end, system, components; k and its basis in the headline.")
def cascades(filters: Filters, include_mass: bool = True):
    data = cascade_windows()
    start, end = b._period(filters)
    rows = [{"cascade_id": w["id"], "start_local": _local(w["start"]), "end_local": _local(w["end"]), "system": w["system"],
             "components": len(w["objects"]), "in_mass_event": w["in_mass_event"], "system_code": w["system_code"]}
            for w in data["windows"] if w["end"] > start and w["start"] < end and (include_mass or not w["in_mass_event"])
            and (filters.location == "all" or any(_location_of(k) == filters.location for k in w["objects"]))]
    outside = sum(1 for r in rows if not r["in_mass_event"])
    return b._result("cascades", f"{len(rows)} cascades inside one system, {outside} of them outside system-wide events" if rows else "No cascades in the selected period",
                     filters, rows, n=len(rows), tables=TABLES,
                     headline=[dict(id="CP-3-k", label="Cascade threshold k (components of one system per minute)", value=data["k"], unit="components"),
                               dict(id="CP-3-cascades", label="Cascades in the period", value=len(rows), unit="cascades"),
                               dict(id="CP-3-outside", label="Cascades outside system-wide events", value=outside, unit="cascades")],
                     hint={"basis": data["basis"], "k": data["k"], "p999": data["p999"], "empty_message": "No cascades in the selected period."},
                     caveats=["Cascade outages are flagged, not excluded: several components of one system out at once can breach a safety rule."])


@lru_cache(maxsize=1)
def _location_by_object():
    return {row["object_key"]: row["location_code"] for row in b._core(False)}


def _location_of(key):
    return _location_by_object().get(key, "other")


PATTERN_ORDER = ("scheduled", "flapping", "true relapse", "single")


@register(id="pattern_classes", question="Which repeated outages are planned switch-offs, flapping sensors or real relapses?",
          when_to_use="Use to separate repeated outages into scheduled operation (for example lifts switched off at night), flapping (a component switching on and off many times in a short period) and true relapses (a repair that did not hold).",
          how_to_read="Scheduled: the component's outages start within plus or minus 15 minutes of the same local clock time on at least 60% of days over at least 14 days. Flapping: at least 4 outages of the component within 24 hours with gaps under 1 hour. True relapse: a restart within the relapse window after an outage chain of at least 1 hour, that is neither scheduled nor flapping. Everything else is single. The 15 minutes, 60%, 14 days, 4 and 1 hour are proposals; the sensitivity table shows how the counts change. Scheduled outages are not counted as failures or relapses.",
          outputs="One row per system and class with outage segments in the selected period; the clock times of scheduled components and a sensitivity table in the hint.")
def pattern_classes_view(filters: Filters):
    start, end = b._period(filters)
    classes = pattern_classes()["classes"]
    cells = Counter()
    names = {}
    for row in b._core(False):
        if row["availability"] != "unavailable" or not (start <= row["start"] < end):
            continue
        if filters.location != "all" and row["location_code"] != filters.location:
            continue
        cells[(row["system_code"], classes.get(row["episode_id"], "single"))] += 1
        names[row["system_code"]] = row["system"]
    data = [{"system": names[code], "pattern": pattern, "segments": count, "system_code": code}
            for (code, pattern), count in sorted(cells.items(), key=lambda item: (names[item[0][0]], PATTERN_ORDER.index(item[0][1])))]
    totals = Counter()
    for (code, pattern), count in cells.items():
        totals[pattern] += count
    times = [{"component": next((r["component"] for r in b._core(False) if r["object_key"] == key), key), "clock_time": f"{minute // 60:02d}:{minute % 60:02d}",
              "first_day": first, "last_day": last, "days_with_start": days}
             for key, items in sorted(pattern_classes()["times"].items()) for minute, first, last, days in items]
    sensitivity = []
    for label, kwargs in (("proposal", {}), ("tolerance 10 minutes", {"tolerance": 10}), ("tolerance 30 minutes", {"tolerance": 30}),
                          ("share 50%", {"share": 0.5}), ("share 80%", {"share": 0.8}), ("at least 7 days", {"min_days": 7}),
                          ("at least 28 days", {"min_days": 28}), ("flapping 3 outages", {"flap_count": 3}), ("flapping 6 outages", {"flap_count": 6}),
                          ("flapping gap 30 minutes", {"flap_gap": 1800}), ("flapping gap 2 hours", {"flap_gap": 7200})):
        counts = Counter(pattern_classes(**kwargs)["classes"].values())
        sensitivity.append({"variant": label, "scheduled": counts.get("scheduled", 0), "flapping": counts.get("flapping", 0),
                            "true_relapse": counts.get("true relapse", 0)})
    return b._result("pattern_classes", (f"{totals.get('scheduled', 0):,} scheduled, {totals.get('flapping', 0):,} flapping and "
                                         f"{totals.get('true relapse', 0):,} true-relapse outage segments") if data else "No outages in the selected period",
                     filters, data, n=sum(cells.values()), tables=TABLES,
                     headline=[dict(id=f"CP-6-{p.replace(' ', '-')}", label=f"{p.capitalize()} outage segments", value=totals.get(p, 0), unit="segments") for p in PATTERN_ORDER],
                     hint={"scheduled_times": times, "sensitivity": sensitivity,
                           "parameters": {"tolerance_min": SCHEDULED_TOLERANCE_MIN, "share": SCHEDULED_SHARE, "min_days": SCHEDULED_MIN_DAYS,
                                          "flap_count": FLAP_COUNT, "flap_window_s": FLAP_WINDOW_S, "flap_gap_s": FLAP_GAP_S,
                                          "relapse_min_chain_s": RELAPSE_MIN_CHAIN_S, "relapse_window_s": relapse_window()["proposal_s"]}},
                     caveats=["Sensitivity counts cover all periods; the table rows cover the selected period."])


@register(id="common_cause_groups", question="Which components always fail together, so that their failures share one cause?",
          when_to_use="Use to see common-cause groups: components whose failures start at the same moment almost every time, so that counting them separately overstates the number of independent problems.",
          how_to_read="Two components are linked when their failure starts coincide within 60 seconds with a Jaccard similarity of at least 0.8 (matched starts divided by all starts of both, so 1 means they always fail together) and each has at least 5 failures. A group is a connected set of linked components. A group is counted once among the repeat offenders (independent repeat offenders).",
          outputs="Table common_cause_group: group, component, system, failures; link and candidate counts in the headline; the groups at a Jaccard threshold of 0.7 as a sensitivity in the hint.")
def common_cause_groups(filters: Filters, definition: Literal["strict", "broad"] = "strict"):
    from . import topic_c as c
    data_cc = common_cause(definition)
    objects = c._objects()
    rows = []
    for index, group in enumerate(data_cc["groups"], 1):
        for key in group:
            if filters.location != "all" and objects[key]["location_code"] != filters.location:
                continue
            rows.append({"common_cause_group": f"CC-{index:02d}", "group_size": len(group), "component": objects[key]["component"],
                         "system": objects[key]["system"], "failures": data_cc["failures"][key], "system_code": objects[key]["system_code"],
                         "object_key": key})
    loose = common_cause(definition, 0.7)
    sensitivity = [{"threshold": 0.7, "groups": len(loose["groups"]), "linked_components": sum(len(g) for g in loose["groups"])},
                   {"threshold": CC_JACCARD, "groups": len(data_cc["groups"]), "linked_components": sum(len(g) for g in data_cc["groups"])}]
    return b._result("common_cause_groups", f"{len(data_cc['groups'])} groups of components fail together" if rows else "No common-cause groups",
                     filters, rows, n=len(data_cc["groups"]), tables=["fact_event", "fact_episode", "dim_object"],
                     headline=[dict(id="CP-8-groups", label="Common-cause groups", value=len(data_cc["groups"]), unit="groups"),
                               dict(id="CP-8-linked", label="Components in a group", value=sum(len(g) for g in data_cc["groups"]), unit="components"),
                               dict(id="CP-8-candidates", label="Components with at least 5 failures (candidates)", value=data_cc["candidates"], unit="components")],
                     hint={"sensitivity": sensitivity, "links": [{"a": objects[l["a"]]["component"], "b": objects[l["b"]]["component"],
                                                                 "matched": l["matched"], "jaccard": l["jaccard"]} for l in data_cc["links"]],
                           "groups_07": [[objects[k]["component"] for k in g] for g in loose["groups"]]},
                     caveats=["All periods are used, without mass-related and scheduled failures; coincidence is not proof of a shared cause."])


@register(id="maintenance_periods", question="When was a tube or the whole tunnel in maintenance mode, and how much of the time?",
          when_to_use="Use to see maintenance-mode periods (the control system's operating mode while technicians work), which are excluded by default from Topics B and C, and the night test window.",
          how_to_read="A maintenance period runs from a 'maintenance mode' state of the tube operating mode (tube 1, tube 2 or tunnel-wide) to its end. Outages and failures that start inside a period of the component's tube, or of the whole tunnel, are flagged and left out by default. The night test window (01:00 to 03:00 local time, when automatic and manual tests run) is flagged but not excluded.",
          outputs="One row per location and month with maintenance hours and periods; the interval list in the hint.")
def maintenance_periods(filters: Filters):
    start, end = b._period(filters)
    intervals = maintenance_intervals()
    cells = defaultdict(lambda: [0.0, 0])
    listing = []
    for location, items in sorted(intervals.items()):
        for left, right in items:
            if right <= start or left >= end:
                continue
            clipped_left, clipped_right = max(left, start), min(right, end)
            listing.append({"location": b.LOCATION_TEXT.get(location, location) if location != "T.00" else "Tunnel-wide",
                            "start_local": _local(clipped_left).isoformat(), "end_local": _local(clipped_right).isoformat(),
                            "hours": (clipped_right - clipped_left) / 3600})
            cursor = clipped_left
            while cursor < clipped_right:
                moment = _local(cursor)
                month_end = datetime(moment.year + (moment.month == 12), moment.month % 12 + 1, 1, tzinfo=LOCAL).timestamp()
                piece = min(month_end, clipped_right) - cursor
                cells[(location, f"{moment:%Y-%m}")][0] += piece / 3600
                cursor = min(month_end, clipped_right)
            cells[(location, f"{_local(clipped_left):%Y-%m}")][1] += 1
    data = [{"location": "Tunnel-wide" if location == "T.00" else b.LOCATION_TEXT.get(location, location), "month": month,
             "maintenance_hours": hours, "periods": periods, "location_code": location}
            for (location, month), (hours, periods) in sorted(cells.items())]
    total = sum(r["maintenance_hours"] for r in data)
    return b._result("maintenance_periods", f"{total:,.1f} hours in maintenance mode across {len(listing)} periods" if data else "No maintenance-mode periods in the selected period",
                     filters, data, n=len(listing), tables=["fact_episode", "dim_object"],
                     headline=[dict(id="CP-9-hours", label="Maintenance-mode hours (all locations)", value=total, unit="hours"),
                               dict(id="CP-9-periods", label="Maintenance-mode periods", value=len(listing), unit="periods")],
                     hint={"periods": listing[:500], "states": list(MAINTENANCE_STATES), "night_window": f"{NIGHT_START_H:02d}:00 to {NIGHT_END_H:02d}:00 local time",
                           "empty_message": "No maintenance-mode periods in the selected period."},
                     caveats=["Tunnel-wide maintenance mode applies to every location; tube maintenance mode applies to the components of that tube.",
                              "'Mode Onderhoud (T)' is counted as maintenance mode too; its exact meaning is not documented."])


@register(id="suppressed_detectors", question="For which train detectors was fault reporting switched off (fault counter set to 99)?",
          when_to_use="Use to see train detectors whose fault limit was set to 99 in the setpoint snapshots; ProRail does this for known unreliable detectors so that they stop raising faults.",
          how_to_read="A train detector is an ultrasonic sensor above the track, every 25 to 35 metres, that reports when a train passes. Each train detector has two fault limits: a fault after more than 3 false detections or more than 10 missed detections (standard settings). A limit of 99 means the detector practically never reports a fault, which usually means it is not working properly. The three setpoint snapshots (5 August, 20 August, 1 November) are read from the raw setpoint files, read-only.",
          outputs="One row per detector and snapshot with the parameter and value; flagged detector counts per snapshot in the headline.")
def suppressed_detectors(filters: Filters):
    from . import topic_c as c
    objects = c._objects()
    rows = [{"snapshot": r["snapshot"].replace("_", "-"), "component": objects.get(r["object_key"], {}).get("component", r["object_key"]),
             "parameter": "False detection fault limit" if "Foutieve" in (r["parameter"] or "") else "Missed detection fault limit",
             "value": r["value"], "object_key": r["object_key"]}
            for r in setpoint_detectors() if r["value"] == SUPPRESSED_VALUE]
    rows.sort(key=lambda r: (r["snapshot"], r["component"]))
    per_snapshot = Counter(r["snapshot"] for r in rows)
    snapshots = sorted({r["snapshot"].replace("_", "-") for r in setpoint_detectors()})
    total = len({r["object_key"] for r in setpoint_detectors()})
    return b._result("suppressed_detectors", f"{len({r['object_key'] for r in rows})} train detectors have fault reporting suppressed (limit 99)" if rows else "No train detector has a fault limit of 99",
                     filters, rows, n=len(rows), tables=["raw setpoint files (read-only)", "dim_object"],
                     headline=[dict(id=f"CP-10-{snapshot}", label=f"Detectors with a limit of 99 on {snapshot}", value=per_snapshot.get(snapshot, 0), unit="detectors") for snapshot in snapshots]
                     + [dict(id="CP-10-detectors", label="Train detectors in the setpoint files", value=total, unit="detectors")],
                     hint={"snapshots": snapshots, "source_note": "Source: BETTL setpoint snapshots (uncleaned, read-only), 5 August, 20 August and 1 November 2026"},
                     caveats=["Setpoint snapshots show the setting on three dates only; a limit may have changed in between."])


WARM_CALLS = [("mass_events", {}), ("outage_chains", {}), ("relapses", {}), ("cascades", {}), ("pattern_classes", {}),
              ("common_cause_groups", {}), ("maintenance_periods", {}), ("suppressed_detectors", {})]
