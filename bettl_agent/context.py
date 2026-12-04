"""Conversation state for one session: page of origin, filters, focus, component, last analyses, turns and a rolling summary.

Kept for the session only; "New conversation" calls reset(). No memory across sessions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from bettl_analytics import Filters

LOCATION_TEXT = {"all": "all locations", "T.00": "platform", "T.10": "tube 1", "T.20": "tube 2", "T.81": "north pump cellar",
                 "T.95": "south pump cellar"}
KEEP_TURNS = 6


def _first_sentence(text, limit=160):
    sentence = re.split(r"(?<=[.!?])\s", str(text).strip(), maxsplit=1)[0]
    return sentence[:limit]


@dataclass
class Context:
    page: str | None = None                 # page id of origin, e.g. "P2"
    filters: Filters = field(default_factory=Filters)
    focus: dict | None = None               # {"id", "name"}
    component: dict | None = None           # {"object_key", "name"}
    recent: list = field(default_factory=list)   # last 3 analyses: {"function_id", "params", "result_id"}
    turns: list = field(default_factory=list)    # [{"question", "answer"}]
    summary: str = ""

    def reset(self):
        self.recent.clear()
        self.turns.clear()
        self.summary = ""
        self.focus = None
        self.component = None

    def remember_analysis(self, function_id, params, result_id, title=""):
        record = {"function_id": function_id, "params": params, "result_id": result_id, "title": title}
        self.recent = [r for r in self.recent if r["result_id"] != result_id] + [record]
        self.recent = self.recent[-3:]

    def add_turn(self, question, answer):
        self.turns.append({"question": question, "answer": answer})
        while len(self.turns) > KEEP_TURNS:
            old = self.turns.pop(0)
            line = f"Asked: {old['question'][:120]} Answered: {_first_sentence(old['answer'])}"
            self.summary = (self.summary + " " + line).strip()[-1200:]

    def block(self, page_names=None):
        f = self.filters
        page_name = (page_names or {}).get(self.page, self.page) if self.page else "Ask"
        focus = f"{self.focus['id']} ({self.focus['name']})" if self.focus else "none"
        if self.focus and self.focus.get("params"):
            # F2: the values the page showed (for example the component), to pass as params to explain_element.
            focus += " with params " + ", ".join(f'{k}={v}' for k, v in sorted(self.focus["params"].items()))
        component = f"{self.component['name']} ({self.component['object_key']})" if self.component else "none"
        recent = "; ".join(f"{r['function_id']} {r['params']} -> {r['result_id']}" + (f" ({r['title']})" if r.get("title") else "")
                           for r in self.recent) or "none"
        return ("# Current context\n"
                f"Page: {page_name}\n"
                f"Filters: {f.date_from.isoformat()} to {f.date_to.isoformat()}, {LOCATION_TEXT.get(f.location, f.location)} (location code {f.location})\n"
                f"Focus: {focus}\n"
                f"Component: {component}\n"
                f"Recent analyses: {recent}\n"
                f"Earlier conversation: {self.summary or 'none'}")

    def history(self):
        """Earlier turns as plain text messages (no tool blocks, no thinking blocks)."""
        messages = []
        for turn in self.turns[-KEEP_TURNS:]:
            messages.append({"role": "user", "content": turn["question"]})
            messages.append({"role": "assistant", "content": turn["answer"] or "(no answer)"})
        return messages
