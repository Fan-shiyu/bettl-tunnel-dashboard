"""Topic D: pumps and standby assets.

How hard do the drainage pumps work, are there signs of wear, and are assets that rarely switch on
(standby drainage pumps, fire pumps, fans) still being run? A run is one running episode of a pump or fan.
Pump capacity is unknown, so daily run hours are a relative water inflow index, not a volume.
Analysis cut-offs are data-driven proposals; the exercise policy for pumps is an assumption (Given for fans).
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import math
from statistics import median
from typing import Literal

import numpy as np

from ..cache import disk_cached
from ..db import query
from ..filters import Filters
from ..format import fmt_duration, infer_format
from ..labels import display_name
from ..registry import register
from ..result import AnalysisResult, Column, Metric, json_safe
from ..stats import mad_band, mann_kendall, single_change_point, spearman, theil_sen
from . import shared_events as se
from . import topic_b as b

DAY = 86400.0
LOCAL = b.LOCAL
TABLES = ["fact_episode", "fact_event", "fact_test_run", "dim_object"]
SOURCE = "Source: BETTL control-system logbook (cleaned)"
EMPTY = "No pump or fan runs in this selection. Try a wider date range or another location."
CELLARS = {"T.81": "North cellar", "T.95": "South cellar"}
CELLAR_SHORT = {"T.81": "north", "T.95": "south"}
GROUP_LABELS = {"drainage": "Drainage pumps", "fire": "Fire pumps", "fans": "Fans", "all": "All rarely-running assets"}
RUN_TYPES = ("automatic test", "manual exercise", "night operation", "operational")
# DP-1: only runs of a meaningful length count as exercise (data-driven proposal, fallback 1 minute).
MIN_EXERCISE_FALLBACK_S = 60.0
MIN_EXERCISE_READABLE = (10, 20, 30, 60, 120, 300)
MIN_EXERCISE_SENSITIVITY = (10.0, 60.0, 300.0)
FIRST_DATA_DAY = date(2026, 6, 1)
NEVER = "never exercised in the data"
# DP-2: a night-window run of an asset that runs often (at least 4 operational runs per 30 days in the selection) is night operation.
NIGHT_OPERATION_RUNS_PER_30D = 4
NIGHT_OPERATION_SENSITIVITY = (2, 8)
TEST_MARGIN_S = 120
FAN_POLICY_DAYS = 31
POLICY_OPTIONS = (30, 90, 365)
DEFAULT_POLICY = 90
DEFAULT_PUMP = "south_3"
DEFAULT_DAY = date(2026, 10, 25)
DEFAULT_AS_OF = date(2026, 10, 27)
SHORT_FALLBACK_Q = 0.05
READABLE_SHORT = (5, 10, 15, 20, 30, 45, 60, 90, 120)
ANOMALY_K = 3.5
DAYS_PER_MONTH = 30.44
PRACTICAL_SHARE = 0.01
RUN_LENGTH_RESOLUTION_S = 1.0

AssetGroup = Literal["drainage", "fire", "fans", "all"]
PumpId = Literal["north_1", "north_2", "north_3", "south_1", "south_2", "south_3"]
Policy = Literal[30, 90, 365]


# ---------------------------------------------------------------- assets and runs (logic flow steps 1 and 2)

@lru_cache(maxsize=1)
@disk_cached
def _asset_rows():
    return query("""SELECT object_key, display_name_en, object_class, building_part, tube, tag_code
        FROM dim_object WHERE object_class IN ('drainage_pump', 'fire_pump', 'physical_fan') ORDER BY object_key""")


@lru_cache(maxsize=1)
def assets():
    """object_key -> asset description: id, display name, group, location code, standby flag."""
    out = {}
    for row in _asset_rows():
        name = display_name(row["display_name_en"])
        if row["object_class"] == "drainage_pump":
            number = int(row["tag_code"][-1])
            cellar = row["building_part"]
            out[row["object_key"]] = {"id": f"{CELLAR_SHORT[cellar]}_{number}", "name": f"{CELLARS[cellar].split()[0]} pump {number}",
                                      "group": "drainage", "location_code": cellar, "standby": number in (1, 2), "number": number}
        elif row["object_class"] == "fire_pump":
            number = int(row["tag_code"][-1])
            out[row["object_key"]] = {"id": f"fire_{number}", "name": f"Fire pump {number}", "group": "fire",
                                      "location_code": row["building_part"], "standby": True, "number": number}
        else:
            out[row["object_key"]] = {"id": row["object_key"], "name": name, "group": "fans",
                                      "location_code": b.LOCATION_OF_TUBE.get(row["tube"], "other"), "standby": True,
                                      "number": int("".join(ch for ch in row["tag_code"][-2:] if ch.isdigit()) or 0)}
    return out


def pump_key(pump_id):
    return next(k for k, a in assets().items() if a["id"] == pump_id)


@lru_cache(maxsize=1)
@disk_cached
def _raw_runs():
    """Primary running episodes: drainage pumps (pump_running), fans (fan_running) and fire pumps (logbook state 'In')."""
    return query("""SELECT e.episode_id, e.object_key, o.object_class, epoch(e.start_utc) AS start_s, epoch(e.end_utc) AS end_s,
            e.duration_s, e.direction, e."window"
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.is_primary_for_analysis
          AND (e.family_group IN ('pump_running', 'fan_running')
               OR (o.object_class = 'fire_pump' AND e.family_group = 'other_state' AND e.state = 'In'))
        ORDER BY e.object_key, e.start_utc, e.episode_id""")


@lru_cache(maxsize=1)
@disk_cached
def _test_signals():
    """Per asset: moments of a test-active message and intervals of automatic test runs (fact_test_run)."""
    events = query("""SELECT e.object_key, epoch(e.ts_utc) AS ts FROM fact_event e JOIN dim_object o USING(object_key)
        WHERE e.stream = 'logbook' AND e.is_primary_for_analysis AND e.melding = 'Test actief'
          AND o.object_class IN ('drainage_pump', 'fire_pump', 'physical_fan') ORDER BY 1, 2""")
    runs = query("""SELECT object_key, epoch(start_utc) AS start_s, epoch(coalesce(outcome_utc, start_utc)) AS end_s FROM fact_test_run
        WHERE is_primary_for_analysis AND object_class IN ('drainage_pump', 'fire_pump', 'physical_fan') ORDER BY 1, 2""")
    out = defaultdict(list)
    for row in events:
        out[row["object_key"]].append((row["ts"], row["ts"]))
    for row in runs:
        out[row["object_key"]].append((row["start_s"], row["end_s"]))
    return {k: sorted(v) for k, v in out.items()}


def _is_test(key, moment):
    for left, right in _test_signals().get(key, []):
        if left - TEST_MARGIN_S <= moment <= right + TEST_MARGIN_S:
            return True
    return False


@lru_cache(maxsize=1)
@disk_cached
def runs():
    """d_run: one row per run with run type and flags. Run types: automatic test (a test-active signal or an automatic
    test run within 2 minutes of the start), manual exercise (night test window or maintenance mode without the
    test signal), operational otherwise."""
    info = assets()
    out = []
    previous_end = {}
    for row in _raw_runs():
        asset = info.get(row["object_key"])
        if asset is None:
            continue
        start, end = row["start_s"], row["end_s"]
        duration = (end - start) if end is not None else None
        last = previous_end.get(row["object_key"])
        gap = start - last if last is not None and start >= last else None
        previous_end[row["object_key"]] = end if end is not None else start
        night = se.in_night_window(start)
        maintenance = se.in_maintenance(start, asset["location_code"])
        if _is_test(row["object_key"], start):
            run_type = "automatic test"
        elif (night or maintenance) and asset["standby"]:
            # Manual exercise applies to rarely-running assets only; the working pumps (pump 3) run all night anyway.
            run_type = "manual exercise"
        else:
            run_type = "operational"
        out.append({"run_id": row["episode_id"], "asset": row["object_key"], "asset_id": asset["id"], "asset_name": asset["name"],
                    "asset_group": asset["group"], "location_code": asset["location_code"], "standby": asset["standby"],
                    "start": start, "end": end, "duration_s": duration, "gap_before_s": gap, "primary": True,
                    "direction": row["direction"], "run_type": run_type, "night_window": night, "in_maintenance": maintenance,
                    "in_mass_event": se.window_of(start) is not None,
                    "cascade": se.cascade_of(start, "JPA") if asset["group"] == "drainage" else None})
    return out


def _keep_location(run, filters):
    return filters.location == "all" or run["location_code"] == filters.location


def _select(filters, group="drainage", include_mass=False, include_maintenance=False, apply_exclusions=True):
    """Runs starting in the selected period and location, for one asset group (or all)."""
    start, end = b._period(filters)
    out = []
    for run in runs():
        if group != "all" and run["asset_group"] != group:
            continue
        if not (start <= run["start"] < end) or not _keep_location(run, filters):
            continue
        if apply_exclusions and ((run["in_mass_event"] and not include_mass) or (run["in_maintenance"] and not include_maintenance)):
            continue
        out.append(run)
    return out


def _local(epoch):
    return datetime.fromtimestamp(epoch, LOCAL)


def _day(epoch):
    return _local(epoch).date()


def _period_days(filters):
    start, end = b._period(filters)
    return b._days(start, end) if end > start else []


def _drainage_assets(filters):
    return {k: a for k, a in assets().items() if a["group"] == "drainage" and (filters.location == "all" or a["location_code"] == filters.location)}


def _cellars(filters):
    return [c for c in CELLARS if filters.location in ("all", c)]


# ---------------------------------------------------------------- data-driven cut-offs

@lru_cache(maxsize=1)
@disk_cached
def short_cycle_cutoff():
    """Short-cycle cut-off: first clear valley of log10(run length) of closed drainage pump runs in the operational
    period; fallback the 5th percentile."""
    lengths = [r["duration_s"] for r in runs() if r["asset_group"] == "drainage" and r["duration_s"] and r["start"] >= b.OP_START]
    p5 = float(np.quantile(lengths, SHORT_FALLBACK_Q)) if lengths else 0.0
    result = {"n": len(lengths), "p5_s": p5, "lengths_n": len(lengths), "curve": []}
    if len(lengths) < 20:
        result.update(proposal_s=p5, clear=False, basis=f"Too few runs (n = {len(lengths)}); the 5th percentile is used.")
        return result
    x = np.log10(np.clip(np.asarray(lengths, dtype=float), 0.5, None))
    bandwidth = float(np.std(x, ddof=1) * len(x) ** (-1 / 5)) or 0.05
    grid = np.linspace(x.min() - 0.3, x.max() + 0.3, 1500)
    density = np.zeros_like(grid)
    for chunk in np.array_split(x, max(1, len(x) // 4000 + 1)):
        density += np.exp(-0.5 * ((grid[:, None] - chunk[None, :]) / bandwidth) ** 2).sum(axis=1)
    density /= len(x) * bandwidth * np.sqrt(2 * np.pi)
    result["curve"] = [{"value_s": float(10 ** g), "density": float(d)} for g, d in zip(grid[::10], density[::10])]
    main = int(np.argmax(density))
    floor = 0.01 * density[main]
    # The valley below the main body: walking down from the main peak, the first point where the density falls under 1% of the peak.
    edge = main
    while edge > 0 and density[edge] >= floor:
        edge -= 1
    if edge > 0 and (x < grid[edge]).sum() < 0.05 * len(x):
        valley = float(10 ** grid[edge])
        proposal = float(min(READABLE_SHORT, key=lambda c: abs(np.log10(c) - grid[edge])))
        result.update(valley_s=valley, proposal_s=proposal, clear=True,
                      basis=(f"Valley below the main body of the log10(run length) density: the density falls under 1% of the main peak "
                             f"(at {fmt_duration(10 ** grid[main])}) at {fmt_duration(valley)}, rounded to {fmt_duration(proposal)}. "
                             f"The distribution has no separate peak of short runs, so this edge replaces the 'first valley'. "
                             f"n = {len(lengths):,} closed drainage pump runs in the operational period."))
    else:
        result.update(proposal_s=p5, clear=False, basis=(f"No valley below the main body of the run-length density, so the 5th percentile "
                                                         f"({fmt_duration(p5)}) is used; n = {len(lengths):,} closed drainage pump runs."))
    return result


# ---------------------------------------------------------------- daily table (logic flow step 3)

@lru_cache(maxsize=64)
@disk_cached
def _pump_daily(filters, include_mass, include_maintenance):
    """d_pump_daily: per drainage pump and local day, with day flags for mass events, cascades and maintenance mode."""
    cutoff = short_cycle_cutoff()["proposal_s"]
    days = _period_days(filters)
    selected = _select(filters, "drainage", include_mass, include_maintenance)
    by = defaultdict(list)
    for run in selected:
        by[(run["asset"], _day(run["start"]))].append(run)
    start, end = b._period(filters)
    mass_days = {_day(w["start"]) for w in se.mass_event_windows()["windows"] if start <= w["start"] < end}
    cascade_days = {_day(w["start"]) for w in se.cascade_windows()["windows"] if start <= w["start"] < end}
    maintenance_days = set()
    for items in se.maintenance_intervals().values():
        for left, right in items:
            if right > start and left < end:
                maintenance_days.update(b._days(max(left, start), min(right, end)))
    out = []
    for key, asset in sorted(_drainage_assets(filters).items(), key=lambda item: item[1]["id"]):
        for day in days:
            items = by.get((key, day), [])
            lengths = [r["duration_s"] for r in items if r["duration_s"] is not None]
            gaps = [r["gap_before_s"] for r in items if r["gap_before_s"] is not None]
            out.append({"pump": asset["name"], "pump_id": asset["id"], "cellar": CELLARS[asset["location_code"]], "location_code": asset["location_code"],
                        "date": day, "starts": len(items), "run_hours": sum(lengths) / 3600,
                        "median_run_s": median(lengths) if lengths else None,
                        "q25_run_s": float(np.quantile(lengths, 0.25)) if lengths else None,
                        "q75_run_s": float(np.quantile(lengths, 0.75)) if lengths else None,
                        "median_gap_s": median(gaps) if gaps else None, "short_cycles": sum(1 for v in lengths if v < cutoff),
                        "mass_event_day": day in mass_days, "cascade_day": day in cascade_days, "maintenance_day": day in maintenance_days})
    return out


def _cellar_daily(daily):
    """Per cellar and day: starts and run hours of all pumps."""
    cells = defaultdict(lambda: {"starts": 0, "run_hours": 0.0})
    flags = {}
    for row in daily:
        key = (row["location_code"], row["date"])
        cells[key]["starts"] += row["starts"]
        cells[key]["run_hours"] += row["run_hours"]
        flags[key] = (row["mass_event_day"], row["cascade_day"], row["maintenance_day"])
    return cells, flags


# ---------------------------------------------------------------- exercise monitor (logic flow step 4)

def _status(days_since, policy):
    if days_since is None:
        return "overdue"
    if days_since <= policy:
        return "OK"
    return "due" if days_since <= 1.5 * policy else "overdue"


@lru_cache(maxsize=1)
@disk_cached
def min_exercise_length():
    """DP-1: minimum exercise length. First clear valley of log10(run length) of the rarely-running assets, between very short
    artefact runs and real runs; fallback 1 minute (proposal)."""
    lengths = [r["duration_s"] for r in runs() if r["standby"] and r["duration_s"]]
    result = se.first_clear_valley(lengths, MIN_EXERCISE_FALLBACK_S, MIN_EXERCISE_READABLE)
    if result.get("clear"):
        result["basis"] = (f"First clear valley of the density of log10(run length) of rarely-running assets at {fmt_duration(result['valley_s'])}, "
                           f"rounded to {fmt_duration(result['proposal_s'])}; n = {result['n']:,} runs.")
    else:
        dips = ", ".join(f"{fmt_duration(d['valley_s'])} ({d['ratio'] * 100:.0f}% of the lower neighbouring peak)" for d in result.get("skipped", []))
        result["basis"] = (f"No clear valley in the density of log10(run length) of rarely-running assets (n = {result['n']:,} runs"
                           + (f"; dips at {dips}, clear means below 50%" if dips else "") + f"), so the fallback of {fmt_duration(MIN_EXERCISE_FALLBACK_S)} is used.")
    return result


def _counted(run, minimum):
    return run["duration_s"] is not None and run["duration_s"] >= minimum


@lru_cache(maxsize=64)
def _often_assets(filters, threshold=NIGHT_OPERATION_RUNS_PER_30D):
    """DP-2: assets with at least `threshold` operational runs per 30 days in the selection."""
    start, end = b._period(filters)
    days = max((end - start) / DAY, 1.0)
    counts = Counter(r["asset"] for r in runs() if start <= r["start"] < end and r["run_type"] == "operational")
    return frozenset(k for k, n in counts.items() if n / days * 30 >= threshold)


def typed(run, often):
    """Run type with DP-2: a night-window manual exercise of an asset that runs often is night operation."""
    if run["run_type"] == "manual exercise" and run["night_window"] and run["asset"] in often:
        return "night operation"
    return run["run_type"]


@lru_cache(maxsize=64)
def _exercise(filters, group, policy, as_of, minimum=None, threshold=NIGHT_OPERATION_RUNS_PER_30D):
    """d_exercise per rarely-running asset: last counted run (any type and per type) up to the as-of date, days since, runs per
    type in the selection and the policy status. DP-1: only runs of at least the minimum exercise length count; an asset without
    a counted run is never exercised in the data (days from 1 June 2026, overdue). The mass and maintenance toggles do not apply."""
    moment = b._midnight(as_of + timedelta(days=1))
    start, end = b._period(filters)
    minimum = min_exercise_length()["proposal_s"] if minimum is None else minimum
    often = _often_assets(filters, threshold)
    rows = []
    by_asset = defaultdict(list)
    for run in runs():
        by_asset[run["asset"]].append(run)
    for key, asset in sorted(assets().items(), key=lambda item: (item[1]["group"], item[1]["location_code"], item[1]["number"], item[0])):
        if not asset["standby"] or (group != "all" and asset["group"] != group):
            continue
        if filters.location != "all" and asset["location_code"] != filters.location:
            continue
        history = [r for r in by_asset.get(key, []) if r["start"] < moment and _counted(r, minimum)]
        last = history[-1] if history else None
        last_by = {t: max((r["start"] for r in history if typed(r, often) == t), default=None) for t in RUN_TYPES}
        in_selection = Counter(typed(r, often) for r in by_asset.get(key, []) if start <= r["start"] < end and _counted(r, minimum))
        short = sum(1 for r in by_asset.get(key, []) if start <= r["start"] < end and not _counted(r, minimum))
        # Calendar days from the local date of the last counted run (or the first data day) to the as-of date.
        days_since = (as_of - _day(last["start"])).days if last else (as_of - FIRST_DATA_DAY).days
        limit = FAN_POLICY_DAYS if asset["group"] == "fans" else policy
        rows.append({"asset": asset["name"], "asset_group": GROUP_LABELS[asset["group"]], "group_id": asset["group"],
                     "location_code": asset["location_code"], "last_run": _local(last["start"]) if last else None,
                     "last_run_type": typed(last, often) if last else NEVER, "never_exercised": last is None,
                     "last_automatic_test": _local(last_by["automatic test"]) if last_by["automatic test"] else None,
                     "last_manual_exercise": _local(last_by["manual exercise"]) if last_by["manual exercise"] else None,
                     "last_operational": _local(last_by["operational"]) if last_by["operational"] else None,
                     "days_since": days_since, "runs_automatic": in_selection.get("automatic test", 0),
                     "runs_manual": in_selection.get("manual exercise", 0), "runs_night": in_selection.get("night operation", 0),
                     "runs_operational": in_selection.get("operational", 0), "runs_too_short": short,
                     "policy_days": limit, "status": "overdue" if last is None else _status(days_since, limit), "asset_key": key})
    rows.sort(key=lambda r: (-(r["days_since"] if r["days_since"] is not None else 10 ** 6), r["asset"]))
    return rows


def _standby_days(as_of, cellar):
    """Calendar days from the local date of the last run of the cellar's standby pumps (1 and 2) to the as-of date."""
    moment = b._midnight(as_of + timedelta(days=1))
    last = max((r["start"] for r in runs() if r["asset_group"] == "drainage" and r["standby"] and r["location_code"] == cellar
                and r["start"] < moment), default=None)
    return ((as_of - _day(last)).days, _local(last)) if last else (None, None)


