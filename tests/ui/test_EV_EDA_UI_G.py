"""EV-EDA-UI-G: Data health (Topic G) G-UI-1 to G-UI-7, the G-SP-1 pixel and colour test and the G-SMOKE test of every page."""
from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

os.environ.setdefault("EDA_ROUND", "round6")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from readiness import read_debug, settle  # noqa: E402
from test_EV_EDA_UI import BASE, ROOT, chart_screenshot  # noqa: E402
from test_EV_EDA_UI_B import button_group, type_date  # noqa: E402
from test_EV_EDA_UI_C import _pixel, act, capture, navigate, run_case  # noqa: E402

from bettl_analytics import Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.charts import topic_g as charts  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint, duplicate_colors  # noqa: E402
from bettl_analytics.queries import topic_g as g  # noqa: E402

if not REGISTRY["signal_detail"].chart_functions:
    charts.register_charts()

PAGE = "data_health"
TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Watchlist"}
G_DEFAULTS = {"systems": [], "signal_group": "all", "include_delivery_gaps": False}
UPS_RUNTIME = 414          # the second UPS battery runtime signal (the default is 412)
WIND_SPEED = g.WIND_SIGNAL


def g_page(page, query=None, tab="overview", params=None):
    return navigate(page, "Data_health", PAGE, query, tab, params or G_DEFAULTS)


def health(state):
    p = state["params"]
    return {"systems": p["systems"] or None, "signal_group": p["signal_group"], "include_delivery_gaps": p["include_delivery_gaps"]}


def validate_g(page, state):
    filters = Filters(**state["filters"])
    expected = {m.id: m.value for m in run_analysis("signal_health_kpis", filters, **health(state)).headline}
    actual = {m["id"]: m["value"] for m in state["kpis"]}
    assert actual == expected, (actual, expected)
    for chart in state["charts"]:
        result = run_analysis(chart["function_id"], filters, **chart.get("parameters", {}))
        assert chart["row_count"] == len(result.data), chart["id"]
        assert chart["data_fingerprint"] == data_fingerprint(result.data), chart["id"]
        page.locator('[data-testid="stPlotlyChart"] .gtitle').filter(has_text=chart["title"][:40]).first.wait_for(state="visible", timeout=15000)
    text = page.locator("body").inner_text()
    assert "Traceback" not in text and "KeyError" not in text and "StreamlitAPIException" not in text
    return {"kpis": actual, "charts": {c["id"]: c["row_count"] for c in state["charts"]}}


def choose_option(page, label, option, typed=None):
    def action():
        page.get_by_label(label, exact=True).click()
        if typed:
            page.keyboard.type(typed)
        page.get_by_role("option", name=option, exact=True).click()
    return action


def kpi_area(page, directory, name, screenshots):
    """The whole first row of KPI tiles (not a single tile), so a changed value is always in the picture."""
    row = page.locator('[data-testid="stHorizontalBlock"]').filter(has=page.locator('[data-testid="stMetric"]')).first
    row.scroll_into_view_if_needed()
    path = directory / f"{name}-kpis.png"
    row.screenshot(path=str(path))
    screenshots.append(str(path.relative_to(ROOT)))


def chart_shot(page, directory, name, index, screenshots):
    path = directory / f"{name}.png"
    chart_screenshot(page, page.locator('[data-testid="stPlotlyChart"]').nth(index), path)
    screenshots.append(str(path.relative_to(ROOT)))


EXPECT = {1: "Data health overview, defaults: KPIs equal the function output; no error text",
          2: "System filter Battery-backed power (UPS): the dead runtime signals are shown",
          3: "Drill-down, signal a UPS battery runtime signal: the placeholder band is marked",
          4: "Drill-down, signal a wind speed signal: the unit flag is shown",
          5: "Include delivery gaps toggle: G-K3 and G-C2 change and equal the function output",
          6: "Watchlist tab, as of typed 2026-09-30: watchlist equals the function output",
          7: "Click each tab: content renders; URL tab updates"}


