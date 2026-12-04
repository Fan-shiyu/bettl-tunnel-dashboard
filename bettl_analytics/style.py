"""Stable chart colours, scope captions and local-time presentation."""
from __future__ import annotations

from contextlib import contextmanager
import contextvars
from datetime import datetime
from zoneinfo import ZoneInfo

from .labels import LOCATION_LABELS

# CP-11: every system code has its own fixed colour from an extended colour-blind-safe palette:
# Okabe-Ito first (the round 1 systems keep their colours), then Paul Tol muted, light, vibrant and dark.
# Grey is reserved for Other and Unattributed.
OKABE_ITO = ("#D55E00", "#0072B2", "#E69F00", "#009E73", "#F0E442", "#CC79A7", "#56B4E9")
TOL_MUTED = ("#CC6677", "#332288", "#882255", "#117733", "#44AA99", "#88CCEE", "#999933", "#DDCC77", "#AA4499")
TOL_EXTRA = ("#EE8866", "#77AADD", "#225555", "#FFAABB", "#663333", "#BBCC33", "#666633", "#222255", "#EE3377",
             "#5B3A29", "#AA3377", "#AAAA00", "#44BB99", "#225522")
GREY = "#999999"
SYSTEM_ORDER = ("PJA", "SGA", "EHA", "CSA", "EKE", "JLB", "JLA",
                "EKC", "EKB", "SCA", "SMC", "JPA", "ZAB", "EWG", "EFB", "PHZ",
                "CTA", "CUA", "EUE", "XZK", "EWF", "PZA", "EWD", "EWC", "ZKA", "BI", "OA", "BUISMODE", "KETENTEST", "ZHC")
SYSTEM_COLORS = {code: color for code, color in zip(SYSTEM_ORDER, OKABE_ITO + TOL_MUTED + TOL_EXTRA)}
SYSTEM_COLORS.update({"Unattributed": GREY, "Other": "#A8B3C2"})
assert len(set(SYSTEM_COLORS[c] for c in SYSTEM_ORDER)) == len(SYSTEM_ORDER), "system colours must be unique"
# CP-11e: display corrections (the foundation stays unchanged). ProRail confirmed wind speed is m/s (the data label mm/s
# is an error) and fire pump speed is in Hz.
UNIT_DISPLAY = {"mm/s": "m/s"}


def unit_display(unit: object, name: object = None) -> str:
    """Display unit with the documented corrections: wind speed m/s instead of mm/s, fire pump speed Hz."""
    text = str(name or "").lower()
    if "fire pump" in text and "speed" in text:
        return "Hz"
    return UNIT_DISPLAY.get(str(unit), str(unit)) if unit is not None else ""


# SP-1: charts are transparent so they show the dashboard background; gridlines are a subtle grey.
TRANSPARENT = "rgba(0,0,0,0)"
GRID_COLOR = "#D5DCE5"
AXIS_COLOR = "#B8C2CE"
PLOT_LAYOUT = {"paper_bgcolor": TRANSPARENT, "plot_bgcolor": TRANSPARENT}
AXIS_STYLE = {"gridcolor": GRID_COLOR, "linecolor": AXIS_COLOR, "zerolinecolor": GRID_COLOR}
EMPTY_MESSAGE ="No warnings in this period. Try a wider date range or a lower minimum duration."
LOCAL_TIMEZONE = "Europe/Amsterdam"

# Chart profiles: "eda" (default, the evidence app) keeps the scope subtitle and the in-chart source note;
# "production" keeps only the takeaway title, caps the height and uses a compact legend.
CHART_PROFILES = ("eda", "production")
PRODUCTION_MAX_HEIGHT = 500
PRODUCTION_TIMELINE_MAX_HEIGHT = 600
_CHART_PROFILE = contextvars.ContextVar("bettl_chart_profile", default="eda")


def current_profile() -> str:
    return _CHART_PROFILE.get()


@contextmanager
def chart_profile(name: str):
    """Build charts inside this block with the given profile ("eda" or "production")."""
    if name not in CHART_PROFILES:
        raise ValueError(f"Unknown chart profile: {name}")
    token = _CHART_PROFILE.set(name)
    try:
        yield
    finally:
        _CHART_PROFILE.reset(token)


def system_color(code: object) -> str:
    return SYSTEM_COLORS.get(str(code), GREY)


def local_time(value: object) -> str:
    if value is None:
        return ""
    date = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if date.tzinfo is None:
        date = date.replace(tzinfo=ZoneInfo("UTC"))
    return date.astimezone(ZoneInfo(LOCAL_TIMEZONE)).isoformat()


def scope_caption(result) -> str:
    filters = result.provenance.get("filters", {})
    if isinstance(filters, str):
        import json
        filters = json.loads(filters)
    location = LOCATION_LABELS.get(filters.get("location", "all"), "All locations")
    phase = "Commissioning included" if filters.get("include_commissioning") else "Operational period"
    return (f"{filters.get('date_from', '2026-06-08')} to {filters.get('date_to', '2026-10-27')} | "
            f"{location} | Minimum {filters.get('min_duration_s', 60):,} seconds | {phase} | Local time")


def source_note(result) -> str:
    if result.chart_hint.get("source_note"):
        return result.chart_hint["source_note"]
    filters = result.provenance.get("filters", {})
    if isinstance(filters, str):
        import json
        filters = json.loads(filters)
    def date_text(value):
        date = datetime.fromisoformat(str(value))
        return f"{date.day} {date.strftime('%B %Y')}"
    start = date_text(filters.get("date_from", "2026-06-08"))
    end = date_text(filters.get("date_to", "2026-10-27"))
    return f"Source: BETTL control-system logbook (cleaned), {start} to {end}"
