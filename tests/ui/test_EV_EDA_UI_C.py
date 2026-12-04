"""EV-EDA-UI-C: Failure landscape C-UI-1 to C-UI-10, Silent outages B-UI-10 and B-UI-11, and the SP-UI-1 pixel test."""
from __future__ import annotations

import io
import json
import sys
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from readiness import read_debug, settle  # noqa: E402
from test_EV_EDA_UI import BASE, OUT, ROOT, chart_screenshot, full_screenshot  # noqa: E402
from test_EV_EDA_UI_B import button_group, type_date  # noqa: E402

from bettl_analytics import Filters, run_analysis  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint  # noqa: E402

FAIL = "failure_landscape"
OUTAGES = "silent_outages"
TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Early warning"}
C_DEFAULTS = {"systems": [], "definition": "strict", "min_failure": "auto", "include_mass": False}
BACKGROUND = (248, 250, 252)  # .streamlit/config.toml backgroundColor #F8FAFC


def navigate(page, path, page_name, query=None, tab="overview", params=None):
    page.goto(BASE + f"/{path}?" + urlencode({"debug": "1", "tab": tab, **(query or {})}), wait_until="domcontentloaded")
    return settle(page, 0, tab=tab, page_name=page_name, params=params, timeout=120000)


def act(page, action, page_name, tab=None, params=None):
    before = read_debug(page)
    action()
    return settle(page, before["run_counter"], tab=tab or before["tab"], page_name=page_name, params=params, timeout=120000)


def c_common(state):
    p = state["params"]
    return {"systems": p["systems"] or None, "definition": p["definition"], "include_mass": p["include_mass"], "min_failure": p["min_failure"]}


def validate_c(page, state):
    filters = Filters(**state["filters"])
    expected = {m.id: m.value for m in run_analysis("failure_kpis", filters, **c_common(state)).headline}
    actual = {m["id"]: m["value"] for m in state["kpis"]}
    assert actual == expected, (actual, expected)
    for chart in state["charts"]:
        result = run_analysis(chart["function_id"], filters, **chart.get("parameters", {}))
        assert chart["row_count"] == len(result.data), chart["id"]
        assert chart["data_fingerprint"] == data_fingerprint(result.data), chart["id"]
        page.locator('[data-testid="stPlotlyChart"] .gtitle').filter(has_text=chart["title"][:50]).first.wait_for(state="visible", timeout=15000)
    text = page.locator("body").inner_text()
    assert "Traceback" not in text and "KeyError" not in text and "StreamlitAPIException" not in text
    return {"kpis": actual, "charts": {c["id"]: c["row_count"] for c in state["charts"]}}


def capture(page, directory, name, screenshots, charts=True):
    path = directory / f"{name}.png"
    full_screenshot(page, path)
    screenshots.append(str(path.relative_to(ROOT)))
    if charts:
        for index, chart in enumerate(page.locator('[data-testid="stPlotlyChart"]').all()):
            path = directory / f"{name}-chart-{index + 1}.png"
            chart_screenshot(page, chart, path)
            screenshots.append(str(path.relative_to(ROOT)))


def kpi_area(page, directory, name, screenshots):
    """One screenshot of the KPI area (the first metric row) for states that are not a default tab."""
    area = page.locator('[data-testid="stMetric"]').first
    area.scroll_into_view_if_needed()
    path = directory / f"{name}-kpis.png"
    area.screenshot(path=str(path))
    screenshots.append(str(path.relative_to(ROOT)))


def run_case(browser, record_property, test_id, expected, body):
    directory = OUT / "screenshots" / test_id
    directory.mkdir(parents=True, exist_ok=True)
    record_property("test_id", test_id)
    record_property("expected", expected)
    context = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Europe/Amsterdam")
    page = context.new_page()
    screenshots, states, observed = [], [], {}
    started = time.perf_counter()
    try:
        body(page, directory, screenshots, states, observed)
        record_property("observed", json.dumps(observed, default=str))
    finally:
        record_property("screenshot_paths", json.dumps(screenshots))
        (directory / "EV-EDA-UI-state.json").write_text(json.dumps({"test_id": test_id, "states": states, "observed": observed, "screenshot_paths": screenshots,
                                                                   "duration_ms": (time.perf_counter() - started) * 1000}, indent=2, default=str), encoding="utf-8")
        context.close()


def c_page(page, query=None, tab="overview", params=None):
    return navigate(page, "Failure_landscape", FAIL, query, tab, params)


