"""Failure landscape page."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from eda_app.failure_landscape import main  # noqa: E402

main()
