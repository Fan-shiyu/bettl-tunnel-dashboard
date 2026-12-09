"""The seven agent tools: definitions (sent to the model) and executors (run here, over the registered analysis functions).

Results stay server-side in the Session (full AnalysisResult for charts and CSV); the model receives a compact version.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import json
import math
import re

from bettl_analytics import Filters

from . import catalog, links
from .chart_description import describe
from .context import Context, LOCATION_TEXT
from .followups import candidates as followup_candidates
from .visuals import builder_for

MAX_ROWS = 20
PRIVATE_KEYS = re.compile(r"(message|melding|raw_text|operator|user|initial|person|author|login)", re.I)
LOCATIONS = ["all", "T.00", "T.10", "T.20", "T.81", "T.95"]

TOOLS = [
    {"name": "search_catalog",
     "description": "Search the analysis catalogue (English and Dutch terms work). Returns up to 8 entries: id (element id like P2-C1 "
                    "or function id), what it explains, where it is shown, its concept, example questions and default parameters.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "What the user wants to know, in their words."},
         "page": {"type": "string", "description": "Optional page id (P1 to P11) or page name to restrict to."},
         "kind": {"type": "string", "enum": ["KPI", "chart", "table"], "description": "Optional element kind."}},
         "required": ["query"]}},
    {"name": "find_component",
     "description": "Find a component (equipment item) from a free-text name, tag code or Dutch term. Returns up to 5 matches with "
                    "display name, object key (the ID to pass to analyses), component type and system.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "run_analysis",
     "description": "Run a registered analysis function. Returns a compact result: result_id, title, headline metrics, up to 20 rows "
                    "with column labels and units, n, caveats, has_chart, scope and whether the settings equal the dashboard's. "
                    "Dates are YYYY-MM-DD; location is one of all, T.00 (platform), T.10 (tube 1), T.20 (tube 2), T.81 (north pump "
                    "cellar), T.95 (south pump cellar). Leave date_from, date_to and location out to use the context filters.",
     "input_schema": {"type": "object", "properties": {
         "function_id": {"type": "string"},
         "params": {"type": "object", "description": "Function parameters (not the filters); see default_params from search_catalog."},
         "date_from": {"type": "string"}, "date_to": {"type": "string"},
         "location": {"type": "string", "enum": LOCATIONS}},
         "required": ["function_id"]}},
    {"name": "explain_element",
     "description": "Explain a dashboard element (id like P3-C1) or an analysis function: what it shows, how to read it, what to watch "
                    "for, the caveat, a description of its chart (axes, colours, lines) and its current headline numbers and key rows.",
     "input_schema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "Element id (P2-C1) or function id."},
         "params": {"type": "object", "description": "Optional function parameters."}},
         "required": ["id"]}},
    {"name": "get_definition",
     "description": "Plain definition of a term from the glossary, the catalogue and the Methods page. Dutch terms are resolved.",
     "input_schema": {"type": "object", "properties": {"term": {"type": "string"}}, "required": ["term"]}},
    {"name": "get_followup_candidates",
     "description": "Candidate follow-up questions (4 to 6) for the results you will show, each with an id. Choose 2 or 3 of them.",
     "input_schema": {"type": "object", "properties": {"result_ids": {"type": "array", "items": {"type": "string"}}},
                      "required": ["result_ids"]}},
    {"name": "final_answer",
     "description": "Finish the turn with the structured answer. Always call this last.",
     "input_schema": {"type": "object", "additionalProperties": False, "properties": {
         "kind": {"type": "string", "enum": ["answer", "explain", "decline", "clarify"],
                  "description": "answer: a normal answer; explain: a chart explanation; decline: an out-of-scope or unsafe request; clarify: a short clarifying question."},
         "answer": {"type": "string", "description": "The answer text, in the language of the question. No links. For kind explain, one short lead sentence."},
         "show": {"type": "array", "items": {"type": "string"}, "description": "Result ids to display (charts, KPI cards, links)."},
         "explanation": {"type": "object", "additionalProperties": False,
                         "description": "For kind explain: the five parts, each at most 35 words. For other kinds: all five empty.",
                         "properties": {"what_you_see": {"type": "string"}, "how_to_read": {"type": "string"},
                                        "what_stands_out": {"type": "string"}, "what_it_means": {"type": "string"},
                                        "caveat": {"type": "string"}},
                         "required": ["what_you_see", "how_to_read", "what_stands_out", "what_it_means", "caveat"]},
         "follow_ups": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {
             "candidate_id": {"type": "string"}, "question": {"type": "string"}}, "required": ["candidate_id", "question"]},
             "description": "2 or 3 follow-ups chosen from get_followup_candidates, phrased in the user's language."},
         "assumptions": {"type": "string", "description": "Empty, or one sentence stating an assumption."}},
         "required": ["kind", "answer", "show", "explanation", "follow_ups", "assumptions"]}},
]
TOOL_NAMES = [t["name"] for t in TOOLS]
STEP_TEXT = {"search_catalog": "Looking up analyses", "find_component": "Finding the component", "explain_element": "Reading the chart",
             "get_definition": "Looking up a definition", "get_followup_candidates": "Choosing follow-up questions",
             "final_answer": "Checking the numbers"}


def tool_definitions():
    """Tool definitions with a cache breakpoint on the last one (tools render first, then the system prompt)."""
    tools = [dict(t) for t in TOOLS]
    tools[-1] = {**tools[-1], "cache_control": {"type": "ephemeral"}}
    return tools


def step_text(name, tool_input):
    if name == "run_analysis":
        entry = catalog.function_entry(tool_input.get("function_id", "")) or {}
        concept = entry.get("concept") or str(tool_input.get("function_id", "")).replace("_", " ")
        return f"Running {concept.lower()}"
    return STEP_TEXT.get(name, name)


# ---------------------------------------------------------------------------------------------------------------- session
@dataclass
class Stored:
    result_id: str
    function_id: str
    params: dict
    filters: Filters
    result: object
    compact: dict


@dataclass
class Session:
    context: Context = field(default_factory=Context)
    results: dict = field(default_factory=dict)      # result_id -> Stored
    keys: dict = field(default_factory=dict)         # (function, params, filters) -> result_id
    candidates: dict = field(default_factory=dict)   # candidate id -> candidate
    found_components: dict = field(default_factory=dict)  # object_key -> name (this turn)
    cursor: object = None                            # session database cursor (read-only)

    def reset(self):
        self.context.reset()
        self.results.clear()
        self.keys.clear()
        self.candidates.clear()
        self.found_components.clear()


def _round(value):
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(value, 3)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _clean_row(row):
    return {k: _round(v) for k, v in row.items() if not PRIVATE_KEYS.search(k) and not k.endswith("_key") and k != "object_key"}


def _scope(filters):
    return {"period": f"{filters.date_from.isoformat()} to {filters.date_to.isoformat()}",
            "location": LOCATION_TEXT.get(filters.location, filters.location),
            "settings": "standard dashboard settings (system-wide events and maintenance periods left out, commissioning left out)"
            if not filters.include_commissioning else "commissioning included"}


def compact(stored, dashboard):
    r = stored.result
    columns = [{"name": c.name, "label": c.label_en, "unit": c.unit} for c in r.columns if not PRIVATE_KEYS.search(c.name)]
    rows = [_clean_row(row) for row in r.data[:MAX_ROWS]]
    summaries = {}
    if len(r.data) > MAX_ROWS:   # the model sees 20 rows; column summaries cover all rows
        for column in columns:
            values = [row.get(column["name"]) for row in r.data]
            numbers = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v]
            if numbers and len(numbers) >= len(values) * 0.8:
                summaries[column["name"]] = {"rows": len(numbers), "sum": _round(float(sum(numbers))), "min": _round(float(min(numbers))),
                                             "max": _round(float(max(numbers))), "mean": _round(float(sum(numbers) / len(numbers)))}
    return {"result_id": stored.result_id, "function_id": stored.function_id, "title": r.title,
            "headline": [{"label": m.label, "value": _round(m.value), "unit": m.unit} for m in r.headline],
            "columns": columns, "rows": rows, "rows_total": len(r.data), "column_summaries_all_rows": summaries, "n": r.n, "caveats": list(r.caveats),
            "has_chart": builder_for(stored.function_id) is not None,
            "scope": _scope(stored.filters), "parameters": stored.params,
            "parameters_used": {k: _round(v) for k, v in links.full_params(stored.function_id, stored.params).items()}, "dashboard": dashboard}


class ToolError(Exception):
    pass


def _filters_from(context, tool_input):
    base = context.filters
    update = {}
    for name, field_name in (("date_from", "date_from"), ("date_to", "date_to")):
        if tool_input.get(name):
            try:
                update[field_name] = date.fromisoformat(str(tool_input[name])[:10])
            except ValueError as exc:
                raise ToolError(f"{name} must be a date written as YYYY-MM-DD, got {tool_input[name]!r}.") from exc
    if tool_input.get("location"):
        if tool_input["location"] not in LOCATIONS:
            raise ToolError(f"location must be one of {', '.join(LOCATIONS)}.")
        update["location"] = tool_input["location"]
    try:
        return base.model_copy(update=update) if update else base
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


def _validate(function_id, params):
    from bettl_analytics.registry import REGISTRY
    spec = REGISTRY.get(function_id)
    if spec is None:
        suggestions = [k for k, _, _ in catalog.search(function_id.replace("_", " "), top=3)]
        raise ToolError(f"Unknown function_id {function_id!r}. Closest catalogue entries: {', '.join(suggestions) or 'none'}. Use search_catalog.")
    props = {k: v for k, v in spec.parameters_schema.get("properties", {}).items() if k != "filters"}
    unknown = set(params) - set(props)
    if unknown:
        raise ToolError(f"Unknown parameter(s) {sorted(unknown)} for {function_id}. Allowed: {parameter_summary(function_id)}.")
    try:
        parsed = spec.parameter_model.model_validate({"filters": Filters(), **params})
    except Exception as exc:  # noqa: BLE001 - pydantic validation error, reported in plain words
        message = "; ".join(f"{'.'.join(str(p) for p in e.get('loc', []))}: {e.get('msg')}" for e in getattr(exc, "errors", lambda: [])()) or str(exc)
        raise ToolError(f"Invalid parameters for {function_id}: {message}. Allowed: {parameter_summary(function_id)}.") from exc
    return {k: _round(getattr(parsed, k)) for k in params}


def _episode_options():
    """System-wide events by id with their local start, so "after 23 August" maps to an event, not a date range."""
    from bettl_analytics.registry import run_analysis
    rows = run_analysis("event_episodes", Filters()).data
    return [f"{r['episode']} (event of {r['window_times']})" for r in rows]


PARAMETER_OPTIONS = {"episode": _episode_options}


def parameter_summary(function_id):
    from bettl_analytics.registry import REGISTRY
    spec = REGISTRY[function_id]
    schema = spec.parameters_schema
    defs = schema.get("$defs", {})
    parts = []
    for name, prop in schema.get("properties", {}).items():
        if name == "filters":
            continue
        options = prop.get("enum")
        if not options:
            for alt in prop.get("anyOf", []):
                if "enum" in alt:
                    options = alt["enum"]
                elif "$ref" in alt:
                    options = defs.get(alt["$ref"].split("/")[-1], {}).get("enum")
                elif alt.get("const") is not None:
                    options = (options or []) + [alt["const"]]
        if not options and name in PARAMETER_OPTIONS:
            options = PARAMETER_OPTIONS[name]()
        kind = prop.get("type") or "/".join(str(a.get("type", a.get("const", ""))) for a in prop.get("anyOf", []))
        text = f"{name} ({kind}" + (f", one of {options}" if options else "") + (f", default {prop['default']!r}" if "default" in prop else "") + ")"
        parts.append(text)
    return "; ".join(parts) or "no parameters"


# ---------------------------------------------------------------------------------------------------------------- executors
def run(session, function_id, params=None, filters=None):
    """Run (or reuse) an analysis and store it; returns the Stored record."""
    from bettl_analytics.registry import run_analysis
    params = _validate(function_id, dict(params or {}))
    filters = filters or session.context.filters
    key = (function_id, json.dumps(params, sort_keys=True, default=str), filters.model_dump_json())
    if key in session.keys:
        return session.results[session.keys[key]]
    from bettl_analytics import db
    token = db.bind_cursor(session.cursor) if session.cursor is not None and hasattr(db, "bind_cursor") else None
    try:
        result = run_analysis(function_id, filters, **params)
    finally:
        if token is not None:
            db.unbind_cursor(token)
    result_id = f"R{len(session.results) + 1}"
    kind, _ = links.match(function_id, params, filters)
    dashboard = {"exact": "exact (same as the dashboard)", "closest": "variant (differs from the dashboard view)"}.get(kind, "agent-only (not on the dashboard)")
    stored = Stored(result_id, function_id, params, filters, result, {})
    stored.compact = compact(stored, dashboard)
    session.results[result_id] = stored
    session.keys[key] = result_id
    session.context.remember_analysis(function_id, params, result_id, result.title)
    return stored


def search_catalog(session, query, page=None, kind=None):
    page_id = page
    if page and not re.match(r"^P\d+$", str(page)):
        page_id = next((pid for pid, p in catalog.pages().items() if p["name"].lower() == str(page).lower()), page)
    out = []
    for key, entry, score in catalog.search(query, page=None, kind=kind, top=40):
        if page_id and not (str(key).startswith(f"{page_id}-") or entry.get("production_page") == catalog.pages().get(page_id, {}).get("name")):
            continue
        out.append({"id": key, "function_id": entry["function_id"], "explain_what": entry.get("explain_what"),
                    "surface": entry.get("surface"), "production_page": entry.get("production_page"), "concept": entry.get("concept"),
                    "kind": entry.get("kind"), "example_questions": entry.get("example_questions"),
                    "default_params": entry.get("default_params"), "parameters": parameter_summary(entry["function_id"])})
        if len(out) >= 8:
            break
    return {"entries": out}


def find_component(session, name):
    matches = catalog.find_components(name)
    for m in matches[:5]:
        session.found_components[m["object_key"]] = m["display_name"]
    return {"matches": [{k: v for k, v in m.items() if k != "score"} for m in matches],
            "next": "For one component, call run_analysis with component_profile (failures, outage time and a type-specific figure such "
                    "as runs or detection rate), component_timeline (failures, outages, runs and warnings it drove) or component_history, "
                    "with params {\"component\": <object_key>}."}


def run_analysis_tool(session, function_id, params=None, date_from=None, date_to=None, location=None):
    filters = _filters_from(session.context, {"date_from": date_from, "date_to": date_to, "location": location})
    stored = run(session, function_id, params or {}, filters)
    return stored.compact


def explain_element(session, id, params=None):
    entry = catalog.entries().get(id)
    if entry is None:
        raise ToolError(f"Unknown element or function id {id!r}. Use search_catalog to find it.")
    function_id = entry["function_id"]
    call = dict(entry.get("default_params") or {})
    if entry.get("element_id") and entry["element_id"].startswith("P1-"):
        call.setdefault("as_of", "2026-10-27")
    # F2: the element the user asked about from a page explains what that page showed (its control values, for example the
    # component), and a component in the context replaces the element's example component.
    ctx = session.context
    if ctx is not None and ctx.focus and ctx.focus.get("id") == id:
        call.update(ctx.focus.get("params") or {})
    elif ctx is not None and ctx.component and "component" in _parameter_names(function_id) and not (params or {}).get("component"):
        call["component"] = ctx.component["object_key"]
    call.update(params or {})
    function_id, call = _element_variant(id, function_id, call, ctx)
    stored = run(session, function_id, call)
    from .visuals import figure_for
    try:
        figure = figure_for(function_id, stored.result) if entry.get("kind") != "KPI" else None
        chart = describe(figure) if figure is not None else "No chart for this element."
    except Exception as exc:  # noqa: BLE001
        chart = f"Chart description not available ({type(exc).__name__})."
    metric = entry.get("metric_id")
    headline = stored.compact["headline"]
    if metric:
        focus = [m for m in stored.result.headline if m.id == metric]
        headline = [{"label": m.label, "value": _round(m.value), "unit": m.unit} for m in focus] + headline
    out = {"id": id, "kind": entry.get("kind"), "page": entry.get("production_page"), "concept": entry.get("concept"),
           "explain_what": entry.get("explain_what"), "explain_how_to_read": entry.get("explain_how_to_read"),
           "explain_watch_for": entry.get("explain_watch_for"), "caveat": _caveat(entry, stored),
           "chart_description": chart, "result_id": stored.result_id, "title": stored.result.title,
           "headline": headline[:8], "key_rows": stored.compact["rows"][:8], "columns": stored.compact["columns"],
           "scope": stored.compact["scope"], "dashboard": stored.compact["dashboard"]}
    if function_id == "component_timeline" and call.get("component"):
        out["component_summary"] = _component_summary(session, call["component"], stored)
    return out


def _caveat(entry, stored):
    """The catalogue caveat plus the result's own caveats (small samples, and in the deployed app the reduction caveats R1
    and R2), so an explanation names them: the system prompt takes the explanation's caveat from this field."""
    base = entry.get("caveat")
    extra = [c for c in (stored.compact.get("caveats") or []) if c and not _same_caveat(c, base)]
    return " ".join(p for p in [base, *extra] if p) if extra else base


