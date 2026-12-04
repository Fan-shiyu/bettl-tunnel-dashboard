"""Follow-up candidates built from the catalogue's related links: deeper (a related analysis), compare (another location
or the dashboard standard), explain (the chart or a term). Each candidate names its target function and parameters.
"""
from __future__ import annotations

from . import catalog
from .context import LOCATION_TEXT


def _entry(ref):
    return catalog.entries().get(ref)


def candidates(session, result_ids, limit=6):
    out, seen = [], set()

    def add(kind, question, function_id, params=None, location=None):
        if question.lower() in seen or len(out) >= limit:
            return
        seen.add(question.lower())
        out.append({"id": f"F{len(session.candidates) + len(out) + 1}", "type": kind, "question": question,
                    "function_id": function_id, "params": params or {}, "location": location})

    stored = [session.results[r] for r in result_ids if r in session.results] or list(session.results.values())[-1:]
    for item in stored:
        entry = catalog.function_entry(item.function_id) or {}
        # Deeper: the related analyses' own example questions.
        for ref in entry.get("related") or []:
            target = _entry(ref)
            if target and target.get("example_questions"):
                add("deeper", target["example_questions"][0], target["function_id"], target.get("default_params"))
            if sum(1 for c in out if c["type"] == "deeper") >= 2:
                break
        # Compare: the other tube, or all locations.
        location = item.filters.location
        if location == "all":
            add("compare", "And in tube 2 only?", item.function_id, item.params, "T.20")
            add("compare", "And in tube 1 only?", item.function_id, item.params, "T.10")
        else:
            other = "T.20" if location == "T.10" else "T.10"
            add("compare", f"And in {LOCATION_TEXT.get(other, other)}?", item.function_id, item.params, other)
            add("compare", "And for all locations?", item.function_id, item.params, "all")
        # Explain: the dashboard chart for this analysis, or what the concept means.
        elements = [e for e in catalog.entries().values() if e.get("element_id") and e["function_id"] == item.function_id and e["kind"] == "chart"]
        if elements:
            add("explain", f"Explain the {elements[0]['concept'].lower()} chart", item.function_id, elements[0].get("default_params"))
        elif entry.get("concept"):
            add("explain", f"What does {entry['concept'].lower()} mean?", item.function_id, entry.get("default_params"))
        for question in (entry.get("example_questions") or [])[1:2]:
            add("deeper", question, item.function_id, item.params)
    return out[:limit]
