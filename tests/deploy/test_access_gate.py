"""AG: access code gate of the production app (round 12, D6).

Starts two local apps: one with BETTL_ACCESS_CODE set (port 8641, a random test code made here, not the deployed one) and
one without it (port 8642). Checks that a wrong code is blocked, that the right code opens the requested deep link with its
focus outline and filters, that the noindex tag is added, and that there is no gate without the variable.
Run:  python -m pytest tests/deploy/test_access_gate.py -q
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
from urllib.parse import parse_qs, urlencode, urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "ui"))

import pytest  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from readiness import settle  # noqa: E402

OUT = ROOT / "prod_output" / "round12" / "access"
GATED_PORT, OPEN_PORT = 8641, 8642
CODE = "test-" + secrets.token_urlsafe(12)
DEEP = {"focus": "P2-C2", "from": "2026-09-01", "to": "2026-10-27", "loc": "T.10", "debug": "1"}


def _start(port, code):
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise RuntimeError(f"Port {port} is already in use.")
    env = {k: v for k, v in os.environ.items() if k not in ("BETTL_ACCESS_CODE", "BETTL_DATA_RELEASE")}
    env.update(PYTHONPATH=str(ROOT), EDA_ROUND=env.get("EDA_ROUND", "round9"))
    if code:
        env["BETTL_ACCESS_CODE"] = code
    OUT.mkdir(parents=True, exist_ok=True)
    log = (OUT / f"app_{port}.log").open("w", encoding="utf-8")
    command = [sys.executable, "-m", "streamlit", "run", "prod_app/app.py", f"--server.port={port}", "--server.address=127.0.0.1",
               "--server.headless=true", "--browser.gatherUsageStats=false", "--server.fileWatcherType=none"]
    app = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1) as response:
                if response.status == 200:
                    return app, log
        except Exception:  # noqa: BLE001 - not up yet
            time.sleep(0.5)
    app.kill()
    raise RuntimeError(f"App on port {port} did not start.")


@pytest.fixture(scope="module")
def apps():
    started = [_start(GATED_PORT, CODE), _start(OPEN_PORT, None)]
    yield
    for app, log in started:
        app.terminate()
        try:
            app.wait(timeout=10)
        except subprocess.TimeoutExpired:
            app.kill()
        log.close()


@pytest.fixture(scope="module")
def browser(apps):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


def _page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    return context, context.new_page()


def _submit(page, code):
    page.get_by_label("Access code").fill(code)
    page.get_by_role("button", name="Open dashboard").click()


def test_ag_1_wrong_code_blocked(browser):
    context, page = _page(browser)
    page.goto(f"http://127.0.0.1:{GATED_PORT}/Warnings?{urlencode(DEEP)}", wait_until="domcontentloaded")
    page.get_by_label("Access code").wait_for(timeout=120000)
    _submit(page, CODE + "x")
    page.get_by_text("That access code is not right").wait_for(timeout=60000)
    page.screenshot(path=str(OUT / "AG-1-wrong-code.png"))
    assert page.locator("#debug-json").count() == 0
    assert page.get_by_label("Access code").count() == 1
    robots = page.evaluate("() => document.querySelector('meta[name=\"robots\"]')?.content || null")
    assert robots == "noindex, nofollow"
    context.close()


def test_ag_2_right_code_opens_deep_link(browser):
    context, page = _page(browser)
    page.goto(f"http://127.0.0.1:{GATED_PORT}/Warnings?{urlencode(DEEP)}", wait_until="domcontentloaded")
    page.get_by_label("Access code").wait_for(timeout=120000)
    page.screenshot(path=str(OUT / "AG-2-gate.png"))
    _submit(page, CODE)
    state = settle(page, 0, intended={"date_from": DEEP["from"], "date_to": DEEP["to"], "location": DEEP["loc"]},
                   page_name="warnings", timeout=240000)
    page.wait_for_function("document.body.dataset.prodFocus === 'P2-C2'", timeout=60000)
    outline = page.evaluate("() => document.body.dataset.prodFocusOutline")
    page.screenshot(path=str(OUT / "AG-2-deep-link-focus.png"))
    query = {k: v[0] for k, v in parse_qs(urlparse(page.url).query).items()}
    (OUT / "AG-2-state.json").write_text(json.dumps({"url_path": urlparse(page.url).path, "query": query,
                                                    "focus": state.get("focus"), "filters": state.get("filters"),
                                                    "outline": outline}, indent=1), encoding="utf-8")
    assert urlparse(page.url).path.rstrip("/").endswith("Warnings")
    assert query.get("focus") == "P2-C2" and query.get("loc") == "T.10"
    assert state.get("focus") == "P2-C2" and "solid" in (outline or "")
    assert page.get_by_label("Access code").count() == 0
    # The session stays open: moving to another page in the app needs no second entry.
    page.get_by_role("link", name="Watch now").first.click()
    page.wait_for_function("() => { const e = document.getElementById('debug-json');"
                           " return !!e && JSON.parse(e.textContent).page === 'watch_now'; }", timeout=240000)
    page.screenshot(path=str(OUT / "AG-2-next-page.png"))
    assert page.get_by_label("Access code").count() == 0
    context.close()


def test_ag_3_no_gate_without_variable(browser):
    context, page = _page(browser)
    page.goto(f"http://127.0.0.1:{OPEN_PORT}/Warnings?{urlencode(DEEP)}", wait_until="domcontentloaded")
    state = settle(page, 0, page_name="warnings", timeout=240000)
    page.screenshot(path=str(OUT / "AG-3-no-gate.png"))
    assert state.get("page") == "warnings"
    assert page.get_by_label("Access code").count() == 0
    assert page.evaluate("() => document.querySelector('meta[name=\"robots\"]')") is None
    context.close()
