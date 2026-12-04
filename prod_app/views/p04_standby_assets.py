"""P4 Standby assets: are rarely-running assets still exercised and healthy?"""
from __future__ import annotations

from bettl_analytics import run_analysis
from bettl_analytics.charts.topic_d import exercise_history_chart, pump_daily_chart
from bettl_analytics.charts.topic_e import test_profile_chart
from prod_app.components.layout import Page
from prod_app.views._common import kpi


def render():
    p = Page("P4")
    k = run_analysis("standby_kpis", p.filters)
    p.kpis([kpi("P4-K1", "Standby pumps idle", k, "standby_kpis", "P4-K1", unit="days", note="longest, drainage"),
            kpi("P4-K2", "Fire pumps idle", k, "standby_kpis", "P4-K2", unit="days"),
            kpi("P4-K3", "Fans failed 1 Oct test", k, "standby_kpis", "P4-K3", value_text=f"{k.metric('P4-K3')} of {k.metric('P4-K3-of')}"),
            kpi("P4-K4", "Pump 3 share of starts", k, "standby_kpis", "P4-K4",
                value_text=f"{k.metric('P4-K4'):.2f}%" if k.metric("P4-K4") is not None else None)])  # 2 decimals: 99.99%, not 100.0%
    p.chart("P4-C1", run_analysis("exercise_history", p.filters, asset_group="all"), exercise_history_chart, "exercise_history", {"asset_group": "all"})
    p.chart("P4-C2", run_analysis("pump_daily", p.filters), pump_daily_chart, "pump_daily")
    p.chart("P4-C3", run_analysis("test_current_profile", p.filters), test_profile_chart, "test_current_profile")
    p.finish()
