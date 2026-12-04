"""P3 Safety margin: how close did safety rules come to firing, and what was silently out?"""
from __future__ import annotations

import streamlit as st

from bettl_analytics import run_analysis
from bettl_analytics.charts.topic_b import headroom_chart, outage_timeline, rule_group_chart
from prod_app.components.layout import Page
from prod_app.views._common import kpi

GROUPS = {"RG-1": "Tube 1 ventilation", "RG-2": "Tube 2 ventilation", "RG-3": "Smoke hatches",
          "RG-5a": "Train standstill detectors", "RG-5b": "Train standstill detection points", "RG-6": "Escape route lighting"}


def render():
    p = Page("P3")
    group = p.control(st.selectbox, "Rule group", "group", "group", "RG-1", options=list(GROUPS), labels=GROUPS)
    k = run_analysis("safety_margin_kpis", p.filters)
    ongoing = ", ongoing" if k.chart_hint.get("longest_ongoing") else ""
    p.kpis([kpi("P3-K1", "Longest silent outage", k, "safety_margin_kpis", "P3-K1", unit="seconds",
                note=f"{k.chart_hint.get('longest_component')}{ongoing}" if k.chart_hint.get("longest_component") else None),
            kpi("P3-K2", "Near-miss days", k, "safety_margin_kpis", "P3-K2"),
            kpi("P3-K3", "Out on a typical day", k, "safety_margin_kpis", "P3-K3", note="components"),
            kpi("P3-K4", "Rules that hit threshold", k, "safety_margin_kpis", "P3-K4",
                value_text=f"{k.metric('P3-K4')} of {k.metric('P3-K4-of')}")])
    p.chart("P3-C1", run_analysis("headroom_series", p.filters, only_dipped=True), headroom_chart, "headroom_series", {"only_dipped": True})
    p.chart("P3-C2", run_analysis("rule_group_detail", p.filters, rule_group=group), rule_group_chart, "rule_group_detail", {"rule_group": group})
    p.chart("P3-C3", run_analysis("outage_catalogue", p.filters, outage_type="silent", top=20), outage_timeline, "outage_catalogue",
                {"outage_type": "silent", "top": 20})
    p.finish()
