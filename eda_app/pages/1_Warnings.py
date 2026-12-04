"""Warnings page with URL-addressable exploration views."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from eda_app.warnings import main

main()
