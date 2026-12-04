"""Silent outages and distance to escalation (Topic B). Every number comes from a registered analysis."""
from __future__ import annotations

from datetime import date
from time import perf_counter

import streamlit as st

from bettl_analytics import AnalysisResult, run_analysis
from bettl_analytics.charts import topic_b as charts
from bettl_analytics.config.rule_groups import DEFAULT_GROUP, RULE_GROUPS
from bettl_analytics.format import fmt_duration, fmt_pct, metric_text
from bettl_analytics.queries.topic_b import MIN_OUTAGE_LABELS, MIN_OUTAGE_OPTIONS
from eda_app.components.state import (debug_state, registry_caption, render_chart, render_debug, render_table,
                                      sidebar, tab_switcher, url_control)

TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Early warning"}
TYPES = {"all": "All", "silent": "Silent", "warned": "Warned"}
GROUP_LABELS = {group.id: f"{group.label} ({group.id})" for group in RULE_GROUPS}
DEFAULT_AS_OF = date(2026, 8, 1)


def _system_options(filters):
    """System codes and names that have outages (metadata from the registered summary)."""
    summary = run_analysis("system_outage_summary", filters.model_copy(update={"location": "all"}), min_outage="0")
    return {row["system_code"]: row["system"] for row in summary.data if row["system_code"] != "all"}


def _controls(filters):
    options = _system_options(filters)
    proposal = run_analysis("threshold_sensitivity", filters).headline[0].value
    labels = {**MIN_OUTAGE_LABELS, "auto": f"Proposal: {fmt_duration(proposal)} (data-driven)"}
    columns = st.columns([3, 2.2, 2.6])
    with columns[0]:
        systems = url_control(st.multiselect, "Systems (empty means all)", "b_systems", "sys", [],
                              options=sorted(options, key=options.get), labels=options,
                              valid=lambda value: all(code in options for code in value),
                              parse=lambda raw: [code for code in raw.split(",") if code],
                              dump=lambda value: ",".join(sorted(value)) if value else "")
    with columns[1]:
        outage_type = url_control(st.segmented_control, "Outage type", "b_type", "otype", "all", options=list(TYPES),
                                  labels=TYPES, selection_mode="single")
    with columns[2]:
        min_outage = url_control(st.selectbox, "Minimum outage duration", "b_min", "min_out", "auto",
                                 options=list(MIN_OUTAGE_OPTIONS), labels=labels)
    boxes = st.columns(4)  # checkboxes get their own row so their labels are never cut off
    flag = dict(parse=lambda raw: {"0": False, "1": True}[raw], dump=lambda value: "1" if value else "0")
    with boxes[0]:
        include_limited = url_control(st.checkbox, "Add limited availability", "b_limited", "limited", False, **flag)
    with boxes[1]:
        include_mass = url_control(st.checkbox, "Include system-wide events", "b_mass", "mass", False, **flag,
                                   help="System-wide events (mass events) are moments when many components across several systems fail at once, such as a power loss. They are left out by default.")
    with boxes[2]:
        chain = url_control(st.checkbox, "Count repeated outages as one", "b_chain", "chain", True, **flag,
                            help="Outages of one component that follow each other within the data-driven chaining gap count as one outage (a chain). Untick to see the original segments.")
    with boxes[3]:
        include_maintenance = url_control(st.checkbox, "Include maintenance mode", "b_maint", "maint", False, **flag,
                                          help="Outages that start while the tube (or the whole tunnel) is in maintenance mode are caused by work on site. They are left out by default.")
    return systems or None, outage_type, min_outage, bool(include_limited), proposal, bool(chain), bool(include_mass), bool(include_maintenance)


