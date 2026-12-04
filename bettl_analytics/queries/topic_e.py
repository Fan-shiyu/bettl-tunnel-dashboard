"""Topic E: fan health and operation.

The tunnel has 16 jet fans per tube. A fan run is one logged running state of one fan (fact_episode family_group
fan_running), in one rotation direction. While a fan runs, its motor current (the electricity the motor draws, in
amperes) is measured once per minute with four statistics (Value, Average, Min, Max). This topic asks whether the
fans behave healthily when they run (their electrical fingerprint against their peers and their own history),
whether commanded starts succeed, where the reported running state and the measured current disagree, how the fans
compared during the automatic test of 1 October 2026, and what makes fans run outside tests.

The data is thin (one test round, about 186 run hours, minute-level current), so every result shows n and the
early-warning results are labelled indicative. Rule thresholds are never tuned; every analysis cut-off is a
data-driven proposal with its basis and a sensitivity table. Concepts owned by other topics (fan unavailability and
safety margin: Silent outages; fan failures: Failure landscape; run types and test outcomes: Pumps and standby
assets; system-wide events: Event replay) are used only as reference flags, filters or grey bands.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
import math
from typing import Literal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu, wilcoxon

from ..cache import disk_cached
from ..db import query
from ..filters import Filters
from ..format import infer_format
from ..registry import register
from ..result import AnalysisResult, Column, Metric, json_safe
from . import shared_events as se
from . import topic_b as b
from . import topic_c as c
from . import topic_d as d

# ---------------------------------------------------------------- constants

LOCAL = ZoneInfo("Europe/Amsterdam")
FIRST_DATE = date(2026, 6, 1)
OP_START_DATE = date(2026, 6, 8)
LAST_DATE = date(2026, 10, 27)
DEFAULT_AS_OF = date(2026, 10, 27)
SECOND_AS_OF = date(2026, 9, 30)
TEST_DAY = date(2026, 10, 1)
DEFAULT_FAN = "*T.10=JLA100JL02"
DAY = 86400.0
OUTLIER_K = 3.5            # peer outlier band in robust deviations (proposal, given in the prompt)
MAD_SCALE = 1.4826         # scales the median absolute deviation to a standard deviation for normal data
MIN_PEER_RUNS = 3          # a fan needs at least 3 valid runs in a direction before it can be flagged as a peer outlier
MIN_DRIFT_RUNS = 5         # a fan needs at least 5 valid runs in a direction for a drift trend
BACKTEST_DAYS = 30
WATCH_START_DAYS = 30      # start failures count on the watchlist when they happened in the 30 days before the date
SEARCH_S = 1800            # longest command-to-response lag considered when deriving the response tolerance
EDGE_TOL_S = 60            # current within 1 minute of a running state is not a mismatch (clock offset and partial minutes)
IDLE_READABLE = (1.0, 2.0, 3.0, 5.0, 7.5, 10.0)
IDLE_SENSITIVITY = (1.0, 3.0, 5.0, 10.0)
TOLERANCE_READABLE = (60, 120, 180, 300, 600, 900, 1200, 1800)
TOLERANCE_SENSITIVITY = (60, 120, 300, 600, 1800)
ATTEMPT_WINDOW_MIN = 60     # repeated start commands to the same target within 60 minutes of the first form one attempt (proposal)
ATTEMPT_SENSITIVITY = (15, 60, 120)
MISMATCH_READABLE = (1, 2, 3, 5, 10, 15, 30, 60)
MISMATCH_SENSITIVITY = (1, 2, 3, 5, 10)
TEMP_BAND_C = 2.0
SURGE_RATIO = 2.0         # a first-minute peak of at least twice the steady current shows the starting surge was sampled
TEMP_MONTHS = ("2026-06", "2026-07", "2026-08", "2026-09")
NIGHT_FANS = ("*T.10=JLA100JL11", "*T.10=JLA100JL12", "*T.20=JLA200JL11", "*T.20=JLA200JL12", "*T.20=JLA200JL13", "*T.20=JLA200JL14")
SYSTEM_OBJECTS = {"*T.10=JLA100": 1, "*T.20=JLA200": 2}
LOCATION_OF_TUBE = {1: "T.10", 2: "T.20"}
START_COMMANDS = {"Ingeschakeld Rechtsom": "Switch on clockwise", "Ingeschakeld Linksom": "Switch on anticlockwise",
                  "Ingeschakeld stand Hoog": "Switch on, high setting (tube)", "Ingeschakeld stand Laag": "Switch on, low setting (tube)",
                  "Ingeschakeld stand Max": "Switch on, maximum setting (tube)", "Insch. laatste actief": "Switch on, last active direction"}
OTHER_COMMANDS = {"Insch. laatste niet act": "Switch on, last inactive direction (not counted: meaning unclear)",
                  "Uit": "Switch off", "Reset": "Reset", "Handmatig bedrijf": "Manual mode", "Automatisch bedrijf": "Automatic mode",
                  "Blokkeren": "Block"}
RUN_TYPES = ("automatic test", "manual exercise", "night operation", "operational")
RUN_TYPE_LABELS = {"all": "All run types", "automatic test": "Automatic test", "manual exercise": "Manual exercise",
                   "night operation": "Night operation", "operational": "Operational demand"}
DIRECTION_LABELS = {"both": "Both directions", "clockwise": "Clockwise", "anticlockwise": "Anticlockwise"}
MISMATCH_LABELS = {"running_no_current": "Running without current", "current_no_running": "Current without running"}
GROUP_LABELS = {"inner_1": "Inner fans, tube 1", "inner_2": "Inner fans, tube 2", "outer": "Outer fans (1 and 16, both tubes)"}

SOURCE = "Source: BETTL motor current (one value per minute) and control-system logbook (cleaned)"
SOURCE_LOG = "Source: BETTL control-system logbook (cleaned)"
SOURCE_TEMP = "Source: BETTL motor current, linear heat detector temperatures and control-system logbook (cleaned)"
SOURCE_SETPOINT = "Source: BETTL setpoint snapshots (uncleaned, read-only), 5 August, 20 August and 1 November 2026"
EMPTY = "No fan runs in this selection. Try a wider date range, another tube, both directions or all run types."

Direction = Literal["both", "clockwise", "anticlockwise"]
RunType = Literal["all", "automatic test", "manual exercise", "night operation", "operational"]

LABELS = {"fan": "Fan", "tube": "Tube", "position": "Position", "fan_group": "Peer group", "runs": "Runs", "valid_runs": "Runs with current",
          "running_hours": "Running hours", "steady_cw_a": "Steady current, clockwise", "steady_acw_a": "Steady current, anticlockwise",
          "start_peak_a": "Start peak (approximation)", "nominal_a": "Nominal current setting", "low_limit_a": "Low current limit setting",
          "ratio_nominal": "Ratio to nominal", "peer_z": "Peer deviation (robust z)", "drift_a_per_30d": "Drift per 30 days (indicative)",
          "status": "Status", "direction": "Direction", "steady_a": "Steady current", "group_median_a": "Peer median", "robust_dev_a": "Peer robust deviation",
          "band_low_a": "Peer band low", "band_high_a": "Peer band high", "outlier": "Peer outlier", "n_runs": "Runs", "commanded": "Commanded starts",
          "successful": "Successful commands", "failures": "Failed commands", "success_pct": "Command success rate", "attempts": "Attempts", "successful_attempts": "Successful attempts", "attempt_success_pct": "Attempt success rate", "median_response_s": "Median response time",
          "type": "Type", "minutes": "Minutes", "stretches": "Stretches", "first_local": "First occurrence", "last_local": "Last occurrence",
          "current_a": "Current during the test", "test_outcome": "Test outcome (from Pumps and standby assets)", "minutes_to_outcome": "Minutes to outcome",
          "reason": "Reason", "value": "Value", "since": "Since", "alert_date": "Alert date", "followed": "Followed within 30 days", "event": "First event",
          "lead_days": "Lead time (days)", "month": "Month", "hour": "Hour", "running_minutes": "Running minutes", "temp_band": "Tunnel temperature band",
          "share_pct": "Running share", "ts_local": "Time", "avg_a": "Average current", "min_a": "Lowest current", "max_a": "Highest current",
          "running": "Running state", "start_local": "Start", "end_local": "End", "run_type": "Run type", "duration_min": "Duration (minutes)",
          "variant": "Variant", "cutoff": "Cut-off", "basis": "Basis", "command": "Command", "label_en": "Meaning", "count": "Count", "counted": "Counted as a start",
          "slope_a_per_30d": "Slope per 30 days", "low_a_per_30d": "95% interval low", "high_a_per_30d": "95% interval high", "flag": "Flag",
          "clockwise_a": "Clockwise", "anticlockwise_a": "Anticlockwise", "difference_a": "Clockwise minus anticlockwise", "lag_s": "Response time",
          "result": "Result", "evidence": "Evidence", "running_min": "Running minutes", "tube_name": "Tube", "fans": "Fans", "share_of_total_pct": "Share"}
FORMATS = {"steady_cw_a": "number", "steady_acw_a": "number", "start_peak_a": "number", "nominal_a": "number", "low_limit_a": "number",
           "ratio_nominal": "number", "peer_z": "number", "drift_a_per_30d": "number", "steady_a": "number", "group_median_a": "number",
           "robust_dev_a": "number", "band_low_a": "number", "band_high_a": "number", "current_a": "number", "value": "number",
           "running_hours": "number", "median_response_s": "duration_s", "first_local": "timestamp", "last_local": "timestamp",
           "since": "date", "alert_date": "date", "ts_local": "timestamp", "start_local": "timestamp", "end_local": "timestamp",
           "avg_a": "number", "min_a": "number", "max_a": "number", "lag_s": "duration_s", "cutoff": "number", "minutes_to_outcome": "number",
           "slope_a_per_30d": "number", "low_a_per_30d": "number", "high_a_per_30d": "number", "clockwise_a": "number", "anticlockwise_a": "number",
           "difference_a": "number", "share_pct": "number", "duration_min": "number", "share_of_total_pct": "number", "lead_days": "number"}
UNITS = {"steady_cw_a": "A", "steady_acw_a": "A", "start_peak_a": "A", "nominal_a": "A", "low_limit_a": "A", "steady_a": "A", "group_median_a": "A",
         "robust_dev_a": "A", "band_low_a": "A", "band_high_a": "A", "current_a": "A", "drift_a_per_30d": "A", "avg_a": "A", "min_a": "A", "max_a": "A",
         "slope_a_per_30d": "A", "low_a_per_30d": "A", "high_a_per_30d": "A", "clockwise_a": "A", "anticlockwise_a": "A", "difference_a": "A",
         "running_hours": "hours", "minutes": "minutes", "running_minutes": "minutes", "success_pct": "percent", "share_pct": "percent",
         "median_response_s": "seconds", "lag_s": "seconds", "share_of_total_pct": "percent"}

METHOD_DOC = ("A fan run is one logged running state of one fan. Its steady current is the median of the minute averages of motor current "
              "(the electricity the motor draws, in amperes) over the run's inner minutes (the first and last minute are left out because the "
              "fan is only partly running in them), counting only minutes above the idle threshold (a data-driven cut-off between an idle and "
              "a running motor). A run without such a minute has no steady current. ")


# ---------------------------------------------------------------- helpers

def _period(filters):
    return b._period(filters)


def _dates(filters):
    start, end = _period(filters)
    return datetime.fromtimestamp(start, LOCAL).date(), datetime.fromtimestamp(end - 1, LOCAL).date()


def _local(epoch):
    return datetime.fromtimestamp(epoch, LOCAL) if epoch is not None else None


def _local_text(epoch):
    return _local(epoch).isoformat() if epoch is not None else None


def _scope(filters, extra=None):
    start, end = _dates(filters)
    location = {"all": "Both tubes", "T.10": "Tube 1 (west)", "T.20": "Tube 2 (east)"}.get(filters.location, "Both tubes")
    parts = [f"{start:%d %b} to {end:%d %b %Y}", location]
    if extra:
        parts.extend(extra if isinstance(extra, list) else [extra])
    parts.append("Commissioning included" if filters.include_commissioning else "Operational period")
    parts.append("Local time")
    return " | ".join(parts)


def _flags_scope(direction="both", run_type="all", include_mass=False, include_maintenance=False):
    items = []
    if direction != "both":
        items.append(DIRECTION_LABELS[direction])
    if run_type != "all":
        items.append(RUN_TYPE_LABELS[run_type])
    items.append("System-wide events included" if include_mass else "System-wide events excluded")
    items.append("Maintenance mode included" if include_maintenance else "Maintenance mode excluded")
    return items


def _result(id, title, filters, data, *, scope, headline=None, n=None, caveats=None, hint=None, source=SOURCE, empty=EMPTY,
            tables=None):
    records = json_safe(data or [])
    names = list(dict.fromkeys(name for record in records for name in record))
    columns = [Column(name=name, label_en=LABELS.get(name, name.replace("_", " ").capitalize()), unit=UNITS.get(name),
                      format=FORMATS.get(name) or infer_format(name)) for name in names]
    start, end = _dates(filters)
    return AnalysisResult(id=id, title=title, data=records, columns=columns, headline=[Metric(**item) for item in (headline or [])],
                          n=len(records) if n is None else n, caveats=caveats or [],
                          provenance={"tables": tables or ["fact_episode", "fact_measurement", "dim_signal", "dim_object"],
                                      "labels": "Foundation dictionary display names; source codes only in hover."},
                          chart_hint={"scope_caption": scope, "empty_message": empty,
                                      "source_note": f"{source}, {start:%d %B} to {end:%d %B %Y}", **json_safe(hint or {})})


def _median(values):
    values = [v for v in values if v is not None]
    return float(np.median(values)) if values else None


def _round(value, digits=2):
    return None if value is None or (isinstance(value, float) and not math.isfinite(value)) else round(float(value), digits)


def _readable(value, options, up=False):
    if value is None:
        return None
    if up:
        return next((o for o in options if o >= value), options[-1])
    return min(options, key=lambda o: abs(o - value))


# ---------------------------------------------------------------- base tables (filter independent)

@lru_cache(maxsize=1)
def fans():
    """The 32 physical fans with display name, tube, position, peer group and motor current signal."""
    rows = query("""SELECT o.object_key, o.display_name_en, o.building_part, o.tube, o.tag_code, s.signal_id
        FROM dim_object o LEFT JOIN dim_signal s ON s.object_key = o.object_key AND s.quantity = 'Motorstroom' AND NOT s.is_backup
        WHERE o.object_class = 'physical_fan' ORDER BY o.object_key""")
    out = {}
    for row in rows:
        position = int(row["tag_code"][-2:])
        tube = int(row["tube"])
        group = "outer" if position in (1, 16) else f"inner_{tube}"
        out[row["object_key"]] = {"key": row["object_key"], "name": row["display_name_en"], "tube": tube, "position": position,
                                  "group": group, "location": row["building_part"], "signal_id": row["signal_id"]}
    return dict(sorted(out.items(), key=lambda item: (item[1]["tube"], item[1]["position"])))


def fan_options():
    return {key: info["name"] for key, info in fans().items()}


@lru_cache(maxsize=1)
@disk_cached
def _episodes():
    return query("""SELECT episode_id, object_key, epoch(start_utc) AS start_s, epoch(end_utc) AS end_s, duration_s, direction, "window"
        FROM fact_episode WHERE family_group = 'fan_running' AND is_primary_for_analysis ORDER BY object_key, start_utc, episode_id""")


OK = "((present_mask & {b}) > 0 AND (null_mask & {b}) = 0 AND (placeholder_mask & {b}) = 0 AND (suspect_mask & {b}) = 0)"


@lru_cache(maxsize=1)
@disk_cached
def _minutes_raw():
    """Motor current minutes of the 32 fans that matter for this topic: every minute with current above 0.5 A, and every
    minute within 2 minutes of a running state (so idle minutes inside runs are kept). Statistics flagged empty,
    placeholder or suspect are set to missing."""
    sql = f"""WITH sig AS (SELECT signal_id, object_key FROM dim_signal WHERE quantity = 'Motorstroom' AND system_code = 'JLA' AND NOT is_backup),
        ep AS (SELECT object_key, start_utc - INTERVAL 2 MINUTE AS s, end_utc + INTERVAL 3 MINUTE AS e FROM fact_episode
               WHERE family_group = 'fan_running' AND is_primary_for_analysis),
        keys AS (SELECT m.signal_id, m.ts_utc FROM fact_measurement m JOIN sig USING (signal_id) JOIN ep ON ep.object_key = sig.object_key
                 AND m.ts_utc BETWEEN ep.s AND ep.e
                 UNION SELECT m.signal_id, m.ts_utc FROM fact_measurement m JOIN sig USING (signal_id) WHERE m.v_avg > 0.5 OR m.v_max > 0.5)
        SELECT sig.object_key, epoch(m.ts_utc) AS ts,
               CASE WHEN {OK.format(b=2)} THEN m.v_avg END AS avg, CASE WHEN {OK.format(b=4)} THEN m.v_min END AS min,
               CASE WHEN {OK.format(b=8)} THEN m.v_max END AS max
        FROM keys JOIN fact_measurement m USING (signal_id, ts_utc) JOIN sig USING (signal_id) ORDER BY 1, 2"""
    return query(sql)


@lru_cache(maxsize=1)
@disk_cached
def _minutes():
    """Per fan: numpy arrays ts (minute end, epoch seconds), avg, min, max."""
    grouped = defaultdict(list)
    for row in _minutes_raw():
        grouped[row["object_key"]].append(row)
    out = {}
    for key, rows in grouped.items():
        out[key] = {"ts": np.array([r["ts"] for r in rows], dtype=float),
                    "avg": np.array([np.nan if r["avg"] is None else r["avg"] for r in rows], dtype=float),
                    "min": np.array([np.nan if r["min"] is None else r["min"] for r in rows], dtype=float),
                    "max": np.array([np.nan if r["max"] is None else r["max"] for r in rows], dtype=float)}
    return out


@lru_cache(maxsize=1)
@disk_cached
def _histogram():
    """Counts of usable minute averages of all fan motor currents in 0.5 A bins (all minutes, all months)."""
    return query(f"""SELECT floor(m.v_avg * 2) / 2 AS bin, count(*) AS n FROM fact_measurement m
        JOIN dim_signal s USING (signal_id) WHERE s.quantity = 'Motorstroom' AND s.system_code = 'JLA' AND NOT s.is_backup
        AND {OK.format(b=2).replace('present_mask', 'm.present_mask').replace('null_mask', 'm.null_mask').replace('placeholder_mask', 'm.placeholder_mask').replace('suspect_mask', 'm.suspect_mask')}
        GROUP BY 1 ORDER BY 1""")


@lru_cache(maxsize=1)
def idle_cutoff():
    """E-S1 idle threshold: the valley between the off group (around 0 A) and the first running group in the distribution
    of minute averages. The valley is the longest stretch of least-populated bins between the off peak and the next peak;
    its midpoint is rounded to a readable value."""
    hist = [(float(r["bin"]), int(r["n"])) for r in _histogram()]
    total = sum(n for _, n in hist)
    counts = dict(hist)
    off_bin = max(hist, key=lambda item: item[1])[0]
    grid = [off_bin + 0.5 * i for i in range(1, 400)]
    values = [counts.get(x, 0) for x in grid]
    floor_n = max(20, int(total * 1e-6))
    next_peak = None
    for i in range(1, len(grid) - 1):
        if values[i] >= floor_n and values[i] >= values[i - 1] and values[i] >= values[i + 1]:
            next_peak = i
            break
    span = values[:next_peak] if next_peak else values[:40]
    low = min(span) if span else 0
    runs, start = [], None
    for i, v in enumerate(span + [low + 1]):
        if v == low and start is None:
            start = i
        elif v != low and start is not None:
            runs.append((start, i - 1))
            start = None
    longest = max(runs, key=lambda r: (r[1] - r[0], -r[0])) if runs else (0, 0)
    valley = (grid[longest[0]] + grid[longest[1]] + 0.5) / 2
    proposal = _readable(valley, IDLE_READABLE)
    off_n = sum(n for x, n in hist if x < proposal)
    return {"proposal_a": proposal, "valley_a": round(valley, 2), "off_bin_a": off_bin,
            "next_peak_a": grid[next_peak] if next_peak is not None else None, "valley_count": low, "minutes": total,
            "off_minutes": off_n, "running_minutes": total - off_n,
            "basis": (f"Valley of the distribution of {total:,} usable minute averages of fan motor current: the off group peaks at "
                      f"{off_bin:g} A, the first running group at {grid[next_peak]:g} A; the least-populated stretch between them "
                      f"({low:,} minutes per 0.5 A bin) is centred on {valley:.2f} A, rounded to {proposal:g} A." if next_peak is not None else
                      "No clear second group; fallback used."),
            "histogram": [{"bin_a": x, "minutes": n} for x, n in hist if -2 <= x <= 120]}


@lru_cache(maxsize=1)
def _run_types():
    return {r["run_id"]: r for r in d.runs() if r["asset_group"] == "fans"}


@lru_cache(maxsize=1)
@disk_cached
def runs_all():
    """e_run for every primary fan run: steady current, start peak (approximation), interior minutes and flags."""
    idle = idle_cutoff()["proposal_a"]
    info = fans()
    minutes = _minutes()
    types = _run_types()
    out = []
    for ep in _episodes():
        fan = info.get(ep["object_key"])
        if fan is None:
            continue
        arr = minutes.get(ep["object_key"])
        start, end = ep["start_s"], ep["end_s"]
        steady = peak = None
        interior_n = current_n = low_n = 0
        if arr is not None and end is not None:
            lo = int(np.searchsorted(arr["ts"], start, side="right"))
            hi = int(np.searchsorted(arr["ts"], end + 60, side="left"))
            # The overlapping minutes are lo..hi-1; keep only contiguous minute ends (missing minutes break nothing here).
            if hi > lo:
                # The logged running state lags the motor by seconds, so the current often rises in the minute before the
                # minute that holds the logged start. The first running minute is that earlier minute when its current is
                # above the idle threshold and the minute before it is not (the current rose there, not a previous run).
                first_index = lo
                if lo >= 1 and arr["ts"][lo - 1] > start - 60 and arr["avg"][lo - 1] > idle and (
                        lo < 2 or arr["ts"][lo - 2] < arr["ts"][lo - 1] - 60 or not arr["avg"][lo - 2] > idle):
                    first_index = lo - 1
                first = arr["max"][first_index]
                peak = None if np.isnan(first) else float(first)
            if hi - lo >= 3:
                inner = arr["avg"][lo + 1:hi - 1]
                inner = inner[~np.isnan(inner)]
                interior_n = int(len(inner))
                running = inner[inner > idle]
                current_n = int(len(running))
                low_n = interior_n - current_n
                steady = float(np.median(running)) if current_n else None
        typed = types.get(ep["episode_id"], {})
        out.append({"run_id": ep["episode_id"], "fan": ep["object_key"], "name": fan["name"], "tube": fan["tube"], "position": fan["position"],
                    "group": fan["group"], "location": fan["location"], "direction": ep["direction"], "start": start, "end": end,
                    "duration_s": ep["duration_s"], "window": ep["window"], "interior_minutes": interior_n, "current_minutes": current_n,
                    "low_minutes": low_n, "steady_a": steady, "start_peak_a": peak if steady is not None else None,
                    "start_peak_any_a": peak, "valid": steady is not None,
                    "run_type_raw": typed.get("run_type", "operational"), "night_window": typed.get("night_window", se.in_night_window(start)),
                    "in_mass_event": typed.get("in_mass_event", se.window_of(start) is not None),
                    "in_maintenance": typed.get("in_maintenance", se.in_maintenance(start, fan["location"]))})
    return out


def _often(filters):
    return d._often_assets(filters)


def _run_type(run, often):
    if run["run_type_raw"] == "manual exercise" and run["night_window"] and run["fan"] in often:
        return "night operation"
    return run["run_type_raw"]


def select_runs(filters, direction="both", run_type="all", include_mass=False, include_maintenance=False, until=None, valid_only=False):
    start, end = _period(filters)
    if until is not None:
        end = min(end, until)
    often = _often(filters)
    out = []
    for r in runs_all():
        if not (start <= r["start"] < end):
            continue
        if filters.location != "all" and r["location"] != filters.location:
            continue
        if direction != "both" and r["direction"] != direction:
            continue
        if not include_mass and r["in_mass_event"]:
            continue
        if not include_maintenance and r["in_maintenance"]:
            continue
        kind = _run_type(r, often)
        if run_type != "all" and kind != run_type:
            continue
        if valid_only and not r["valid"]:
            continue
        out.append({**r, "run_type": kind})
    return out


def _fans_in_scope(filters):
    return [f for f in fans().values() if filters.location == "all" or f["location"] == filters.location]


# ---------------------------------------------------------------- fingerprint, drift

def _robust(values):
    values = [v for v in values if v is not None]
    if not values:
        return None, None
    med = float(np.median(values))
    mad = float(np.median([abs(v - med) for v in values]))
    return med, MAD_SCALE * mad


def fingerprint_rows(runs):
    """Per fan and direction: steady current (median over valid runs), n runs, peer median, robust deviation, robust z, outlier."""
    per = defaultdict(list)
    peaks = defaultdict(list)
    for r in runs:
        if r["valid"]:
            per[(r["fan"], r["direction"])].append(r["steady_a"])
            if r["start_peak_a"] is not None:
                peaks[(r["fan"], r["direction"])].append(r["start_peak_a"])
    info = fans()
    rows = []
    for (key, direction), values in per.items():
        fan = info[key]
        rows.append({"fan": fan["name"], "object_key": key, "tube": fan["tube"], "position": fan["position"], "fan_group": GROUP_LABELS[fan["group"]],
                     "group": fan["group"], "direction": direction, "n_runs": len(values), "steady_a": float(np.median(values)),
                     "start_peak_a": _median(peaks[(key, direction)])})
    groups = defaultdict(list)
    for row in rows:
        groups[(row["group"], row["direction"])].append(row["steady_a"])
    stats = {k: _robust(v) for k, v in groups.items()}
    for row in rows:
        med, dev = stats[(row["group"], row["direction"])]
        row["group_median_a"] = med
        row["robust_dev_a"] = dev
        row["peer_fans"] = len(groups[(row["group"], row["direction"])])
        if dev and row["peer_fans"] >= 3:
            row["peer_z"] = (row["steady_a"] - med) / dev
            row["band_low_a"], row["band_high_a"] = med - OUTLIER_K * dev, med + OUTLIER_K * dev
        else:
            row["peer_z"] = None
            row["band_low_a"] = row["band_high_a"] = None
        row["outlier"] = bool(row["peer_z"] is not None and abs(row["peer_z"]) > OUTLIER_K and row["n_runs"] >= MIN_PEER_RUNS)
    rows.sort(key=lambda r: (r["tube"], r["position"], r["direction"]))
    return rows


def _tie_term(values):
    _, counts = np.unique(values, return_counts=True)
    counts = counts[counts > 1]
    return float(np.sum(counts * (counts - 1) * (2 * counts + 5)))


def theil_sen(x, y, z=-1.959963984540054):
    """Theil-Sen slope with Sen's 95% interval and the 'separate' intercept, the same algorithm as scipy.stats.theilslopes
    (vectorised here because it runs for every fan and checkpoint)."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    dx = x[:, None] - x[None, :]
    dy = y[:, None] - y[None, :]
    slopes = np.sort(dy[dx > 0] / dx[dx > 0])
    slope = float(np.median(slopes))
    intercept = float(np.median(y) - slope * np.median(x))
    n = len(y)
    sigma = math.sqrt((n * (n - 1) * (2 * n + 5) - _tie_term(x) - _tie_term(y)) / 18.0)
    nt = len(slopes)
    upper = min(int(round((nt - z * sigma) / 2.0)), nt - 1)
    lower = max(int(round((nt + z * sigma) / 2.0)) - 1, 0)
    return slope, intercept, float(slopes[lower]), float(slopes[upper])


