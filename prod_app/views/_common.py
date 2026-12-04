"""Shared helpers for production pages: KPI items from registered function results and value formatting."""
from __future__ import annotations

from bettl_analytics.format import fmt_duration, fmt_hours, fmt_number, fmt_pct


def text(value, unit=None):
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
        return f"{fmt_number(value, 0)} days"
    if isinstance(value, float) and not value.is_integer():
        return fmt_number(value, 1)
    return f"{int(value):,}"


def kpi(element_id, label, result, function_id, metric_id, params=None, unit=None, note=None, value_text=None):
    """One KPI item for Page.kpis: the value comes from the function's headline metric."""
    metric = next((m for m in result.headline if m.id == metric_id), None)
    value = metric.value if metric else None
    assert len(label) <= 25, label
    return {"id": element_id, "label": label, "function": function_id, "metric": metric_id, "params": params or {},
            "value": value, "text": value_text or text(value, unit or (metric.unit if metric else None)), "note": note}