@pytest.mark.parametrize("number", range(1, 11), ids=lambda n: f"C-UI-{n}")
def test_failure_landscape(number, browser, record_property):
    expectations = {1: "KPIs equal the function output; no error text", 2: "Broad: counts equal the function output", 3: "Including mass events: counts rise and equal the function output",
                    4: "Level Component: point count equals the function output", 5: "Only escape doors shown", 6: "Tube 1 fan 14: one chain to the period end and a relapse mark on 3 September",
                    7: "As of 2026-09-30: watchlist equals the function output", 8: "Impact Warning hours: public address system at the top of C-C2",
                    9: "Include commissioning: June weeks appear in C-C1", 10: "Every tab renders and the URL tab updates"}

    def body(page, directory, screenshots, states, observed):
        state = c_page(page, params=C_DEFAULTS)
        if number == 1:
            capture(page, directory, "overview", screenshots)
        elif number == 2:
            state = act(page, lambda: button_group(page, "Broad").click(), FAIL, params={**C_DEFAULTS, "definition": "broad"})
            observed["failures_broad"] = next(m["value"] for m in state["kpis"] if m["id"] == "C-K1")
            assert observed["failures_broad"] > run_analysis("failure_kpis", Filters(), **C_DEFAULTS).metric("C-K1")
            kpi_area(page, directory, "broad", screenshots)
        elif number == 3:
            default = next(m["value"] for m in state["kpis"] if m["id"] == "C-K1")
            state = act(page, lambda: page.get_by_text("Include system-wide events", exact=True).click(), FAIL, params={**C_DEFAULTS, "include_mass": True})
            observed.update(failures_default=default, failures_with_mass=next(m["value"] for m in state["kpis"] if m["id"] == "C-K1"))
            assert observed["failures_with_mass"] > default
            kpi_area(page, directory, "mass", screenshots)
        elif number == 4:
            state = act(page, lambda: page.locator('[data-testid="stButtonGroup"]').get_by_text("Component", exact=True).first.click(), FAIL,
                        params={**C_DEFAULTS, "impact": "unavailable", "level": "component"})
            scatter = next(c for c in state["charts"] if c["id"] == "C-C2")
            expected_points = len(run_analysis("frequency_impact", Filters(**state["filters"]), **scatter["parameters"]).data)
            observed["points"] = scatter["row_count"]
            assert scatter["row_count"] == expected_points > 16
            page.locator('[data-testid="stPlotlyChart"]').nth(1).scroll_into_view_if_needed()
            drawn = page.locator('[data-testid="stPlotlyChart"] .js-plotly-plot').nth(1).evaluate("e => e.data.filter(t => t.type === 'scatter').reduce((n, t) => n + (t.x || []).filter(v => v !== null).length, 0)")
            assert drawn == expected_points, (drawn, expected_points)
            path = directory / "scatter.png"
            chart_screenshot(page, page.locator('[data-testid="stPlotlyChart"]').nth(1), path)
            screenshots.append(str(path.relative_to(ROOT)))
        elif number == 5:
            def choose():
                page.locator('[data-testid="stMultiSelect"]').first.click()
                page.keyboard.type("Escape doors")
                page.get_by_role("option", name="Escape doors and access", exact=True).click()
                page.keyboard.press("Escape")
            state = act(page, choose, FAIL, params={**C_DEFAULTS, "systems": ["SCA"]})
            summary = run_analysis("system_failure_summary", Filters(**state["filters"]), **c_common(state)).data
            assert [r["system_code"] for r in summary if r["system_code"] != "all"] == ["SCA"]
            observed["failures"] = next(m["value"] for m in state["kpis"] if m["id"] == "C-K1")
            kpi_area(page, directory, "escape-doors", screenshots)
        elif number == 6:
            state = act(page, lambda: button_group(page, TABS["drilldown"], 0).click(), FAIL, tab="drilldown")
            def choose():
                page.get_by_label("Component", exact=True).click()
                page.keyboard.type("Tube 1 fan 14")
                page.get_by_role("option", name="Tube 1 fan 14 (Tunnel ventilation)", exact=True).click()
            state = act(page, choose, FAIL, tab="drilldown")
            assert state["params"]["component"] == "*T.10=JLA100JL14"
            history = run_analysis("component_history", Filters(**state["filters"]), **{**c_common(state), "component": state["params"]["component"]}).data
            chains = [r for r in history if r["kind"] == "chain"]
            relapse = [r for r in history if r["kind"] == "relapse"]
            observed.update(chains=[r["label"] for r in chains], relapses=[str(r["start_local"])[:16] for r in relapse])
            assert any(r["label"] == "ongoing" for r in chains) and any(str(r["start_local"]).startswith("2026-09-03") for r in relapse)
            capture(page, directory, "drilldown", screenshots)
        elif number == 7:
            state = act(page, lambda: button_group(page, TABS["early"], 0).click(), FAIL, tab="early")
            state = act(page, lambda: type_date(page, "As of date", "2026-09-30"), FAIL, tab="early")
            assert state["params"]["as_of"] == "2026-09-30"
            observed["flagged"] = len(run_analysis("rising_rate", Filters(**state["filters"]), **c_common(state), as_of=date(2026, 9, 30)).data)
            capture(page, directory, "early-0930", screenshots)
        elif number == 8:
            state = act(page, lambda: button_group(page, "Warning hours").click(), FAIL, params={**C_DEFAULTS, "impact": "warning", "level": "system"})
            scatter = next(c for c in state["charts"] if c["id"] == "C-C2")
            rows = run_analysis("frequency_impact", Filters(**state["filters"]), **scatter["parameters"]).data
            top = max(rows, key=lambda r: r["y"])
            observed["top"] = top["label"]
            assert top["system_code"] == "PJA"
            plotted = page.locator('[data-testid="stPlotlyChart"] .js-plotly-plot').nth(1).evaluate(
                "e => { let best = null; e.data.forEach(t => (t.y || []).forEach((y, i) => { if (best === null || y > best.y) best = {y, name: t.name}; })); return best; }")
            assert plotted["name"] == "Public address and alarm", plotted
            path = directory / "scatter.png"
            chart_screenshot(page, page.locator('[data-testid="stPlotlyChart"]').nth(1), path)
            screenshots.append(str(path.relative_to(ROOT)))
        elif number == 9:
            state = act(page, lambda: page.get_by_text("Include commissioning", exact=True).click(), FAIL, params=C_DEFAULTS)
            assert state["filters"]["include_commissioning"] is True
            weekly = run_analysis("failure_weekly", Filters(**state["filters"]), **c_common(state)).data
            observed["first_week"] = min(r["week_start"] for r in weekly)
            assert observed["first_week"].startswith("2026-06-01")
            path = directory / "weekly.png"
            chart_screenshot(page, page.locator('[data-testid="stPlotlyChart"]').first, path)
            screenshots.append(str(path.relative_to(ROOT)))
        elif number == 10:
            for tab in ("patterns", "drilldown", "early", "overview"):
                state = act(page, lambda tab=tab: button_group(page, TABS[tab], 0).click(), FAIL, tab=tab)
                assert f"tab={tab}" in page.url
                validate_c(page, state)
                states.append(state)
                capture(page, directory, tab, screenshots)
        observed.update(validate_c(page, state))
        states.append(state)

    run_case(browser, record_property, f"C-UI-{number}", expectations[number], body)


