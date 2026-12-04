"""AP-1 launcher: warm DuckDB, imports and the result cache, then start Streamlit in this process.

Usage (from the repository root):
    python -m eda_app.serve --server.port 8599
Extra arguments are passed to `streamlit run`. Because the server runs in the same Python
process, the warmed module caches are shared with every browser session. Once the server is
healthy, a local headless browser opens the three pages once (Streamlit's first session in a
process is slow) and the launcher prints "Warm-up visit finished". Set BETTL_WARM_VISIT=0 to skip it.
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
WARM_PAGES = ("/?debug=1", "/Warnings?debug=1&tab=overview", "/Silent_outages?debug=1&tab=overview", "/Failure_landscape?debug=1&tab=overview", "/Data_health?debug=1&tab=overview", "/Train_detection?debug=1&tab=overview", "/Fan_health?debug=1&tab=overview")


def _port(arguments):
    for index, argument in enumerate(arguments):
        if argument.startswith("--server.port="):
            return int(argument.split("=", 1)[1])
        if argument == "--server.port" and index + 1 < len(arguments):
            return int(arguments[index + 1])
    return 8501


def _warm_visit(port):
    """Open each page once on this machine only, after the server reports healthy."""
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
            page = browser.new_page()
            for path in WARM_PAGES:
                page.goto(base + path, wait_until="domcontentloaded")
                page.wait_for_selector("#debug-json", state="attached", timeout=120000)
            browser.close()
        print("Warm-up visit finished.", flush=True)
    except Exception as error:  # the app works without the visit; only the first load is slower
        print(f"Warm-up visit skipped: {error}", flush=True)


def main():
    started = perf_counter()
    import plotly.graph_objects  # noqa: F401  (heavy first import, done before the first session)
    from bettl_analytics.warmup import warm
    from bettl_analytics.queries.topic_b import WARM_CALLS
    from bettl_analytics.queries.topic_c import WARM_CALLS as C_CALLS
    from bettl_analytics.queries.shared_events import WARM_CALLS as SHARED_CALLS
    from bettl_analytics.queries.topic_d import WARM_CALLS as D_CALLS
    from bettl_analytics.queries.topic_f import WARM_CALLS as F_CALLS
    from bettl_analytics.queries.topic_g import WARM_CALLS as G_CALLS
    from bettl_analytics.queries.topic_h import WARM_CALLS as H_CALLS
    from bettl_analytics.queries.topic_e import WARM_CALLS as E_CALLS
    WARM_CALLS = [*WARM_CALLS, *SHARED_CALLS, *C_CALLS, *D_CALLS, *F_CALLS, *G_CALLS, *H_CALLS, *E_CALLS]
    timings = warm(extra_calls=WARM_CALLS)
    # Build and serialise the default figures once: Plotly loads its validators lazily on first use.
    import plotly.io as pio
    from bettl_analytics import Filters, REGISTRY, run_analysis
    from bettl_analytics.warmup import DEFAULT_CALLS
    for function_id, kwargs in [*DEFAULT_CALLS, *WARM_CALLS]:
        for chart in REGISTRY[function_id].chart_functions:
            pio.to_json(chart(run_analysis(function_id, Filters(), **kwargs)))
    import eda_app.failure_landscape  # noqa: F401
    import eda_app.silent_outages  # noqa: F401
    import eda_app.warnings  # noqa: F401
    os.environ["BETTL_WARMED"] = "1"  # the app skips its own background warm-up in this process
    print(f"Warm-up finished in {(perf_counter() - started):.1f} s ({len(timings)} steps).", flush=True)
    arguments = sys.argv[1:]
    if not any(a.startswith("--server.address") for a in arguments):
        arguments.append("--server.address=127.0.0.1")  # local default; the committed config.toml has no address (cloud)
    if os.environ.get("BETTL_WARM_VISIT", "1") != "0":
        threading.Thread(target=_warm_visit, args=(_port(arguments),), name="bettl-warm-visit", daemon=True).start()
    from streamlit.web import cli
    sys.argv = ["streamlit", "run", str(ROOT / "eda_app" / "app.py"), *arguments]
    sys.exit(cli.main())


if __name__ == "__main__":
    main()
