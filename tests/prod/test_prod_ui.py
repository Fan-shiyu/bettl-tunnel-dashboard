"""PR-UI: production dashboard browser tests (round 9, prompt sections 7.2 to 7.4) on port 8610.

PR-UI-1 to PR-UI-12, PR-SP-1, the layout budgets (PR-LB-<page>) and the screenshots (full page per page, one per chart).
Readiness follows the earlier rounds: status widget hidden, no skeletons, charts rendered, stable run counter and a debug
JSON with the intended page, filters and parameters. KPIs and chart fingerprints are compared with the registered functions.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlencode, urlparse

os.environ.setdefault("EDA_ROUND", "round9")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "ui"))

import plotly.io as pio  # noqa: E402
import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from readiness import assert_clean, read_debug, settle  # noqa: E402

from bettl_analytics import Filters, run_analysis  # noqa: E402
from bettl_analytics.charts.helpers import data_fingerprint, duplicate_colors  # noqa: E402
from bettl_analytics.queries import production  # noqa: E402

BASE = os.environ.get("PROD_BASE_URL", "http://127.0.0.1:8610")
OUT = ROOT / "prod_output" / os.environ.get("PROD_OUT", "round9")
SHOTS = OUT / "screenshots"
PAGES = ["Watch_now", "Warnings", "Safety_margin", "Standby_assets", "Train_detection", "Event_replay", "Failures_and_priorities",
         "Data_health", "Component", "Ask", "Methods"]
TALL = {"Component", "Train_detection"}
ALLOWED_TABLES = {"P1-T1", "P6-T1", "P8-T1"}
PAGE_BG = (248, 250, 252)  # #F8FAFC, .streamlit/config.toml
FAN14, CB2, PA, PUMP3 = "*T.10=JLA100JL14", "*T.21=CSA210-CS002", "*T.92=PJA000EA01", "*T.81=JPA600-JP003"


# ---------------------------------------------------------------- harness helpers
@contextlib.contextmanager
def case(browser, record_property, test_id, width=1440):
    """One browser page per test; records test_id, observed values and the screenshot list (for the manifest)."""
    directory = SHOTS / test_id
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("*"):
        old.unlink()
    context = browser.new_context(viewport={"width": width, "height": 900})
    page = context.new_page()
    record = {"test_id": test_id, "screenshot_paths": [], "observed": {}}
    record_property("test_id", test_id)
    try:
        yield page, directory, record
    finally:
        record_property("observed", json.dumps(record["observed"], default=str)[:4000])
        record_property("screenshot_paths", json.dumps(record["screenshot_paths"]))
        (directory / "PR-UI-state.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
        context.close()


def goto(page, path, query=None, intended=None, params=None):
    query = {"debug": "1", **(query or {})}
    page.goto(f"{BASE}/{path}?{urlencode(query)}", wait_until="domcontentloaded")
    return settle(page, 0, intended=intended, page_name=path.lower(), params=params, timeout=240000)


def wait_change(page, state, path, intended=None, params=None):
    return settle(page, state["run_counter"], intended=intended, page_name=path.lower(), params=params, timeout=240000)


def validate(state):
    """KPIs and chart fingerprints equal the registered functions for the state's filters and parameters."""
    filters = Filters(**state["filters"])
    for kpi in state["kpis"]:
        result = run_analysis(kpi["function_id"], filters, **kpi["parameters"])
        assert result.metric(kpi["metric"]) == kpi["value"], (kpi["id"], kpi["value"], result.metric(kpi["metric"]))
    for chart in state["charts"]:
        result = run_analysis(chart["function_id"], filters, **chart["parameters"])
        assert chart["row_count"] == len(result.data), chart["id"]
        assert chart["data_fingerprint"] == data_fingerprint(result.data), chart["id"]
    return {"kpis": {k["id"]: k["value"] for k in state["kpis"]}, "charts": {c["id"]: c["row_count"] for c in state["charts"]},
            "tables": {t["id"]: t["row_count"] for t in state["tables"]}}


def expanded(page):
    return page.add_style_tag(content="""
      html, body, #root, .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] {
        height: auto !important; min-height: 100vh !important; overflow: visible !important; }
      [data-testid="stAppViewContainer"] { position: relative !important; }
      [data-testid="stMain"] { display: block !important; }""")