def _same_caveat(a, b):
    """A result caveat that restates the catalogue caveat (same opening words) is not repeated."""
    if not a or not b:
        return False
    norm = lambda text: " ".join(text.lower().split())  # noqa: E731
    a, b = norm(a), norm(b)
    return a == b or a[:30] == b[:30]


def _element_variant(id, function_id, call, ctx):
    """P9-C2 is the detection rate for a train detector and the measured values for any other component, as on the
    Component page (prod_app/views/p09_component.py), so its function follows the component instead of the catalogue's
    detector_daily_rate. Found by the round 12 live smoke test: the Ask icon passed a non-detector component and the
    detector function refused it."""
    if id != "P9-C2":
        return function_id, call
    component = call.pop("component", None)
    if component is None and not ({"detector", "signal"} & set(call)) and ctx is not None and ctx.component:
        component = ctx.component["object_key"]
    if component is None:
        return function_id, call
    from bettl_analytics.queries import production
    rest = {k: v for k, v in call.items() if k not in ("detector", "signal")}
    if production._kind(component) == "detector":
        return "detector_daily_rate", {**rest, "detector": component.split("=", 1)[1]}
    signal = production.component_signal(component)
    if signal is None:
        raise ToolError("This component has no second chart: P9-C2 is shown only for train detectors and components with measurements.")
    return "signal_detail", {**rest, "signal": signal}


