"""Model clients with one interface, create(**params) -> message: the Anthropic SDK wrapper and a FakeClient for tests.

AgentClient reads the key from .env at runtime and never prints or logs it. Requests use adaptive thinking at the
configured effort (or between_tools thinking), and the server-side refusal fallback when enabled.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re

from .config import api_key, load_settings

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AgentClient:
    def __init__(self, settings=None, sdk_client=None):
        self.settings = settings or load_settings()
        if sdk_client is None:
            import anthropic
            sdk_client = anthropic.Anthropic(api_key=api_key() or None, max_retries=2, timeout=120)
        self._client = sdk_client

    def request_options(self):
        s = self.settings
        options = {"model": s.model, "max_tokens": s.max_output_tokens, "output_config": {"effort": s.effort}}
        if s.thinking == "between_tools":
            options["thinking"] = {"type": "between_tools"}
        return options

    def create(self, **params):
        from . import spend
        spend.check()   # hard spending cap for live calls
        params = {**self.request_options(), **params}
        if self.settings.fallback:
            response = self._client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **params)
        else:
            response = self._client.messages.create(**params)
        spend.record("agent", params.get("model"), getattr(response, "usage", None))
        return response


# ---------------------------------------------------------------------------------------------------------------- fake
@dataclass
class Block:
    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict = field(default_factory=dict)


@dataclass
class Usage:
    input_tokens: int = 100
    output_tokens: int = 50
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass
class FakeMessage:
    content: list
    stop_reason: str = "tool_use"
    usage: Usage = field(default_factory=Usage)
    model: str = "fake"


def _texts(content):
    if isinstance(content, str):
        return [content]
    out = []
    for block in content:
        if isinstance(block, dict):
            if block.get("type") == "text":
                out.append(block["text"])
            elif block.get("type") == "tool_result":
                out.append(block.get("content") if isinstance(block.get("content"), str) else json.dumps(block.get("content")))
    return out


class FakeClient:
    """Replays scripted plans. A plan is a list of steps; each step is a list of tool calls {name, input}.

    In inputs, "$results" is replaced by the result ids returned in this turn, "$candidates" by the first two follow-up
    candidates (as {candidate_id, question}). Plans are keyed by question (case-insensitive); "*" is the default plan.
    """

    def __init__(self, plans, settings=None):
        if isinstance(plans, (str, Path)):
            plans = json.loads(Path(plans).read_text(encoding="utf-8"))
        self.plans = {k.lower(): v for k, v in plans.items()}
        self.settings = settings or load_settings()
        self.calls = []

    def _turn(self, messages):
        """(question, list of tool-result texts in this turn, number of assistant messages in this turn)."""
        start = 0
        for i, m in enumerate(messages):
            if m["role"] == "user" and any(isinstance(b, dict) and b.get("type") == "text" and b["text"].startswith("# Current context")
                                           for b in (m["content"] if isinstance(m["content"], list) else [])):
                start = i
        first = messages[start]
        question = [b["text"] for b in first["content"] if b.get("type") == "text"][-1]
        results, assistants = [], 0
        for m in messages[start + 1:]:
            if m["role"] == "assistant":
                assistants += 1
            else:
                results += _texts(m["content"])
        return question, results, assistants

    def create(self, **params):
        self.calls.append(params)
        question, results, step = self._turn(params["messages"])
        plan = self.plans.get(question.strip().lower()) or self.plans.get("*") or []
        if step >= len(plan):
            step = len(plan) - 1
        calls = plan[step] if plan else [{"name": "final_answer", "input": {"answer": "I have no plan for this question.", "show": [],
                                                                                 "explanation": "", "follow_ups": [], "assumptions": ""}}]
        if any(call["name"] == "raise" for call in calls):
            raise RuntimeError("Fake API error for tests")
        result_ids, cands = [], []
        for text in results:
            result_ids += re.findall(r'"result_id": "(R\d+)"', text)
            cands += re.findall(r'"id": "(F\d+)", "question": "([^"]+)"', text)
        content = []
        for i, call in enumerate(calls):
            raw = json.dumps(call.get("input", {}))
            raw = raw.replace('"$results"', json.dumps(list(dict.fromkeys(result_ids))))
            raw = raw.replace('"$candidates"', json.dumps([{"candidate_id": c, "question": q} for c, q in cands[:2]]))
            if call["name"] == "text":
                content.append(Block(type="text", text=call["input"]["text"]))
            else:
                content.append(Block(type="tool_use", id=f"toolu_{len(self.calls)}_{i}", name=call["name"], input=json.loads(raw)))
        stop = "tool_use" if any(b.type == "tool_use" for b in content) else "end_turn"
        return FakeMessage(content=content, stop_reason=stop)
