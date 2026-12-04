"""Home page for the read-only local BETTL exploration tool."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st

from bettl_analytics import run_analysis
from eda_app.components.state import debug_state, render_debug, render_table, sidebar
from eda_app.components.warm import start_warmup

st.set_page_config(page_title="BETTL | Home", layout="wide")
start_warmup()
filters = sidebar()
debug = debug_state("home", "home", filters)
glossary = run_analysis("home_info", filters)
coverage = glossary.chart_hint
st.title("Best tunnel: explore warning patterns")
st.markdown("Explore safety warnings from the Best railway tunnel. Start with **Warnings** to see duration, candidate drivers and early-warning evidence.")
st.info("A driver is a component whose state changed when a warning started or ended. Timing alone does not establish a cause.")
st.subheader("What the data covers")
st.write(f"Operational period: {coverage['period']}.")
st.write("Sources: " + ", ".join(coverage["sources"]) + ".")
st.subheader("Known gaps")
for gap in coverage["known_gaps"]:
    st.write(gap)
st.write("Missing readings do not prove normal equipment operation.")
st.subheader("How to explore")
st.write("Set the date range, location and minimum duration in the sidebar. Each chart shows the active scope and source.")
st.write(coverage["filter_help"])
_query = {"debug": "1"} if st.query_params.get("debug") == "1" else {}
st.page_link("pages/1_Warnings.py", label="Open Warnings", query_params=_query)
st.page_link("pages/2_Silent_outages.py", label="Open Silent outages", query_params=_query)
st.page_link("pages/3_Failure_landscape.py", label="Open Failure landscape", query_params=_query)
st.page_link("pages/4_Pumps_and_standby_assets.py", label="Open Pumps and standby assets", query_params=_query)
st.page_link("pages/5_Event_replay.py", label="Open Event replay", query_params=_query)
st.page_link("pages/6_Data_health.py", label="Open Data health", query_params=_query)
st.page_link("pages/7_Train_detection.py", label="Open Train detection", query_params=_query)
st.page_link("pages/8_Fan_health.py", label="Open Fan health", query_params=_query)
st.subheader("Glossary")
shown = {}
for definition in glossary.data:
    if definition["label_type"] == "warning_level" or definition["label_en"].lower() == "availability indicator":
        shown.setdefault(definition["label_en"], definition["explanation_en"])  # one caption per term
for label, explanation in shown.items():
    st.caption(f"{label}: {explanation}")
render_table("HOME-GLOSSARY", glossary, debug)
render_debug(debug)
