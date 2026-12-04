"""Reusable BETTL analysis API, independent of presentation frameworks."""
from .filters import Filters
from .result import AnalysisResult, Column, Metric
from .registry import REGISTRY, run_analysis, list_registry, export_registry, attach_charts
from .queries.topic_a import (
    warnings_kpis, warnings_list, driver_summary, recurrence, recovery_curve,
    incident_drivers, incident_events, incident_sensors, precursors,
    watch_backtest, merge_sensitivity, home_info,
)

from .queries import topic_b  # noqa: F401  (registers the Topic B functions)
from .queries import shared_events  # noqa: F401  (mass events, outage chains, relapses)
from .queries import topic_c  # noqa: F401  (failure landscape)
from .queries import topic_d  # noqa: F401  (pumps and standby assets)
from .queries import topic_f  # noqa: F401  (event replay)
from .queries import topic_g  # noqa: F401  (data health)
from .queries import topic_h  # noqa: F401  (train detection reliability)
from .queries import topic_e  # noqa: F401  (fan health)
from .queries import production  # noqa: F401  (production dashboard: Watch now and Component)

from .charts.topic_a import register_charts
from .charts.topic_b import register_charts as register_topic_b_charts
from .charts.topic_c import register_charts as register_topic_c_charts
from .charts.topic_d import register_charts as register_topic_d_charts
from .charts.topic_f import register_charts as register_topic_f_charts
from .charts.topic_g import register_charts as register_topic_g_charts
from .charts.topic_h import register_charts as register_topic_h_charts
from .charts.topic_e import register_charts as register_topic_e_charts
register_charts()
register_topic_b_charts()
register_topic_c_charts()
register_topic_d_charts()
register_topic_f_charts()
register_topic_g_charts()
register_topic_h_charts()
register_topic_e_charts()
from .charts.production import register_charts as register_production_charts
register_production_charts()
