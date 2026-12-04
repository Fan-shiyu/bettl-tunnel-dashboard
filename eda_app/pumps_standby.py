"""Pumps and standby assets (Topic D). Every number comes from a registered analysis."""
from __future__ import annotations

from datetime import date
from time import perf_counter

import streamlit as st

from bettl_analytics import AnalysisResult, run_analysis
from bettl_analytics.charts import topic_d as charts
from bettl_analytics.format import fmt_duration, metric_text
from bettl_analytics.queries.topic_d import (DEFAULT_AS_OF, DEFAULT_DAY, DEFAULT_POLICY, DEFAULT_PUMP, FAN_POLICY_DAYS, GROUP_LABELS,
                                             POLICY_OPTIONS)
from eda_app.components.state import (debug_state, registry_caption, render_chart, render_debug, render_table, sidebar,
                                      tab_switcher, url_control)

TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Exercise monitor"}
GROUPS = {"drainage": "Drainage pumps", "fire": "Fire pumps", "fans": "Fans", "all": "All"}
PUMPS = {"north_1": "North pump 1", "north_2": "North pump 2", "north_3": "North pump 3",
         "south_1": "South pump 1", "south_2": "South pump 2", "south_3": "South pump 3"}
POLICIES = {value: f"{value} days" for value in POLICY_OPTIONS}
BOOL = dict(parse=lambda raw: {"0": False, "1": True}[raw], dump=lambda value: "1" if value else "0")
DATES = dict(parse=date.fromisoformat, dump=lambda value: value.isoformat(), format="YYYY-MM-DD",
             min_value=date(2026, 6, 1), max_value=date(2026, 10, 27))


def subset(result, rows):
    return AnalysisResult(id=result.id, title=result.title, columns=result.columns, data=rows, chart_hint=result.chart_hint)


def _controls():
    columns = st.columns([2.6, 1.4, 1.6])
    with columns[0]:
        group = url_control(st.segmented_control, "Asset group (exercise monitor)", "d_group", "group", "drainage", options=list(GROUPS),
                            labels=GROUPS, selection_mode="single",
                            help="Which rarely-running assets the exercise monitor shows: standby drainage pumps (pumps 1 and 2), fire pumps or fans.")
    with columns[1]:
        policy = url_control(st.selectbox, "Exercise policy for pumps", "d_policy", "policy", DEFAULT_POLICY, options=list(POLICIES), labels=POLICIES,
                             parse=int, dump=str, help=f"Days since the last run before a pump or fire pump is due (assumption). Fans use {FAN_POLICY_DAYS} days (Given).")
    with columns[2]:
        as_of = url_control(st.date_input, "Exercise status as of", "d_asof", "asof", DEFAULT_AS_OF, **DATES)
    boxes = st.columns(2)
    with boxes[0]:
        include_maintenance = url_control(st.checkbox, "Include maintenance mode", "d_maint", "maint", False, **BOOL,
                                          help="Pump runs that start in maintenance mode are left out of the workload numbers by default. The exercise monitor counts every run.")
    with boxes[1]:
        include_mass = url_control(st.checkbox, "Include system-wide events", "d_mass", "mass", False, **BOOL,
                                   help="Pump runs that start in a system-wide event (mass event) are left out of the workload numbers by default.")
    return group, int(policy), as_of, bool(include_maintenance), bool(include_mass)