def drift_rows(runs):
    """E-S4: Theil-Sen slope (A per 30 days) with 95% interval per fan and direction with at least 5 valid runs."""
    per = defaultdict(list)
    for r in runs:
        if r["valid"]:
            per[(r["fan"], r["direction"])].append((r["start"], r["steady_a"]))
    info = fans()
    rows = []
    for (key, direction), points in per.items():
        if len(points) < MIN_DRIFT_RUNS:
            continue
        points.sort()
        x = np.array([(p[0] - points[0][0]) / DAY for p in points])
        y = np.array([p[1] for p in points])
        if np.ptp(x) == 0:
            continue
        slope, intercept, low, high = theil_sen(x, y)
        flagged = bool(low > 0 or high < 0)
        rows.append({"fan": info[key]["name"], "object_key": key, "tube": info[key]["tube"], "position": info[key]["position"], "direction": direction,
                     "n_runs": len(points), "slope_a_per_30d": float(slope * 30), "low_a_per_30d": float(low * 30), "high_a_per_30d": float(high * 30),
                     "intercept_a": float(intercept), "first_start": points[0][0], "flag": flagged})
    rows.sort(key=lambda r: (r["tube"], r["position"], r["direction"]))
    return rows


# ---------------------------------------------------------------- nominal current (setpoints)