def _parameter_names(function_id):
    from bettl_analytics.registry import REGISTRY
    return set(REGISTRY[function_id].parameters_schema.get("properties", {})) if function_id in REGISTRY else set()


TIMELINE_COUNTS = {"Failures": "failures_on_timeline", "Relapses": "relapses", "Runs": "runs", "Flapping": "flapping_periods",
                   "Outage chains": "outage_chains"}


def _component_summary(session, component, timeline):
    """F3: the Component page's cards (component_profile, P9-K1 to P9-K4) next to the timeline, so an explanation of P9-C1 uses
    the same numbers as the cards, with the outage chains and the last outage piece that explain the unavailable days."""
    profile = run(session, "component_profile", {"component": component}, timeline.filters)
    cards = [{"id": m.id, "label": m.label, "value": _round(m.value), "unit": m.unit} for m in profile.result.headline]
    rows = timeline.result.data or []
    counts = {name: sum(1 for r in rows if r.get("lane") == lane) for lane, name in TIMELINE_COUNTS.items()}
    day = lambda value: str(value)[:10] if value else None  # noqa: E731
    chains = [{"start": day(r.get("start_local")), "end": day(r.get("end_local")), "label": r.get("label")}
              for r in rows if r.get("lane") == "Outage chains"]
    pieces = sorted((r for r in rows if r.get("lane") == "Outage segments"), key=lambda r: str(r.get("start_local")))
    last = pieces[-1] if pieces else None
    return {"result_id": profile.result_id, "component": profile.result.chart_hint.get("component_name", component),
            "cards": cards, **counts, "outage_chain_periods": chains[:6],
            "last_outage_piece": {"start": day(last.get("start_local")), "end": day(last.get("end_local")), "label": last.get("label")} if last else None,
            "note": ("Unavailable days (P9-K2) is the time inside the selected period covered by outage chains: repeats close together "
                     "and flapping count as one unavailable stretch. The last outage piece alone can be much shorter, so use the card's "
                     "number for the time the component was unavailable and the chain start for since when.")}