def full_capture(page, path, record):
    """Whole page: the viewport is enlarged to the main container's scroll height before the capture, and the image is checked."""
    assert_clean(page)
    # A page with a chat input (Ask) renders its main area as stAppScrollToBottomContainer instead of stMain.
    height = page.evaluate("document.querySelector('[data-testid=\"stMain\"], [data-testid=\"stAppScrollToBottomContainer\"]').scrollHeight")
    viewport = page.viewport_size
    page.set_viewport_size({"width": viewport["width"], "height": int(min(max(height, 900), 9000))})
    page.wait_for_timeout(1200)
    try:
        page.locator('[data-testid="stMain"], [data-testid="stAppScrollToBottomContainer"]').first.screenshot(path=str(path), animations="disabled")
    finally:
        page.set_viewport_size(viewport)
        page.wait_for_timeout(400)
    image_height = Image.open(path).height
    assert image_height >= height - 4, (image_height, height)
    record["screenshot_paths"].append(str(path.relative_to(ROOT)))
    return {"scroll_height": height, "image_height": image_height}


def chart_captures(page, directory, prefix, record, state):
    header = page.add_style_tag(content='[data-testid="stHeader"] { visibility: hidden !important; }')
    try:
        for chart in state["charts"]:
            element = page.locator(f'.st-key-el-{chart["id"]} [data-testid="stPlotlyChart"]').first
            element.scroll_into_view_if_needed()
            path = directory / f"{prefix}-{chart['id']}.png"
            element.screenshot(path=str(path), animations="disabled")
            record["screenshot_paths"].append(str(path.relative_to(ROOT)))
    finally:
        header.evaluate("e => e.remove()")


def select_option(page, label, text, search=None):
    box = page.locator('[data-testid="stMain"] [data-testid="stSelectbox"]').filter(has_text=label).first
    box.click()
    if search:
        page.keyboard.type(search, delay=30)
    page.get_by_role("option").filter(has_text=text).first.click()


def type_date(page, label, text, scope="stSidebar"):
    """Typed date (Streamlit's segmented date field): year, month and day segments, then Enter."""
    field = page.locator(f'[data-testid="{scope}"]').get_by_label(label, exact=True)
    field.click()
    for segment_type, value in zip(("year", "month", "day"), text.split("-")):
        segment = field.locator(f'[data-type="{segment_type}"]')
        segment.click()
        for _ in range(4):
            if not any(character.isdigit() for character in segment.inner_text()):
                break
            segment.press("Delete")
        segment.press_sequentially(value, delay=100)
    field.locator('[data-type="day"]').press("Enter")
    page.locator("h1").first.click()


LAYOUT_JS = """() => {
  const main = document.querySelector('[data-testid="stMain"], [data-testid="stAppScrollToBottomContainer"]');
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const outside = e => !e.closest('[class*="st-key-chrome-"], [class*="st-key-el-"], [class*="st-key-tools-"]');
  const widgets = '[data-testid="stSelectbox"], [data-testid="stDateInput"], [data-testid="stTextArea"], [data-testid="stTextInput"], ' +
                  '[data-testid="stButtonGroup"], [data-testid="stSlider"], [data-testid="stRadio"], [data-testid="stMultiSelect"], ' +
                  '[data-testid="stCheckbox"], [data-testid="stToggle"], [data-testid="stNumberInput"]';
  const texts = [...main.querySelectorAll('[data-testid="stMarkdown"], [data-testid="stCaptionContainer"], [data-testid="stAlert"]')]
      .filter(e => outside(e) && vis(e) && (e.innerText || '').trim().length > 0 && !e.querySelector('#debug-json'));
  return {kpis: main.querySelectorAll('[data-testid="stMetric"]').length,
          tables: [...main.querySelectorAll('[data-testid="stDataFrame"], [data-testid="stTable"]')].filter(vis).length,
          table_ids: [...main.querySelectorAll('[class*="st-key-el-"]')].filter(e => e.querySelector('[data-testid="stDataFrame"], [data-testid="stTable"]'))
                       .map(e => [...e.classList].find(c => c.startsWith('st-key-el-')).slice(10)),
          expanders: main.querySelectorAll('[data-testid="stExpander"]').length,
          controls: [...main.querySelectorAll(widgets)].filter(e => outside(e) && vis(e)).length,
          text_blocks: texts.length, text_samples: texts.map(e => e.innerText.trim().slice(0, 60)),
          height: main.scrollHeight};
}"""

