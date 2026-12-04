"""EV-S-SMOKE: prod_app on the serving package renders all 11 pages without errors and with the same KPI values as on
the full foundation. The serving app runs on port 8620 (stage/app, installed package), the reference app on 8621
(stage/full, full foundation); round 11 uses 8610, so nothing collides. Readiness follows the house rule: wait for the
Streamlit rerun to finish and the debug JSON to settle before reading numbers.
"""
from __future__ import annotations

import json
import os

import pytest

from deploy import budgets, common

SERVING_PORT = int(os.environ.get("SERVING_PORT", "8620"))
FULL_PORT = int(os.environ.get("SERVING_FULL_PORT", "8621"))
OUT = common.OUT / "verification" / "smoke"


@pytest.fixture(scope="module")
def apps():
    if not (common.STAGE_APP / ".serving_manifest.json").exists():
        pytest.skip("serving package not installed in stage/app (run deploy/equality.py run-serving first)")
    OUT.mkdir(parents=True, exist_ok=True)
    budgets.BUDGET_DIR.mkdir(parents=True, exist_ok=True)
    serving = budgets.start_app(common.STAGE_APP, SERVING_PORT, budgets.app_env(common.STAGE_APP))
    full_env = common.stage_env(common.STAGE_FULL, "full", {"BETTL_AGENT_FAKE": str(budgets.PLANS), "AGENT_ROUND": "serving_budget"})
    full = budgets.start_app(common.make_full_stage(), FULL_PORT, full_env)
    try:
        budgets.wait_health(SERVING_PORT)
        budgets.wait_health(FULL_PORT)
        yield {"serving": f"http://127.0.0.1:{SERVING_PORT}", "full": f"http://127.0.0.1:{FULL_PORT}"}
    finally:
        budgets.stop_app(serving)
        budgets.stop_app(full)


def _states(base, browser):
    page = browser.new_context(viewport={"width": 1440, "height": 1000}).new_page()
    out = {}
    for path in budgets.PAGES:
        state, errors = budgets.visit(page, base, path)
        out[path] = {"errors": errors, "kpis": {k["id"]: k["value"] for k in state.get("kpis", [])},
                     "charts": {c["id"]: [c["row_count"], c["data_fingerprint"]] for c in state.get("charts", [])},
                     "page": state.get("page")}
    page.context.close()
    return out


def test_smoke_pages_and_kpis(apps):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        serving = _states(apps["serving"], browser)
        full = _states(apps["full"], browser)
        browser.close()
    comparison = {}
    for path in budgets.PAGES:
        s, f = serving[path], full[path]
        comparison[path] = {"errors_serving": s["errors"], "kpis_equal": s["kpis"] == f["kpis"], "charts_equal": s["charts"] == f["charts"],
                            "kpis": len(s["kpis"]), "charts": len(s["charts"]),
                            "kpi_differences": {k: [f["kpis"].get(k), v] for k, v in s["kpis"].items() if f["kpis"].get(k) != v}}
    (OUT / "smoke.json").write_text(json.dumps({"serving": serving, "full": full, "comparison": comparison}, indent=1, default=str), encoding="utf-8")
    assert all(c["errors_serving"] == 0 for c in comparison.values()), comparison
    assert all(c["kpis_equal"] for c in comparison.values()), {k: v["kpi_differences"] for k, v in comparison.items() if not v["kpis_equal"]}
    assert sum(c["kpis"] for c in comparison.values()) >= 30
