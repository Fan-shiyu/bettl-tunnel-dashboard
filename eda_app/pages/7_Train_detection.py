"""Train detection page (Topic H). Every number comes from a registered analysis function in bettl_analytics."""
from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from bettl_analytics import AnalysisResult, run_analysis  # noqa: E402
from bettl_analytics.charts import topic_h as charts  # noqa: E402
from bettl_analytics.format import metric_text  # noqa: E402
from bettl_analytics.queries import topic_h as h  # noqa: E402  (registers the Topic H functions)
from bettl_analytics.registry import REGISTRY  # noqa: E402
from bettl_analytics.result import Column  # noqa: E402
from eda_app.components import state  # noqa: E402
from eda_app.components.state import (debug_state, registry_caption, render_chart, render_debug, render_table, sidebar,  # noqa: E402
                                      tab_switcher, url_control)

if not REGISTRY["detection_heatmap"].chart_functions:
    charts.register_charts()

# The page has no warning minimum-duration control. Until merge note 2 adds "train_detection" to HIDDEN_DURATION_PAGES,
# the sidebar is drawn in the same no-slider mode as the Data health page.
SIDEBAR_PAGE = "train_detection" if "train_detection" in state.HIDDEN_DURATION_PAGES else "data_health"
TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Early warning"}
TRACKS = {"all": "All tracks", "AB": "Track AB", "BB": "Track BB", "CB": "Track CB", "DB": "Track DB"}
SPEEDS = {"all": "All speeds", "slow": "Slow", "medium": "Medium", "fast": "Fast"}
BOOL = dict(parse=lambda raw: {"0": False, "1": True}[raw], dump=lambda value: "1" if value else "0")
DATES = dict(parse=date.fromisoformat, dump=lambda value: value.isoformat(), format="YYYY-MM-DD",
             min_value=date(2026, 6, 22), max_value=date(2026, 10, 27))
KPI_IDS = ("H-K1", "H-K2", "H-K3", "H-K4", "H-K5", "H-K6")
KPI_LABELS = {"H-K1": "Checks analysed", "H-K2": "Overall detection rate", "H-K3": "Unreliable detectors", "H-K4": "Weakest track",
              "H-K5": "False activations per 1,000 checks", "H-K6": "Detectors with a reliability drop"}

T1_FIELDS = ["detector", "checks", "hits", "misses", "rate_pct", "ci_low_pct", "ci_high_pct", "false_per_1000",
             "fast_minus_slow_pct", "fault_reporting_off", "status"]
T2_FIELDS = ["track", "detectors", "checks", "rate_pct", "weakest_detector", "weakest_rate_pct", "rate_slow_pct", "rate_medium_pct", "rate_fast_pct"]
T4_FIELDS = ["detector", "our_misses", "counter_increase", "ratio", "false_activations", "false_counter_increase"]
T5_FIELDS = ["detector", "rate_7d_pct", "baseline_pct", "drop_pct", "checks_7d", "flagged_since"]
T6_FIELDS = ["detector", "first_drop", "next_event", "event_kind", "lead_days", "followed"]


def table(result, fields, rows=None):
    """A copy of the result limited to the visible fields (codes stay in the data, not on screen)."""
    columns = [c for c in result.columns if c.name in fields]
    columns.sort(key=lambda c: fields.index(c.name))
    return AnalysisResult(id=result.id, title=result.title, columns=columns, data=result.data if rows is None else rows, chart_hint=result.chart_hint)


def plain(id_, rows, labels, formats=None):
    formats = formats or {}
    return AnalysisResult(id=id_, title=id_, data=rows,
                          columns=[Column(name=n, label_en=labels[n], format=formats.get(n, "number")) for n in labels])


def kpi_text(metric):
    if metric.value == 1 and metric.unit and metric.unit.endswith("s") and metric.unit not in ("seconds", "hours"):
        return f"1 {metric.unit[:-1]}"
    return metric_text(metric)


def _window_ok(raw):
    try:
        datetime.fromisoformat(raw)
        return True
    except (TypeError, ValueError):
        return False


