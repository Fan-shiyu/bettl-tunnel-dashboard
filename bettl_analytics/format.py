"""Readable presentation of analysis values for app tables, captions and the report (AP-3).

Pure functions; no Streamlit. Rules: numbers with at most 2 decimals, shares as
percentages with 1 decimal, timestamps to the minute in local time, durations as text.
"""
from __future__ import annotations

from datetime import date, datetime
import math
import re
from zoneinfo import ZoneInfo

from .labels import LEVEL_LABELS, LOCATION_LABELS, MATCH_LABELS, display_name

LOCAL = ZoneInfo("Europe/Amsterdam")
LABEL_TYPES = {"system_code": "System", "object_class": "Component type", "family_group": "State group", "warning_level": "Warning level"}
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def fmt_number(value, decimals=2):
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "Not available"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(round(float(value))):,}"
    text = f"{float(value):,.{decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def fmt_pct(value):
    return "Not available" if value is None else f"{float(value):.1f}%"


def fmt_ts(value):
    """Local timestamp to the minute, for datetimes or ISO strings."""
    if value is None or value == "":
        return "Not available"
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        return value.isoformat()
    else:
        text = str(value)
        if not _ISO.match(text):
            return text
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is not None:
        moment = moment.astimezone(LOCAL)
    return moment.strftime("%Y-%m-%d %H:%M")


def fmt_duration(seconds):
    """'12 seconds', '3 minutes', '18.4 hours', '20.0 days'."""
    if seconds is None:
        return "Not available"
    seconds = float(seconds)
    if seconds < 60:
        value = round(seconds)
        return f"{value} second{'s' if value != 1 else ''}"
    if seconds < 3600:
        value = round(seconds / 60)
        return f"{value} minute{'s' if value != 1 else ''}"
    if seconds < 86400:
        return f"{seconds / 3600:.1f} hours"
    return f"{seconds / 86400:,.1f} days"


def fmt_hours(hours):
    return fmt_duration(None if hours is None else float(hours) * 3600)


def fmt_days(days):
    return fmt_duration(None if days is None else float(days) * 86400)


def fmt_offset(seconds):
    """Signed offset of an event against a reference: negative means before."""
    if seconds is None:
        return "Not available"
    if abs(seconds) < 1:
        return "at the same second"
    return f"{fmt_duration(abs(seconds))} {'before' if seconds < 0 else 'after'}"


def fmt_p(value):
    """p-values and q-values: two decimals, 'below 0.01' for small values."""
    if value is None:
        return "Not available"
    return "below 0.01" if float(value) < 0.01 else f"{float(value):.2f}"


def metric_text(metric):
    """KPI value as readable text, following the metric unit."""
    value = metric.value
    if value is None:
        return "Not available"
    if metric.unit == "hours":
        return fmt_hours(value)
    if metric.unit == "seconds":
        return fmt_duration(value)
    if metric.unit in ("percent", "%"):
        return fmt_pct(value)
    if isinstance(value, (int, float)):
        unit = metric.unit
        if unit and value == 1 and " " not in unit and unit.endswith("s") and len(unit) > 2:
            unit = unit[:-1]
        return f"{fmt_number(value)} {unit}" if unit else fmt_number(value)
    return str(value)


FORMATTERS = {"pvalue": fmt_p, "number": fmt_number, "pct": fmt_pct, "timestamp": fmt_ts, "duration_s": fmt_duration,
              "duration_h": fmt_hours, "duration_d": fmt_days, "offset_s": fmt_offset}


def infer_format(name, unit=None):
    """Format kind for a column name used across topics."""
    if name in {"p", "q"}:
        return "pvalue"
    if name.endswith("_pct") or unit == "percent":
        return "pct"
    if name.endswith(("_local", "_utc")) or name in {"start", "end", "as_of"}:
        return "timestamp"
    if name == "offset_s":
        return "offset_s"
    if name.endswith("_h") or name == "hours" or unit == "hours":
        return "duration_h"
    if name.endswith("_s") and name not in {"min_duration_s"}:
        return "duration_s"
    if name.endswith("_days") and name not in {"window_days", "baseline_days"}:
        return "duration_d"
    return "number"


def format_value(value, kind="number", name=""):
    if value is None:
        return "Not available"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, str):
        if name == "label_type":
            return LABEL_TYPES.get(value, value.replace("_", " ").capitalize())
        if kind == "timestamp" or _ISO.match(value):
            return fmt_ts(value)
        if "name" in name:
            value = display_name(value)
        return LEVEL_LABELS.get(value, MATCH_LABELS.get(value, LOCATION_LABELS.get(value, value)))
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    if isinstance(value, (datetime, date)):
        return fmt_ts(value)
    if isinstance(value, (int, float)):
        return FORMATTERS.get(kind, fmt_number)(value)
    return str(value)


HIDDEN = {"system_code", "driver_system_code", "indicators", "start_utc", "end_utc", "raw_value"}


def display_rows(result, fields=None, labels=None):
    """Visible table rows: chosen fields, plain labels and readable values."""
    columns = {column.name: column for column in result.columns}
    names = list(fields) if fields else [name for name in columns if not (name.endswith("_id") or name.endswith("object_key") or name in HIDDEN)]
    if not names and result.data:
        names = [name for name in result.data[0] if not name.endswith("_id") and name not in HIDDEN]
    header = {}
    for name in names:
        column = columns.get(name)
        header[name] = (labels or {}).get(name) or (column.label_en if column else name.replace("_", " ").capitalize())
    rows = []
    for record in result.data:
        row = {}
        for name in names:
            column = columns.get(name)
            kind = (column.format if column and column.format in FORMATTERS else None) or infer_format(name, column.unit if column else None)
            row[header[name]] = format_value(record.get(name), kind, name)
        rows.append(row)
    return rows


_DECIMALS = re.compile(r"\d\.\d{3,}")
_SECONDS = re.compile(r"\d{2}:\d{2}:\d{2}|\.\d{6}")


def formatting_violations(text):
    """Values with more than 2 decimals, or with seconds or microseconds."""
    return [m.group(0) for m in _DECIMALS.finditer(text)] + [m.group(0) for m in _SECONDS.finditer(text)]