def o_page(page, query=None, tab="overview", params=None):
    return navigate(page, "Silent_outages", OUTAGES, query, tab, params)


O_DEFAULTS = {"systems": [], "outage_type": "all", "min_outage": "auto", "include_limited": False, "chain": True, "include_mass": False}


def o_common(state):
    p = state["params"]
    return {"systems": p["systems"] or None, "outage_type": p["outage_type"], "min_outage": p["min_outage"], "include_limited": p["include_limited"],
            "chain": p["chain"], "include_mass": p["include_mass"]}


def validate_o(page, state):
    filters = Filters(**state["filters"])
    expected = {m.id: m.value for m in run_analysis("outage_kpis", filters, **o_common(state)).headline}
    assert {m["id"]: m["value"] for m in state["kpis"]} == expected
    for chart in state["charts"]:
        result = run_analysis(chart["function_id"], filters, **chart.get("parameters", {}))
        assert chart["row_count"] == len(result.data) and chart["data_fingerprint"] == data_fingerprint(result.data), chart["id"]
    assert "Traceback" not in page.locator("body").inner_text()
    return {"charts": {c["id"]: c["row_count"] for c in state["charts"]}}


def test_b_ui_10_include_mass(browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = o_page(page, tab="patterns", params=O_DEFAULTS)
        before = run_analysis("rule_summary", Filters(**state["filters"]), include_mass=False)
        state = act(page, lambda: page.get_by_text("Include system-wide events", exact=True).click(), OUTAGES, params={**O_DEFAULTS, "include_mass": True})
        after = run_analysis("rule_summary", Filters(**state["filters"]), include_mass=True)
        hours = lambda result: {r["rule_group"]: round(r["time_at_0_s"] / 3600, 2) for r in result.data}
        observed.update(hours_at_0_without_mass=hours(before), hours_at_0_with_mass=hours(after))
        assert hours(before) != hours(after)
        headroom = next(c for c in state["charts"] if c["id"] == "B-C3")
        assert headroom["parameters"]["include_mass"] is True
        capture(page, directory, "patterns-mass", screenshots)
        observed.update(validate_o(page, state))
        states.append(state)
    run_case(browser, record_property, "B-UI-10", "Include mass events: headroom hours change and equal the function output", body)


def test_b_ui_11_segments(browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = o_page(page, params=O_DEFAULTS)
        chains = next(m["value"] for m in state["kpis"] if m["id"] == "B-K1")
        state = act(page, lambda: page.get_by_text("Count repeated outages as one", exact=True).click(), OUTAGES, params={**O_DEFAULTS, "chain": False})
        segments_kpi = {m["id"]: m["value"] for m in state["kpis"]}
        expected = {m.id: m.value for m in run_analysis("outage_kpis", Filters(**state["filters"]), chain=False).headline}
        assert segments_kpi == expected
        catalogue = next(c for c in state["charts"] if c["id"] == "B-C1")
        observed.update(components_chains=chains, components_segments=segments_kpi["B-K1"], catalogue_rows=catalogue["row_count"])
        assert catalogue["row_count"] > run_analysis("outage_catalogue", Filters(**state["filters"]), chain=True).n
        kpi_area(page, directory, "segments", screenshots)
        observed.update(validate_o(page, state))
        states.append(state)
    run_case(browser, record_property, "B-UI-11", "Chain off: catalogue and KPIs equal the function output for segments", body)


# ---------------------------------------------------------------- SP-UI-1: transparent chart backgrounds

PAGES = [("Home", "", "home", None), ("Warnings", "Warnings", "warnings", ("overview", "causes", "drilldown", "early")),
         ("Silent outages", "Silent_outages", "silent_outages", ("overview", "patterns", "drilldown", "early")),
         ("Failure landscape", "Failure_landscape", "failure_landscape", ("overview", "patterns", "drilldown", "early")),
         ("Pumps and standby assets", "Pumps_and_standby_assets", "pumps_standby", ("overview", "patterns", "drilldown", "early")),
         ("Event replay", "Event_replay", "event_replay", ("overview", "timeline", "drilldown", "early"))]


def _pixel(png_bytes, x, y, size=6):
    image = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    x, y = max(0, min(x, image.width - size)), max(0, min(y, image.height - size))
    pixels = [image.getpixel((x + dx, y + dy)) for dx in range(size) for dy in range(size)]
    return tuple(sorted(channel)[len(pixels) // 2] for channel in zip(*pixels))


def test_sp_ui_1_transparent_charts(browser, record_property):
    """The colour inside every chart's empty margin (top-left, bottom-left, bottom-right) equals the page background, within 3 per channel."""
    def body(page, directory, screenshots, states, observed):
        rows = []
        for label, path, page_name, tabs in PAGES:
            for tab in tabs or (None,):
                url = BASE + f"/{path}?" + urlencode({"debug": "1", **({"tab": tab} if tab else {})})
                page.goto(url, wait_until="domcontentloaded")
                state = settle(page, 0, tab=tab or "home", page_name=page_name, timeout=120000)
                charts = page.locator('[data-testid="stPlotlyChart"]')
                if tabs is None:
                    rows.append({"page": label, "tab": "home", "charts": 0, "max_difference": None, "verdict": "no charts on this page"})
                    continue
                worst = 0
                for index in range(charts.count()):
                    chart = charts.nth(index)
                    chart.scroll_into_view_if_needed()
                    box = chart.bounding_box()
                    chart_png = chart.screenshot()
                    outside = page.screenshot(clip={"x": max(box["x"] - 12, 0), "y": max(min(box["y"] + box["height"] / 2, 880), 10), "width": 6, "height": 6})
                    background = _pixel(outside, 0, 0)
                    image = Image.open(io.BytesIO(chart_png))
                    # Corners of the empty margin; the top-right is skipped because Streamlit's fixed toolbar can overlay it.
                    for x, y in ((4, 4), (4, image.height - 10), (image.width - 10, image.height - 10)):
                        sample = _pixel(chart_png, x, y)
                        worst = max(worst, max(abs(a - b) for a, b in zip(sample, background)))
                rows.append({"page": label, "tab": tab, "charts": charts.count(), "page_background": list(background) if charts.count() else None,
                             "max_difference": worst, "verdict": "pass" if worst <= 3 else "fail"})
        observed["checks"] = rows
        failed = [r for r in rows if r["verdict"] == "fail"]
        assert not failed, failed
        assert sum(r["charts"] for r in rows) >= 20
    run_case(browser, record_property, "SP-UI-1", "Colour in every chart's empty margin equals the page background within 3 per channel", body)


def test_b_ui_default_screenshots(browser, record_property):
    """B-UI-DEF: Silent outages in its actual round 3 default state (chains, mass events excluded): every tab, full page and every chart."""
    def body(page, directory, screenshots, states, observed):
        state = o_page(page, params=O_DEFAULTS)
        for tab in ("overview", "patterns", "drilldown", "early"):
            if state["tab"] != tab:
                state = act(page, lambda tab=tab: button_group(page, TABS[tab], 0).click(), OUTAGES, tab=tab)
            observed[tab] = validate_o(page, state)["charts"]
            states.append(state)
            capture(page, directory, tab, screenshots)
    run_case(browser, record_property, "B-UI-DEF", "Default state of every tab renders; KPIs and charts equal the function output", body)