def _controls():
    columns = st.columns([3.4, 2.6])
    with columns[0]:
        track = url_control(st.segmented_control, "Track", "h_track", "track", "all", options=list(TRACKS), labels=TRACKS, selection_mode="single",
                            help="A track is one railway line through the tunnel: AB and BB run in tube 1 (west), CB and DB in tube 2 (east).")
    with columns[1]:
        speed = url_control(st.segmented_control, "Speed band", "h_speed", "speed", "all", options=list(SPEEDS), labels=SPEEDS, selection_mode="single",
                            help="Passage speed bands from the data (valleys of the speed distribution). Applies to the overview numbers.")
    unav = url_control(st.checkbox, "Include unavailable periods", "h_unav", "unav", False, **BOOL,
                       help="Also count checks while the detector was logged unavailable, during system-wide events or in maintenance "
                            "mode. Off by default.")
    return track or "all", speed or "all", bool(unav)


def _as_of_from_url():
    raw = st.query_params.get("asof")
    try:
        value = date.fromisoformat(raw) if raw else h.DEFAULT_AS_OF
    except ValueError:
        value = h.DEFAULT_AS_OF
    return value


def _kpis(kpis):
    metrics = {m.id: m for m in kpis.headline}
    columns = st.columns(3)
    for index, metric_id in enumerate(KPI_IDS):
        metric = metrics[metric_id]
        label = KPI_LABELS[metric_id]
        value = kpi_text(metric)
        if metric_id == "H-K4" and kpis.chart_hint.get("weakest_track"):
            value = f"{kpis.chart_hint['weakest_track']}: {metric_text(metric)}"
        with columns[index % 3]:
            st.metric(label, value, help=metric.label)
    lo, hi = metrics["H-K2-ci-low"], metrics["H-K2-ci-high"]
    st.caption(f"Overall rate 95% interval: {metric_text(lo)} to {metric_text(hi)}. Unreliable means below the track's robust lower band "
               "(track median minus 3.5 robust deviations), at least 1 percentage point below the track median, with at least 50 checks; these "
               "cut-offs are proposals. False activations are counted per 1,000 checks of all speeds. The drop count uses the "
               f"watchlist as of {kpis.chart_hint['as_of']} (Early warning tab).")