# ---------------------------------------------------------------- result helper

LABELS = {"pump": "Pump", "cellar": "Cellar", "date": "Date", "starts": "Starts", "run_hours": "Run hours", "median_run_s": "Median run length",
          "median_gap_s": "Median gap between runs", "short_cycles": "Short cycles", "share_pct": "Share of the cellar's starts",
          "hours_share_pct": "Share of the cellar's run hours", "busiest_day": "Busiest day", "busiest_day_starts": "Starts on the busiest day",
          "last_run": "Last run", "asset": "Asset", "asset_group": "Group", "last_run_type": "Type of the last run", "days_since": "Days since last run",
          "runs_automatic": "Automatic tests", "runs_manual": "Manual exercises", "runs_operational": "Operational runs", "runs_night": "Night operation", "runs_too_short": "Runs too short to count", "status": "Status",
          "policy_days": "Policy (days)", "measure": "Measure", "value": "Value", "normal_band": "Normal band", "flags": "Flags",
          "slope_per_month": "Slope per month", "ci_text": "95% interval", "p": "p-value", "label": "Reading", "series": "Series",
          "start_local": "Start", "end_local": "End", "duration_s": "Run length", "run_type": "Run type", "hour": "Hour of day",
          "north_starts": "North starts", "south_starts": "South starts", "bin_left_s": "From", "bin_right_s": "To", "runs": "Runs",
          "last_automatic_test": "Last automatic test", "last_manual_exercise": "Last manual exercise", "last_operational": "Last operational run",
          "starts_7d": "Starts, 7-day average", "run_hours_7d": "Run hours, 7-day average", "q25_run_s": "25th percentile run length",
          "q75_run_s": "75th percentile run length", "kind": "Kind", "gap_before_s": "Gap before"}
