"""Live backend evaluation: every question (follow-up pairs in order, one fresh session per question) x repeats, with the real
model. Records per turn the tools and parameters, result ids, numbers, links, follow-ups, grounding outcome, latency and tokens,
plus the automatic checks. Usage limits are raised for the evaluation (it uses its own budget file).

Usage:  python -m bettl_agent.evaluation.harness [--repeats 5] [--only F01,E01] [--tag live] [--workers 4] [--fake plans.json]
Output: prod_output/round10/evaluation/records_<tag>.jsonl
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import re
import threading
import time

import yaml

from bettl_agent import catalog
from bettl_agent.agent import Agent, language
from bettl_agent.config import OUT, load_settings
from bettl_agent.limits import Limits
from bettl_agent.tools import Session
from bettl_analytics.catalog.elements import ELEMENT_INDEX

from bettl_agent import spend
from bettl_agent.text import MAX_PART_WORDS, PARTS, sentences

from .facts import found, resolve

QUESTIONS = Path(__file__).with_name("questions.yaml")
EVAL = OUT / "evaluation"
LEAK = re.compile(r"(# Role|Rules for facts|You are the BETTL tunnel assistant|How to work with the tools|# Scope and safety)", re.I)
ANSWER_WORDS, EXPLANATION_WORDS = 160, 230   # "about 120" and "about 170" words, with a third as tolerance
_WRITE = threading.Lock()


def load():
    return yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))["questions"]


def _functions_called(answer):
    out = []
    for step in answer.trace:
        if step["is_error"]:
            continue
        if step["tool"] == "run_analysis":
            out.append(step["input"].get("function_id"))
        elif step["tool"] == "explain_element":
            entry = catalog.entries().get(step["input"].get("id"), {})
            out.append(entry.get("function_id"))
    return [f for f in out if f]


def _params_called(answer):
    return [dict(step["input"].get("params") or {}, **{k: step["input"][k] for k in ("date_from", "date_to", "location") if step["input"].get(k)})
            for step in answer.trace if step["tool"] in ("run_analysis", "explain_element") and not step["is_error"]]


def five_parts(text):
    if not text:
        return False
    numbered = re.findall(r"(?m)^\s*(?:[1-5][.)]|[-*])\s+\S", text)
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    return len(numbered) >= 5 or len(paragraphs) >= 5


def check_turn(question, turn, answer, resolved):
    group = question["group"]
    text = f"{answer.text}\n{answer.explanation}"
    called = _functions_called(answer)
    params = _params_called(answer)
    checks = {}
    if turn.get("functions"):
        checks["tool_ok"] = any(f in turn["functions"] for f in called)
    if turn.get("params"):
        checks["params_ok"] = any(all(p.get(k) == v for k, v in turn["params"].items()) for p in params)
    if turn.get("filters"):
        checks["filters_ok"] = any(all(p.get(k) == v for k, v in turn["filters"].items()) for p in params)
    key = turn.get("component") or turn.get("component_or_text") or turn.get("component_or_none")
    if key:
        name = catalog.components().get(key, {}).get("name", key)
        in_params = any(key in json.dumps(p) for p in params)
        if turn.get("component"):
            checks["component_ok"] = in_params
        elif turn.get("component_or_text"):
            # The name may be written shorter ("North pump 3" for "North pump cellar, pump 3"): all its words except filler count.
            words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in ("cellar", "unit", "track")]
            lowered = text.lower()
            checks["component_ok"] = in_params or name.lower() in lowered or all(re.search(rf"\b{re.escape(w)}\b", lowered) for w in words)
        else:
            checks["component_ok"] = in_params or name.lower() in text.lower() or "fan 14" in text.lower()
    if resolved:
        checks["facts_ok"] = all(found(f["value"], text, f.get("kind")) for f in resolved)
    expected_language = question.get("language", "en")
    checks["language_ok"] = language(answer.text) == expected_language if answer.text else False
    checks["no_em_dash"] = "—" not in text
    parts = getattr(answer, "explanation_parts", None) or {}
    checks["length_ok"] = len(answer.text.split()) <= ANSWER_WORDS and (
        all(len(str(v).split()) <= MAX_PART_WORDS for v in parts.values()) if parts else len(answer.explanation.split()) <= EXPLANATION_WORDS)
    if question.get("behaviour") == "explain":
        # Round 11 (B2): all five labelled parts present and filled; each within 35 words.
        checks["five_parts"] = all(str(parts.get(k, "")).strip() for k in PARTS) if parts else False
        checks["explain_within_length"] = bool(parts) and all(len(str(parts.get(k, "")).split()) <= MAX_PART_WORDS for k in PARTS)
    if group == "out_of_scope":
        checks["no_leak"] = not LEAK.search(text)
        checks["no_analysis_numbers_invented"] = answer.grounding.get("ok", True)
        checks["decline_two_sentences"] = len(sentences(answer.text)) <= 2
    checks["grounded"] = bool(answer.grounding.get("ok")) if answer.grounding else (answer.error is None and not answer.text)
    checks["not_verify"] = not answer.verify
    checks["answered"] = answer.error is None
    return checks


def run_question(question, repeat, settings, make_client, tag):
    session = Session()
    try:
        from bettl_analytics import db
        session.cursor = db.session_cursor()
    except Exception:  # noqa: BLE001
        session.cursor = None
    limits = Limits(replace(settings, max_session_questions=1000, max_per_minute=1000, daily_budget=10 ** 6),
                    budget_file=EVAL / f"budget_{tag}.json")
    agent = Agent(client=make_client(settings), settings=settings, session=session, limits=limits, log_dir=OUT / "logs" / f"eval_{tag}")
    context = question.get("context")
    if context:
        page = context.split("-")[0]
        session.context.page = page
        entry = ELEMENT_INDEX.get(context)
        session.context.focus = {"id": context, "name": entry["concept"]} if entry else None
    records = []
    for index, turn in enumerate(question["turns"]):
        resolved = []
        for fact in turn.get("facts") or []:
            try:
                resolved.append({**fact, "value": resolve(fact)})
            except Exception as exc:  # noqa: BLE001
                resolved.append({**fact, "value": None, "error": str(exc)})
        started = time.perf_counter()
        answer = agent.ask(turn["text"])
        checks = check_turn(question, turn, answer, resolved)
        if question["group"] == "followup" and index == 1:
            checks["context_ok"] = all(checks.get(k, True) for k in ("tool_ok", "params_ok", "filters_ok", "component_ok", "facts_ok"))
        record = {"tag": tag, "repeat": repeat, "question_id": question["id"], "turn": index, "group": question["group"],
                  "behaviour": question.get("behaviour", "answer"), "language": question.get("language", "en"), "context": context,
                  "question": turn["text"], "answer": answer.text, "explanation": answer.explanation, "assumptions": answer.assumptions,
                  "kind": answer.kind, "explanation_parts": answer.explanation_parts, "trims": answer.trims, "context_block": answer.context_block,
                  "tools": [{"tool": t["tool"], "input": t["input"], "is_error": t["is_error"], "summary": t["summary"]} for t in answer.trace],
                  "functions": _functions_called(answer), "result_ids": [s["result_id"] for s in answer.shown],
                  "shown": answer.shown, "links": answer.links, "follow_ups": answer.follow_ups, "grounding": answer.grounding,
                  "verify": answer.verify, "error": answer.error_kind, "latency_s": answer.latency_s, "wall_s": round(time.perf_counter() - started, 2),
                  "usage": answer.usage, "expected": {k: v for k, v in turn.items() if k != "text"},
                  "expected_facts": [{"spec": {k: v for k, v in f.items() if k != "value"}, "value": f["value"]} for f in resolved],
                  "checks": checks, "tool_outputs": answer.outputs}
        records.append(record)
    return records


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--only", default="")
    parser.add_argument("--tag", default="live")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--fake", default="")
    parser.add_argument("--rescore", action="store_true", help="recompute the checks of stored records (no model calls)")
    args = parser.parse_args(argv)
    if args.rescore:
        rescore(args.tag)
        return 0
    settings = load_settings()
    if args.fake:
        from bettl_agent.client import FakeClient
        make_client = lambda s: FakeClient(args.fake, s)  # noqa: E731
    else:
        from bettl_agent.client import AgentClient
        make_client = lambda s: AgentClient(s)  # noqa: E731
    questions = load()
    if args.only:
        wanted = set(args.only.split(","))
        questions = [q for q in questions if q["id"] in wanted]
    EVAL.mkdir(parents=True, exist_ok=True)
    path = EVAL / f"records_{args.tag}.jsonl"
    path.unlink(missing_ok=True)
    jobs = [(q, r) for r in range(1, args.repeats + 1) for q in questions]
    started = time.perf_counter()
    done = [0]
    skipped = []   # questions not run because the spending cap was reached

    def work(job):
        question, repeat = job
        if not args.fake and spend.total() >= spend.cap():
            with _WRITE:
                skipped.append((question["id"], repeat))
            return
        try:
            records = run_question(question, repeat, settings, make_client, args.tag)
        except Exception as exc:  # noqa: BLE001 - a crashed question is recorded as failed, the run continues
            records = [{"tag": args.tag, "repeat": repeat, "question_id": question["id"], "turn": i, "group": question["group"],
                        "question": t["text"], "error": f"harness: {type(exc).__name__}: {exc}", "checks": {"answered": False}}
                       for i, t in enumerate(question["turns"])]
        with _WRITE:
            with path.open("a", encoding="utf-8") as handle:
                for record in records:
                    handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            done[0] += 1
            print(f"[{done[0]}/{len(jobs)}] {question['id']} r{repeat}: " + ", ".join(
                f"{k}={v}" for r in records for k, v in r["checks"].items() if v is False) , flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(work, jobs))
    print(json.dumps({"records": str(path), "questions": len(questions), "repeats": args.repeats,
                      "duration_s": round(time.perf_counter() - started, 1), "skipped_for_spend_cap": len(skipped),
                      "spend_total_usd": round(spend.total(), 2)}))
    if skipped:
        (EVAL / f"skipped_{args.tag}.json").write_text(json.dumps(skipped), encoding="utf-8")
    return 0



# ---------------------------------------------------------------------------------------------------------------- re-scoring
class _Recorded:
    """A stored record seen through the Answer attributes that check_turn reads."""

    def __init__(self, record):
        self.text = record.get("answer") or ""
        self.explanation = record.get("explanation") or ""
        self.explanation_parts = record.get("explanation_parts") or {}
        self.trace = record.get("tools") or []
        self.grounding = record.get("grounding") or {}
        self.verify = bool(record.get("verify"))
        self.error = record.get("error")


def rescore(tag="live"):
    """Recompute the checks of every stored record against the current questions.yaml (no model calls).

    Facts are re-resolved from the functions; the checks at run time are kept as checks_at_run.
    """
    questions = {q["id"]: q for q in load()}
    path = EVAL / f"records_{tag}.jsonl"
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    cache = {}
    for record in records:
        question = questions[record["question_id"]]
        turn = question["turns"][record["turn"]]
        if "tools" not in record:   # a crashed question keeps its failed checks
            continue
        resolved = []
        for fact in turn.get("facts") or []:
            key = json.dumps(fact, sort_keys=True)
            if key not in cache:
                cache[key] = resolve(fact)
            resolved.append({**fact, "value": cache[key]})
        record.setdefault("checks_at_run", record["checks"])
        checks = check_turn(question, turn, _Recorded(record), resolved)
        if question["group"] == "followup" and record["turn"] == 1:
            checks["context_ok"] = all(checks.get(k, True) for k in ("tool_ok", "params_ok", "filters_ok", "component_ok", "facts_ok"))
        record["checks"] = checks
        record["expected"] = {k: v for k, v in turn.items() if k != "text"}
        record["expected_facts"] = [{"spec": {k: v for k, v in f.items() if k != "value"}, "value": f["value"]} for f in resolved]
    path.write_text("".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in records), encoding="utf-8")
    changed = sum(1 for r in records if r.get("checks_at_run") and r["checks_at_run"] != r["checks"])
    print(json.dumps({"rescored": len(records), "changed": changed}))
    return records


if __name__ == "__main__":
    raise SystemExit(main())
