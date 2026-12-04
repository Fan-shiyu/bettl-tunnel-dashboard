"""System prompt (loaded from system_prompt.md, the agreed version) and the per-turn context block."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re

PROMPT_FILE = Path(__file__).with_name("system_prompt.md")
EVENT_WORDS = re.compile(r"(event|power loss|power cut|recover|recovery|stroomstoring|spanningsuitval|herstel|gebeurtenis|"
                         r"\b\d{1,2}\s+(june|july|august|september|october|juni|juli|augustus|oktober)\b)", re.I)


@lru_cache(maxsize=1)
def system_prompt():
    return PROMPT_FILE.read_text(encoding="utf-8").strip()


def system_blocks():
    """The system prompt as one cached block (the stable prefix after the tool definitions)."""
    return [{"type": "text", "text": system_prompt(), "cache_control": {"type": "ephemeral"}}]


def page_names():
    from . import catalog
    return {pid: p["name"] for pid, p in catalog.pages().items()}


@lru_cache(maxsize=1)
def known_events():
    """System-wide event episodes from the registered function event_episodes: id, local start and label (B3)."""
    from bettl_analytics import Filters
    from bettl_analytics.registry import run_analysis
    rows = run_analysis("event_episodes", Filters()).data
    return tuple({"episode": r["episode"], "start_local": str(r["start_local"])[:16].replace("T", " "), "label": r.get("label") or ""}
                 for r in rows)


def involves_events(context, question=""):
    """True when the question, the recent analyses or the last turns are about system-wide events."""
    if any(str(r.get("function_id", "")).startswith(("event_", "resilience")) for r in context.recent):
        return True
    text = " ".join([question] + [t["question"] for t in context.turns[-2:]] + [context.summary or ""])
    return bool(EVENT_WORDS.search(text))


def context_block(context, question=""):
    block = context.block(page_names())
    if involves_events(context, question):
        events = "; ".join(f"{e['episode']} (starts {e['start_local']} local time"
                           f"{', ' + e['label'] if e['label'] and e['label'] != 'unknown' else ''})" for e in known_events())
        block += ("\nKnown system-wide events: " + events +
                  "\nA date in a question that equals the start date of one of these events refers to that event: "
                  "pass its episode id and say so in the assumption.")
    return block