@lru_cache(maxsize=1)
@disk_cached
def nominal():
    """e_nominal: nominal motor current and low-current limit per fan from the three setpoint snapshots (read-only)."""
    from . import topic_g as g
    rows = g._setpoints()
    out = defaultdict(lambda: {"nominal": {}, "low": {}})
    for r in rows:
        if r["object_key"] not in fans() or r["backup_copy"]:
            continue
        if r["parameter"] == "Motorstroom nominaal":
            out[r["object_key"]]["nominal"][r["snapshot"].replace("_", "-")] = r["value"]
        elif r["parameter"] == "Motorstroom te laag":
            out[r["object_key"]]["low"][r["snapshot"].replace("_", "-")] = r["value"]
    result = {}
    for key, values in out.items():
        nominal_values = sorted({v for v in values["nominal"].values() if v is not None})
        low_values = sorted({v for v in values["low"].values() if v is not None})
        result[key] = {"nominal_a": nominal_values[-1] if nominal_values else None, "low_limit_a": low_values[-1] if low_values else None,
                       "snapshots": sorted(set(values["nominal"]) | set(values["low"])),
                       "changed": len(nominal_values) > 1 or len(low_values) > 1}
    return dict(result)


# ---------------------------------------------------------------- start commands

@lru_cache(maxsize=1)
@disk_cached
def _commands():
    return query("""SELECT event_id, object_key, epoch(ts_utc) AS ts, melding, klasse, "window" FROM fact_event
        WHERE system_code = 'JLA' AND stream = 'logbook' AND is_primary_for_analysis AND richting = 'komt'
          AND klasse = 'Commando' ORDER BY ts_utc, event_id""")


@lru_cache(maxsize=1)
@disk_cached
def command_vocabulary():
    rows = query("""SELECT klasse, melding, count(*) AS n FROM fact_event WHERE system_code = 'JLA' AND stream = 'logbook'
        AND is_primary_for_analysis AND (klasse = 'Commando' OR lower(klasse) = 'comm. fout') GROUP BY ALL ORDER BY 1, 3 DESC""")
    out = []
    for r in rows:
        meaning = START_COMMANDS.get(r["melding"]) or OTHER_COMMANDS.get(r["melding"]) or "Other"
        if r["klasse"] != "Commando":
            meaning = f"Communication fault on: {meaning.lower()}"
        out.append({"command": r["melding"], "class": "Command" if r["klasse"] == "Commando" else "Communication fault",
                    "label_en": meaning, "count": int(r["n"]), "counted": r["klasse"] == "Commando" and r["melding"] in START_COMMANDS})
    return out


@lru_cache(maxsize=1)
@disk_cached
def commands_all():
    """e_start base: every start command with its response lag. The response is the first running state start of the target fan,
    or the end of the first minute after the command whose average current is above the idle threshold (a minute covers ts - 60 to
    ts, so this lag is an upper bound at minute resolution). A fan that already drew current in the minute that ended just before the
    command is marked 'already running' (lag 0) instead: its current did not rise because of the command. For a tube-level command,
    any fan in that tube counts."""
    idle = idle_cutoff()["proposal_a"]
    info = fans()
    minutes = _minutes()
    starts = defaultdict(list)
    for ep in _episodes():
        starts[ep["object_key"]].append(ep["start_s"])
    for v in starts.values():
        v.sort()
    out = []
    for cmd in _commands():
        if cmd["melding"] not in START_COMMANDS:
            continue
        if cmd["object_key"] in info:
            targets = [cmd["object_key"]]
            tube = info[cmd["object_key"]]["tube"]
            target_name = info[cmd["object_key"]]["name"]
        elif cmd["object_key"] in SYSTEM_OBJECTS:
            tube = SYSTEM_OBJECTS[cmd["object_key"]]
            targets = [k for k, f in info.items() if f["tube"] == tube]
            target_name = f"Tube {tube} ventilation system (all fans)"
        else:
            continue
        t = cmd["ts"]
        best, evidence = None, None
        for key in targets:
            values = starts.get(key, [])
            i = bisect_left(values, t - 5)
            if i < len(values) and values[i] <= t + SEARCH_S:
                lag = max(0.0, values[i] - t)
                if best is None or lag < best:
                    best, evidence = lag, "running state"
            arr = minutes.get(key)
            if arr is None:
                continue
            i = int(np.searchsorted(arr["ts"], t, side="right"))  # first minute ending after the command
            before = i - 1
            if before >= 0 and arr["ts"][before] > t - 60 and arr["avg"][before] > idle:
                if best is None or 0.0 < best or evidence != "running state":
                    best, evidence = 0.0, "already running"
                continue
            above = np.nonzero(arr["avg"][i:] > idle)[0]
            if len(above):
                j = i + int(above[0])
                lag = float(arr["ts"][j] - t)
                if lag <= SEARCH_S + 60 and (best is None or lag < best):
                    best, evidence = lag, "current"
        location = LOCATION_OF_TUBE[tube]
        out.append({"event_id": cmd["event_id"], "object_key": cmd["object_key"], "target": target_name, "tube": tube, "location": location,
                    "ts": t, "command": cmd["melding"], "command_en": START_COMMANDS[cmd["melding"]], "window": cmd["window"], "lag_s": best,
                    "evidence": evidence, "in_mass_event": se.window_of(t) is not None, "in_maintenance": se.in_maintenance(t, location)})
    return out


@lru_cache(maxsize=1)
def tolerance_cutoff():
    """E-S1 response tolerance: the 99th percentile of the observed command-to-response lags (lags up to 30 minutes),
    rounded up to a readable value."""
    lags = [r["lag_s"] for r in commands_all() if r["lag_s"] is not None and r["evidence"] != "already running"]
    if not lags:
        return {"proposal_s": 300, "basis": "No observed responses; fallback 5 minutes.", "n": 0}
    p99 = float(np.percentile(lags, 99))
    p50, p90, p95 = (float(np.percentile(lags, q)) for q in (50, 90, 95))
    proposal = _readable(p99, TOLERANCE_READABLE, up=True)
    return {"proposal_s": proposal, "p99_s": p99, "p50_s": p50, "p90_s": p90, "p95_s": p95, "n": len(lags),
            "commands": len(commands_all()),
            "basis": (f"99th percentile of {len(lags):,} observed lags from a start command to the first running state or current above the "
                      f"idle threshold (searched up to {SEARCH_S // 60} minutes; fans already running at the command left out): {p99:.0f} seconds, rounded up to {proposal} seconds. "
                      f"Median {p50:.0f} seconds, 90th percentile {p90:.0f} seconds.")}


def select_commands(filters, include_mass=False, include_maintenance=False, until=None, since=None):
    start, end = _period(filters)
    if until is not None:
        end = min(end, until)
    if since is not None:
        start = max(start, since)
    out = []
    for r in commands_all():
        if not (start <= r["ts"] < end):
            continue
        if filters.location != "all" and r["location"] != filters.location:
            continue
        if not include_mass and r["in_mass_event"]:
            continue
        if not include_maintenance and r["in_maintenance"]:
            continue
        out.append(r)
    return out


def _success(row, tolerance):
    return row["lag_s"] is not None and row["lag_s"] <= tolerance


def group_attempts(commands, tolerance, window_min=ATTEMPT_WINDOW_MIN):
    """Start attempts: start commands to the same target (a fan or a tube's ventilation system) that follow within `window_min`
    minutes of the attempt's first command belong to one attempt (an operator retrying). An attempt succeeds when any of its
    commands succeeds. The window is measured from the first command, so long series of retries do not chain without end."""
    by_target = defaultdict(list)
    for r in sorted(commands, key=lambda r: (r["object_key"], r["ts"])):
        by_target[r["object_key"]].append(r)
    attempts = []
    for key, items in by_target.items():
        current = None
        for r in items:
            if current is None or r["ts"] - current["start"] > window_min * 60:
                current = {"object_key": key, "target": r["target"], "tube": r["tube"], "start": r["ts"], "commands": []}
                attempts.append(current)
            current["commands"].append(r)
    for a in attempts:
        a["successful"] = any(_success(r, tolerance) for r in a["commands"])
    return attempts


# ---------------------------------------------------------------- mismatches

@lru_cache(maxsize=1)
@disk_cached
def stretches_all():
    """e_mismatch base: stretches of consecutive minutes in which the running state and the current disagree.
    Running without current: a minute fully inside a running state with an average at or below the idle threshold.
    Current without running: a minute with an average above the idle threshold that is more than 1 minute away from any
    running state of that fan."""
    idle = idle_cutoff()["proposal_a"]
    info = fans()
    episodes = defaultdict(list)
    for ep in _episodes():
        if ep["end_s"] is not None:
            episodes[ep["object_key"]].append((ep["start_s"], ep["end_s"]))
    out = []
    for key, arr in _minutes().items():
        if key not in info:
            continue
        spans = sorted(episodes.get(key, []))
        lefts = [s for s, _ in spans]
        ts, avg = arr["ts"], arr["avg"]
        kinds = []
        for t, a in zip(ts, avg):
            if np.isnan(a):
                kinds.append(None)
                continue
            i = bisect_right(lefts, t - 60) - 1
            covered = False
            near = False
            for j in (i, i + 1, i - 1):
                if 0 <= j < len(spans):
                    s, e = spans[j]
                    if s <= t - 60 and t <= e:
                        covered = True
                    if s - EDGE_TOL_S < t and t - 60 < e + EDGE_TOL_S:
                        near = True
            if covered and a <= idle:
                kinds.append("running_no_current")
            elif a > idle and not near:
                kinds.append("current_no_running")
            else:
                kinds.append(None)
        current = None
        for t, kind in zip(ts, kinds):
            if current and kind == current["type"] and t - current["last_ts"] == 60:
                current["last_ts"] = t
                current["minutes"] += 1
                continue
            if current:
                out.append(current)
                current = None
            if kind:
                current = {"object_key": key, "fan": info[key]["name"], "tube": info[key]["tube"], "position": info[key]["position"],
                           "location": info[key]["location"], "type": kind, "first_ts": t, "last_ts": t, "minutes": 1}
        if current:
            out.append(current)
    for s in out:
        s["start"] = s["first_ts"] - 60
        s["in_mass_event"] = se.window_of(s["start"]) is not None
        s["in_maintenance"] = se.in_maintenance(s["start"], s["location"])
    return out


@lru_cache(maxsize=1)
def mismatch_cutoff():
    """E-S1 minimum mismatch length: first clear valley of the stretch-length distribution (log scale), else 2 minutes."""
    lengths = [s["minutes"] for s in stretches_all()]
    valley = se.first_clear_valley(lengths, 2, MISMATCH_READABLE)
    counts = Counter(lengths)
    proposal = int(valley["proposal_s"])
    if valley.get("clear"):
        basis = (f"First clear valley of the length distribution of {len(lengths):,} mismatch stretches (log scale) at "
                 f"{valley['valley_s']:.1f} minutes, rounded to {proposal} minute{'s' if proposal != 1 else ''}.")
    else:
        single = counts.get(1, 0)
        basis = (f"No clear valley in the length distribution of {len(lengths):,} mismatch stretches; {single:,} of them "
                 f"({single / max(len(lengths), 1) * 100:.1f}%) last a single minute, which a clock offset between the logbook and the "
                 f"minute values can produce. Fallback: {proposal} minutes.")
    return {"proposal_min": proposal, "basis": basis, "n": len(lengths), "clear": bool(valley.get("clear")),
            "distribution": [{"minutes": k, "stretches": v} for k, v in sorted(counts.items())][:30]}


def select_stretches(filters, include_mass=False, include_maintenance=False, minimum=None, until=None):
    minimum = mismatch_cutoff()["proposal_min"] if minimum is None else minimum
    start, end = _period(filters)
    if until is not None:
        end = min(end, until)
    out = []
    for s in stretches_all():
        if s["minutes"] < minimum or not (start <= s["start"] < end):
            continue
        if filters.location != "all" and s["location"] != filters.location:
            continue
        if not include_mass and s["in_mass_event"]:
            continue
        if not include_maintenance and s["in_maintenance"]:
            continue
        out.append(s)
    return out


# ---------------------------------------------------------------- 1 October test

