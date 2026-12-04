"""Output locations per EDA round. Round 1 outputs are never overwritten by later rounds."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUND = os.environ.get("EDA_ROUND", "round5")
OUT_DIR = ROOT / "eda_output" / ROUND
VERIFY_DIR = OUT_DIR / "verification"
SCREENSHOT_DIR = OUT_DIR / "screenshots"
REPORT_DIR = OUT_DIR / "report"