FORMATS = {"run_hours": "number", "run_hours_7d": "number", "starts_7d": "number", "days_since": "number", "policy_days": "number", "value": "number",
           "slope_per_month": "number", "p": "pvalue", "date": "timestamp", "busiest_day": "timestamp"}


def _scope(filters, extra=None):
    location = {"all": "All locations", "T.81": "North pump cellar", "T.95": "South pump cellar", "T.10": "Tube 1", "T.20": "Tube 2",
                "T.00": "Station platform"}[filters.location]
    parts = [f"{filters.date_from:%d %b} to {filters.date_to:%d %b %Y}", location]
    if extra:
        parts.extend(extra if isinstance(extra, list) else [extra])
    parts.append("Commissioning included" if filters.include_commissioning else "Operational period")
    parts.append("Local time")
    return " | ".join(parts)


def _workload_scope(filters, include_mass, include_maintenance, extra=None):
    items = ["Drainage pumps", "Mass events included" if include_mass else "Mass events excluded",
             "Maintenance mode included" if include_maintenance else "Maintenance mode excluded"]
    if extra:
        items.extend(extra if isinstance(extra, list) else [extra])
    return _scope(filters, items)


def _result(id, title, filters, data, *, scope, headline=None, n=None, caveats=None, hint=None, tables=None):
    records = json_safe(data or [])
    names = list(dict.fromkeys(name for record in records for name in record))
    columns = [Column(name=name, label_en=LABELS.get(name, name.replace("_", " ").capitalize()),
                      unit="percent" if name.endswith("_pct") else "seconds" if name.endswith("_s") else None,
                      format=FORMATS.get(name) or infer_format(name)) for name in names]
    return AnalysisResult(id=id, title=title, data=records, columns=columns, headline=[Metric(**item) for item in (headline or [])],
                          n=len(records) if n is None else n, caveats=caveats or [],
                          provenance={"tables": tables or TABLES, "labels": "Foundation dictionary display names; pump and cellar names shortened."},
                          chart_hint={"scope_caption": scope, "empty_message": EMPTY,
                                      "source_note": f"{SOURCE}, {filters.date_from:%d %B} to {filters.date_to:%d %B %Y}", **json_safe(hint or {})})


COMMON_DOC = ("A cellar is an underground pit at the low point of the tunnel where water collects; each has three pumps, pump 3 doing the daily work and pumps 1 and 2 standing by. "
              "Runs that start in a system-wide event (mass event) or in maintenance mode are left out unless included. "
              "Pump capacity is unknown, so run hours are a relative measure of water inflow, not a volume.")


# ---------------------------------------------------------------- KPIs

