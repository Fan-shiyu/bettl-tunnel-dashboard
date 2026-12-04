"""EV-EDA-UI-B: Silent outages page browser states B-UI-1 to B-UI-9."""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from readiness import read_debug, settle  # noqa: E402
from test_EV_EDA_UI import BASE, OUT, ROOT, chart_screenshot, full_screenshot  # noqa: E402

from bettl_analytics import Filters, run_analysis  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint  # noqa: E402

PAGE = "silent_outages"
TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Early warning"}
# B-UI-1 to B-UI-9 keep their round 2 definition: outage segments with mass events included (URL chain=0, mass=1).
ROUND2 = {"chain": "0", "mass": "1"}
DEFAULT_PARAMS = {"systems": [], "outage_type": "all", "min_outage": "auto", "include_limited": False, "chain": False, "include_mass": True}
ROUND3_DEFAULTS = {**DEFAULT_PARAMS, "chain": True, "include_mass": False}


def navigate(page, query=None, tab="overview", params=None, round2=True):
    url = BASE + "/Silent_outages?" + urlencode({"debug": "1", "tab": tab, **(ROUND2 if round2 else {}), **(query or {})})
    page.goto(url, wait_until="domcontentloaded")
    return settle(page, 0, tab=tab, page_name=PAGE, params=params, timeout=90000)


def common(state):
    params = state["params"]
    return {"systems": params["systems"] or None, "outage_type": params["outage_type"],
            "min_outage": params["min_outage"], "include_limited": params["include_limited"],
            "chain": params.get("chain", True), "include_mass": params.get("include_mass", False)}


def validate(page, state):
    """KPIs, chart row counts and data fingerprints in the debug JSON equal the analysis functions."""
    filters = Filters(**state["filters"])
    expected = {m.id: m.value for m in run_analysis("outage_kpis", filters, **common(state)).headline}
    actual = {m["id"]: m["value"] for m in state["kpis"]}
    assert actual == expected, (actual, expected)
    for chart in state["charts"]:
        parameters = dict(chart.get("parameters", {}))
        result = run_analysis(chart["function_id"], filters, **parameters)
        assert chart["row_count"] == len(result.data), chart["id"]
        assert chart["data_fingerprint"] == data_fingerprint(result.data), chart["id"]
        title = page.locator('[data-testid="stPlotlyChart"] .gtitle').filter(has_text=chart["title"][:60])
        title.first.wait_for(state="visible", timeout=15000)
    text = page.locator("body").inner_text()
    assert "Traceback" not in text and "StreamlitAPIException" not in text
    return {"kpis": actual, "charts": {c["id"]: c["row_count"] for c in state["charts"]}}


def button_group(page, text, group=None):
    groups = page.locator('[data-testid="stButtonGroup"]')
    scope = groups.nth(group) if group is not None else groups
    return scope.get_by_text(text, exact=True).first


def act(page, action, tab=None, params=None, intended=None):
    before = read_debug(page)
    action()
    return settle(page, before["run_counter"], intended, tab=tab or before["tab"], page_name=PAGE, params=params, timeout=90000)


def plot_y(page, chart_index=0):
    return page.locator('[data-testid="stPlotlyChart"] .js-plotly-plot').nth(chart_index).evaluate(
        "element => element.data.flatMap(trace => Array.from(trace.y || []).filter(value => value !== null))")


def type_date(page, label, text):
    field = page.get_by_label(label, exact=True)
    field.click()
    if field.evaluate("element => element.tagName.toLowerCase()") == "input":
        field.fill(text)
        field.press("Enter")
        return
    for segment_type, value in zip(("year", "month", "day"), text.split("-")):
        segment = field.locator(f'[data-type="{segment_type}"]')
        segment.click()
        for _ in range(4):
            if not any(character.isdigit() for character in segment.inner_text()):
                break
            segment.press("Delete")
        segment.press_sequentially(value, delay=100)
    field.locator('[data-type="day"]').press("Enter")
    page.locator("h1").first.click()  # blur the date field on whichever page this is


def capture(page, directory, name, screenshots):
    path = directory / f"{name}.png"
    full_screenshot(page, path)
    screenshots.append(str(path.relative_to(ROOT)))
    for index, chart in enumerate(page.locator('[data-testid="stPlotlyChart"]').all()):
        path = directory / f"{name}-chart-{index + 1}.png"
        chart_screenshot(page, chart, path)
        screenshots.append(str(path.relative_to(ROOT)))


