"""AG-U: offline unit tests for the chat agent (no API calls): tools, synonyms, components, chart descriptions, grounding,
links, limits, context, logging and the fake-model turn loop.
"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import plotly.graph_objects as go  # noqa: E402
import pytest  # noqa: E402

from bettl_agent import catalog, grounding, links  # noqa: E402
from bettl_agent.agent import Agent, language  # noqa: E402
from bettl_agent.chart_description import colour_name, describe  # noqa: E402
from bettl_agent.client import FakeClient  # noqa: E402
from bettl_agent.config import Settings  # noqa: E402
from bettl_agent.context import Context  # noqa: E402
from bettl_agent.limits import LimitReached, Limits  # noqa: E402
from bettl_agent.logging_ import log_turn, scrub  # noqa: E402
from bettl_agent.tools import TOOL_NAMES, Session, execute, tool_definitions  # noqa: E402
from bettl_analytics import Filters, run_analysis  # noqa: E402

PLANS = ROOT / "tests" / "agent" / "fake_plans.json"


@pytest.fixture()
def session():
    return Session()


# ---------------------------------------------------------------------------------------------------------------- tools
def test_ag_u_tools_defined():
    names = [t["name"] for t in tool_definitions()]
    assert names == ["search_catalog", "find_component", "run_analysis", "explain_element", "get_definition", "get_followup_candidates", "final_answer"]
    assert tool_definitions()[-1]["cache_control"] == {"type": "ephemeral"}
    assert len(TOOL_NAMES) == 7


def test_ag_u_search_catalog(session):
    out, error = execute(session, "search_catalog", {"query": "Which detector misses most trains?"})
    assert not error and 1 <= len(out["entries"]) <= 8
    assert any(e["function_id"] in ("detector_catalogue", "track_summary", "detection_kpis") for e in out["entries"][:4])
    for e in out["entries"]:
        assert {"id", "explain_what", "surface", "production_page", "concept", "example_questions", "default_params"} <= set(e)


def test_ag_u_search_catalog_dutch(session):
    out, _ = execute(session, "search_catalog", {"query": "Wanneer hebben de bluswaterpompen voor het laatst gedraaid?"})
    ids = [e["function_id"] for e in out["entries"]]
    assert any(f in ids for f in ("exercise_status", "exercise_history", "standby_kpis")), ids


def test_ag_u_find_component(session):
    out, error = execute(session, "find_component", {"name": "the 14th fan in the west tube"})
    assert not error and out["matches"][0]["object_key"] == "*T.10=JLA100JL14"
    assert out["matches"][0]["display_name"] == "Tube 1 fan 14"
    out, _ = execute(session, "find_component", {"name": "tube 2 track CB train detector 2"})
    assert out["matches"][0]["object_key"] == "*T.21=CSA210-CS002"
    out, _ = execute(session, "find_component", {"name": "fire main fire pump 1"})
    assert out["matches"][0]["object_key"] == "*T.95=SGA000JP01"
    out, _ = execute(session, "find_component", {"name": "north pump 3"})
    assert out["matches"][0]["object_key"] == "*T.81=JPA600-JP003"


def test_ag_u_run_analysis_compact(session):
    out, error = execute(session, "run_analysis", {"function_id": "warnings_kpis"})
    assert not error and out["result_id"] == "R1" and out["n"] == 18
    assert out["headline"][0] == {"label": "Warnings", "value": 18, "unit": "warnings"}
    assert out["dashboard"].startswith("exact") and len(out["rows"]) <= 20
    assert {"period", "location", "settings"} <= set(out["scope"])
    again, _ = execute(session, "run_analysis", {"function_id": "warnings_kpis"})
    assert again["result_id"] == "R1"  # cached per session
    tube2, _ = execute(session, "run_analysis", {"function_id": "warnings_kpis", "location": "T.20"})
    assert tube2["result_id"] == "R2" and tube2["scope"]["location"] == "tube 2"


def test_ag_u_run_analysis_errors(session):
    out, error = execute(session, "run_analysis", {"function_id": "no_such_function"})
    assert error and "Unknown function_id" in out["error"]
    out, error = execute(session, "run_analysis", {"function_id": "driver_summary", "params": {"pareto": "weekly"}})
    assert error and "pareto" in out["error"]
    out, error = execute(session, "run_analysis", {"function_id": "driver_summary", "params": {"colour": "red"}})
    assert error and "Unknown parameter" in out["error"]
    out, error = execute(session, "run_analysis", {"function_id": "warnings_kpis", "date_from": "8 June"})
    assert error and "YYYY-MM-DD" in out["error"]


def test_ag_u_run_analysis_privacy(session):
    out, _ = execute(session, "run_analysis", {"function_id": "component_message_sequence"})
    for row in out.get("rows", []):
        assert not any(k for k in row if "message" in k.lower() or "operator" in k.lower())


def test_ag_u_explain_element(session):
    out, error = execute(session, "explain_element", {"id": "P2-C1"})
    assert not error
    assert out["explain_what"] and out["explain_how_to_read"] and "chart_description" in out
    assert "36" in out["chart_description"] or "limit" in out["chart_description"].lower()
    assert out["result_id"] in session.results


def test_ag_u_get_definition(session):
    out, _ = execute(session, "get_definition", {"term": "herstelwaarschuwing"})
    assert any("36 hours" in d["definition"] for d in out["definitions"])
    out, _ = execute(session, "get_definition", {"term": "headroom"})
    assert out["definitions"]


def test_ag_u_followups(session):
    execute(session, "run_analysis", {"function_id": "warnings_kpis"})
    out, error = execute(session, "get_followup_candidates", {"result_ids": ["R1"]})
    assert not error and 4 <= len(out["candidates"]) <= 6
    assert {c["type"] for c in out["candidates"]} >= {"deeper", "compare"}
    assert all(c["function_id"] for c in out["candidates"])


# ---------------------------------------------------------------------------------------------------------------- synonyms
@pytest.mark.parametrize("term,expected", [("PA", "public address"), ("omroepinstallatie", "public address"), ("IW", "repair warning"),
                                           ("OAW", "closure warning"), ("storing", "failure"), ("niet beschikbaar", "outage"),
                                           ("ventilator", "fan"), ("pompkelder", "pump cellar"), ("bluswaterpomp", "fire pump"),
                                           ("treindetector", "train detector"), ("stilstanddetectie", "standstill detection"),
                                           ("verlichting", "lighting"), ("UPS", "battery-backed power"), ("brandmeldcentrale", "fire alarm panel"),
                                           ("rookluik", "smoke hatch"), ("spanningsuitval", "power loss"), ("onderhoud", "maintenance"),
                                           ("JLA", "ventilation")])
def test_ag_u_synonyms(term, expected):
    text, hits = catalog.expand(term)
    assert expected in text.lower(), (term, text)


# ---------------------------------------------------------------------------------------------------------------- chart description
def test_ag_u_chart_description():
    fig = go.Figure([go.Bar(name="Public address and alarm", x=[1, 2], y=[3, 4], marker_color="#D55E00"),
                     go.Bar(name="Fire main", x=[1, 2], y=[1, 2], marker_color="#0072B2")])
    fig.update_layout(title={"text": "PA drives warning hours<br><sup>scope</sup>"}, xaxis_title="Date", yaxis_title="Hours (h)")
    fig.add_shape(type="line", x0=0, x1=3, y0=36, y1=36, line={"dash": "dash", "color": "#999999"}, label={"text": "36-hour limit"})
    fig.add_annotation(text="Longest: 480.7 h", x=1, y=3)
    text = describe(fig)
    assert "bar" in text and "PA drives warning hours" in text and "Hours (h)" in text
    assert "Public address and alarm (orange-red)" in text and "Fire main (blue)" in text
    assert "dash grey line at y = 36 labelled 36-hour limit" in text and "Longest: 480.7 h" in text and "4 bars" in text
    assert colour_name("rgb(0, 114, 178)") == "blue"


def test_ag_u_chart_description_real():
    from bettl_agent.visuals import figure_for
    text = describe(figure_for("driver_summary", run_analysis("driver_summary", Filters(), pareto="hours")))
    assert "Title:" in text and "axis" in text


# ---------------------------------------------------------------------------------------------------------------- grounding
OUTPUTS = [{"headline": [{"label": "Warnings", "value": 18}, {"label": "Warning hours", "value": 605.011}, {"label": "Share", "value": 96.0605},
                         {"label": "Time to recovery", "value": 64260.0, "unit": "seconds"}, {"label": "Rate", "value": 0.97222}],
            "rows": [{"end": "2026-07-16T13:52:00+02:00", "day": "2026-07-15"}]}]


@pytest.mark.parametrize("text", ["There were 18 warnings lasting 605.0 hours.", "Public address caused 96.1% of warning hours.",
                                  "Recovery took 17.9 hours.", "Recovery took about 0.7 days.", "The rate was 97.2%.",
                                  "On 15 July 2026 the event started; recovery ended at 13:52.", "On 2026-07-15 there was an event.", "Recovery ended on 16 July.", "It ended on 2026-07-16.",
                                  "Recovery took 1,071 minutes.", "Er waren 18 waarschuwingen, samen 605 uur."])
def test_ag_u_grounding_true(text):
    check = grounding.check(text, OUTPUTS)
    assert check.ok, check.mismatches


@pytest.mark.parametrize("text", ["There were 19 warnings.", "Public address caused 97.1% of warning hours.", "Recovery took 20.0 hours.",
                                  "On 3 August the event started.", "Recovery ended at 15:10."])
def test_ag_u_grounding_false(text):
    assert not grounding.check(text, OUTPUTS).ok


def test_ag_u_grounding_list_markers():
    assert grounding.check("1. What you see: 18 warnings.\n2. How to read it.\n3) What stands out: 605.0 hours.", OUTPUTS).ok


def test_ag_u_grounding_context_and_prompt():
    assert grounding.check("From 8 June to 27 October, tube 2.", [], context_text="Filters: 2026-06-08 to 2026-10-27, tube 2").ok
    assert grounding.check("Repairs are due within 36 hours.", [], prompt_text="must be repaired within 36 hours").ok


def test_ag_u_grounding_scrub():
    text, changes = grounding.scrub("The fan \u2014 tube 1 \u2014 failed. See https://example.org/x and /Warnings?focus=P2-C1 now.")
    assert "\u2014" not in text and "http" not in text and "/Warnings?" not in text
    assert set(changes) == {"em dash", "link-like text"}


# ---------------------------------------------------------------------------------------------------------------- links
def test_ag_u_links_exact():
    kind, element = links.match("driver_summary", {"pareto": "hours"}, Filters(location="T.20"))
    assert kind == "exact" and element["element_id"] == "P2-C2"
    url = links.dashboard_url(element, {"pareto": "hours"}, Filters(location="T.20"))
    assert url == "/Warnings?from=2026-06-08&to=2026-10-27&loc=T.20&focus=P2-C2"


def test_ag_u_links_controls():
    kind, element = links.match("rule_group_detail", {"rule_group": "RG-2"}, Filters())
    assert kind == "exact"
    assert "group=RG-2" in links.dashboard_url(element, {"rule_group": "RG-2"}, Filters())
    kind, element = links.match("component_timeline", {"component": "*T.21=CSA210-CS002"}, Filters())
    assert kind == "exact" and "comp=%2AT.21%3DCSA210-CS002" in links.dashboard_url(element, {"component": "*T.21=CSA210-CS002"}, Filters())


def test_ag_u_links_closest_csv_component():
    kind, element = links.match("driver_summary", {"pareto": "count"}, Filters())
    assert kind == "closest" and element["element_id"] == "P2-C2"
    kind, _ = links.match("warnings_kpis", {}, Filters(location="T.81"))
    assert kind == "closest"
    assert links.match("pattern_classes", {}, Filters()) == (None, None)
    out = links.links_for([{"result_id": "R1", "function_id": "pattern_classes", "params": {}}], {"R1": Filters()}, ["*T.10=JLA100JL14"])
    assert [l["type"] for l in out] == ["csv", "component"] and out[1]["label"] == "Open component"
    assert out[1]["url"].startswith("/Component?") and "comp=%2AT.10%3DJLA100JL14" in out[1]["url"]
    # F4 (round 12): an agent-only result with a close dashboard element gets the CSV and a Closest dashboard view link.
    out = links.links_for([{"result_id": "R2", "function_id": "exercise_status", "params": {}}], {"R2": Filters()})
    assert [l["type"] for l in out] == ["csv", "closest"] and out[1]["label"].startswith("Closest dashboard view")
    assert out[1]["url"].startswith("/Standby_assets?") and out[1]["url"].endswith("focus=P4-C1") and out[1]["element_id"] == "P4-C1"


# ---------------------------------------------------------------------------------------------------------------- round 12 pitch fixes
FAN14, DET2 = "*T.10=JLA100JL14", "*T.21=CSA210-CS002"


def test_ag_u_f2_explain_follows_page_component():
    """F2: from the Component page, P9-C1 is explained for the component the page showed, not the catalogue's example."""
    session = Session()
    session.context.focus = {"id": "P9-C1", "name": "Component timeline", "params": {"component": DET2}}
    session.context.component = {"object_key": DET2, "name": "Tube 2 track CB train detector 2"}
    out, error = execute(session, "explain_element", {"id": "P9-C1"})
    assert not error and out["title"].startswith("Tube 2 track CB train detector 2")
    assert "with params component=" + DET2 in session.context.block()
    # A KPI of the page without focus params takes the context component.
    other = Session()
    other.context.component = {"object_key": DET2, "name": "Tube 2 track CB train detector 2"}
    out, error = execute(other, "explain_element", {"id": "P9-K2"})
    assert not error and out["scope"] and any(r.params.get("component") == DET2 for r in other.results.values())


