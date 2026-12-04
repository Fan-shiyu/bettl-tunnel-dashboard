"""Grounding check: every number, percentage, duration, date and time in an answer must appear in this turn's tool outputs,
the context block or the system prompt's stated facts, within rounding tolerance and allowing unit conversions
(seconds, minutes, hours and days; fractions and percentages).

Also scrubs em dashes and link-like text (the app builds links itself).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
import json
import re

EM_DASH = "—"
MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8, "september": 9,
          "october": 10, "november": 11, "december": 12, "januari": 1, "februari": 2, "maart": 3, "mei": 5, "juni": 6, "juli": 7,
          "augustus": 8, "oktober": 10, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9,
          "oct": 10, "okt": 10, "nov": 11, "dec": 12}
UNITS = {"hour": "h", "hours": "h", "uur": "h", "h": "h", "day": "d", "days": "d", "dag": "d", "dagen": "d", "minute": "min",
         "minutes": "min", "minuten": "min", "min": "min", "second": "s", "seconds": "s", "seconden": "s", "s": "s", "sec": "s",
         "week": "w", "weeks": "w", "weken": "w", "%": "%", "percent": "%", "procent": "%"}
MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))
DATE_DM = re.compile(rf"\b(\d{{1,2}})\s+({MONTH_RE})\b(?:\s+(\d{{4}}))?", re.I)
DATE_MD = re.compile(rf"\b({MONTH_RE})\s+(\d{{1,2}})\b(?:,?\s+(\d{{4}}))?", re.I)
DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?!\d)")  # also inside timestamps such as 2026-07-08T21:13
TIME = re.compile(r"\b(\d{1,2}):(\d{2})\b")
NUMBER = re.compile(r"(?<![\w.])(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)(?:\s*(%|percent|procent|hours?|uur|h\b|days?|dagen|dag|minutes?|minuten|min\b|seconds?|seconden|sec\b|s\b|weeks?|weken))?", re.I)
LINK = re.compile(r"(https?://\S+|www\.\S+|\[[^\]]+\]\([^)]+\)|(?<!\w)/[A-Z][A-Za-z_]+\?\S*)")


@dataclass
class Grounding:
    ok: bool
    checked: int
    mismatches: list = field(default_factory=list)
    text: str = ""
    scrubbed: list = field(default_factory=list)


def scrub(text):
    """Replace em dashes and remove link-like text. Returns (text, list of what was changed)."""
    changes = []
    if EM_DASH in text:
        changes.append("em dash")
        text = re.sub(r"\s*—\s*", ", ", text)
    if LINK.search(text):
        changes.append("link-like text")
        text = LINK.sub("", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
    return text, changes


# ---------------------------------------------------------------------------------------------------------------- sources
def _walk(value, numbers, dates, times):
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        numbers.add(float(value))
    elif isinstance(value, str):
        _from_text(value, numbers, dates, times)
    elif isinstance(value, dict):
        for k, v in value.items():
            _walk(v, numbers, dates, times)
    elif isinstance(value, (list, tuple, set)):
        for v in value:
            _walk(v, numbers, dates, times)


def _from_text(text, numbers, dates, times):
    for d in _dates(text):
        dates.add(d)
    for m in re.finditer(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})", text):
        times.add((int(m.group(4)), int(m.group(5))))
        # Outputs may hold UTC timestamps while answers use local time (UTC+1 or UTC+2), so the shifted times count too.
        try:
            moment = datetime.fromisoformat(m.group(0)[:16].replace(" ", "T"))
            for shift in (1, 2):
                times.add(((moment.hour + shift) % 24, moment.minute))
        except ValueError:
            pass
    for m in TIME.finditer(text):
        times.add((int(m.group(1)), int(m.group(2))))
    for m in NUMBER.finditer(text):
        try:
            numbers.add(float(m.group(1).replace(",", "")))
        except ValueError:
            pass


def sources(tool_outputs, context_text="", prompt_text=""):
    numbers, dates, times = set(), set(), set()
    for output in tool_outputs:
        if isinstance(output, str):
            try:
                output = json.loads(output)
            except ValueError:
                pass
        _walk(output, numbers, dates, times)
    _from_text(context_text or "", numbers, dates, times)
    _from_text(prompt_text or "", numbers, dates, times)
    for d in list(dates):
        numbers.update({float(d.day), float(d.year)})
    return numbers, dates, times


# ---------------------------------------------------------------------------------------------------------------- answer
def _dates(text):
    found = set()
    for m in DATE_ISO.finditer(text):
        try:
            found.add(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            pass
    for regex, day_group, month_group in ((DATE_DM, 1, 2), (DATE_MD, 2, 1)):
        for m in regex.finditer(text):
            try:
                found.add(date(int(m.group(3) or 2026), MONTHS[m.group(month_group).lower()], int(m.group(day_group))))
            except (ValueError, KeyError):
                pass
    return found


def _variants(candidate, unit):
    c = candidate
    out = {c}
    if unit in ("h", "d", "min", "s", "w"):
        out |= {c / 3600, c / 60, c / 86400, c * 24, c / 24, c * 60, c * 3600, c * 86400, c * 1440, c / 1440, c / 7, c * 7, c / 168, c / 604800}
    if unit == "%" or unit is None:
        out |= {c * 100, c / 100}
    return out


def _tolerance(text_number):
    decimals = len(text_number.split(".")[1]) if "." in text_number else 0
    return 0.5 * 10 ** (-decimals) + 1e-9


def check(answer, tool_outputs, context_text="", prompt_text=""):
    text, changes = scrub(answer or "")
    numbers, dates, times = sources(tool_outputs, context_text, prompt_text)
    mismatches, checked = [], 0
    # List markers ("1. ", "2) ") are structure, not facts.
    remaining = re.sub(r"(?m)^\s*\d{1,2}[.)]\s", " ", text)
    # Dates first (so their day numbers are not checked again as plain numbers).
    for regex in (DATE_ISO, DATE_DM, DATE_MD):
        for m in list(regex.finditer(remaining)):
            for d in _dates(m.group(0)):
                checked += 1
                if d not in dates:
                    mismatches.append({"text": m.group(0), "kind": "date"})
        remaining = regex.sub(" ", remaining)
    for m in list(TIME.finditer(remaining)):
        checked += 1
        if (int(m.group(1)), int(m.group(2))) not in times:
            mismatches.append({"text": m.group(0), "kind": "time"})
    remaining = TIME.sub(" ", remaining)
    for m in NUMBER.finditer(remaining):
        raw = m.group(1).replace(",", "")
        value = float(raw)
        unit = UNITS.get((m.group(2) or "").lower().rstrip(".")) if m.group(2) else None
        checked += 1
        tolerance = _tolerance(raw)
        if any(abs(value - v) <= tolerance for c in numbers for v in _variants(c, unit)):
            continue
        mismatches.append({"text": m.group(0).strip(), "kind": "number", "value": value, "unit": unit})
    return Grounding(ok=not mismatches, checked=checked, mismatches=mismatches, text=text, scrubbed=changes)
