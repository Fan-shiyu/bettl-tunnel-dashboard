"""Production app launcher: warm the analysis caches for the production defaults, then start Streamlit in this process.

Usage (from the repository root):  python -m prod_app.serve --server.port 8610
Once the server is healthy, a local headless browser opens every page once (the first session in a process is slow)
and the launcher prints "Warm-up visit finished". Set BETTL_WARM_VISIT=0 to skip it.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import urllib.request
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
WARM_PAGES = ("/Watch_now", "/Warnings", "/Safety_margin", "/Standby_assets", "/Train_detection", "/Event_replay",
              "/Failures_and_priorities", "/Data_health", "/Component", "/Ask", "/Methods")
WARM_CALLS = [("watch_now_kpis", {}), ("watch_now_items", {}), ("warnings_kpis", {}), ("warnings_list", {}), ("driver_summary", {}),
              ("safety_margin_kpis", {}), ("headroom_series", {"only_dipped": True}), ("rule_group_detail", {}),
              ("outage_catalogue", {"outage_type": "silent", "top": 20}), ("standby_kpis", {}), ("exercise_history", {"asset_group": "all"}),
              ("pump_daily", {}), ("test_current_profile", {}), ("detection_kpis", {}), ("detection_heatmap", {}),
              ("speed_effect", {"band_labels": "plain"}), ("false_activations", {"top": 10}), ("passage_view", {}), ("event_kpis", {}),
              ("event_unavailable_curve", {}), ("event_power", {"panels": "frequency,voltage"}), ("event_recovery", {}),
              ("resilience_checklist", {}), ("failure_kpis", {}), ("frequency_impact", {}), ("failure_heatmap", {}),
              ("priority_ranking", {"lens": "margin", "mark_repeat": True}), ("priority_ranking", {"lens": "warning", "mark_repeat": True}),
              ("signal_health_kpis", {}), ("signal_status_by_system", {}), ("monitoring_coverage", {}), ("issue_register", {}),
              ("component_profile", {}), ("component_timeline", {}), ("outage_durations", {}), ("counter_validation", {})]


def _port(arguments):
    for index, argument in enumerate(arguments):
        if argument.startswith("--server.port="):
            return int(argument.split("=", 1)[1])
        if argument == "--server.port" and index + 1 < len(arguments):
            return int(arguments[index + 1])
    return 8610


def _warm_visit(port):
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(600):
            try:
                with urllib.request.urlopen(base + "/_stcore/health", timeout=1) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(0.2)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            for path in WARM_PAGES:
                page.goto(base + path + "?debug=1", wait_until="domcontentloaded")
                page.wait_for_selector("#debug-json", state="attached", timeout=180000)
            browser.close()
        print("Warm-up visit finished.", flush=True)
    except Exception as error:
        print(f"Warm-up visit skipped: {error}", flush=True)


def main():
    started = perf_counter()
    import plotly.graph_objects  # noqa: F401
    import bettl_analytics  # noqa: F401
    from bettl_analytics.warmup import warm
    from bettl_analytics.queries import production
    timings = warm(extra_calls=WARM_CALLS)
    production.component_options()
    print(f"Warm-up finished in {perf_counter() - started:.1f} s ({len(timings)} steps).", flush=True)
    os.environ["BETTL_WARMED"] = "1"
    port = _port(sys.argv[1:])
    if os.environ.get("BETTL_WARM_VISIT", "1") != "0":
        threading.Thread(target=_warm_visit, args=(port,), daemon=True).start()
    from streamlit.web import cli as stcli
    arguments = sys.argv[1:]
    if not any(a.startswith("--server.address") for a in arguments):
        arguments.append("--server.address=127.0.0.1")  # local default; the committed config.toml has no address (cloud)
    sys.argv = ["streamlit", "run", str(ROOT / "prod_app" / "app.py"), *arguments]
    stcli.main()


if __name__ == "__main__":
    main()
