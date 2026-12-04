"""P1 Watch now: what needs attention today (state as of a date)."""
from __future__ import annotations

from datetime import date

import streamlit as st

from bettl_analytics import run_analysis
from bettl_analytics.charts.production import watch_now_chart
from prod_app.components.layout import NAV, Page
from prod_app.views._common import kpi

DEFAULT_AS_OF = date(2026, 10, 27)
DATES = dict(parse=date.fromisoformat, dump=lambda value: value.isoformat(), format="YYYY-MM-DD",
             min_value=date(2026, 6, 8), max_value=date(2026, 10, 27))


def render():
    p = Page("P1")
    as_of = p.control(st.date_input, "As of", "asof", "asof", DEFAULT_AS_OF, **DATES)
    params = {"as_of": as_of.isoformat()}
    k = run_analysis("watch_now_kpis", p.filters, as_of=as_of)
    p.kpis([kpi("P1-K1", "Lowest safety margin", k, "watch_now_kpis", "P1-K1", params, value_text=f"{k.metric('P1-K1')}" if k.metric("P1-K1") is not None else None,
                note=k.chart_hint.get("lowest_label")),
            kpi("P1-K2", "Out more than 7 days", k, "watch_now_kpis", "P1-K2", params),
            kpi("P1-K3", "Standby assets overdue", k, "watch_now_kpis", "P1-K3", params),
            kpi("P1-K4", "Unreliable detectors", k, "watch_now_kpis", "P1-K4", params,
                note=f"{k.metric('P1-K4-off')} with fault reporting off")])
    items = run_analysis("watch_now_items", p.filters, as_of=as_of)

    def open_component(point):
        key = (point.get("customdata") or [None])[0]
        if key:
            st.switch_page(NAV["P9"], query_params={"comp": key, **{k_: v for k_, v in p.filters.to_url().items() if k_ in ("from", "to", "loc")},
                                                    **({"debug": "1"} if st.query_params.get("debug") == "1" else {})})

    p.chart("P1-C1", items, watch_now_chart, "watch_now_items", params, on_select=open_component)
    rows = [{"Item": r["type"], "Name": r["name"], "Status": r["status"],
             "Fault reporting off": "yes" if r["fault_reporting_off"] else ("" if r["fault_reporting_off"] is None else "no"),
             "Open": f"/{r['page']}?" + ("group=" if r["page"] == "Safety_margin" else "comp=") + str(r["param"])}
            for r in items.data if r["kind"] == "attention"]
    p.table("P1-T1", rows, "watch_now_items", params,
            column_config={"Open": st.column_config.LinkColumn("Open", display_text="Open")})
    p.finish()
