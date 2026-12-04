"""P6 Event replay: what happened during a system-wide event and what should be checked next time?"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from bettl_analytics import run_analysis
from bettl_analytics.charts.topic_f import power_chart, recovery_chart, unavailable_curve_chart
from bettl_analytics.queries import topic_f as f
from prod_app.components.layout import Page
from prod_app.views._common import kpi

DEFAULT_EPISODE = "2026-07-15-2001"
LOCAL = ZoneInfo("Europe/Amsterdam")


def _episodes():
    out = {}
    for ep in f.episodes():
        if ep["operational"]:
            start = datetime.fromtimestamp(ep["start"], tz=LOCAL)
            kind = ep["label"].replace(" (hypothesis)", "")
            out[ep["episode_id"]] = f"{start.day} {start:%B %Y}, {start:%H:%M} ({kind})"
    return out


def render():
    p = Page("P6")
    options = _episodes()
    episode = p.control(st.selectbox, "Event", "episode", "episode", DEFAULT_EPISODE, options=list(options), labels=options)
    params = {"episode": episode}
    k = run_analysis("event_kpis", p.filters, episode=episode)
    p.kpis([kpi("P6-K1", "Components affected", k, "event_kpis", "F-K1", params),
            kpi("P6-K2", "Time to recovery", k, "event_kpis", "F-K3", params, unit="seconds"),
            kpi("P6-K3", "Warning hours", k, "event_kpis", "F-K4", params, unit="hours"),
            kpi("P6-K4", "Lingering outages", k, "event_kpis", "F-K6", params)])
    p.chart("P6-C1", run_analysis("event_unavailable_curve", p.filters, episode=episode), unavailable_curve_chart, "event_unavailable_curve", params)
    p.chart("P6-C2", run_analysis("event_power", p.filters, episode=episode, panels="frequency,voltage"), power_chart, "event_power",
            {**params, "panels": "frequency,voltage"})
    p.chart("P6-C3", run_analysis("event_recovery", p.filters, episode=episode), recovery_chart, "event_recovery", params)
    checklist = run_analysis("resilience_checklist", p.filters, episode=episode)
    counts = Counter((r["category"], r["system"]) for r in checklist.data)
    rows = [{"Category": category, "System": system, "Items to check": n} for (category, system), n in sorted(counts.items())]
    p.table("P6-T1", rows, "resilience_checklist", params, max_height=330)
    p.finish()
