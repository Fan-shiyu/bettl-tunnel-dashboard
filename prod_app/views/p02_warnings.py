"""P2 Warnings: what caused warnings and how long did they last?"""
from __future__ import annotations

from bettl_analytics import run_analysis
from bettl_analytics.charts.topic_a import driver_pareto, warning_durations
from prod_app.components.layout import Page
from prod_app.views._common import kpi


def render():
    p = Page("P2")
    k = run_analysis("warnings_kpis", p.filters)
    top = next((m.label.split(": ", 1)[1] for m in k.headline if m.id == "A-K3" and ": " in m.label), None)
    p.kpis([kpi("P2-K1", "Warnings", k, "warnings_kpis", "A-K1"),
            kpi("P2-K2", "Warning time", k, "warnings_kpis", "A-K2", unit="hours"),
            kpi("P2-K3", "Share of top cause", k, "warnings_kpis", "A-K3", unit="percent", note=top),
            kpi("P2-K4", "Time past 36-hour limit", k, "warnings_kpis", "A-K4-hours", unit="hours")])
    p.chart("P2-C1", run_analysis("warnings_list", p.filters), warning_durations, "warnings_list")
    p.chart("P2-C2", run_analysis("driver_summary", p.filters, pareto="hours"), driver_pareto, "driver_summary", {"pareto": "hours"})
    p.finish()