@pytest.mark.parametrize("number", range(1, 8), ids=lambda n: f"G-UI-{n}")
def test_data_health(number, browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = g_page(page)
        if number == 1:
            capture(page, directory, "overview", screenshots)
        elif number == 2:
            def choose():
                page.locator('[data-testid="stMultiSelect"]').first.click()
                page.keyboard.type("Battery")
                page.get_by_role("option", name="Battery-backed power (UPS)", exact=True).click()
                page.keyboard.press("Escape")
            state = act(page, choose, PAGE, params={**G_DEFAULTS, "systems": ["EUE"]})
            catalogue = run_analysis("signal_health_catalogue", Filters(**state["filters"]), **health(state))
            dead = [r["signal"] for r in catalogue.data if r["status"] == "Dead"]
            runtime = [name for name in dead if "battery runtime" in name]
            text = page.locator("body").inner_text()
            observed.update(dead=dead, runtime_dead=len(runtime), shown=[name for name in runtime if name in text])
            assert len(runtime) == 2 and len(observed["shown"]) == 2
            kpi_area(page, directory, "ups", screenshots)
            chart_shot(page, directory, "ups-g-c1", 0, screenshots)
        elif number == 3:
            state = act(page, lambda: button_group(page, TABS["drilldown"], 0).click(), PAGE, tab="drilldown")
            option = g.signal_options()[UPS_RUNTIME]
            state = act(page, choose_option(page, "Signal", option, "UPS"), PAGE, tab="drilldown")
            assert state["params"]["signal"] == UPS_RUNTIME
            chart = page.locator('[data-testid="stPlotlyChart"]').first
            labels = chart.locator("text").evaluate_all("elements => elements.map(e => e.textContent || '')")
            observed.update(placeholder_label=[t for t in labels if t.startswith("Placeholder")], signal=option)
            assert any("327,680" in t for t in observed["placeholder_label"])
            chart_shot(page, directory, "ups-runtime-g-c6", 0, screenshots)
        elif number == 4:
            state = act(page, lambda: button_group(page, TABS["drilldown"], 0).click(), PAGE, tab="drilldown")
            option = g.signal_options()[WIND_SPEED]
            state = act(page, choose_option(page, "Signal", option, "Tube 1 weather sensor 1, wind speed"), PAGE, tab="drilldown")
            assert state["params"]["signal"] == WIND_SPEED
            warning = page.locator('[data-testid="stAlert"]').filter(has_text="Unit check").first
            warning.wait_for(state="visible", timeout=15000)
            observed.update(unit_flag=warning.inner_text(), signal=option)
            assert "m/s" in observed["unit_flag"]
            path = directory / "wind-unit-flag.png"
            warning.screenshot(path=str(path))
            screenshots.append(str(path.relative_to(ROOT)))
            chart_shot(page, directory, "wind-g-c6", 0, screenshots)
        elif number == 5:
            default_k3 = next(m["value"] for m in state["kpis"] if m["id"] == "G-K3")
            default_c2 = next(c for c in state["charts"] if c["id"] == "G-C2")["data_fingerprint"]
            state = act(page, lambda: page.get_by_text("Include delivery gaps", exact=True).click(), PAGE, params={**G_DEFAULTS, "include_delivery_gaps": True})
            k3 = next(m["value"] for m in state["kpis"] if m["id"] == "G-K3")
            c2 = next(c for c in state["charts"] if c["id"] == "G-C2")
            expected = run_analysis("signal_quality_daily", Filters(**state["filters"]), **health(state))
            observed.update(k3_default=default_k3, k3_with_gaps=k3, c2_changed=c2["data_fingerprint"] != default_c2)
            assert k3 < default_k3 and observed["c2_changed"] and c2["data_fingerprint"] == data_fingerprint(expected.data)
            kpi_area(page, directory, "gaps", screenshots)
            chart_shot(page, directory, "gaps-g-c2", 1, screenshots)
        elif number == 6:
            state = act(page, lambda: button_group(page, TABS["early"], 0).click(), PAGE, tab="early")
            state = act(page, lambda: type_date(page, "Watchlist as of", "2026-09-30"), PAGE, tab="early")
            assert state["params"]["as_of"] == "2026-09-30"
            watch = run_analysis("signal_watchlist", Filters(**state["filters"]), as_of="2026-09-30", **health(state))
            chart = next(c for c in state["charts"] if c["id"] == "G-C8")
            table = next(t for t in state["tables"] if t["id"] == "G-T7")
            observed.update(flagged=len(watch.data), chart_rows=chart["row_count"], table_rows=table["row_count"],
                            assessed=next(m.value for m in watch.headline if m.id == "G-S6-assessed"))
            assert chart["row_count"] == table["row_count"] == len(watch.data)
            assert chart["data_fingerprint"] == data_fingerprint(watch.data)
            kpi_area(page, directory, "asof-0930", screenshots)
            chart_shot(page, directory, "asof-0930-g-c8", 0, screenshots)
        elif number == 7:
            for tab in ("patterns", "drilldown", "early", "overview"):
                state = act(page, lambda tab=tab: button_group(page, TABS[tab], 0).click(), PAGE, tab=tab)
                assert f"tab={tab}" in page.url
                validate_g(page, state)
                states.append(state)
                capture(page, directory, tab, screenshots)
        observed.update(validate_g(page, state))
        states.append(state)

    run_case(browser, record_property, f"G-UI-{number}", EXPECT[number], body)


def test_g_sp_1(browser, record_property):
    """Chart background equals the page background within 3 per channel; no two visible series share a colour; the toolbar is hidden."""
    def body(page, directory, screenshots, states, observed):
        rows = []
        for tab in TABS:
            page.goto(BASE + "/Data_health?" + urlencode({"debug": "1", "tab": tab}), wait_until="domcontentloaded")
            state = settle(page, 0, tab=tab, page_name=PAGE, timeout=120000)
            filters = Filters(**state["filters"])
            charts_on_page = page.locator('[data-testid="stPlotlyChart"]')
            worst = 0
            for index in range(charts_on_page.count()):
                chart = charts_on_page.nth(index)
                chart.scroll_into_view_if_needed()
                box = chart.bounding_box()
                chart_png = chart.screenshot()
                outside = page.screenshot(clip={"x": max(box["x"] - 12, 0), "y": max(min(box["y"] + box["height"] / 2, 880), 10), "width": 6, "height": 6})
                background = _pixel(outside, 0, 0)
                image = Image.open(io.BytesIO(chart_png))
                for x, y in ((4, 4), (4, image.height - 10), (image.width - 10, image.height - 10)):
                    sample = _pixel(chart_png, x, y)
                    worst = max(worst, max(abs(a - b) for a, b in zip(sample, background)))
            toolbars = page.evaluate("""() => [...document.querySelectorAll('.modebar-container, .modebar')].filter(e => {
                const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).display !== 'none'; }).length""")
            shared = {}
            for chart in state["charts"]:
                result = run_analysis(chart["function_id"], filters, **chart.get("parameters", {}))
                builder = charts.CHARTS[chart["id"]]
                duplicates = duplicate_colors(builder(result))
                if duplicates:
                    shared[chart["id"]] = duplicates
            rows.append({"tab": tab, "charts": charts_on_page.count(), "max_difference": worst, "visible_toolbars": toolbars,
                         "shared_colours": shared, "verdict": "pass" if worst <= 3 and not toolbars and not shared else "fail"})
            states.append(state)
            path = directory / f"{tab}.png"
            from test_EV_EDA_UI import full_screenshot
            full_screenshot(page, path)
            screenshots.append(str(path.relative_to(ROOT)))
        observed["checks"] = rows
        assert not [r for r in rows if r["verdict"] == "fail"], rows
        assert sum(r["charts"] for r in rows) == 8

    run_case(browser, record_property, "G-SP-1", "Data health page: chart background equals the page background within 3 per channel; no two visible series "
                                                 "in one chart share a colour; the Plotly toolbar is hidden", body)


SMOKE_PAGES = [("Home", "", "home", "home"), ("Warnings", "Warnings", "warnings", "overview"),
               ("Silent outages", "Silent_outages", "silent_outages", "overview"),
               ("Failure landscape", "Failure_landscape", "failure_landscape", "overview"),
               ("Pumps and standby assets", "Pumps_and_standby_assets", "pumps_standby", "overview"),
               ("Event replay", "Event_replay", "event_replay", "overview"),
               ("Data health", "Data_health", PAGE, "overview")]


def test_g_smoke(browser, record_property):
    """Home and every existing topic page render without error with Topic G present."""
    def body(page, directory, screenshots, states, observed):
        rows = []
        for label, path, page_name, tab in SMOKE_PAGES:
            query = {"debug": "1", **({"tab": tab} if tab != "home" else {})}
            page.goto(BASE + f"/{path}?" + urlencode(query), wait_until="domcontentloaded")
            state = settle(page, 0, tab=tab, page_name=page_name, timeout=180000)
            text = page.locator("body").inner_text()
            errors = page.locator('[data-testid="stException"]').count()
            ok = errors == 0 and "Traceback" not in text and "StreamlitAPIException" not in text
            rows.append({"page": label, "charts": len(state["charts"]), "tables": len(state["tables"]), "exceptions": errors, "ok": ok})
            shot = directory / f"{path or 'home'}.png"
            page.screenshot(path=str(shot))
            screenshots.append(str(shot.relative_to(ROOT)))
        observed["pages"] = rows
        assert all(r["ok"] for r in rows), rows

    run_case(browser, record_property, "G-SMOKE", "Home and every existing topic page render without error", body)