@lru_cache(maxsize=1)
@disk_cached
def _test_runs():
    return query("""SELECT run_id, object_key, epoch(start_utc) AS start_s, epoch(outcome_utc) AS outcome_s, outcome, minutes_to_outcome
        FROM fact_test_run WHERE object_class = 'physical_fan' AND in_default_scope AND is_primary_for_analysis
        AND CAST(timezone('Europe/Amsterdam', start_utc) AS DATE) = DATE '2026-10-01' ORDER BY start_utc""")


@lru_cache(maxsize=1)
@disk_cached
def test_rows_all():
    """e_test_profile: per 1 October test run, the current during the run (median of the usable minute averages above the idle
    threshold of the minutes fully inside the test window), the rotation direction of the running state during the test and the
    Topic D outcome as a reference."""
    idle = idle_cutoff()["proposal_a"]
    info = fans()
    minutes = _minutes()
    episodes = defaultdict(list)
    for ep in _episodes():
        episodes[ep["object_key"]].append(ep)
    out = []
    for t in _test_runs():
        fan = info.get(t["object_key"])
        if fan is None:
            continue
        start = t["start_s"]
        end = t["outcome_s"] if t["outcome_s"] is not None else start + 600
        directions = Counter(ep["direction"] for ep in episodes[t["object_key"]]
                             if ep["end_s"] is not None and ep["start_s"] < end + 60 and ep["end_s"] > start - 60)
        current = peak = None
        n = 0
        arr = minutes.get(t["object_key"])
        if arr is not None:
            mask = (arr["ts"] - 60 >= start) & (arr["ts"] <= end + 1)
            values = arr["avg"][mask]
            values = values[~np.isnan(values)]
            running = values[values > idle]
            n = int(len(running))
            current = float(np.median(running)) if n else None
            near = (arr["ts"] > start) & (arr["ts"] <= end + 60)
            maxima = arr["max"][near]
            maxima = maxima[~np.isnan(maxima)]
            peak = float(maxima.max()) if len(maxima) else None
        out.append({"run_id": t["run_id"], "object_key": t["object_key"], "fan": fan["name"], "tube": fan["tube"], "position": fan["position"],
                    "group": fan["group"], "location": fan["location"], "direction": directions.most_common(1)[0][0] if directions else None,
                    "start": start, "end": end, "current_a": current, "current_minutes": n, "peak_a": peak,
                    "test_outcome": t["outcome"], "minutes_to_outcome": t["minutes_to_outcome"]})
    groups = defaultdict(list)
    for r in out:
        if r["current_a"] is not None:
            groups[(r["group"], r["direction"])].append(r["current_a"])
    for r in out:
        med, dev = _robust(groups.get((r["group"], r["direction"]), []))
        r["group_median_a"] = med
        r["peer_z"] = (r["current_a"] - med) / dev if dev and r["current_a"] is not None and len(groups[(r["group"], r["direction"])]) >= 3 else None
    return out


# ---------------------------------------------------------------- tunnel temperature

def _temperature_raw():
    """Mean linear heat detector temperature per tube and minute (June to September; usable Average statistics only)."""
    return query(f"""SELECT CAST(o.tube AS INTEGER) AS tube, epoch(m.ts_utc) AS ts, avg(m.v_avg) AS temp FROM fact_measurement m
        JOIN dim_signal s USING (signal_id) JOIN dim_object o ON o.object_key = s.object_key
        WHERE s.quantity = 'Temperatuur' AND lower(s.display_name_en) LIKE '%linear heat detector%' AND NOT s.is_backup
          AND o.tube IN ('1', '2') AND m.out_of_range_mask & 2 = 0
          AND {OK.format(b=2).replace('present_mask', 'm.present_mask').replace('null_mask', 'm.null_mask').replace('placeholder_mask', 'm.placeholder_mask').replace('suspect_mask', 'm.suspect_mask')}
        GROUP BY 1, 2 ORDER BY 1, 2""")


@lru_cache(maxsize=1)
@disk_cached
def temperature():
    out = {}
    rows = _temperature_raw()
    for tube in (1, 2):
        part = [r for r in rows if r["tube"] == tube]
        out[tube] = {"ts": np.array([r["ts"] for r in part], dtype=float), "temp": np.array([r["temp"] for r in part], dtype=float)}
    return out


# ---------------------------------------------------------------- KPIs and analysis functions

def _common_hint(direction, run_type, include_mass, include_maintenance):
    return {"direction": direction, "run_type": run_type, "include_mass": include_mass, "include_maintenance": include_maintenance,
            "idle_threshold_a": idle_cutoff()["proposal_a"]}


@register(id="fan_kpis", question="How many fans have an electrical fingerprint, how many running hours were analysed, and how many fans stand out?",
          when_to_use="Use for the headline numbers of the Fan health page: fans with a fingerprint, running hours, peer outliers, start success rate, mismatch minutes and fans with current drift.",
          how_to_read=METHOD_DOC + "A fan has a fingerprint when at least one of its runs has a steady current. A peer outlier draws a steady current more than 3.5 robust deviations (median absolute deviation scaled to a standard deviation) away from the median of its peer group (inner fans of the same tube, or the outer fans) in the same direction, with at least 3 runs. Current drift is a Theil-Sen trend (a straight line fitted robustly through the runs) whose 95% interval excludes zero, for fans with at least 5 runs; it is indicative. The start success rate is the share of commanded starts followed by a running state or current within the response tolerance. Mismatch minutes are minutes in which the running state and the current disagree.",
          outputs="Headline metrics E-K1 to E-K6 with their inputs.")
def fan_kpis(filters: Filters, direction: Direction = "both", run_type: RunType = "all", include_mass: bool = False,
             include_maintenance: bool = False):
    runs = select_runs(filters, direction, run_type, include_mass, include_maintenance)
    scope_fans = _fans_in_scope(filters)
    finger = fingerprint_rows(runs)
    drift = drift_rows(runs)
    with_print = {r["object_key"] for r in finger}
    outliers = sorted({r["object_key"] for r in finger if r["outlier"]})
    drifting = sorted({r["object_key"] for r in drift if r["flag"]})
    hours = sum(r["duration_s"] or 0 for r in runs) / 3600
    operational_hours = sum(r["duration_s"] or 0 for r in runs if r["run_type"] != "automatic test") / 3600
    test_hours = hours - operational_hours
    tol = tolerance_cutoff()["proposal_s"]
    commands = select_commands(filters, include_mass, include_maintenance)
    ok = sum(1 for r in commands if _success(r, tol))
    attempts = group_attempts(commands, tol)
    attempts_ok = sum(1 for a in attempts if a["successful"])
    stretches = select_stretches(filters, include_mass, include_maintenance)
    mismatch = sum(s["minutes"] for s in stretches)
    names = fans()
    headline = [dict(id="E-K1", label="Fans with an electrical fingerprint (at least one run with a steady current)", value=len(with_print), unit="fans"),
                dict(id="E-K1-expected", label="Fans in scope", value=len(scope_fans), unit="fans"),
                dict(id="E-K2", label="Running hours analysed (all selected runs)", value=hours, unit="hours"),
                dict(id="E-K2-operational", label="Running hours outside automatic tests", value=operational_hours, unit="hours"),
                dict(id="E-K2-test", label="Running hours in automatic tests", value=test_hours, unit="hours"),
                dict(id="E-K2-runs", label="Runs analysed", value=len(runs), unit="runs"),
                dict(id="E-K2-valid", label="Runs with a steady current", value=sum(1 for r in runs if r["valid"]), unit="runs"),
                dict(id="E-K3", label="Peer outliers (fans)", value=len(outliers), unit="fans"),
                dict(id="E-K4", label="Start success rate per attempt (repeated commands to the same fan within 60 minutes form one attempt)", value=attempts_ok / len(attempts) * 100 if attempts else None, unit="percent"),
                dict(id="E-K4-attempts", label="Start attempts", value=len(attempts), unit="attempts"),
                dict(id="E-K4-attempts-successful", label="Successful start attempts", value=attempts_ok, unit="attempts"),
                dict(id="E-K4-per-command", label="Start success rate per command (secondary)", value=ok / len(commands) * 100 if commands else None, unit="percent"),
                dict(id="E-K4-commanded", label="Commanded starts", value=len(commands), unit="starts"),
                dict(id="E-K4-successful", label="Successful starts", value=ok, unit="starts"),
                dict(id="E-K5", label="Mismatch minutes (running state and current disagree)", value=mismatch, unit="minutes"),
                dict(id="E-K6", label="Fans with current drift (indicative)", value=len(drifting), unit="fans")]
    data = [{"kpi": m["id"], "label": m["label"], "value": m["value"]} for m in headline]
    no_print = [names[f["key"]]["name"] for f in scope_fans if f["key"] not in with_print]
    return _result("fan_kpis", f"{len(with_print)} of {len(scope_fans)} fans have an electrical fingerprint; {len(outliers)} peer outlier"
                   f"{'s' if len(outliers) != 1 else ''}, {len(drifting)} with drift", filters, data,
                   scope=_scope(filters, _flags_scope(direction, run_type, include_mass, include_maintenance)), headline=headline, n=len(runs),
                   hint={**_common_hint(direction, run_type, include_mass, include_maintenance), "outliers": [names[k]["name"] for k in outliers],
                         "drifting": [names[k]["name"] for k in drifting], "no_fingerprint": no_print, "tolerance_s": tol,
                         "mismatch_min": mismatch_cutoff()["proposal_min"]},
                   caveats=["Drift and peer outliers are indicative: most fans have few runs.",
                            "Cut-offs (idle threshold, response tolerance, minimum mismatch length) are data-driven proposals."])


T1_ORDER = ("fan", "tube", "position", "fan_group", "runs", "valid_runs", "running_hours", "steady_cw_a", "steady_acw_a", "start_peak_a",
            "nominal_a", "ratio_nominal", "peer_z", "drift_a_per_30d", "status", "object_key")


def _status(row):
    if not row["valid_runs"]:
        return "No runs with current" if row["runs"] else "No runs"
    flags = []
    if row["_outlier"]:
        flags.append("Peer outlier")
    if row["_drift"]:
        flags.append("Drift (indicative)")
    if flags:
        return " and ".join(flags)
    if row["valid_runs"] < MIN_PEER_RUNS:
        return "Too few runs to compare"
    return "In line with peers"


@register(id="fan_fingerprint", question="Does every fan draw the same current as its peers when it runs?",
          when_to_use="Use for the fan health card catalogue (all fans) and the fingerprint chart: steady current per fan and direction against its peer group.",
          how_to_read=METHOD_DOC + "Peer groups: the inner fans (2 to 15) of each tube, and the outer fans (1 and 16 of both tubes, which turn in one direction only). Per group and direction the peer median and the robust deviation (1.4826 times the median absolute deviation) give a robust z score per fan: how many robust deviations the fan is from its peers. The shaded band is the median plus or minus 3.5 robust deviations (proposal). A fan is a peer outlier outside the band with at least 3 runs. The start peak is the highest current in the first running minute, an approximation of the starting surge at minute resolution. The ratio to nominal divides the steady current by the nominal current setting from the setpoint snapshots.",
          outputs="One row per fan (all fans in scope): runs, running hours, steady current per direction, start peak, nominal current, ratio to nominal, peer deviation, drift and status. The chart hint holds one dot per fan and direction.")
def fan_fingerprint(filters: Filters, direction: Direction = "both", run_type: RunType = "all", include_mass: bool = False,
                    include_maintenance: bool = False):
    runs = select_runs(filters, direction, run_type, include_mass, include_maintenance)
    finger = fingerprint_rows(runs)
    drift = drift_rows(runs)
    nom = nominal()
    by_fan = defaultdict(list)
    for r in runs:
        by_fan[r["fan"]].append(r)
    fp = defaultdict(dict)
    for r in finger:
        fp[r["object_key"]][r["direction"]] = r
    dr = defaultdict(list)
    for r in drift:
        dr[r["object_key"]].append(r)
    rows = []
    for fan in _fans_in_scope(filters):
        key = fan["key"]
        items = by_fan.get(key, [])
        valid = [r for r in items if r["valid"]]
        prints = fp.get(key, {})
        zs = [p["peer_z"] for p in prints.values() if p["peer_z"] is not None]
        z = max(zs, key=abs) if zs else None
        drifts = dr.get(key, [])
        flagged = [x for x in drifts if x["flag"]]
        slope = (max(flagged, key=lambda x: abs(x["slope_a_per_30d"])) if flagged else
                 (max(drifts, key=lambda x: abs(x["slope_a_per_30d"])) if drifts else None))
        steady_all = _median([r["steady_a"] for r in valid])
        nominal_a = nom.get(key, {}).get("nominal_a")
        row = {"fan": fan["name"], "tube": fan["tube"], "position": fan["position"], "fan_group": GROUP_LABELS[fan["group"]],
               "runs": len(items), "valid_runs": len(valid), "running_hours": sum(r["duration_s"] or 0 for r in items) / 3600,
               "steady_cw_a": prints.get("clockwise", {}).get("steady_a"), "steady_acw_a": prints.get("anticlockwise", {}).get("steady_a"),
               "start_peak_a": _median([r["start_peak_a"] for r in valid]), "nominal_a": nominal_a, "low_limit_a": nom.get(key, {}).get("low_limit_a"),
               "ratio_nominal": steady_all / nominal_a if steady_all is not None and nominal_a else None, "peer_z": z,
               "drift_a_per_30d": slope["slope_a_per_30d"] if slope else None, "object_key": key,
               "_outlier": any(p["outlier"] for p in prints.values()), "_drift": bool(flagged)}
        row["status"] = _status(row)
        rows.append(row)
    for row in rows:
        row.pop("_outlier")
        row.pop("_drift")
    dots = [{k: r[k] for k in ("fan", "object_key", "tube", "position", "fan_group", "direction", "n_runs", "steady_a", "group_median_a",
                               "robust_dev_a", "band_low_a", "band_high_a", "peer_z", "outlier", "peer_fans")} for r in finger]
    bands = {}
    for r in finger:
        bands[f"{r['group']}|{r['direction']}"] = {"group": r["fan_group"], "direction": r["direction"], "median_a": r["group_median_a"],
                                                   "band_low_a": r["band_low_a"], "band_high_a": r["band_high_a"], "fans": r["peer_fans"]}
    outliers = sorted({r["fan"] for r in finger if r["outlier"]})
    title = (f"Electrical fingerprint of every fan: {len(outliers)} peer outlier{'s' if len(outliers) != 1 else ''}"
             + (f" ({', '.join(outliers)})" if 0 < len(outliers) <= 4 else ""))
    return _result("fan_fingerprint", title, filters, [{k: r[k] for k in T1_ORDER if k in r} | {"low_limit_a": r["low_limit_a"]} for r in rows],
                   scope=_scope(filters, _flags_scope(direction, run_type, include_mass, include_maintenance)), n=len(dots),
                   hint={**_common_hint(direction, run_type, include_mass, include_maintenance), "dots": dots, "bands": list(bands.values()),
                         "outliers": outliers, "outlier_k": OUTLIER_K, "min_peer_runs": MIN_PEER_RUNS,
                         "no_runs": [r["fan"] for r in rows if not r["valid_runs"]]},
                   caveats=["Indicative: a fan's fingerprint rests on few runs for most fans; the number of runs is shown per dot.",
                            "The outer fans form one small group (up to 4 fans per direction), so their band is wide or missing.",
                            "The start peak is an approximation: the highest current in the first running minute at minute resolution."])


