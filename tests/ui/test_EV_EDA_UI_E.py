"""EV-EDA-UI-E: Fan health (Topic E) E-UI-1 to E-UI-7, the E-SP-1 pixel and colour test and the E-SMOKE test of every page."""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

os.environ.setdefault("EDA_ROUND", "round8")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from readiness import settle  # noqa: E402
from test_EV_EDA_UI import BASE, ROOT, full_screenshot  # noqa: E402
from test_EV_EDA_UI_B import button_group, type_date  # noqa: E402
from test_EV_EDA_UI_C import _pixel, act, capture, navigate, run_case  # noqa: E402
from test_EV_EDA_UI_D import choose_location  # noqa: E402
from test_EV_EDA_UI_G import SMOKE_PAGES as G_SMOKE, chart_shot, kpi_area  # noqa: E402

from bettl_analytics import Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.charts import topic_e as charts  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint, duplicate_colors  # noqa: E402
from bettl_analytics.queries import topic_e as e  # noqa: E402

if not REGISTRY["fan_fingerprint"].chart_functions:
    charts.register_charts()

PAGE = "fan_health"
TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Watchlist"}
E_DEFAULTS = {"direction": "both", "run_type": "all", "include_mass": False, "include_maintenance": False}


def e_page(page, query=None, tab="overview", params=None):
    return navigate(page, "Fan_health", PAGE, query, tab, params or E_DEFAULTS)


def flags(state):
    p = state["params"]
    return {k: p[k] for k in ("direction", "run_type", "include_mass", "include_maintenance")}


def validate_e(page, state):
    filters = Filters(**state["filters"])
    expected = {m.id: m.value for m in run_analysis("fan_kpis", filters, **flags(state)).headline}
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


def capture_checked(page, directory, name, screenshots, observed):
    """Full-page and per-chart screenshots; the full-page image must cover the main container's scroll height (Streamlit scrolls
    inside its main container) and the last source note must be in the picture."""
    capture(page, directory, name, screenshots)
    height = Image.open(directory / f"{name}.png").height
    needed = page.evaluate("""() => { const m = document.querySelector('[data-testid="stMain"]') || document.querySelector('section.main');
        return m ? Math.max(m.scrollHeight, m.getBoundingClientRect().height) : document.body.scrollHeight; }""")
    observed.setdefault("full_page", []).append({"name": name, "image_height": height, "container_scroll_height": needed})
    assert height >= needed - 5, (name, height, needed)


EXPECT = {1: "Fan health, overview, defaults: KPIs equal the function output; no error text",
          2: "Location tube 2: only tube 2 fans; equal the function output",
          3: "Direction anticlockwise: fingerprint equals the function output; outer fans absent or marked",
          4: "Tab drill-down, fan tube 1 fan 2, its 1 October test run: run profile renders; the failed test is marked",
          5: "Include commissioning on: runs and hours rise and equal the function output",
          6: "Tab watchlist, typed as of 2026-09-30: watchlist equals the function output",
          7: "Click each tab: content renders; URL tab updates"}


