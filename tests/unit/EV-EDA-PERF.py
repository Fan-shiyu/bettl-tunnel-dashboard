"""EV-EDA-PERF: measure one function in a fresh Python process."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bettl_analytics import Filters, run_analysis

timings = []
for run in range(3):
    started = time.perf_counter()
    result = run_analysis(sys.argv[1], Filters())
    timings.append((time.perf_counter() - started) * 1000)
print(json.dumps({"runs_ms": timings, "n": result.n}))
