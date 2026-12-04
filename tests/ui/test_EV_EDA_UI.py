"""EV-EDA-UI: browser states, rerun synchronization and chart evidence."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright
import pytest

from bettl_analytics import Filters, run_analysis
from bettl_analytics.charts.helpers import data_fingerprint
from bettl_analytics.style import EMPTY_MESSAGE

from bettl_analytics.paths import OUT_DIR as OUT, ROOT
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from readiness import assert_clean, read_debug, settle as readiness_settle  # noqa: E402
BASE = os.environ.get("EDA_BASE_URL", "http://127.0.0.1:8599")
TAB_LABELS = {"overview": "Overview", "causes": "Causes", "drilldown": "Drill-down", "early": "Early warning"}


def settle(page, previous, intended=None, tab=None, page_name="warnings", params=None):
    """AP-2 readiness: status hidden, no skeletons, chart SVGs rendered, run counter stable for 1 s."""
    return readiness_settle(page, previous, intended, tab, page_name, params)


def select_grid_row(page, row_index, grid_index=0):
    """Click the native row-selection column of a fully visible Streamlit data grid."""
    grid = page.locator('[data-testid="stDataFrame"]').nth(grid_index)
    grid.scroll_into_view_if_needed()
    box = grid.bounding_box()
    page.mouse.click(box["x"] + 14, box["y"] + 35 * (row_index + 1) + 17)


def navigate(page, filters=None, tab="overview", extra=None, home=False):
    params = {"debug": "1", **(filters or {}), **(extra or {})}
    if not home:
        params["tab"] = tab
    start = time.perf_counter()
    page.goto(BASE + ("/" if home else "/Warnings") + "?" + urlencode(params), wait_until="domcontentloaded")
    intended = Filters.from_url(params)
    if isinstance(intended, tuple):
        intended = intended[0]
    if tab == "drilldown" and not intended.selected_id:
        catalogue = run_analysis("warnings_list", intended)
        selected = catalogue.chart_hint.get("selected_id", catalogue.chart_hint.get("default_selected_id"))
        if selected:
            intended = intended.model_copy(update={"selected_id": selected})
    state = settle(page, 0, intended.model_dump(mode="json"), tab="home" if home else tab, page_name="home" if home else "warnings")
    return state, (time.perf_counter() - start) * 1000


def click_and_settle(page, locator, intended=None, tab=None):
    before = read_debug(page)
    locator.click()
    return settle(page, before["run_counter"], intended or before["filters"], tab=tab)


def validate_state(page, state):
    filters = Filters(**state["filters"])
    if state["page"] == "home":
        return {"charts": 0, "kpis": 0}
    expected = run_analysis("warnings_kpis", filters)
    expected_kpis = {m.id if hasattr(m, "id") else m["id"]: m.value if hasattr(m, "value") else m["value"] for m in expected.headline}
    actual_kpis = {m["id"]: m["value"] for m in state["kpis"]}
    assert actual_kpis == expected_kpis, (actual_kpis, expected_kpis)
    charts = state["charts"]
    for chart in charts:
        result = run_analysis(chart["function_id"], filters, **chart.get("parameters", {}))
        assert chart["row_count"] == len(result.data), chart["id"]
        assert chart["data_fingerprint"] == data_fingerprint(result.data), chart["id"]
        assert chart["title"], chart["id"]
        # Plotly SVG titles and source captions remain visible in the rendered document.
        titles = page.locator('[data-testid="stPlotlyChart"] .gtitle').filter(has_text=chart["title"])
        titles.first.wait_for(state="visible", timeout=15000)
        assert titles.first.is_visible(), chart["title"]
    text = page.locator("body").inner_text()
    assert "Traceback" not in text and "StreamlitAPIException" not in text
    return {"charts": len(charts), "kpis": len(actual_kpis), "warnings": expected.data[0]["warnings"], "warning_hours": expected.data[0]["warning_hours"]}


def switch_tab(page, tab):
    before = read_debug(page)
    intended = before["filters"]
    if tab == "drilldown" and not intended["selected_id"]:
        catalogue = run_analysis("warnings_list", Filters(**intended))
        selected = catalogue.chart_hint.get("selected_id", catalogue.chart_hint.get("default_selected_id"))
        intended = {**intended, "selected_id": selected}
    state = click_and_settle(page, page.get_by_text(TAB_LABELS[tab], exact=True), intended, tab=tab)
    assert f"tab={tab}" in page.url
    validate_state(page, state)
    return state


def incident_on(day):
    return next(row for row in run_analysis("warnings_list", Filters()).data if row["start_date"] == day)


def screenshot_style(page):
    """Remove ancestor clipping while preserving the fixed 1440-pixel layout."""
    return page.add_style_tag(content="""
      html, body, #root, .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] {
        height: auto !important; min-height: 100vh !important; overflow: visible !important;
      }
      [data-testid="stAppViewContainer"] { position: relative !important; }
      [data-testid="stMain"] { display: block !important; }
    """)


def full_screenshot(page, path):
    """Expand Streamlit's inner scroller so full-page evidence includes every chart."""
    assert_clean(page)
    style = screenshot_style(page)
    try:
        page.screenshot(path=str(path), full_page=True)
    finally:
        style.evaluate("element => element.remove()")