@register(id="pump_kpis", question="How much did the drainage pumps work, how much does each cellar rely on one pump, and which standby assets have not run for a long time?",
          when_to_use="Use for the headline numbers of the Pumps and standby assets page.",
          how_to_read="Pump starts count drainage pump runs (one running episode each) in the selection; run hours add their durations (closed runs only). Reliance is the share of a cellar's starts made by its busiest pump. Standby pumps idle is the number of days since pump 1 or 2 of the cellar last ran, as of the chosen date. Assets due for exercise counts rarely-running assets of the chosen group whose days since the last run exceed the exercise policy (due up to 1.5 times the policy, overdue beyond). The busiest day is the day with the most starts per cellar. " + COMMON_DOC,
          outputs="Metrics D-K1 to D-K6 (per cellar where relevant) and one data row with the values.")
def pump_kpis(filters: Filters, asset_group: AssetGroup = "drainage", policy: Policy = DEFAULT_POLICY, as_of: date = DEFAULT_AS_OF,
              include_maintenance: bool = False, include_mass: bool = False):
    selected = _select(filters, "drainage", include_mass, include_maintenance)
    daily = _pump_daily(filters, include_mass, include_maintenance)
    cells, _ = _cellar_daily(daily)
    exercise = _exercise(filters, asset_group, policy, as_of)
    values = {"starts": len(selected)}
    headline = [dict(id="D-K1", label="Pump starts", value=len(selected), unit="starts")]
    for cellar in _cellars(filters):
        short = CELLAR_SHORT[cellar]
        cellar_runs = [r for r in selected if r["location_code"] == cellar]
        counts = Counter(r["asset_name"] for r in cellar_runs)
        hours = defaultdict(float)
        for r in cellar_runs:
            if r["duration_s"] is not None:
                hours[r["asset_name"]] += r["duration_s"] / 3600
        busiest = counts.most_common(1)[0] if counts else (None, 0)
        reliance = busiest[1] / len(cellar_runs) * 100 if cellar_runs else None
        idle, last = _standby_days(as_of, cellar)
        peak = max(((day, v["starts"]) for (c, day), v in cells.items() if c == cellar), key=lambda item: (item[1], item[0]), default=(None, 0))
        pump3 = f"{CELLARS[cellar].split()[0]} pump 3"
        values.update({f"{short}_pump3_hours": hours.get(pump3, 0.0), f"{short}_reliance_pct": reliance, f"{short}_busiest_pump": busiest[0],
                       f"{short}_standby_idle_days": idle, f"{short}_standby_last_run": last, f"{short}_busiest_day": peak[0],
                       f"{short}_busiest_day_starts": peak[1], f"{short}_starts": len(cellar_runs)})
        headline += [dict(id=f"D-K2-{short}", label=f"Run hours, {pump3}", value=hours.get(pump3, 0.0), unit="h"),
                     dict(id=f"D-K3-{short}", label=f"Reliance, {CELLARS[cellar].lower()}", value=reliance, unit="percent"),
                     dict(id=f"D-K4-{short}", label=f"Standby pumps idle, {CELLARS[cellar].lower()}", value=idle, unit="days"),
                     dict(id=f"D-K6-{short}", label=f"Busiest day, {CELLARS[cellar].lower()}" + (f" ({peak[0]:%d %b})" if peak[0] else ""), value=peak[1], unit="starts")]
    due = sum(1 for r in exercise if r["status"] in ("due", "overdue"))
    values["assets_due"] = due
    headline.insert(len(headline), dict(id="D-K5", label="Assets due for exercise", value=due, unit="assets"))
    order = ["D-K1", "D-K2", "D-K3", "D-K4", "D-K5", "D-K6"]
    headline.sort(key=lambda m: order.index(m["id"][:4]))
    return _result("pump_kpis", f"The drainage pumps started {len(selected):,} times" if selected else EMPTY, filters, [values], n=len(selected),
                   scope=_workload_scope(filters, include_mass, include_maintenance, [f"Exercise: {GROUP_LABELS[asset_group].lower()}", f"Policy {policy} days (fans {FAN_POLICY_DAYS})", f"As of {as_of:%d %b %Y}"]),
                   headline=headline, hint={"as_of": as_of.isoformat(), "policy": policy, "asset_group": asset_group})


# ---------------------------------------------------------------- D-C1 share, D-T1 summary

def _pump_rows(filters, include_mass, include_maintenance):
    selected = _select(filters, "drainage", include_mass, include_maintenance)
    cutoff = short_cycle_cutoff()["proposal_s"]
    daily = _pump_daily(filters, include_mass, include_maintenance)
    rows = []
    for key, asset in sorted(_drainage_assets(filters).items(), key=lambda item: item[1]["id"]):
        items = [r for r in selected if r["asset"] == key]
        cellar_items = [r for r in selected if r["location_code"] == asset["location_code"]]
        lengths = [r["duration_s"] for r in items if r["duration_s"] is not None]
        cellar_hours = sum(r["duration_s"] for r in cellar_items if r["duration_s"] is not None) / 3600
        gaps = [r["gap_before_s"] for r in items if r["gap_before_s"] is not None]
        days = [d for d in daily if d["pump_id"] == asset["id"]]
        peak = max(days, key=lambda d: (d["starts"], d["date"]), default=None)
        last = max((r["start"] for r in runs() if r["asset"] == key), default=None)
        rows.append({"pump": asset["name"], "cellar": CELLARS[asset["location_code"]], "starts": len(items), "run_hours": sum(lengths) / 3600,
                     "share_pct": len(items) / len(cellar_items) * 100 if cellar_items else 0.0,
                     "hours_share_pct": (sum(lengths) / 3600) / cellar_hours * 100 if cellar_hours else 0.0,
                     "median_run_s": median(lengths) if lengths else None, "median_gap_s": median(gaps) if gaps else None,
                     "short_cycles": sum(1 for v in lengths if v < cutoff),
                     "busiest_day": peak["date"] if peak and peak["starts"] else None, "busiest_day_starts": peak["starts"] if peak else 0,
                     "last_run": _local(last) if last else None, "pump_id": asset["id"], "location_code": asset["location_code"]})
    return rows


@register(id="pump_share", question="Which pump does the work in each cellar?",
          when_to_use="Use for the share of starts and run hours per pump.",
          how_to_read="Each cellar has three pumps. The bars split the cellar's starts and its run hours over the pumps; each bar sums to 100%. " + COMMON_DOC,
          outputs="One row per pump: cellar, starts, share of the cellar's starts, run hours, share of the cellar's run hours.")
def pump_share(filters: Filters, include_maintenance: bool = False, include_mass: bool = False):
    rows = _pump_rows(filters, include_mass, include_maintenance)
    data = [{k: r[k] for k in ("pump", "cellar", "starts", "share_pct", "run_hours", "hours_share_pct", "pump_id", "location_code")} for r in rows]
    top = [r for r in data if r["pump_id"].endswith("_3")]
    title = ("Pump 3 does almost all the work in both cellars" if top and all(r["share_pct"] > 99 for r in top) and len(top) == 2 else
             f"{max(data, key=lambda r: r['share_pct'])['pump']} does most of the work" if any(r["starts"] for r in data) else EMPTY)
    return _result("pump_share", title, filters, data if any(r["starts"] for r in data) else [], n=sum(r["starts"] for r in data),
                   scope=_workload_scope(filters, include_mass, include_maintenance))


@register(id="pump_summary", question="How did each drainage pump work: starts, run hours, run lengths, gaps and short cycles?",
          when_to_use="Use for the pump summary table.",
          how_to_read="One row per pump. Share is the pump's share of its cellar's starts. A short cycle is a run shorter than the data-driven cut-off; frequent short starts are hard on motors. The busiest day is the pump's day with most starts; last run is its latest run in the whole data. " + COMMON_DOC,
          outputs="D-T1 rows: pump, cellar, starts, run hours, share, median run length, median gap, short cycles, busiest day, last run.")
def pump_summary(filters: Filters, include_maintenance: bool = False, include_mass: bool = False):
    rows = _pump_rows(filters, include_mass, include_maintenance)
    return _result("pump_summary", f"{sum(r['starts'] for r in rows):,} starts over {len(rows)} pumps" if rows else EMPTY, filters, rows,
                   n=len(rows), scope=_workload_scope(filters, include_mass, include_maintenance),
                   hint={"short_cutoff_s": short_cycle_cutoff()["proposal_s"]})