def test_ag_u_p9_c2_follows_component_kind():
    """Live smoke test (round 12): P9-C2 is the detection rate for a train detector and the measured values for other
    components, as on the Component page. Explaining it for the page's component must run the matching function, not decline."""
    energy = "*T.92=EKB001-CU01"   # bicycle shed energy monitor unit 1, signal 438
    session = Session()
    session.context.focus = {"id": "P9-C2", "name": "Detection rate or signal values", "params": {"component": energy}}
    session.context.component = {"object_key": energy, "name": "Bicycle shed energy monitor, unit 1 (690 volt distribution)"}
    out, error = execute(session, "explain_element", {"id": "P9-C2"})
    assert not error, error
    stored = next(iter(session.results.values()))
    assert stored.function_id == "signal_detail" and stored.params == {"signal": 438}
    detector = Session()
    detector.context.focus = {"id": "P9-C2", "name": "Detection rate or signal values", "params": {"component": DET2}}
    out, error = execute(detector, "explain_element", {"id": "P9-C2"})
    assert not error, error
    stored = next(iter(detector.results.values()))
    assert stored.function_id == "detector_daily_rate" and stored.params == {"detector": DET2.split("=", 1)[1]}


def test_ag_u_explain_carries_result_caveats(monkeypatch):
    """Live smoke test (round 12): in the deployed app (BETTL_SERVING=1) signal_detail for a signal outside the kept minute
    windows carries the R1 reduction caveat; explaining P9-C2 must pass it on in the caveat field, not only the catalogue's."""
    from bettl_analytics import registry
    monkeypatch.setenv("BETTL_SERVING", "1")
    # The in-process result cache may hold this call from an earlier test without the serving caveat (the deployed app sets
    # BETTL_SERVING before any call, so it never mixes the two).
    monkeypatch.setattr(registry, "_RESULT_CACHE", {})
    energy = "*T.92=EKB001-CU01"
    session = Session()
    session.context.focus = {"id": "P9-C2", "name": "Detection rate or signal values", "params": {"component": energy}}
    out, error = execute(session, "explain_element", {"id": "P9-C2"})
    assert not error, error
    assert "online version" in (out["caveat"] or "")


