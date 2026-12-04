"""Event replay (Topic F). Every number comes from a registered analysis."""
from __future__ import annotations

from time import perf_counter

import streamlit as st

from bettl_analytics import AnalysisResult, run_analysis
from bettl_analytics.charts import topic_f as charts
from bettl_analytics.format import metric_text
from bettl_analytics.queries.topic_f import DEFAULT_EPISODE, DEFAULT_SYSTEM, STILL_OUT
from eda_app.components.state import (debug_state, registry_caption, render_chart, render_debug, render_table, sidebar,
                                      tab_switcher, url_control)

TABS = {"overview": "Overview", "timeline": "Timeline", "drilldown": "Drill-down", "early": "Recovery tracker"}
WINDOWS = {"24h": "3 hours before to 24 hours after", "72h": "3 hours before to 72 hours after", "7d": "3 hours before to 7 days after"}
STILL = {value: f"{value} hours" for value in STILL_OUT}
BOOL = dict(parse=lambda raw: {"0": False, "1": True}[raw], dump=lambda value: "1" if value else "0")


def subset(result, rows):
    return AnalysisResult(id=result.id, title=result.title, columns=result.columns, data=rows, chart_hint=result.chart_hint)


def _episode_options(filters):
    result = run_analysis("event_episodes", filters)
    return {r["episode"]: f"{r['start_local'][:10]} {r['start_local'][11:16]} ({r['label']})" for r in result.data}, result


def _system_options(filters, episode):
    recovery = run_analysis("event_recovery", filters, episode=episode)
    return {r["system_code"]: r["system"] for r in recovery.data if r["kind"] == "system"}