# ---------------------------------------------------------------- D-C2, D-C6, D-S4 daily series

def _signed(value):
    text = f"{value:.2f}"
    return "0.00" if text == "-0.00" else text


def _rolling(values, window=7):
    out = []
    for i in range(len(values)):
        chunk = values[max(0, i - window + 1):i + 1]
        out.append(sum(chunk) / len(chunk))
    return out


@register(id="pump_daily", question="How many times did the pumps start each day, and did the water inflow change?",
          when_to_use="Use for daily pump starts, the relative water inflow and the change point.",
          how_to_read="Daily starts and run hours of all pumps per cellar, with a 7-day average. Days with a system-wide event, a cascade or maintenance mode are flagged. The relative inflow index is the daily run hours: more water means longer and more frequent pumping. The change point is the single date that best splits a series into a level before and a level after (the split that most reduces the squared error); it is indicative. " + COMMON_DOC,
          outputs="One row per cellar and day: starts, run hours, 7-day averages and day flags; the peaks, change points and shaded periods in the hint.")
def pump_daily(filters: Filters, include_maintenance: bool = False, include_mass: bool = False):
    daily = _pump_daily(filters, include_mass, include_maintenance)
    cells, flags = _cellar_daily(daily)
    data, hint_points = [], {}
    for cellar in _cellars(filters):
        days = sorted(day for (c, day) in cells if c == cellar)
        starts = [cells[(cellar, d)]["starts"] for d in days]
        hours = [cells[(cellar, d)]["run_hours"] for d in days]
        for d, s_, h, s7, h7 in zip(days, starts, hours, _rolling(starts), _rolling(hours)):
            mass, cascade, maint = flags[(cellar, d)]
            data.append({"cellar": CELLARS[cellar], "location_code": cellar, "date": d, "starts": s_, "run_hours": h,
                         "starts_7d": s7, "run_hours_7d": h7, "mass_event_day": mass, "cascade_day": cascade, "maintenance_day": maint})
        peaks = sorted(zip(days, starts), key=lambda item: (-item[1], item[0]))[:3]
        points = {"peaks": [{"date": d.isoformat(), "starts": s_} for d, s_ in peaks if s_]}
        for name, series in (("starts", starts), ("run_hours", hours)):
            cp = single_change_point(series)
            if cp:
                points[f"change_{name}"] = {"date": days[cp["index"]].isoformat(), "before": cp["before"], "after": cp["after"], "reduction": cp["reduction"]}
        hint_points[CELLAR_SHORT[cellar]] = points
    start, end = b._period(filters)
    shades = ([{"kind": "System-wide event", "start_local": _local(w["start"]).isoformat(), "end_local": _local(w["end"]).isoformat()}
               for w in se.mass_event_windows()["windows"] if start <= w["start"] < end]
              + [{"kind": "Cascade", "start_local": _local(w["start"]).isoformat(), "end_local": _local(w["end"]).isoformat()}
                 for w in se.cascade_windows()["windows"] if start <= w["start"] < end and not w["in_mass_event"]]
              + [{"kind": "Maintenance mode", "start_local": _local(max(l, start)).isoformat(), "end_local": _local(min(r, end)).isoformat()}
                 for items in se.maintenance_intervals().values() for l, r in items if r > start and l < end])
    south = hint_points.get("south", {}).get("change_starts")
    headline = [dict(id="D-K1-daily-total", label="Starts in the daily series", value=sum(r["starts"] for r in data), unit="starts")]
    if south:
        headline += [dict(id="D-S4-date", label="Change point in daily south starts", value=south["date"], unit="date"),
                     dict(id="D-S4-before", label="South starts per day before the change point", value=south["before"], unit="starts per day"),
                     dict(id="D-S4-after", label="South starts per day after the change point", value=south["after"], unit="starts per day"),
                     dict(id="D-S4-reduction", label="Share of squared error removed by the split", value=south["reduction"] * 100, unit="percent")]
    shown = " and ".join(CELLAR_SHORT[c] for c in _cellars(filters))
    title = f"Daily pump starts, {shown}" if data else EMPTY
    if data and south:
        title = f"Daily pump starts, {shown}: the south level changed on {datetime.fromisoformat(south['date']):%d %B}"
    return _result("pump_daily", title, filters, data if any(r["starts"] for r in data) else [], n=len(data),
                   scope=_workload_scope(filters, include_mass, include_maintenance), headline=headline,
                   hint={"points": hint_points, "shades": shades},
                   caveats=["The change point is indicative: one split is forced, and daily counts are not independent."])


# ---------------------------------------------------------------- D-C3, D-T6, D-S2 wear trend

@register(id="run_length_trend", question="Do the working pumps show signs of wear: is the run length per start or the number of starts drifting?",
          when_to_use="Use for the run length chart, the wear trend table and the trend statistic.",
          how_to_read="For pump 3 in each cellar: the daily median run length with the middle half of runs (25th to 75th percentile). The Theil-Sen slope is a robust straight-line fit (the median of the slopes between all pairs of days); the Mann-Kendall test asks whether the series moves steadily up or down (a small p-value means a steady trend). A pump that needs longer runs for the same water, or starts more often, may be wearing. Indicative: rain and inflow drive both measures. " + COMMON_DOC,
          outputs="Rows of kind 'daily' (pump, date, median, 25th and 75th percentile run length, starts) and kind 'trend'.")
def run_length_trend(filters: Filters, include_maintenance: bool = False, include_mass: bool = False):
    daily = [d for d in _pump_daily(filters, include_mass, include_maintenance) if d["pump_id"].endswith("_3")]
    data = []
    for d in daily:
        data.append({"kind": "daily", "pump": d["pump"], "pump_id": d["pump_id"], "date": d["date"], "median_run_s": d["median_run_s"],
                     "q25_run_s": d["q25_run_s"], "q75_run_s": d["q75_run_s"], "starts": d["starts"]})
    start = b._period(filters)[0]
    trends = []
    for pump_id in sorted({d["pump_id"] for d in daily}):
        rows = [d for d in daily if d["pump_id"] == pump_id]
        for series, key, unit in (("Median run length", "median_run_s", "seconds"), ("Daily starts", "starts", "starts")):
            points = [((b._midnight(d["date"]) - start) / DAY, d[key]) for d in rows if d[key] is not None]
            if len(points) < 10:
                continue
            x, y = zip(*points)
            slope, intercept, low, high = theil_sen(x, y)
            mk = mann_kendall(y)
            label = ("rising" if slope > 0 else "falling") if mk["p"] is not None and mk["p"] < 0.05 else "no clear trend"
            # Proposal: a steady trend smaller than 1% of the median per month is reported as negligible in practice.
            if label != "no clear trend" and abs(slope * DAYS_PER_MONTH) < PRACTICAL_SHARE * float(np.median(y)):
                label = f"{label}, but negligible (under 1% of the median per month)"
            trends.append({"kind": "trend", "pump": rows[0]["pump"], "pump_id": pump_id, "series": series, "unit": unit,
                           "slope_per_month": slope * DAYS_PER_MONTH, "ci_low": low * DAYS_PER_MONTH, "ci_high": high * DAYS_PER_MONTH,
                           "ci_text": f"{_signed(low * DAYS_PER_MONTH)} to {_signed(high * DAYS_PER_MONTH)}", "p": mk["p"], "label": label,
                           "intercept": intercept, "x0_date": filters.date_from.isoformat() if not filters.include_commissioning else b._local(start).date().isoformat(),
                           "days": len(points)})
    data += trends
    run = [t for t in trends if t["series"] == "Median run length"]
    if run and all("negligible" in t["label"] or t["label"] == "no clear trend" for t in run):
        title = "Run length per start stays flat: no wear signal in pump 3 (" + ", ".join(f"{t['slope_per_month']:+.2f} s per month" for t in run) + ")"
    elif run:
        title = "Run length per start over time: " + "; ".join(f"{t['pump']} {t['label']} ({t['slope_per_month']:+.2f} s per month)" for t in run)
    else:
        title = "Run length per start over time" if data else EMPTY
    return _result("run_length_trend", title, filters, data if any(d.get("starts") for d in data if d["kind"] == "daily") else [],
                   n=len(daily), scope=_workload_scope(filters, include_mass, include_maintenance, "Pump 3 in each cellar"),
                   headline=[dict(id=f"D-S2-{t['pump_id']}-{'run' if t['series'].startswith('Median') else 'starts'}", label=f"{t['pump']}: {t['series'].lower()} slope per month",
                                  value=t["slope_per_month"], unit=t["unit"] + " per month") for t in trends],
                   hint={"start_epoch": start},
                   caveats=["Indicative: days are not independent and water inflow, not wear alone, drives run length and starts."])


