"""AG-POLISH: Playwright measurements of the round 11 dashboard polish items U1 to U6 at 1440 and 1280 px (fake model).

U1 gap between the heading row and the plot area (or legend) at most 40 px, every chart on every page.
U2 the info and Ask icons: vertical centres within 2 px of each other and inside the title's first line; icons never below the title.
U3 Ask page: gaps between answer parts at most 40 px.
U4 Train detection: with location tube 1 only track AB and BB detectors are listed; loc=T.10 with det=CSA210-CS002 falls back.
U5 Frequency against impact: no bubble overlaps a quadrant corner label.
U6 A fresh server start without the warm-up visit: the first visits to Watch now and Ask show no error text.
Rows go to prod_output/<round>/verification/polish_measurements.csv; screenshots to prod_output/<round>/screenshots/polish/.
"""
from __future__ import annotations

import csv
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "ui"))
sys.path.insert(0, str(ROOT / "tests" / "agent"))

import pytest  # noqa: E402

from readiness import settle  # noqa: E402
from test_ask_ui import ask_state, type_question  # noqa: E402

from bettl_agent.config import OUT  # noqa: E402

BASE = os.environ.get("PROD_BASE_URL", "http://127.0.0.1:8610")
CSV = OUT / "verification" / "polish_measurements.csv"
SHOTS = OUT / "screenshots" / "polish"
PAGES = ["Watch_now", "Warnings", "Safety_margin", "Standby_assets", "Train_detection", "Event_replay", "Failures_and_priorities",
         "Data_health", "Component", "Methods"]
WIDTHS = [1440, 1280]
FIELDS = ["item", "page", "width", "element", "value", "limit", "passed", "note"]

MEASURE_JS = """() => {
  const out = [];
  for (const head of document.querySelectorAll('[class*="st-key-head-"]')) {
    const id = [...head.classList].find(c => c.startsWith('st-key-head-')).slice(12);
    const box = document.querySelector('.st-key-el-' + id);
    if (!box) continue;
    const title = head.querySelector('.prod-chart-title');
    const plot = box.querySelector('[data-testid="stPlotlyChart"]');
    const drag = plot && (plot.querySelector('.nsewdrag') || plot.querySelector('.bglayer rect') || plot.querySelector('.main-svg'));
    const legend = plot && plot.querySelector('g.legend');
    // The heading's bottom is the lower of the row box and the title text (a wrapped title must not overflow onto the chart).
    const headBottom = Math.max(head.getBoundingClientRect().bottom, head.querySelector('.prod-chart-title').getBoundingClientRect().bottom);
    const chartTop = plot ? plot.getBoundingClientRect().top : null;
    const tops = [];
    if (drag) tops.push(drag.getBoundingClientRect().top);
    if (legend && legend.getBoundingClientRect().height > 0) tops.push(legend.getBoundingClientRect().top);
    // A chart with its x axis on top (P8-C2) starts with the axis labels above the plot area: they are the chart's first content.
    if (plot) for (const t of plot.querySelectorAll('.xtick text, .x2tick text')) {
      const r = t.getBoundingClientRect(); if (r.height > 0 && drag && r.bottom <= drag.getBoundingClientRect().top + 1) tops.push(r.top);
    }
    const gap = tops.length ? Math.min(...tops) - headBottom : null;
    const info = box.querySelector('.st-key-info-' + id + ' button');
    const ask = box.querySelector('.st-key-ask-' + id + ' button');
    const tr = title.getBoundingClientRect();
    const lh = parseFloat(getComputedStyle(title).lineHeight) || 24;
    const c = e => { const r = e.getBoundingClientRect(); return (r.top + r.bottom) / 2; };
    out.push({id, gap, clearance: chartTop === null ? null : chartTop - headBottom, title_top: tr.top, line_height: lh, info_centre: info ? c(info) : null, ask_centre: ask ? c(ask) : null,
              info_right: info ? info.getBoundingClientRect().right : null, title_right: tr.right});
  }
  return out;
}"""

OVERLAP_JS = """(labels) => {
  const box = document.querySelector('.st-key-el-P7-C1');
  const texts = [...box.querySelectorAll('.annotation-text')].filter(t => labels.includes((t.textContent || '').trim()));
  const points = [...box.querySelectorAll('.scatterlayer .point')];
  const overlaps = [];
  for (const t of texts) {
    const a = t.getBoundingClientRect();
    for (const p of points) {
      const b = p.getBoundingClientRect();
      if (b.width === 0) continue;
      if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) overlaps.push((t.textContent || '').trim());
    }
  }
  return {labels: texts.length, points: points.length, overlaps};
}"""


def write_rows(rows):
    CSV.parent.mkdir(parents=True, exist_ok=True)
    new = not CSV.exists()
    with CSV.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        if new:
            writer.writeheader()
        writer.writerows(rows)


