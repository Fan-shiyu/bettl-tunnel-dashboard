"""P7 Failures and priorities: what fails, does it matter, and where to look first?"""
from __future__ import annotations

import streamlit as st

from bettl_analytics import run_analysis
from bettl_analytics.charts.topic_c import failure_heatmap_chart, frequency_impact_chart, priority_chart
from prod_app.components.layout import Page
from prod_app.views._common import kpi

LENSES = {"margin": "Safety margin", "warning": "Warnings"}


def render():
    p = Page("P7")
    lens = p.control(st.segmented_control, "Priority lens", "lens", "lens", "margin", options=list(LENSES), labels=LENSES, selection_mode="single")
    lens = lens or "margin"
    k = run_analysis("failure_kpis", p.filters)
    top3 = next((m.label.split("(", 1)[1].rstrip(")") for m in k.headline if m.id == "C-K3" and "(" in m.label), None)
    top3 = f"top: {top3.split(',')[0]}" if top3 and "," in top3 else top3  # the other two are in P7-C1 and the info text
    p.kpis([kpi("P7-K1", "Failures", k, "failure_kpis", "C-K1"),
            kpi("P7-K2", "Repeat offenders", k, "failure_kpis", "C-K4"),
            kpi("P7-K3", "Top 3 systems share", k, "failure_kpis", "C-K3", unit="percent", note=top3),
            kpi("P7-K4", "Systems rising", k, "failure_kpis", "C-K5")])
    # Full width: the point labels of the frequency-impact chart need the room (no clipping at 1280 px).
    p.chart("P7-C1", run_analysis("frequency_impact", p.filters), frequency_impact_chart, "frequency_impact")
    p.chart("P7-C2", run_analysis("failure_heatmap", p.filters), failure_heatmap_chart, "failure_heatmap")
    p.chart("P7-C3", run_analysis("priority_ranking", p.filters, lens=lens, mark_repeat=True), priority_chart, "priority_ranking",
            {"lens": lens, "mark_repeat": True})
    p.finish()
