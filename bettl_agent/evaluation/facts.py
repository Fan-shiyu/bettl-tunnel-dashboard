"""Expected facts: resolved from registered function outputs at test time (never hard-coded), and found in answer text."""
from __future__ import annotations

import re

from bettl_analytics import Filters
from bettl_analytics.registry import run_analysis


def resolve(fact):
    """The expected value of a fact spec (see questions.yaml)."""
    filters = Filters(**(fact.get("filters") or {}))
    result = run_analysis(fact["fn"], filters, **(fact.get("params") or {}))
    if "metric" in fact:
        value = result.metric(fact["metric"])
    else:
        rows = result.data
        if "where" in fact:
            rows = [r for r in rows if all(r.get(k) == v for k, v in fact["where"].items())]
            row = rows[0]
        elif "min" in fact or "max" in fact:
            key = fact.get("min") or fact.get("max")
            usable = [r for r in rows if r.get(key) is not None]
            row = (min if "min" in fact else max)(usable, key=lambda r: r[key])
        else:
            row = rows[fact.get("row", 0)]
        value = row[fact["col"]]
    if fact.get("unit") == "days" and isinstance(value, (int, float)):
        value = value / 86400
    elif fact.get("unit") == "hours" and isinstance(value, (int, float)):
        value = value / 3600
    elif fact.get("unit") == "minutes" and isinstance(value, (int, float)):
        value = value / 60
    if hasattr(value, "item"):
        value = value.item()
    return value


def numbers_in(text):
    return [float(m.replace(",", "")) for m in re.findall(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])-?\d+(?:\.\d+)?", text or "")]


def found(value, text, kind=None):
    """True when the expected value appears in the text: a name (case-insensitive) or a number at dashboard rounding."""
    if value is None:
        return False
    if kind == "text" or isinstance(value, str):
        return str(value).lower() in (text or "").lower()
    v = float(value)
    candidates = {v, round(v, 1), round(v), round(v, 2)}
    if abs(v) < 1.5:   # fractions such as a rank correlation may be written with two decimals or as a percentage
        candidates |= {round(v * 100, 1), round(v * 100)}
    return any(abs(n - c) <= 0.051 for n in numbers_in(text) for c in candidates)