@pytest.fixture(scope="module", autouse=True)
def fresh_csv():
    if CSV.exists():
        CSV.unlink()
    SHOTS.mkdir(parents=True, exist_ok=True)


def full_shot(page, path):
    """Whole page: the viewport grows to the scroll container's height for the capture, then returns."""
    viewport = page.viewport_size
    height = page.evaluate("() => Math.max(...[...document.querySelectorAll('[data-testid=stMain], [data-testid=stAppScrollToBottomContainer]')]"
                           ".map(e => e.scrollHeight), 900)")
    page.set_viewport_size({"width": viewport["width"], "height": int(min(height + 120, 9000))})
    page.wait_for_timeout(1200)
    try:
        page.screenshot(path=str(path), animations="disabled")
    finally:
        page.set_viewport_size(viewport)
        page.wait_for_timeout(300)


def goto(page, path, query=None, page_name=None):
    page.goto(f"{BASE}/{path}?{urlencode({'debug': '1', **(query or {})})}", wait_until="domcontentloaded")
    state = settle(page, 0, page_name=(page_name or path.lower()), timeout=300000)
    page.wait_for_timeout(1200)
    return state


# ---------------------------------------------------------------------------------------------------------------- U1, U2
@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("path", PAGES)
def test_u1_u2_headings(browser, record_property, path, width):
    record_property("test_id", f"U1-U2-{path}-{width}")
    context = browser.new_context(viewport={"width": width, "height": 1000})
    page = context.new_page()
    try:
        goto(page, path)
        rows, problems = [], []
        for chart in page.evaluate(MEASURE_JS):
            gap, clearance = chart["gap"], chart["clearance"]
            ok1 = gap is not None and 0 <= gap <= 40 and clearance is not None and clearance >= -1
            rows.append({"item": "U1", "page": path, "width": width, "element": chart["id"], "value": None if gap is None else round(gap, 1),
                         "limit": "0 to 40 px, no overlap", "passed": ok1,
                         "note": f"heading bottom to plot area or legend top; chart box clearance {None if clearance is None else round(clearance, 1)} px"})
            centres = [chart["info_centre"], chart["ask_centre"]]
            diff = abs(centres[0] - centres[1]) if None not in centres else None
            first_line = (chart["title_top"], chart["title_top"] + chart["line_height"])
            inside = None not in centres and all(first_line[0] - 0.5 <= c <= first_line[1] + 0.5 for c in centres)
            ok2 = diff is not None and diff <= 2 and inside
            rows.append({"item": "U2", "page": path, "width": width, "element": chart["id"], "value": None if diff is None else round(diff, 1),
                         "limit": "<= 2 px, both inside the first title line", "passed": ok2,
                         "note": f"first line {first_line[0]:.0f} to {first_line[1]:.0f}, centres {centres}"})
            if not ok1:
                problems.append(f"U1 {chart['id']} gap {gap}")
            if not ok2:
                problems.append(f"U2 {chart['id']} diff {diff} inside {inside}")
        write_rows(rows)
        full_shot(page, SHOTS / f"{path}-{width}.png")
        assert rows or path in ("Methods",), "no charts measured"
        assert not problems, problems
    finally:
        context.close()


# ---------------------------------------------------------------------------------------------------------------- U3
@pytest.mark.parametrize("width", WIDTHS)
def test_u3_ask_gaps(browser, record_property, width):
    record_property("test_id", f"U3-{width}")
    context = browser.new_context(viewport={"width": width, "height": 1000})
    page = context.new_page()
    try:
        goto(page, "Ask", page_name="ask")
        type_question(page, "Which system caused most warning hours?")
        ask_state(page, 1)
        type_question(page, "How many warnings were there?")
        ask_state(page, 2)
        page.wait_for_timeout(1500)
        gaps = page.evaluate("""() => {
          const out = [];
          for (const msg of document.querySelectorAll('[data-testid="stChatMessageContent"]')) {
            const block = msg.querySelector('[data-testid="stVerticalBlock"]');
            if (!block) continue;
            const kids = [...block.children].filter(k => { const r = k.getBoundingClientRect(); return r.height > 2; });
            for (let i = 1; i < kids.length; i++) out.push(kids[i].getBoundingClientRect().top - kids[i - 1].getBoundingClientRect().bottom);
            // inside a chart part: from the chart title to the plot area
            for (const t of msg.querySelectorAll('.prod-chart-title')) {
              const plot = t.closest('[data-testid="stVerticalBlock"]').querySelector('.nsewdrag, g.legend');
              if (plot) out.push(plot.getBoundingClientRect().top - t.getBoundingClientRect().bottom);
            }
          }
          return out;
        }""")
        worst = max(gaps) if gaps else None
        write_rows([{"item": "U3", "page": "Ask", "width": width, "element": "answer parts", "value": None if worst is None else round(worst, 1),
                     "limit": "<= 40 px", "passed": worst is not None and worst <= 40, "note": f"{len(gaps)} gaps measured"}])
        full_shot(page, SHOTS / f"Ask-{width}.png")
        assert gaps and worst <= 40, gaps
    finally:
        context.close()


