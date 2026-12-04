"""EV-EDA-UI-H: Train detection (Topic H) H-UI-1 to H-UI-7, the H-SP-1 pixel and colour test and the H-SMOKE test of every page."""
from __future__ import annotations

import io
import json
import os
from datetime import datetime
import sys
from pathlib import Path
from urllib.parse import urlencode

os.environ.setdefault("EDA_ROUND", "round7")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd  # noqa: E402
import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from readiness import assert_clean, settle  # noqa: E402
from test_EV_EDA_UI import BASE, ROOT, chart_screenshot, screenshot_style  # noqa: E402
from test_EV_EDA_UI_B import button_group, type_date  # noqa: E402
from test_EV_EDA_UI_C import _pixel, act, navigate, run_case  # noqa: E402

from bettl_analytics import Filters, REGISTRY, run_analysis  # noqa: E402
from bettl_analytics.charts import topic_h as charts  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint, duplicate_colors  # noqa: E402
from bettl_analytics.queries import topic_h as h  # noqa: E402

if not REGISTRY["detection_heatmap"].chart_functions:
    charts.register_charts()

PAGE = "train_detection"
TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Early warning"}
H_DEFAULTS = {"track": "all", "speed": "all", "include_unavailable": False}
COUNTER_99 = "CSA110-CS013"   # Tube 1 track AB train detector 13, fault limit set to 99 (Data health)


def h_page(page, query=None, tab="overview", params=None):
    return navigate(page, "Train_detection", PAGE, query, tab, params or H_DEFAULTS)


def validate_h(page, state):
    filters = Filters(**state["filters"])
    p = state["params"]
    as_of = p.get("as_of", h.DEFAULT_AS_OF.isoformat())
    expected = {m.id: m.value for m in run_analysis("detection_kpis", filters, track=p["track"], speed=p["speed"],
                                                     include_unavailable=p["include_unavailable"], as_of=as_of).headline}
    actual = {m["id"]: m["value"] for m in state["kpis"]}
    assert actual == expected, (actual, expected)
    for chart in state["charts"]:
        result = run_analysis(chart["function_id"], filters, **chart.get("parameters", {}))
        assert chart["row_count"] == len(result.data), chart["id"]
        assert chart["data_fingerprint"] == data_fingerprint(result.data), chart["id"]
        page.locator('[data-testid="stPlotlyChart"] .gtitle').filter(has_text=chart["title"][:40]).first.wait_for(state="visible", timeout=15000)
    text = page.locator("body").inner_text()
    assert "Traceback" not in text and "KeyError" not in text and "StreamlitAPIException" not in text
    return {"kpis": actual, "charts": {c["id"]: c["row_count"] for c in state["charts"]}, "tables": {t["id"]: t["row_count"] for t in state["tables"]}}


def full_capture(page, path):
    """Full-page screenshot that provably covers the whole page (screenshot policy 8.3).

    Streamlit scrolls inside its main container, so the inner scrollers are expanded first. The image height must cover the
    container's scroll height and the last source note must lie inside the image; otherwise the viewport is enlarged to the
    content height and the screenshot is taken again.
    """
    assert_clean(page)
    style = screenshot_style(page)
    try:
        page.screenshot(path=str(path), full_page=True)
        measure = """() => {
          const main = document.querySelector('[data-testid="stMain"]') || document.body;
          const notes = [...document.querySelectorAll('[data-testid="stPlotlyChart"] .annotation-text')].filter(e => (e.textContent || '').startsWith('Source:'));
          const last = notes.length ? notes[notes.length - 1].getBoundingClientRect() : null;
          return {scroll: Math.max(main.scrollHeight, document.documentElement.scrollHeight, document.body.scrollHeight),
                  note_bottom: last ? last.bottom + window.scrollY : 0, notes: notes.length};
        }"""
        info = page.evaluate(measure)
        height = Image.open(path).height
        if height < info["scroll"] or height < info["note_bottom"]:
            viewport = page.viewport_size
            page.set_viewport_size({"width": viewport["width"], "height": int(max(info["scroll"], info["note_bottom"]) + 40)})
            page.wait_for_timeout(800)
            page.screenshot(path=str(path), full_page=True)
            page.set_viewport_size(viewport)
            info = {**page.evaluate(measure), "enlarged": True}
            height = Image.open(path).height
        info.update(image_height=height, covers=height >= info["scroll"] - 2 and height >= info["note_bottom"])
        assert info["covers"], info
        return info
    finally:
        style.evaluate("element => element.remove()")