def main():
    started = perf_counter()
    st.set_page_config(page_title="BETTL | Train detection", layout="wide")
    filters = sidebar(page=SIDEBAR_PAGE)
    tab = tab_switcher(TABS, key="h_tab", title="Train detection view")
    debug = debug_state("train_detection", tab, filters)
    st.title("Train detection: how reliably do the detectors see passing trains?")
    st.caption("Train detectors are ultrasonic sensors on the tunnel wall, about one every 38 metres, 19 per track (Given). When a train passes, "
               "each detector along its track should fire in turn. Without train numbers, a detector is checked whenever both of its neighbours "
               "fired in order: then a train passed it, and it should have fired too (a hit), otherwise it is a miss. The detection rate is hits "
               "divided by checks. Fault messages, outages and configuration belong to Failure landscape, Silent outages and Data health.")
    track, speed, unav = _controls()
    base_params = {"track": track, "include_unavailable": unav}
    debug["params"] = {"track": track, "speed": speed, "include_unavailable": unav}
    as_of = _as_of_from_url()
    kpis = run_analysis("detection_kpis", filters, speed=speed, as_of=as_of, **base_params)
    debug["kpis"] = [{"id": metric.id, "value": metric.value} for metric in kpis.headline]
    st.caption(kpis.chart_hint["scope_caption"])
    if tab == "overview":
        _kpis(kpis)
        with st.expander("About these numbers"):
            registry_caption("detection_kpis")
        heat = run_analysis("detection_heatmap", filters, speed=speed, **base_params)
        registry_caption("detection_heatmap")
        render_chart("H-C1", heat, charts.detection_heatmap_chart, debug, "detection_heatmap", {"speed": speed, **base_params})
        weekly = run_analysis("detection_weekly", filters, speed=speed, **base_params)
        registry_caption("detection_weekly")
        render_chart("H-C2", weekly, charts.detection_weekly_chart, debug, "detection_weekly", {"speed": speed, **base_params})
        st.subheader("Track summary")
        summary = run_analysis("track_summary", filters, speed=speed, **base_params)
        registry_caption("track_summary")
        render_table("H-T2", table(summary, T2_FIELDS), debug)
        st.subheader("Detector reliability catalogue")
        catalogue = run_analysis("detector_catalogue", filters, speed=speed, **base_params)
        registry_caption("detector_catalogue")
        render_table("H-T1", table(catalogue, T1_FIELDS), debug)
        st.caption("Fault reporting switched off is a reference flag from Data health (the detector's fault limit is set to 99).")
        with st.expander("Flag sensitivity (proposal: 3.5 robust deviations, 1 point below the track median, at least 50 checks)"):
            render_table("H-S2", plain("H-S2", catalogue.chart_hint["sensitivity"],
                                       {"k": "Robust deviations", "min_checks": "Minimum checks", "gap_pct": "Minimum gap (percentage points)",
                                        "unreliable": "Unreliable detectors"}), debug)
        with st.expander("How the checks are built (neighbour window and tolerance, proposals)"):
            build = run_analysis("check_construction", filters)
            registry_caption("check_construction")
            st.caption(build.title)
            render_table("H-S1", plain("H-S1", build.data, {"variant": "Variant", "window_lo_s": "Window, lowest lag (s)", "window_hi_s": "Window, highest lag (s)",
                                                           "tolerance_s": "Tolerance (s)", "checks": "Checks", "rate_pct": "Detection rate (%)"},
                                       {"variant": "text"}), debug)
            st.caption(f"Speed bands: {build.chart_hint['speed_bands']}")
    elif tab == "patterns":
        speed_result = run_analysis("speed_effect", filters, **base_params)
        registry_caption("speed_effect")
        render_chart("H-C3", speed_result, charts.speed_effect_chart, debug, "speed_effect", base_params)
        logit = speed_result.chart_hint.get("logit")
        if logit:
            st.caption(f"Logistic regression within detectors (indicative): odds of a hit change by a factor {logit['odds_ratio_per_10kmh']:.3f} "
                       f"per 10 km/h faster (95% interval {logit['ci_low']:.3f} to {logit['ci_high']:.3f}; {logit['n_checks']:,} checks, "
                       f"{logit['detectors']} detectors). Below 1 means faster trains are missed more.")
        for caveat in speed_result.caveats:
            st.caption(caveat)
        st.subheader("Speed bands")
        render_table("H-T3", plain("H-T3", speed_result.chart_hint["bands"],
                                   {"band": "Speed band", "speed_range": "Speed range", "checks": "Checks", "rate_pct": "Detection rate (%)",
                                    "median_speed_kmh": "Median speed (km/h)"}, {"band": "text", "speed_range": "text"}), debug)
        render_table("H-S3", plain("H-S3", speed_result.chart_hint["chi_square"],
                                   {"track": "Track", "statistic": "Chi-square statistic", "dof": "Degrees of freedom", "p_value": "p-value", "n": "Checks"},
                                   {"track": "text", "p_value": "pvalue"}), debug)
        validation = run_analysis("counter_validation", filters, **base_params)
        registry_caption("counter_validation")
        render_chart("H-C4", validation, charts.counter_validation_chart, debug, "counter_validation", base_params)
        st.subheader("Validation against the missed-detection counter")
        render_table("H-T4", table(validation, T4_FIELDS), debug)
        false = run_analysis("false_activations", filters, **base_params)
        registry_caption("false_activations")
        render_chart("H-C5", false, charts.false_activations_chart, debug, "false_activations", base_params)
        with st.expander("False activations per hour of day (local)"):
            render_table("H-S6", plain("H-S6", false.chart_hint["by_hour"], {"hour": "Hour of day (local)", "false_activations": "False activations"},
                                       {"hour": "integer"}), debug)
    elif tab == "drilldown":
        options = h.detector_options()
        default = h.default_detector()
        detector = url_control(st.selectbox, "Detector", "h_det", "det", default, options=list(options), labels=options,
                               help="Default: the detector with the lowest detection rate among those with at least 50 checks.")
        default_win = h.default_window(detector)
        window = url_control(st.text_input, "Half hour starting at (local time, YYYY-MM-DDTHH:MM)", "h_win", "win", default_win,
                             valid=_window_ok, help="Default: the busiest weekday hour of this detector's track.")
        debug["params"].update({"detector": detector, "window_start": window})
        passage = run_analysis("passage_view", filters, detector=detector, window_start=window, include_unavailable=unav)
        registry_caption("passage_view")
        render_chart("H-C6", passage, charts.passage_chart, debug, "passage_view",
                     {"detector": detector, "window_start": window, "include_unavailable": unav})
        daily = run_analysis("detector_daily_rate", filters, detector=detector, include_unavailable=unav)
        registry_caption("detector_daily_rate")
        render_chart("H-C7", daily, charts.detector_daily_chart, debug, "detector_daily_rate", {"detector": detector, "include_unavailable": unav})
    else:
        as_of = url_control(st.date_input, "Watchlist as of", "h_asof", "asof", h.DEFAULT_AS_OF, **DATES)
        debug["params"]["as_of"] = as_of.isoformat()
        watch = run_analysis("reliability_watchlist", filters, as_of=as_of, **base_params)
        registry_caption("reliability_watchlist")
        metrics = {m.id: m for m in watch.headline}
        cols = st.columns(2)
        for index, metric_id in enumerate(("H-T5-flagged", "H-T5-assessed")):
            with cols[index]:
                st.metric(metrics[metric_id].label, kpi_text(metrics[metric_id]))
        render_chart("H-C8", watch, charts.watchlist_chart, debug, "reliability_watchlist", {"as_of": as_of.isoformat(), **base_params})
        st.subheader("Watchlist")
        render_table("H-T5", table(watch, T5_FIELDS), debug)
        backtest = run_analysis("reliability_backtest", filters, **base_params)
        registry_caption("reliability_backtest")
        bm = {m.id: m for m in backtest.headline}
        cols = st.columns(4)
        short = {"H-S5-hit-rate": "Hit rate", "H-S5-base-rate": "Base rate", "H-S5-lift": "Lift", "H-S5-lead-median": "Median lead time"}
        for index, metric_id in enumerate(short):
            with cols[index]:
                st.metric(short[metric_id], kpi_text(bm[metric_id]), help=bm[metric_id].label)
        render_chart("H-C9", backtest, charts.backtest_chart, debug, "reliability_backtest", base_params)
        st.subheader("Backtest")
        render_table("H-T6", table(backtest, T6_FIELDS), debug)
        st.caption(f"Alert burden: median {metric_text(bm['H-S5-burden-median'])} of the assessed detectors flagged per day (highest "
                   f"{metric_text(bm['H-S5-burden-max'])}); {bm['H-S5-flagged-days'].value:,} flagged out of {bm['H-S5-evaluated-days'].value:,} "
                   "evaluated detector-days. Failures come from Failure landscape and outages from Silent outages (reference only).")
        for caveat in backtest.caveats:
            st.caption(caveat)
        with st.expander("Backtest sensitivity (robust deviations and floor, proposals)"):
            render_table("H-S5", plain("H-S5", backtest.chart_hint["sensitivity"],
                                       {"k": "Robust deviations", "floor_pct": "Floor (percentage points)", "flagged_days": "Flagged detector-days",
                                        "detectors": "Detectors flagged", "hit_rate_pct": "Hit rate (%)", "base_rate_pct": "Base rate (%)",
                                        "lift": "Lift", "burden_median_pct": "Alert burden, median (%)"}), debug)
    debug["page_ms"] = round((perf_counter() - started) * 1000, 3)
    render_debug(debug)


main()
