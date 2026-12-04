"""Charts and KPI cards for shown results (built by the app from result ids, never by the model).

Charts use the production chart profile where the builder supports it; otherwise the EDA chart with its scope subtitle
and in-chart source note removed by strip_eda().
"""
from __future__ import annotations

import re

from bettl_analytics.format import fmt_duration, fmt_hours, fmt_number, fmt_pct

# The dashboard's own builders for functions shown on a production page (so agent charts match the dashboard).
DASHBOARD_BUILDERS = {}


def _dashboard_builders():
    if not DASHBOARD_BUILDERS:
        from bettl_analytics.charts import production, topic_a, topic_b, topic_c, topic_d, topic_e, topic_f, topic_g, topic_h
        DASHBOARD_BUILDERS.update({
            "watch_now_items": production.watch_now_chart, "component_timeline": production.component_timeline_chart,
            "warnings_list": topic_a.warning_durations, "driver_summary": topic_a.driver_pareto,
            "headroom_series": topic_b.headroom_chart, "rule_group_detail": topic_b.rule_group_chart, "outage_catalogue": topic_b.outage_timeline,
            "outage_durations": topic_b.duration_histogram, "frequency_impact": topic_c.frequency_impact_chart,
            "failure_heatmap": topic_c.failure_heatmap_chart, "priority_ranking": topic_c.priority_chart,
            "exercise_history": topic_d.exercise_history_chart, "pump_daily": topic_d.pump_daily_chart, "test_current_profile": topic_e.test_profile_chart,
            "event_power": topic_f.power_chart, "event_recovery": topic_f.recovery_chart, "event_unavailable_curve": topic_f.unavailable_curve_chart,
            "monitoring_coverage": topic_g.coverage_chart, "signal_status_by_system": topic_g.signal_status_chart, "signal_detail": topic_g.signal_detail_chart,
            "counter_validation": topic_h.counter_validation_chart, "detection_heatmap": topic_h.detection_heatmap_chart,
            "false_activations": topic_h.false_activations_chart, "passage_view": topic_h.passage_chart, "speed_effect": topic_h.speed_effect_chart,
            "detector_daily_rate": topic_h.detector_daily_chart,
        })
    return DASHBOARD_BUILDERS


def builder_for(function_id):
    from bettl_analytics.registry import REGISTRY
    builders = _dashboard_builders()
    if function_id in builders and callable(builders[function_id]):
        return builders[function_id]
    spec = REGISTRY.get(function_id)
    return spec.chart_functions[0] if spec and spec.chart_functions else None


def strip_eda(figure):
    """Remove the scope subtitle (<sup> or second title line) and any in-chart 'Source:' note from an EDA figure."""
    title = str(figure.layout.title.text or "")
    title = re.split(r"<br>\s*<sup>", title)[0]
    figure.update_layout(title={"text": title})
    figure.layout.annotations = [a for a in figure.layout.annotations if not str(a.text or "").startswith("Source:")]
    return figure


def figure_for(function_id, result):
    builder = builder_for(function_id)
    if builder is None:
        return None
    if getattr(builder, "profiled", False):
        return builder(result, profile="production")
    try:
        return builder(result, profile="production")
    except TypeError:
        return strip_eda(builder(result))


def value_text(value, unit=None):
    if value is None:
        return "Not available"
    if isinstance(value, str):
        return value
    if unit == "seconds":
        return fmt_duration(value)
    if unit in ("hours", "h"):
        return fmt_hours(value)
    if unit == "percent":
        return fmt_pct(value)
    if unit == "days":
        return f"{fmt_number(value, 0 if float(value).is_integer() else 1)} days"
    if isinstance(value, float) and not value.is_integer():
        return fmt_number(value, 1)
    text = f"{int(value):,}"
    return f"{text} {unit}" if unit and unit not in ("count",) else text


def kpi_cards(result, limit=4):
    cards = []
    for metric in result.headline[:limit]:
        cards.append({"label": metric.label, "value": metric.value, "text": value_text(metric.value, metric.unit), "unit": metric.unit})
    return cards
