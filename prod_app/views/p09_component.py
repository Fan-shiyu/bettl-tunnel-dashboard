"""P9 Component: everything about one component."""
from __future__ import annotations

from datetime import date

import streamlit as st

from bettl_analytics import run_analysis
from bettl_analytics.charts.production import component_timeline_chart
from bettl_analytics.charts.topic_g import signal_detail_chart
from bettl_analytics.charts.topic_h import detector_daily_chart
from bettl_analytics.queries import production
from prod_app.components.layout import Page
from prod_app.views._common import kpi

DEFAULT_COMPONENT = production.DEFAULT_COMPONENT


def _fourth(fourth, k, params):
    """P9-K4 depends on the type; a run date is shown as day and month (year and time in the note) so it fits at 1280 px."""
    label = (fourth.label if fourth else "Type-specific")[:25]
    value = fourth.value if fourth else None
    if isinstance(value, str) and value[:4].isdigit():
        day = date.fromisoformat(value[:10])
        return kpi("P9-K4", label, k, "component_profile", "P9-K4", params, value_text=f"{day.day} {day:%b}", note=f"{day.year}, {value[11:16]}")
    if isinstance(value, str):
        return kpi("P9-K4", label, k, "component_profile", "P9-K4", params, value_text="Never", note=value)
    return kpi("P9-K4", label, k, "component_profile", "P9-K4", params, unit="percent" if fourth and fourth.unit == "percent" else None)


def render():
    p = Page("P9")
    options = production.component_options()
    component = p.control(st.selectbox, "Component", "comp", "comp", DEFAULT_COMPONENT, width=3, options=list(options), labels=options,
                          help="Type to search by name or system.")
    params = {"component": component}
    k = run_analysis("component_profile", p.filters, component=component)
    fourth = next((m for m in k.headline if m.id == "P9-K4"), None)
    p.kpis([kpi("P9-K1", "Failures", k, "component_profile", "P9-K1", params),
            kpi("P9-K2", "Unavailable days", k, "component_profile", "P9-K2", params, unit="days"),
            kpi("P9-K3", "Warnings it drove", k, "component_profile", "P9-K3", params),
            _fourth(fourth, k, params)])
    p.chart("P9-C1", run_analysis("component_timeline", p.filters, component=component), component_timeline_chart, "component_timeline", params)
    kind = k.chart_hint.get("kind")
    if kind == "detector":
        tag = component.split("=", 1)[1]
        p.chart("P9-C2", run_analysis("detector_daily_rate", p.filters, detector=tag), detector_daily_chart, "detector_daily_rate", {"detector": tag})
    else:
        signal = production.component_signal(component)
        if signal is not None:
            p.chart("P9-C2", run_analysis("signal_detail", p.filters, signal=signal), signal_detail_chart, "signal_detail", {"signal": signal})
    p.finish()
