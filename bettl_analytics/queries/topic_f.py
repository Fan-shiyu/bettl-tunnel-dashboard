"""Topic F: event replay.

What happened, minute by minute, during a system-wide event (a mass event: many components across several systems
becoming unavailable at once)? Which equipment lost power, what recovered by itself, what needed people, what stayed
broken afterwards, and what should be checked after the next event? The 15 July 2026 power loss is the default story.
Inferred classifications (recovery type, power class) are hypotheses and are labelled so everywhere.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
from statistics import median
from typing import Literal

import numpy as np

from ..cache import disk_cached
from ..db import query
from ..filters import Filters
from ..format import fmt_duration, infer_format
from ..registry import register
from ..result import AnalysisResult, Column, Metric, json_safe
from ..style import unit_display
from . import shared_events as se
from . import topic_b as b

LOCAL = b.LOCAL
MINUTE = 60
HOUR = 3600
DAY = 86400.0
TABLES = ["fact_episode", "fact_event", "fact_measurement", "measurement_window", "dim_object", "dim_signal", "fact_incident"]
SOURCE = "Source: BETTL control-system logbook and minute measurements (cleaned)"
EMPTY = "No system-wide event in the selected period. Widen the date range or include commissioning."
HYP = " (hypothesis)"

# Analysis parameters (proposals with sensitivity unless stated as Given or fixed by the prompt).
MERGE_GAP_S = 2 * HOUR                 # windows less than 2 hours apart form one episode (decision)
PRE_S = 3 * HOUR                       # outages from 3 hours before the episode start
BASELINE_S = 24 * HOUR                 # baseline period before the episode
STABLE_S = 60 * MINUTE                 # recovery end: stays within tolerance for 60 minutes
STABLE_SENSITIVITY = (30 * MINUTE, 60 * MINUTE, 120 * MINUTE)
COMMAND_S = 5 * MINUTE                 # manual recovery: command, reset or acknowledge within 5 minutes before the end
COMMAND_SENSITIVITY = (2 * MINUTE, 5 * MINUTE, 10 * MINUTE)
LINGER_S = 24 * HOUR                   # lingering: still unavailable 24 hours after recovery end
POWER_LAG_S = 2 * MINUTE               # lost power: unavailable within 2 minutes after the mains loss
MAINS_LOOKBACK_S = 7 * DAY             # mains loss from measurements: below the 1st percentile of the 7 days before
WINDOWS = {"24h": 24 * HOUR, "72h": 72 * HOUR, "7d": 7 * DAY}
STILL_OUT = (1, 6, 24, 72)
DEFAULT_SYSTEM = "JLA"
# Power vocabulary in the logbook (documented): mains loss and restoration on the UPSs and the energy manager, UPS on battery.
MAINS_STATES = ("Netvoeding uitval", "Uitval NET-Spanning")
UPS_BATTERY_STATES = ("UPS bedrijf",)
POWER_EVENT_STATES = ("Netvoeding uitval", "Uitval NET-Spanning", "UPS bedrijf", "Handmatige bypass in", "Normaal bedrijf",
                      "Uitval voeding A", "Uitval voeding B", "Uitval voeding A+B")
# Main feed signals (documented choice): the three bicycle-shed energy monitors of the station supply (EKC001, EKC002) and the
# 400 V distribution (EKB001, EKB002): voltage of phase L1, frequency and active power.
FEED_SIGNALS = (420, 418, 426, 431, 442, 453)
UPS_CHARGE_SIGNALS = (413, 415)        # battery charge (%): constant 0 in the data, so not usable (see caveat)
UPS_RUNTIME_SIGNALS = (412, 414)       # battery runtime (min): a placeholder value about 95% of the time (Given), excluded
DRILL_QUANTITIES = ("Motorstroom", "Snelheid", "Meetwaarde")
MAX_DRILL_SIGNALS = 8

AfterWindow = Literal["24h", "72h", "7d"]
StillOut = Literal[1, 6, 24, 72]


def _plural(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _local(epoch):
    return datetime.fromtimestamp(epoch, LOCAL)


def _ts(epoch):
    return datetime.fromtimestamp(epoch, LOCAL).isoformat()


# ---------------------------------------------------------------- episodes (logic flow step 1)

@lru_cache(maxsize=1)
def _all_warnings():
    from .topic_a import _warnings
    rows = _warnings(Filters(include_commissioning=True, date_from="2026-06-01", min_duration_s=0))
    return [{"incident_id": w["incident_id"], "start": w["start_utc"].timestamp(), "end": w["end_utc"].timestamp(),
             "hours": w["duration_h"], "driver": w["driver_system"], "driver_code": w["driver_system_code"],
             "driver_component": w["driver_display_name"], "max_level": w["max_level"]} for w in rows]


def _overlapping(start, end):
    return [w for w in _all_warnings() if w["start"] < end and w["end"] > start]


@lru_cache(maxsize=1)
@disk_cached
def episodes():
    """f_episode: mass-event windows that overlap the same warning or are less than 2 hours apart form one disruption episode."""
    windows = sorted(se.mass_event_windows()["windows"], key=lambda w: w["start"])
    out = []
    for window in windows:
        ids = {w["incident_id"] for w in _overlapping(window["start"], window["end"] + se.MASS_MARGIN_S)}
        if out:
            current = out[-1]
            if window["start"] - current["end"] < MERGE_GAP_S or (ids & current["warning_ids"]):
                current["end"] = max(current["end"], window["end"])
                current["windows"].append(window)
                current["warning_ids"] |= ids
                continue
        out.append({"start": window["start"], "end": window["end"], "windows": [window], "warning_ids": set(ids)})
    rows = []
    for ep in out:
        start = ep["start"]
        labels = Counter(w["label"] for w in ep["windows"])
        label = max(labels.items(), key=lambda item: (item[1], item[0] == "power-related (hypothesis)", item[0]))[0]
        warnings = _overlapping(start, ep["end"] + se.MASS_MARGIN_S)
        rows.append({"episode_id": _local(start).strftime("%Y-%m-%d-%H%M"), "start": start, "end": ep["end"],
                     "windows": [{"id": w["id"], "start": w["start"], "end": w["end"], "components": len(w["objects"]),
                                  "systems": len(w["systems"]), "label": w["label"]} for w in ep["windows"]],
                     "label": label, "warnings": warnings, "operational": start >= b.OP_START})
    return rows


def episode_by_id(episode_id, filters):
    eps = [e for e in episodes() if (filters.include_commissioning or e["operational"])]
    if not eps:
        return None
    found = next((e for e in eps if e["episode_id"] == episode_id), None)
    if found:
        return found
    default = datetime(2026, 7, 15, 20, 1, tzinfo=LOCAL).timestamp()
    return next((e for e in eps if e["start"] - 60 <= default <= e["end"] + 60), eps[-1])


DEFAULT_EPISODE = "2026-07-15-2001"


# ---------------------------------------------------------------- concurrency curve, commands

@lru_cache(maxsize=1)
def _segments():
    """Topic B outage segments (component unavailable, primary for analysis), with system."""
    return [r for r in b._core(False) if r["availability"] == "unavailable"]


@lru_cache(maxsize=1)
@disk_cached
def _minute_counts():
    """Concurrently unavailable components per minute and system over the whole data (overlapping segments of one component count once)."""
    t0 = int(b.OBS_START // MINUTE * MINUTE)
    n = int((b.OBS_END - t0) // MINUTE) + 2
    by_object = defaultdict(list)
    system_of = {}
    for row in _segments():
        by_object[row["object_key"]].append((row["start"], row["end"]))
        system_of[row["object_key"]] = row["system_code"]
    systems = sorted(set(system_of.values()))
    index = {code: i for i, code in enumerate(systems)}
    diff = np.zeros((len(systems), n + 1), dtype=np.int32)
    for key, items in by_object.items():
        for left, right in b._union(items):
            a = max(0, int((left - t0) // MINUTE))
            c = min(n, int(np.ceil((right - t0) / MINUTE)))
            if c > a:
                diff[index[system_of[key]], a] += 1
                diff[index[system_of[key]], c] -= 1
    counts = np.cumsum(diff, axis=1)[:, :n]
    return {"t0": t0, "systems": systems, "counts": counts.astype(np.int16)}


def _curve(start, end):
    data = _minute_counts()
    a = max(0, int((start - data["t0"]) // MINUTE))
    c = min(data["counts"].shape[1], int((end - data["t0"]) // MINUTE) + 1)
    times = data["t0"] + MINUTE * np.arange(a, c)
    return times, data["counts"][:, a:c], data["systems"]


@lru_cache(maxsize=1)
@disk_cached
def _commands():
    """Command, acknowledge and reset messages (klasse Commando or Kwiteren, or a reset message) per object."""
    rows = query("""SELECT object_key, epoch(ts_utc) AS ts FROM fact_event
        WHERE stream = 'logbook' AND is_primary_for_analysis
          AND (klasse IN ('Commando', 'Kwiteren') OR melding ILIKE '%reset%')
        ORDER BY object_key, ts_utc""")
    out = defaultdict(list)
    for row in rows:
        out[row["object_key"]].append(row["ts"])
    return dict(out)


@lru_cache(maxsize=1)
def _parents():
    """Component -> its system objects (object keys that are a prefix of the component key)."""
    keys = sorted(r["object_key"] for r in query("SELECT object_key FROM dim_object"))
    out = {}
    for key in keys:
        out[key] = [p for p in keys if p != key and key.startswith(p) and len(p) >= 8]
    return out


def _manual_around(object_key, end, margin):
    """Variant for the sensitivity: a command, acknowledgement or reset within `margin` before or after the outage end."""
    for key in [object_key, *_parents().get(object_key, [])]:
        times = _commands().get(key, [])
        i = bisect_left(times, end - margin)
        if i < len(times) and times[i] <= end + margin:
            return True
    return False


def _manual(object_key, end, margin):
    for key in [object_key, *_parents().get(object_key, [])]:
        times = _commands().get(key, [])
        i = bisect_left(times, end - margin)
        if i < len(times) and times[i] <= end:
            return True
    return False


# ---------------------------------------------------------------- power (logic flow step 5)

@lru_cache(maxsize=8)
def _power_states(start, end):
    return query("""SELECT o.display_name_en AS component, o.system_code, e.state, epoch(e.start_utc) AS start_s, epoch(e.end_utc) AS end_s
        FROM fact_episode e JOIN dim_object o USING(object_key)
        WHERE e.is_primary_for_analysis AND list_contains(?, e.state) AND e.start_utc BETWEEN to_timestamp(?) AND to_timestamp(?)
          AND o.system_code IN ('EUE', 'XZK', 'EKB', 'EKC')
        ORDER BY e.start_utc""", [list(POWER_EVENT_STATES), start, end])


@lru_cache(maxsize=16)
@disk_cached
def _signal_series(signal_ids, start, end):
    rows = query("""SELECT f.signal_id, epoch(f.ts_utc) AS ts, f.v_avg, f.present_mask, f.null_mask, f.placeholder_mask
        FROM measurement_window_by_signal(?, to_timestamp(?), to_timestamp(?)) f ORDER BY f.signal_id, f.ts_utc""",
                 [list(signal_ids), start, end])
    return [(r["signal_id"], r["ts"], r["v_avg"] if (r["present_mask"] & 2 and not r["null_mask"] & 2 and not r["placeholder_mask"] & 2) else None)
            for r in rows]


@lru_cache(maxsize=1)
def _signal_info():
    return {r["signal_id"]: r for r in query("SELECT signal_id, object_key, display_name_en, unit, quantity, system_code FROM dim_signal")}


@lru_cache(maxsize=16)
@disk_cached
def power(episode_id, after="24h"):
    """f_power: logbook power moments and the feed measurements; mains loss from measurements (below the 1st percentile of the
    7 days before) confirmed against the logbook."""
    ep = episode_by_id(episode_id, Filters(include_commissioning=True))
    start, end = ep["start"] - PRE_S, max(ep["end"], ep["start"]) + WINDOWS[after]
    states = _power_states(start, end)
    mains = [s for s in states if s["state"] in MAINS_STATES and s["start_s"] >= ep["start"] - 300]
    ups = [s for s in states if s["state"] in UPS_BATTERY_STATES and s["start_s"] >= ep["start"] - 300]
    log_loss = min((s["start_s"] for s in mains), default=None)
    log_back = max((s["end_s"] for s in mains if s["end_s"] is not None and log_loss and s["start_s"] - log_loss < 600), default=None)
    ups_on = min((s["start_s"] for s in ups), default=None)
    ups_off = max((s["end_s"] for s in ups if s["end_s"] is not None and ups_on and s["start_s"] - ups_on < 600), default=None)
    history = _signal_series(FEED_SIGNALS, ep["start"] - MAINS_LOOKBACK_S, ep["start"] - PRE_S)
    p1 = {}
    for sid in FEED_SIGNALS:
        values = [v for s, _, v in history if s == sid and v is not None]
        if values:
            p1[sid] = float(np.quantile(values, 0.01))
    series = _signal_series(FEED_SIGNALS, start, end)
    detections = []
    for sid in FEED_SIGNALS:
        info = _signal_info()[sid]
        if "voltage" not in info["display_name_en"] and "active power" not in info["display_name_en"]:
            continue
        points = [(t, v) for s, t, v in series if s == sid and v is not None and t >= ep["start"] - 300]
        loss = next((t for t, v in points if sid in p1 and v < p1[sid]), None)
        back = next((t for t, v in points if loss and t > loss and v >= p1[sid]), None) if loss else None
        detections.append({"signal_id": sid, "signal": info["display_name_en"], "p1": p1.get(sid), "loss": loss, "back": back})
    meas_loss = min((d["loss"] for d in detections if d["loss"]), default=None)
    meas_back = max((d["back"] for d in detections if d["back"] and meas_loss and d["loss"] and d["loss"] - meas_loss < 600), default=None)
    values = defaultdict(list)
    for sid, t, v in series:
        values[sid].append((t, v))
    lowest = {}
    for key, word in (("voltage", "voltage"), ("frequency", "frequency")):
        candidates = [(v, t, sid) for sid, items in values.items() for t, v in items
                      if v is not None and word in _signal_info()[sid]["display_name_en"] and t >= ep["start"] - 300]
        lowest[key] = min(candidates) if candidates else None
    # Power loss used for the power class: the logbook time when it confirms the measurements, otherwise the measured minute.
    loss = log_loss if log_loss and (meas_loss is None or abs(log_loss - meas_loss) < 600) else meas_loss
    return {"episode_id": ep["episode_id"], "start": start, "end": end, "log_loss": log_loss, "log_back": log_back, "ups_on": ups_on,
            "ups_off": ups_off, "meas_loss": meas_loss, "meas_back": meas_back, "loss": loss, "detections": detections, "p1": p1,
            "series": series, "lowest": lowest, "states": states}


# ---------------------------------------------------------------- outages, recovery (logic flow steps 2 to 4)

@lru_cache(maxsize=32)
@disk_cached
def _recovery_end(episode_id, stable_s=STABLE_S):
    """Recovery end: the concurrent count returns to at or below baseline + tolerance and stays there for `stable_s`."""
    ep = episode_by_id(episode_id, Filters(include_commissioning=True))
    times, counts, _ = _curve(ep["start"] - BASELINE_S, ep["start"] + 14 * DAY)
    total = counts.sum(axis=0)
    before = times < ep["start"]
    base = total[before]
    baseline = float(np.median(base)) if len(base) else 0.0
    minute_change = float(np.quantile(np.abs(np.diff(base)), 0.95)) if len(base) > 1 else 0.0
    # Deviation from the prompt: the minute-to-minute change is almost always 0 (counts change rarely), which gives a tolerance
    # of 0 that long lingering outages never let the count meet. The tolerance is therefore at least the typical deviation of the
    # count from its median over the 7 days before (95th percentile of the absolute difference).
    w_times, w_counts, _ = _curve(ep["start"] - 7 * DAY, ep["start"])
    week = w_counts.sum(axis=0)
    week_deviation = float(np.quantile(np.abs(week - np.median(week)), 0.95)) if len(week) else 0.0
    tolerance = max(minute_change, week_deviation)
    limit = baseline + tolerance
    ok = total <= limit
    need = int(stable_s // MINUTE)
    begin = int(np.searchsorted(times, ep["end"]))
    run = 0
    end = None
    for i in range(begin, len(total)):
        run = run + 1 if ok[i] else 0
        if run >= need:
            end = float(times[i - need + 1])
            break
    peak_i = int(np.argmax(total[~before])) + int(before.sum()) if (~before).any() else 0
    return {"baseline": baseline, "tolerance": tolerance, "minute_change": minute_change, "week_deviation": week_deviation, "limit": limit, "end": end, "peak": int(total[peak_i]) if len(total) else 0,
            "peak_time": float(times[peak_i]) if len(times) else None, "stable_s": stable_s}


@lru_cache(maxsize=32)
@disk_cached
def outages(episode_id, command_s=COMMAND_S):
    """f_component_outage: outage segments that start from 3 hours before the episode start up to the episode end."""
    ep = episode_by_id(episode_id, Filters(include_commissioning=True))
    pw = power(episode_id)
    rec = _recovery_end(episode_id)
    linger_at = (rec["end"] or ep["end"]) + LINGER_S
    out = []
    for row in _segments():
        if not (ep["start"] - PRE_S <= row["start"] <= ep["end"] + se.MASS_MARGIN_S):
            continue
        in_episode = row["start"] >= ep["start"] - se.MASS_MARGIN_S
        if row["ongoing"]:
            recovery = "not recovered"
        else:
            recovery = "manual" if _manual(row["object_key"], row["end"], command_s) else "automatic"
        if pw["loss"] is None:
            power_class = "no mains loss detected"
        else:
            power_class = "lost power" if pw["loss"] - MINUTE <= row["start"] <= pw["loss"] + POWER_LAG_S else "stayed up"
        out.append({"object_key": row["object_key"], "component": row["component"], "system": row["system"], "system_code": row["system_code"],
                    "start": row["start"], "end": None if row["ongoing"] else row["end"], "ongoing": row["ongoing"],
                    "duration_s": (row["end"] - row["start"]) if not row["ongoing"] else (b.OBS_END - row["start"]),
                    "cascade": se.cascade_of(row["start"], row["system_code"], row["object_key"]) or "",
                    "mass_related": se.mass_related(row["start"], row["end"], row["ongoing"]), "in_episode": in_episode,
                    "recovery_type": recovery, "power_class": power_class,
                    "lingering": in_episode and (row["ongoing"] or row["end"] > linger_at), "episode_id": ep["episode_id"]})
    out.sort(key=lambda r: (r["start"], r["object_key"]))
    return out


def _selection(episode_id, systems, include_cascades):
    rows = [r for r in outages(episode_id) if r["in_episode"]]
    if systems:
        rows = [r for r in rows if r["system_code"] in systems]
    if not include_cascades:
        rows = [r for r in rows if not r["cascade"]]
    return rows


# ---------------------------------------------------------------- result helper

LABELS = {"episode": "Episode", "start_local": "Start", "end_local": "End", "end_text": "End", "label": "Label", "windows": "Windows",
          "components": "Components", "systems": "Systems", "time_to_recovery_s": "Time to recovery", "warning_hours": "Warning hours",
          "lowest_margin": "Lowest safety margin", "lingering": "Lingering outages", "component": "Component", "system": "System",
          "duration_s": "Duration", "recovery_type": "Recovery type (hypothesis)", "power_class": "Power class (hypothesis)",
          "median_recovery_s": "Median recovery", "max_recovery_s": "Longest recovery", "manual_share_pct": "Manual share (hypothesis)",
          "moment": "Key moment", "time_local": "Time", "value": "Value", "check": "Suggested check (hypothesis)", "category": "Category",
          "items": "Items", "days": "Days unavailable", "rule_group_label": "Rule group", "headroom": "Headroom", "kind": "Kind",
          "detail": "Detail", "signal": "Signal", "unit": "Unit", "cascade": "Cascade", "count": "Unavailable components",
          "hours_after": "Hours after recovery end", "lingering_flag": "Lingering"}
FORMATS = {"warning_hours": "number", "lowest_margin": "number", "days": "number", "value": "number", "manual_share_pct": "pct"}


def _scope(filters, ep, extra=None):
    parts = [f"Episode {_local(ep['start']):%d %b %Y %H:%M}" if ep else "No episode", ep["label"] if ep else ""]
    if extra:
        parts.extend(extra if isinstance(extra, list) else [extra])
    parts.append("Commissioning included" if filters.include_commissioning else "Operational period")
    parts.append("Local time")
    return " | ".join(p for p in parts if p)


def _result(id, title, filters, data, *, scope, headline=None, n=None, caveats=None, hint=None, tables=None, source=None):
    records = json_safe(data or [])
    names = list(dict.fromkeys(name for record in records for name in record))
    columns = [Column(name=name, label_en=LABELS.get(name, name.replace("_", " ").capitalize()),
                      unit="percent" if name.endswith("_pct") else "seconds" if name.endswith("_s") else None,
                      format=FORMATS.get(name) or infer_format(name)) for name in names]
    return AnalysisResult(id=id, title=title, data=records, columns=columns, headline=[Metric(**item) for item in (headline or [])],
                          n=len(records) if n is None else n, caveats=caveats or [],
                          provenance={"tables": tables or TABLES, "labels": "Foundation dictionary display names; Dutch state texts used as categories only."},
                          chart_hint={"scope_caption": scope, "empty_message": EMPTY, "source_note": source or SOURCE, **json_safe(hint or {})})


def _episode_or_empty(filters, episode):
    ep = episode_by_id(episode, filters)
    if ep is None:
        return None
    start, end = b._period(filters)
    return ep


def _summary(ep, systems=None, include_cascades=True):
    rows = _selection(ep["episode_id"], systems, include_cascades)
    rec = _recovery_end(ep["episode_id"])
    groups = {}
    for group in b.HEADROOM_GROUPS:
        if group not in b._active_groups("all"):
            continue
        items = b._headroom(group, "all", False, ep["start"], max(ep["end"], (rec["end"] or ep["end"])), True)
        if items:
            groups[group] = min(item[3] for item in items)
    warning_hours = sum(w["hours"] for w in ep["warnings"])
    return {"components": len({r["object_key"] for r in rows}), "systems": len({r["system_code"] for r in rows}),
            "time_to_recovery_s": (rec["end"] - ep["start"]) if rec["end"] else None, "warning_hours": warning_hours,
            "lowest_margin": min(groups.values()) if groups else None, "margins": groups,
            "lingering": len({r["object_key"] for r in rows if r["lingering"]}), "recovery_end": rec["end"], "rows": rows}


COMMON_DOC = ("A disruption episode joins system-wide event windows (moments when many components across several systems became "
              "unavailable at once) that overlap the same warning or are less than 2 hours apart. ")
EpisodeArg = str


# ---------------------------------------------------------------- registered functions

@register(id="event_episodes", question="Which system-wide events happened, and how do they compare?",
          when_to_use="Use for the episode catalogue, the comparison chart and the episode selector of the Event replay page.",
          how_to_read=COMMON_DOC + "Time to recovery runs from the episode start until the number of unavailable components is back to normal: the median of the 24 hours before plus a tolerance (the larger of two typical variations: the 95th percentile, the value that 95% of observations stay below, of the minute-to-minute change in those 24 hours, and the 95th percentile of the deviation from the median over the 7 days before), and stays there for 60 minutes. Warning hours add the Topic A warnings that overlap the episode. Lowest safety margin is the lowest headroom (further failures a safety rule tolerates before it warns) of any rule group. Lingering outages started in the episode and were still unavailable 24 hours after recovery. The comparison is descriptive: there are only a few episodes.",
          outputs="One row per episode: start, end, label, windows, components, systems, time to recovery, warning hours, lowest margin, lingering outages.")
def event_episodes(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE):
    start, end = b._period(filters)
    selected = episode_by_id(episode, filters)
    rows = []
    for ep in episodes():
        if not (filters.include_commissioning or ep["operational"]) or not (start <= ep["start"] < end):
            continue
        s = _summary(ep)
        rows.append({"episode": ep["episode_id"], "start_local": _local(ep["start"]), "end_local": _local(ep["end"]), "label": ep["label"],
                     "windows": len(ep["windows"]), "components": s["components"], "systems": s["systems"],
                     "time_to_recovery_s": s["time_to_recovery_s"], "warning_hours": s["warning_hours"], "lowest_margin": s["lowest_margin"],
                     "lingering": s["lingering"], "selected": bool(selected and ep["episode_id"] == selected["episode_id"]),
                     "window_times": ", ".join(_local(w["start"]).strftime("%d %b %H:%M") for w in ep["windows"])})
    return _result("event_episodes", f"{len(rows)} system-wide events in the selected period" if rows else EMPTY, filters, rows, n=len(rows),
                   scope=_scope(filters, selected, "All episodes") if selected else "No episode",
                   headline=[dict(id="F-S4-episodes", label="Episodes", value=len(rows), unit="episodes")],
                   hint={"selected": selected["episode_id"] if selected else None, "merge_gap_s": MERGE_GAP_S},
                   caveats=["Descriptive comparison of a few episodes; no statistical test is possible."])


@register(id="event_kpis", question="How big was the selected system-wide event: components, systems, time to recovery, warnings, safety margin and lingering outages?",
          when_to_use="Use for the headline numbers of the Event replay page.",
          how_to_read=COMMON_DOC + "Components and systems affected count outages that started in the episode (from 2 minutes before its first window to its last window). Time to recovery, warning hours, lowest safety margin and lingering outages are defined in the episode catalogue.",
          outputs="Metrics F-K1 to F-K6 (F-K5 per rule group in the hint).")
def event_kpis(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE, systems: list[str] | None = None, include_cascades: bool = True):
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("event_kpis", EMPTY, filters, [], scope="No episode")
    s = _summary(ep, tuple(sorted(systems)) if systems else None, include_cascades)
    warn_end = max((w["end"] for w in ep["warnings"]), default=None)
    values = {k: s[k] for k in ("components", "systems", "time_to_recovery_s", "warning_hours", "lowest_margin", "lingering")}
    values.update(recovery_end_local=_local(s["recovery_end"]) if s["recovery_end"] else None, warning_end_local=_local(warn_end) if warn_end else None)
    headline = [dict(id="F-K1", label="Components affected", value=s["components"], unit="components"),
                dict(id="F-K2", label="Systems affected", value=s["systems"], unit="systems"),
                dict(id="F-K3", label="Time to recovery", value=s["time_to_recovery_s"], unit="seconds"),
                dict(id="F-K4", label="Warning hours", value=s["warning_hours"], unit="hours"),
                dict(id="F-K5", label="Lowest safety margin (headroom)", value=s["lowest_margin"], unit="failures"),
                dict(id="F-K6", label="Lingering outages", value=s["lingering"], unit="components")]
    title = (f"{_plural(s['components'], 'component')} in {_plural(s['systems'], 'system')} went out; back to normal after {fmt_duration(s['time_to_recovery_s'])}"
             if s["time_to_recovery_s"] else f"{_plural(s['components'], 'component')} in {_plural(s['systems'], 'system')} went out")
    return _result("event_kpis", title, filters, [values], n=s["components"], scope=_scope(filters, ep),
                   headline=headline, hint={"margins": s["margins"], "episode": ep["episode_id"], "label": ep["label"],
                                            "warning_end": _ts(warn_end) if warn_end else None,
                                            "recovery_end": _ts(s["recovery_end"]) if s["recovery_end"] else None})


TOP_SYSTEMS = 8


@register(id="event_unavailable_curve", question="How many components were unavailable, minute by minute, during the event?",
          when_to_use="Use for the stacked area of unavailable equipment during the event.",
          how_to_read="Each point counts the components that were unavailable at that minute, stacked by system (the 8 largest during the event and Other); overlapping outages of one component count once. Vertical lines mark mains loss and restoration, warning start and end, cascades (many components of one system at once) and the recovery end. Time steps are 1 minute for a 24-hour window and 5 or 15 minutes for longer windows.",
          outputs="One row per time step and system group with the count; key moments, the baseline and the peak in the hint.")
def event_unavailable_curve(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE, window: AfterWindow = "24h",
                            systems: list[str] | None = None):
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("event_unavailable_curve", EMPTY, filters, [], scope="No episode")
    start, end = ep["start"] - PRE_S, ep["start"] + WINDOWS[window]
    times, counts, codes = _curve(start, end)
    step = {"24h": 1, "72h": 5, "7d": 15}[window]
    times, counts = times[::step], counts[:, ::step]
    keep = [i for i, c in enumerate(codes) if not systems or c in systems]
    labels = {r["system_code"]: r["system"] for r in _segments()}
    peaks = sorted(keep, key=lambda i: -int(counts[i].max()))
    top = [i for i in peaks[:TOP_SYSTEMS] if counts[i].max() > 0]
    other = [i for i in keep if i not in top]
    data = []
    for j, t in enumerate(times):
        for i in top:
            data.append({"time_local": _local(float(t)), "system": labels.get(codes[i], codes[i]), "system_code": codes[i], "count": int(counts[i, j])})
        if other:
            data.append({"time_local": _local(float(t)), "system": "Other", "system_code": "Other", "count": int(counts[other, j].sum())})
    rec = _recovery_end(ep["episode_id"])
    pw = power(ep["episode_id"], window)
    moments = _moments(ep, pw, rec)
    total = counts[keep].sum(axis=0) if keep else np.zeros(len(times))
    episode_rows = [r for r in outages(ep["episode_id"]) if r["in_episode"] and (not systems or r["system_code"] in systems)]
    title = (f"Unavailable equipment during the {_local(ep['start']):%d %B} event: peak of {int(total.max())} components at "
             f"{_local(float(times[int(np.argmax(total))])):%d %b %H:%M}") if len(times) else EMPTY
    return _result("event_unavailable_curve", title, filters, data, n=len(times),
                   scope=_scope(filters, ep, f"From 3 hours before to {window.replace('h', ' hours').replace('7d', '7 days')} after the start"),
                   hint={"moments": moments, "baseline": rec["baseline"], "limit": rec["limit"], "step_minutes": step,
                         "peak": int(total.max()) if len(times) else 0, "systems_order": [labels.get(codes[i], codes[i]) for i in top] + (["Other"] if other else []),
                         "episode_components": len({r["object_key"] for r in episode_rows}),
                         "cascades": [{"start_local": _ts(w["start"]), "system": w["system"], "components": len(w["objects"])}
                                      for w in se.cascade_windows()["windows"] if start <= w["start"] < end and not w["in_mass_event"]]})


def _moments(ep, pw, rec):
    out = []
    def add(name, moment, value=None, source=""):
        if moment:
            out.append({"moment": name, "time_local": _ts(moment), "value": value, "source": source})
    add("Episode start (first system-wide event window)", ep["start"], None, "mass-event windows")
    add("Mains loss (logbook)", pw["log_loss"], None, "UPS and energy manager messages")
    add("Mains loss (measurements)", pw["meas_loss"], None, "feed voltage or power below the 1st percentile of the 7 days before")
    add("UPS on battery (logbook)", pw["ups_on"], None, "UPS operating state")
    add("UPS back on mains (logbook)", pw["ups_off"], None, "UPS operating state")
    add("Mains back (logbook)", pw["log_back"], None, "UPS and energy manager messages")
    add("Mains back (measurements)", pw["meas_back"], None, "feed voltage or power back above the 1st percentile")
    if pw["lowest"].get("voltage"):
        v, t, sid = pw["lowest"]["voltage"]
        add("Lowest voltage", t, round(v, 2), _signal_info()[sid]["display_name_en"])
    if pw["lowest"].get("frequency"):
        v, t, sid = pw["lowest"]["frequency"]
        add("Lowest frequency", t, round(v, 2), _signal_info()[sid]["display_name_en"])
    for w in ep["warnings"]:
        add(f"Warning start ({w['driver']})", w["start"], round(w["hours"], 2), "Topic A warning")
        add(f"Warning end ({w['driver']})", w["end"], round(w["hours"], 2), "Topic A warning")
    add("Recovery end", rec["end"], rec["limit"], "unavailable count back within baseline plus tolerance for 60 minutes")
    out.sort(key=lambda r: r["time_local"])
    return out


@register(id="event_sequence", question="In what order did things happen during the event, system by system?",
          when_to_use="Use for the sequence-of-events swimlanes.",
          how_to_read="One lane per system. Markers show outage starts and ends, commands or acknowledgements by operators (logbook classes Commando, a command, and Kwiteren, an acknowledgement), warnings, and power moments (mains loss, UPS on battery, mains back). Times are local.",
          outputs="Rows of kind outage start, outage end, command, warning start, warning end and power, with system, local time and detail.")
def event_sequence(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE, window: AfterWindow = "24h", systems: list[str] | None = None,
                   include_cascades: bool = True):
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("event_sequence", EMPTY, filters, [], scope="No episode")
    start, end = ep["start"] - PRE_S, ep["start"] + WINDOWS[window]
    rows = _selection(ep["episode_id"], tuple(sorted(systems)) if systems else None, include_cascades)
    data = []
    keys = {r["object_key"]: r for r in rows}
    for r in rows:
        data.append({"kind": "outage start", "system": r["system"], "system_code": r["system_code"], "time_local": _local(r["start"]),
                     "detail": r["component"] + (" (cascade)" if r["cascade"] else "")})
        if r["end"] and r["end"] <= end:
            data.append({"kind": "outage end", "system": r["system"], "system_code": r["system_code"], "time_local": _local(r["end"]),
                         "detail": f"{r['component']}, {r['recovery_type']} recovery (hypothesis)"})
    systems_seen = {r["system_code"]: r["system"] for r in rows}
    for key, times in _commands().items():
        owner = keys.get(key) or next((keys[k] for k in keys if k.startswith(key)), None)
        if owner is None:
            continue
        for t in times[bisect_left(times, start):bisect_right(times, end)]:
            data.append({"kind": "command", "system": owner["system"], "system_code": owner["system_code"], "time_local": _local(t),
                         "detail": "Command, acknowledgement or reset"})
    for w in ep["warnings"]:
        data.append({"kind": "warning start", "system": "Warnings", "system_code": "Warnings", "time_local": _local(w["start"]), "detail": f"Warning ({w['driver']}) starts"})
        data.append({"kind": "warning end", "system": "Warnings", "system_code": "Warnings", "time_local": _local(w["end"]), "detail": f"Warning ({w['driver']}) ends"})
    pw = power(ep["episode_id"], window)
    for name, t in (("Mains loss", pw["log_loss"] or pw["meas_loss"]), ("UPS on battery", pw["ups_on"]), ("Mains back", pw["log_back"] or pw["meas_back"])):
        if t:
            data.append({"kind": "power", "system": "Power supply", "system_code": "Power", "time_local": _local(t), "detail": name})
    data.sort(key=lambda r: (str(r["time_local"]), r["system"]))
    cas = [w for w in se.cascade_windows()["windows"] if start <= w["start"] < end and w["system_code"] in systems_seen]
    return _result("event_sequence", f"Sequence of events: {_plural(len(rows), 'outage')} in {_plural(len(systems_seen), 'system')}" if rows else EMPTY, filters, data,
                   n=len(rows), scope=_scope(filters, ep, f"From 3 hours before to {window} after the start"),
                   hint={"lanes": ["Power supply", "Warnings", *sorted(set(systems_seen.values()))],
                         "cascades": [{"start_local": _ts(w["start"]), "system": w["system"], "components": len(w["objects"]), "in_mass_event": w["in_mass_event"]} for w in cas]})


PANEL_UNITS = {"frequency": "Hz", "voltage": "V", "power": "kW"}


@register(id="event_power", question="What happened to the power supply during the event?",
          when_to_use="Use for the power supply chart, the key moments table and the mains loss and battery statistics.",
          how_to_read="Lines show minute averages of the main feed measurements (voltage, frequency, active power of the station supply and the 400 volt distribution). Mains loss from the measurements is the first minute in which a feed voltage or power falls below its 1st percentile of the 7 days before (the value that only 1% of the minutes were below); it is compared with the logbook messages of the UPSs (battery-backed power supplies) and the energy manager. The UPS battery runtime signal is a placeholder value about 95% of the time and is not used; the UPS battery charge signal reads 0 throughout the data, so battery behaviour cannot be measured and is reported from the logbook only.",
          outputs="Rows of kind 'series' (signal, local time, value, unit) and 'moment' (key moments with time and value); detection details in the headline and hint.")
def event_power(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE, window: AfterWindow = "24h", panels: str = "all"):
    """panels: "all" (default) or a comma-separated subset of frequency, voltage and power, for example "frequency,voltage"."""
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("event_power", EMPTY, filters, [], scope="No episode")
    pw = power(ep["episode_id"], window)
    rec = _recovery_end(ep["episode_id"])
    step = {"24h": 1, "72h": 5, "7d": 15}[window]
    data = []
    seen = Counter()
    for sid, t, v in pw["series"]:
        seen[sid] += 1
        if (seen[sid] - 1) % step:
            continue
        info = _signal_info()[sid]
        unit = unit_display(info["unit"], info["display_name_en"])
        if panels != "all" and unit not in {PANEL_UNITS.get(p.strip(), p.strip()) for p in panels.split(",")}:
            continue
        data.append({"kind": "series", "signal": info["display_name_en"], "unit": unit,
                     "time_local": _local(t), "value": v, "signal_id": sid})
    moments = _moments(ep, pw, rec)
    data += [{"kind": "moment", **m} for m in moments]
    diff = (pw["meas_loss"] - pw["log_loss"]) if pw["meas_loss"] and pw["log_loss"] else None
    diff_back = (pw["meas_back"] - pw["log_back"]) if pw["meas_back"] and pw["log_back"] else None
    battery = (pw["ups_off"] - pw["ups_on"]) if pw["ups_on"] and pw["ups_off"] else None
    headline = [dict(id="F-S3-log-loss", label="Mains loss, logbook", value=_ts(pw["log_loss"]) if pw["log_loss"] else None, unit="time"),
                dict(id="F-S3-meas-loss", label="Mains loss, measurements (minute)", value=_ts(pw["meas_loss"]) if pw["meas_loss"] else None, unit="time"),
                dict(id="F-S3-diff", label="Measurement minus logbook (mains loss)", value=diff, unit="seconds"),
                dict(id="F-S3-log-back", label="Mains back, logbook", value=_ts(pw["log_back"]) if pw["log_back"] else None, unit="time"),
                dict(id="F-S3-meas-back", label="Mains back, measurements (minute)", value=_ts(pw["meas_back"]) if pw["meas_back"] else None, unit="time"),
                dict(id="F-S3-diff-back", label="Measurement minus logbook (mains back)", value=diff_back, unit="seconds"),
                dict(id="F-S6-battery", label="UPS on battery (logbook)", value=battery, unit="seconds")]
    if pw["log_loss"] and pw["log_back"]:
        title = f"Power supply during the event: mains lost at {_local(pw['log_loss']):%H:%M} and back at {_local(pw['log_back']):%H:%M} ({fmt_duration(pw['log_back'] - pw['log_loss'])})"
    elif pw["meas_loss"]:
        title = f"Power supply during the event: feed measurements dropped at {_local(pw['meas_loss']):%H:%M}"
    else:
        title = "Power supply during the event: no mains loss detected"
    return _result("event_power", title, filters, data, n=len({sid for sid, _, _ in pw["series"]}),
                   scope=_scope(filters, ep, f"From 3 hours before to {window} after the start"),
                   headline=headline,
                   hint={"detections": pw["detections"], "p1": {str(k): v for k, v in pw["p1"].items()}, "battery_s": battery,
                         "feed_signals": [_signal_info()[s]["display_name_en"] for s in FEED_SIGNALS],
                         "excluded_signals": [_signal_info()[s]["display_name_en"] for s in UPS_CHARGE_SIGNALS + UPS_RUNTIME_SIGNALS],
                         "vocabulary": list(POWER_EVENT_STATES), "source_note": "Source: BETTL minute measurements (cleaned) and control-system logbook"},
                   caveats=["UPS battery charge reads 0 throughout the data and the battery runtime is a placeholder value about 95% of the time (Given): battery behaviour is not measurable; the time on battery comes from the logbook."],
                   tables=["fact_measurement", "dim_signal", "fact_episode"])


@register(id="event_headroom", question="How close did the safety rules come to raising warnings during the event?",
          when_to_use="Use for the safety margin chart of the event.",
          how_to_read="Headroom is how many more failures a multi-component safety rule tolerates before it raises a warning (thresholds from ProRail's rule workbook, never tuned). 0 or below means the rule condition is met. All outages count here, including those of the system-wide event itself, because the replay shows what really happened.",
          outputs="Step intervals per rule group: local start and end, failures and headroom; the lowest headroom per group in the headline.")
def event_headroom(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE, window: AfterWindow = "24h"):
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("event_headroom", EMPTY, filters, [], scope="No episode")
    from ..config.rule_groups import GROUPS
    start, end = ep["start"] - PRE_S, ep["start"] + WINDOWS[window]
    data, lowest = [], {}
    for group in b._active_groups("all"):
        items = b._headroom(group, "all", False, start, end, True)
        for left, right, failures, headroom, segment in items:
            data.append({"rule_group": group, "rule_group_label": GROUPS[group].label, "start_local": _local(left), "end_local": _local(right),
                         "failures": failures, "headroom": headroom})
        if items:
            lowest[group] = min(i[3] for i in items if i[1] > ep["start"]) if any(i[1] > ep["start"] for i in items) else min(i[3] for i in items)
    met = [g for g, v in lowest.items() if v <= 0]
    title = (f"Safety margin during the event: {len(met)} of {len(lowest)} rule groups at or below 0" if lowest else EMPTY)
    return _result("event_headroom", title, filters, data, n=len(lowest), scope=_scope(filters, ep, f"From 3 hours before to {window} after the start"),
                   headline=[dict(id=f"F-K5-{g}", label=f"Lowest headroom, {GROUPS[g].label}", value=v, unit="failures") for g, v in lowest.items()],
                   hint={"lowest": lowest, "labels": {g: GROUPS[g].label for g in lowest}}, tables=["fact_episode", "dim_rule", "dim_object"])


@register(id="event_recovery", question="How long did each system take to recover, and did recovery need people?",
          when_to_use="Use for the recovery chart, the recovery table per system and the recovery statistics.",
          how_to_read="Recovery duration is the outage duration of each component that went out in the episode. Recovery type is a hypothesis: manual when a command (logbook class Commando), acknowledgement (Kwiteren) or reset message on the component or its system object occurs less than 5 minutes before the outage ends, otherwise automatic (sensitivity 2 and 10 minutes, and a variant that also accepts messages up to 5 minutes after the end, because operators often acknowledge just after equipment returns). The recovery end of the whole episode is when the number of unavailable components is back within its normal level (baseline plus tolerance) for 60 minutes (sensitivity 30 and 120 minutes).",
          outputs="Rows of kind 'component' (component, system, duration, recovery type) and kind 'system' (F-T3: components, median and maximum recovery, manual share); sensitivities in the hint.")
def event_recovery(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE, systems: list[str] | None = None, include_cascades: bool = True):
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("event_recovery", EMPTY, filters, [], scope="No episode")
    rows = _selection(ep["episode_id"], tuple(sorted(systems)) if systems else None, include_cascades)
    data = [{"kind": "component", "component": r["component"], "system": r["system"], "system_code": r["system_code"],
             "duration_s": r["duration_s"], "recovery_type": r["recovery_type"], "ongoing": r["ongoing"], "object_key": r["object_key"]} for r in rows]
    by = defaultdict(list)
    for r in rows:
        by[(r["system_code"], r["system"])].append(r)
    systems_rows = []
    for (code, name), items in sorted(by.items(), key=lambda kv: -len(kv[1])):
        durations = [r["duration_s"] for r in items]
        recovered = [r for r in items if not r["ongoing"]]
        systems_rows.append({"kind": "system", "system": name, "system_code": code, "components": len({r["object_key"] for r in items}),
                             "outages": len(items), "median_recovery_s": median(durations), "max_recovery_s": max(durations),
                             "manual_share_pct": sum(r["recovery_type"] == "manual" for r in recovered) / len(recovered) * 100 if recovered else None,
                             "not_recovered": sum(r["ongoing"] for r in items)})
    data += systems_rows
    sens_type = []
    for margin in COMMAND_SENSITIVITY:
        variant = [r for r in outages(ep["episode_id"], margin) if r["in_episode"]]
        c = Counter(r["recovery_type"] for r in variant)
        sens_type.append({"minutes": margin // 60, "manual": c.get("manual", 0), "automatic": c.get("automatic", 0), "not_recovered": c.get("not recovered", 0)})
    sens_end = []
    for stable in STABLE_SENSITIVITY:
        rec = _recovery_end(ep["episode_id"], stable)
        sens_end.append({"stable_minutes": stable // 60, "recovery_end_local": _ts(rec["end"]) if rec["end"] else None,
                         "time_to_recovery_s": (rec["end"] - ep["start"]) if rec["end"] else None})
    around = Counter("manual" if not r["ongoing"] and _manual_around(r["object_key"], r["end"], COMMAND_S) else ("not recovered" if r["ongoing"] else "automatic")
                     for r in rows)
    fans = [r for r in rows if r["system_code"] == "JLA" and " fan " in r["component"] and r["component"].split()[-1].isdigit() and int(r["component"].split()[-1]) <= 8]
    fans_around = Counter("manual" if not r["ongoing"] and _manual_around(r["object_key"], r["end"], COMMAND_S) else "automatic" for r in fans)
    rec = _recovery_end(ep["episode_id"])
    counts = Counter(r["recovery_type"] for r in rows)
    slowest = max(systems_rows, key=lambda r: r["max_recovery_s"]) if systems_rows else None
    title = (f"How long each system took to recover: {slowest['system']} longest ({fmt_duration(slowest['max_recovery_s'])})" if slowest else EMPTY)
    return _result("event_recovery", title, filters, data, n=len(rows), scope=_scope(filters, ep, "Recovery type is a hypothesis"),
                   headline=[dict(id="F-S2-manual", label="Manual recoveries (hypothesis)", value=counts.get("manual", 0), unit="outages"),
                             dict(id="F-S2-automatic", label="Automatic recoveries (hypothesis)", value=counts.get("automatic", 0), unit="outages"),
                             dict(id="F-S2-not", label="Not recovered in the data", value=counts.get("not recovered", 0), unit="outages"),
                             dict(id="F-S1-end", label="Recovery end", value=_ts(rec["end"]) if rec["end"] else None, unit="time"),
                             dict(id="F-S1-baseline", label="Baseline (median unavailable components, 24 hours before)", value=rec["baseline"], unit="components"),
                             dict(id="F-S1-tolerance", label="Tolerance (larger of the minute-change and 7-day deviation rules)", value=rec["tolerance"], unit="components"),
                             dict(id="F-S1-minute-change", label="95th percentile of the minute-to-minute change (24 hours before)", value=rec["minute_change"], unit="components"),
                             dict(id="F-S1-week-deviation", label="95th percentile of the deviation from the median (7 days before)", value=rec["week_deviation"], unit="components")],
                   hint={"type_sensitivity": sens_type, "end_sensitivity": sens_end, "around_end": dict(around), "fans_1_8_around_end": dict(fans_around), "per_system_type": {r["system"]: dict(Counter(x["recovery_type"] for x in by[(r["system_code"], r["system"])])) for r in systems_rows}},
                   caveats=["Recovery type is a hypothesis: a nearby command does not prove that a person caused the recovery.",
                            f"n = {len(rows)} outages; per-system shares rest on few outages for small systems."])


@register(id="event_system_detail", question="What happened to one system during the event: its components and its measurements?",
          when_to_use="Use for the system drill-down.",
          how_to_read="Bars are the outages of the chosen system's components in the episode window; the lines below show related measurements (motor current, speed in Hz, pressure) of those components as minute averages. For 15 July the pre-cut event measurement window is used; other events use the foundation's window function.",
          outputs="Rows of kind 'outage' (component, start, end) and 'series' (signal, local time, value, unit).")
def event_system_detail(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE, system: str = DEFAULT_SYSTEM, window: AfterWindow = "24h"):
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("event_system_detail", EMPTY, filters, [], scope="No episode")
    start, end = ep["start"] - PRE_S, ep["start"] + WINDOWS[window]
    rows = [r for r in outages(ep["episode_id"]) if r["system_code"] == system and r["start"] < end]
    data = [{"kind": "outage", "component": r["component"], "start_local": _local(max(r["start"], start)),
             "end_local": _local(min(r["end"] or end, end)), "ongoing": r["ongoing"], "recovery_type": r["recovery_type"],
             "object_key": r["object_key"]} for r in rows]
    objects = sorted({r["object_key"] for r in rows})
    candidates = tuple(sid for sid, info in _signal_info().items() if info["object_key"] in objects and info["quantity"] in DRILL_QUANTITIES
                       and not str(info["display_name_en"]).endswith("backup copy"))
    raw = _signal_series(candidates, start, end) if candidates else []
    spread = defaultdict(list)
    for sid, t, v in raw:
        if v is not None:
            spread[sid].append(v)
    # Signals that vary in the window, most variable first (flat signals of idle equipment carry no information).
    signals = [sid for sid, vals in sorted(spread.items(), key=lambda kv: -float(np.std(kv[1]))) if float(np.std(vals)) > 0][:MAX_DRILL_SIGNALS]
    for sid, t, v in (r for r in raw if r[0] in signals):
        info = _signal_info()[sid]
        data.append({"kind": "series", "signal": info["display_name_en"].replace("(count)", "(Hz)"), "unit": unit_display(info["unit"], info["display_name_en"]),
                     "time_local": _local(t), "value": v, "signal_id": sid})
    name = next((r["system"] for r in _segments() if r["system_code"] == system), system)
    lost = sorted({r["component"] for r in rows if r["in_episode"]})
    return _result("event_system_detail", f"{name} during the event: {_plural(len(lost), 'component')} out" if rows else f"{name}: no outages in this event",
                   filters, data, n=len(rows), scope=_scope(filters, ep, name),
                   hint={"system": system, "system_name": name, "components_out": lost, "signals": [_signal_info()[s]["display_name_en"] for s in signals],
                         "empty_message": f"{name} had no outages in this event."})


@register(id="event_still_out", question="Which components were still unavailable some hours after the event, and which stayed broken for long?",
          when_to_use="Use for the recovery tracker: components still out after the chosen time and the lingering outages.",
          how_to_read="Components whose outage started in the episode and that were still unavailable the chosen number of hours after the recovery end. A lingering outage was still unavailable 24 hours after the recovery end.",
          outputs="Rows of kind 'still_out' (component, system, start, end or ongoing, days) and 'lingering' (F-T6).")
def event_still_out(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE, still_out_after: StillOut = 24, systems: list[str] | None = None):
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("event_still_out", EMPTY, filters, [], scope="No episode")
    rec = _recovery_end(ep["episode_id"])
    moment = (rec["end"] or ep["end"]) + still_out_after * HOUR
    rows = [r for r in outages(ep["episode_id"]) if r["in_episode"] and (not systems or r["system_code"] in systems)]
    data = []
    for kind, test in (("still_out", lambda r: r["ongoing"] or r["end"] > moment), ("lingering", lambda r: r["lingering"])):
        best = {}
        for r in rows:
            if test(r) and (r["object_key"] not in best or r["duration_s"] > best[r["object_key"]]["duration_s"]):
                best[r["object_key"]] = r
        for r in sorted(best.values(), key=lambda x: -x["duration_s"]):
            data.append({"kind": kind, "component": r["component"], "system": r["system"], "system_code": r["system_code"],
                         "start_local": _local(r["start"]), "end_text": "ongoing" if r["ongoing"] else _local(r["end"]).strftime("%Y-%m-%d %H:%M"),
                         "days": r["duration_s"] / DAY, "object_key": r["object_key"]})
    still = [r for r in data if r["kind"] == "still_out"]
    return _result("event_still_out", f"Still unavailable {_plural(still_out_after, 'hour')} after the event: {_plural(len(still), 'component')}" if still else
                   f"Nothing was still unavailable {_plural(still_out_after, 'hour')} after the event", filters, data, n=len(still),
                   scope=_scope(filters, ep, f"{still_out_after} hours after the recovery end"),
                   hint={"hours": still_out_after, "moment": _ts(moment), "empty_message": f"Nothing was still unavailable {still_out_after} hours after the event."},
                   headline=[dict(id="F-K6-still", label=f"Still out {still_out_after} hours after", value=len(still), unit="components"),
                             dict(id="F-K6-lingering", label="Lingering outages", value=sum(1 for r in data if r["kind"] == "lingering"), unit="components")])


@register(id="event_component_outages", question="Which components went out during the event, how did they recover, and did they lose power?",
          when_to_use="Use for the component outage table and the power class counts.",
          how_to_read="One row per outage that started in the episode. Recovery type (hypothesis): manual when a command, acknowledgement or reset message occurs less than 5 minutes before the outage ends, otherwise automatic. Power class (hypothesis): lost power when the component became unavailable within 2 minutes after the detected mains loss, otherwise stayed up. Lingering: still unavailable 24 hours after the recovery end.",
          outputs="F-T2 rows sorted by duration: component, system, start, end or ongoing, duration, recovery type, power class, lingering; power class counts per system in the hint.")
def event_component_outages(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE, systems: list[str] | None = None, include_cascades: bool = True):
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("event_component_outages", EMPTY, filters, [], scope="No episode")
    rows = _selection(ep["episode_id"], tuple(sorted(systems)) if systems else None, include_cascades)
    data = [{"component": r["component"], "system": r["system"], "start_local": _local(r["start"]),
             "end_text": "ongoing" if r["ongoing"] else _local(r["end"]).strftime("%Y-%m-%d %H:%M"), "duration_s": r["duration_s"],
             "recovery_type": r["recovery_type"], "power_class": r["power_class"], "lingering_flag": r["lingering"], "cascade": r["cascade"],
             "system_code": r["system_code"], "object_key": r["object_key"]} for r in rows]
    data.sort(key=lambda r: (-r["duration_s"], r["object_key"]))
    power_counts = defaultdict(Counter)
    for r in rows:
        power_counts[r["system"]][r["power_class"]] += 1
    lost = sum(1 for r in rows if r["power_class"] == "lost power")
    return _result("event_component_outages", f"{_plural(len(data), 'outage')} on {_plural(len({r['object_key'] for r in rows}), 'component')}; {lost} lost power (hypothesis)" if data else EMPTY,
                   filters, data, n=len(data), scope=_scope(filters, ep, "Recovery type and power class are hypotheses"),
                   headline=[dict(id="F-S5-lost", label="Outages that lost power (hypothesis)", value=lost, unit="outages"),
                             dict(id="F-S5-stayed", label="Outages that stayed up (hypothesis)", value=sum(1 for r in rows if r["power_class"] == "stayed up"), unit="outages")],
                   hint={"power_counts": {k: dict(v) for k, v in power_counts.items()}},
                   caveats=["Power class and recovery type are hypotheses inferred from timing, not logged facts."])


@register(id="resilience_checklist", question="What should be checked after the next system-wide event?",
          when_to_use="Use for the resilience checklist of the recovery tracker.",
          how_to_read="Three lists from this episode: loads that lost power when the mains failed (no backup power, hypothesis), components that needed manual recovery (hypothesis) and lingering outages. Each item carries a suggested check, labelled hypothesis, for the next event.",
          outputs="F-T5 rows: category, component or system, items and the suggested check.")
def resilience_checklist(filters: Filters, episode: EpisodeArg = DEFAULT_EPISODE):
    ep = _episode_or_empty(filters, episode)
    if ep is None:
        return _result("resilience_checklist", EMPTY, filters, [], scope="No episode")
    rows = [r for r in outages(ep["episode_id"]) if r["in_episode"]]
    data = []
    lost = defaultdict(set)
    manual = defaultdict(set)
    for r in rows:
        if r["power_class"] == "lost power":
            lost[r["system"]].add(r["component"])
        if r["recovery_type"] == "manual":
            manual[r["system"]].add(r["component"])
    for system, comps in sorted(lost.items(), key=lambda kv: -len(kv[1])):
        data.append({"category": "Lost power (no backup, hypothesis)", "system": system, "items": len(comps),
                     "detail": ", ".join(sorted(comps)[:6]) + (" and more" if len(comps) > 6 else ""),
                     "check": "Check whether these loads need backup power or an automatic restart after the mains return (hypothesis)."})
    for system, comps in sorted(manual.items(), key=lambda kv: -len(kv[1])):
        data.append({"category": "Needed manual recovery (hypothesis)", "system": system, "items": len(comps),
                     "detail": ", ".join(sorted(comps)[:6]) + (" and more" if len(comps) > 6 else ""),
                     "check": "Check whether these components can restart automatically, or plan a manual reset round after an event (hypothesis)."})
    lingering = {}
    for r in rows:
        if r["lingering"]:
            lingering[r["component"]] = r
    for comp, r in sorted(lingering.items(), key=lambda kv: -kv[1]["duration_s"]):
        data.append({"category": "Lingering outage", "system": r["system"], "items": 1,
                     "detail": f"{comp}: unavailable {fmt_duration(r['duration_s'])}" + (" (ongoing)" if r["ongoing"] else ""),
                     "check": "Inspect after every event; confirm the component is back before closing the event (hypothesis)."})
    return _result("resilience_checklist", f"Resilience checklist: {len(data)} items for the next event" if data else "No checklist items for this episode",
                   filters, data, n=len(data), scope=_scope(filters, ep, "Suggested checks are hypotheses"),
                   caveats=["Suggested checks are hypotheses for discussion with ProRail, not findings."])


WARM_CALLS = [("event_episodes", {}), ("event_kpis", {}), ("event_unavailable_curve", {}), ("event_sequence", {}), ("event_power", {}),
              ("event_headroom", {}), ("event_recovery", {}), ("event_system_detail", {}), ("event_still_out", {}),
              ("event_component_outages", {}), ("resilience_checklist", {})]