CLIP_JS = """() => {
  const main = document.querySelector('[data-testid="stMain"], [data-testid="stAppScrollToBottomContainer"]');
  const problems = [];
  if (document.documentElement.scrollWidth > window.innerWidth + 1) problems.push('document overflows sideways');
  if (main.scrollWidth > main.clientWidth + 1) problems.push('main overflows sideways');
  for (const e of main.querySelectorAll('[data-testid="stMetricLabel"] p, [data-testid="stMetricValue"] div, [data-testid="stMetricDelta"] div, h1, .prod-chip'))
    if (e.scrollWidth > e.clientWidth + 1) problems.push('clipped: ' + e.innerText.slice(0, 40));
  for (const svg of main.querySelectorAll('[data-testid="stPlotlyChart"] svg.main-svg:first-of-type')) {
    const box = svg.getBoundingClientRect();
    const root = svg.parentElement;
    for (const t of root.querySelectorAll('.gtitle, .legendtext, .xtick text, .ytick text, .g-xtitle text, .g-ytitle text, .annotation-text')) {
      const r = t.getBoundingClientRect();
      if (r.width === 0) continue;
      if (r.left < box.left - 2 || r.right > box.right + 2 || r.top < box.top - 2 || r.bottom > box.bottom + 2)
        problems.push('chart text outside its chart: ' + (t.textContent || '').slice(0, 40));
    }
  }
  return problems;
}"""


def figures(page):
    out = []
    for text in page.evaluate("""() => [...document.querySelectorAll('[data-testid="stPlotlyChart"] .js-plotly-plot')]
        .map(gd => JSON.stringify({data: gd.data, layout: {template: null, showlegend: gd.layout.showlegend}}))"""):
        out.append(pio.from_json(text, skip_invalid=True))
    return out