def test_ag_u_f3_component_summary_matches_cards():
    """F3: the P9-C1 explanation carries the Component page's cards; tube 1 fan 14 is 142 days unavailable (P9-K2), in an
    outage chain from 8 June whose last piece started on 3 September."""
    session = Session()
    out, error = execute(session, "explain_element", {"id": "P9-C1", "params": {"component": FAN14}})
    assert not error
    summary = out["component_summary"]
    cards = {c["id"]: c for c in summary["cards"]}
    k2 = run_analysis("component_profile", Filters(), component=FAN14).metric("P9-K2")
    assert round(cards["P9-K2"]["value"]) == round(k2) == 142
    assert summary["outage_chain_periods"][0]["start"] == "2026-06-08"
    assert summary["last_outage_piece"]["start"] == "2026-09-03"
    assert {"failures_on_timeline", "relapses", "runs", "flapping_periods", "outage_chains"} <= set(summary)


# ---------------------------------------------------------------------------------------------------------------- limits
def test_ag_u_limits(tmp_path):
    clock = [1000.0]
    limits = Limits(Settings(max_session_questions=3, max_per_minute=2, daily_budget=4), budget_file=tmp_path / "b.json",
                    clock=lambda: clock[0], today=lambda: date(2026, 12, 1))
    limits.check_and_count()
    limits.check_and_count()
    with pytest.raises(LimitReached) as minute:
        limits.check_and_count()
    assert minute.value.kind == "minute"
    clock[0] += 61
    limits.check_and_count()
    with pytest.raises(LimitReached) as session_limit:
        limits.check_and_count()
    assert session_limit.value.kind == "session"
    other = Limits(Settings(daily_budget=4), budget_file=tmp_path / "b.json", today=lambda: date(2026, 12, 1))
    other.check_and_count()
    with pytest.raises(LimitReached) as daily:
        other.check_and_count()
    assert daily.value.kind == "daily" and daily.value.message == "Today's assistant budget is used up; the dashboard still works."


