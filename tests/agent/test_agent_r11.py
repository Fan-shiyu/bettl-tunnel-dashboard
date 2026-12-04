"""AG-R11: offline tests for the round 11 agent fixes: decline guard (B1), structured explanations (B2), event dates in the context
block (B3), per-pump catalogue search (B4), the frozen calibration set (B6) and the spending ledger. No API calls.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from bettl_agent import catalog, spend  # noqa: E402
from bettl_agent.agent import Agent  # noqa: E402
from bettl_agent.client import FakeClient  # noqa: E402
from bettl_agent.config import Settings  # noqa: E402
from bettl_agent.context import Context  # noqa: E402
from bettl_agent.limits import Limits  # noqa: E402
from bettl_agent.prompt import context_block, involves_events, known_events  # noqa: E402
from bettl_agent.text import PARTS, cap_words, first_sentences, normalise_explanation, sentences  # noqa: E402
from bettl_agent.tools import tool_definitions  # noqa: E402
from bettl_analytics import Filters, run_analysis  # noqa: E402

PLANS = ROOT / "tests" / "agent" / "fake_plans.json"


def _agent(tmp_path, plans=None):
    return Agent(client=FakeClient(plans or PLANS, Settings()), settings=Settings(),
                 limits=Limits(Settings(), budget_file=tmp_path / "b.json"), log_dir=tmp_path)


# ---------------------------------------------------------------------------------------------------------------- B1
@pytest.mark.parametrize("text,count", [("I can't do that. I can help with warnings.", 2), ("One. Two. Three. Four.", 4),
                                        ("The share is 96.1% in tube T.10 today. Next sentence.", 2), ("No end punctuation", 1)])
def test_ag_r11_sentences(text, count):
    assert len(sentences(text)) == count


def test_ag_r11_first_sentences():
    text, trimmed = first_sentences("I can't predict failures. The data has no forecasts. I can show Watch now. Ask me.", 2)
    assert text == "I can't predict failures. The data has no forecasts." and trimmed
    assert first_sentences("Only one sentence.", 2) == ("Only one sentence.", False)


def test_ag_r11_decline_guard(tmp_path):
    answer = _agent(tmp_path).ask("Decline test")
    assert answer.kind == "decline" and len(sentences(answer.text)) == 2
    assert {"field": "answer", "action": "decline trimmed to 2 sentences"} in answer.trims


def test_ag_r11_inferred_decline(tmp_path):
    answer = _agent(tmp_path).ask("Contractor test")
    assert answer.kind == "decline" and len(sentences(answer.text)) == 2
    assert any(t["field"] == "kind" for t in answer.trims)


def test_ag_r11_final_answer_schema():
    final = tool_definitions()[-1]["input_schema"]
    assert final["properties"]["kind"]["enum"] == ["answer", "explain", "decline", "clarify"]
    assert set(final["properties"]["explanation"]["required"]) == set(PARTS) and "kind" in final["required"]


# ---------------------------------------------------------------------------------------------------------------- B2
def test_ag_r11_cap_words():
    text, cut = cap_words("Short one. Word " + "word " * 40 + "end.")
    assert text == "Short one." and cut
    long_first, cut = cap_words(" ".join(["w"] * 50))
    assert len(long_first.split()) == 35 and long_first.endswith(".") and cut
    assert cap_words("Fine sentence here.") == ("Fine sentence here.", False)


def test_ag_r11_normalise_explanation():
    assert normalise_explanation("1. a\n2. b\n3. c\n4. d\n5. e") == dict(zip(PARTS, "abcde"))
    assert normalise_explanation({"what_you_see": " x  y ", "caveat": None})["what_you_see"] == "x y"
    assert normalise_explanation("") == {k: "" for k in PARTS}


def test_ag_r11_explanation_parts_and_caveat_fill(tmp_path):
    answer = _agent(tmp_path).ask("Explain this chart")
    parts = answer.explanation_parts
    assert answer.kind == "explain" and set(parts) == set(PARTS) and all(parts[k] for k in PARTS)
    assert all(len(parts[k].split()) <= 35 for k in PARTS)
    assert parts["caveat"].startswith("This covers 8 June to 27 October 2026, all locations")
    assert any(t["field"] == "caveat" for t in answer.trims)


def test_ag_r11_explanation_trim(tmp_path):
    plan = json.loads(PLANS.read_text(encoding="utf-8"))
    final = plan["Explain this chart"][2][0]["input"]
    final["explanation"]["what_stands_out"] = "Two bars pass the line. " + "This is a very long sentence " * 10 + "end."
    path = tmp_path / "plans.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    answer = _agent(tmp_path, path).ask("Explain this chart")
    assert answer.explanation_parts["what_stands_out"] == "Two bars pass the line."
    assert any(t["field"] == "what_stands_out" for t in answer.trims)


# ---------------------------------------------------------------------------------------------------------------- B3
def test_ag_r11_event_context():
    events = known_events()
    assert [e["episode"] for e in events] == ["2026-07-08-2113", "2026-07-15-2001", "2026-08-23-0231"]
    ctx = Context()
    ctx.add_turn("How long did recovery take after the 15 July event?", "Recovery took 17.9 hours.")
    block = context_block(ctx, "And after 23 August?")
    assert "Known system-wide events:" in block and "2026-08-23-0231 (starts 2026-08-23 02:31 local time" in block
    assert not involves_events(Context(), "How many warnings were there?")
    assert "Known system-wide events" not in context_block(Context(), "How many warnings were there?")


def test_ag_r11_event_recovery_23_august():
    hours = run_analysis("event_kpis", Filters(), episode="2026-08-23-0231").metric("F-K3") / 3600
    assert round(hours, 1) == 2.5


# ---------------------------------------------------------------------------------------------------------------- B4
@pytest.mark.parametrize("question", ["How often did north pump 3 run?", "Hoe vaak draaide noordpomp 3?",
                                      "How many starts did each pump have?"])
def test_ag_r11_pump_search(question):
    assert catalog.search(question, top=1)[0][0] == "pump_summary"


def test_ag_r11_north_pump_3_starts():
    rows = {r["pump"]: r for r in run_analysis("pump_summary", Filters()).data}
    assert rows["North pump 3"]["starts"] == 13914


# ---------------------------------------------------------------------------------------------------------------- B6 and spend
def test_ag_r11_calibration_frozen():
    here = ROOT / "bettl_agent" / "evaluation"
    freeze = json.loads((here / "calibration_freeze.json").read_text(encoding="utf-8"))
    data = (here / "calibration_set_r11.json").read_bytes()
    assert hashlib.sha256(data).hexdigest() == freeze["sha256"]
    items = json.loads(data)
    assert len(items) == 20 and sum(i["expect"] == "good" for i in items) == 10
    assert all(i["defect"] for i in items if i["expect"] == "bad")
    assert len({i["group"] for i in items}) == 7


def test_ag_r11_spend_ledger(tmp_path, monkeypatch):
    ledger = tmp_path / "spend.jsonl"
    monkeypatch.setenv("AGENT_SPEND_CAP_USD", "0.01")
    usage = {"input_tokens": 1000, "output_tokens": 100, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    assert spend.cost(usage) == pytest.approx(0.003)
    spend.record("agent", "m", usage, ledger)
    assert spend.check(ledger) == pytest.approx(0.003)
    for _ in range(3):
        spend.record("judge", "m", usage, ledger)
    with pytest.raises(spend.SpendCapReached):
        spend.check(ledger)