def pixel(png, x, y, size=6):
    image = Image.open(io.BytesIO(png)).convert("RGB")
    x, y = max(0, min(x, image.width - size)), max(0, min(y, image.height - size))
    pixels = [image.getpixel((x + dx, y + dy)) for dx in range(size) for dy in range(size)]
    return tuple(sorted(channel)[len(pixels) // 2] for channel in zip(*pixels))


# ---------------------------------------------------------------- PR-UI-1: every page at defaults, screenshots and layout budgets
@pytest.mark.parametrize("path", PAGES)
def test_pr_ui_1_pages(browser, record_property, path):
    with case(browser, record_property, f"PR-UI-1-{path}") as (page, directory, record):
        state = goto(page, path)
        text = page.locator("body").inner_text()
        assert "Traceback" not in text and page.locator('[data-testid="stException"]').count() == 0
        record["observed"]["values"] = validate(state)
        record["observed"]["elements"] = [e["id"] for e in state["elements"]]
        record["observed"]["capture"] = full_capture(page, directory / f"{path}.png", record)
        chart_captures(page, directory, path, record, state)
        # every element has its anchor; KPIs carry the explanation as a label tooltip (round 10), charts and tables the info icon and Ask link
        for element in state["elements"]:
            box = page.locator(f'.st-key-el-{element["id"]}')
            assert box.count() == 1 and page.locator(f'[id="{element["id"]}"]').count() == 1, element["id"]
            if element["kind"] == "KPI":
                assert box.locator('[data-testid="stTooltipIcon"]').count() >= 1, element["id"]
                continue
            # Round 11 (U2): two identical icon-only buttons, info (dialog) and Ask.
            assert box.locator(f'.st-key-info-{element["id"]} button').count() >= 1, element["id"]
            assert box.locator(f'.st-key-ask-{element["id"]} button').count() >= 1, element["id"]


@pytest.mark.parametrize("path", PAGES)
def test_pr_lb_layout_budget(browser, record_property, path):
    with case(browser, record_property, f"PR-LB-{path}") as (page, directory, record):
        state = goto(page, path)
        numbers = page.evaluate(LAYOUT_JS)
        numbers["debug_tables"] = [t["id"] for t in state["tables"]]
        record["observed"] = numbers
        limit = 3500 if path in TALL else 3000
        assert numbers["kpis"] <= 4 and len(state["kpis"]) <= 4
        assert set(numbers["table_ids"]) <= ALLOWED_TABLES and set(numbers["debug_tables"]) <= ALLOWED_TABLES and numbers["tables"] <= 1
        assert numbers["expanders"] == 0 and numbers["controls"] <= 2 and numbers["text_blocks"] <= 2
        assert numbers["height"] <= limit, numbers["height"]


# ---------------------------------------------------------------- PR-UI-2 and PR-UI-3: Watch now
def test_pr_ui_2_as_of(browser, record_property):
    with case(browser, record_property, "PR-UI-2") as (page, directory, record):
        state = goto(page, "Watch_now")
        type_date(page, "As of", "2026-08-01", scope="stMain")
        state = wait_change(page, state, "Watch_now", params={"asof": "2026-08-01"})
        validate(state)
        items = run_analysis("watch_now_items", Filters(**state["filters"]), as_of="2026-08-01")
        record["observed"] = {"params": state["params"], "long_outage": items.metric("P1-C1-long-outage"), "chart": state["charts"][0]}
        full_capture(page, directory / "watch-now-2026-08-01.png", record)
        assert items.metric("P1-C1-long-outage") == 14
        assert state["charts"][0]["parameters"] == {"as_of": "2026-08-01"}


def test_pr_ui_3_bar_opens_component(browser, record_property):
    with case(browser, record_property, "PR-UI-3") as (page, directory, record):
        goto(page, "Watch_now")
        found = page.evaluate("""(key) => {
          for (const trace of document.querySelectorAll('.st-key-el-P1-C1 .trace.bars')) {
            const data = trace.__data__ && trace.__data__[0] && trace.__data__[0].trace;
            for (const point of trace.querySelectorAll('.point')) {
              const i = point.__data__.i;
              if (data && data.customdata && data.customdata[i] && data.customdata[i][0] === key) { point.setAttribute('data-target', '1'); return true; }
            }
          }
          return false; }""", FAN14)
        assert found
        page.locator('.st-key-el-P1-C1 [data-target="1"]').click(force=True)
        state = settle(page, 0, page_name="component", params={"comp": FAN14}, timeout=240000)
        record["observed"] = {"url": page.url, "params": state["params"], "title": state["charts"][0]["title"]}
        full_capture(page, directory / "component-from-bar.png", record)
        assert parse_qs(urlparse(page.url).query)["comp"] == [FAN14]
        validate(state)


# ---------------------------------------------------------------- PR-UI-4: Event replay, 23 August
def test_pr_ui_4_event(browser, record_property):
    with case(browser, record_property, "PR-UI-4") as (page, directory, record):
        state = goto(page, "Event_replay")
        before = {k["id"]: k["value"] for k in state["kpis"]}
        select_option(page, "Event", "23 August 2026")
        state = wait_change(page, state, "Event_replay")
        after = validate(state)["kpis"]
        record["observed"] = {"episode": state["params"]["episode"], "before": before, "after": after}
        full_capture(page, directory / "event-23-august.png", record)
        assert state["params"]["episode"].startswith("2026-08-23") and after != before


# ---------------------------------------------------------------- PR-UI-5: lens Warning
def test_pr_ui_5_lens(browser, record_property):
    with case(browser, record_property, "PR-UI-5") as (page, directory, record):
        state = goto(page, "Failures_and_priorities")
        page.locator('[data-testid="stMain"] [data-testid="stButtonGroup"]').get_by_text("Warnings", exact=True).click()
        state = wait_change(page, state, "Failures_and_priorities", params={"lens": "warning"})
        validate(state)
        top = [r["component"] for r in run_analysis("priority_ranking", Filters(**state["filters"]), lens="warning", mark_repeat=True).data[:3]]
        record["observed"] = {"lens": state["params"]["lens"], "top3": top}
        full_capture(page, directory / "lens-warning.png", record)
        chart_captures(page, directory, "lens-warning", record, {"charts": [c for c in state["charts"] if c["id"] == "P7-C3"]})
        assert any("Public address" in t for t in top)


# ---------------------------------------------------------------- PR-UI-6: Component page for the 4 test components
EXPECTED_LANES = {FAN14: {"Failures", "Outage chains", "Relapses", "Runs"}, CB2: {"Failures", "Outage chains", "Relapses"},
                  PA: {"Failures", "Outage chains", "Warnings it drove"}, PUMP3: {"Runs", "Outage chains"}}


def test_pr_ui_6_components(browser, record_property):
    with case(browser, record_property, "PR-UI-6") as (page, directory, record):
        for n, (key, lanes) in enumerate(EXPECTED_LANES.items()):
            if n == 1:   # one component chosen by typing in the searchable control
                state = goto(page, "Component")
                select_option(page, "Component", "Tube 2 track CB train detector 2", search="CB train detector 2")
                state = wait_change(page, state, "Component", params={"comp": key})
            else:
                state = goto(page, "Component", {"comp": key}, params={"comp": key})
            validate(state)
            ticks = set(page.evaluate("() => [...document.querySelectorAll('.st-key-el-P9-C1 .ytick text')].map(t => t.textContent)"))
            record["observed"][key] = {"lanes": sorted(ticks), "charts": [c["id"] for c in state["charts"]]}
            full_capture(page, directory / f"component-{n + 1}.png", record)
            assert lanes <= ticks, (key, ticks)
            if key == CB2:
                assert any(c["id"] == "P9-C2" and c["function_id"] == "detector_daily_rate" for c in state["charts"])


# ---------------------------------------------------------------- PR-UI-7: Safety margin, Tube 2 ventilation
def test_pr_ui_7_rule_group(browser, record_property):
    with case(browser, record_property, "PR-UI-7") as (page, directory, record):
        state = goto(page, "Safety_margin")
        select_option(page, "Rule group", "Tube 2 ventilation")
        state = wait_change(page, state, "Safety_margin", params={"group": "RG-2"})
        validate(state)
        detail = run_analysis("rule_group_detail", Filters(**state["filters"]), rule_group="RG-2")
        members = detail.chart_hint["members"]
        names = [m.get("component", m) if isinstance(m, dict) else m for m in members]
        record["observed"] = {"members": len(members), "sample": names[:3]}
        full_capture(page, directory / "tube-2-ventilation.png", record)
        chart_captures(page, directory, "rg2", record, {"charts": [c for c in state["charts"] if c["id"] == "P3-C2"]})
        assert len(members) == 16 and all("Tube 2 fan" in str(n) for n in names)


# ---------------------------------------------------------------- PR-UI-8: Train detection, another detector
def test_pr_ui_8_detector(browser, record_property):
    with case(browser, record_property, "PR-UI-8") as (page, directory, record):
        state = goto(page, "Train_detection")
        before = next(c for c in state["charts"] if c["id"] == "P5-C4")
        select_option(page, "Detector", "Tube 1 track AB train detector 13", search="AB train detector 13")
        state = wait_change(page, state, "Train_detection", params={"det": "CSA110-CS013"})
        validate(state)
        after = next(c for c in state["charts"] if c["id"] == "P5-C4")
        record["observed"] = {"before": before["title"], "after": after["title"]}
        chart_captures(page, directory, "detector-ab13", record, {"charts": [after]})
        assert after["data_fingerprint"] != before["data_fingerprint"] and after["parameters"]["detector"] == "CSA110-CS013"


# ---------------------------------------------------------------- PR-UI-9: focus link
def test_pr_ui_9_focus(browser, record_property):
    with case(browser, record_property, "PR-UI-9") as (page, directory, record):
        state = goto(page, "Warnings", {"focus": "P2-C2"})
        page.wait_for_function("document.body.dataset.prodFocus === 'P2-C2'", timeout=30000)
        info = page.evaluate("() => ({outline: document.body.dataset.prodFocusOutline, in_view: document.body.dataset.prodFocusInView})")
        path = directory / "focus-P2-C2.png"
        page.screenshot(path=str(path))
        record["screenshot_paths"].append(str(path.relative_to(ROOT)))
        page.wait_for_function("document.body.dataset.prodFocusDone === 'P2-C2'", timeout=10000)
        record["observed"] = {**info, "debug_focus": state.get("focus")}
        assert state.get("focus") == "P2-C2" and "solid" in info["outline"]
        assert info["in_view"] == "true"


# ---------------------------------------------------------------- PR-UI-10: Ask link
def test_pr_ui_10_ask(browser, record_property):
    with case(browser, record_property, "PR-UI-10") as (page, directory, record):
        goto(page, "Warnings", {"from": "2026-07-01", "to": "2026-10-27", "loc": "T.10"}, intended={"date_from": "2026-07-01", "location": "T.10"})
        page.locator('.st-key-ask-P2-C1 button').first.click()
        state = settle(page, 0, page_name="ask", params={"question": "Explain this chart"}, timeout=240000)
        query = parse_qs(urlparse(page.url).query)
        question = state["params"].get("question")  # round 10: the prefilled question runs once; the debug JSON keeps it
        record["observed"] = {"url": page.url, "context": state["params"].get("context"), "question": question, "filters": state["filters"]}
        full_capture(page, directory / "ask-P2-C1.png", record)
        assert query["context"] == ["P2-C1"] and query["from"] == ["2026-07-01"] and query["loc"] == ["T.10"]
        assert state["filters"]["date_from"] == "2026-07-01" and state["filters"]["location"] == "T.10"
        assert question == "Explain this chart"


# ---------------------------------------------------------------- PR-UI-11: global date range
def test_pr_ui_11_dates(browser, record_property):
    intended = {"date_from": "2026-09-01", "date_to": "2026-10-27"}
    with case(browser, record_property, "PR-UI-11") as (page, directory, record):
        state = goto(page, "Watch_now")
        type_date(page, "Date from", "2026-09-01")
        state = wait_change(page, state, "Watch_now", intended={"date_from": "2026-09-01"})
        for path in PAGES:
            if path != "Watch_now":
                page.locator('[data-testid="stSidebar"] a').filter(has_text=path.replace("_", " ")).first.click()
            state = settle(page, 0, intended=intended, page_name=path.lower(), timeout=240000)
            assert page.locator('[data-testid="stException"]').count() == 0, path
            record["observed"][path] = validate(state)["kpis"]
            full_capture(page, directory / f"{path}-sep-oct.png", record)


# ---------------------------------------------------------------- PR-UI-12: 1280 px, no clipping, no sideways overflow
def test_pr_ui_12_narrow(browser, record_property):
    with case(browser, record_property, "PR-UI-12", width=1280) as (page, directory, record):
        failures = {}
        for path in PAGES:
            goto(page, path)
            problems = page.evaluate(CLIP_JS)
            record["observed"][path] = problems
            full_capture(page, directory / f"{path}-1280.png", record)
            if problems:
                failures[path] = problems
        assert not failures, failures


# ---------------------------------------------------------------- PR-SP-1: background, unique colours, no toolbar
def test_pr_sp_1(browser, record_property):
    with case(browser, record_property, "PR-SP-1") as (page, directory, record):
        problems = []
        for path in PAGES:
            state = goto(page, path)
            if page.locator(".modebar").filter(has=page.locator("*")).count() and page.locator(".modebar").first.is_visible():
                problems.append(f"{path}: toolbar visible")
            for figure, chart in zip(figures(page), state["charts"]):
                duplicates = duplicate_colors(figure)
                if duplicates:
                    problems.append(f"{chart['id']}: shared colours {duplicates}")
            for chart in state["charts"]:
                element = page.locator(f'.st-key-el-{chart["id"]} [data-testid="stPlotlyChart"]').first
                element.scroll_into_view_if_needed()
                png = element.screenshot(animations="disabled")
                width, height = Image.open(io.BytesIO(png)).size
                samples = [pixel(png, 2, 2), pixel(png, width - 8, 2), pixel(png, width - 8, height - 8)]
                worst = max(abs(a - b) for sample in samples for a, b in zip(sample, PAGE_BG))
                record["observed"][chart["id"]] = worst
                if worst > 3:
                    problems.append(f"{chart['id']}: background differs by {worst}")
        record["observed"]["problems"] = problems
        assert not problems, problems