def _hour_split(start, end):
    """Seconds of [start, end) per (local month label, local hour)."""
    out = Counter()
    t = start
    while t < end:
        moment = _local(t)
        next_hour = (moment.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).timestamp()
        stop = min(end, next_hour)
        out[(moment.strftime("%Y-%m"), moment.hour)] += stop - t
        t = stop
    return out


@register(id="fan_operation_heatmap", question="At what hours and in which months do the fans run?",
          when_to_use="Use to see when fans run: running minutes per hour of day and month, with the night test window marked.",
          how_to_read="Each cell is the number of fan running minutes (summed over all fans in the selection) that fall in that local hour of day and month. A run that crosses an hour boundary is split over the hours. The night test window (01:00 to 03:00, when technicians test equipment by hand) is outlined. Run types (automatic test, manual exercise, night operation, operational demand) come from the Pumps and standby assets topic and can be used as a filter.",
          outputs="One row per month and hour with the running minutes; headline totals, including the share of operational running minutes on the night-operation fans.")
def fan_operation_heatmap(filters: Filters, direction: Direction = "both", run_type: RunType = "all", include_mass: bool = False,
                          include_maintenance: bool = False):
    runs = select_runs(filters, direction, run_type, include_mass, include_maintenance)
    cells = Counter()
    for r in runs:
        if r["end"] is None:
            continue
        for key, seconds in _hour_split(r["start"], r["end"]).items():
            cells[key] += seconds
    months = sorted({m for m, _ in cells})
    data = [{"month": m, "month_label": datetime.strptime(m, "%Y-%m").strftime("%b %Y"), "hour": h, "running_minutes": cells.get((m, h), 0) / 60}
            for m in months for h in range(24)]
    total_min = sum(cells.values()) / 60
    operational = [r for r in runs if r["run_type"] != "automatic test"]
    op_min = sum(r["duration_s"] or 0 for r in operational) / 60
    night_min = sum(r["duration_s"] or 0 for r in operational if r["fan"] in NIGHT_FANS) / 60
    night_window = sum(v for (m, h), v in cells.items() if h in (1, 2)) / 60
    names = [fans()[k]["name"] for k in NIGHT_FANS]
    peak = max(data, key=lambda r: r["running_minutes"]) if data else None
    headline = [dict(id="E-C2-total", label="Running minutes (all cells)", value=total_min, unit="minutes"),
                dict(id="E-C2-hours", label="Running hours (all cells)", value=total_min / 60, unit="hours"),
                dict(id="E-C2-night-window", label="Running minutes in the night test window (01:00 to 03:00)", value=night_window, unit="minutes"),
                dict(id="R-E06-share", label="Share of operational running minutes on the night-operation fans", value=night_min / op_min * 100 if op_min else None, unit="percent"),
                dict(id="R-E06-minutes", label="Operational running minutes on the night-operation fans", value=night_min, unit="minutes"),
                dict(id="R-E06-operational", label="Operational running minutes (all fans)", value=op_min, unit="minutes")]
    title = (f"When fans run: most running minutes at {peak['hour']:02d}:00 in {peak['month_label']}" if peak and peak["running_minutes"] else
             "When fans run")
    return _result("fan_operation_heatmap", title, filters, data if total_min else [],
                   scope=_scope(filters, _flags_scope(direction, run_type, include_mass, include_maintenance)), headline=headline, n=len(runs),
                   hint={**_common_hint(direction, run_type, include_mass, include_maintenance), "night_fans": names},
                   caveats=["Run types are taken from Pumps and standby assets as a filter; they are not redrawn here."])


@register(id="direction_asymmetry", question="Do the inner fans draw more current in one direction than the other?",
          when_to_use="Use to compare each inner fan's steady current clockwise against anticlockwise.",
          how_to_read=METHOD_DOC + "Only inner fans (2 to 15) that ran in both directions are paired; the outer fans turn one way only (Given). The Wilcoxon signed-rank test checks whether the paired differences (clockwise minus anticlockwise) are centred on zero; with few pairs the result is indicative.",
          outputs="One row per inner fan with both directions: steady current clockwise, anticlockwise and the difference; headline test result.")
def direction_asymmetry(filters: Filters, run_type: RunType = "all", include_mass: bool = False, include_maintenance: bool = False):
    runs = select_runs(filters, "both", run_type, include_mass, include_maintenance)
    finger = fingerprint_rows(runs)
    per = defaultdict(dict)
    for r in finger:
        if r["group"] != "outer":
            per[r["object_key"]][r["direction"]] = r
    data = []
    for key, dirs in per.items():
        if "clockwise" in dirs and "anticlockwise" in dirs:
            cw, acw = dirs["clockwise"], dirs["anticlockwise"]
            data.append({"fan": cw["fan"], "object_key": key, "tube": cw["tube"], "position": cw["position"], "clockwise_a": cw["steady_a"],
                         "anticlockwise_a": acw["steady_a"], "difference_a": cw["steady_a"] - acw["steady_a"],
                         "runs_cw": cw["n_runs"], "runs_acw": acw["n_runs"]})
    data.sort(key=lambda r: (r["tube"], r["position"]))
    diffs = [r["difference_a"] for r in data]
    p = stat = None
    if len(diffs) >= 5 and any(abs(x) > 0 for x in diffs):
        res = wilcoxon(diffs)
        stat, p = float(res.statistic), float(res.pvalue)
    median_diff = _median(diffs)
    higher = sum(1 for x in diffs if x > 0)
    headline = [dict(id="E-S3-pairs", label="Inner fans with both directions", value=len(data), unit="fans"),
                dict(id="E-S3-median-diff", label="Median difference, clockwise minus anticlockwise", value=median_diff, unit="A"),
                dict(id="E-S3-higher-cw", label="Fans drawing more current clockwise", value=higher, unit="fans"),
                dict(id="E-S3-statistic", label="Wilcoxon signed-rank statistic", value=stat, unit=None),
                dict(id="E-S3-p", label="Wilcoxon p-value (two-sided)", value=p, unit=None)]
    if p is None:
        title = f"Current by direction: {len(data)} inner fans ran both ways, too few or too similar for a test"
    else:
        side = "clockwise" if (median_diff or 0) > 0 else "anticlockwise"
        title = (f"Current by direction: inner fans draw {abs(median_diff or 0):.1f} A more {side} (median, p = {p:.3f})" if p < 0.05 else
                 f"Current by direction: no clear difference between directions (median {median_diff:+.1f} A, p = {p:.2f})")
    return _result("direction_asymmetry", title, filters, data, scope=_scope(filters, _flags_scope("both", run_type, include_mass, include_maintenance) + ["Inner fans"]),
                   headline=headline, n=len(data), hint=_common_hint("both", run_type, include_mass, include_maintenance),
                   caveats=["Indicative: anticlockwise runs are rare outside commissioning, so few fans can be paired."])


@register(id="start_peak_scatter", question="Is a fan's starting surge in line with its steady current?",
          when_to_use="Use to see each run's start peak against its steady current, coloured by tube, with peer outliers labelled.",
          how_to_read=METHOD_DOC + "The start peak is the highest current in the first running minute: an approximation of the starting surge, because a surge lasts seconds and the data has one value per minute. Runs without a usable first-minute maximum are left out.",
          outputs="One row per run with both a steady current and a start peak.")
def start_peak_scatter(filters: Filters, direction: Direction = "both", run_type: RunType = "all", include_mass: bool = False,
                       include_maintenance: bool = False):
    runs = select_runs(filters, direction, run_type, include_mass, include_maintenance)
    outliers = {r["object_key"] for r in fingerprint_rows(runs) if r["outlier"]}
    data = [{"run_id": r["run_id"], "fan": r["name"], "object_key": r["fan"], "tube": r["tube"], "direction": r["direction"],
             "start_local": _local_text(r["start"]), "steady_a": r["steady_a"], "start_peak_a": r["start_peak_a"],
             "run_type": RUN_TYPE_LABELS[r["run_type"]], "outlier_fan": r["fan"] in outliers}
            for r in runs if r["valid"] and r["start_peak_a"] is not None]
    ratio = _median([r["start_peak_a"] / r["steady_a"] for r in data if r["steady_a"]])
    surge = [r for r in data if r["steady_a"] and r["start_peak_a"] / r["steady_a"] >= SURGE_RATIO]
    surge_ratio = _median([r["start_peak_a"] / r["steady_a"] for r in surge])
    headline = [dict(id="E-C4-points", label="Runs with both values", value=len(data), unit="runs"),
                dict(id="E-C4-ratio", label="Median start peak divided by steady current", value=ratio, unit=None),
                dict(id="E-C4-surge", label=f"Runs whose first minute caught the starting surge (peak at least {SURGE_RATIO:g} times the steady current)", value=len(surge), unit="runs"),
                dict(id="E-C4-surge-ratio", label="Median start peak divided by steady current, runs that caught the surge", value=surge_ratio, unit=None)]
    title = (f"Start peak: {len(surge):,} of {len(data):,} runs caught the starting surge (about {surge_ratio:.1f} times the steady current)"
             if surge else "Start peak: no run caught the starting surge")
    return _result("start_peak_scatter", title, filters, data, scope=_scope(filters, _flags_scope(direction, run_type, include_mass, include_maintenance)),
                   headline=headline, n=len(data), hint={**_common_hint(direction, run_type, include_mass, include_maintenance),
                                                        "outliers": sorted({fans()[k]["name"] for k in outliers})},
                   caveats=["The start peak is an approximation at minute resolution."])


def _local_hours(epochs):
    """Local (Europe/Amsterdam) hour of day for an array of epoch seconds."""
    if len(epochs) == 0:
        return np.array([], dtype=int)
    return pd.to_datetime(epochs, unit="s", utc=True).tz_convert(LOCAL).hour.to_numpy()


def _band_label(low):
    return f"{low:g} to {low + TEMP_BAND_C:g} °C"


@register(id="operation_triggers", question="Do fans run outside tests when the tunnel is warm, and at what hours?",
          when_to_use="Use to check whether operational fan running (runs that are not automatic tests) follows tunnel temperature, June to September.",
          how_to_read="Tunnel temperature is the mean of the linear heat detector temperatures of the same tube in that minute (a linear heat detector is a heat-sensing cable along the tube). Temperatures are delivered for June to September only. A tube-minute counts as running when any fan of that tube has an operational run (any run type except automatic test) overlapping it. The running share is the share of tube-minutes in a temperature band and hour of day that are running. The Mann-Whitney test compares the temperatures of running and non-running tube-minutes; the effect size is the probability that a random running minute is warmer than a random non-running minute (0.5 means no difference). Indicative: no external weather is used.",
          outputs="One row per temperature band and hour with tube-minutes, running minutes and the running share; headline test result and the hour-of-day distribution.")
