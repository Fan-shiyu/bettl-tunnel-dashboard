"""AG-UI: Ask page and dashboard icon tests with the FakeClient (scripted plans, no API calls).

The production app must run on PROD_BASE_URL (default port 8610) with BETTL_AGENT_FAKE=tests/agent/fake_plans.json.
Covers every answer element of section 8 and the dashboard changes of section 9; screenshots go to
prod_output/<round>/screenshots/ui/<test id>/ (AGENT_ROUND, default round11).
"""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, unquote, urlencode, urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "ui"))

import pytest  # noqa: E402

from readiness import assert_clean, read_debug, settle  # noqa: E402

BASE = os.environ.get("PROD_BASE_URL", "http://127.0.0.1:8610")
from bettl_agent.config import OUT  # noqa: E402

SHOTS = OUT / "screenshots" / "ui"
FAN14 = "*T.10=JLA100JL14"
DASHBOARD_PAGES = ["Watch_now", "Warnings", "Safety_margin", "Standby_assets", "Train_detection", "Event_replay", "Failures_and_priorities",
                   "Data_health", "Component", "Methods"]


@contextlib.contextmanager
def case(browser, record_property, test_id, width=1440):
    directory = SHOTS / test_id
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("*"):
        old.unlink()
    context = browser.new_context(viewport={"width": width, "height": 1000})
    page = context.new_page()
    record = {"test_id": test_id, "screenshot_paths": [], "observed": {}}
    record_property("test_id", test_id)
    try:
        yield page, directory, record
    finally:
        record_property("observed", json.dumps(record["observed"], default=str)[:4000])
        record_property("screenshot_paths", json.dumps(record["screenshot_paths"]))
        (directory / "state.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
        context.close()


def goto(page, path, query=None, page_name=None):
    page.goto(f"{BASE}/{path}?{urlencode({'debug': '1', **(query or {})})}", wait_until="domcontentloaded")
    return settle(page, 0, page_name=(page_name or path.lower()), timeout=240000)


def ask_state(page, count, timeout=120000):
    """Wait until the Ask page shows `count` answered turns and is ready."""
    page.wait_for_function("(n) => { const e = document.getElementById('debug-json'); if (!e) return false; "
                           "try { const s = JSON.parse(e.textContent); return s.ask && s.ask.count === n; } catch { return false; } }",
                           arg=count, timeout=timeout)
    state = settle(page, 0, page_name="ask", timeout=timeout)
    assert state["ask"]["count"] == count, state["ask"]["count"]
    return state


EXPAND = """html, body, #root, .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] {
  height: auto !important; min-height: 100vh !important; overflow: visible !important; }
[data-testid="stAppViewContainer"] { position: relative !important; } [data-testid="stMain"] { display: block !important; }
[data-testid="stBottom"] { position: relative !important; }"""


def shot(page, directory, name, record):
    """Whole page: the scroll containers are expanded so the capture includes the full conversation."""
    assert_clean(page)
    path = directory / f"{name}.png"
    height = page.evaluate("() => Math.max(...[...document.querySelectorAll('[data-testid=stAppScrollToBottomContainer], [data-testid=stMain], "
                           "[data-testid=stMainBlockContainer]')].map(e => e.scrollHeight), 900)")
    viewport = page.viewport_size
    page.set_viewport_size({"width": viewport["width"], "height": int(min(height + 160, 9000))})
    page.wait_for_timeout(1200)
    try:
        page.screenshot(path=str(path), animations="disabled")
    finally:
        page.set_viewport_size(viewport)
        page.wait_for_timeout(300)
    record["screenshot_paths"].append(str(path.relative_to(ROOT)))


def type_question(page, text):
    box = page.locator('[data-testid="stChatInputTextArea"]')
    box.click()
    box.fill(text)
    box.press("Enter")


def label(locator):
    """A button's text without its Material icon name (rendered as text before the label)."""
    return locator.inner_text().strip().split("\n")[-1].strip()


def last_turn(state):
    return state["ask"]["turns"][-1]


# ---------------------------------------------------------------------------------------------------------------- section 8
def test_ag_ui_1_empty_state(browser, record_property):
    with case(browser, record_property, "AG-UI-1") as (page, directory, record):
        state = goto(page, "Ask")
        starters = page.locator('.st-key-ask-starters button')
        record["observed"] = {"starters": [label(b) for b in starters.all()], "count": state["ask"]["count"]}
        shot(page, directory, "ask-empty", record)
        assert state["ask"]["count"] == 0 and starters.count() == 3
        assert "Ask a question about the Best tunnel data" in page.locator("body").inner_text()
        assert page.locator('.st-key-ask-context').count() == 0


def test_ag_ui_2_page_context_and_starter(browser, record_property):
    with case(browser, record_property, "AG-UI-2") as (page, directory, record):
        goto(page, "Warnings")
        page.locator('.st-key-chrome-scope a').filter(has_text="Ask about this page").first.click()
        state = settle(page, 0, page_name="ask", timeout=240000)
        chip = page.locator('.st-key-ask-context').inner_text()
        starters = [label(b) for b in page.locator('.st-key-ask-starters button').all()]
        record["observed"] = {"url": page.url, "chip": chip, "starters": starters}
        shot(page, directory, "ask-from-warnings-page", record)
        assert parse_qs(urlparse(page.url).query)["context"] == ["P2"]
        assert "Warnings page" in chip and len(starters) == 6 and "Which system caused most warning hours?" in starters
        assert state["ask"]["count"] == 0  # a page context does not auto-run
        page.locator('.st-key-ask-starters button').filter(has_text="Which system caused most warning hours?").click()
        state = ask_state(page, 1)
        turn = last_turn(state)
        record["observed"]["turn"] = turn
        shot(page, directory, "starter-answer", record)
        assert turn["question"] == "Which system caused most warning hours?" and turn["charts"] and turn["links"][0]["type"] == "dashboard"


def test_ag_ui_3_chart_link_autorun(browser, record_property):
    with case(browser, record_property, "AG-UI-3") as (page, directory, record):
        goto(page, "Warnings", {"from": "2026-07-01", "loc": "T.10"})
        page.locator('.st-key-ask-P2-C1 button').first.click()
        state = ask_state(page, 1)
        turn = last_turn(state)
        query = parse_qs(urlparse(page.url).query)
        record["observed"] = {"url": page.url, "turn": turn, "context": state["ask"]["context"], "filters": state["filters"]}
        shot(page, directory, "explain-this-chart", record)
        assert query["context"] == ["P2-C1"] and query["from"] == ["2026-07-01"] and query["loc"] == ["T.10"]
        assert state["filters"]["date_from"] == "2026-07-01" and state["filters"]["location"] == "T.10"
        assert turn["question"] == "Explain this chart" and turn["explanation"] and turn["charts"]
        assert "Warning durations" in page.locator('.st-key-ask-context').inner_text()
        # Round 11 (B2): five short labelled lines.
        parts = turn.get("explanation_parts") or {}
        assert all(parts.get(k) for k in ("what_you_see", "how_to_read", "what_stands_out", "what_it_means", "caveat")), parts
        assert page.locator(".ask-part-label").count() == 5
        assert page.locator('[data-testid="stCaptionContainer"]').filter(has_text="Source:").count() >= 1
        assert not turn["verify"]
        expander = page.locator('[data-testid="stExpander"]').filter(has_text="How I got this")
        assert expander.count() == 1 and expander.locator('[data-testid="stExpanderDetails"]').is_hidden()  # collapsed
        expander.locator("summary").click()
        page.wait_for_timeout(800)
        assert "explain_element" in expander.inner_text()
        shot(page, directory, "how-i-got-this", record)
        # The prefilled question ran once: a rerun keeps one turn.
        state = settle(page, 0, page_name="ask", timeout=60000)
        assert state["ask"]["count"] == 1


def test_ag_ui_4_followup_and_dashboard_link(browser, record_property):
    with case(browser, record_property, "AG-UI-4") as (page, directory, record):
        goto(page, "Ask", {"loc": "T.20"})
        type_question(page, "Which system caused most warning hours?")
        state = ask_state(page, 1)
        assert page.locator('.st-key-ask-followups-0 button').count() >= 2
        follow = page.locator('.st-key-ask-followups-0 button').first
        follow_text = label(follow)
        follow.click()
        state = ask_state(page, 2)
        record["observed"]["follow_up"] = {"clicked": follow_text, "asked": last_turn(state)["question"]}
        shot(page, directory, "after-follow-up", record)
        assert last_turn(state)["question"] == follow_text
        page.locator('.st-key-ask-links-0 a').filter(has_text="Open in dashboard").first.click()
        target = settle(page, 0, page_name="warnings", timeout=240000)
        page.wait_for_function("document.body.dataset.prodFocus === 'P2-C2'", timeout=30000)
        outline = page.evaluate("() => document.body.dataset.prodFocusOutline")
        query = parse_qs(urlparse(page.url).query)
        record["observed"]["dashboard"] = {"url": page.url, "focus": target.get("focus"), "outline": outline}
        page.screenshot(path=str(directory / "open-in-dashboard.png"))
        record["screenshot_paths"].append(str((directory / "open-in-dashboard.png").relative_to(ROOT)))
        assert query["focus"] == ["P2-C2"] and query["loc"] == ["T.20"] and target["filters"]["location"] == "T.20"
        assert target.get("focus") == "P2-C2" and "solid" in outline


def test_ag_ui_5_component_link(browser, record_property):
    with case(browser, record_property, "AG-UI-5") as (page, directory, record):
        goto(page, "Ask")
        type_question(page, "Tell me about tube 1 fan 14")
        state = ask_state(page, 1)
        turn = last_turn(state)
        record["observed"]["links"] = turn["links"]
        shot(page, directory, "component-answer", record)
        assert {"dashboard", "component"} <= {l["type"] for l in turn["links"]}
        page.locator('.st-key-ask-links-0 a').filter(has_text="Open component").first.click()
        target = settle(page, 0, page_name="component", params={"comp": FAN14}, timeout=240000)
        record["observed"]["component_url"] = page.url
        assert unquote(parse_qs(urlparse(page.url).query)["comp"][0]) == FAN14 and target["params"]["comp"] == FAN14


def test_ag_ui_6_closest_csv_verify_assumption(browser, record_property):
    with case(browser, record_property, "AG-UI-6") as (page, directory, record):
        goto(page, "Ask")
        type_question(page, "Which system caused most warnings by count?")
        state = ask_state(page, 1)
        assert last_turn(state)["links"][0]["label"] == "Closest dashboard view (standard settings)"
        assert last_turn(state)["assumptions"] and page.locator('[data-testid="stCaptionContainer"]').filter(has_text="Assumption:").count() == 1
        type_question(page, "Which components fail far more than similar ones?")
        state = ask_state(page, 2)
        assert last_turn(state)["links"][0]["type"] == "csv"
        assert page.locator('.st-key-ask-links-1 [data-testid="stDownloadButton"]').count() == 1
        type_question(page, "Verify test")
        state = ask_state(page, 3)
        assert last_turn(state)["verify"]
        assert page.get_by_text("Please verify these numbers in the dashboard.").count() == 1
        record["observed"]["turns"] = state["ask"]["turns"]
        shot(page, directory, "closest-csv-verify", record)


def test_ag_ui_7_status_error_retry(browser, record_property):
    with case(browser, record_property, "AG-UI-7") as (page, directory, record):
        goto(page, "Ask")
        type_question(page, "Error test")
        state = ask_state(page, 1)
        assert last_turn(state)["error"] and page.get_by_role("button", name="Retry").count() == 1
        shot(page, directory, "api-error", record)
        page.get_by_role("button", name="Retry").click()
        state = ask_state(page, 2)
        assert last_turn(state)["question"] == "Error test"
        record["observed"]["turns"] = state["ask"]["turns"]


def test_ag_ui_8_status_line(browser, record_property):
    with case(browser, record_property, "AG-UI-8") as (page, directory, record):
        goto(page, "Ask")
        type_question(page, "How many warnings were there?")
        state = ask_state(page, 1)
        steps = last_turn(state)["steps"]
        record["observed"]["steps"] = steps
        assert "Running warning overview" in steps and "Choosing follow-up questions" in steps and steps[-1] == "Checking the numbers"
        assert last_turn(state)["kpis"] or last_turn(state)["charts"]


def test_ag_ui_9_new_conversation_and_remove_context(browser, record_property):
    with case(browser, record_property, "AG-UI-9") as (page, directory, record):
        goto(page, "Warnings")
        page.locator('.st-key-ask-P2-C2 button').first.click()
        ask_state(page, 1)
        page.locator('.st-key-ask-context-remove button').first.click()
        # Removing the context reruns the page; wait for that rerun (chip gone, focus cleared) before reading the state.
        page.wait_for_function("() => !document.querySelector('.st-key-ask-context') && (() => { const e = document.getElementById('debug-json'); "
                               "try { return e && JSON.parse(e.textContent).ask.context.focus === null; } catch { return false; } })()", timeout=60000)
        state = settle(page, 0, page_name="ask", timeout=60000)
        assert page.locator('.st-key-ask-context').count() == 0 and state["ask"]["context"]["focus"] is None
        assert "context" not in parse_qs(urlparse(page.url).query)
        page.locator('.st-key-ask-new button').first.click()
        page.wait_for_function("() => { const s = JSON.parse(document.getElementById('debug-json').textContent); return s.ask.count === 0; }",
                               timeout=60000)
        state = settle(page, 0, page_name="ask", timeout=60000)
        record["observed"] = state["ask"]
        shot(page, directory, "new-conversation", record)
        assert state["ask"]["count"] == 0 and state["ask"]["context"]["recent"] == [] and page.locator('.st-key-ask-starters button').count() == 3


def test_ag_ui_10_minute_limit(browser, record_property):
    with case(browser, record_property, "AG-UI-10") as (page, directory, record):
        goto(page, "Ask")
        limit = int(os.environ.get("AGENT_MAX_PER_MINUTE", "6"))
        for n in range(limit + 1):
            type_question(page, "How many warnings were there?")
            state = ask_state(page, n + 1)
        turn = last_turn(state)
        record["observed"]["last"] = turn
        shot(page, directory, "minute-limit", record)
        assert turn["error"] and "per minute" in turn["error"]


# ---------------------------------------------------------------------------------------------------------------- section 9
def test_ag_ui_11_dashboard_icons(browser, record_property):
    with case(browser, record_property, "AG-UI-11") as (page, directory, record):
        problems = {}
        for path in DASHBOARD_PAGES:
            state = goto(page, path)
            found = []
            for item in state["kpis"]:
                box = page.locator(f'.st-key-el-{item["id"]}')
                if box.locator('[data-testid="stTooltipIcon"], [data-testid="stTooltipHoverTarget"]').count() == 0:
                    found.append(f"{item['id']}: no tooltip")
                if box.locator('[class*="st-key-tools-"]').count():
                    found.append(f"{item['id']}: KPI still has buttons")
            for chart in state["charts"]:
                head = page.locator(f'.st-key-head-{chart["id"]}')
                if head.count() != 1 or not head.locator('.prod-chart-title').inner_text().strip():
                    found.append(f"{chart['id']}: no heading row")
                    continue
                tools = head.locator(f'.st-key-tools-{chart["id"]}')
                # Streamlit renders a tooltip-wrapped widget twice (one copy hidden), so at least one of each is expected.
                if tools.locator(f'.st-key-info-{chart["id"]} button').count() < 1 or tools.locator(f'.st-key-ask-{chart["id"]} button').count() < 1:
                    found.append(f"{chart['id']}: icons missing")
                title = page.evaluate("(id) => { const t = document.querySelector('.st-key-el-' + id + ' .gtitle'); return t ? t.textContent : ''; }", chart["id"])
                if title.strip():
                    found.append(f"{chart['id']}: Plotly title still drawn")
            ask = page.locator('.st-key-chrome-scope a').filter(has_text="Ask about this page")
            if ask.count() < 1 or f"context={state['page_id']}" not in (ask.first.get_attribute("href") or ""):
                found.append("no Ask about this page button")
            record["observed"][path] = found
            if path in ("Warnings", "Event_replay"):
                shot(page, directory, path, record)
            if found:
                problems[path] = found
        assert not problems, problems
