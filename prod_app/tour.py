"""Guided tour: steps from tour.yaml with numbers filled at runtime from registered analysis functions (default filters).

Streamlit-free except banner(), which the Page frame calls when the URL has tour=<step>.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from bettl_analytics import Filters

TOUR_FILE = Path(__file__).with_name("tour.yaml")
EM_DASH = "—"


@lru_cache(maxsize=1)
def steps():
    return yaml.safe_load(TOUR_FILE.read_text(encoding="utf-8"))["steps"]


def value(spec, filters=None):
    """One number from a registered function: a headline metric or a cell, converted and rounded."""
    from bettl_analytics.registry import run_analysis
    result = run_analysis(spec["fn"], filters or Filters(), **(spec.get("params") or {}))
    raw = result.metric(spec["metric"]) if "metric" in spec else result.data[spec.get("row", 0)][spec["col"]]
    if spec.get("unit") == "days":
        raw = raw / 86400
    elif spec.get("unit") == "hours":
        raw = raw / 3600
    decimals = spec.get("decimals", 0)
    return round(float(raw), decimals) if decimals else int(round(float(raw)))


def numbers(step, filters=None):
    return {name: value(spec, filters) for name, spec in (step.get("numbers") or {}).items()}


def fmt(number):
    return f"{number:,.1f}" if isinstance(number, float) else f"{number:,}"


def text(index, filters=None):
    """The filled text of step `index` (1-based)."""
    step = steps()[index - 1]
    nums = numbers(step, filters)
    template = step["text"]
    pair = step.get("require_equal")
    if pair and nums[pair[0]] != nums[pair[1]]:
        template = step["fallback"]
    out = template.format(**{k: fmt(v) for k, v in nums.items()})
    assert EM_DASH not in out, "em dash in a tour text"
    return out


def count():
    return len(steps())
