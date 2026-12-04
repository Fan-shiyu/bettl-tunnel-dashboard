"""EV-EDA-AP1: cold browser load of the Warnings Overview (runs first, right after the harness starts the app)."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from readiness import settle  # noqa: E402
from test_EV_EDA_UI import BASE  # noqa: E402

BUDGET_MS = 5000


def test_cold_load(browser, record_property):
    record_property("test_id", "AP-1")
    record_property("expected", f"Cold browser load of the Warnings Overview at most {BUDGET_MS} ms (readiness reached, excluding the 1-second stability check)")
    loads = []
    for _ in range(3):
        context = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Europe/Amsterdam")
        page = context.new_page()
        started = time.perf_counter()
        page.goto(BASE + "/Warnings?debug=1&tab=overview", wait_until="domcontentloaded")
        state = settle(page, 0, tab="overview", page_name="warnings", timeout=120000)
        loads.append({"load_ms": round((time.perf_counter() - started) * 1000 - 1000, 1), "page_ms": state["page_ms"]})
        context.close()
    record_property("observed", json.dumps({"first_load_ms": loads[0]["load_ms"], "loads": loads}))
    assert loads[0]["load_ms"] <= BUDGET_MS, loads