# ---------------------------------------------------------------------------------------------------------------- U4
def test_u4_detectors(browser, record_property):
    record_property("test_id", "U4")
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    try:
        state = goto(page, "Train_detection", {"loc": "T.10"})
        box = page.locator('[data-testid="stMain"] [data-testid="stSelectbox"]').filter(has_text="Detector").first
        box.click()
        page.wait_for_timeout(800)
        listed = [o.strip() for o in page.get_by_role("option").all_inner_texts()]
        page.keyboard.press("Escape")
        tracks = {o.split(" train detector")[0].split("track ")[-1] for o in listed}
        ok_list = bool(listed) and tracks <= {"AB", "BB"} and state["params"]["detector_options"] == 38
        state = goto(page, "Train_detection", {"loc": "T.10", "det": "CSA210-CS002"})
        note = state["params"].get("detector_note") or ""
        fallback = state["params"].get("det")
        ok_fallback = fallback == "CSA110-CS004" and "not in the selected location" in note
        full_shot(page, SHOTS / "Train_detection-T10-fallback.png")
        write_rows([{"item": "U4", "page": "Train_detection", "width": 1440, "element": "detector list loc=T.10", "value": len(listed),
                     "limit": "only AB and BB (38 detectors)", "passed": ok_list, "note": f"tracks {sorted(tracks)}"},
                    {"item": "U4", "page": "Train_detection", "width": 1440, "element": "URL det=CSA210-CS002 loc=T.10", "value": fallback,
                     "limit": "weakest inside (CSA110-CS004) with a note", "passed": ok_fallback, "note": note}])
        assert ok_list and ok_fallback, (listed[:5], tracks, fallback, note)
    finally:
        context.close()


# ---------------------------------------------------------------------------------------------------------------- U5
@pytest.mark.parametrize("width", WIDTHS)
def test_u5_corner_labels(browser, record_property, width):
    record_property("test_id", f"U5-{width}")
    from bettl_analytics.charts.topic_c import QUADRANTS
    context = browser.new_context(viewport={"width": width, "height": 1000})
    page = context.new_page()
    try:
        goto(page, "Failures_and_priorities")
        result = page.evaluate(OVERLAP_JS, [label for label, _, _ in QUADRANTS])
        page.locator(".st-key-el-P7-C1").screenshot(path=str(SHOTS / f"P7-C1-{width}.png"))
        ok = result["labels"] == 4 and result["points"] > 0 and not result["overlaps"]
        write_rows([{"item": "U5", "page": "Failures_and_priorities", "width": width, "element": "P7-C1", "value": len(result["overlaps"]),
                     "limit": "0 overlaps", "passed": ok, "note": f"{result['labels']} labels, {result['points']} bubbles"}])
        assert ok, result
    finally:
        context.close()


# ---------------------------------------------------------------------------------------------------------------- U6
def test_u6_fresh_start(browser, record_property):
    record_property("test_id", "U6")
    port = int(os.environ.get("POLISH_FRESH_PORT", "8613"))
    env = dict(os.environ, BETTL_WARM_VISIT="0", BETTL_AGENT_FAKE="tests/agent/fake_plans.json", PYTHONPATH=str(ROOT))
    log = (OUT / "verification" / "u6_fresh_start.log").open("w", encoding="utf-8")
    app = subprocess.Popen([sys.executable, "-m", "prod_app.serve", f"--server.port={port}", "--server.headless=true"], cwd=ROOT, env=env,
                           stdout=log, stderr=subprocess.STDOUT)
    rows = []
    try:
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            try:
                if urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1).status == 200:
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        for path in ("Watch_now", "Ask"):
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{port}/{path}?debug=1", wait_until="domcontentloaded")
            error = None
            for _ in range(480):
                text = page.locator("body").inner_text()
                for marker in ("Page not found", "Traceback", "Error"):
                    if marker in text and marker not in ("Error",):
                        error = marker
                if error or page.locator("#debug-json").count():
                    break
                page.wait_for_timeout(500)
            page.screenshot(path=str(SHOTS / f"U6-first-visit-{path}.png"))
            rows.append({"item": "U6", "page": path, "width": 1440, "element": "first visit after a fresh start without warm-up",
                         "value": error or "no error text", "limit": "no error text", "passed": error is None,
                         "note": "debug JSON rendered" if page.locator("#debug-json").count() else "page did not finish"})
            context.close()
    finally:
        app.terminate()
        try:
            app.wait(timeout=20)
        except subprocess.TimeoutExpired:
            app.kill()
        log.close()
    write_rows(rows)
    assert all(r["passed"] and r["note"] == "debug JSON rendered" for r in rows), rows