def operation_triggers(filters: Filters, include_mass: bool = False, include_maintenance: bool = False):
    runs = [r for r in select_runs(filters, "both", "all", include_mass, include_maintenance) if r["run_type"] != "automatic test" and r["end"] is not None]
    start, end = _period(filters)
    temps = temperature()
    run_t, idle_t = [], []
    cells = defaultdict(lambda: [0, 0])
    hours = Counter()
    for tube in (1, 2):
        if filters.location != "all" and LOCATION_OF_TUBE[tube] != filters.location:
            continue
        arr = temps[tube]
        mask = (arr["ts"] - 60 >= start) & (arr["ts"] <= end)
        ts, temp = arr["ts"][mask], arr["temp"][mask]
        running = np.zeros(len(ts), dtype=bool)
        for r in runs:
            if r["tube"] != tube:
                continue
            lo = int(np.searchsorted(ts, r["start"], side="right"))
            hi = int(np.searchsorted(ts, r["end"] + 60, side="left"))
            running[lo:hi] = True
        run_t.extend(temp[running].tolist())
        idle_t.extend(temp[~running].tolist())
        local_hours = _local_hours(ts - 60)
        bands = np.floor(temp / TEMP_BAND_C) * TEMP_BAND_C
        if len(ts):
            frame = pd.DataFrame({"band": bands, "hour": local_hours, "run": running.astype(int)})
            grouped = frame.groupby(["band", "hour"])["run"].agg(["size", "sum"])
            for (band, hour), row in grouped.iterrows():
                cell = cells[(float(band), int(hour))]
                cell[0] += int(row["size"])
                cell[1] += int(row["sum"])
            for hour, n in frame[frame["run"] == 1]["hour"].value_counts().items():
                hours[int(hour)] += int(n)
    data = [{"temp_band": _band_label(band), "band_low_c": band, "hour": hour, "minutes": v[0], "running_minutes": v[1],
             "share_pct": v[1] / v[0] * 100 if v[0] else None} for (band, hour), v in sorted(cells.items())]
    u = p = effect = None
    if len(run_t) >= 5 and len(idle_t) >= 5:
        res = mannwhitneyu(run_t, idle_t, alternative="two-sided")
        u, p = float(res.statistic), float(res.pvalue)
        effect = u / (len(run_t) * len(idle_t))
    total_run = sum(hours.values())
    night = sum(v for h, v in hours.items() if h in (1, 2))
    peak_hour = max(hours, key=hours.get) if hours else None
    headline = [dict(id="E-S5-running-minutes", label="Running tube-minutes with a temperature", value=len(run_t), unit="minutes"),
                dict(id="E-S5-other-minutes", label="Non-running tube-minutes with a temperature", value=len(idle_t), unit="minutes"),
                dict(id="E-S5-median-running", label="Median tunnel temperature, running", value=_median(run_t), unit="°C"),
                dict(id="E-S5-median-other", label="Median tunnel temperature, not running", value=_median(idle_t), unit="°C"),
                dict(id="E-S5-u", label="Mann-Whitney U", value=u, unit=None),
                dict(id="E-S5-p", label="Mann-Whitney p-value (two-sided)", value=p, unit=None),
                dict(id="E-S5-effect", label="Probability that a running minute is warmer", value=effect, unit=None),
                dict(id="E-S5-night-share", label="Share of operational running in the night test window", value=night / total_run * 100 if total_run else None, unit="percent"),
                dict(id="E-S5-peak-hour", label="Hour with the most operational running", value=peak_hour, unit=None)]
    if effect is None:
        title = "Do fans run when the tunnel is warm? Too little operational running with a temperature"
    elif abs(effect - 0.5) < 0.05:
        title = f"Do fans run when the tunnel is warm? No: running and idle minutes have similar temperatures (effect {effect:.2f})"
    else:
        if effect > 0.5:
            title = (f"Do fans run when the tunnel is warm? Yes: running minutes are warmer (median {_median(run_t):.1f} against "
                     f"{_median(idle_t):.1f} °C)")
        else:
            title = (f"Do fans run when the tunnel is warm? No: they run at night, when it is cooler (median {_median(run_t):.1f} against "
                     f"{_median(idle_t):.1f} °C)")
    return _result("operation_triggers", title, filters, data if run_t else [],
                   scope=_scope(filters, ["Operational runs (not automatic tests)", "June to September"] + _flags_scope("both", "all", include_mass, include_maintenance)[-2:]),
                   headline=headline, n=len(run_t), source=SOURCE_TEMP,
                   hint={"hours": [{"hour": h, "running_minutes": hours.get(h, 0)} for h in range(24)], "band_c": TEMP_BAND_C,
                         "include_mass": include_mass, "include_maintenance": include_maintenance},
                   empty="No operational fan running with a tunnel temperature in this selection (temperatures cover June to September).",
                   caveats=["Indicative: tunnel temperature only (no external weather); temperatures are delivered for June to September.",
                            "Consecutive minutes are not independent, so the p-value overstates certainty; read the effect size."])


@register(id="start_reliability", question="Do commanded fan starts lead to a running fan?",
          when_to_use="Use to see, per fan, how many starts were commanded and how many succeeded.",
          how_to_read="A start command is a logbook command to switch a fan on (clockwise, anticlockwise or the last active direction), or a tube-level command to switch the ventilation on at a low, high or maximum setting. A start succeeds when a running state of that fan starts, or its current rises above the idle threshold, within the response tolerance (a data-driven proposal: the 99th percentile of the observed lags). Current counts only when it is seen in a minute ending after the command; a fan that already drew current just before the command is counted as already running. A tube-level command succeeds when any fan of that tube responds. The response time is the lag to the first response, an upper bound at minute resolution. Repeated start commands to the same fan within 60 minutes of the first (an operator retrying) form one start attempt (a proposal; 15 and 120 minutes shown as sensitivity); an attempt succeeds when any of its commands succeeds. The headline rate is per attempt; the per-command rate is kept as a secondary number.",
          outputs="One row per fan (and per tube for tube-level commands) with commanded starts, start attempts, successful attempts, successful and failed commands and the median response time.")
def start_reliability(filters: Filters, include_mass: bool = False, include_maintenance: bool = False, tolerance_s: int | None = None,
                      attempt_window_min: Literal[15, 60, 120] = ATTEMPT_WINDOW_MIN):
    tol = tolerance_cutoff()["proposal_s"] if tolerance_s is None else tolerance_s
    commands = select_commands(filters, include_mass, include_maintenance)
    attempts = group_attempts(commands, tol, attempt_window_min)
    per_attempts = defaultdict(list)
    for a in attempts:
        per_attempts[a["object_key"]].append(a)
    per = defaultdict(list)
    for r in commands:
        per[(r["object_key"], r["target"], r["tube"])].append(r)
    order = {k: i for i, k in enumerate(fans())}
    data = []
    for (key, target, tube), items in sorted(per.items(), key=lambda kv: (kv[0][2], order.get(kv[0][0], 99))):
        ok = [r for r in items if _success(r, tol)]
        mine = per_attempts.get(key, [])
        mine_ok = sum(1 for a in mine if a["successful"])
        data.append({"fan": target, "object_key": key, "tube": tube, "commanded": len(items), "attempts": len(mine), "successful_attempts": mine_ok,
                     "attempt_success_pct": mine_ok / len(mine) * 100 if mine else None,
                     "successful": len(ok), "failures": len(items) - len(ok),
                     "success_pct": len(ok) / len(items) * 100, "median_response_s": _median([r["lag_s"] for r in ok if r["evidence"] != "already running"]),
                     "by_running_state": sum(1 for r in ok if r["evidence"] == "running state"), "by_current": sum(1 for r in ok if r["evidence"] == "current"),
                     "already_running": sum(1 for r in ok if r["evidence"] == "already running")})
    total = sum(r["commanded"] for r in data)
    ok = sum(r["successful"] for r in data)
    sens = [{"variant": f"{t // 60} minute{'s' if t != 60 else ''}" + (" (proposal)" if t == tolerance_cutoff()["proposal_s"] else ""), "cutoff": t,
             "successful": sum(1 for r in commands if _success(r, t)), "commanded": len(commands)} for t in sorted(set(TOLERANCE_SENSITIVITY) | {tolerance_cutoff()["proposal_s"]})]
    failures = [{"target": r["target"], "ts_local": _local_text(r["ts"]), "command": r["command_en"], "lag_s": r["lag_s"]}
                for r in commands if not _success(r, tol)]
    n_att = len(attempts)
    ok_att = sum(1 for a in attempts if a["successful"])
    attempt_sens = []
    for w in ATTEMPT_SENSITIVITY:
        grouped = group_attempts(commands, tol, w)
        good = sum(1 for a in grouped if a["successful"])
        attempt_sens.append({"variant": f"{w} minutes" + (" (proposal)" if w == ATTEMPT_WINDOW_MIN else ""), "cutoff": w, "attempts": len(grouped),
                             "successful_attempts": good, "success_pct": good / len(grouped) * 100 if grouped else None})
    headline = [dict(id="E-K4", label="Start success rate per attempt", value=ok_att / n_att * 100 if n_att else None, unit="percent"),
                dict(id="E-K4-attempts", label="Start attempts", value=n_att, unit="attempts"),
                dict(id="E-K4-attempts-successful", label="Successful start attempts", value=ok_att, unit="attempts"),
                dict(id="E-K4-per-command", label="Start success rate per command (secondary)", value=ok / total * 100 if total else None, unit="percent"),
                dict(id="E-K4-commanded", label="Commanded starts", value=total, unit="starts"),
                dict(id="E-K4-successful", label="Successful starts", value=ok, unit="starts"),
                dict(id="E-K4-failures", label="Start failures", value=total - ok, unit="starts"),
                dict(id="E-T2-by-state", label="Successes confirmed by a running state", value=sum(r["by_running_state"] for r in data), unit="starts"),
                dict(id="E-T2-by-current", label="Successes confirmed by current only", value=sum(r["by_current"] for r in data), unit="starts"),
                dict(id="E-T2-already-running", label="Starts commanded while the fan already drew current (counted as successful)", value=sum(r["already_running"] for r in data), unit="starts")]
    already = sum(r["already_running"] for r in data)
    title = (f"Do commanded starts succeed? {ok_att:,} of {n_att:,} attempts ({ok_att / n_att * 100:.1f}%) did; {ok:,} of {total:,} commands" if total else
             "Do commanded starts succeed? No start commands in this selection")
    return _result("start_reliability", title, filters, data, scope=_scope(filters, [f"Response tolerance {tol // 60} min", f"Attempt window {attempt_window_min} min"] + _flags_scope("both", "all", include_mass, include_maintenance)[-2:]),
                   headline=headline, n=total, source=SOURCE,
                   hint={"attempt_window_min": attempt_window_min, "attempt_sensitivity": attempt_sens, "tolerance_s": tol, "tolerance_basis": tolerance_cutoff()["basis"], "sensitivity": sens, "failures": failures[:60],
                         "vocabulary": command_vocabulary(), "include_mass": include_mass, "include_maintenance": include_maintenance},
                   empty="No start commands in this selection. Most commands were given during commissioning: try including commissioning.",
                   caveats=["Most start commands were given during commissioning (1 to 7 June); the operational period has few.",
                            "Many successful starts are confirmed by current only: the fan draws current but no running state is logged. "
                            "The response time is an upper bound at minute resolution.",
                            "The response tolerance follows the 99th percentile rule, but the lags form a continuous tail up to the 30-minute search "
                            "window, so the proposal is generous; the sensitivity table shows the success rate for shorter tolerances.",
                            "A success confirmed by current only means the fan drew current but no running state was logged (see mismatches)."])


@register(id="fan_mismatches", question="When do a fan's reported running state and its measured current disagree?",
          when_to_use="Use to find minutes in which a fan is logged as running but draws no current, or draws current without a logged running state.",
          how_to_read="Running without current: a minute fully inside a logged running state whose average current is at or below the idle threshold. Current without running: a minute whose average current is above the idle threshold and that is more than 1 minute away from any logged running state of that fan. Consecutive minutes of one type form a stretch; only stretches of at least the minimum mismatch length (a data-driven proposal from the stretch-length distribution) are kept.",
          outputs="One row per fan and type with minutes, stretches and the first and last occurrence; the chart hint holds the stretches.")
def fan_mismatches(filters: Filters, include_mass: bool = False, include_maintenance: bool = False, minimum_min: int | None = None):
    stretches = select_stretches(filters, include_mass, include_maintenance, minimum_min)
    per = defaultdict(list)
    for s in stretches:
        per[(s["object_key"], s["type"])].append(s)
    order = {k: i for i, k in enumerate(fans())}
    data = []
    for (key, kind), items in sorted(per.items(), key=lambda kv: (order.get(kv[0][0], 99), kv[0][1])):
        data.append({"fan": items[0]["fan"], "object_key": key, "tube": items[0]["tube"], "type": MISMATCH_LABELS[kind],
                     "minutes": sum(s["minutes"] for s in items), "stretches": len(items),
                     "first_local": _local_text(min(s["start"] for s in items)), "last_local": _local_text(max(s["last_ts"] for s in items))})
    minimum = mismatch_cutoff()["proposal_min"] if minimum_min is None else minimum_min
    total = sum(r["minutes"] for r in data)
    by_type = Counter()
    for r in data:
        by_type[r["type"]] += r["minutes"]
    sens = []
    for m in sorted(set(MISMATCH_SENSITIVITY) | {mismatch_cutoff()["proposal_min"]}):
        part = select_stretches(filters, include_mass, include_maintenance, m)
        sens.append({"variant": f"{m} minute{'s' if m != 1 else ''}" + (" (proposal)" if m == mismatch_cutoff()["proposal_min"] else ""), "cutoff": m,
                     "stretches": len(part), "minutes": sum(s["minutes"] for s in part)})
    headline = [dict(id="E-K5", label="Mismatch minutes", value=total, unit="minutes"),
                dict(id="E-T3-running-no-current", label="Minutes running without current", value=by_type.get(MISMATCH_LABELS["running_no_current"], 0), unit="minutes"),
                dict(id="E-T3-current-no-running", label="Minutes with current but no running state", value=by_type.get(MISMATCH_LABELS["current_no_running"], 0), unit="minutes"),
                dict(id="E-T3-stretches", label="Mismatch stretches", value=len(stretches), unit="stretches"),
                dict(id="E-T3-fans", label="Fans with a mismatch", value=len({r["object_key"] for r in data}), unit="fans")]
    top = max(data, key=lambda r: r["minutes"]) if data else None
    title = (f"Mismatches: {total:,} minutes in which state and current disagree, most on {top['fan']}" if top else "Mismatches: none in this selection")
    return _result("fan_mismatches", title, filters, data, scope=_scope(filters, [f"Minimum stretch {minimum} min"] + _flags_scope("both", "all", include_mass, include_maintenance)[-2:]),
                   headline=headline, n=len(stretches),
                   hint={"minimum_min": minimum, "minimum_basis": mismatch_cutoff()["basis"], "sensitivity": sens,
                         "stretches": [{"fan": s["fan"], "type": MISMATCH_LABELS[s["type"]], "start_local": _local_text(s["start"]),
                                        "end_local": _local_text(s["last_ts"]), "minutes": s["minutes"]} for s in sorted(stretches, key=lambda s: -s["minutes"])[:60]],
                         "include_mass": include_mass, "include_maintenance": include_maintenance},
                   empty="No mismatches in this selection.",
                   caveats=["Current without running can mean the running state was not logged (for example during commissioning work), not that the fan ran unseen."])