def get_definition(session, term):
    found = catalog.define(term)
    return {"term": term, "definitions": found} if found else {"term": term, "definitions": [], "note": "No definition found."}


def get_followup_candidates(session, result_ids):
    items = followup_candidates(session, result_ids)
    session.candidates.update({c["id"]: c for c in items})
    return {"candidates": [{"id": c["id"], "question": c["question"], "type": c["type"], "function_id": c["function_id"]} for c in items]}


EXECUTORS = {"search_catalog": search_catalog, "find_component": find_component, "run_analysis": run_analysis_tool,
             "explain_element": explain_element, "get_definition": get_definition, "get_followup_candidates": get_followup_candidates}


def execute(session, name, tool_input):
    """Run one tool; returns (output dict, is_error)."""
    if name not in EXECUTORS:
        return {"error": f"Unknown tool {name!r}."}, True
    try:
        return EXECUTORS[name](session, **(tool_input or {})), False
    except ToolError as exc:
        return {"error": str(exc)}, True
    except TypeError as exc:
        return {"error": f"Invalid input for {name}: {exc}"}, True
    except Exception as exc:  # noqa: BLE001 - never crash the turn; the model may correct the call once
        return {"error": f"{name} failed: {type(exc).__name__}: {str(exc)[:200]}"}, True
