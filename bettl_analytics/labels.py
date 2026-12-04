"""Plain presentation labels shared by every topic."""
from __future__ import annotations

from functools import lru_cache
import re

SYSTEM_LABELS = {
    "PJA": "Public address and alarm", "SGA": "Fire main",
    "EHA": "Fire alarm panel", "CSA": "Train standstill detection",
    "EKE": "Tube lighting", "JLB": "Smoke exhaust",
    "JLA": "Tunnel ventilation", "Unattributed": "Unattributed",
}
LOCATION_LABELS = {"all": "All locations", "T.00": "Station platform",
                   "T.10": "Tube 1 (west)", "T.20": "Tube 2 (east)",
                   # Round 4: the two drainage pump cellars, offered on the Pumps and standby assets page only.
                   "T.81": "North pump cellar", "T.95": "South pump cellar"}
BASE_LOCATIONS = ("all", "T.00", "T.10", "T.20")
PUMP_PAGE_LOCATIONS = ("all", "T.81", "T.95", "T.10", "T.20")
LEVEL_LABELS = {"IW": "Repair within 36 hours", "expired": "Expired repair period",
                "OAW": "Tube closure required"}
MATCH_LABELS = {"both": "Start and end match", "start_and_end": "Start and end match",
                "start_match": "Start match", "end_match": "End match",
                "none": "Unattributed", "start_only": "Start match", "end_only": "End match"}


@lru_cache(maxsize=None)
def _display_name(text: str) -> str:
    text = re.sub(r"\s*\[[^\]]*\]", "", text)
    text = re.sub(r"\s*\([A-Z]{2,}\d[A-Z0-9_.-]*\)", "", text)
    text = re.sub(r"\*?T\.\d{2}=[A-Z0-9_-]+", "", text)
    text = re.sub(r"\(\s*\)", "", text)
    return text.strip(" -") or "Component"


def display_name(value: object) -> str:
    """Remove source identity suffixes from visible equipment names (cached per distinct name)."""
    return _display_name(str(value or "Unattributed"))


def _display_name_uncached(value: object) -> str:
    """Remove source identity suffixes from visible equipment names."""
    text = str(value or "Unattributed")
    text = re.sub(r"\s*\[[^\]]*\]", "", text)
    text = re.sub(r"\s*\([A-Z]{2,}\d[A-Z0-9_.-]*\)", "", text)
    text = re.sub(r"\*?T\.\d{2}=[A-Z0-9_-]+", "", text)
    text = re.sub(r"\(\s*\)", "", text)
    return text.strip(" -") or "Component"


def system_label(code: object) -> str:
    return SYSTEM_LABELS.get(str(code), "Unlabelled equipment system")


def readable_hours(value: float) -> str:
    from .format import fmt_hours
    return fmt_hours(value)