def chart_screenshot(page, chart, path):
    assert_clean(page)
    style = screenshot_style(page)
    header = page.add_style_tag(content='[data-testid="stHeader"] { visibility: hidden !important; }')
    try:
        chart.locator(".js-plotly-plot").wait_for(state="visible")
        page.evaluate("document.fonts.ready")
        chart.screenshot(path=str(path), animations="disabled")
    finally:
        header.evaluate("element => element.remove()")
        style.evaluate("element => element.remove()")


@pytest.mark.parametrize("number", range(1, 18), ids=lambda n: f"UI-{n}")
def test_browser_state(number, browser, record_property):
    test_id = f"UI-{number}"
    record_property("test_id", test_id)
    directory = OUT / "screenshots" / test_id
    directory.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Europe/Amsterdam")
    unexpected_requests = []
    def local_only(route):
        parsed = urlparse(route.request.url)
        if parsed.scheme in ("http", "https") and parsed.hostname not in ("localhost", "127.0.0.1"):
            unexpected_requests.append(route.request.url)
            route.abort()
        else:
            route.continue_()
    # Local requests bypass routing IPC; every external HTTP(S) request is blocked.
    external_http = re.compile(r"^https?://(?!(?:127\.0\.0\.1|localhost)(?::\d+)?(?:/|$))", re.IGNORECASE)
    context.route(external_http, local_only)
    page = context.new_page()
    screenshots = []
    states = []
    observed = {}
    started = time.perf_counter()
    expected_text = "Settled filters, matching KPIs and chart source fingerprints, visible chart titles, no traceback"
    record_property("expected", expected_text)
    try:
        params, tab, extra, home = {}, "overview", {}, False
        if number == 2:
            params = {"commissioning": "1"}
        elif number == 3:
            params = {"min_dur": "300"}
        elif number == 4:
            params = {"from": "2026-09-01"}
        elif number == 5:
            params = {"loc": "T.20"}
        elif number in (6, 7):
            tab = "drilldown"
            extra = {"incident": incident_on("2026-10-02" if number == 6 else "2026-07-15")["incident_id"]}
        elif number == 8:
            params = {"from": "2026-09-01", "to": "2026-09-10"}
        elif number == 11:
            tab, extra = "causes", {"pareto": "count"}
        elif number == 12:
            home = True
        state, load_ms = navigate(page, params, tab, extra, home)
        observed["initial_page_ms"] = load_ms
        observed.update(validate_state(page, state))
        states.append(state)
        if number == 5:
            state = switch_tab(page, "drilldown")
            # AP-6: the catalogue grid paints on a canvas, so the warning list is read from the one dropdown.
            dropdown = page.get_by_label("Selected warning", exact=True)
            dropdown.scroll_into_view_if_needed()
            dropdown.focus()
            dropdown.press("ArrowDown")
            page.get_by_role("option").first.wait_for(state="visible", timeout=10000)
            options = page.get_by_role("option").all_inner_texts()
            page.keyboard.press("Escape")
            assert any("2026-08-09" in option for option in options), options
        if number == 8:
            for current in TAB_LABELS:
                if state["tab"] != current:
                    state = switch_tab(page, current)
                assert page.get_by_text(EMPTY_MESSAGE, exact=True).count() > 0
                states.append(state)
                path = directory / f"{current}.png"
                full_screenshot(page, path)
                screenshots.append(str(path.relative_to(ROOT)))
        elif number == 9:
            before = state["run_counter"]
            handle = page.get_by_role("slider")
            handle.focus()
            handle.press("ArrowRight")
            state = settle(page, before, {**state["filters"], "min_duration_s": 300})
            assert validate_state(page, state)["warnings"] == 9
        elif number == 10:
            for current in ("causes", "drilldown", "early", "overview"):
                state = switch_tab(page, current)
                states.append(state)
                path = directory / f"{current}.png"
                full_screenshot(page, path)
                screenshots.append(str(path.relative_to(ROOT)))
                for index, chart in enumerate(page.locator('[data-testid="stPlotlyChart"]').all()):
                    path = directory / f"{current}-chart-{index + 1}.png"
                    chart_screenshot(page, chart, path)
                    screenshots.append(str(path.relative_to(ROOT)))
        elif number == 12:
            assert "Glossary" in page.locator("body").inner_text()
            assert next(t for t in state["tables"] if t["id"] == "HOME-GLOSSARY")["row_count"] > 0
            path = directory / "home.png"
            full_screenshot(page, path)
            screenshots.append(str(path.relative_to(ROOT)))
            assert page.get_by_role("link", name="Open Warnings", exact=True).count() == 1
            state = click_and_settle(page, page.get_by_role("link", name="Open Warnings", exact=True), tab="overview")
        elif number == 13:
            before = state["run_counter"]
            field = page.get_by_label("Date from", exact=True)
            field.click()
            if field.evaluate("element => element.tagName.toLowerCase()") == "input":
                field.fill("2026-09-01")
                field.press("Enter")
            else:
                # Streamlit's segmented date field uses editable year, month and day spinbuttons.
                for segment_type, text in (("year", "2026"), ("month", "09"), ("day", "01")):
                    segment = field.locator(f'[data-type="{segment_type}"]')
                    segment.click()
                    for _ in range(4):
                        if not any(character.isdigit() for character in segment.inner_text()):
                            break
                        segment.press("Delete")
                    segment.press_sequentially(text, delay=100)
                field.locator('[data-type="day"]').press("Enter")
                page.get_by_role("heading", name="Warnings: duration, drivers and early signals", exact=True).click()
            state = settle(page, before, {**state["filters"], "date_from": "2026-09-01"})
            assert validate_state(page, state)["warnings"] == 2
        elif number == 14:
            before = state["run_counter"]
            page.get_by_label("Location", exact=True).click()
            page.get_by_role("option", name="Tube 2 (east)", exact=True).click()
            state = settle(page, before, {**state["filters"], "location": "T.20"})
            assert any(row["start_date"] == "2026-08-09" for row in run_analysis("warnings_list", Filters(**state["filters"])).data)
        elif number == 15:
            state = click_and_settle(page, page.get_by_text("Include commissioning", exact=True), {**state["filters"], "include_commissioning": True, "date_from": "2026-06-01"})
            assert validate_state(page, state)["warnings"] == 23
        elif number == 16:
            state = switch_tab(page, "causes")
            before = state["run_counter"]
            page.get_by_text("Count", exact=True).click()
            state = settle(page, before, state["filters"], tab="causes")
        elif number == 17:
            state = switch_tab(page, "drilldown")
            selected = incident_on("2026-10-02")
            before = state["run_counter"]
            # AP-6: native row selection is the catalogue's only row control.
            ids = [row["incident_id"] for row in run_analysis("warnings_list", Filters(**state["filters"])).data]
            select_grid_row(page, ids.index(selected["incident_id"]))
            state = settle(page, before, {**state["filters"], "selected_id": selected["incident_id"]}, tab="drilldown")
            assert "incident=" in page.url
        observed.update(validate_state(page, state))
        states.append(state)
        if number in (1, 2, 3, 4, 9, 13, 15):
            expected_count = {1: 18, 2: 23, 3: 9, 4: 2, 9: 9, 13: 2, 15: 23}[number]
            assert observed["warnings"] == expected_count
        if number in (4, 13):
            assert abs(observed["warning_hours"] - 573.3) <= 0.2
        if number in (6, 17):
            assert "Public address" in page.locator("body").inner_text()
            assert page.locator('[data-testid="stPlotlyChart"]').first.locator(".subplot.xy").count() >= 1
            figure = run_analysis("incident_events", Filters(**state["filters"]))
            assert len(figure.chart_hint["panels"]) == 2
            assert page.locator('[data-testid="stPlotlyChart"]').first.locator(".subplot.x2y2").count() == 1
        if number == 7:
            sensors = next(c for c in state["charts"] if c["id"] == "A-C6")
            assert sensors["row_count"] > 0
            assert "pump" in page.locator("body").inner_text().lower()
        if number in (11, 16):
            chart = next(c for c in state["charts"] if c["id"] == "A-C3")
            assert chart["parameters"].get("pareto") == "count"
            rows = run_analysis("driver_summary", Filters(**state["filters"]), pareto="count").data
            assert rows[0]["driver_system_code"] == "EHA" and rows[0]["warnings"] == 6
            bars = page.locator('[data-testid="stPlotlyChart"] .js-plotly-plot').first.evaluate("""element => {
              const trace = element.data.find(trace => trace.type === 'bar');
              return {labels: Array.from(trace.x), values: Array.from(trace.y)};
            }""")
            assert bars["values"] == [row["warnings"] for row in rows]
            assert bars["labels"][0] == "Fire alarm panel" and bars["values"][0] == 6
            observed["pareto_first"] = {"system": bars["labels"][0], "warnings": bars["values"][0]}
        record_property("observed", json.dumps(observed, default=str))
        assert not unexpected_requests, unexpected_requests
    finally:
        if not page.is_closed():
            path = directory / "full.png"
            full_screenshot(page, path)
            screenshots.append(str(path.relative_to(ROOT)))
            for index, chart in enumerate(page.locator('[data-testid="stPlotlyChart"]').all()):
                path = directory / f"chart-{index + 1}.png"
                chart_screenshot(page, chart, path)
                screenshots.append(str(path.relative_to(ROOT)))
        record_property("screenshot_paths", json.dumps(screenshots))
        evidence = {"test_id": test_id, "states": states, "observed": observed, "duration_ms": (time.perf_counter() - started) * 1000, "screenshot_paths": screenshots,
                    "network_guard": "External HTTP(S) requests are rejected by a regex route. Localhost requests bypass routing IPC."}
        (directory / "EV-EDA-UI-state.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
        context.close()
