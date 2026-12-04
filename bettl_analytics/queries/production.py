"""Production functions for the production dashboard (round 9): Watch now and Component.

Every number comes from existing registered functions or their shared internals; nothing here is Streamlit-specific.
Watch now shows the state as of a date. Component brings everything about one component together.
Rule thresholds are never tuned; analysis defaults are the EDA defaults.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from ..filters import Filters
from ..registry import register, run_analysis
from ..result import AnalysisResult, Column, Metric, json_safe
from . import shared_events as se
from . import topic_a as a
from . import topic_b as b
from . import topic_c as c
from . import topic_d as d
from . import topic_e as e
from . import topic_f as f
from . import topic_h as h

LOCAL = ZoneInfo("Europe/Amsterdam")
DEFAULT_AS_OF = date(2026, 10, 27)
LONG_OUTAGE_DAYS = 7          # Given in the prompt: components out more than 7 days
FAILED_START_WINDOW_DAYS = 31  # proposal: a failed fan start stays an open item for one fan test interval (31 days)
DEFAULT_COMPONENT = "*T.10=JLA100JL14"  # Tube 1 fan 14
SOURCE = "Source: BETTL control-system logbook and measurement values (cleaned)"
CATEGORIES = ("Long outage", "Overdue standby asset", "Failed fan starts", "Lingering after an event")


def _result(id, title, filters, data, *, scope, headline=None, hint=None, n=None, caveats=None, empty="Nothing to show for this selection."):
    records = json_safe(data or [])
    names = list(dict.fromkeys(k for r in records for k in r))
    return AnalysisResult(id=id, title=title, data=records,
                          columns=[Column(name=k, label_en=k.replace("_", " ").capitalize()) for k in names],
                          headline=[Metric(**m) for m in (headline or [])], n=len(records) if n is None else n, caveats=caveats or [],
                          provenance={"tables": ["registered functions"]},
                          chart_hint={"scope_caption": scope, "empty_message": empty, "source_note": SOURCE, **json_safe(hint or {})})


def _end_of_day(day):
    return datetime.combine(day + timedelta(days=1), datetime.min.time(), LOCAL).timestamp()


def _as_of_filters(filters, as_of):
    """The global filters with the period ending on the as-of date (state on that date)."""
    end = min(max(as_of, filters.date_from), date(2026, 10, 27))
    return filters.model_copy(update={"date_to": end, "date_from": min(filters.date_from, end)})


# ---------------------------------------------------------------- Watch now

def _headroom_now(filters, as_of):
    """Headroom of each rule group at the end of the as-of day (worst segment), from headroom_series."""
    series = run_analysis("headroom_series", _as_of_filters(filters, as_of))
    moment = _end_of_day(as_of) - 1
    out = {}
    for g in series.chart_hint.get("groups", []):
        rows = [r for r in series.data if r["rule_group"] == g["rule_group"]]
        current = None
        for r in rows:
            start = datetime.fromisoformat(r["start_local"]).timestamp()
            end = datetime.fromisoformat(r["end_local"]).timestamp() if r.get("end_local") else float("inf")
            if start <= moment < end:
                current = r["headroom"] if current is None else min(current, r["headroom"])
        out[g["rule_group"]] = {"label": g["label"], "headroom": current, "threshold": g["threshold"]}
    return out


def _long_outages(filters, as_of):
    """Outages open at the start of the as-of day and open for more than 7 days (Silent outages watchlist rows)."""
    w = run_analysis("watchlist", filters, as_of=as_of)
    return [r for r in w.data if (r.get("days_open") or 0) > LONG_OUTAGE_DAYS]


def _items(filters, as_of):
    objects = c._objects()
    items = []
    for r in _long_outages(filters, as_of):
        items.append({"category": "Long outage", "component": r["component"], "object_key": r["object_key"], "days": r["days_open"],
                      "detail": f"open since {r['start_local'][:10]}" + (" (silent)" if r.get("outage_type") == "silent" else ""),
                      "page": "Component", "param": r["object_key"]})
    ex = run_analysis("exercise_status", filters, asset_group="all", as_of=as_of)
    for r in ex.data:
        if r["status"] == "overdue":
            items.append({"category": "Overdue standby asset", "component": r["asset"], "object_key": r.get("asset_key"),
                          "days": float(r["days_since"] - r["policy_days"]),
                          "detail": f"last counted run {r['days_since']} days ago, interval {r['policy_days']} days",
                          "page": "Component", "param": r.get("asset_key")})
    starts = run_analysis("start_reliability", filters)
    names = {objects[k]["component"]: k for k in objects}
    moment = _end_of_day(as_of)
    last_fail = {}
    count = Counter()
    for fail in starts.chart_hint.get("failures", []):
        t = datetime.fromisoformat(fail["ts_local"]).timestamp()
        if moment - FAILED_START_WINDOW_DAYS * 86400 <= t < moment:
            count[fail["target"]] += 1
            last_fail[fail["target"]] = max(last_fail.get(fail["target"], 0), t)
    for fan, t in last_fail.items():
        key = names.get(fan)
        items.append({"category": "Failed fan starts", "component": fan, "object_key": key, "days": (moment - t) / 86400,
                      "detail": f"{count[fan]} failed start{'s' if count[fan] != 1 else ''} in the last {FAILED_START_WINDOW_DAYS} days",
                      "page": "Component", "param": key})
    for ep in f.episodes():
        if not ep["operational"] or ep["start"] >= moment:
            continue
        still = run_analysis("event_still_out", filters, episode=ep["episode_id"])
        for r in still.data:
            if r["kind"] != "lingering":
                continue
            start = datetime.fromisoformat(r["start_local"]).timestamp()
            end = start + r["days"] * 86400
            if start < moment < end:
                items.append({"category": "Lingering after an event", "component": r["component"], "object_key": r["object_key"],
                              "days": (moment - start) / 86400, "detail": f"out since the event of {ep['episode_id'][:10]}",
                              "page": "Component", "param": r["object_key"]})
    return items


@register(id="watch_now_kpis", question="What needs attention on a given date?",
          when_to_use="Use for the four headline numbers of the Watch now page: the lowest safety margin, components out for more than a week, overdue standby assets and unreliable train detectors.",
          how_to_read=("Safety margin (headroom) is how many more failures a safety rule can take before it raises a warning; 0 means the rule is met. "
                       "The lowest margin is the smallest headroom of any rule group at the end of the chosen day. Components out more than 7 days are "
                       "outages still open at the start of the day. Overdue standby assets have not run within their exercise interval. Unreliable "
                       "detectors are train detectors whose detection rate is well below their track's normal range."),
          outputs="Headline metrics P1-K1 to P1-K4 with the rule group of the lowest margin and the detectors with fault reporting switched off.")
def watch_now_kpis(filters: Filters, as_of: date = DEFAULT_AS_OF):
    hr = _headroom_now(filters, as_of)
    known = {g: v for g, v in hr.items() if v["headroom"] is not None}
    low_group = min(known, key=lambda g: (known[g]["headroom"], g)) if known else None
    longs = _long_outages(filters, as_of)
    ex = run_analysis("exercise_status", filters, asset_group="all", as_of=as_of)
    det = run_analysis("detector_catalogue", filters)
    unreliable = [r for r in det.data if r["status"] == "Unreliable"]
    off = [r for r in unreliable if r["fault_reporting_off"]]
    data = [{"rule_group": g, "label": v["label"], "headroom": v["headroom"]} for g, v in hr.items()]
    headline = [dict(id="P1-K1", label=f"Lowest safety margin: {known[low_group]['label']}" if low_group else "Lowest safety margin",
                     value=known[low_group]["headroom"] if low_group else None, unit="failures"),
                dict(id="P1-K2", label="Components out more than 7 days", value=len(longs), unit="components"),
                dict(id="P1-K3", label="Standby assets overdue", value=ex.metric("D-S6-overdue"), unit="assets"),
                dict(id="P1-K4", label="Unreliable detectors", value=len(unreliable), unit="detectors"),
                dict(id="P1-K4-off", label="Of which with fault reporting switched off", value=len(off), unit="detectors")]
    return _result("watch_now_kpis", f"State on {as_of.day} {as_of:%B %Y}", filters, data,
                   scope=f"As of {as_of.isoformat()}", headline=headline,
                   hint={"as_of": as_of.isoformat(), "lowest_group": low_group, "lowest_label": known[low_group]["label"] if low_group else None,
                         "long_outages": [r["component"] for r in longs], "unreliable_off": [r["detector"] for r in off]})


@register(id="watch_now_items", question="Which open items need attention on a given date, and for how long have they been open?",
          when_to_use="Use for the Watch now open-items chart (long outages, overdue standby assets, failed fan starts, components still out after a system-wide event) and the attention list (rule groups near their threshold and unreliable detectors).",
          how_to_read=("Each open item is one component. Days are how long a long outage has been open, how far a standby asset is past its exercise "
                       "interval, how long ago the last failed fan start was (failed starts count for 31 days, a proposal), or how long a component has "
                       "been out after a system-wide event. The attention list holds the safety rules that are one failure or less from a warning on that "
                       "day and the train detectors that miss trains much more often than the others on their track."),
          outputs="Rows of kind 'item' (category, component, days, detail, link) and kind 'attention' (rule group or detector, status, link).")
def watch_now_items(filters: Filters, as_of: date = DEFAULT_AS_OF):
    items = sorted(_items(filters, as_of), key=lambda r: (-r["days"], r["component"]))
    hr = _headroom_now(filters, as_of)
    attention = []
    for g, v in hr.items():
        if v["headroom"] is not None and v["headroom"] <= 1:
            attention.append({"kind": "attention", "type": "Safety rule near its threshold", "name": v["label"],
                              "status": f"margin {v['headroom']} (fires at {v['threshold']})", "fault_reporting_off": None,
                              "page": "Safety_margin", "param": g})
    det = run_analysis("detector_catalogue", filters)
    for r in sorted((r for r in det.data if r["status"] == "Unreliable"), key=lambda r: r["rate_pct"]):
        attention.append({"kind": "attention", "type": "Unreliable train detector", "name": r["detector"],
                          "status": f"detects {r['rate_pct']:.1f}% of passing trains", "fault_reporting_off": r["fault_reporting_off"],
                          "page": "Component", "param": r["object_key"] if "object_key" in r else _detector_key(r["tag_code"])})
    data = [{"kind": "item", **r} for r in items] + attention
    by_cat = Counter(r["category"] for r in items)
    top = items[0] if items else None
    title = (f"{len(items)} open items on {as_of.day} {as_of:%B}: {top['component']} has been open longest ({top['days']:.0f} days)"
             if top else f"No open items on {as_of.day} {as_of:%B}")
    return _result("watch_now_items", title, filters, data, scope=f"As of {as_of.isoformat()}", n=len(items),
                   headline=[dict(id=f"P1-C1-{cat.lower().replace(' ', '-')}", label=cat, value=by_cat.get(cat, 0), unit="items") for cat in CATEGORIES]
                   + [dict(id="P1-T1-rows", label="Attention list rows", value=len(attention), unit="rows")],
                   hint={"as_of": as_of.isoformat(), "categories": list(CATEGORIES), "failed_start_window_days": FAILED_START_WINDOW_DAYS},
                   caveats=["Failed fan starts stay on the list for 31 days after the last failed start (proposal)."])


@lru_cache(maxsize=1)
def _detector_keys():
    det = h.base()["det"]
    return dict(zip(det["tag_code"], det["object_key"]))


def _detector_key(tag_code):
    return _detector_keys().get(tag_code)


# ---------------------------------------------------------------- Component

@lru_cache(maxsize=1)
def component_options():
    """object_key -> 'component (system)' for every component with primary logbook activity, sorted by name."""
    from ..db import query
    active = {r["object_key"] for r in query("SELECT object_key FROM dim_object WHERE logbook_rows_primary > 0")}
    objects = c._objects()
    rows = {k: f"{v['component']} ({v['system']})" for k, v in objects.items() if k in active}
    return dict(sorted(rows.items(), key=lambda item: item[1].lower()))


def _kind(key):
    obj = c._objects().get(key, {})
    name = str(obj.get("component", "")).lower()
    if obj.get("object_class") == "train_detector" and key in set(_detector_keys().values()):
        return "detector"
    if key in _fan_keys() or " fan " in f" {name} ":
        return "fan"
    if "pump" in name and any(r["asset"] == key for r in _asset_runs()):
        return "pump"
    return "component"


@lru_cache(maxsize=1)
def _exercise_runs():
    """Runs of the rarely-running assets with the 'counted' flag (Standby assets: a run counts when it is long enough)."""
    rows = run_analysis("exercise_history", Filters(date_from=date(2026, 6, 1), include_commissioning=True), asset_group="all").data
    out = defaultdict(list)
    for r in rows:
        if r["kind"] == "run":
            out[r["asset_key"]].append(r)
    return dict(out)


@lru_cache(maxsize=1)
def _asset_runs():
    return d.runs()


@lru_cache(maxsize=1)
def _fan_keys():
    return {r["fan"] for r in e.runs_all()}


def _runs_of(key):
    """Runs of a pump, fan or other rarely-running asset: (start, end, run type)."""
    out = [(r["start"], r["end"], r["run_type"]) for r in _asset_runs() if r["asset"] == key]
    if not out:
        out = [(r["start"], r["end"], r.get("run_type_raw") or "run") for r in e.runs_all() if r["fan"] == key]
    return sorted(out)


def _warnings_driven(filters, key):
    return [r for r in a._warnings(filters) if r.get("driver_object_key") == key]


def _local(ts):
    return datetime.fromtimestamp(float(ts), tz=LOCAL).isoformat(timespec="seconds")


def _component_name(key):
    obj = c._objects().get(key)
    return obj["component"] if obj else key


@register(id="component_profile", question="What are the key numbers of one component?",
          when_to_use="Use for the four headline numbers of the Component page; the numbers depend on the type of component (train detector, pump, fan or other).",
          how_to_read=("Failures are logged faults that count as failures (strict definition). Unavailable days add up the time the component was "
                       "reported not available inside the selected dates. Warnings it drove are warnings in which this component was the first logged "
                       "cause. For pumps and fans the last run is shown; for train detectors the detection rate (share of passing trains it saw)."),
          outputs="Headline metrics P9-K1 to P9-K4 for the chosen component and its type in the hint.")
def component_profile(filters: Filters, component: str = DEFAULT_COMPONENT):
    name = _component_name(component)
    kind = _kind(component)
    hist = run_analysis("component_history", filters, component=component)
    failures = sum(1 for r in hist.data if r["kind"] == "failure")
    cat = [r for r in run_analysis("outage_catalogue", filters).data if r.get("object_key") == component]
    unavailable_days = sum(r["clipped_duration_s"] for r in cat) / 86400
    warnings = _warnings_driven(filters, component)
    headline = [dict(id="P9-K1", label="Failures", value=failures, unit="failures"),
                dict(id="P9-K2", label="Unavailable days", value=unavailable_days, unit="days"),
                dict(id="P9-K3", label="Warnings it drove", value=len(warnings), unit="warnings")]
    if kind == "detector":
        row = next((r for r in run_analysis("detector_catalogue", filters).data if _detector_key(r["tag_code"]) == component), None)
        headline.append(dict(id="P9-K4", label="Detection rate", value=row["rate_pct"] if row else None, unit="percent"))
    elif component in _exercise_runs():
        counted = [r for r in _exercise_runs()[component] if r["counted"] and r["start_local"][:10] <= filters.date_to.isoformat()]
        last = max((r["start_local"] for r in counted), default=None)
        headline.append(dict(id="P9-K4", label="Last counted run", value=last[:16].replace("T", " ") if last else "no counted run", unit=None))
    elif kind == "pump":
        runs = _runs_of(component)
        last = max((s for s, _, _ in runs if s <= _end_of_day(filters.date_to)), default=None)
        headline.append(dict(id="P9-K4", label="Last run", value=_local(last)[:16].replace("T", " ") if last else "no run logged", unit=None))
    else:
        relapses = sum(1 for r in hist.data if r["kind"] == "relapse")
        headline.append(dict(id="P9-K4", label="Repeats after repair", value=relapses, unit="relapses"))
    return _result("component_profile", name, filters, [{"component": name, "object_key": component, "kind": kind}],
                   scope=name, headline=headline, hint={"component": component, "component_name": name, "kind": kind})


@register(id="component_timeline", question="What happened to one component over time?",
          when_to_use="Use for the multi-lane timeline on the Component page: failures, outages, repeats after repair, warnings it drove, runs and system-wide events.",
          how_to_read=("Each lane is one kind of event on the same time axis. Outage segments are the logged unavailable periods; an outage chain "
                       "joins segments that follow each other closely into one outage. A relapse is an outage that came back soon after the component "
                       "returned. Runs are the times a pump or fan ran. System-wide events are moments when many components went down at once, for "
                       "example a power loss."),
          outputs="One row per event: lane, start and end (local time), label.")
def component_timeline(filters: Filters, component: str = DEFAULT_COMPONENT):
    name = _component_name(component)
    lanes = {"failure": "Failures", "segment": "Outage segments", "chain": "Outage chains", "relapse": "Relapses", "flapping": "Flapping",
             "mass_event": "System-wide events"}
    hist = run_analysis("component_history", filters, component=component)
    # Warnings come from the driver lane below (no duplicate lane); failure labels are logbook text, so a plain label is shown instead.
    data = [{"lane": lanes.get(r["kind"], r["kind"].capitalize()), "start_local": r["start_local"], "end_local": r["end_local"],
             "label": "failure" if r["kind"] == "failure" else str(r["label"]).replace("1 segments", "1 segment")}
            for r in hist.data if r["kind"] != "warning"]
    for w in _warnings_driven(filters, component):
        data.append({"lane": "Warnings it drove", "start_local": _local(w["start_utc"].timestamp() if hasattr(w["start_utc"], "timestamp") else w["start_utc"]),
                     "end_local": _local(w["end_utc"].timestamp() if hasattr(w["end_utc"], "timestamp") else w["end_utc"]),
                     "label": f"warning, {w['duration_h']:.1f} h"})
    start, end = _end_of_day(filters.date_from) - 86400, _end_of_day(filters.date_to)
    runs = [(s, e_, t) for s, e_, t in _runs_of(component) if s < end and (e_ or s) >= start]
    exercise = {r["start_local"][:19]: r for r in _exercise_runs().get(component, [])}
    if len(runs) > 400:
        per_day = Counter(_local(s)[:10] for s, _, _ in runs)
        for day, n in sorted(per_day.items()):
            data.append({"lane": "Runs", "start_local": f"{day}T00:00:00", "end_local": f"{day}T23:59:59", "label": f"{n} runs"})
    else:
        for s, e_, t in runs:
            known = exercise.get(_local(s)[:19])
            label = str(t).replace("_", " ") + ("" if known is None or known["counted"] else ", not counted (too short)")
            data.append({"lane": "Runs", "start_local": _local(s), "end_local": _local(e_ if e_ else s + 60), "label": label})
    order = ["Failures", "Outage segments", "Outage chains", "Relapses", "Flapping", "Warnings it drove", "Runs", "System-wide events"]
    data.sort(key=lambda r: (order.index(r["lane"]) if r["lane"] in order else 99, r["start_local"] or ""))
    counts = Counter(r["lane"] for r in data)
    if runs:
        counts["Runs"] = len(runs)  # runs may be drawn per day; the title counts the runs themselves
    words = {"Failures": ("failure", "failures"), "Outage chains": ("outage", "outages"), "Relapses": ("relapse", "relapses"),
             "Warnings it drove": ("warning driven", "warnings driven"), "Runs": ("run", "runs")}
    parts = [f"{counts[lane]:,} {words[lane][0] if counts[lane] == 1 else words[lane][1]}" for lane in words if counts.get(lane)]
    title = f"{name}: " + (", ".join(parts) if parts else "no failures or outages") if data else f"{name}: nothing logged"
    return _result("component_timeline", title, filters, data, scope=name, n=len(data),
                   hint={"component": component, "component_name": name, "lanes": [lane for lane in order if lane in counts],
                         "kind": _kind(component)},
                   empty=f"Nothing logged for {name} in this period.")


# ---------------------------------------------------------------- page KPI aggregators (numbers come from the registered functions named)

@register(id="safety_margin_kpis", question="How close did safety rules come to firing, and what was silently out?",
          when_to_use="Use for the four headline numbers of the Safety margin page.",
          how_to_read=("The longest silent outage is the longest period a component was reported not available without any warning naming it, "
                       "counted over its full length and marked ongoing when it had not ended. A near-miss day is a day on which a safety rule "
                       "was one failure or less from raising a warning. Components out on a typical day is the median over the days of the average "
                       "number of components unavailable that day. A rule group reached its threshold when its headroom (failures left before the "
                       "rule fires) fell to 0 or below at least once."),
          outputs="Headline metrics P3-K1 to P3-K4, each taken from outage_kpis, outage_backlog or rule_summary.")
def safety_margin_kpis(filters: Filters):
    import statistics
    kpis = run_analysis("outage_kpis", filters)
    backlog = run_analysis("outage_backlog", filters)
    daily = defaultdict(float)
    for r in backlog.data:
        daily[r["date"]] += r["avg_unavailable"]
    summary = run_analysis("rule_summary", filters)
    testable = [r for r in summary.data if r["lowest_headroom"] is not None]
    reached = [r for r in testable if r["lowest_headroom"] <= 0]
    headline = [dict(id="P3-K1", label="Longest silent outage", value=kpis.metric("B-K4-full"), unit="seconds"),
                dict(id="P3-K2", label="Near-miss days", value=kpis.metric("B-K5"), unit="days"),
                dict(id="P3-K3", label="Out on a typical day", value=statistics.median(daily.values()) if daily else None, unit="components"),
                dict(id="P3-K4", label="Rules that reached threshold", value=len(reached), unit="rule groups"),
                dict(id="P3-K4-of", label="Rule groups that can be tested", value=len(testable), unit="rule groups")]
    return _result("safety_margin_kpis", f"{len(reached)} of {len(testable)} safety rules reached their threshold", filters,
                   [{"rule_group": r["rule_group"], "lowest_headroom": r["lowest_headroom"]} for r in testable], scope="Selected dates",
                   headline=headline,
                   hint={"longest_component": kpis.chart_hint.get("longest_silent_full_component"),
                         "longest_ongoing": kpis.chart_hint.get("longest_silent_full_ongoing"),
                         "reached": [r["rule_group_label"] for r in reached]})


@register(id="standby_kpis", question="Are rarely-running assets still exercised and healthy?",
          when_to_use="Use for the four headline numbers of the Standby assets page.",
          how_to_read=("Standby drainage pumps take over when the duty pump (pump 3) fails; the longest idle time is the most days any of them went "
                       "without a counted run. Fire pumps idle is the days since the last counted run of the fire pumps. The fan test result comes "
                       "from the automatic test of 1 October. Pump 3 share is the share of all pump starts made by pump 3 in the cellar where it "
                       "is lowest; close to 100% means the standby pumps hardly run."),
          outputs="Headline metrics P4-K1 to P4-K4, each taken from pump_kpis, exercise_status or test_current_profile.")
def standby_kpis(filters: Filters, as_of: date = DEFAULT_AS_OF):
    pumps = run_analysis("pump_kpis", filters, as_of=as_of)
    fire = run_analysis("exercise_status", filters, asset_group="fire", as_of=as_of)
    tests = run_analysis("test_current_profile", filters)
    idle = [v for v in (pumps.metric("D-K4-north"), pumps.metric("D-K4-south")) if v is not None]
    share = [v for v in (pumps.metric("D-K3-north"), pumps.metric("D-K3-south")) if v is not None]
    fire_days = [r["days_since"] for r in fire.data if r.get("days_since") is not None]
    headline = [dict(id="P4-K1", label="Standby pumps idle", value=max(idle) if idle else None, unit="days"),
                dict(id="P4-K2", label="Fire pumps idle", value=max(fire_days) if fire_days else None, unit="days"),
                dict(id="P4-K3", label="Fans failed 1 Oct test", value=tests.metric("E-T4-failed"), unit="fans"),
                dict(id="P4-K3-of", label="Fans tested on 1 October", value=tests.metric("E-T4-tests"), unit="fans"),
                dict(id="P4-K4", label="Pump 3 share of starts", value=min(share) if share else None, unit="percent")]
    return _result("standby_kpis", "Standby assets", filters, [], scope=f"As of {as_of.isoformat()}", headline=headline, n=1,
                   hint={"as_of": as_of.isoformat()})


@lru_cache(maxsize=256)
def component_signal(component):
    """The first measurement signal of a component (primary copy), or None; used for the Component page's measurement lane."""
    from ..db import query
    rows = query("SELECT signal_id FROM dim_signal WHERE object_key = ? AND NOT is_backup ORDER BY signal_id LIMIT 1", [component])
    return int(rows[0]["signal_id"]) if rows else None