# ---------------------------------------------------------------- D-C4 heatmap

@register(id="pump_start_heatmap", question="At what time of day do the pumps start?",
          when_to_use="Use for the hour-of-day heatmap of pump starts per cellar.",
          how_to_read="Each cell counts the starts of all pumps of a cellar that began in that local hour of the day, over the whole selection. The night test window (01:00 to 03:00, when tests and technicians run equipment) is marked. " + COMMON_DOC,
          outputs="One row per cellar and hour with starts; cells sum to the pump starts KPI.")
def pump_start_heatmap(filters: Filters, include_maintenance: bool = False, include_mass: bool = False):
    selected = _select(filters, "drainage", include_mass, include_maintenance)
    cells = Counter((r["location_code"], _local(r["start"]).hour) for r in selected)
    data = [{"cellar": CELLARS[c], "location_code": c, "hour": h, "starts": cells.get((c, h), 0)} for c in _cellars(filters) for h in range(24)] if selected else []
    peak = max(data, key=lambda r: r["starts"]) if data else None
    title = f"When pumps start: most often in the {peak['cellar'].lower()} around {peak['hour']:02d}:00" if peak else EMPTY
    return _result("pump_start_heatmap", title, filters, data, n=len(selected), scope=_workload_scope(filters, include_mass, include_maintenance),
                   hint={"night_window": [se.NIGHT_START_H, se.NIGHT_END_H], "total": len(selected)})


# ---------------------------------------------------------------- D-C5, D-S1 short cycles

@register(id="short_cycles", question="How long do pump runs last, and how many are short cycles?",
          when_to_use="Use for the run-length histogram and the data-driven cut-offs.",
          how_to_read="Run lengths of drainage pump runs on a logarithmic axis. The short-cycle cut-off is the lower edge of the main body of the run-length distribution (a kernel density estimate, a smoothed histogram, of log run length): the length where the density falls under 1% of its peak, rounded. The runs form one main body without a separate peak of short runs, so this edge replaces a first valley; without such an edge the 5th percentile is used. Frequent short starts are hard on motors. The anomaly band is the median plus or minus 3.5 robust deviations (based on the median absolute deviation). Both are proposals; the sensitivity table shows how the counts change. " + COMMON_DOC,
          outputs="Histogram bins of run length; the cut-off with its basis, the share of short cycles and a sensitivity table in the headline and hint.")
def short_cycles(filters: Filters, include_maintenance: bool = False, include_mass: bool = False):
    selected = [r for r in _select(filters, "drainage", include_mass, include_maintenance) if r["duration_s"] is not None]
    cut = short_cycle_cutoff()
    lengths = np.clip([r["duration_s"] for r in selected], 1, None)
    edges = np.logspace(0, 5, 41)
    counts, _ = np.histogram(lengths, bins=edges) if len(lengths) else (np.zeros(40), edges)
    data = [{"bin_left_s": float(edges[i]), "bin_right_s": float(edges[i + 1]), "runs": int(counts[i])} for i in range(len(counts)) if counts[i]]
    short = int(sum(1 for v in lengths if v < cut["proposal_s"]))
    share = short / len(lengths) * 100 if len(lengths) else None
    sensitivity = [{"cutoff_s": c, "short_cycles": int(sum(1 for v in lengths if v < c)),
                    "share_pct": float(sum(1 for v in lengths if v < c) / len(lengths) * 100) if len(lengths) else None}
                   for c in sorted({10, 20, 30, 60, int(cut["proposal_s"])})]
    anomaly_sensitivity = []
    daily = [d for d in _pump_daily(filters, include_mass, include_maintenance) if d["pump_id"].endswith("_3")]
    for k in (3.0, ANOMALY_K, 4.0):
        anomaly_sensitivity.append({"k": k, "anomaly_days": len(_anomalies(daily, k))})
    title = (f"Short starts are rare: {short:,} of {len(lengths):,} runs ({share:.2f}%) are shorter than {fmt_duration(cut['proposal_s'])}"
             if share is not None else EMPTY)
    return _result("short_cycles", title, filters, data, n=len(lengths), scope=_workload_scope(filters, include_mass, include_maintenance),
                   headline=[dict(id="D-S1-cutoff", label="Short-cycle cut-off (proposal)", value=cut["proposal_s"], unit="seconds"),
                             dict(id="D-S1-short", label="Short cycles", value=short, unit="runs"),
                             dict(id="D-S1-share", label="Share of short cycles", value=share, unit="percent"),
                             dict(id="D-S1-anomaly-k", label="Anomaly band width (robust deviations, proposal)", value=ANOMALY_K, unit=None)],
                   hint={"cutoff_s": cut["proposal_s"], "basis": cut["basis"], "valley_s": cut.get("valley_s"), "p5_s": cut["p5_s"],
                         "sensitivity": sensitivity, "anomaly_sensitivity": anomaly_sensitivity, "curve": cut.get("curve", []),
                         "fire_pump_basis": "Fire pump runs come from the logbook running state ('In'), so no motor-current threshold is needed."})


# ---------------------------------------------------------------- D-C7, D-T5 drill-down

@lru_cache(maxsize=1)
@disk_cached
def _pump_events():
    return query("""SELECT e.object_key, epoch(e.ts_utc) AS ts, e.melding, e.failure_broad FROM fact_event e JOIN dim_object o USING(object_key)
        WHERE e.stream = 'logbook' AND e.is_primary_for_analysis AND o.object_class IN ('drainage_pump', 'drainage_cellar')
          AND (e.failure_broad OR e.failure_strict) ORDER BY e.ts_utc""")


@register(id="pump_day_detail", question="What did one pump do on one day: its runs, alarms, maintenance mode and the night test window?",
          when_to_use="Use for the pump drill-down timeline and its run table.",
          how_to_read="Bars are the pump's runs on the chosen local day; markers are alarms or faults of the pump or its cellar; shaded bands are maintenance mode, the night test window (01:00 to 03:00) and system-wide events. The run type says whether a run was an automatic test, a manual exercise (night window or maintenance mode without a test signal, standby assets only), night operation (a night-window run of an asset that runs often) or operational. All runs are shown, also in system-wide events and maintenance mode.",
          outputs="Rows of kind 'run' and kind 'alarm', 'band'.")
def pump_day_detail(filters: Filters, pump: PumpId = DEFAULT_PUMP, day: date = DEFAULT_DAY):
    key = pump_key(pump)
    asset = assets()[key]
    left, right = b._midnight(day), b._midnight(day + timedelta(days=1))
    data = []
    for run in runs():
        if run["asset"] == key and left <= run["start"] < right:
            data.append({"kind": "run", "start_local": _local(run["start"]), "end_local": _local(run["end"]) if run["end"] else None,
                         "duration_s": run["duration_s"], "gap_before_s": run["gap_before_s"], "run_type": run["run_type"]})
    cellar_key = next((k for k in [f"*{asset['location_code']}=JPA{'600' if asset['location_code'] == 'T.81' else '700'}"]), None)
    for event in _pump_events():
        if event["object_key"] in (key, cellar_key) and left <= event["ts"] < right:
            data.append({"kind": "alarm", "start_local": _local(event["ts"]), "label": event["melding"],
                         "source": "pump" if event["object_key"] == key else "cellar"})
    # Wall-clock local times (25 October has 25 hours: clocks go back at 03:00).
    bands = [("Night test window", datetime.combine(day, time(se.NIGHT_START_H), LOCAL).timestamp(),
              datetime.combine(day, time(se.NIGHT_END_H), LOCAL).timestamp())]
    bands += [("Maintenance mode", l, r) for code, items in se.maintenance_intervals().items() if code in ("T.00", asset["location_code"])
              for l, r in items if r > left and l < right]
    bands += [("System-wide event", w["start"], w["end"]) for w in se.mass_event_windows()["windows"] if w["end"] > left and w["start"] < right]
    for label, l, r in bands:
        data.append({"kind": "band", "label": label, "start_local": _local(max(l, left)), "end_local": _local(min(r, right))})
    n_runs = sum(1 for r in data if r["kind"] == "run")
    title = f"{asset['name']} on {day.day} {day:%B %Y}: {n_runs} runs" if n_runs else f"{asset['name']} on {day.day} {day:%B %Y}: no runs"
    return _result("pump_day_detail", title, filters, data if n_runs else [], n=n_runs,
                   scope=f"{day.day} {day:%B %Y} | {asset['name']} | All runs shown | Local time",
                   hint={"pump": pump, "pump_name": asset["name"], "day": day.isoformat(),
                         "source_note": f"{SOURCE}, {day.day} {day:%B %Y}",
                         "empty_message": f"{asset['name']} did not run on {day.day} {day:%B %Y}. Choose another day or pump."})


