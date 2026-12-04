"""EV-EDA-UI-D: Pumps and standby assets D-UI-1 to D-UI-7 and the Topic C patch CP-UI-1 to CP-UI-3."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from readiness import read_debug  # noqa: E402
from test_EV_EDA_UI import ROOT, chart_screenshot  # noqa: E402
from test_EV_EDA_UI_B import button_group, type_date  # noqa: E402
from test_EV_EDA_UI_C import (C_DEFAULTS, FAIL, O_DEFAULTS, OUTAGES, act, c_page, capture, kpi_area, navigate, o_page,  # noqa: E402
                              run_case)

from bettl_analytics import Filters, run_analysis  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint  # noqa: E402

PUMPS = "pumps_standby"
TABS = {"overview": "Overview", "patterns": "Patterns", "drilldown": "Drill-down", "early": "Exercise monitor"}
D_DEFAULTS = {"asset_group": "drainage", "policy": 90, "as_of": "2026-10-27", "include_maintenance": False, "include_mass": False}


def d_page(page, query=None, tab="overview", params=None):
    return navigate(page, "Pumps_and_standby_assets", PUMPS, query, tab, params or D_DEFAULTS)


def d_kpi_params(state):
    p = state["params"]
    return {"asset_group": p["asset_group"], "policy": p["policy"], "as_of": p["as_of"],
            "include_maintenance": p["include_maintenance"], "include_mass": p["include_mass"]}


def validate_d(page, state):
    filters = Filters(**state["filters"])
    expected = {m.id: m.value for m in run_analysis("pump_kpis", filters, **d_kpi_params(state)).headline}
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


def choose_location(page, label):
    def action():
        page.locator('[data-testid="stSidebar"] [data-testid="stSelectbox"]').first.click()
        page.get_by_role("option", name=label, exact=True).click()
    return action


EXPECT = {1: "Overview defaults: KPIs equal the function output; no error text",
          2: "Location south cellar: only south shown; counts equal the function output",
          3: "Asset group fans, tab exercise monitor: D-C8 and D-C9 show 32 fans; tube 1 fan 14 has no run (or the observed result)",
          4: "Policy 365 days: status counts equal the function output",
          5: "Drill-down south pump 3 on 2026-10-25 (typed): timeline renders; rows equal D-T5",
          6: "Include maintenance mode toggle: counts equal the function output",
          7: "Click each tab: content renders; URL tab updates"}


@pytest.mark.parametrize("number", range(1, 8), ids=lambda n: f"D-UI-{n}")
def test_pumps(number, browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = d_page(page)
        if number == 1:
            capture(page, directory, "overview", screenshots)
        elif number == 2:
            state = act(page, choose_location(page, "South pump cellar"), PUMPS)
            assert state["filters"]["location"] == "T.95"
            share = next(c for c in state["charts"] if c["id"] == "D-C1")
            rows = run_analysis("pump_share", Filters(**state["filters"])).data
            observed.update(cellars=sorted({r["cellar"] for r in rows}), starts=next(m["value"] for m in state["kpis"] if m["id"] == "D-K1"))
            assert observed["cellars"] == ["South cellar"] and share["row_count"] == 3
            assert not any(m["id"].endswith("-north") for m in state["kpis"])
            kpi_area(page, directory, "south", screenshots)
            capture(page, directory, "south", screenshots)
        elif number == 3:
            state = act(page, lambda: button_group(page, TABS["early"], 0).click(), PUMPS, tab="early")
            state = act(page, lambda: button_group(page, "Fans").click(), PUMPS, tab="early", params={**D_DEFAULTS, "asset_group": "fans"})
            charts = {c["id"]: c for c in state["charts"]}
            history = run_analysis("exercise_history", Filters(**state["filters"]), asset_group="fans")
            fan14 = [r for r in history.data if r["kind"] == "run" and r["asset"] == "Tube 1 fan 14"]
            observed.update(d_c8_rows=charts["D-C8"]["row_count"], d_c9_assets=sum(1 for r in history.data if r["kind"] == "asset"),
                            fan14_runs=[(r["start_local"], r["duration_s"], r["run_type"]) for r in fan14])
            assert charts["D-C8"]["row_count"] == 32 and observed["d_c9_assets"] == 32
            capture(page, directory, "early-fans", screenshots)
        elif number == 4:
            state = act(page, lambda: button_group(page, TABS["early"], 0).click(), PUMPS, tab="early")
            def choose():
                page.get_by_label("Exercise policy for pumps", exact=True).click()
                page.get_by_role("option", name="365 days", exact=True).click()
            state = act(page, choose, PUMPS, tab="early", params={**D_DEFAULTS, "policy": 365})
            status = run_analysis("exercise_status", Filters(**state["filters"]), asset_group="drainage", policy=365, as_of="2026-10-27")
            counts = {m.id: m.value for m in status.headline if m.id in ("D-S6-OK", "D-S6-due", "D-S6-overdue")}
            observed["status_counts"] = counts
            assert next(m["value"] for m in state["kpis"] if m["id"] == "D-K5") == counts["D-S6-due"] + counts["D-S6-overdue"]
            path = directory / "status-365.png"
            chart_screenshot(page, page.locator('[data-testid="stPlotlyChart"]').first, path)
            screenshots.append(str(path.relative_to(ROOT)))
            kpi_area_safe(page, directory, screenshots)
        elif number == 5:
            state = act(page, lambda: button_group(page, TABS["drilldown"], 0).click(), PUMPS, tab="drilldown")
            # 2026-10-25 is the default, so another day is typed first to make the typed value a real change.
            state = act(page, lambda: type_date(page, "Day", "2026-10-24"), PUMPS, tab="drilldown")
            assert state["params"]["day"] == "2026-10-24"
            state = act(page, lambda: type_date(page, "Day", "2026-10-25"), PUMPS, tab="drilldown")
            assert state["params"]["pump"] == "south_3" and state["params"]["day"] == "2026-10-25"
            detail = run_analysis("pump_day_detail", Filters(**state["filters"]), pump="south_3", day="2026-10-25")
            table = next(t for t in state["tables"] if t["id"] == "D-T5")
            observed.update(runs=detail.n, table_rows=table["row_count"])
            assert table["row_count"] == detail.n == 383
            capture(page, directory, "drilldown", screenshots)
        elif number == 6:
            default = next(m["value"] for m in state["kpis"] if m["id"] == "D-K1")
            state = act(page, lambda: page.get_by_text("Include maintenance mode", exact=True).click(), PUMPS, params={**D_DEFAULTS, "include_maintenance": True})
            observed.update(starts_default=default, starts_with_maintenance=next(m["value"] for m in state["kpis"] if m["id"] == "D-K1"))
            assert observed["starts_with_maintenance"] >= default
            kpi_area(page, directory, "maintenance", screenshots)
        elif number == 7:
            for tab in ("patterns", "drilldown", "early", "overview"):
                state = act(page, lambda tab=tab: button_group(page, TABS[tab], 0).click(), PUMPS, tab=tab)
                assert f"tab={tab}" in page.url
                validate_d(page, state)
                states.append(state)
                capture(page, directory, tab, screenshots)
        observed.update(validate_d(page, state))
        states.append(state)

    run_case(browser, record_property, f"D-UI-{number}", EXPECT[number], body)


def kpi_area_safe(page, directory, screenshots):
    if page.locator('[data-testid="stMetric"]').count():
        kpi_area(page, directory, "policy-365", screenshots)


# ---------------------------------------------------------------- CP-UI

def test_cp_ui_1_outages_maintenance(browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = o_page(page, params=O_DEFAULTS)
        default = {m["id"]: m["value"] for m in state["kpis"]}
        state = act(page, lambda: page.get_by_text("Include maintenance mode", exact=True).click(), OUTAGES, params={**O_DEFAULTS, "include_maintenance": True})
        actual = {m["id"]: m["value"] for m in state["kpis"]}
        p = state["params"]
        expected = {m.id: m.value for m in run_analysis("outage_kpis", Filters(**state["filters"]), systems=p["systems"] or None, outage_type=p["outage_type"],
                                                        min_outage=p["min_outage"], include_limited=p["include_limited"], chain=p["chain"],
                                                        include_mass=p["include_mass"], include_maintenance=True).headline}
        observed.update(kpis_default=default, kpis_with_maintenance=actual)
        assert actual == expected
        kpi_area(page, directory, "maintenance", screenshots)
        states.append(state)
    run_case(browser, record_property, "CP-UI-1", "Silent outages, include maintenance toggle: KPIs equal the function output", body)


def test_cp_ui_2_failures_non_equipment(browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = c_page(page, params=C_DEFAULTS)
        state = act(page, lambda: page.get_by_text("Include non-equipment", exact=True).click(), FAIL, params={**C_DEFAULTS, "include_non_equipment": True})
        p = state["params"]
        params = {"definition": p["definition"], "include_mass": p["include_mass"], "min_failure": p["min_failure"], "systems": p["systems"] or None,
                  "include_maintenance": p["include_maintenance"], "include_non_equipment": True}
        summary = run_analysis("system_failure_summary", Filters(**state["filters"]), **params).data
        expected = {m.id: m.value for m in run_analysis("failure_kpis", Filters(**state["filters"]), **params).headline}
        actual = {m["id"]: m["value"] for m in state["kpis"]}
        observed.update(kpis=actual, availability_indicator=[r["failures"] for r in summary if r["system_code"] == "BI"])
        assert actual == expected and observed["availability_indicator"]
        assert "Availability indicator" in page.locator("body").inner_text()
        capture(page, directory, "non-equipment", screenshots, charts=False)
        states.append(state)
    run_case(browser, record_property, "CP-UI-2", "Failure landscape, include non-equipment: the availability indicator appears; counts equal the function output", body)


def test_cp_ui_3_lift_scheduled(browser, record_property):
    def body(page, directory, screenshots, states, observed):
        state = c_page(page, tab="drilldown", query={"comp": "*T.02=SMC000EA02"})
        assert state["params"]["component"] == "*T.02=SMC000EA02"
        chart = next(c for c in state["charts"] if c["id"] == "C-C7")
        history = run_analysis("component_history", Filters(**state["filters"]), **chart["parameters"])
        scheduled = sum(1 for r in history.data if r["kind"] == "scheduled")
        drawn = page.locator('[data-testid="stPlotlyChart"] .js-plotly-plot').first.evaluate("e => e.data.map(t => t.name)")
        observed.update(scheduled_segments=scheduled, legend=drawn, title=chart["title"])
        assert scheduled > 0 and any("Scheduled outage" in (name or "") for name in drawn)
        capture(page, directory, "lift", screenshots)
        states.append(state)
    run_case(browser, record_property, "CP-UI-3", "Failure landscape drill-down, platform lift: scheduled pattern flagged in C-C7", body)
