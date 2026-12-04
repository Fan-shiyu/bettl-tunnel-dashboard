"""Failure landscape (Topic C). Every number comes from a registered analysis."""
from __future__ import annotations

from datetime import date
from time import perf_counter

import streamlit as st

from bettl_analytics import AnalysisResult, run_analysis
from bettl_analytics.charts import topic_c as charts
from bettl_analytics.format import fmt_duration, fmt_pct, metric_text
from bettl_analytics.queries.topic_c import MIN_FAILURE_LABELS
from eda_app.components.state import (debug_state, registry_caption, render_chart, render_debug, render_table,
                                      sidebar, tab_switcher, url_control)

TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Early warning"}
DEFINITIONS = {"strict": "Strict", "broad": "Broad"}
IMPACTS = {"unavailable": "Unavailable days", "warning": "Warning hours"}
LEVELS = {"system": "System", "component": "Component"}
DEFAULT_AS_OF = date(2026, 10, 27)
BOOL = dict(parse=lambda raw: {"0": False, "1": True}[raw], dump=lambda value: "1" if value else "0")


def _systems(filters):
    summary = run_analysis("system_failure_summary", filters.model_copy(update={"location": "all"}), definition="broad", include_mass=True, min_failure="0",
                           include_non_equipment=True, include_maintenance=True)
    return {row["system_code"]: row["system"] for row in summary.data if row["system_code"] != "all"}


def _controls(filters):
    options = _systems(filters)
    cut = run_analysis("counting_comparison", filters)
    flicker = cut.headline[0].value
    labels = {**MIN_FAILURE_LABELS, "auto": f"Proposal: {fmt_duration(flicker)}"}
    columns = st.columns([3, 1.8, 2.4])
    with columns[0]:
        systems = url_control(st.multiselect, "Systems (empty means all)", "c_systems", "sys", [],
                              options=sorted(options, key=options.get), labels=options,
                              valid=lambda value: all(code in options for code in value),
                              parse=lambda raw: [code for code in raw.split(",") if code],
                              dump=lambda value: ",".join(sorted(value)) if value else "")
    with columns[1]:
        definition = url_control(st.segmented_control, "Failure definition", "c_def", "def", "strict", options=list(DEFINITIONS),
                                 labels=DEFINITIONS, selection_mode="single",
                                 help="Strict: alarms with priority 1 to 4. Broad: also fault and not-available starts.")
    with columns[2]:
        min_failure = url_control(st.selectbox, "Remove flickers shorter than", "c_min", "min_fail", "auto",
                                  options=list(MIN_FAILURE_LABELS), labels=labels)
    boxes = st.columns(3)
    with boxes[0]:
        include_mass = url_control(st.checkbox, "Include system-wide events", "c_mass", "mass", False, **BOOL,
                                   help="System-wide events (mass events), such as power losses, make many components fail at once. Failures that end within the recovery period after such an event are left out by default.")
    with boxes[1]:
        include_maintenance = url_control(st.checkbox, "Include maintenance mode", "c_maint", "maint", False, **BOOL,
                                          help="Failures that start while the tube (or the whole tunnel) is in maintenance mode are caused by work on site. They are left out by default.")
    with boxes[2]:
        include_non_equipment = url_control(st.checkbox, "Include non-equipment", "c_noneq", "noneq", False, **BOOL,
                                            help="The availability indicator (the Topic A warnings) and the operator alarm timers are not equipment. They are left out by default.")
    return systems or None, definition, min_failure, bool(include_mass), bool(include_maintenance), bool(include_non_equipment)


