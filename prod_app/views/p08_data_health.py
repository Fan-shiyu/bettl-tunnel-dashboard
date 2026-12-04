"""P8 Data health: how far can the data be trusted?"""
from __future__ import annotations

import io

from bettl_analytics import run_analysis
from bettl_analytics.charts.topic_g import coverage_chart, signal_status_chart
from prod_app.components.layout import Page
from prod_app.views._common import kpi

STATUS_ORDER = {"Confirmed by ProRail": 0, "Open": 1}


def render():
    p = Page("P8")
    k = run_analysis("signal_health_kpis", p.filters)
    p.kpis([kpi("P8-K1", "Data errors found", k, "signal_health_kpis", "G-K4"),
            kpi("P8-K2", "Dead signals", k, "signal_health_kpis", "G-K2-dead"),
            kpi("P8-K3", "Blind-spot types", k, "signal_health_kpis", "G-K6"),
            kpi("P8-K4", "Usable minutes", k, "signal_health_kpis", "G-K3", unit="percent")])
    # Full width: the blind-spot map has many rows and columns and is unreadable at half width.
    p.chart("P8-C1", run_analysis("signal_status_by_system", p.filters), signal_status_chart, "signal_status_by_system")
    p.chart("P8-C2", run_analysis("monitoring_coverage", p.filters), coverage_chart, "monitoring_coverage")
    issues = run_analysis("issue_register", p.filters)
    ordered = sorted(issues.data, key=lambda r: (STATUS_ORDER.get(r.get("status"), 2), r.get("issue_id", "")))
    rows = [{"Issue": r.get("issue_id"), "Type": r.get("type"), "Description": r.get("description"), "Status": r.get("status")} for r in ordered[:10]]
    import pandas as pd
    buffer = io.StringIO()
    pd.DataFrame([{k_: v for k_, v in r.items() if not str(k_).endswith("_code")} for r in ordered]).to_csv(buffer, index=False)
    p.table("P8-T1", rows, "issue_register", {}, static=True, download=("bettl_issue_register.csv", buffer.getvalue()))
    p.finish()