@pytest.mark.parametrize("number", range(1, 8), ids=lambda n: f"E-UI-{n}")
def test_fan_health(number, browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = e_page(page)
        if number == 1:
            capture_checked(page, directory, "overview", screenshots, observed)
        elif number == 2:
            state = act(page, choose_location(page, "Tube 2 (east)"), PAGE)
            assert state["filters"]["location"] == "T.20"
            finger = run_analysis("fan_fingerprint", Filters(**state["filters"]), **flags(state))
            observed.update(tubes=sorted({r["tube"] for r in finger.data}), fans=len(finger.data))
            assert observed["tubes"] == [2] and observed["fans"] == 16
            text = page.locator('[data-testid="stTable"]').first.inner_text()
            assert "Tube 1 fan" not in text and "Tube 2 fan 3" in text
            kpi_area(page, directory, "tube2", screenshots)
            chart_shot(page, directory, "tube2-e-c1", 0, screenshots)
            chart_shot(page, directory, "tube2-e-c2", 1, screenshots)
        elif number == 3:
            state = act(page, lambda: button_group(page, "Anticlockwise").click(), PAGE, params={**E_DEFAULTS, "direction": "anticlockwise"})
            finger = run_analysis("fan_fingerprint", Filters(**state["filters"]), **flags(state))
            dots = finger.chart_hint["dots"]
            outer = sorted({d["fan"] for d in dots if d["position"] in (1, 16)})
            observed.update(directions=sorted({d["direction"] for d in dots}), outer_fans=outer, dots=len(dots))
            assert observed["directions"] == ["anticlockwise"] and all(name.endswith("fan 16") for name in outer)
            kpi_area(page, directory, "anticlockwise", screenshots)
            chart_shot(page, directory, "anticlockwise-e-c1", 0, screenshots)
            chart_shot(page, directory, "anticlockwise-e-c2", 1, screenshots)
        elif number == 4:
            state = act(page, lambda: button_group(page, TABS["drilldown"], 0).click(), PAGE, tab="drilldown")
            run = e.default_run(e.DEFAULT_FAN)
            assert state["params"]["fan"] == e.DEFAULT_FAN and state["params"]["run"] == run
            chart = page.locator('[data-testid="stPlotlyChart"]').first
            labels = chart.locator("text").evaluate_all("elements => elements.map(e => e.textContent || '')")
            observed.update(test_labels=[t for t in labels if t.startswith("Automatic test")], title=next(c["title"] for c in state["charts"] if c["id"] == "E-C7"))
            assert any("failed" in t for t in observed["test_labels"]) and "test failed" in observed["title"]
            capture_checked(page, directory, "drilldown", screenshots, observed)
        elif number == 5:
            before = {m["id"]: m["value"] for m in state["kpis"]}
            state = act(page, lambda: page.get_by_text("Include commissioning", exact=True).click(), PAGE)
            assert state["filters"]["include_commissioning"]
            after = {m["id"]: m["value"] for m in state["kpis"]}
            observed.update(runs_before=before["E-K2-runs"], runs_after=after["E-K2-runs"], hours_before=before["E-K2"], hours_after=after["E-K2"])
            assert after["E-K2-runs"] > before["E-K2-runs"] and after["E-K2"] > before["E-K2"]
            kpi_area(page, directory, "commissioning", screenshots)
            chart_shot(page, directory, "commissioning-e-c1", 0, screenshots)
            chart_shot(page, directory, "commissioning-e-c2", 1, screenshots)
        elif number == 6:
            state = act(page, lambda: button_group(page, TABS["early"], 0).click(), PAGE, tab="early")
            state = act(page, lambda: type_date(page, "Watchlist as of", "2026-09-30"), PAGE, tab="early")
            assert state["params"]["as_of"] == "2026-09-30"
            p = flags(state)
            watch = run_analysis("fan_watchlist", Filters(**state["filters"]), as_of="2026-09-30", run_type=p["run_type"],
                                 include_mass=p["include_mass"], include_maintenance=p["include_maintenance"])
            chart = next(c for c in state["charts"] if c["id"] == "E-C9")
            table = next(t for t in state["tables"] if t["id"] == "E-T5")
            observed.update(flagged=len(watch.data), chart_rows=chart["row_count"], table_rows=table["row_count"])
            assert chart["row_count"] == table["row_count"] == len(watch.data)
            assert chart["data_fingerprint"] == data_fingerprint(watch.data)
            kpi_area(page, directory, "asof-0930", screenshots)
            chart_shot(page, directory, "asof-0930-e-c9", 0, screenshots)
        elif number == 7:
            for tab in ("patterns", "drilldown", "early", "overview"):
                state = act(page, lambda tab=tab: button_group(page, TABS[tab], 0).click(), PAGE, tab=tab)
                assert f"tab={tab}" in page.url
                validate_e(page, state)
                states.append(state)
                capture_checked(page, directory, tab, screenshots, observed)
        observed.update(validate_e(page, state))
        states.append(state)

    run_case(browser, record_property, f"E-UI-{number}", EXPECT[number], body)


def test_e_sp_1(browser, record_property):
    """Chart background equals the page background within 3 per channel; no two visible series share a colour; the toolbar is hidden."""
    def body(page, directory, screenshots, states, observed):
        rows = []
        for tab in TABS:
            page.goto(BASE + "/Fan_health?" + urlencode({"debug": "1", "tab": tab}), wait_until="domcontentloaded")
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
                duplicates = duplicate_colors(charts.CHARTS[chart["id"]][1](result))
                if duplicates:
                    shared[chart["id"]] = duplicates
            rows.append({"tab": tab, "charts": charts_on_page.count(), "max_difference": worst, "visible_toolbars": toolbars,
                         "shared_colours": shared, "verdict": "pass" if worst <= 3 and not toolbars and not shared else "fail"})
            states.append(state)
            path = directory / f"{tab}.png"
            full_screenshot(page, path)
            screenshots.append(str(path.relative_to(ROOT)))
        observed["checks"] = rows
        assert not [r for r in rows if r["verdict"] == "fail"], rows
        assert sum(r["charts"] for r in rows) == 10

    run_case(browser, record_property, "E-SP-1", "Fan health page: chart background equals the page background within 3 per channel; no two visible series "
                                                 "in one chart share a colour; the Plotly toolbar is hidden", body)


SMOKE_PAGES = list(G_SMOKE) + [("Train detection", "Train_detection", "train_detection", "overview"), ("Fan health", "Fan_health", PAGE, "overview")]


def test_e_smoke(browser, record_property):
    """Home and every existing topic page (A, B, C, D, F, G, H) render without error with Topic E present."""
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

    run_case(browser, record_property, "E-SMOKE", "Home and every existing topic page render without error", body)