def main():
    started = perf_counter()
    st.set_page_config(page_title="BETTL | Silent outages", layout="wide")
    from eda_app.components.warm import start_warmup
    start_warmup()
    filters = sidebar(page="outages")
    tab = tab_switcher(TABS, key="outage_tab", title="Outage view")
    debug = debug_state("silent_outages", tab, filters)
    st.title("Silent outages and distance to escalation")
    st.caption("An outage is a period when the control system reported a component as not available. Many safety rules only raise a "
               "repair warning (repair within 36 hours) when several components fail together, so one component can be out for "
               "months without any warning: a silent outage. Headroom is how many more failures a rule needs before it fires.")
    systems, outage_type, min_outage, include_limited, proposal, chain, include_mass, include_maintenance = _controls(filters)
    common = {"systems": systems, "outage_type": outage_type, "min_outage": min_outage, "include_limited": include_limited,
              "chain": chain, "include_mass": include_mass, "include_maintenance": include_maintenance}
    debug["params"] = {"systems": systems or [], "outage_type": outage_type, "min_outage": min_outage,
                       "include_limited": include_limited, "chain": chain, "include_mass": include_mass,
                       "include_maintenance": include_maintenance, "proposal_s": proposal}
    kpis = run_analysis("outage_kpis", filters, **common)
    debug["kpis"] = [{"id": metric.id, "value": metric.value} for metric in kpis.headline]
    catalogue = run_analysis("outage_catalogue", filters, **common)
    st.caption(catalogue.chart_hint["scope_caption"])
    if tab == "overview":
        columns = st.columns(3)
        for index, metric in enumerate(kpis.headline):
            with columns[index % 3]:
                st.metric(metric.label, metric_text(metric))
                if metric.id == "B-K4" and kpis.chart_hint.get("longest_silent_component"):
                    st.caption(kpis.chart_hint["longest_silent_component"])
        with st.expander("About these numbers"):
            for caveat in kpis.caveats + catalogue.caveats:
                st.caption(caveat)
            sensitivity = run_analysis("threshold_sensitivity", filters)
            st.caption(f"Proposed minimum outage duration (B-S1): {sensitivity.chart_hint['basis']}")
            registry_caption("outage_kpis")
        if not catalogue.data:
            st.info(catalogue.chart_hint["empty_message"])
        registry_caption("outage_catalogue")
        render_chart("B-C1", catalogue, charts.outage_timeline, debug, "outage_catalogue", common)
        backlog = run_analysis("outage_backlog", filters, **common)
        registry_caption("outage_backlog")
        render_chart("B-C2", backlog, charts.outage_backlog_chart, debug, "outage_backlog", common)
        st.subheader("System summary")
        summary = run_analysis("system_outage_summary", filters, **common)
        registry_caption("system_outage_summary")
        render_table("B-T3", summary, debug)
    elif tab == "patterns":
        limited = {"include_limited": include_limited, "include_mass": include_mass}
        headroom = run_analysis("headroom_series", filters, **limited)
        registry_caption("headroom_series")
        render_chart("B-C3", headroom, charts.headroom_chart, debug, "headroom_series", limited)
        share = run_analysis("headroom_time_share", filters, **limited)
        render_chart("B-C4", share, charts.headroom_share_chart, debug, "headroom_time_share", limited)
        st.subheader("Rule summary")
        rules = run_analysis("rule_summary", filters, **limited)
        registry_caption("rule_summary")
        render_table("B-T2", rules, debug)
        st.subheader("Rule check against logged warnings")
        check = run_analysis("rule_check", filters, **limited)
        registry_caption("rule_check")
        render_table("B-S4", check, debug)
        no_min = {"systems": systems, "outage_type": outage_type, "include_limited": include_limited, "chain": chain, "include_mass": include_mass}
        durations = run_analysis("outage_durations", filters, **no_min)
        registry_caption("outage_durations")
        render_chart("B-C5", durations, charts.duration_histogram, debug, "outage_durations", no_min)
        st.subheader("Threshold sensitivity")
        sensitivity = run_analysis("threshold_sensitivity", filters, **no_min)
        registry_caption("threshold_sensitivity")
        render_table("B-T6", sensitivity, debug)
        compare = {"systems": systems, "min_outage": min_outage, "include_limited": include_limited, "chain": chain, "include_mass": include_mass}
        silent = run_analysis("silent_vs_warned", filters, **compare)
        registry_caption("silent_vs_warned")
        render_chart("B-C6", silent, charts.silent_warned_chart, debug, "silent_vs_warned", compare)
        stats = silent.chart_hint["stats"]
        if silent.data:
            st.caption(f"Silent: n = {stats['silent']['n']}, median {fmt_duration(stats['silent']['median_s'])}, 90th percentile "
                       f"{fmt_duration(stats['silent']['p90_s'])}. Warned: n = {stats['warned']['n']}, median "
                       f"{fmt_duration(stats['warned']['median_s'])}, 90th percentile {fmt_duration(stats['warned']['p90_s'])}. "
                       + (f"Mann-Whitney U p = {silent.chart_hint['p']:.3g} (indicative)." if silent.chart_hint.get("p") is not None else ""))
        repairs = run_analysis("repair_days", filters, **common)
        registry_caption("repair_days")
        render_chart("B-C7", repairs, charts.repair_days_chart, debug, "repair_days", common)
        st.subheader("Repair days")
        flagged = AnalysisResult(id=repairs.id, title=repairs.title, columns=repairs.columns,
                                 data=[row for row in repairs.data if row["repair_day"]])
        render_table("B-T4", flagged, debug)
    elif tab == "drilldown":
        group = url_control(st.selectbox, "Rule group", "b_group", "group", DEFAULT_GROUP, options=list(GROUP_LABELS), labels=GROUP_LABELS)
        debug["params"]["rule_group"] = group
        params = {"rule_group": group, "include_limited": include_limited, "include_mass": include_mass}
        detail = run_analysis("rule_group_detail", filters, **params)
        registry_caption("rule_group_detail")
        for caveat in detail.caveats:
            st.info(caveat)
        render_chart("B-C8", detail, charts.rule_group_chart, debug, "rule_group_detail", params)
        st.subheader("Outage catalogue")
        registry_caption("outage_catalogue")
        render_table("B-T1", catalogue, debug)
        st.subheader("Rule groups and evidence")
        groups = run_analysis("rule_groups", filters)
        registry_caption("rule_groups")
        render_table("B-RG", AnalysisResult(id="rule_groups", title=groups.title, data=groups.chart_hint["groups"]), debug)
    else:
        as_of = url_control(st.date_input, "As of date", "b_asof", "asof", DEFAULT_AS_OF,
                            parse=date.fromisoformat, dump=lambda value: value.isoformat(), format="YYYY-MM-DD",
                            min_value=date(2026, 6, 1), max_value=date(2026, 10, 27))
        debug["params"]["as_of"] = as_of.isoformat()
        params = {"as_of": as_of, **common}
        watch = run_analysis("watchlist", filters, **params)
        registry_caption("watchlist")
        render_chart("B-C9", watch, charts.watchlist_chart, debug, "watchlist", {**params, "as_of": as_of.isoformat()})
        st.subheader("Watchlist")
        render_table("B-T5", watch, debug)
        st.subheader("How often would the watchlist alert?")
        evaluation = run_analysis("watchlist_evaluation", filters, include_limited=include_limited, include_mass=include_mass)
        registry_caption("watchlist_evaluation")
        columns = st.columns(3)
        for index, metric in enumerate(evaluation.headline[:3]):
            with columns[index]:
                st.metric(metric.label, metric_text(metric))
        st.caption(" ".join(f"{metric.label}: {metric_text(metric)}." for metric in evaluation.headline[3:]))
        render_table("B-S5", evaluation, debug)
        for caveat in evaluation.caveats:
            st.caption(caveat)
    debug["page_ms"] = round((perf_counter() - started) * 1000, 3)
    render_debug(debug)
