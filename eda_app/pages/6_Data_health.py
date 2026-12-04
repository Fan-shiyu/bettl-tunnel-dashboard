"""Data health page (Topic G). Every number comes from a registered analysis function in bettl_analytics."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from bettl_analytics import AnalysisResult, run_analysis  # noqa: E402
from bettl_analytics.charts import topic_g as charts  # noqa: E402
from bettl_analytics.format import metric_text  # noqa: E402
from bettl_analytics.queries import topic_g as g  # noqa: E402  (registers the Topic G functions)
from bettl_analytics.registry import REGISTRY  # noqa: E402
from eda_app.components.state import (debug_state, registry_caption, render_chart, render_debug, render_table, sidebar,  # noqa: E402
                                      tab_switcher, url_control)

if not REGISTRY["signal_detail"].chart_functions:
    charts.register_charts()

TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Watchlist"}
GROUPS = {"all": "All signals", "electrical": "Electrical", "non-electrical": "Non-electrical"}
BOOL = dict(parse=lambda raw: {"0": False, "1": True}[raw], dump=lambda value: "1" if value else "0")
DATES = dict(parse=date.fromisoformat, dump=lambda value: value.isoformat(), format="YYYY-MM-DD",
             min_value=date(2026, 6, 1), max_value=date(2026, 10, 27))
KPI_IDS = ("G-K1", "G-K2-healthy", "G-K2-degraded", "G-K2-dead", "G-K3", "G-K4", "G-K5", "G-K6")
KPI_LABELS = {"G-K1": "Signals assessed", "G-K2-healthy": "Healthy signals", "G-K2-degraded": "Degraded signals", "G-K2-dead": "Dead signals",
              "G-K3": "Usable measurement minutes", "G-K4": "Data errors (all systems)", "G-K5": "Detectors, reporting off (all)",
              "G-K6": "Blind spots, types (all)"}

T1_FIELDS = ["signal", "system", "quantity_en", "unit", "coverage_pct", "empty_pct", "placeholder_pct", "suspect_pct", "out_of_range_pct",
             "flatline_pct", "validity_pct", "status"]
T2_FIELDS = ["issue_id", "type", "description", "evidence", "action", "status", "source"]
T3_FIELDS = ["system", "messages", "messages_whole", "orphan_ends", "duplicate_starts", "no_end", "no_end_inferred", "flapping", "orphan_per_1000",
             "duplicate_per_1000", "no_end_per_1000", "flapping_per_1000", "copy_lag_median_s", "copy_unmatched_pct", "priority_switch",
             "priority_0", "priority_5", "priority_8"]
T4_FIELDS = ["component_type", "components", "status_messages", "unavailable_state", "current", "voltage", "pressure", "temperature", "speed",
             "battery", "other", "automatic_tests", "run_hour_counter", "start_counter", "energy_counter", "vibration"]
T5_FIELDS = ["kind", "parameter", "component", "old_value", "new_value", "from_snapshot", "snapshot"]
T6_FIELDS = ["note", "detail", "evidence"]
T7_FIELDS = ["signal", "system", "validity_7d_pct", "baseline_pct", "drop_pct", "flagged_since"]
S3_FIELDS = ["signal", "system", "quantity_en", "unit", "typical_range", "observed_range", "median_nonzero", "flag", "fits_unit"]
S4_FIELDS = ["signal", "primary", "system", "both_valid", "equal_pct"]


def kpi_text(metric):
    """Metric text with a singular unit for a value of 1 (1 signal, not 1 signals)."""
    if metric.value == 1 and metric.unit and metric.unit.endswith("s") and metric.unit not in ("seconds", "hours"):
        return f"1 {metric.unit[:-1]}"
    return metric_text(metric)


def plural(n, word):
    return f"{n:,} {word}" + ("" if n == 1 else "s")


WATCH_LABELS = {"G-S6-flagged": "Flagged signals", "G-S6-assessed": "Signals assessed", "G-S6-burden-median": "Alert burden (median per day)",
                "G-S6-stayed": "Stayed degraded or dead"}


def table(result, fields, rows=None):
    """A copy of the result limited to the visible fields (codes stay in the data, not on screen)."""
    columns = [c for c in result.columns if c.name in fields]
    columns.sort(key=lambda c: fields.index(c.name))
    return AnalysisResult(id=result.id, title=result.title, columns=columns, data=result.data if rows is None else rows, chart_hint=result.chart_hint)


def plain(id_, rows, labels):
    from bettl_analytics.result import Column
    names = list(labels)
    return AnalysisResult(id=id_, title=id_, data=rows, columns=[Column(name=n, label_en=labels[n], format="number") for n in names])


def _controls():
    systems = g.system_options()
    columns = st.columns([2.3, 2.3, 1.4])
    with columns[0]:
        chosen = url_control(st.multiselect, "Systems (empty means all)", "g_sys", "sys", [], options=list(systems), labels=systems,
                             parse=lambda raw: [code for code in raw.split(",") if code], dump=lambda value: ",".join(value or []),
                             valid=lambda value: all(code in systems for code in value),
                             help="Measurement systems to include; leave empty for all systems.")
    with columns[1]:
        group = url_control(st.segmented_control, "Signal group", "g_grp", "grp", "all", options=list(GROUPS), labels=GROUPS, selection_mode="single",
                            help="Electrical signals (voltages, currents, power) or non-electrical signals (temperatures, detectors, weather, pumps).")
    with columns[2]:
        gaps = url_control(st.checkbox, "Include delivery gaps", "g_gaps", "gaps", False, **BOOL,
                           help="Count minutes missing because of the data export (8 minutes per day in June to August, October non-electrical "
                                "signals) as unusable. Off by default.")
    return list(chosen or []), group or "all", bool(gaps)


def _kpis(kpis):
    metrics = {m.id: m for m in kpis.headline}
    columns = st.columns(4)
    for index, metric_id in enumerate(KPI_IDS):
        metric = metrics[metric_id]
        with columns[index % 4]:
            st.metric(KPI_LABELS[metric_id], kpi_text(metric), help=metric.label)
    st.caption(f"Signals assessed: {metrics['G-K1-electrical'].value:,} electrical and {metrics['G-K1-non-electrical'].value:,} non-electrical. "
               "Dead and degraded cut-offs are data-driven proposals; see the signal health catalogue below. Data errors, detectors with fault "
               "reporting switched off and blind spots cover the whole delivery and all systems; the system filter does not change them.")


def main():
    started = perf_counter()
    st.set_page_config(page_title="BETTL | Data health", layout="wide")
    # The data health page has no minimum-duration control (data_health is in HIDDEN_DURATION_PAGES).
    filters = sidebar(page="data_health")
    tab = tab_switcher(TABS, key="g_tab", title="Data health view")
    debug = debug_state("data_health", tab, filters)
    st.title("Data health: how far can the tunnel's data be trusted?")
    st.caption("A signal is one measured quantity of one piece of equipment (for example the voltage of one energy monitor), delivered once per "
               "minute. A logbook message is an event the control system records, such as a component becoming unavailable. This page shows "
               "which signals are dead, wrong or misconfigured, where the monitoring is blind, and what ProRail could fix or watch.")
    systems, group, gaps = _controls()
    health = {"systems": systems or None, "signal_group": group, "include_delivery_gaps": gaps}
    debug["params"] = {"systems": systems, "signal_group": group, "include_delivery_gaps": gaps}
    kpis = run_analysis("signal_health_kpis", filters, **health)
    debug["kpis"] = [{"id": metric.id, "value": metric.value} for metric in kpis.headline]
    st.caption(kpis.chart_hint["scope_caption"])
    if tab == "overview":
        _kpis(kpis)
        with st.expander("About these numbers"):
            registry_caption("signal_health_kpis")
            st.caption(f"Dead cut-off (proposal): {kpis.chart_hint['dead_basis']}")
        status = run_analysis("signal_status_by_system", filters, **health)
        registry_caption("signal_status_by_system")
        render_chart("G-C1", status, charts.signal_status_chart, debug, "signal_status_by_system", health)
        daily = run_analysis("signal_quality_daily", filters, **health)
        registry_caption("signal_quality_daily")
        render_chart("G-C2", daily, charts.signal_quality_chart, debug, "signal_quality_daily", health)
        for caveat in daily.caveats:
            st.caption(caveat)
        st.subheader("Signal health catalogue: dead and degraded signals")
        catalogue = run_analysis("signal_health_catalogue", filters, **health)
        registry_caption("signal_health_catalogue")
        flagged = [r for r in catalogue.data if r["status"] != "Healthy"]
        render_table("G-T1", table(catalogue, T1_FIELDS, flagged), debug)
        with st.expander(f"All {len(catalogue.data):,} signals"):
            st.dataframe(table_rows(table(catalogue, T1_FIELDS)), hide_index=True, width="stretch", height=420)
        with st.expander("How the status and flatline cut-offs were chosen (proposals)"):
            st.caption(f"Dead: {catalogue.chart_hint['dead_basis']}")
            st.caption(f"Degraded: {catalogue.chart_hint['degraded_basis']}")
            render_table("G-S1", plain("G-S1", catalogue.chart_hint["sensitivity"],
                                       {"variant": "Variant", "dead": "Dead", "degraded": "Degraded", "healthy": "Healthy", "cutoff": "Degraded cut-off (%)"}), debug)
            st.caption("Flatline cut-off per continuous quantity: the 99th percentile of each signal's longest identical-value run per day (minutes, "
                       "clipped to the day). The literal 99th percentile over all runs is shown for comparison; it would flag normal slow-changing values.")
            render_table("G-S2", plain("G-S2", catalogue.chart_hint["flat_thresholds"],
                                       {"quantity": "Quantity", "threshold_min": "Cut-off used (minutes)", "p95": "95th percentile", "p999": "99.9th percentile",
                                        "all_runs_p99": "99th percentile of all runs", "signal_days": "Signal-days", "longest_run_min": "Longest run (minutes)"}), debug)
            render_table("G-S2-SENS", plain("G-S2-SENS", catalogue.chart_hint["flat_sensitivity"],
                                            {"variant": "Variant", "minutes": "Flatline minutes", "share_pct": "Share of continuous minutes (%)", "flat_signals": "Signals with flatlines"}), debug)
        st.subheader("Issue register for ProRail")
        issues = run_analysis("issue_register")
        registry_caption("issue_register")
        render_table("G-T2", table(issues, T2_FIELDS), debug)
        st.subheader("Delivery notes")
        notes = run_analysis("delivery_notes")
        registry_caption("delivery_notes")
        render_table("G-T6", table(notes, T6_FIELDS), debug)
    elif tab == "patterns":
        matrix = run_analysis("problem_type_matrix", filters, **health)
        registry_caption("problem_type_matrix")
        render_chart("G-C3", matrix, charts.problem_matrix_chart, debug, "problem_type_matrix", health)
        log_params = {"systems": systems or None}
        log = run_analysis("logbook_consistency", filters, **log_params)
        registry_caption("logbook_consistency")
        render_chart("G-C4", log, charts.logbook_chart, debug, "logbook_consistency", log_params)
        st.subheader("Logbook consistency per system")
        render_table("G-T3", table(log, T3_FIELDS), debug)
        totals = {m.id: m for m in log.headline}
        st.caption(f"Over all logbook state keys (including routine train traffic, commands and feedback) the whole delivery has "
                   f"{totals['G-S5-duplicates-all'].value:,} duplicate starts. Outages, their durations and repairs are analysed in "
                   "Silent outages; failures and repeat offenders in Failure landscape; system-wide events in their own topic.")
        backup = run_analysis("backup_agreement", filters)
        registry_caption("backup_agreement")
        cols = st.columns(3)
        for index, metric in enumerate(backup.headline[:3]):
            with cols[index]:
                st.metric(metric.label, kpi_text(metric))
        render_table("G-S4", table(backup, S4_FIELDS, [r for r in backup.data if r["kind"] == "measurement"]), debug)
        coverage = run_analysis("monitoring_coverage")
        registry_caption("monitoring_coverage")
        render_chart("G-C5", coverage, charts.coverage_chart, debug, "monitoring_coverage", {})
        st.subheader("Monitoring blind spots per component type")
        render_table("G-T4", table(coverage, T4_FIELDS, [r for r in coverage.data if r["blind_spot"]]), debug)
        st.caption("Pumps and their exercise are analysed in Pumps and standby assets; this table only shows what the monitoring can see.")
        st.subheader("Configuration")
        config = run_analysis("configuration_findings")
        registry_caption("configuration_findings")
        render_table("G-T5", table(config, T5_FIELDS), debug)
        st.subheader("Unit plausibility")
        units = run_analysis("unit_plausibility", filters, systems=systems or None, flagged_only=True)
        registry_caption("unit_plausibility")
        render_table("G-S3", table(units, S3_FIELDS), debug)
        with st.expander("Typical range table (proposal)"):
            render_table("G-S3-RANGES", plain("G-S3-RANGES", units.chart_hint["typical_table"],
                                              {"quantity": "Quantity", "unit": "Unit", "typical_range": "Typical range", "median_band": "Typical median band",
                                               "basis": "Basis"}), debug)
    elif tab == "drilldown":
        options = g.signal_options()
        signal = url_control(st.selectbox, "Signal", "g_sig", "sig", g.DEFAULT_SIGNAL, options=list(options), labels=options, parse=int, dump=str)
        detail = run_analysis("signal_detail", filters, signal=int(signal))
        debug["params"]["signal"] = int(signal)
        registry_caption("signal_detail")
        if detail.chart_hint.get("unit_flag"):
            st.warning(f"Unit check: {detail.chart_hint['unit_flag']}. The unit that fits the values is {detail.chart_hint.get('fits_unit')}.")
        render_chart("G-C6", detail, charts.signal_detail_chart, debug, "signal_detail", {"signal": int(signal)})
        ranked = g.flapping_components()[:30]
        components = {key: f"{name} ({n} flapping segments)" for key, name, _, n in ranked}
        default = g.default_component()
        component = url_control(st.selectbox, "Component (logbook drill-down)", "g_comp", "comp", default, options=list(components),
                                labels=components, help="Components with the most flapping outage segments in the operational period.")
        debug["params"]["component"] = component
        sequence = run_analysis("component_message_sequence", filters, component=component)
        registry_caption("component_message_sequence")
        render_chart("G-C7", sequence, charts.message_sequence_chart, debug, "component_message_sequence", {"component": component})
    else:
        as_of = url_control(st.date_input, "Watchlist as of", "g_asof", "asof", g.DEFAULT_AS_OF, **DATES)
        debug["params"]["as_of"] = as_of.isoformat()
        watch = run_analysis("signal_watchlist", filters, as_of=as_of, **health)
        registry_caption("signal_watchlist")
        cols = st.columns(4)
        metrics = {m.id: m for m in watch.headline}
        for index, metric_id in enumerate(("G-S6-flagged", "G-S6-assessed", "G-S6-burden-median", "G-S6-stayed")):
            with cols[index]:
                st.metric(WATCH_LABELS[metric_id], kpi_text(metrics[metric_id]), help=metrics[metric_id].label)
        render_chart("G-C8", watch, charts.watchlist_chart, debug, "signal_watchlist", {"as_of": as_of.isoformat(), **health})
        st.subheader("Watchlist")
        render_table("G-T7", table(watch, T7_FIELDS), debug)
        st.caption(f"{plural(metrics['G-S6-first-flags'].value, 'signal')} flagged at least once in the selection; "
                   f"{metrics['G-S6-stayed'].value} of them stayed degraded or dead afterwards. The highest daily alert burden was "
                   f"{metric_text(metrics['G-S6-burden-max'])} of the assessed signals.")
    debug["page_ms"] = round((perf_counter() - started) * 1000, 3)
    render_debug(debug)


def table_rows(result):
    from bettl_analytics.format import display_rows
    return display_rows(result)


main()
