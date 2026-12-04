"""P5 Train detection: which detectors miss trains?"""
from __future__ import annotations

import streamlit as st

from bettl_analytics import run_analysis
from bettl_analytics.charts.topic_h import detection_heatmap_chart, false_activations_chart, passage_chart, speed_effect_chart
from bettl_analytics.queries import topic_h as h
from prod_app.components.layout import Page, grid
from prod_app.views._common import kpi

DEFAULT_DETECTOR = "CSA210-CS002"


def detector_choices(filters):
    """(options, default): the detectors in the selected location (U4) and the weakest of them as the default."""
    names = h.detector_options()
    rows = run_analysis("detector_catalogue", filters).data
    inside = {r["tag_code"] for r in rows}
    options = {code: name for code, name in names.items() if code in inside} or names
    rated = [r for r in rows if r.get("rate_pct") is not None and r["tag_code"] in options]
    default = DEFAULT_DETECTOR if DEFAULT_DETECTOR in options else (min(rated, key=lambda r: r["rate_pct"])["tag_code"] if rated else next(iter(options)))
    return options, default


def render():
    p = Page("P5")
    options, default = detector_choices(p.filters)
    requested = st.query_params.get("det")
    note = None
    if requested and requested not in options:
        # The detector in the URL is outside the selected location: fall back to the weakest detector inside and say so.
        st.query_params["det"] = default
        note = (f"{h.detector_options().get(requested, requested)} is not in the selected location; "
                f"showing the weakest detector there, {options[default]}.")
    detector = p.control(st.selectbox, "Detector", "det", "det", default, options=list(options), labels=options)
    if note:
        st.caption(note)
    p.debug["params"]["detector_options"] = len(options)
    p.debug["params"]["detector_note"] = note
    k = run_analysis("detection_kpis", p.filters)
    weakest = k.chart_hint.get("weakest_track")
    p.kpis([kpi("P5-K1", "Detection rate", k, "detection_kpis", "H-K2", unit="percent"),
            kpi("P5-K2", "Unreliable detectors", k, "detection_kpis", "H-K3"),
            kpi("P5-K3", "Reporting off, problem", k, "detection_kpis", "H-K7", value_text=f"{k.metric('H-K7')} of {k.metric('H-K7-of')}"),
            kpi("P5-K4", "Weakest track", k, "detection_kpis", "H-K4", unit="percent", note=f"track {weakest}" if weakest else None)])
    p.chart("P5-C1", run_analysis("detection_heatmap", p.filters), detection_heatmap_chart, "detection_heatmap")
    left, right = grid()
    with left:
        p.chart("P5-C2", run_analysis("speed_effect", p.filters, band_labels="plain"), speed_effect_chart, "speed_effect", {"band_labels": "plain"})
    with right:
        p.chart("P5-C3", run_analysis("false_activations", p.filters, top=10), false_activations_chart, "false_activations", {"top": 10})
    p.chart("P5-C4", run_analysis("passage_view", p.filters, detector=detector), passage_chart, "passage_view", {"detector": detector})
    p.finish()
