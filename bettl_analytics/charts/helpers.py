"""Canonical source-record fingerprints for chart verification."""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime


def data_fingerprint(records: list[dict]) -> str:
    """Hash records after rounding floats and sorting rows by all columns."""
    def normalize(value):
        if isinstance(value, float):
            return round(value, 6) if math.isfinite(value) else None
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        if isinstance(value, dict):
            return {key: normalize(value[key]) for key in sorted(value)}
        if isinstance(value, (tuple, list)):
            return [normalize(item) for item in value]
        return value
    rows = [normalize(row) for row in records]
    columns = sorted({key for row in rows for key in row})
    rows.sort(key=lambda row: tuple(json.dumps(row.get(key), sort_keys=True, ensure_ascii=False) for key in columns))
    text = json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


fingerprint = data_fingerprint


def series_colors(figure) -> list[tuple[str, str]]:
    """(series name, colour) for every visible legend series of a Plotly figure (CP-11a)."""
    out = []
    for trace in figure.data:
        if trace.visible is False or trace.showlegend is False or not trace.name:
            continue
        color = None
        marker = getattr(trace, "marker", None)
        if marker is not None and isinstance(marker.color, str):
            color = marker.color
        line = getattr(trace, "line", None)
        if color is None and line is not None and isinstance(line.color, str):
            color = line.color
        fill = getattr(trace, "fillcolor", None)
        if color is None and isinstance(fill, str):
            color = fill
        if color is not None:
            out.append((trace.name, color.upper()))
    return out


def duplicate_colors(figure) -> list[tuple[str, list[str]]]:
    """Colours shared by two or more differently named visible series in one figure; empty when the check passes."""
    by = {}
    for name, color in series_colors(figure):
        by.setdefault(color, set()).add(name)
    return sorted((color, sorted(names)) for color, names in by.items() if len(names) > 1)