# ---------------------------------------------------------------- D-C8, D-T3, D-S6 exercise status

@register(id="exercise_status", question="Are the assets that rarely switch on still being run, and which are due for exercise?",
          when_to_use="Use for the exercise monitor: days since the last run per standby asset, the exercise table and the exercise risk.",
          how_to_read="Rarely-running assets are the standby drainage pumps (pumps 1 and 2 in each cellar), the two fire pumps and all 32 fans. An exercise is a run of at least the minimum exercise length (a data-driven proposal: the first clear dip in the run-length distribution of these assets, otherwise 1 minute), so very short artefact runs do not count; an asset without such a run is never exercised in the data (days counted from 1 June 2026, status overdue). Run types: automatic test (a test-active signal), manual exercise (a run in the night test window or in maintenance mode without the test signal), night operation (a night-window run of an asset that runs often, at least 4 operational runs per 30 days) or operational demand. Status compares the days since the last run (as of the chosen date) with the exercise policy: OK within the policy, due up to 1.5 times the policy, overdue beyond. Fans use 31 days (ProRail's example of a monthly test, Given); pumps and fire pumps use the selected policy (default 90 days, an assumption). The standby readiness note is reliance (the busiest pump's share of a cellar's starts) multiplied by the days since the cellar's standby pumps last ran: a high value means the cellar depends on one pump while its backups have not run for a long time.",
          outputs="D-T3 rows sorted by days since the last run: asset, group, last run, its run type, days since, runs per type in the selection, policy, status; status counts and the readiness note per cellar in the headline.")
def exercise_status(filters: Filters, asset_group: AssetGroup = "drainage", policy: Policy = DEFAULT_POLICY, as_of: date = DEFAULT_AS_OF):
    rows = _exercise(filters, asset_group, policy, as_of)
    counts = Counter(r["status"] for r in rows)
    minimum = min_exercise_length()
    sensitivity = []
    for value in sorted({*MIN_EXERCISE_SENSITIVITY, float(minimum["proposal_s"])}):
        variant = _exercise(filters, asset_group, policy, as_of, value)
        c = Counter(r["status"] for r in variant)
        sensitivity.append({"minimum_s": value, "never_exercised": sum(r["never_exercised"] for r in variant), "OK": c.get("OK", 0),
                            "due": c.get("due", 0), "overdue": c.get("overdue", 0)})
    every = _exercise(filters, asset_group, policy, as_of, 0.0)
    before = Counter(r["status"] for r in every)
    selection = _select(filters.model_copy(update={"location": "all"}), "drainage", True, True, apply_exclusions=False)
    headline = [dict(id=f"D-S6-{status}", label=f"Assets {status}", value=counts.get(status, 0), unit="assets") for status in ("OK", "due", "overdue")]
    notes = {}
    for cellar in CELLARS:
        cellar_runs = [r for r in selection if r["location_code"] == cellar]
        busiest = Counter(r["asset_name"] for r in cellar_runs).most_common(1)
        reliance = busiest[0][1] / len(cellar_runs) if cellar_runs else None
        idle, last = _standby_days(as_of, cellar)
        note = reliance * idle if reliance is not None and idle is not None else None
        notes[CELLAR_SHORT[cellar]] = {"reliance": reliance, "idle_days": idle, "note": note, "last_standby_run": last.isoformat() if last else None}
        headline.append(dict(id=f"D-S6-readiness-{CELLAR_SHORT[cellar]}", label=f"Standby readiness note, {CELLARS[cellar].lower()} (reliance x days idle)", value=note, unit="days"))
    overdue = [r for r in rows if r["status"] == "overdue"]
    due = [r for r in rows if r["status"] == "due"]
    never = [r for r in rows if r["never_exercised"]]
    title = (f"Standby assets: {len(overdue)} of {len(rows)} overdue and {len(due)} due for exercise"
             + (f"; {len(never)} never exercised in the data" if never else "") if rows else "No rarely-running assets in this selection")
    return _result("exercise_status", title, filters, rows, n=len(rows),
                   scope=_scope(filters, [GROUP_LABELS[asset_group], f"Policy {policy} days for pumps (assumption), {FAN_POLICY_DAYS} days for fans (Given)",
                                          f"As of {as_of:%d %b %Y}"]),
                   headline=headline + [dict(id="DP-1-minimum", label="Minimum exercise length (proposal)", value=minimum["proposal_s"], unit="seconds"),
                                        dict(id="DP-1-never", label="Assets never exercised in the data", value=len(never), unit="assets")],
                   hint={"policy": policy, "fan_policy": FAN_POLICY_DAYS, "as_of": as_of.isoformat(), "readiness": notes,
                         "minimum_s": minimum["proposal_s"], "minimum_basis": minimum["basis"], "minimum_sensitivity": sensitivity,
                         "status_every_run_counts": dict(before), "status_meaningful_runs": dict(counts),
                                            "empty_message": "No rarely-running assets in this selection."},
                   caveats=["Days since the last run use the whole data up to the as-of date; the date range only limits the run counts per type.",
                            "Standby drainage pumps have their own control and are not tested by the control system; a contractor may test them (Given)."])


# ---------------------------------------------------------------- D-C9, D-S5 exercise history

@register(id="exercise_history", question="When were the rarely-running assets run, and was each run a test, a manual exercise or operational demand?",
          when_to_use="Use for the exercise history and the run classification counts.",
          how_to_read="One row per rarely-running asset with one dot per run in the selection, marked by run type: automatic test (test-active signal), manual exercise (night test window or maintenance mode without the test signal), night operation (a night-window run of an asset that runs often, at least 4 operational runs per 30 days in the selection, a proposal) or operational. Runs shorter than the minimum exercise length are shown with their own marker and do not count as exercise. Assets without a run in the selection are listed with no dots. Runs in system-wide events and maintenance mode are shown too.",
          outputs="Rows of kind 'run' (asset, start, run type) and kind 'asset' (every asset, with its run count); counts per asset and run type in the hint.")
def exercise_history(filters: Filters, asset_group: AssetGroup = "drainage"):
    selected = [r for r in _select(filters, asset_group, apply_exclusions=False) if r["standby"]]
    minimum = min_exercise_length()["proposal_s"]
    often = _often_assets(filters)
    data = [{"kind": "run", "asset": r["asset_name"], "start_local": _local(r["start"]), "run_type": typed(r, often),
             "counted": _counted(r, minimum), "duration_s": r["duration_s"], "asset_key": r["asset"]} for r in selected]
    selected_types = [(r["asset"], typed(r, often)) for r in selected]
    listed = [(k, a) for k, a in sorted(assets().items(), key=lambda item: (item[1]["group"], item[1]["location_code"], item[1]["number"], item[0]))
              if a["standby"] and (asset_group == "all" or a["group"] == asset_group) and (filters.location == "all" or a["location_code"] == filters.location)]
    counts = Counter(selected_types)
    for key, asset in listed:
        n = sum(1 for r in selected if r["asset"] == key)
        data.append({"kind": "asset", "asset": asset["name"], "runs": n, "asset_key": key,
                     **{f"runs_{t.split()[0]}": counts.get((key, t), 0) for t in RUN_TYPES}})
    without = [r["asset"] for r in data if r["kind"] == "asset" and r["runs"] == 0]
    by_type = Counter(t for _, t in selected_types)
    by_type_before = Counter(r["run_type"] for r in selected)
    night_sensitivity = [{"runs_per_30_days": th, "night_operation": sum(1 for r in selected if typed(r, _often_assets(filters, th)) == "night operation")}
                         for th in sorted({*NIGHT_OPERATION_SENSITIVITY, NIGHT_OPERATION_RUNS_PER_30D})]
    night_assets = sorted({r["asset_name"] for r in selected if typed(r, often) == "night operation"})
    title = (f"Exercise history: {len(without)} of {len(listed)} assets did not run in this period" if listed else "No rarely-running assets in this selection")
    return _result("exercise_history", title, filters, data if listed else [], n=len(selected),
                   scope=_scope(filters, [GROUP_LABELS[asset_group], "All runs shown"]),
                   headline=[dict(id=f"D-S5-{t.split()[0]}", label=f"Runs: {t}", value=by_type.get(t, 0), unit="runs") for t in RUN_TYPES]
                   + [dict(id="D-S5-without", label="Assets without a run in the period", value=len(without), unit="assets"),
                      dict(id="D-S5-short", label="Runs shorter than the minimum exercise length", value=sum(1 for r in data if r["kind"] == "run" and not r["counted"]), unit="runs")],
                   hint={"without_run": without, "assets": [a["name"] for _, a in listed], "minimum_s": minimum,
                         "types_before_dp2": dict(by_type_before), "types_after_dp2": dict(by_type), "night_sensitivity": night_sensitivity,
                         "night_operation_assets": night_assets})


