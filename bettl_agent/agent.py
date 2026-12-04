"""One grounded turn: context -> model with tools (at most 5 tool calls) -> final_answer -> grounding check -> Answer.

Thinking blocks are passed back unchanged within a turn (append-only); a new turn starts from plain-text history, so no
edited history is ever replayed. Links, charts and component ids are built here and in the UI, never by the model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import time

from . import grounding, links
from .config import load_settings
from .limits import LimitReached, Limits
from .logging_ import log_turn
from .prompt import context_block, system_blocks, system_prompt
from .text import PARTS, cap_words, explanation_text, first_sentences, has_explanation, normalise_explanation
from .tools import Session, execute, step_text, tool_definitions

DUTCH = {"de", "het", "een", "en", "van", "waren", "hoeveel", "welke", "wanneer", "waarom", "hoe", "laatst", "deze", "grafiek", "leg", "uit",
         "er", "zijn", "voor", "niet", "beschikbaar", "langst", "storing", "storingen", "waarschuwingen", "gedraaid", "hebben", "wat", "ik",
         "bij", "ook", "nog", "dan", "dit", "dat", "was", "werd", "uur", "dagen", "buis", "pomp", "ventilator", "bluswaterpompen",
         "staat", "hieronder", "uitleg", "onder", "boven", "sinds", "tussen", "naar", "kan", "kunnen", "wordt", "geen", "alle", "elke",
         "vanaf", "tot", "maar", "omdat", "zoals", "veel", "meer", "minder", "keer", "elk", "toont", "laat", "zie", "zien"}
NUDGE = "Please finish now by calling final_answer with the structured answer."
REFUSAL = re.compile(r"(I can(?:'|’)t|I cannot|I can not|I am not able|I'm not able|I do not have|I don't have|Sorry|Unfortunately|"
                     r"The (?:tunnel )?data (?:does not|doesn't|has no|contains no|cannot)|"
                     r"Dat kan ik niet|Ik kan (?:geen|niet|dat niet)|Helaas|De (?:tunnel)?data (?:bevat|heeft) geen)", re.I)
ERROR_TEXT = {"rate_limit": "The assistant is busy right now. Please try again in a moment.",
              "connection": "The assistant could not be reached. Check the connection and try again.",
              "api": "The assistant had a problem answering. Please try again.",
              "refusal": "I can't help with that request. I can answer questions about the Best tunnel data, such as warnings, outages, safety margins, standby assets, train detection and data health.",
              "no_answer": "I could not finish an answer for this question. Please try rephrasing it.",
              "budget": "The assistant's spending cap for this evaluation is reached; the dashboard still works."}


ENGLISH = {"the", "and", "of", "was", "were", "is", "are", "to", "for", "with", "that", "this", "there", "how", "many", "which", "when",
           "did", "last", "what", "it", "on", "in", "a", "an", "from", "by", "not", "has", "have", "had", "after", "before", "about"}


def language(text):
    """'nl' when Dutch function words outnumber English ones (names and codes in either language are ignored)."""
    words = re.findall(r"[a-zà-ü]+", text.lower())
    dutch = sum(1 for w in words if w in DUTCH)
    english = sum(1 for w in words if w in ENGLISH)
    return "nl" if dutch > english else "en"


@dataclass
class Answer:
    question: str
    text: str = ""
    explanation: str = ""
    shown: list = field(default_factory=list)        # [{"result_id", "function_id", "params"}]
    links: list = field(default_factory=list)
    follow_ups: list = field(default_factory=list)   # [{"question", "candidate_id", "function_id"}]
    assumptions: str = ""
    verify: bool = False
    grounding: dict = field(default_factory=dict)
    trace: list = field(default_factory=list)        # [{"tool", "input", "is_error", "summary"}]
    components: list = field(default_factory=list)
    language: str = "en"
    usage: dict = field(default_factory=dict)
    latency_s: float = 0.0
    error: str | None = None
    error_kind: str | None = None
    retry: bool = False
    steps: list = field(default_factory=list)        # plain-language status steps shown while working
    outputs: list = field(default_factory=list)      # this turn's successful tool outputs (compact, as sent to the model)
    kind: str = "answer"                             # answer, explain, decline or clarify (B1)
    explanation_parts: dict = field(default_factory=dict)   # the five capped parts of a chart explanation (B2)
    trims: list = field(default_factory=list)        # what the code trimmed or filled (B1, B2), logged
    context_block: str = ""                          # the context block sent with this turn (given to the judge, B5)

    def as_dict(self):
        return {k: v for k, v in self.__dict__.items()}


def _usage_add(total, usage):
    for name in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
        total[name] = total.get(name, 0) + int(getattr(usage, name, 0) or 0)


def _summary(output):
    if "error" in output:
        return output["error"][:160]
    if "result_id" in output:
        return f"{output['result_id']}: {output.get('title', '')}"[:160]
    for key in ("entries", "matches", "candidates", "definitions"):
        if key in output:
            return f"{len(output[key])} {key}"
    return ""


class Agent:
    def __init__(self, client=None, settings=None, session=None, limits=None, log_dir=None, log=True):
        self.settings = settings or load_settings()
        if client is None:
            from .client import AgentClient
            client = AgentClient(self.settings)
        self.client = client
        self.session = session or Session()
        self.limits = limits or Limits(self.settings)
        self.log_dir = log_dir
        self.log = log

    def new_conversation(self):
        self.session.reset()
        self.limits.reset_session()

    # ------------------------------------------------------------------------------------------------------------ turn
    def ask(self, question, on_step=None):
        started = time.perf_counter()
        answer = Answer(question=question, language=language(question))
        outer = on_step

        def on_step(text):
            answer.steps.append(text)
            if outer:
                outer(text)
        try:
            self.limits.check_and_count()
        except LimitReached as exc:
            answer.error, answer.error_kind = exc.message, f"limit_{exc.kind}"
            return self._finish(answer, started, [])
        self.session.found_components.clear()
        ctx = self.session.context
        block = context_block(ctx, question)
        messages = ctx.history() + [{"role": "user", "content": [{"type": "text", "text": block}, {"type": "text", "text": question}]}]
        outputs, final, tool_calls, nudged, retried = [], None, 0, False, False
        try:
            for _ in range(self.settings.max_tool_calls + 4):
                response = self.client.create(system=system_blocks(), tools=tool_definitions(), messages=messages)
                _usage_add(answer.usage, getattr(response, "usage", None))
                if response.stop_reason == "refusal":
                    answer.error, answer.error_kind = ERROR_TEXT["refusal"], "refusal"
                    break
                messages.append({"role": "assistant", "content": response.content})
                uses = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
                if not uses:
                    if not nudged:
                        nudged = True
                        messages.append({"role": "user", "content": NUDGE})
                        continue
                    text = " ".join(getattr(b, "text", "") for b in response.content if getattr(b, "type", None) == "text").strip()
                    final = {"kind": "answer", "answer": text, "show": [], "explanation": "", "follow_ups": [], "assumptions": ""}
                    break
                results, final_block = [], None
                for use in uses:
                    if use.name == "final_answer":
                        final_block = use
                        continue
                    if on_step:
                        on_step(step_text(use.name, use.input or {}))
                    tool_calls += 1
                    if tool_calls > self.settings.max_tool_calls:
                        output, is_error = {"error": "Tool limit reached for this question; call final_answer now with what you have."}, True
                    else:
                        output, is_error = execute(self.session, use.name, use.input or {})
                    text = json.dumps(output, ensure_ascii=False, default=str)
                    if not is_error:
                        outputs.append(output)
                    answer.trace.append({"tool": use.name, "input": use.input, "is_error": is_error, "summary": _summary(output)})
                    results.append({"type": "tool_result", "tool_use_id": use.id, "content": text, **({"is_error": True} if is_error else {})})
                if final_block is not None:
                    if on_step:
                        on_step(step_text("final_answer", {}))
                    candidate = dict(final_block.input or {})
                    check = grounding.check(candidate.get("answer", "") + "\n" + explanation_text(candidate.get("explanation")),
                                            outputs, block, system_prompt())
                    if not check.ok and not retried:
                        retried = True
                        wrong = ", ".join(m["text"] for m in check.mismatches[:8])
                        results.append({"type": "tool_result", "tool_use_id": final_block.id, "is_error": True,
                                        "content": f"These numbers or dates are not in this turn's tool results: {wrong}. Correct the answer "
                                                   "using only numbers from the tool results (or run the analysis that gives them), then call final_answer again."})
                        answer.trace.append({"tool": "final_answer", "input": {"answer": candidate.get("answer", "")[:200]}, "is_error": True,
                                             "summary": f"grounding retry: {wrong}"[:160]})
                        messages.append({"role": "user", "content": results})
                        continue
                    final = candidate
                    answer.grounding = {"ok": check.ok, "checked": check.checked, "mismatches": check.mismatches, "retried": retried,
                                        "scrubbed": check.scrubbed}
                    answer.verify = not check.ok
                    break
                messages.append({"role": "user", "content": results})
        except Exception as exc:  # noqa: BLE001 - API errors become friendly messages
            answer.error_kind = _error_kind(exc)
            answer.error = ERROR_TEXT.get(answer.error_kind, ERROR_TEXT["api"])
            answer.retry = True
            answer.trace.append({"tool": "error", "input": {}, "is_error": True, "summary": type(exc).__name__})
        if final is None and answer.error is None:
            answer.error, answer.error_kind, answer.retry = ERROR_TEXT["no_answer"], "no_answer", True
        answer.context_block = block
        if final is not None:
            self._fill(answer, final, outputs, block)
        return self._finish(answer, started, outputs)

    # ------------------------------------------------------------------------------------------------------------ answer
    def _fill(self, answer, final, outputs, block):
        text, changes = grounding.scrub(final.get("answer", ""))
        assumptions, extra = grounding.scrub(final.get("assumptions", "") or "")
        kind = final.get("kind") if final.get("kind") in ("answer", "explain", "decline", "clarify") else "answer"
        # B1: a reply that ran no analysis and opens with a refusal is a decline, whatever kind the model chose.
        if kind == "answer" and not any("result_id" in o for o in outputs) and REFUSAL.match(text.strip()):
            kind = "decline"
            answer.trims.append({"field": "kind", "action": "answer without analysis that opens with a refusal treated as a decline"})
        answer.kind = kind
        more = []
        # B1: a decline keeps at most its first two sentences.
        if kind == "decline":
            text, trimmed = first_sentences(text, 2)
            if trimmed:
                answer.trims.append({"field": "answer", "action": "decline trimmed to 2 sentences"})
        # B2: an explanation has five parts of at most 35 words; an empty caveat gets the scope sentence and catalogue caveat.
        parts = normalise_explanation(final.get("explanation"))
        if kind == "explain" or has_explanation(parts):
            for name in PARTS:
                value, scrubbed = grounding.scrub(parts[name])
                more += scrubbed
                value, cut = cap_words(value)
                if cut:
                    answer.trims.append({"field": name, "action": "trimmed to 35 words at a sentence boundary"})
                parts[name] = value
            if not parts["caveat"]:
                parts["caveat"] = cap_words(self._caveat_fill(outputs, answer.language))[0]
                answer.trims.append({"field": "caveat", "action": "filled with the scope sentence and catalogue caveat"})
            answer.explanation_parts = parts
        explanation = explanation_text(parts) if answer.explanation_parts else ""
        if not answer.grounding:
            check = grounding.check(text + "\n" + explanation, outputs, block, system_prompt())
            answer.grounding = {"ok": check.ok, "checked": check.checked, "mismatches": check.mismatches, "retried": False,
                                "scrubbed": check.scrubbed}
            answer.verify = not check.ok and check.checked > 0
        answer.grounding["scrubbed"] = sorted(set(answer.grounding.get("scrubbed", []) + changes + more + extra))
        answer.text, answer.explanation, answer.assumptions = text, explanation, assumptions
        results = self.session.results
        shown = [r for r in final.get("show") or [] if r in results]
        answer.shown = [{"result_id": r, "function_id": results[r].function_id, "params": results[r].params} for r in shown]
        follow = []
        for item in final.get("follow_ups") or []:
            cand = self.session.candidates.get(item.get("candidate_id")) if isinstance(item, dict) else None
            question = (item.get("question") if isinstance(item, dict) else str(item)) or (cand or {}).get("question")
            if question:
                follow.append({"question": grounding.scrub(question)[0], "candidate_id": (cand or {}).get("id"),
                               "function_id": (cand or {}).get("function_id"), "from_candidates": cand is not None})
        answer.follow_ups = follow[:3]
        # Components in the answer: those the agent looked up and named, plus component parameters of shown results.
        comps = []
        for key, name in self.session.found_components.items():
            if name.lower() in (text + explanation).lower():
                comps.append(key)
        for item in answer.shown:
            for value in (item["params"] or {}).values():
                if isinstance(value, str) and value.startswith("*T."):
                    comps.append(value)
        answer.components = list(dict.fromkeys(comps))
        answer.links = links.links_for(answer.shown, {r: results[r].filters for r in shown}, answer.components)
        if self.session.context and answer.components:
            from . import catalog
            key = answer.components[0]
            self.session.context.component = {"object_key": key, "name": catalog.components().get(key, {}).get("name", key)}

    def _caveat_fill(self, outputs, lang):
        """Scope sentence (period, location, standard settings) plus the catalogue caveat of the explained element or result."""
        from datetime import date
        months_en = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
        months_nl = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober", "november", "december"]
        source = next((o for o in reversed(outputs) if "explain_what" in o), None) or next((o for o in reversed(outputs) if "scope" in o), {})
        scope = source.get("scope") or {}
        try:
            start, end = (date.fromisoformat(x.strip()) for x in scope.get("period", "").split(" to "))
        except ValueError:
            start, end = date(2026, 6, 8), date(2026, 10, 27)
        location = scope.get("location", "all locations")
        if lang == "nl":
            loc = {"all locations": "alle locaties", "tube 1": "buis 1", "tube 2": "buis 2", "platform": "perron"}.get(location, location)
            return (f"Dit gaat over {start.day} {months_nl[start.month - 1]} tot {end.day} {months_nl[end.month - 1]} {end.year}, {loc}, "
                    "met de standaardinstellingen van het dashboard.")
        sentence = (f"This covers {start.day} {months_en[start.month - 1]} to {end.day} {months_en[end.month - 1]} {end.year}, {location}, "
                    "with the standard dashboard settings.")
        caveat = (source.get("caveat") or "").strip()
        return f"{sentence} {caveat}".strip()

    def _finish(self, answer, started, outputs):
        answer.outputs = list(outputs)
        answer.latency_s = round(time.perf_counter() - started, 2)
        if answer.text:
            self.session.context.add_turn(answer.question, answer.text)
        if self.log:
            try:
                log_turn({"question": answer.question, "language": answer.language, "kind": answer.kind, "trims": answer.trims,
                          "tools": [{"tool": t["tool"], "input": t["input"], "is_error": t["is_error"]} for t in answer.trace],
                          "result_ids": [s["result_id"] for s in answer.shown], "grounding": answer.grounding, "verify": answer.verify,
                          "link_types": [l["type"] for l in answer.links], "latency_s": answer.latency_s, "usage": answer.usage,
                          "error": answer.error_kind}, self.log_dir)
            except OSError:
                pass
        return answer


def _error_kind(exc):
    from .spend import SpendCapReached
    if isinstance(exc, SpendCapReached):
        return "budget"
    try:
        import anthropic
    except ImportError:  # pragma: no cover
        return "api"
    if isinstance(exc, anthropic.RateLimitError):
        return "rate_limit"
    if isinstance(exc, anthropic.APIConnectionError):
        return "connection"
    if isinstance(exc, anthropic.APIStatusError):
        return "api"
    return "api"