# ---------------------------------------------------------------------------------------------------------------- context
def test_ag_u_context():
    ctx = Context(page="P2", filters=Filters(location="T.20"), focus={"id": "P2-C1", "name": "Warning durations"})
    for i in range(8):
        ctx.add_turn(f"question {i}", f"Answer {i}. More text.")
        ctx.remember_analysis("warnings_kpis", {"i": i}, f"R{i}")
    assert len(ctx.turns) == 6 and "question 0" in ctx.summary and "question 1" in ctx.summary
    assert [r["result_id"] for r in ctx.recent] == ["R5", "R6", "R7"]
    block = ctx.block({"P2": "Warnings"})
    assert block.startswith("# Current context") and "Page: Warnings" in block and "tube 2" in block and "P2-C1" in block
    assert len(ctx.history()) == 12
    ctx.reset()
    assert not ctx.turns and not ctx.recent and not ctx.summary and ctx.focus is None


# ---------------------------------------------------------------------------------------------------------------- logging
def test_ag_u_logging(tmp_path):
    # Fake keys are assembled at run time, so the source holds no string in the Anthropic key format (round 12 history scan).
    prefix = "sk" + "-" + "ant" + "-"
    path = log_turn({"question": "q", "note": prefix + "FAKE-NOT-A-KEY"}, tmp_path)
    line = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert "NOT-A-KEY" not in path.read_text(encoding="utf-8") and line["question"] == "q" and "timestamp" in line
    assert scrub("key " + prefix + "fake") == "key [masked]"