def _window_minutes(signal_id, left, right):
    """All minutes of one motor current signal in [left, right] (epoch seconds, minute ends), straight from fact_measurement."""
    return query(f"""SELECT epoch(ts_utc) AS ts, CASE WHEN {OK.format(b=2)} THEN v_avg END AS avg, CASE WHEN {OK.format(b=4)} THEN v_min END AS min,
            CASE WHEN {OK.format(b=8)} THEN v_max END AS max FROM fact_measurement
        WHERE signal_id = ? AND ts_utc BETWEEN to_timestamp(?) AND to_timestamp(?) ORDER BY ts_utc""", [int(signal_id), float(left), float(right)])


def _run_options(key):
    tests = [t for t in test_rows_all() if t["object_key"] == key]
    out = {}
    for t in tests:
        out[t["run_id"]] = f"1 October test, {_local(t['start']):%d %b %H:%M} ({t['test_outcome']})"
    for r in runs_all():
        if r["fan"] == key:
            out[r["run_id"]] = f"Run {_local(r['start']):%d %b %Y %H:%M}, {r['direction']}, {(r['duration_s'] or 0) / 60:.0f} min"
    return out


def run_options(key):
    return _run_options(key)


def default_run(key):
    tests = [t for t in test_rows_all() if t["object_key"] == key]
    if tests:
        return tests[0]["run_id"]
    runs = [r for r in runs_all() if r["fan"] == key]
    return runs[-1]["run_id"] if runs else None


@register(id="fan_run_profile", question="What did one fan's current do during one run or test?",
          when_to_use="Use to inspect one run (or one 1 October test run) of one fan minute by minute.",
          how_to_read="The line is the minute average of motor current; the shaded band spans the minute's lowest to highest value. Shaded background marks the logged running state; markers show start and stop commands. For a test run, the test window and its outcome (from Pumps and standby assets) are marked. The window extends 10 minutes before and after the run.",
          outputs="One row per minute in the window: time, average, lowest and highest current and whether a running state covers it; markers and bands in the chart hint.")
def fan_run_profile(filters: Filters, fan: str = DEFAULT_FAN, run: str | None = None):
    info = fans().get(fan)
    if info is None:
        raise ValueError("Unknown fan.")
    run = run or default_run(fan)
    test = next((t for t in test_rows_all() if t["run_id"] == run and t["object_key"] == fan), None)
    episode = next((r for r in runs_all() if r["run_id"] == run and r["fan"] == fan), None)
    if test is None and episode is None:
        raise ValueError("Unknown run for this fan.")
    start, end = (test["start"], test["end"]) if test else (episode["start"], episode["end"] or episode["start"])
    left, right = start - 600, max(end, start + 60) + 600
    states = [r for r in runs_all() if r["fan"] == fan and r["end"] is not None and r["start"] < right and r["end"] > left]
    data = []
    for m in _window_minutes(info["signal_id"], left, right + 60):
        t = m["ts"]
        covered = any(s["start"] <= t - 60 and t <= s["end"] for s in states)
        data.append({"ts_local": _local_text(t - 60), "avg_a": m["avg"], "min_a": m["min"], "max_a": m["max"], "running": covered})
    cmds = [{"ts_local": _local_text(r["ts"]), "command": START_COMMANDS.get(r["melding"]) or OTHER_COMMANDS.get(r["melding"], "Other command")}
            for r in _commands() if r["object_key"] in (fan, f"*T.{info['tube']}0=JLA{info['tube']}00") and left <= r["ts"] <= right]
    bands = [{"start_local": _local_text(s["start"]), "end_local": _local_text(s["end"]), "direction": s["direction"]} for s in states]
    test_band = ({"start_local": _local_text(test["start"]), "end_local": _local_text(test["end"]), "outcome": test["test_outcome"],
                  "minutes_to_outcome": test["minutes_to_outcome"]} if test else None)
    label = f"{_local(start):%d %b %Y %H:%M}"
    title = f"{info['name']}, {'1 October test run' if test else 'run'} on {label}" + (f": test {test['test_outcome']}" if test else "")
    peak = max((r["max_a"] for r in data if r["max_a"] is not None), default=None)
    headline = [dict(id="E-C7-minutes", label="Minutes shown", value=len(data), unit="minutes"),
                dict(id="E-C7-peak", label="Highest current in the window", value=peak, unit="A"),
                dict(id="E-C7-running", label="Minutes inside a running state", value=sum(1 for r in data if r["running"]), unit="minutes")]
    return _result("fan_run_profile", title, filters, data, scope=f"{info['name']} | {_local(left):%d %b %Y %H:%M} to {_local(right):%H:%M} | Local time",
                   headline=headline, n=len(data),
                   hint={"fan": fan, "run": run, "commands": cmds, "states": bands, "test": test_band, "idle_threshold_a": idle_cutoff()["proposal_a"],
                         "low_limit_a": nominal().get(fan, {}).get("low_limit_a")},
                   empty="No current minutes for this run.",
                   caveats=["A failed test that stops within seconds leaves no full minute of current; the test window is still marked."])


@register(id="fan_current_history", question="Has one fan's steady current changed over time?",
          when_to_use="Use to follow one fan's steady current run by run, against its peer band and its drift trend.",
          how_to_read=METHOD_DOC + "Each dot is one run. The shaded band is the peer median plus or minus 3.5 robust deviations for that direction. The line is the Theil-Sen trend (a straight line fitted robustly through the runs), shown for directions with at least 5 runs; it is indicative. Grey background bands are the fan's unavailability periods from Silent outages, shown for reference only.",
          outputs="One row per valid run of the fan (direction filter applies); peer bands, trend lines and unavailability periods in the chart hint.")
def fan_current_history(filters: Filters, fan: str = DEFAULT_FAN, direction: Direction = "both", run_type: RunType = "all",
                        include_mass: bool = False, include_maintenance: bool = False):
    info = fans().get(fan)
    if info is None:
        raise ValueError("Unknown fan.")
    runs = select_runs(filters, direction, run_type, include_mass, include_maintenance)
    own = [r for r in runs if r["fan"] == fan and r["valid"]]
    data = [{"run_id": r["run_id"], "start_local": _local_text(r["start"]), "direction": r["direction"], "steady_a": r["steady_a"],
             "run_type": RUN_TYPE_LABELS[r["run_type"]], "duration_min": (r["duration_s"] or 0) / 60} for r in sorted(own, key=lambda r: r["start"])]
    finger = [r for r in fingerprint_rows(runs) if r["object_key"] == fan]
    bands = [{"direction": r["direction"], "median_a": r["group_median_a"], "band_low_a": r["band_low_a"], "band_high_a": r["band_high_a"],
              "peer_z": r["peer_z"]} for r in finger]
    trends = []
    for r in drift_rows(runs):
        if r["object_key"] != fan:
            continue
        points = sorted([x for x in own if x["direction"] == r["direction"]], key=lambda x: x["start"])
        t0, t1 = points[0]["start"], points[-1]["start"]
        slope_day = r["slope_a_per_30d"] / 30
        trends.append({"direction": r["direction"], "start_local": _local_text(t0), "end_local": _local_text(t1), "y0": r["intercept_a"],
                       "y1": r["intercept_a"] + slope_day * (t1 - t0) / DAY, "slope_a_per_30d": r["slope_a_per_30d"],
                       "low_a_per_30d": r["low_a_per_30d"], "high_a_per_30d": r["high_a_per_30d"], "flag": r["flag"], "n_runs": r["n_runs"]})
    start, end = _period(filters)
    outages = [{"start_local": _local_text(max(o["start"], start)), "end_local": _local_text(min(o["end"] or end, end))}
               for o in b._core(False) if o["object_key"] == fan and o["start"] < end and (o["end"] or end) > start]
    flagged = [t for t in trends if t["flag"]]
    if flagged:
        t = max(flagged, key=lambda x: abs(x["slope_a_per_30d"]))
        title = f"{info['name']}: current {'rises' if t['slope_a_per_30d'] > 0 else 'falls'} {abs(t['slope_a_per_30d']):.1f} A per 30 days ({t['direction']}, indicative)"
    else:
        title = f"{info['name']}: current over time, no clear drift ({len(data)} run{'s' if len(data) != 1 else ''})"
    headline = [dict(id="E-C8-runs", label="Runs with a steady current", value=len(data), unit="runs"),
                dict(id="E-C8-outages", label="Unavailability periods (reference, Silent outages)", value=len(outages), unit="periods")]
    return _result("fan_current_history", title, filters, data, scope=_scope(filters, [info["name"]] + _flags_scope(direction, run_type, include_mass, include_maintenance)),
                   headline=headline, n=len(data), hint={"fan": fan, "bands": bands, "trends": trends, "outages": outages, **_common_hint(direction, run_type, include_mass, include_maintenance)},
                   empty=f"{info['name']} has no run with a steady current in this selection.",
                   caveats=["Drift is indicative: Theil-Sen needs at least 5 runs, and runs differ in length and conditions."])


def _flags_from(runs, commands, as_epoch):
    """Flags as of a moment from pre-selected runs and commands: peer outlier and drift (fan and direction) on the runs that
    started before the moment, start failures in the 30 days before it."""
    runs = [r for r in runs if r["start"] < as_epoch]
    out = {}
    for r in fingerprint_rows(runs):
        if r["outlier"]:
            out[(r["object_key"], "Peer outlier", r["direction"])] = r["peer_z"]
    for r in drift_rows(runs):
        if r["flag"]:
            out[(r["object_key"], "Current drift (indicative)", r["direction"])] = r["slope_a_per_30d"]
    tol = tolerance_cutoff()["proposal_s"]
    fails = Counter(cmd["object_key"] for cmd in commands
                    if as_epoch - WATCH_START_DAYS * DAY <= cmd["ts"] < as_epoch and not _success(cmd, tol) and cmd["object_key"] in fans())
    for key, n in fails.items():
        out[(key, "Start failures", None)] = n
    return out


def _day_end(epoch):
    day = _local(epoch).date() + timedelta(days=1)
    return datetime.combine(day, datetime.min.time(), tzinfo=LOCAL).timestamp()


@lru_cache(maxsize=64)
def flag_timeline(filters, run_type="all", include_mass=False, include_maintenance=False, until=None):
    """Per flag key: the moments it was raised and the flags that hold at `until`. Flags are evaluated at the end of every local
    day on which a run or a start command happened (and on the day a start failure leaves the 30-day window), so dates are days."""
    start, period_end = _period(filters)
    end = period_end if until is None else until
    runs = select_runs(filters, "both", run_type, include_mass, include_maintenance, until=end)
    commands = select_commands(filters, include_mass, include_maintenance, until=end)
    moments = {_day_end(r["start"]) for r in runs} | {_day_end(c["ts"]) for c in commands} | {_day_end(c["ts"] + WATCH_START_DAYS * DAY) for c in commands}
    first, held = {}, {}
    for moment in sorted(m for m in moments if start < m < end) + [end]:
        flags = _flags_from(runs, commands, moment)
        for key in flags:
            if key not in held:
                first.setdefault(key, []).append(moment)
        held = flags
    return first, held


@register(id="fan_watchlist", question="Which fans had unusual current or failed starts as of a given date?",
          when_to_use="Use to see, as of a date, the fans that are peer outliers, show current drift or had start failures in the 30 days before.",
          how_to_read="Only runs and commands up to the chosen date count. Reasons: peer outlier (steady current more than 3.5 robust deviations from its peer group, at least 3 runs), current drift (Theil-Sen trend whose 95% interval excludes zero, at least 5 runs; indicative) and start failures (commanded starts without a response within the tolerance in the 30 days before the date). Since is the moment the flag was last raised. All early-warning results are indicative.",
          outputs="One row per fan, reason and direction flagged at the date, with the value and the moment since when it holds.")
def fan_watchlist(filters: Filters, as_of: date = DEFAULT_AS_OF, run_type: RunType = "all", include_mass: bool = False,
                  include_maintenance: bool = False):
    until = datetime.combine(as_of + timedelta(days=1), datetime.min.time(), tzinfo=LOCAL).timestamp()
    until = min(until, _period(filters)[1])
    first, held = flag_timeline(filters, run_type, include_mass, include_maintenance, until)
    info = fans()
    data = []
    for (key, reason, direction), value in sorted(held.items(), key=lambda kv: (info[kv[0][0]]["tube"], info[kv[0][0]]["position"], kv[0][1])):
        data.append({"fan": info[key]["name"], "object_key": key, "tube": info[key]["tube"], "reason": reason, "direction": direction or "",
                     "value": value, "unit": "robust z" if reason == "Peer outlier" else "A per 30 days" if reason.startswith("Current") else "failures",
                     "since": _local(first[(key, reason, direction)][-1] - 1).date().isoformat()})
    flagged = len({r["object_key"] for r in data})
    headline = [dict(id="E-T5-fans", label="Fans on the watchlist", value=flagged, unit="fans"),
                dict(id="E-T5-flags", label="Flags", value=len(data), unit="flags"),
                dict(id="E-T5-outlier", label="Peer outlier flags", value=sum(1 for r in data if r["reason"] == "Peer outlier"), unit="flags"),
                dict(id="E-T5-drift", label="Drift flags (indicative)", value=sum(1 for r in data if r["reason"].startswith("Current")), unit="flags"),
                dict(id="E-T5-starts", label="Start failure flags", value=sum(1 for r in data if r["reason"] == "Start failures"), unit="flags")]
    title = f"Fans with unusual current (as of {as_of:%d %b %Y}): {flagged} fan{'s' if flagged != 1 else ''} flagged"
    return _result("fan_watchlist", title, filters, data, scope=_scope(filters, [f"As of {as_of:%d %b %Y}"] + _flags_scope("both", run_type, include_mass, include_maintenance)),
                   headline=headline, n=len(data), hint={"as_of": as_of.isoformat(), "run_type": run_type, "include_mass": include_mass,
                                                        "include_maintenance": include_maintenance},
                   empty=f"No fan flagged as of {as_of:%d %b %Y}.",
                   caveats=["Indicative: flags rest on few runs per fan."])