@pytest.mark.parametrize("number", range(1, 10), ids=lambda n: f"B-UI-{n}")
def test_silent_outages(number, browser, record_property):
    test_id = f"B-UI-{number}"
    record_property("test_id", test_id)
    directory = OUT / "screenshots" / test_id
    directory.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Europe/Amsterdam")
    blocked = []

    def local_only(route):
        blocked.append(route.request.url)
        route.abort()
    context.route(re.compile(r"^https?://(?!(?:127\.0\.0\.1|localhost)(?::\d+)?(?:/|$))", re.IGNORECASE), local_only)
    page = context.new_page()
    screenshots, states, observed = [], [], {}
    started = time.perf_counter()
    record_property("expected", {1: "Overview KPIs equal the function output; no error text",
                                 2: "Only Tunnel ventilation in B-C1; tube 1 fan 14 bar present",
                                 3: "Counts equal the function output for a 1-day minimum",
                                 4: "Watchlist on 2026-08-01 contains tube 1 fan 14 and tube 2 train detectors",
                                 5: "B-C8 headroom equals B-C3 for RG-1",
                                 6: "Warned outages disappear; counts equal the function output",
                                 7: "1 to 3 July with a 7-day minimum: empty state where nothing qualifies; long overlapping outages documented",
                                 8: "Every tab renders and the URL tab updates",
                                 9: "min_out=auto shows and applies the B-S1 proposal"}[number])
    try:
        if number == 1:
            state = navigate(page, params=DEFAULT_PARAMS)
        elif number == 2:
            state = navigate(page, params=DEFAULT_PARAMS)
            def choose():
                page.locator('[data-testid="stMultiSelect"]').first.click()
                page.keyboard.type("Tunnel ventilation")
                page.get_by_role("option", name="Tunnel ventilation", exact=True).click()
                page.keyboard.press("Escape")
            state = act(page, choose, params={**DEFAULT_PARAMS, "systems": ["JLA"]})
            catalogue = run_analysis("outage_catalogue", Filters(**state["filters"]), **common(state)).data
            assert catalogue and {row["system_code"] for row in catalogue} == {"JLA"}
            labels = plot_y(page, 0)
            assert "Tube 1 fan 14" in labels
            fan = [r for r in catalogue if r["object_key"] == "*T.10=JLA100JL14" and r["full_duration_s"] > 80 * 86400]
            assert fan and fan[0]["start_local"].startswith("2026-06-07") and fan[0]["end_local"].startswith("2026-09-03")
            observed["components_shown"] = len(set(labels))
        elif number == 3:
            state = navigate(page, params=DEFAULT_PARAMS)
            def choose():
                page.get_by_label("Minimum outage duration", exact=True).click()
                page.get_by_role("option", name="1 day", exact=True).click()
            state = act(page, choose, params={**DEFAULT_PARAMS, "min_outage": "86400"})
            assert "min_out=86400" in page.url
        elif number == 4:
            state = navigate(page, {"asof": "2026-07-01"}, tab="early")
            state = act(page, lambda: type_date(page, "As of date", "2026-08-01"), tab="early")
            assert state["params"]["as_of"] == "2026-08-01"
            watch = run_analysis("watchlist", Filters(**state["filters"]), as_of="2026-08-01", **common(state)).data
            keys = {row["object_key"] for row in watch}
            fan = next(row for row in watch if row["object_key"] == "*T.10=JLA100JL14")
            assert {"*T.21=CSA210-CS010", "*T.21=CSA210-CS011"} <= keys and abs(fan["days_open"] - 54) < 1
            observed["fan_14_days_open"] = fan["days_open"]
            observed["watchlist_rows"] = len(watch)
        elif number == 5:
            state = navigate(page, {"group": "RG-2"}, tab="drilldown")
            def choose():
                page.get_by_label("Rule group", exact=True).click()
                page.get_by_role("option", name="Tube 1 ventilation (RG-1)", exact=True).click()
            state = act(page, choose, tab="drilldown")
            assert state["params"]["rule_group"] == "RG-1"
            filters = Filters(**state["filters"])
            detail = [r for r in run_analysis("rule_group_detail", filters, rule_group="RG-1").data if r["kind"] == "headroom"]
            series = [r for r in run_analysis("headroom_series", filters).data if r["rule_group"] == "RG-1"]
            fields = ("start_local", "end_local", "failures", "headroom")
            assert [{k: r[k] for k in fields} for r in detail] == [{k: r[k] for k in fields} for r in series]
            observed["rg1_intervals"] = len(detail)
        elif number == 6:
            state = navigate(page, params=DEFAULT_PARAMS)
            state = act(page, lambda: button_group(page, "Silent").click(), params={**DEFAULT_PARAMS, "outage_type": "silent"})
            catalogue = run_analysis("outage_catalogue", Filters(**state["filters"]), **common(state)).data
            assert catalogue and all(row["outage_type"] == "silent" for row in catalogue)
            observed["silent_outages"] = len(catalogue)
        elif number == 7:
            state = navigate(page, {"from": "2026-07-01", "to": "2026-07-03", "min_out": "604800"},
                             params={**DEFAULT_PARAMS, "min_outage": "604800"})
            catalogue = run_analysis("outage_catalogue", Filters(**state["filters"]), **common(state)).data
            observed["qualifying_outages"] = [f"{r['component']} ({r['start_local'][:10]} to {r['end_text'][:10]})" for r in catalogue]
            for tab in ("patterns", "drilldown", "early"):
                state = act(page, lambda tab=tab: button_group(page, TABS[tab], 0).click(), tab=tab)
                assert f"tab={tab}" in page.url
                validate(page, state)
                states.append(state)
                if tab == "patterns":
                    empty = [c["id"] for c in state["charts"] if c["row_count"] == 0]
                    observed["empty_charts_on_patterns"] = empty
                    if empty:
                        assert page.get_by_text("No outages qualify in this period", exact=False).count() > 0
                capture(page, directory, tab, screenshots)
            # A range with no qualifying outage shows the empty state: silent outages of 7 days that start and end inside one quiet day.
            state = navigate(page, {"from": "2026-07-01", "to": "2026-07-03", "min_out": "604800", "otype": "warned"},
                             params={**DEFAULT_PARAMS, "min_outage": "604800", "outage_type": "warned"})
            observed["warned_7_day_outages"] = state["kpis"][0]["value"]
            if state["kpis"][0]["value"] == 0:
                assert page.get_by_text("No outages qualify in this period", exact=False).count() > 0
        elif number == 8:
            state = navigate(page, params=DEFAULT_PARAMS)
            for tab in ("patterns", "drilldown", "early", "overview"):
                state = act(page, lambda tab=tab: button_group(page, TABS[tab], 0).click(), tab=tab)
                assert f"tab={tab}" in page.url
                validate(page, state)
                states.append(state)
                capture(page, directory, tab, screenshots)
        elif number == 9:
            state = navigate(page, {"min_out": "auto"}, params=DEFAULT_PARAMS)
            proposal = run_analysis("threshold_sensitivity", Filters(**state["filters"])).headline[0].value
            assert state["params"]["proposal_s"] == proposal
            control = page.get_by_label("Minimum outage duration", exact=True)
            shown = control.evaluate("element => element.value || element.innerText || element.getAttribute('aria-label') || ''")
            shown = shown or page.locator('[data-testid="stSelectbox"]').filter(has=control).inner_text()
            observed["control_text"] = shown
            assert "Proposal" in shown
            assert "at least 5 minutes (proposal)" in page.locator("body").inner_text() or proposal != 300
            observed["proposal_s"] = proposal
        observed.update(validate(page, state))
        states.append(state)
        record_property("observed", json.dumps(observed, default=str))
        assert not blocked, blocked
    finally:
        if not page.is_closed():
            capture(page, directory, "full", screenshots)
        record_property("screenshot_paths", json.dumps(screenshots))
        evidence = {"test_id": test_id, "states": states, "observed": observed, "duration_ms": (time.perf_counter() - started) * 1000,
                    "screenshot_paths": screenshots}
        (directory / "EV-EDA-UI-state.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
        context.close()


def test_hidden_filter_regression(browser, record_property):
    """B-UI-REG-1: consecutive control changes on Silent outages after coming from Warnings (KeyError hotfix)."""
    record_property("test_id", "B-UI-REG-1")
    record_property("expected", "No KeyError or traceback after three consecutive control changes; KPIs equal the functions")
    context = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Europe/Amsterdam")
    page = context.new_page()
    try:
        page.goto(BASE + "/Warnings?debug=1&tab=overview", wait_until="domcontentloaded")
        settle(page, 0, tab="overview", page_name="warnings", timeout=90000)
        before = read_debug(page)
        page.locator('[data-testid="stSidebar"]').get_by_text("Silent outages", exact=True).click()
        state = settle(page, 0, page_name=PAGE, timeout=90000)
        state = act(page, lambda: button_group(page, "Silent").click(), params={**ROUND3_DEFAULTS, "outage_type": "silent"})
        def choose_minimum():
            page.get_by_label("Minimum outage duration", exact=True).click()
            page.get_by_role("option", name="1 hour", exact=True).click()
        state = act(page, choose_minimum, params={**ROUND3_DEFAULTS, "outage_type": "silent", "min_outage": "3600"})
        def choose_system():
            page.locator('[data-testid="stMultiSelect"]').first.click()
            page.keyboard.type("Tunnel ventilation")
            page.get_by_role("option", name="Tunnel ventilation", exact=True).click()
            page.keyboard.press("Escape")
        state = act(page, choose_system, params={**ROUND3_DEFAULTS, "outage_type": "silent", "min_outage": "3600", "systems": ["JLA"]})
        text = page.locator("body").inner_text()
        assert "KeyError" not in text and "Traceback" not in text
        observed = validate(page, state)
        record_property("observed", json.dumps({"warnings_run_counter": before["run_counter"], **observed}, default=str))
    finally:
        context.close()