# ---------------------------------------------------------------------------------------------------------------- fake-model turns
def _agent(tmp_path):
    return Agent(client=FakeClient(PLANS, Settings()), settings=Settings(), limits=Limits(Settings(), budget_file=tmp_path / "b.json"),
                 log_dir=tmp_path)


def test_ag_u_turn_answer(tmp_path):
    agent = _agent(tmp_path)
    answer = agent.ask("How many warnings were there?")
    assert answer.error is None and answer.text.startswith("There were 18 warnings")
    assert answer.grounding["ok"] and not answer.verify
    assert [s["function_id"] for s in answer.shown] == ["warnings_kpis"]
    assert answer.links[0]["type"] == "dashboard" and len(answer.follow_ups) == 2 and all(f["from_candidates"] for f in answer.follow_ups)
    assert (tmp_path / next(p.name for p in tmp_path.glob("turns_*.jsonl"))).exists()


def test_ag_u_turn_verify(tmp_path):
    answer = _agent(tmp_path).ask("Verify test")
    assert answer.verify and answer.grounding["retried"] and not answer.grounding["ok"]


def test_ag_u_turn_component(tmp_path):
    answer = _agent(tmp_path).ask("Tell me about tube 1 fan 14")
    types = [l["type"] for l in answer.links]
    assert "dashboard" in types and "component" in types
    assert answer.components == ["*T.10=JLA100JL14"]


def test_ag_u_turn_variant_and_agent_only(tmp_path):
    agent = _agent(tmp_path)
    assert [l["type"] for l in agent.ask("Which system caused most warnings by count?").links] == ["closest"]
    # repeat_offenders is agent-only; round 12 (F4) adds the closest dashboard view (Priority ranking) next to the CSV.
    assert [l["type"] for l in agent.ask("Which components fail far more than similar ones?").links] == ["csv", "closest"]


def test_ag_u_language():
    assert language("Hoeveel waarschuwingen waren er?") == "nl"
    assert language("Welke ventilator was het langst niet beschikbaar?") == "nl"
    assert language("How many warnings were there?") == "en"