def main():
    started = perf_counter()
    st.set_page_config(page_title="BETTL | Pumps and standby assets", layout="wide")
    from eda_app.components.warm import start_warmup
    start_warmup()
    filters = sidebar(page="pumps")
    tab = tab_switcher(TABS, key="pump_tab", title="Pump view")
    debug = debug_state("pumps_standby", tab, filters)
    st.title("Pumps and standby assets: workload, wear and exercise")
    st.caption("Each drainage pump cellar (north and south) has three pumps that remove water from the tunnel. A run is one period in "
               "which a pump or fan is switched on. Assets that rarely switch on (the standby pumps 1 and 2, the fire pumps and the fans) "
               "must still be run now and then to stay reliable; ProRail has no standard dashboard to check this yet.")
    group, policy, as_of, include_maintenance, include_mass = _controls()
    work = {"include_maintenance": include_maintenance, "include_mass": include_mass}
    debug["params"] = {"asset_group": group, "policy": policy, "as_of": as_of.isoformat(), **work}
    kpis = run_analysis("pump_kpis", filters, asset_group=group, policy=policy, as_of=as_of, **work)
    debug["kpis"] = [{"id": metric.id, "value": metric.value} for metric in kpis.headline]
    st.caption(kpis.chart_hint["scope_caption"])
    if tab == "overview":
        columns = st.columns(4)
        for index, metric in enumerate(kpis.headline):
            with columns[index % 4]:
                st.metric(metric.label, metric_text(metric))
        with st.expander("About these numbers"):
            registry_caption("pump_kpis")
        share = run_analysis("pump_share", filters, **work)
        registry_caption("pump_share")
        render_chart("D-C1", share, charts.pump_share_chart, debug, "pump_share", work)
        daily = run_analysis("pump_daily", filters, **work)
        registry_caption("pump_daily")
        render_chart("D-C2", daily, charts.pump_daily_chart, debug, "pump_daily", work)
        st.subheader("Pump summary")
        summary = run_analysis("pump_summary", filters, **work)
        registry_caption("pump_summary")
        render_table("D-T1", summary, debug)
    elif tab == "patterns":
        trend = run_analysis("run_length_trend", filters, **work)
        registry_caption("run_length_trend")
        render_chart("D-C3", subset(trend, trend.data), charts.run_length_chart, debug, "run_length_trend", work)
        st.subheader("Wear trend")
        render_table("D-T6", subset(trend, [r for r in trend.data if r["kind"] == "trend"]), debug)
        heat = run_analysis("pump_start_heatmap", filters, **work)
        registry_caption("pump_start_heatmap")
        render_chart("D-C4", heat, charts.heatmap_chart, debug, "pump_start_heatmap", work)
        cycles = run_analysis("short_cycles", filters, **work)
        registry_caption("short_cycles")
        render_chart("D-C5", cycles, charts.short_cycles_chart, debug, "short_cycles", work)
        st.caption(f"Short-cycle cut-off (D-S1, proposal): {cycles.chart_hint['basis']}")
        render_table("D-S1", subset(cycles, cycles.chart_hint["sensitivity"]), debug)
        daily = run_analysis("pump_daily", filters, **work)
        render_chart("D-C6", daily, charts.inflow_chart, debug, "pump_daily", work)
        south = daily.chart_hint.get("points", {}).get("south", {}).get("change_starts")
        if south:
            st.caption(f"Change point in daily south starts (D-S4, indicative): {south['date']}, from {south['before']:.1f} to "
                       f"{south['after']:.1f} starts per day; the split removes {south['reduction'] * 100:.1f}% of the squared error.")
        st.subheader("Peak days")
        peaks = run_analysis("peak_days", filters, **work)
        registry_caption("peak_days")
        render_table("D-T2", peaks, debug)
        st.subheader("North against south")
        comparison = run_analysis("cellar_comparison", filters, **work)
        registry_caption("cellar_comparison")
        render_table("D-S3", subset(comparison, [{"measure": m.label, "value": m.value} for m in comparison.headline]), debug)
    elif tab == "drilldown":
        columns = st.columns(2)
        with columns[0]:
            pump = url_control(st.selectbox, "Pump", "d_pump", "pump", DEFAULT_PUMP, options=list(PUMPS), labels=PUMPS)
        with columns[1]:
            day = url_control(st.date_input, "Day", "d_day", "day", DEFAULT_DAY, **DATES)
        params = {"pump": pump, "day": day}
        debug["params"].update(pump=pump, day=day.isoformat())
        detail = run_analysis("pump_day_detail", filters, **params)
        registry_caption("pump_day_detail")
        render_chart("D-C7", detail, charts.day_detail_chart, debug, "pump_day_detail", {"pump": pump, "day": day.isoformat()})
        st.subheader("Runs on this day")
        render_table("D-T5", subset(detail, [r for r in detail.data if r["kind"] == "run"]), debug)
    else:
        status = run_analysis("exercise_status", filters, asset_group=group, policy=policy, as_of=as_of)
        registry_caption("exercise_status")
        exercise = {"asset_group": group, "policy": policy, "as_of": as_of.isoformat()}
        render_chart("D-C8", status, charts.exercise_status_chart, debug, "exercise_status", exercise)
        notes = status.chart_hint.get("readiness", {})
        for short, note in notes.items():
            if note.get("note") is not None:
                st.caption(f"Standby readiness note, {short} cellar: reliance {note['reliance'] * 100:.1f}% x {note['idle_days']} days since the "
                           f"standby pumps last ran = {note['note']:.1f}.")
        st.subheader("Exercise monitor")
        render_table("D-T3", status, debug)
        history = run_analysis("exercise_history", filters, asset_group=group)
        registry_caption("exercise_history")
        render_chart("D-C9", history, charts.exercise_history_chart, debug, "exercise_history", {"asset_group": group})
        st.subheader("Anomaly days")
        anomalies = run_analysis("pump_anomalies", filters, **work)
        registry_caption("pump_anomalies")
        render_table("D-T4", anomalies, debug)
    debug["page_ms"] = round((perf_counter() - started) * 1000, 3)
    render_debug(debug)