def main():
    started = perf_counter()
    st.set_page_config(page_title="BETTL | Failure landscape", layout="wide")
    from eda_app.components.warm import start_warmup
    start_warmup()
    filters = sidebar(page="failures")
    tab = tab_switcher(TABS, key="failure_tab", title="Failure view")
    debug = debug_state("failure_landscape", tab, filters)
    st.title("Failure landscape: what fails, does it matter, and where to look first")
    st.caption("A failure is an alarm or fault that starts on a component. Repeats of the same alarm close together count once and "
               "flickers of a few seconds are removed. Systems differ a lot in size (for example 11 escape doors against 76 train "
               "detectors), so failures are compared as rates per component.")
    systems, definition, min_failure, include_mass, include_maintenance, include_non_equipment = _controls(filters)
    common = {"definition": definition, "include_mass": include_mass, "min_failure": min_failure, "systems": systems,
              "include_maintenance": include_maintenance, "include_non_equipment": include_non_equipment}
    debug["params"] = {"systems": systems or [], "definition": definition, "min_failure": min_failure, "include_mass": include_mass,
                       "include_maintenance": include_maintenance, "include_non_equipment": include_non_equipment}
    kpis = run_analysis("failure_kpis", filters, **common)
    debug["kpis"] = [{"id": m.id, "value": m.value} for m in kpis.headline]
    st.caption(kpis.chart_hint["scope_caption"])
    if tab == "overview":
        columns = st.columns(3)
        for index, metric in enumerate(kpis.headline):
            with columns[index % 3]:
                st.metric(metric.label if metric.id != "C-K3" else "Share of the top 3 systems", metric_text(metric))
                if metric.id == "C-K3" and kpis.chart_hint.get("top3"):
                    st.caption(", ".join(kpis.chart_hint["top3"]))
        with st.expander("About these numbers"):
            registry_caption("failure_kpis")
            cut = run_analysis("counting_comparison", filters, definition=definition, include_mass=include_mass, systems=systems,
                                    include_maintenance=include_maintenance, include_non_equipment=include_non_equipment)
            st.caption(f"Flicker cut-off (C-S1): {cut.chart_hint['flicker_basis']}")
            st.caption(f"Failure chaining gap (C-S1): {cut.chart_hint['chain_basis']}")
        weekly = run_analysis("failure_weekly", filters, **common)
        registry_caption("failure_weekly")
        render_chart("C-C1", weekly, charts.failure_weekly_chart, debug, "failure_weekly", common)
        columns = st.columns(2)
        with columns[0]:
            impact = url_control(st.segmented_control, "Impact", "c_impact", "impact", "unavailable", options=list(IMPACTS), labels=IMPACTS, selection_mode="single")
        with columns[1]:
            level = url_control(st.segmented_control, "Level", "c_level", "level", "system", options=list(LEVELS), labels=LEVELS, selection_mode="single")
        debug["params"].update(impact=impact, level=level)
        scatter_params = {**common, "impact": impact, "level": level}
        scatter = run_analysis("frequency_impact", filters, **scatter_params)
        registry_caption("frequency_impact")
        render_chart("C-C2", scatter, charts.frequency_impact_chart, debug, "frequency_impact", scatter_params)
        st.subheader("System summary")
        summary = run_analysis("system_failure_summary", filters, **common)
        registry_caption("system_failure_summary")
        render_table("C-T1", summary, debug)
        st.subheader("System-wide events")
        mass = run_analysis("mass_events", filters)
        registry_caption("mass_events")
        st.caption(mass.chart_hint["basis"])
        render_table("C-T8", mass, debug)
    elif tab == "patterns":
        offenders = run_analysis("repeat_offenders", filters, **common)
        registry_caption("repeat_offenders")
        render_chart("C-C3", offenders, charts.repeat_offenders_chart, debug, "repeat_offenders", common)
        st.subheader("Repeat offenders (top 20)")
        render_table("C-T2", AnalysisResult(id=offenders.id, title=offenders.title, columns=offenders.columns, data=offenders.data[:20]), debug)
        heat = run_analysis("failure_heatmap", filters, **common)
        registry_caption("failure_heatmap")
        render_chart("C-C4", heat, charts.failure_heatmap_chart, debug, "failure_heatmap", common)
        pattern = run_analysis("time_pattern_test", filters, **common)
        registry_caption("time_pattern_test")
        render_table("C-S4", pattern, debug)
        trends = run_analysis("failure_trends", filters, **common)
        registry_caption("failure_trends")
        render_chart("C-C5", trends, charts.failure_trends_chart, debug, "failure_trends", common)
        traffic = run_analysis("traffic_context", filters, **common)
        registry_caption("traffic_context")
        render_chart("C-C6", traffic, charts.traffic_chart, debug, "traffic_context", common)
        st.subheader("How we count failures")
        counting = run_analysis("counting_comparison", filters, definition=definition, include_mass=include_mass, systems=systems,
                                    include_maintenance=include_maintenance, include_non_equipment=include_non_equipment)
        registry_caption("counting_comparison")
        st.caption(f"Flicker cut-off: {counting.chart_hint['flicker_basis']} Chaining gap: {counting.chart_hint['chain_basis']}")
        render_table("C-T6", counting, debug)
    elif tab == "drilldown":
        listing = run_analysis("component_list", filters, **common)
        names = {row["object_key"]: f"{row['component']} ({row['system']})" for row in listing.data}
        default = listing.data[0]["object_key"] if listing.data else ""
        if names:
            component = url_control(st.selectbox, "Component", "c_comp", "comp", default, options=list(names), labels=names)
        else:
            component = None
            st.info("No component has a failure in this selection.")
        debug["params"]["component"] = component
        history_params = {**common, "component": component}
        history = run_analysis("component_history", filters, **history_params)
        registry_caption("component_history")
        render_chart("C-C7", history, charts.component_history_chart, debug, "component_history", history_params)
        st.subheader("Component list")
        registry_caption("component_list")
        render_table("C-T3", listing, debug)
    else:
        as_of = url_control(st.date_input, "As of date", "c_asof", "asof", DEFAULT_AS_OF, parse=date.fromisoformat,
                            dump=lambda value: value.isoformat(), format="YYYY-MM-DD", min_value=date(2026, 6, 1), max_value=date(2026, 10, 27))
        debug["params"]["as_of"] = as_of.isoformat()
        rising_params = {**common, "as_of": as_of}
        rising = run_analysis("rising_rate", filters, **rising_params)
        registry_caption("rising_rate")
        render_chart("C-C8", rising, charts.rising_rate_chart, debug, "rising_rate", {**rising_params, "as_of": as_of.isoformat()})
        check = rising.chart_hint["forward"]
        st.caption(f"Forward check (6 July to 13 October): {check['flags']} component-days flagged, hit rate "
                   f"{fmt_pct(check['hit_rate'] * 100) if check['hit_rate'] is not None else 'not available'}, base rate "
                   f"{fmt_pct(check['base_rate'] * 100) if check['base_rate'] is not None else 'not available'}, alert burden "
                   f"{fmt_pct(check['burden_pct']) if check['burden_pct'] is not None else 'not available'} of components per day.")
        st.subheader("Rising-rate watchlist")
        render_table("C-T4", rising, debug)
        st.subheader("Repairs that did not hold (relapses)")
        relapse = run_analysis("relapses", filters, include_mass=include_mass, include_maintenance=include_maintenance)
        registry_caption("relapses")
        st.caption(relapse.chart_hint["basis"])
        render_table("C-T5", relapse, debug)
        priority = run_analysis("priority_ranking", filters, **common)
        registry_caption("priority_ranking")
        render_chart("C-C9", priority, charts.priority_chart, debug, "priority_ranking", common)
        st.subheader("Priority ranking (top 15)")
        render_table("C-T7", AnalysisResult(id=priority.id, title=priority.title, columns=priority.columns, data=priority.data[:15]), debug)
    debug["page_ms"] = round((perf_counter() - started) * 1000, 3)
    render_debug(debug)
