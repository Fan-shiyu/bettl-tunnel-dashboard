"""AP-1: warm the DuckDB connection and the result cache for the default views.

Called once per server process (from the app, in a background thread) and by the
test harness. Pure analytics code; no Streamlit.
"""
from __future__ import annotations

from time import perf_counter

from .db import get_connection
from .filters import Filters
from .registry import REGISTRY, run_analysis

# Default views first (what a first visitor sees), then the heavy drill-down and early-warning functions.
DEFAULT_CALLS = [
    ("warnings_list", {}), ("warnings_kpis", {}), ("home_info", {}),
    ("driver_summary", {"pareto": "hours"}), ("recurrence", {}),
    ("incident_drivers", {}), ("incident_events", {"window": "60m"}), ("incident_sensors", {"window": "60m"}),
    ("recovery_curve", {"show_systems": True}), ("precursors", {}), ("watch_backtest", {}),
]


def warm(extra_calls=()):
    """Run the default calls once; return per-call timings in milliseconds."""
    timings = {}
    started = perf_counter()
    get_connection()
    timings["connection"] = (perf_counter() - started) * 1000
    filters = Filters()
    for function_id, kwargs in [*DEFAULT_CALLS, *extra_calls]:
        if function_id not in REGISTRY:
            continue
        begin = perf_counter()
        run_analysis(function_id, filters, **kwargs)
        timings[function_id] = (perf_counter() - begin) * 1000
    return timings