# ---------------------------------------------------------------- D-T2 peak days

@register(id="peak_days", question="On which days did the pumps start most often?",
          when_to_use="Use for the peak-day table.",
          how_to_read="The 10 days with the most starts per cellar (all pumps), with run hours and day flags for system-wide events, cascades and maintenance mode. " + COMMON_DOC,
          outputs="D-T2 rows: cellar, date, starts, run hours, flags.")
def peak_days(filters: Filters, include_maintenance: bool = False, include_mass: bool = False):
    cells, flags = _cellar_daily(_pump_daily(filters, include_mass, include_maintenance))
    data = []
    for cellar in _cellars(filters):
        days = sorted(((d, v) for (c, d), v in cells.items() if c == cellar and v["starts"]), key=lambda item: (-item[1]["starts"], item[0]))[:10]
        for d, v in days:
            mass, cascade, maint = flags[(cellar, d)]
            names = [n for n, f in (("system-wide event", mass), ("cascade", cascade), ("maintenance mode", maint)) if f]
            data.append({"cellar": CELLARS[cellar], "date": d, "starts": v["starts"], "run_hours": v["run_hours"], "flags": ", ".join(names) or "no flags"})
    top = max(data, key=lambda r: r["starts"]) if data else None
    return _result("peak_days", f"Busiest day: {top['date']:%d %B} in the {top['cellar'].lower()} with {top['starts']} starts" if top else EMPTY,
                   filters, data, n=len(data), scope=_workload_scope(filters, include_mass, include_maintenance))


# ---------------------------------------------------------------- D-T4 anomalies

def _anomalies(daily, k=ANOMALY_K):
    out = []
    for pump_id in sorted({d["pump_id"] for d in daily}):
        rows = [d for d in daily if d["pump_id"] == pump_id]
        for measure, key in (("Starts", "starts"), ("Median run length", "median_run_s")):
            values = [d[key] for d in rows if d[key] is not None and (key == "starts" or d["starts"] > 0)]
            # Proposal: run lengths are logged to about a second, so the robust deviation is at least 1 second.
            med, low, high = mad_band(values, k, RUN_LENGTH_RESOLUTION_S if key == "median_run_s" else 0.0)
            if med is None:
                continue
            for d in rows:
                value = d[key]
                if value is None or (key != "starts" and d["starts"] == 0):
                    continue
                if value < low or value > high:
                    out.append({"pump": d["pump"], "date": d["date"], "measure": measure, "value": value, "median": med, "low": low, "high": high,
                                "normal_band": f"{max(low, 0):.1f} to {high:.1f}" + (" seconds" if key != "starts" else " starts"),
                                "direction": "high" if value > high else "low", "pump_id": pump_id})
    out.sort(key=lambda r: (r["date"], r["pump"], r["measure"]))
    return out


@register(id="pump_anomalies", question="On which days did a working pump behave unusually?",
          when_to_use="Use for the anomaly-day table.",
          how_to_read="For pump 3 in each cellar, a day is an anomaly when its starts or its median run length lies outside the median plus or minus 3.5 robust deviations of that pump's days (a robust deviation is 1.4826 times the median absolute deviation, so outliers do not widen the band; when that is 0, 1.2533 times the mean absolute deviation is used; for run length it is at least 1 second, the logging resolution, a proposal). The width 3.5 is a proposal. Median run length is only judged on days with runs. " + COMMON_DOC,
          outputs="D-T4 rows: pump, date, measure, value, normal band, direction.")
def pump_anomalies(filters: Filters, include_maintenance: bool = False, include_mass: bool = False):
    daily = [d for d in _pump_daily(filters, include_mass, include_maintenance) if d["pump_id"].endswith("_3")]
    data = _anomalies(daily)
    return _result("pump_anomalies", f"{len(data)} anomaly days for the working pumps" if data else "No anomaly days in this selection",
                   filters, data, n=len(daily), scope=_workload_scope(filters, include_mass, include_maintenance, "Pump 3 in each cellar"),
                   headline=[dict(id="D-T4-days", label="Anomaly days", value=len(data), unit="pump-days")],
                   hint={"k": ANOMALY_K, "empty_message": "No anomaly days in this selection."})


# ---------------------------------------------------------------- D-S3 north against south

@register(id="cellar_comparison", question="Do the north and south cellars respond to the same driver, and do their levels differ?",
          when_to_use="Use for the north against south comparison.",
          how_to_read="The Spearman rank correlation (how similarly two series rise and fall, from -1 to 1) compares daily starts of the two cellars: a high value means both respond to the same driver, such as rain. The Mann-Whitney test (a rank-based comparison of two groups) asks whether one cellar's daily starts are generally higher. Indicative: days are not independent. " + COMMON_DOC,
          outputs="One row per day with north and south starts; correlation, medians, U statistic and p-value in the headline.")
def cellar_comparison(filters: Filters, include_maintenance: bool = False, include_mass: bool = False):
    cells, _ = _cellar_daily(_pump_daily(filters.model_copy(update={"location": "all"}), include_mass, include_maintenance))
    days = sorted({d for (_, d) in cells})
    data = [{"date": d, "north_starts": cells[("T.81", d)]["starts"], "south_starts": cells[("T.95", d)]["starts"]} for d in days]
    north, south = [r["north_starts"] for r in data], [r["south_starts"] for r in data]
    rho = spearman(north, south) if len(data) > 2 else None
    u = p = None
    if data:
        u, p = b.mann_whitney(north, south)
    title = (f"North and south starts move together: rank correlation {rho:.2f}" if rho is not None and rho >= 0.5 else
             f"North and south starts: rank correlation {rho:.2f}" if rho is not None else EMPTY)
    return _result("cellar_comparison", title, filters, data if any(north) or any(south) else [], n=len(data),
                   scope=_workload_scope(filters.model_copy(update={"location": "all"}), include_mass, include_maintenance),
                   headline=[dict(id="D-S3-rho", label="Spearman correlation of daily starts, north and south", value=rho, unit=None),
                             dict(id="D-S3-north-median", label="Median daily starts, north", value=median(north) if north else None, unit="starts"),
                             dict(id="D-S3-south-median", label="Median daily starts, south", value=median(south) if south else None, unit="starts"),
                             dict(id="D-S3-U", label="Mann-Whitney U (north against south)", value=u, unit=None),
                             dict(id="D-S3-p", label="Mann-Whitney p-value (two-sided)", value=p, unit=None)],
                   caveats=["Indicative: daily counts are autocorrelated (one wet week gives several busy days)."])


WARM_CALLS = [("pump_kpis", {}), ("pump_share", {}), ("pump_daily", {}), ("run_length_trend", {}), ("pump_start_heatmap", {}),
              ("short_cycles", {}), ("pump_day_detail", {}), ("exercise_status", {}), ("exercise_history", {}), ("pump_summary", {}),
              ("peak_days", {}), ("pump_anomalies", {}), ("cellar_comparison", {}), ("exercise_status", {"asset_group": "fans"}),
              ("exercise_history", {"asset_group": "fans"}), ("exercise_status", {"asset_group": "all"})]
