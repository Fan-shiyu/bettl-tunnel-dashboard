"""EV-AP1-COLDLOAD: cold browser load of the Warnings Overview against a freshly started server.

Usage: python tests/ui/EV-AP1-COLDLOAD.py <app_root> <port> <label> [--warm-visit]
Starts `streamlit run eda_app/app.py` from <app_root>, waits for health, optionally lets the
harness warm-up visit run, then measures three loads, each in a new browser context
(no cache, no cookies), from navigation until AP-2 readiness. Prints JSON.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from readiness import settle  # noqa: E402

root, port, label = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
warm_visit = "--warm-visit" in sys.argv
base = f"http://127.0.0.1:{port}"
started_server = time.perf_counter()
app = subprocess.Popen([sys.executable, "-m", "streamlit", "run", "eda_app/app.py", f"--server.port={port}",
                        "--server.address=127.0.0.1", "--server.headless=true", "--browser.gatherUsageStats=false"],
                       cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base + "/_stcore/health", timeout=1) as response:
                if response.status == 200:
                    break
        except Exception:
            time.sleep(0.2)
    health_s = time.perf_counter() - started_server
    loads = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        if warm_visit:
            context = browser.new_context()
            page = context.new_page()
            page.goto(base + "/?debug=1&warmup=1", wait_until="domcontentloaded")
            settle(page, 0, tab="home", page_name="home", timeout=120000)
            context.close()
        for run in range(3):
            context = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Europe/Amsterdam")
            page = context.new_page()
            begin = time.perf_counter()
            page.goto(base + "/Warnings?debug=1&tab=overview", wait_until="domcontentloaded")
            state = settle(page, 0, tab="overview", page_name="warnings", timeout=120000)
            # settle() includes the mandatory one-second stability check; report it separately.
            total_ms = (time.perf_counter() - begin) * 1000
            loads.append({"run": run + 1, "load_ms_including_1s_stability": round(total_ms, 1),
                          "load_ms": round(total_ms - 1000, 1), "page_ms": state.get("page_ms")})
            context.close()
        browser.close()
    print(json.dumps({"label": label, "warm_visit": warm_visit, "server_health_s": round(health_s, 2), "loads": loads}))
finally:
    app.terminate()
    try:
        app.wait(timeout=10)
    except subprocess.TimeoutExpired:
        app.kill()