def capture(page, directory, name, screenshots, observed=None):
    path = directory / f"{name}.png"
    info = full_capture(page, path)
    if observed is not None:
        observed.setdefault("full_page", {})[name] = info
    screenshots.append(str(path.relative_to(ROOT)))
    for index, chart in enumerate(page.locator('[data-testid="stPlotlyChart"]').all()):
        path = directory / f"{name}-chart-{index + 1}.png"
        chart_screenshot(page, chart, path)
        screenshots.append(str(path.relative_to(ROOT)))


def kpi_area(page, directory, name, screenshots):
    row = page.locator('[data-testid="stHorizontalBlock"]').filter(has=page.locator('[data-testid="stMetric"]')).first
    row.scroll_into_view_if_needed()
    path = directory / f"{name}-kpis.png"
    row.screenshot(path=str(path))
    screenshots.append(str(path.relative_to(ROOT)))


def chart_shot(page, directory, name, index, screenshots):
    path = directory / f"{name}.png"
    chart_screenshot(page, page.locator('[data-testid="stPlotlyChart"]').nth(index), path)
    screenshots.append(str(path.relative_to(ROOT)))


def busy_missed_window(code):
    """The weekday half hour (local) with the most missed checks of the detector, as 'YYYY-MM-DDTHH:MM' (clean checks, default period)."""
    b = h.base()
    row = b["det"].set_index("tag_code").loc[code]
    c = b["checks"]
    start, end = h._dates(Filters())
    m = c[(c["k"] == row["idx"]) & ~c["hit"] & ~c["excluded"] & (c["day"] >= h._day_no(start)) & (c["day"] <= h._day_no(end))]
    local = pd.to_datetime(m["tf"], unit="s", utc=True).dt.tz_convert(h.LOCAL)
    slot = (m["tf"] // 1800 * 1800).astype("int64")[(local.dt.day_of_week < 5).to_numpy()]  # epoch floor: no ambiguous hour
    slots = slot.value_counts().sort_index().sort_values(ascending=False, kind="stable")
    return datetime.fromtimestamp(int(slots.index[0]), tz=h.LOCAL).strftime("%Y-%m-%dT%H:%M"), int(slots.iloc[0])


EXPECT = {1: "Train detection overview, defaults: KPIs equal the function output; no error text",
          2: "Track AB: H-C1 and H-T2 limited to track AB and equal the function output",
          3: "Speed band fast: rates equal the function output",
          4: "Drill-down, a counter-99 detector (track AB detector 13) and a busy half hour: the passage chart renders with missed checks highlighted",
          5: "Include unavailable periods toggle: checks and misses change and equal the function output",
          6: "Early warning tab, as of typed 2026-09-30: watchlist equals the function output",
          7: "Click each tab: content renders; URL tab updates"}


@pytest.mark.parametrize("number", range(1, 8), ids=lambda n: f"H-UI-{n}")
def test_train_detection(number, browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = h_page(page)
        if number == 1:
            capture(page, directory, "overview", screenshots, observed)
        elif number == 2:
            state = act(page, lambda: button_group(page, "Track AB").click(), PAGE, params={**H_DEFAULTS, "track": "AB"})
            filters = Filters(**state["filters"])
            heat = run_analysis("detection_heatmap", filters, track="AB", speed="all", include_unavailable=False)
            summary = run_analysis("track_summary", filters, track="AB", speed="all", include_unavailable=False)
            tables = {t["id"]: t["row_count"] for t in state["tables"]}
            observed.update(heatmap_tracks=sorted({r["track"] for r in heat.data}), heatmap_rows=len(heat.data), t2_rows=tables.get("H-T2"),
                            t2_tracks=[r["track"] for r in summary.data])
            assert observed["heatmap_tracks"] == ["AB"] and len(heat.data) == 19 and tables["H-T2"] == len(summary.data) == 1
            kpi_area(page, directory, "track-ab", screenshots)
            chart_shot(page, directory, "track-ab-h-c1", 0, screenshots)
            chart_shot(page, directory, "track-ab-h-c2", 1, screenshots)
        elif number == 3:
            default_k2 = next(m["value"] for m in state["kpis"] if m["id"] == "H-K2")
            state = act(page, lambda: button_group(page, "Fast").click(), PAGE, params={**H_DEFAULTS, "speed": "fast"})
            k = {m["id"]: m["value"] for m in state["kpis"]}
            observed.update(k1_fast=k["H-K1"], k2_fast=k["H-K2"], k2_default=default_k2)
            assert k["H-K2"] < default_k2
            kpi_area(page, directory, "fast", screenshots)
            chart_shot(page, directory, "fast-h-c1", 0, screenshots)
            chart_shot(page, directory, "fast-h-c2", 1, screenshots)
        elif number == 4:
            state = act(page, lambda: button_group(page, TABS["drilldown"], 0).click(), PAGE, tab="drilldown")
            option = h.detector_options()[COUNTER_99]

            def choose():
                page.get_by_label("Detector", exact=True).click()
                page.keyboard.type("track AB train detector 13")
                page.get_by_role("option", name=option, exact=True).click()
            state = act(page, choose, PAGE, tab="drilldown", params={**H_DEFAULTS, "detector": COUNTER_99})
            window, missed = busy_missed_window(COUNTER_99)

            def type_window():
                field = page.get_by_label("Half hour starting at (local time, YYYY-MM-DDTHH:MM)", exact=True)
                field.fill(window)
                field.press("Enter")
            state = act(page, type_window, PAGE, tab="drilldown", params={**H_DEFAULTS, "detector": COUNTER_99, "window_start": window})
            passage = run_analysis("passage_view", Filters(**state["filters"]), detector=COUNTER_99, window_start=window, include_unavailable=False)
            chart = page.locator('[data-testid="stPlotlyChart"] .js-plotly-plot').first
            names = chart.evaluate("e => e.data.map(t => t.name)")
            crosses = chart.evaluate("e => e.data.filter(t => (t.name || '').startsWith('Missed')).reduce((n, t) => n + t.x.length, 0)")
            observed.update(detector=option, window=window, missed_in_window_expected=missed, traces=names, crosses=crosses,
                            missed_selected=passage.metric("H-C6-missed-selected"))
            assert any(n.startswith("Missed check") for n in names) and crosses == passage.metric("H-C6-missed")
            assert passage.metric("H-C6-missed-selected") == missed > 0
            chart_shot(page, directory, "counter99-h-c6", 0, screenshots)
            chart_shot(page, directory, "counter99-h-c7", 1, screenshots)
        elif number == 5:
            default = {m["id"]: m["value"] for m in state["kpis"]}
            state = act(page, lambda: page.get_by_text("Include unavailable periods", exact=True).click(), PAGE,
                        params={**H_DEFAULTS, "include_unavailable": True})
            k = {m["id"]: m["value"] for m in state["kpis"]}
            t1 = run_analysis("detector_catalogue", Filters(**state["filters"]), track="all", speed="all", include_unavailable=True)
            misses_on = sum(r["misses"] for r in t1.data)
            misses_off = sum(r["misses"] for r in run_analysis("detector_catalogue", Filters(), include_unavailable=False).data)
            observed.update(k1_default=default["H-K1"], k1_unavailable=k["H-K1"], misses_default=misses_off, misses_unavailable=misses_on,
                            t1_checks=sum(r["checks"] for r in t1.data))
            assert k["H-K1"] > default["H-K1"] and misses_on != misses_off and k["H-K1"] == observed["t1_checks"]
            kpi_area(page, directory, "unavailable", screenshots)
            chart_shot(page, directory, "unavailable-h-c1", 0, screenshots)
            chart_shot(page, directory, "unavailable-h-c2", 1, screenshots)
        elif number == 6:
            state = act(page, lambda: button_group(page, TABS["early"], 0).click(), PAGE, tab="early")
            state = act(page, lambda: type_date(page, "Watchlist as of", "2026-09-30"), PAGE, tab="early")
            assert state["params"]["as_of"] == "2026-09-30"
            watch = run_analysis("reliability_watchlist", Filters(**state["filters"]), as_of="2026-09-30", track="all", include_unavailable=False)
            chart = next(c for c in state["charts"] if c["id"] == "H-C8")
            table = next(t for t in state["tables"] if t["id"] == "H-T5")
            observed.update(flagged=len(watch.data), chart_rows=chart["row_count"], table_rows=table["row_count"], assessed=watch.metric("H-T5-assessed"),
                            k6=next(m["value"] for m in state["kpis"] if m["id"] == "H-K6"))
            assert chart["row_count"] == table["row_count"] == len(watch.data) == observed["k6"]
            assert chart["data_fingerprint"] == data_fingerprint(watch.data)
            kpi_area(page, directory, "asof-0930", screenshots)
            chart_shot(page, directory, "asof-0930-h-c8", 0, screenshots)
        elif number == 7:
            for tab in ("patterns", "drilldown", "early", "overview"):
                state = act(page, lambda tab=tab: button_group(page, TABS[tab], 0).click(), PAGE, tab=tab)
                assert f"tab={tab}" in page.url
                validate_h(page, state)
                states.append(state)
                capture(page, directory, tab, screenshots, observed)
        observed.update(validate_h(page, state))
        states.append(state)

    run_case(browser, record_property, f"H-UI-{number}", EXPECT[number], body)


def test_h_sp_1(browser, record_property):
    """Chart background equals the page background within 3 per channel; no two visible series share a colour; the toolbar is hidden."""
    def body(page, directory, screenshots, states, observed):
        rows = []
        for tab in TABS:
            page.goto(BASE + "/Train_detection?" + urlencode({"debug": "1", "tab": tab}), wait_until="domcontentloaded")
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
                duplicates = duplicate_colors(charts.CHARTS[chart["id"]](result))
                if duplicates:
                    shared[chart["id"]] = duplicates
            rows.append({"tab": tab, "charts": charts_on_page.count(), "max_difference": worst, "visible_toolbars": toolbars,
                         "shared_colours": shared, "verdict": "pass" if worst <= 3 and not toolbars and not shared else "fail"})
            states.append(state)
            path = directory / f"{tab}.png"
            observed.setdefault("full_page", {})[tab] = full_capture(page, path)
            screenshots.append(str(path.relative_to(ROOT)))
        observed["checks"] = rows
        assert not [r for r in rows if r["verdict"] == "fail"], rows
        assert sum(r["charts"] for r in rows) == 9

    run_case(browser, record_property, "H-SP-1", "Train detection page: chart background equals the page background within 3 per channel; no two visible "
                                                 "series in one chart share a colour; the Plotly toolbar is hidden", body)


SMOKE_PAGES = [("Home", "", "home", "home"), ("Warnings", "Warnings", "warnings", "overview"),
               ("Silent outages", "Silent_outages", "silent_outages", "overview"),
               ("Failure landscape", "Failure_landscape", "failure_landscape", "overview"),
               ("Pumps and standby assets", "Pumps_and_standby_assets", "pumps_standby", "overview"),
               ("Event replay", "Event_replay", "event_replay", "overview"),
               ("Data health", "Data_health", "data_health", "overview"),
               ("Train detection", "Train_detection", PAGE, "overview")]


def test_h_smoke(browser, record_property):
    """Home and every existing topic page (A, B, C, D, F, G) render without error with Topic H present."""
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

    run_case(browser, record_property, "H-SMOKE", "Home and every existing topic page render without error", body)