@register(id="test_current_profile", question="How much current did each fan draw during the automatic test of 1 October 2026?",
          when_to_use="Use to compare fans under controlled conditions: every fan ran on its own for about 10 minutes (inner) or 5 minutes (outer) during the automatic test.",
          how_to_read="The automatic ventilation test switches fans on one by one with a test-active signal. The current during the test is the median of the minute averages above the idle threshold over the minutes fully inside the test window (test start to outcome). The peer deviation is the robust z score against the other fans of the same peer group and direction in the same test. The test outcome (passed or failed) comes from the Pumps and standby assets topic, shown for reference. A fan that failed within seconds has no full minute of current.",
          outputs="One row per 1 October test run (31 fans): direction, current, peer deviation and the test outcome.")
def test_current_profile(filters: Filters, direction: Direction = "both"):
    start, end = _period(filters)
    rows = [t for t in test_rows_all() if start <= t["start"] < end and (filters.location == "all" or t["location"] == filters.location)
            and (direction == "both" or t["direction"] == direction)]
    data = [{"fan": t["fan"], "object_key": t["object_key"], "tube": t["tube"], "position": t["position"], "direction": t["direction"] or "No running state logged",
             "current_a": t["current_a"], "current_minutes": t["current_minutes"], "group_median_a": t["group_median_a"], "peer_z": t["peer_z"],
             "test_outcome": t["test_outcome"].capitalize() if t["test_outcome"] else None, "minutes_to_outcome": t["minutes_to_outcome"],
             "start_local": _local_text(t["start"])} for t in rows]
    failed = [r for r in data if r["test_outcome"] == "Failed"]
    unusual_failed = [r["fan"] for r in failed if r["peer_z"] is not None and abs(r["peer_z"]) > OUTLIER_K]
    no_current_failed = [r["fan"] for r in failed if r["current_a"] is None]
    headline = [dict(id="E-T4-tests", label="Fans tested", value=len(data), unit="fans"),
                dict(id="E-T4-failed", label="Failed tests (reference, Pumps and standby assets)", value=len(failed), unit="fans"),
                dict(id="E-T4-unusual", label="Fans with unusual test current (more than 3.5 robust deviations)", value=sum(1 for r in data if r["peer_z"] is not None and abs(r["peer_z"]) > OUTLIER_K), unit="fans"),
                dict(id="E-T4-failed-no-current", label="Failed tests without a full minute of current", value=len(no_current_failed), unit="fans")]
    title = (f"Current during the 1 October test: {len(failed)} failed test{'s' if len(failed) != 1 else ''}"
             + (f", {len(no_current_failed)} of them stopped before a full minute of current" if no_current_failed else "")) if data else "Current during the 1 October test"
    return _result("test_current_profile", title, filters, data, scope=" | ".join(["Automatic test of 1 October 2026", {"all": "Both tubes", "T.10": "Tube 1 (west)", "T.20": "Tube 2 (east)"}.get(filters.location, "Both tubes"),
                                     DIRECTION_LABELS[direction], "Local time"]),
                   headline=headline, n=len(data), tables=["fact_test_run", "fact_measurement", "fact_episode"],
                   hint={"failed": [r["fan"] for r in failed], "unusual_failed": unusual_failed, "no_current_failed": no_current_failed, "direction": direction},
                   empty="The 1 October test is outside this selection. Include 1 October 2026 in the date range.",
                   caveats=["One test round only; the test outcome is a reference from Pumps and standby assets."])


@lru_cache(maxsize=1)
@disk_cached
def _future_events():
    """Per fan: moments of fan failures (Failure landscape), outage starts (Silent outages) and failed tests (Pumps and standby assets)."""
    info = fans()
    out = defaultdict(list)
    for f in c._failures("strict"):
        if f["object_key"] in info and c._counted(f, False, True, False):
            out[f["object_key"]].append((f["start"], "Fan failure"))
    for o in b._core(False):
        if o["object_key"] in info:
            out[o["object_key"]].append((o["start"], "Outage"))
    for t in query("""SELECT object_key, epoch(start_utc) AS ts FROM fact_test_run WHERE object_class = 'physical_fan' AND outcome = 'failed'
                      AND in_default_scope AND is_primary_for_analysis"""):
        out[t["object_key"]].append((t["ts"], "Failed test"))
    return {k: sorted(v) for k, v in out.items()}


def _first_event(key, moment):
    for ts, kind in _future_events().get(key, []):
        if moment < ts <= moment + BACKTEST_DAYS * DAY:
            return ts, kind
    return None


@register(id="fan_backtest", question="Were flagged fans followed by a failure, an outage or a failed test within 30 days?",
          when_to_use="Use to judge whether the fan watchlist flags would have warned ahead of real problems.",
          how_to_read="An alert is the moment a fan was first flagged (peer outlier, current drift or start failures). An alert is a hit when the fan had a fan failure (from Failure landscape), an outage (from Silent outages) or a failed test (from Pumps and standby assets) within the next 30 days. The base rate is the same share among all fans with a fingerprint over the same 30-day windows. Lift is the hit rate divided by the base rate (above 1 means the flags pick out fans that go on to have problems). Alert burden is alerts per 30 days. Indicative: n is small.",
          outputs="One row per alert with the first event and lead time, and a summary row with hit rate, base rate, lift and alert burden.")
def fan_backtest(filters: Filters, run_type: RunType = "all", include_mass: bool = False, include_maintenance: bool = False):
    first, _ = flag_timeline(filters, run_type, include_mass, include_maintenance)
    info = fans()
    alerts = []
    for (key, reason, direction), moments in first.items():
        for moment in moments:
            alerts.append((moment, key, reason, direction))
    alerts.sort()
    data = []
    for moment, key, reason, direction in alerts:
        hit = _first_event(key, moment)
        data.append({"fan": info[key]["name"], "object_key": key, "reason": reason, "direction": direction or "", "alert_date": _local(moment - 1).date().isoformat(),
                     "followed": "Yes" if hit else "No", "event": hit[1] if hit else "", "lead_days": (hit[0] - moment) / DAY if hit else None})
    runs = select_runs(filters, "both", run_type, include_mass, include_maintenance, valid_only=True)
    assessed = sorted({r["fan"] for r in runs})
    hits = sum(1 for r in data if r["followed"] == "Yes")
    hit_rate = hits / len(data) if data else None
    base = []
    for moment, _, _, _ in alerts:
        base.append(sum(1 for key in assessed if _first_event(key, moment)) / len(assessed) if assessed else 0)
    base_rate = float(np.mean(base)) if base else None
    lift = hit_rate / base_rate if hit_rate is not None and base_rate else None
    start, end = _period(filters)
    burden = len(data) / ((end - start) / DAY) * 30 if end > start else None
    truncated = sum(1 for moment, *_ in alerts if moment + BACKTEST_DAYS * DAY > end)
    summary = {"fan": "Summary", "reason": f"{len(data)} alerts", "direction": "", "alert_date": None,
               "followed": f"{hits} of {len(data)}" if data else "0", "event": f"Base rate {base_rate * 100:.1f}%" if base_rate is not None else "",
               "lead_days": None, "hit_rate_pct": hit_rate * 100 if hit_rate is not None else None, "base_rate_pct": base_rate * 100 if base_rate is not None else None,
               "lift": lift}
    headline = [dict(id="E-S6-alerts", label="Alerts", value=len(data), unit="alerts"),
                dict(id="E-S6-hits", label="Alerts followed by a problem within 30 days", value=hits, unit="alerts"),
                dict(id="E-S6-hit-rate", label="Hit rate", value=hit_rate * 100 if hit_rate is not None else None, unit="percent"),
                dict(id="E-S6-base-rate", label="Base rate (all fans with a fingerprint, same windows)", value=base_rate * 100 if base_rate is not None else None, unit="percent"),
                dict(id="E-S6-lift", label="Lift (hit rate divided by base rate)", value=lift, unit=None),
                dict(id="E-S6-burden", label="Alert burden (alerts per 30 days)", value=burden, unit="alerts"),
                dict(id="E-S6-truncated", label="Alerts whose 30-day window runs past the end of the data", value=truncated, unit="alerts")]
    title = (f"Backtest: {hits} of {len(data)} alerts were followed by a problem within 30 days (lift {lift:.1f})" if lift is not None else
             f"Backtest: {hits} of {len(data)} alerts were followed by a problem within 30 days")
    return _result("fan_backtest", title, filters, data + ([summary] if data else []),
                   scope=_scope(filters, ["30-day horizon"] + _flags_scope("both", run_type, include_mass, include_maintenance)), headline=headline, n=len(data),
                   tables=["fact_episode", "fact_measurement", "fact_event", "fact_test_run"],
                   hint={"assessed_fans": len(assessed), "include_mass": include_mass, "include_maintenance": include_maintenance},
                   empty="No alerts in this selection, so there is nothing to backtest.",
                   caveats=["Indicative: few alerts and few fans; a lift from a handful of alerts is unstable.",
                            "Alerts in the last 30 days of the data have a shortened window."])


@register(id="fan_cutoffs", question="Which data-driven cut-offs does the fan analysis use, and how sensitive are the results to them?",
          when_to_use="Use to see the idle threshold, response tolerance, minimum mismatch length and peer outlier band, with their basis and sensitivity tables.",
          how_to_read="Every cut-off is a proposal derived from the data, not a ProRail rule. Idle threshold: the valley between the off current and the running current in the distribution of minute averages. Response tolerance: the 99th percentile of observed lags from a start command to a response. Minimum mismatch length: from the length distribution of mismatch stretches. Peer outlier band: 3.5 robust deviations. The control system's own low-current setting (a rule value from the setpoints) is shown for comparison only and is never tuned.",
          outputs="One row per cut-off with the proposal, unit and basis; sensitivity tables in the chart hint.")
def fan_cutoffs(filters: Filters, include_mass: bool = False, include_maintenance: bool = False):
    idle = idle_cutoff()
    tol = tolerance_cutoff()
    mis = mismatch_cutoff()
    lows = sorted({v["low_limit_a"] for v in nominal().values() if v["low_limit_a"] is not None})
    data = [{"cutoff_id": "idle", "variant": "Idle threshold", "cutoff": idle["proposal_a"], "unit": "A", "basis": idle["basis"]},
            {"cutoff_id": "tolerance", "variant": "Response tolerance", "cutoff": tol["proposal_s"], "unit": "seconds", "basis": tol["basis"]},
            {"cutoff_id": "mismatch", "variant": "Minimum mismatch length", "cutoff": mis["proposal_min"], "unit": "minutes", "basis": mis["basis"]},
            {"cutoff_id": "outlier", "variant": "Peer outlier band", "cutoff": OUTLIER_K, "unit": "robust deviations",
             "basis": "Proposal from the prompt: 3.5 robust deviations is a common robust outlier rule (Iglewicz and Hoaglin); at least 3 runs required."}]
    idle_sens = []
    all_runs = runs_all()
    for t in sorted(set(IDLE_SENSITIVITY) | {idle["proposal_a"]}):
        minutes = _minutes()
        above = sum(int((arr["avg"] > t).sum()) for arr in minutes.values())
        idle_sens.append({"variant": f"{t:g} A" + (" (proposal)" if t == idle["proposal_a"] else "") + (" (control-system low-current setting, reference)" if t in lows else ""),
                          "cutoff": t, "minutes_above": above})
    runs = select_runs(filters, "both", "all", include_mass, include_maintenance)
    outlier_sens = []
    for k in (2.5, 3.0, 3.5, 4.0, 5.0):
        rows = fingerprint_rows(runs)
        n = len({r["object_key"] for r in rows if r["peer_z"] is not None and abs(r["peer_z"]) > k and r["n_runs"] >= MIN_PEER_RUNS})
        outlier_sens.append({"variant": f"{k:g} robust deviations" + (" (proposal)" if k == OUTLIER_K else ""), "cutoff": k, "fans": n})
    return _result("fan_cutoffs", "Cut-offs used by the fan analysis (data-driven proposals)", filters, data,
                   scope=_scope(filters, "All fans"), n=len(all_runs),
                   hint={"idle_sensitivity": idle_sens, "idle_histogram": idle["histogram"], "tolerance_sensitivity": start_reliability(filters, include_mass=include_mass, include_maintenance=include_maintenance).chart_hint["sensitivity"],
                         "mismatch_sensitivity": fan_mismatches(filters, include_mass=include_mass, include_maintenance=include_maintenance).chart_hint["sensitivity"],
                         "mismatch_distribution": mis["distribution"], "outlier_sensitivity": outlier_sens, "low_current_setting_a": lows,
                         "tolerance": {k: v for k, v in tol.items() if k != "basis"}, "idle": {k: v for k, v in idle.items() if k not in ("histogram", "basis")}},
                   caveats=["Cut-offs are proposals; the page lets you see how the results move with them."])


E_FUNCTIONS = ["fan_kpis", "fan_fingerprint", "fan_operation_heatmap", "direction_asymmetry", "start_peak_scatter", "operation_triggers",
               "start_reliability", "fan_run_profile", "fan_current_history", "fan_watchlist", "test_current_profile", "fan_mismatches",
               "fan_backtest", "fan_cutoffs"]
WARM_CALLS = [("fan_kpis", {}), ("fan_fingerprint", {}), ("fan_operation_heatmap", {}), ("direction_asymmetry", {}), ("start_peak_scatter", {}),
              ("operation_triggers", {}), ("start_reliability", {}), ("fan_mismatches", {}), ("fan_cutoffs", {}), ("fan_run_profile", {}),
              ("fan_current_history", {}), ("test_current_profile", {}), ("fan_watchlist", {}), ("fan_watchlist", {"as_of": SECOND_AS_OF}),
              ("fan_backtest", {})]
