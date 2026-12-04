"""Fan health page (Topic E). Every number comes from a registered analysis function in bettl_analytics."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from bettl_analytics import AnalysisResult, run_analysis  # noqa: E402
from bettl_analytics.charts import topic_e as charts  # noqa: E402
from bettl_analytics.format import metric_text  # noqa: E402
from bettl_analytics.queries import topic_e as e  # noqa: E402  (registers the Topic E functions)
from bettl_analytics.registry import REGISTRY  # noqa: E402
from bettl_analytics.result import Column  # noqa: E402
from eda_app.components.state import (debug_state, registry_caption, render_chart, render_debug, render_table, sidebar,  # noqa: E402
                                      tab_switcher, url_control)

if not REGISTRY["fan_fingerprint"].chart_functions:
    charts.register_charts()

TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Watchlist"}
DIRECTIONS = {"both": "Both directions", "clockwise": "Clockwise", "anticlockwise": "Anticlockwise"}
RUN_TYPES = {"all": "All run types", "automatic test": "Automatic test", "manual exercise": "Manual exercise",
             "night operation": "Night operation", "operational": "Operational demand"}
BOOL = dict(parse=lambda raw: {"0": False, "1": True}[raw], dump=lambda value: "1" if value else "0")
DATES = dict(parse=date.fromisoformat, dump=lambda value: value.isoformat(), format="YYYY-MM-DD",
             min_value=date(2026, 6, 1), max_value=date(2026, 10, 27))
KPI_IDS = ("E-K1", "E-K2", "E-K3", "E-K4", "E-K5", "E-K6")
KPI_LABELS = {"E-K1": "Fans with a fingerprint", "E-K2": "Running hours analysed", "E-K3": "Peer outliers", "E-K4": "Start success rate",
              "E-K5": "Mismatch minutes", "E-K6": "Fans with current drift"}

T1_FIELDS = ["fan", "fan_group", "runs", "valid_runs", "running_hours", "steady_cw_a", "steady_acw_a", "start_peak_a", "nominal_a",
             "ratio_nominal", "peer_z", "drift_a_per_30d", "status"]
T2_FIELDS = ["fan", "commanded", "attempts", "successful_attempts", "attempt_success_pct", "successful", "failures", "success_pct", "median_response_s"]
T3_FIELDS = ["fan", "type", "minutes", "stretches", "first_local", "last_local"]
T4_FIELDS = ["fan", "direction", "current_a", "current_minutes", "peer_z", "test_outcome", "minutes_to_outcome"]
T5_FIELDS = ["fan", "reason", "direction", "value", "unit", "since"]
T6_FIELDS = ["fan", "reason", "direction", "alert_date", "followed", "event", "lead_days", "hit_rate_pct", "base_rate_pct", "lift"]
S3_FIELDS = ["fan", "clockwise_a", "anticlockwise_a", "difference_a", "runs_cw", "runs_acw"]
LABEL_FIX = {"current_minutes": "Minutes with current", "runs_cw": "Runs clockwise", "runs_acw": "Runs anticlockwise", "unit": "Unit",
             "hit_rate_pct": "Hit rate", "base_rate_pct": "Base rate", "lift": "Lift"}


def kpi_text(metric):
    if metric.unit == "hours" and metric.value is not None:
        return f"{metric.value:,.1f} hours"
    if metric.value == 1 and metric.unit and metric.unit.endswith("s") and metric.unit not in ("seconds", "hours"):
        return f"1 {metric.unit[:-1]}"
    return metric_text(metric)


def table(result, fields, rows=None):
    """A copy of the result limited to the visible fields (codes stay in the data, not on screen)."""
    columns = [c for c in result.columns if c.name in fields]
    for name in fields:
        if name not in {c.name for c in columns} and any(name in r for r in (rows if rows is not None else result.data)):
            columns.append(Column(name=name, label_en=LABEL_FIX.get(name, name.replace("_", " ").capitalize()), format="number"))
    columns = [c.model_copy(update={"label_en": LABEL_FIX.get(c.name, c.label_en)}) for c in columns]
    columns.sort(key=lambda c: fields.index(c.name))
    return AnalysisResult(id=result.id, title=result.title, columns=columns, data=result.data if rows is None else rows, chart_hint=result.chart_hint)


def plain(id_, rows, labels):
    names = list(labels)
    return AnalysisResult(id=id_, title=id_, data=rows, columns=[Column(name=n, label_en=labels[n], format="number") for n in names])


def metrics_row(result, ids, labels=None, per_row=4):
    metrics = {m.id: m for m in result.headline}
    width = min(len(ids), per_row)
    columns = st.columns(width)
    for index, metric_id in enumerate(ids):
        metric = metrics[metric_id]
        if index and index % width == 0:
            columns = st.columns(width)
        with columns[index % width]:
            st.metric((labels or {}).get(metric_id, metric.label), kpi_text(metric), help=metric.label)


def _controls():
    columns = st.columns([2.4, 2.0, 2.2])
    with columns[0]:
        direction = url_control(st.segmented_control, "Direction", "e_dir", "dir", "both", options=list(DIRECTIONS), labels=DIRECTIONS,
                                selection_mode="single", help="Rotation direction of the fan runs. The outer fans (1 and 16) turn in one direction only.")
    with columns[1]:
        run_type = url_control(st.selectbox, "Run type", "e_rtype", "rtype", "all", options=list(RUN_TYPES), labels=RUN_TYPES,
                               help="Run types come from Pumps and standby assets (automatic test, manual exercise, night operation, operational demand). "
                                    "Used here as a filter only.")
    with columns[2]:
        st.caption("Periods normally left out")
        mass = url_control(st.checkbox, "Include system-wide events", "e_mass", "mass", False, **BOOL,
                           help="Include runs, commands and mismatches that start during a system-wide event (for example a power loss). Off by default.")
        maintenance = url_control(st.checkbox, "Include maintenance mode", "e_maint", "maint", False, **BOOL,
                                  help="Include runs, commands and mismatches that start while the tube is in maintenance mode. Off by default.")
    return direction or "both", run_type or "all", bool(mass), bool(maintenance)


def _overview(filters, flags, debug, kpis):
    metrics_row(kpis, KPI_IDS, KPI_LABELS, per_row=3)
    hint = kpis.chart_hint
    metrics = {m.id: m for m in kpis.headline}
    st.caption(f"{metrics['E-K1'].value} of {metrics['E-K1-expected'].value} fans in scope have at least one run with a steady current"
               + (f"; without one: {', '.join(hint['no_fingerprint'])}" if hint["no_fingerprint"] else "") + ". "
               f"Running hours: {kpi_text(metrics['E-K2-operational'])} outside automatic tests and {kpi_text(metrics['E-K2-test'])} in automatic tests, "
               f"over {metrics['E-K2-runs'].value:,} runs ({metrics['E-K2-valid'].value:,} with a steady current). "
               f"Start success: {metrics['E-K4-attempts-successful'].value:,} of {metrics['E-K4-attempts'].value:,} start attempts "
               f"(per command {metrics['E-K4-successful'].value:,} of {metrics['E-K4-commanded'].value:,}, {kpi_text(metrics['E-K4-per-command'])}). "
               "Drift and peer outliers are indicative.")
    with st.expander("About these numbers"):
        registry_caption("fan_kpis")
    finger = run_analysis("fan_fingerprint", filters, **flags)
    registry_caption("fan_fingerprint")
    render_chart("E-C1", finger, charts.fingerprint_chart, debug, "fan_fingerprint", flags)
    for caveat in finger.caveats:
        st.caption(caveat)
    heat = run_analysis("fan_operation_heatmap", filters, **flags)
    registry_caption("fan_operation_heatmap")
    render_chart("E-C2", heat, charts.operation_heatmap_chart, debug, "fan_operation_heatmap", flags)
    share = {m.id: m for m in heat.headline}
    st.caption(f"Night-operation fans ({', '.join(heat.chart_hint['night_fans'])}, from Pumps and standby assets) account for "
               f"{metric_text(share['R-E06-share'])} of the operational running minutes in this selection.")
    st.subheader("Fan health card catalogue (all fans)")
    render_table("E-T1", table(finger, T1_FIELDS), debug)
    st.caption("Steady current per direction in A; the start peak is an approximation (highest current in the first running minute). "
               "Nominal current is the setting from the setpoint snapshots; the ratio divides the steady current by it. Peer deviation is the "
               "largest robust z score over the fan's directions.")


def _patterns(filters, flags, debug):
    mass_flags = {"include_mass": flags["include_mass"], "include_maintenance": flags["include_maintenance"]}
    asym = run_analysis("direction_asymmetry", filters, run_type=flags["run_type"], **mass_flags)
    registry_caption("direction_asymmetry")
    render_chart("E-C3", asym, charts.direction_chart, debug, "direction_asymmetry", {"run_type": flags["run_type"], **mass_flags})
    metrics_row(asym, ("E-S3-pairs", "E-S3-median-diff", "E-S3-higher-cw", "E-S3-p"),
                {"E-S3-pairs": "Fans with both directions", "E-S3-median-diff": "Median difference", "E-S3-higher-cw": "Higher clockwise",
                 "E-S3-p": "Wilcoxon p-value"})
    scatter = run_analysis("start_peak_scatter", filters, **flags)
    registry_caption("start_peak_scatter")
    render_chart("E-C4", scatter, charts.start_peak_chart, debug, "start_peak_scatter", flags)
    triggers = run_analysis("operation_triggers", filters, **mass_flags)
    registry_caption("operation_triggers")
    render_chart("E-C5", triggers, charts.operation_triggers_chart, debug, "operation_triggers", mass_flags)
    metrics_row(triggers, ("E-S5-median-running", "E-S5-median-other", "E-S5-effect", "E-S5-night-share"),
                {"E-S5-median-running": "Temperature, running", "E-S5-median-other": "Temperature, not running",
                 "E-S5-effect": "Chance running is warmer", "E-S5-night-share": "Share in night window"})
    for caveat in triggers.caveats:
        st.caption(caveat)
    starts = run_analysis("start_reliability", filters, **mass_flags)
    registry_caption("start_reliability")
    render_chart("E-C6", starts, charts.start_reliability_chart, debug, "start_reliability", mass_flags)
    st.subheader("Start reliability")
    render_table("E-T2", table(starts, T2_FIELDS), debug)
    st.caption("Start attempt (proposal): repeated start commands to the same fan within 60 minutes of the first form one attempt, so an operator "
               "retrying counts once; the headline rate is per attempt, the per-command rate is shown next to it. Sensitivity for 15 and 120 minutes "
               "is in the cut-offs section below.")
    st.caption(f"Response tolerance (proposal): {starts.chart_hint['tolerance_basis']}")
    mismatch = run_analysis("fan_mismatches", filters, **mass_flags)
    registry_caption("fan_mismatches")
    st.subheader("Mismatches between running state and current")
    metrics_row(mismatch, ("E-K5", "E-T3-running-no-current", "E-T3-current-no-running", "E-T3-fans"),
                {"E-K5": "Mismatch minutes", "E-T3-running-no-current": "Running, no current", "E-T3-current-no-running": "Current, not running",
                 "E-T3-fans": "Fans affected"})
    render_table("E-T3", table(mismatch, T3_FIELDS), debug)
    with st.expander("How the cut-offs were chosen (proposals) and how sensitive the results are"):
        cutoffs = run_analysis("fan_cutoffs", filters, **mass_flags)
        registry_caption("fan_cutoffs")
        render_table("E-S1", table(cutoffs, ["variant", "cutoff", "unit", "basis"]), debug)
        hint = cutoffs.chart_hint
        render_table("E-S1-IDLE", plain("E-S1-IDLE", hint["idle_sensitivity"], {"variant": "Idle threshold", "minutes_above": "Minutes above the threshold"}), debug)
        render_table("E-S1-TOL", plain("E-S1-TOL", hint["tolerance_sensitivity"], {"variant": "Response tolerance", "successful": "Successful starts", "commanded": "Commanded starts"}), debug)
        render_table("E-S1-ATT", plain("E-S1-ATT", starts.chart_hint["attempt_sensitivity"], {"variant": "Attempt window", "attempts": "Start attempts",
                                                                                          "successful_attempts": "Successful attempts", "success_pct": "Success rate (%)"}), debug)
        render_table("E-S1-MIS", plain("E-S1-MIS", hint["mismatch_sensitivity"], {"variant": "Minimum mismatch length", "stretches": "Stretches", "minutes": "Minutes"}), debug)
        render_table("E-S1-OUT", plain("E-S1-OUT", hint["outlier_sensitivity"], {"variant": "Outlier band", "fans": "Peer outlier fans"}), debug)
        st.caption("Command vocabulary found in the logbook (messages are used as categories only):")
        render_table("E-VOCAB", plain("E-VOCAB", starts.chart_hint["vocabulary"], {"command": "Logbook command", "class": "Class", "label_en": "Meaning",
                                                                                    "count": "Count", "counted": "Counted as a start"}), debug)


def _drilldown(filters, flags, debug):
    options = e.fan_options()
    columns = st.columns([1.4, 2.6])
    with columns[0]:
        fan = url_control(st.selectbox, "Fan", "e_fan", "fan", e.DEFAULT_FAN, options=list(options), labels=options,
                          help="The fan to inspect. Tube 1 fan 2 failed the 1 October test.")
    runs = e.run_options(fan)
    default = e.default_run(fan)
    if st.query_params.get("run") is not None and st.query_params.get("run") not in runs:
        # A run of the previously selected fan: fall back to this fan's default run without a warning.
        del st.query_params["run"]
    with columns[1]:
        if runs:
            run = url_control(st.selectbox, "Run", f"e_run_{fan}", "run", default, options=list(runs), labels=runs,
                              help="One logged run of this fan, or its 1 October automatic test run.")
        else:
            run = None
            st.caption("This fan has no logged runs and no 1 October test run.")
    debug["params"].update({"fan": fan, "run": run})
    if run:
        profile = run_analysis("fan_run_profile", filters, fan=fan, run=run)
        registry_caption("fan_run_profile")
        render_chart("E-C7", profile, charts.run_profile_chart, debug, "fan_run_profile", {"fan": fan, "run": run})
        for caveat in profile.caveats:
            st.caption(caveat)
    history = run_analysis("fan_current_history", filters, fan=fan, **flags)
    registry_caption("fan_current_history")
    render_chart("E-C8", history, charts.current_history_chart, debug, "fan_current_history", {"fan": fan, **flags})


def _early(filters, flags, debug):
    as_of = url_control(st.date_input, "Watchlist as of", "e_asof", "asof", e.DEFAULT_AS_OF, **DATES)
    debug["params"]["as_of"] = as_of.isoformat()
    params = {"run_type": flags["run_type"], "include_mass": flags["include_mass"], "include_maintenance": flags["include_maintenance"]}
    watch = run_analysis("fan_watchlist", filters, as_of=as_of, **params)
    registry_caption("fan_watchlist")
    metrics_row(watch, ("E-T5-fans", "E-T5-outlier", "E-T5-drift", "E-T5-starts"),
                {"E-T5-fans": "Fans flagged", "E-T5-outlier": "Peer outlier flags", "E-T5-drift": "Drift flags", "E-T5-starts": "Start failure flags"})
    render_chart("E-C9", watch, charts.watchlist_chart, debug, "fan_watchlist", {"as_of": as_of.isoformat(), **params})
    st.subheader("Watchlist")
    render_table("E-T5", table(watch, T5_FIELDS), debug)
    test = run_analysis("test_current_profile", filters, direction=flags["direction"])
    registry_caption("test_current_profile")
    render_chart("E-C10", test, charts.test_profile_chart, debug, "test_current_profile", {"direction": flags["direction"]})
    st.subheader("1 October test: current per fan")
    render_table("E-T4", table(test, T4_FIELDS), debug)
    backtest = run_analysis("fan_backtest", filters, **params)
    registry_caption("fan_backtest")
    st.subheader("Backtest: did flags come before problems?")
    metrics_row(backtest, ("E-S6-alerts", "E-S6-hit-rate", "E-S6-base-rate", "E-S6-lift"),
                {"E-S6-alerts": "Alerts", "E-S6-hit-rate": "Hit rate", "E-S6-base-rate": "Base rate", "E-S6-lift": "Lift"})
    render_table("E-T6", table(backtest, T6_FIELDS), debug)
    for caveat in backtest.caveats:
        st.caption(caveat)


def main():
    started = perf_counter()
    st.set_page_config(page_title="BETTL | Fan health", layout="wide")
    filters = sidebar(page="fan_health")
    tab = tab_switcher(TABS, key="e_tab", title="Fan health view")
    debug = debug_state("fan_health", tab, filters)
    st.title("Fan health: do the tunnel fans run as they should?")
    st.caption("Each tube has 16 jet fans that push air along the tunnel in either direction. A fan run is one logged running state of one fan. "
               "While a fan runs, its motor current (the electricity the motor draws, in amperes) is measured once per minute. This page compares "
               "each fan's current with its peers and its own history, checks whether commanded starts succeed, finds moments where the logged "
               "state and the current disagree, compares the fans during the automatic test of 1 October 2026, and looks at when fans run "
               "outside tests. The data is thin, so results show their sample size and early-warning results are indicative.")
    direction, run_type, mass, maintenance = _controls()
    flags = {"direction": direction, "run_type": run_type, "include_mass": mass, "include_maintenance": maintenance}
    debug["params"] = dict(flags)
    kpis = run_analysis("fan_kpis", filters, **flags)
    debug["kpis"] = [{"id": metric.id, "value": metric.value} for metric in kpis.headline]
    st.caption(kpis.chart_hint["scope_caption"])
    if tab == "overview":
        _overview(filters, flags, debug, kpis)
    elif tab == "patterns":
        _patterns(filters, flags, debug)
    elif tab == "drilldown":
        _drilldown(filters, flags, debug)
    else:
        _early(filters, flags, debug)
    debug["page_ms"] = round((perf_counter() - started) * 1000, 3)
    render_debug(debug)


main()
