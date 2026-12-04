"""Render warning views using the reusable analytics registry."""
from __future__ import annotations

from time import perf_counter

import streamlit as st

from bettl_analytics import run_analysis
from bettl_analytics.charts import topic_a as charts
from bettl_analytics.labels import display_name
from bettl_analytics.style import EMPTY_MESSAGE, scope_caption
from eda_app.components.state import (debug_state, registry_caption, render_chart, render_debug,
                                      render_table, sidebar, sync_url, tab_switcher)


def _metric_text(metric):
    from bettl_analytics.format import metric_text
    return metric_text(metric)


def _control_url(label, options, key, parameter, default, labels):
    requested = st.query_params.get(parameter, default)
    if requested not in options:
        st.warning(f"Invalid {label.lower()}. Showing {labels[default]}.")
        requested = default
    tracking = f"_{key}_url"
    if st.session_state.get(tracking) != requested:
        st.session_state[key] = requested
    selected = st.segmented_control(label, options, format_func=labels.get, key=key) or default
    sync_url(**{parameter: selected})
    st.session_state[tracking] = selected
    return selected


def main():
    started = perf_counter()
    st.set_page_config(page_title="BETTL | Warnings", layout="wide")
    from eda_app.components.warm import start_warmup
    start_warmup()
    marks = {"start": perf_counter()}
    filters = sidebar()
    marks["sidebar"] = perf_counter()
    tab = tab_switcher()
    debug = debug_state("warnings", tab, filters)
    st.title("Warnings: duration, drivers and early signals")
    st.caption("Availability warnings indicate safety equipment needs repair. A driver is a timing-based candidate, not a proven cause.")
    catalogue = run_analysis("warnings_list", filters)
    if filters.selected_id and filters.selected_id not in {row["incident_id"] for row in catalogue.data}:
        st.warning("The selected warning is unavailable in these filters. Showing the longest warning in the current selection.")
    kpis = run_analysis("warnings_kpis", filters)
    marks["analyses"] = perf_counter()
    debug["kpis"] = [{"id": metric.id, "value": metric.value} for metric in kpis.headline]
    st.caption(scope_caption(catalogue))
    if not catalogue.data:
        st.info(EMPTY_MESSAGE)
        debug["page_ms"] = round((perf_counter() - started) * 1000, 3)
        render_debug(debug)
        return
    if tab == "overview":
        columns = st.columns(3)
        for index, metric in enumerate(kpis.headline):
            with columns[index % 3]:
                st.metric(metric.label, _metric_text(metric))
        descriptive = kpis.data[0]
        from bettl_analytics.format import fmt_hours
        with st.expander("About these numbers"):
            for caveat in kpis.caveats:
                st.caption(caveat)
            st.caption(f"Duration summary: n = {kpis.n:,}; median {fmt_hours(descriptive['median_duration_h'])}; "
                       f"interquartile range {fmt_hours(descriptive['iqr_duration_h'])}; maximum {fmt_hours(descriptive['max_duration_h'])}.")
        registry_caption("warnings_kpis")
        registry_caption("warnings_list")
        render_chart("A-C1", catalogue, charts.warnings_timeline, debug, "warnings_list")
        render_chart("A-C2", catalogue, charts.warning_durations, debug, "warnings_list")
    elif tab == "causes":
        metric = _control_url("Pareto metric", ["hours", "count"], "pareto", "pareto", "hours", {"hours": "Hours", "count": "Count"})
        summary = run_analysis("driver_summary", filters, pareto=metric)
        registry_caption("driver_summary")
        render_chart("A-C3", summary, charts.driver_pareto, debug, "driver_summary", {"pareto": metric})
        st.subheader("Driver system summary")
        render_table("A-T2", summary, debug)
        st.subheader("Repeated warnings")
        recurrence = run_analysis("recurrence", filters)
        registry_caption("recurrence")
        render_table("A-T5", recurrence, debug)
    elif tab == "drilldown":
        st.subheader("Warning catalogue")
        registry_caption("warnings_list")
        selected_rows = render_table("A-T1", catalogue, debug, selectable=True)
        ids = [row["incident_id"] for row in catalogue.data]
        requested = st.query_params.get("incident")
        if selected_rows is not None:
            requested = ids[selected_rows]
        if requested not in ids:
            # The registered catalogue puts the longest warning first.
            requested = catalogue.chart_hint.get("selected_id", catalogue.chart_hint.get("default_selected_id", ids[0]))
        if st.session_state.get("_selected_url") != requested:
            st.session_state.selected_warning = requested
        by_id = {row["incident_id"]: row for row in catalogue.data}
        def label(incident_id):
            row = by_id[incident_id]
            date = str(row.get("start_local", row.get("start_utc", "")))[:16].replace("T", " ")
            return f"{date} | {display_name(row.get('driver_name', row.get('driver_display_name', 'Component')))}"
        selected = st.selectbox("Selected warning", ids, format_func=label, key="selected_warning")
        sync_url(incident=selected)
        st.session_state["_selected_url"] = selected
        filters = filters.model_copy(update={"selected_id": selected})
        debug["filters"] = filters.model_dump(mode="json")
        window = _control_url("Drill-down window", ["60m", "6h", "24h"], "drill_window", "window", "60m", {"60m": "60 minutes", "6h": "6 hours", "24h": "24 hours"})
        drivers = run_analysis("incident_drivers", filters)
        st.subheader("Candidate drivers")
        registry_caption("incident_drivers")
        render_table("A-T3", drivers, debug)
        registry_caption("incident_events")
        event_result = run_analysis("incident_events", filters, window=window)
        render_chart("A-C5", event_result, charts.incident_timeline, debug, "incident_events", {"window": window})
        registry_caption("incident_sensors")
        sensor_result = run_analysis("incident_sensors", filters, window=window)
        render_chart("A-C6", sensor_result, charts.sensor_chart, debug, "incident_sensors", {"window": window})
    else:
        st.subheader("Recovery time")
        show_systems = st.toggle("Show system curves", value=True, key="show_systems")
        recovery = run_analysis("recovery_curve", filters, show_systems=show_systems)
        registry_caption("recovery_curve")
        render_chart("A-C4", recovery, charts.recovery_curve_chart, debug, "recovery_curve", {"show_systems": show_systems})
        for caveat in recovery.caveats:
            st.caption(caveat)
        st.subheader("Signals before warnings")
        precursors = run_analysis("precursors", filters)
        registry_caption("precursors")
        render_table("A-T4", precursors, debug)
        for caveat in precursors.caveats:
            st.caption(caveat)
        st.subheader("Indicative watch-rule backtest")
        backtest = run_analysis("watch_backtest", filters)
        registry_caption("watch_backtest")
        render_table("A-S4", backtest, debug)
        for caveat in backtest.caveats:
            st.caption(caveat)
    marks["end"] = perf_counter()
    names = list(marks)
    debug["step_ms"] = {name: round((marks[name] - marks[names[i - 1]]) * 1000, 1) for i, name in enumerate(names) if i}
    debug["page_ms"] = round((perf_counter() - started) * 1000, 3)
    render_debug(debug)