def main():
    started = perf_counter()
    st.set_page_config(page_title="BETTL | Event replay", layout="wide")
    from eda_app.components.warm import start_warmup
    start_warmup()
    filters = sidebar(page="events")
    tab = tab_switcher(TABS, key="event_tab", title="Event view")
    debug = debug_state("event_replay", tab, filters)
    st.title("Event replay: what happened during a system-wide event")
    st.caption("A system-wide event (mass event) is a short window in which many components across several systems become unavailable at "
               "once, for example after a power loss. This page replays one event minute by minute: what lost power, what recovered by "
               "itself, what needed people and what stayed broken afterwards. Recovery type and power class are inferred from timing and "
               "are labelled hypothesis.")
    options, episodes = _episode_options(filters)
    if not options:
        st.info("No system-wide event in the selected period. Widen the date range or include commissioning.")
        render_debug(debug)
        return
    default = DEFAULT_EPISODE if DEFAULT_EPISODE in options else list(options)[-1]
    columns = st.columns([2.4, 2.2, 2.6])
    with columns[0]:
        episode = url_control(st.selectbox, "Event", "f_episode", "episode", default, options=list(options), labels=options)
    with columns[1]:
        window = url_control(st.selectbox, "Time window", "f_window", "win", "24h", options=list(WINDOWS), labels=WINDOWS)
    systems_all = _system_options(filters, episode)
    with columns[2]:
        systems = url_control(st.multiselect, "Systems (empty means all)", "f_systems", "sys", [], options=sorted(systems_all, key=systems_all.get),
                              labels=systems_all, valid=lambda value: all(code in systems_all for code in value),
                              parse=lambda raw: [code for code in raw.split(",") if code], dump=lambda value: ",".join(sorted(value)) if value else "")
    episodes = run_analysis("event_episodes", filters, episode=episode)
    include_cascades = url_control(st.checkbox, "Include cascades", "f_casc", "casc", True, **BOOL,
                                   help="A cascade is many components of one system going out in the same minute (for example all fans of one tube).")
    systems = systems or None
    params = {"episode": episode, "systems": systems, "include_cascades": bool(include_cascades)}
    debug["params"] = {"episode": episode, "window": window, "systems": systems or [], "include_cascades": bool(include_cascades)}
    kpis = run_analysis("event_kpis", filters, **params)
    debug["kpis"] = [{"id": metric.id, "value": metric.value} for metric in kpis.headline]
    st.caption(kpis.chart_hint["scope_caption"])
    if tab == "overview":
        columns = st.columns(3)
        for index, metric in enumerate(kpis.headline):
            with columns[index % 3]:
                st.metric(metric.label, metric_text(metric))
        if kpis.chart_hint.get("warning_end") and kpis.chart_hint.get("recovery_end"):
            st.caption(f"Recovery end {kpis.chart_hint['recovery_end'][:16].replace('T', ' ')}; the warning ended "
                       f"{kpis.chart_hint['warning_end'][:16].replace('T', ' ')} (local time).")
        with st.expander("About these numbers"):
            registry_caption("event_kpis")
        curve_params = {"episode": episode, "window": window, "systems": systems}
        curve = run_analysis("event_unavailable_curve", filters, **curve_params)
        registry_caption("event_unavailable_curve")
        render_chart("F-C1", curve, charts.unavailable_curve_chart, debug, "event_unavailable_curve", curve_params)
        registry_caption("event_episodes")
        render_chart("F-C2", episodes, charts.episodes_chart, debug, "event_episodes", {"episode": episode})
        st.subheader("Episode catalogue")
        render_table("F-T1", episodes, debug)
    elif tab == "timeline":
        seq_params = {**params, "window": window}
        sequence = run_analysis("event_sequence", filters, **seq_params)
        registry_caption("event_sequence")
        render_chart("F-C3", sequence, charts.sequence_chart, debug, "event_sequence", seq_params)
        power = run_analysis("event_power", filters, episode=episode, window=window)
        registry_caption("event_power")
        render_chart("F-C4", power, charts.power_chart, debug, "event_power", {"episode": episode, "window": window})
        st.subheader("Key moments")
        render_table("F-T4", subset(power, [r for r in power.data if r["kind"] == "moment"]), debug)
        headroom = run_analysis("event_headroom", filters, episode=episode, window=window)
        registry_caption("event_headroom")
        render_chart("F-C5", headroom, charts.headroom_chart, debug, "event_headroom", {"episode": episode, "window": window})
        recovery = run_analysis("event_recovery", filters, **params)
        registry_caption("event_recovery")
        render_chart("F-C6", recovery, charts.recovery_chart, debug, "event_recovery", params)
        st.subheader("Recovery per system")
        render_table("F-T3", subset(recovery, [r for r in recovery.data if r["kind"] == "system"]), debug)
    elif tab == "drilldown":
        names = _system_options(filters, episode)
        default_system = DEFAULT_SYSTEM if DEFAULT_SYSTEM in names else (list(names)[0] if names else DEFAULT_SYSTEM)
        system = url_control(st.selectbox, "System", "f_dsys", "dsys", default_system, options=list(names) or [DEFAULT_SYSTEM], labels=names or {DEFAULT_SYSTEM: DEFAULT_SYSTEM})
        detail_params = {"episode": episode, "system": system, "window": window}
        debug["params"]["system"] = system
        detail = run_analysis("event_system_detail", filters, **detail_params)
        registry_caption("event_system_detail")
        render_chart("F-C7", detail, charts.system_detail_chart, debug, "event_system_detail", detail_params)
        st.subheader("Component outages in the episode")
        outages = run_analysis("event_component_outages", filters, **params)
        registry_caption("event_component_outages")
        render_table("F-T2", outages, debug)
    else:
        hours = url_control(st.selectbox, "Still unavailable after", "f_out", "out", 24, options=list(STILL), labels=STILL, parse=int, dump=str)
        still_params = {"episode": episode, "still_out_after": int(hours), "systems": systems}
        debug["params"]["still_out_after"] = int(hours)
        still = run_analysis("event_still_out", filters, **still_params)
        registry_caption("event_still_out")
        render_chart("F-C8", still, charts.still_out_chart, debug, "event_still_out", still_params)
        st.subheader("Resilience checklist")
        checklist = run_analysis("resilience_checklist", filters, episode=episode)
        registry_caption("resilience_checklist")
        render_table("F-T5", checklist, debug)
        st.subheader("Lingering outages")
        render_table("F-T6", subset(still, [r for r in still.data if r["kind"] == "lingering"]), debug)
    debug["page_ms"] = round((perf_counter() - started) * 1000, 3)
    render_debug(debug)
