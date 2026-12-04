"""EV-EDA-UI-F: Event replay F-UI-1 to F-UI-7 and the Topic D patch DP-UI-1, DP-UI-2."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_EV_EDA_UI import ROOT, chart_screenshot  # noqa: E402
from test_EV_EDA_UI_B import button_group  # noqa: E402
from test_EV_EDA_UI_C import act, capture, kpi_area, navigate, run_case  # noqa: E402
from test_EV_EDA_UI_D import D_DEFAULTS, PUMPS, TABS as D_TABS, d_page  # noqa: E402

from bettl_analytics import Filters, run_analysis  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint  # noqa: E402

EVENTS = "event_replay"
TABS = {"overview": "Overview", "timeline": "Timeline", "drilldown": "Drill-down", "early": "Recovery tracker"}
F_DEFAULTS = {"episode": "2026-07-15-2001", "window": "24h", "systems": [], "include_cascades": True}


def f_page(page, query=None, tab="overview", params=None):
    return navigate(page, "Event_replay", EVENTS, query, tab, params or F_DEFAULTS)


def f_params(state):
    p = state["params"]
    return {"episode": p["episode"], "systems": p["systems"] or None, "include_cascades": p["include_cascades"]}


def validate_f(page, state):
    filters = Filters(**state["filters"])
    expected = {m.id: m.value for m in run_analysis("event_kpis", filters, **f_params(state)).headline}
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


def choose(page, label, option):
    def action():
        page.get_by_label(label, exact=True).click()
        page.get_by_role("option", name=option, exact=True).click()
    return action


def option_text(episode):
    for row in run_analysis("event_episodes", Filters()).data:
        if row["episode"] == episode:
            return f"{row['start_local'][:10]} {row['start_local'][11:16]} ({row['label']})"
    raise KeyError(episode)


EXPECT = {1: "Event replay overview, defaults (15 July): KPIs equal the function output; no error text",
          2: "Episode selector: the 23 August episode; warning hours about 2.4; charts equal the function output",
          3: "Episode selector: the 8 July episode; label control-system-wide",
          4: "Tab recovery tracker, still unavailable after 72 hours: fire pump 1 listed",
          5: "Tab drill-down, system Tunnel ventilation: fans 1 to 8 shown in both tubes for 15 July",
          6: "Window 7 days after: F-C1 extends; lingering outages visible",
          7: "Click each tab: content renders; URL tab updates"}


@pytest.mark.parametrize("number", range(1, 8), ids=lambda n: f"F-UI-{n}")
def test_event_replay(number, browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = f_page(page)
        if number == 1:
            capture(page, directory, "overview", screenshots)
        elif number == 2:
            state = act(page, choose(page, "Event", option_text("2026-08-23-0231")), EVENTS, params={**F_DEFAULTS, "episode": "2026-08-23-0231"})
            observed["warning_hours"] = next(m["value"] for m in state["kpis"] if m["id"] == "F-K4")
            assert abs(observed["warning_hours"] - 2.4) < 0.1
            kpi_area(page, directory, "august", screenshots)
            capture(page, directory, "august", screenshots)
        elif number == 3:
            state = act(page, choose(page, "Event", option_text("2026-07-08-2113")), EVENTS, params={**F_DEFAULTS, "episode": "2026-07-08-2113"})
            observed["label"] = next(r["label"] for r in run_analysis("event_episodes", Filters()).data if r["episode"] == "2026-07-08-2113")
            assert observed["label"].startswith("control-system-wide") and "control-system-wide" in page.locator("body").inner_text()
            kpi_area(page, directory, "july8", screenshots)
            capture(page, directory, "july8", screenshots)
        elif number == 4:
            state = act(page, lambda: button_group(page, TABS["early"], 0).click(), EVENTS, tab="early")
            state = act(page, choose(page, "Still unavailable after", "72 hours"), EVENTS, tab="early")
            assert state["params"]["still_out_after"] == 72
            rows = run_analysis("event_still_out", Filters(**state["filters"]), episode="2026-07-15-2001", still_out_after=72).data
            observed["still_out"] = [r["component"] for r in rows if r["kind"] == "still_out"]
            assert "Fire main, fire pump 1" in observed["still_out"]
            path = directory / "still-72.png"
            chart_screenshot(page, page.locator('[data-testid="stPlotlyChart"]').first, path)
            screenshots.append(str(path.relative_to(ROOT)))
        elif number == 5:
            state = act(page, lambda: button_group(page, TABS["drilldown"], 0).click(), EVENTS, tab="drilldown")
            assert state["params"]["system"] == "JLA"
            detail = run_analysis("event_system_detail", Filters(**state["filters"]), episode="2026-07-15-2001", system="JLA")
            out = detail.chart_hint["components_out"]
            observed["fans_1_to_8"] = [c for c in out if c.split()[-1].isdigit() and int(c.split()[-1]) <= 8 and " fan " in c]
            assert len(observed["fans_1_to_8"]) == 16
            capture(page, directory, "drilldown", screenshots)
        elif number == 6:
            before = next(c for c in state["charts"] if c["id"] == "F-C1")["row_count"]
            state = act(page, choose(page, "Time window", "3 hours before to 7 days after"), EVENTS, params={**F_DEFAULTS, "window": "7d"})
            after = next(c for c in state["charts"] if c["id"] == "F-C1")
            curve = run_analysis("event_unavailable_curve", Filters(**state["filters"]), **after["parameters"])
            observed.update(rows_24h=before, rows_7d=after["row_count"], last_time=curve.data[-1]["time_local"] if curve.data else None)
            assert observed["last_time"] and observed["last_time"] >= "2026-07-22"
            path = directory / "window-7d.png"
            chart_screenshot(page, page.locator('[data-testid="stPlotlyChart"]').first, path)
            screenshots.append(str(path.relative_to(ROOT)))
        elif number == 7:
            for tab in ("timeline", "drilldown", "early", "overview"):
                state = act(page, lambda tab=tab: button_group(page, TABS[tab], 0).click(), EVENTS, tab=tab)
                assert f"tab={tab}" in page.url
                validate_f(page, state)
                states.append(state)
                capture(page, directory, tab, screenshots)
        observed.update(validate_f(page, state))
        states.append(state)

    run_case(browser, record_property, f"F-UI-{number}", EXPECT[number], body)


@pytest.mark.parametrize("number", (1, 2), ids=lambda n: f"DP-UI-{n}")
def test_topic_d_patch(number, browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = d_page(page)
        state = act(page, lambda: button_group(page, D_TABS["early"], 0).click(), PUMPS, tab="early")
        state = act(page, lambda: button_group(page, "Fans").click(), PUMPS, tab="early", params={**D_DEFAULTS, "asset_group": "fans"})
        filters = Filters(**state["filters"])
        if number == 1:
            rows = run_analysis("exercise_status", filters, asset_group="fans").data
            fan = next(r for r in rows if r["asset"] == "Tube 1 fan 14")
            observed.update(last_run_type=fan["last_run_type"], status=fan["status"], days=fan["days_since"])
            assert fan["never_exercised"] and fan["status"] == "overdue"
            assert "never exercised" in page.locator("body").inner_text()
        else:
            drawn = page.locator('[data-testid="stPlotlyChart"] .js-plotly-plot').nth(1).evaluate("e => e.data.map(t => t.name)")
            observed["legend"] = drawn
            assert any(name and "night operation" in name for name in drawn)
        capture(page, directory, "early-fans", screenshots)
        states.append(state)

    run_case(browser, record_property, f"DP-UI-{number}",
             {1: "Pumps and standby assets, fans, exercise monitor: tube 1 fan 14 never exercised and overdue",
              2: "Same view: night operation appears as a run type in D-C9"}[number], body)
