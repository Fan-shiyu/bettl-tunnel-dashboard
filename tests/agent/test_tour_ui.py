"""AG-TOUR-UI: walk the guided tour in the browser: start on Watch now, 6 steps with Next and back once with Back, exit.

On each step: the URL (tour and focus), the outlined element in view, and the banner numbers equal to the function outputs.
Screenshots: prod_output/<round>/screenshots/tour/step-<n>.png. Works against the app with or without the fake agent.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "ui"))

from readiness import settle  # noqa: E402

from bettl_agent.config import OUT  # noqa: E402
from bettl_analytics.catalog.elements import PAGES  # noqa: E402
from prod_app import tour  # noqa: E402

BASE = os.environ.get("PROD_BASE_URL", "http://127.0.0.1:8610")
SHOTS = OUT / "screenshots" / "tour"
RESULTS = OUT / "verification" / "tour_walk.json"


def _check_step(page, n, walk):
    step = tour.steps()[n - 1]
    page_name = PAGES[step["page"]]["url"].lower()
    state = settle(page, 0, page_name=page_name, timeout=300000)
    page.wait_for_function(f"document.body.dataset.prodFocus === '{step['element']}'", timeout=60000)
    outline = page.evaluate("() => document.body.dataset.prodFocusOutline")
    in_view = page.evaluate("() => document.body.dataset.prodFocusInView")
    query = parse_qs(urlparse(page.url).query)
    expected_numbers = tour.numbers(step)
    banner = page.locator(".tour-banner").inner_text()
    record = {"step": n, "url": page.url, "tour": query.get("tour"), "focus": query.get("focus"), "outline": outline, "in_view": in_view,
              "banner": banner, "numbers": state.get("tour", {}).get("numbers"), "expected_numbers": expected_numbers}
    walk.append(record)
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"step-{n}{'-again' if sum(1 for r in walk if r['step'] == n) > 1 else ''}.png"))
    assert query.get("tour") == [str(n)] and query.get("focus") == [step["element"]], record
    assert "solid" in (outline or "") and in_view == "true", record
    assert state["tour"]["step"] == n and state["tour"]["numbers"] == expected_numbers, record
    assert state["tour"]["text"] == tour.text(n) and f"{n} of 6" in banner, record
    for value in expected_numbers.values():
        assert tour.fmt(value) in banner, (value, banner)
    return state


def test_tour_walk(browser, record_property):
    record_property("test_id", "AG-TOUR-UI")
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    walk = []
    try:
        page.goto(f"{BASE}/Watch_now?debug=1", wait_until="domcontentloaded")
        settle(page, 0, page_name="watch_now", timeout=300000)
        page.locator(".st-key-tour-start button").first.click()
        _check_step(page, 1, walk)
        order = [2, 3, "back", 3, 4, 5, 6]
        current = 1
        for move in order:
            if move == "back":
                page.locator(".st-key-tour-back button").first.click()
                current -= 1
            else:
                page.locator(".st-key-tour-next button").first.click()
                current += 1
            _check_step(page, current, walk)
        page.locator(".st-key-tour-exit button").first.click()
        page.wait_for_function("() => !new URLSearchParams(location.search).has('tour')", timeout=60000)
        state = settle(page, 0, page_name="watch_now", timeout=120000)
        exited = "tour" not in state and page.locator(".tour-banner").count() == 0
        walk.append({"step": "exit", "url": page.url, "banner_gone": exited})
        assert exited
    finally:
        RESULTS.parent.mkdir(parents=True, exist_ok=True)
        RESULTS.write_text(json.dumps(walk, indent=1, default=str), encoding="utf-8")
        record_property("observed", json.dumps(walk, default=str)[:4000])
        context.close()
