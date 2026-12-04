"""P10 Ask: chat with the BETTL tunnel assistant.

The page only lays out what the agent returns: answer text, charts and KPI cards of the shown results (built from result
ids with the production chart profile), the chart explanation, a source line, link buttons, follow-up chips, a collapsed
"How I got this" trace, a "Please verify" note and the assumption. Numbers come from registered analysis functions.
The fixed UI labels stay English; the answer is in the language of the question.
"""
from __future__ import annotations

import html
import io
import os

import pandas as pd
import streamlit as st

from bettl_analytics.catalog.elements import ELEMENT_INDEX, PAGES
from prod_app.components.layout import CHART_CONFIG, LOCATION_SHORT, NAV, Page, heading_row

WELCOME = "Ask a question about the Best tunnel data in English or Dutch. Answers come from the dashboard's analyses."
LINK_ICONS = {"dashboard": ":material/dashboard:", "closest": ":material/tune:", "component": ":material/memory:"}


# ---------------------------------------------------------------- agent per session
def _agent():
    agent = st.session_state.get("_ask_agent")
    if agent is None:
        from bettl_agent.agent import Agent
        from bettl_agent.client import AgentClient, FakeClient
        from bettl_agent.config import load_settings
        from bettl_agent.tools import Session
        from bettl_analytics import db
        settings = load_settings()
        fake = os.environ.get("BETTL_AGENT_FAKE")
        client = FakeClient(fake, settings) if fake else AgentClient(settings)
        session = Session()
        try:
            session.cursor = db.session_cursor()
        except Exception:  # noqa: BLE001 - fall back to the shared read-only connection
            session.cursor = None
        agent = Agent(client=client, settings=settings, session=session)
        st.session_state["_ask_agent"] = agent
        st.session_state["_ask_turns"] = []
    return agent


def _context_target(context):
    """(page_id, element entry or None) for a context parameter that names an element (P2-C1) or a page (P2)."""
    if not context:
        return None, None
    if context in ELEMENT_INDEX:
        return context.split("-")[0], ELEMENT_INDEX[context]
    if context in PAGES:
        return context, None
    return None, None


def _ask(question):
    st.session_state["_ask_pending"] = question


# ---------------------------------------------------------------- rendering of one answer
def _csv(result):
    buffer = io.StringIO()
    pd.DataFrame(result.data).to_csv(buffer, index=False)
    return buffer.getvalue()


def _source_line(agent, item):
    from bettl_agent import catalog
    entry = catalog.function_entry(item["function_id"]) or {}
    elements = [e for e in catalog.entries().values() if e.get("element_id") and e["function_id"] == item["function_id"]]
    where = f"dashboard page {elements[0]['production_page']}" if elements else "assistant analysis (not on the dashboard)"
    concept = entry.get("concept") or item["function_id"].replace("_", " ")
    return f"Source: {concept[:1].upper() + concept[1:]} analysis ({item['function_id']}), {where}."


def _render_answer(agent, turn, index, debug):
    from bettl_agent.visuals import figure_for, kpi_cards
    answer = turn["answer"]
    record = {"question": turn["question"], "text": answer.text, "error": answer.error, "verify": answer.verify,
              "shown": [s["result_id"] for s in answer.shown], "links": [], "follow_ups": [f["question"] for f in answer.follow_ups],
              "charts": [], "kpis": [], "explanation": bool(answer.explanation), "assumptions": answer.assumptions,
              "language": answer.language, "trace": [t["tool"] for t in answer.trace], "steps": answer.steps,
              "kind": getattr(answer, "kind", "answer"), "trims": getattr(answer, "trims", [])}
    with st.chat_message("assistant", avatar=":material/train:"):
        if answer.error:
            st.warning(answer.error)
            if answer.retry:
                st.button("Retry", key=f"retry-{index}", icon=":material/refresh:", on_click=_ask, args=(turn["question"],))
            debug.append(record)
            return
        with st.container(key=f"ask-answer-{index}"):
            st.markdown(answer.text)
        if answer.verify:
            st.warning("Please verify these numbers in the dashboard.", icon=":material/fact_check:")
        if answer.assumptions:
            st.caption(f"Assumption: {answer.assumptions}")
        results = agent.session.results
        for item in answer.shown:
            stored = results.get(item["result_id"])
            if stored is None:
                continue
            cards = kpi_cards(stored.result)
            figure = None
            try:
                figure = figure_for(item["function_id"], stored.result)
            except Exception:  # noqa: BLE001 - a chart that cannot be drawn leaves the KPI cards and links
                figure = None
            key = f"ask-{index}-{item['result_id']}"
            if cards and figure is None:
                with st.container(key=f"{key}-kpis"):
                    # Labels wrap instead of being cut off (V-01): the full label is shown, the cards share the row.
                    for column, card in zip(st.columns(len(cards)), cards):
                        with column:
                            st.markdown(f'<div class="ask-kpi-label">{html.escape(card["label"])}</div>'
                                        f'<div class="ask-kpi-value">{html.escape(card["text"])}</div>', unsafe_allow_html=True)
                record["kpis"] += [c["label"] for c in cards]
            if figure is not None:
                title = heading_row(figure)
                # U3 and V-04: no reserved band below the chart; Plotly's automatic margins keep axis labels and titles clear.
                figure.update_xaxes(automargin=True)
                figure.update_layout(margin={"b": 40, "autoexpand": True})
                with st.container(key=f"{key}-chart"):
                    st.markdown(f'<div class="prod-chart-title">{html.escape(title)}</div>', unsafe_allow_html=True)
                    st.plotly_chart(figure, width="stretch", key=f"{key}-plot", config=CHART_CONFIG, theme=None)
                record["charts"].append({"result_id": item["result_id"], "function_id": item["function_id"], "title": title,
                                         "row_count": len(stored.result.data)})
            st.caption(_source_line(agent, item))
        parts = getattr(answer, "explanation_parts", None) or {}
        if parts:
            # B2: five short labelled lines.
            from bettl_agent.text import LABELS, PARTS
            lines = "".join(f'<div class="ask-part"><span class="ask-part-label">{LABELS[k]}:</span> {html.escape(parts[k])}</div>'
                            for k in PARTS if parts.get(k))
            with st.container(key=f"ask-explanation-{index}"):
                st.markdown(f'<div class="ask-parts">{lines}</div>', unsafe_allow_html=True)
            record["explanation_parts"] = {k: parts.get(k, "") for k in PARTS}
        elif answer.explanation:
            with st.container(key=f"ask-explanation-{index}"):
                st.markdown(answer.explanation)
        if answer.links:
            with st.container(key=f"ask-links-{index}", horizontal=True, gap="small"):
                for n, link in enumerate(answer.links):
                    record["links"].append({k: link.get(k) for k in ("type", "label", "url", "element_id", "object_key")})
                    if link["type"] == "csv":
                        stored = results.get(link["result_id"])
                        if stored is not None:
                            st.download_button("Download data (CSV)", data=_csv(stored.result), file_name=f"bettl_{stored.function_id}.csv",
                                               mime="text/csv", key=f"ask-csv-{index}-{n}", icon=":material/download:")
                        continue
                    path, _, query = link["url"].lstrip("/").partition("?")
                    page_id = next((pid for pid, p in PAGES.items() if p["url"] == path), None)
                    params = dict(pair.split("=", 1) for pair in query.split("&") if "=" in pair)
                    from urllib.parse import unquote
                    params = {k: unquote(v) for k, v in params.items()}
                    if st.query_params.get("debug") == "1":
                        params["debug"] = "1"
                    label = link["label"] if link["type"] != "component" else f"Open component: {link.get('name', '')}"
                    if page_id in NAV:
                        st.page_link(NAV[page_id], label=label, icon=LINK_ICONS.get(link["type"]), query_params=params)
        if answer.follow_ups:
            with st.container(key=f"ask-followups-{index}", horizontal=True, gap="small"):
                for n, follow in enumerate(answer.follow_ups):
                    st.button(follow["question"], key=f"ask-follow-{index}-{n}", on_click=_ask, args=(follow["question"],),
                              type="secondary", icon=":material/subdirectory_arrow_right:")
        with st.expander("How I got this", expanded=False):
            lines = []
            for step in answer.trace:
                if step["tool"] in ("run_analysis", "explain_element", "search_catalog", "find_component", "get_definition"):
                    lines.append(f"- **{step['tool']}** {html.escape(str(step['input']))}: {html.escape(step['summary'])}")
            for item in answer.shown:
                stored = results.get(item["result_id"])
                if stored is not None:
                    f = stored.filters
                    lines.append(f"- Shown {item['result_id']}: `{item['function_id']}` with {item['params'] or 'standard parameters'}, "
                                 f"{f.date_from} to {f.date_to}, {LOCATION_SHORT.get(f.location, f.location)}")
            check = answer.grounding or {}
            lines.append(f"- Number check: {check.get('checked', 0)} numbers checked, "
                         f"{'all found in the analysis results' if check.get('ok') else 'some not found'}"
                         f"{', corrected once' if check.get('retried') else ''}.")
            st.markdown("\n".join(lines))
    debug.append(record)


# ---------------------------------------------------------------- page
def render():
    p = Page("P10")
    agent = _agent()
    turns = st.session_state.setdefault("_ask_turns", [])
    context = st.query_params.get("context")
    page_id, entry = _context_target(context)

    # Context for the agent: page of origin, filters, focus element and the page's control values (F2: the component the
    # Component page shows travels as focus parameters and as the context component, so no assumption is needed).
    from bettl_agent import catalog as agent_catalog
    from bettl_agent.links import PAGE_CONTROLS
    focus_params = {name: st.query_params[url] for name, url in PAGE_CONTROLS.get(page_id, {}).items() if url in st.query_params}
    ctx = agent.session.context
    ctx.filters = p.filters
    ctx.page = page_id
    ctx.focus = {"id": entry["element_id"], "name": entry["concept"], **({"params": focus_params} if focus_params else {})} if entry else None
    component_name = None
    if focus_params.get("component"):
        key = focus_params["component"]
        component_name = agent_catalog.components().get(key, {}).get("name", key)
        ctx.component = {"object_key": key, "name": component_name}

    if st.button("New conversation", key="ask-new", icon=":material/add_comment:"):
        agent.new_conversation()
        turns.clear()
        st.session_state.pop("_ask_pending", None)

    if page_id:
        period = f"{p.filters.date_from.day} {p.filters.date_from:%b} to {p.filters.date_to.day} {p.filters.date_to:%b}"
        about = f"{entry['concept']}, {entry['production_page']}" if entry else f"{PAGES[page_id]['name']} page"
        if component_name:
            about += f", {component_name}"
        with st.container(key="ask-context", horizontal=True, gap="small"):
            st.markdown(f'<span class="prod-chip">About: {html.escape(about)}, {html.escape(period)}</span>', unsafe_allow_html=True)
            if st.button("", key="ask-context-remove", icon=":material/close:", help="Remove the context"):
                for name in ("context", "q", *PAGE_CONTROLS.get(page_id, {}).values()):
                    if name in st.query_params:
                        del st.query_params[name]
                ctx.page, ctx.focus = None, None
                st.rerun()

    # Arriving through an Ask link with context: the prefilled question runs once.
    prefilled = st.query_params.get("q")
    auto_key = f"{context}|{prefilled}|{p.filters.model_dump_json()}|{sorted(focus_params.items())}"
    if entry and prefilled and st.session_state.get("_ask_auto") != auto_key:
        st.session_state["_ask_auto"] = auto_key
        st.session_state["_ask_pending"] = prefilled

    if not turns and not st.session_state.get("_ask_pending"):
        st.markdown(WELCOME)
        with st.container(key="ask-starters", horizontal=True, gap="small"):
            starters = [q for q, _ in PAGES["P10"]["starters"]]
            if page_id and page_id != "P10":
                starters += [q for q, _ in PAGES[page_id]["starters"]]
            for n, question in enumerate(starters):
                st.button(question, key=f"ask-starter-{n}", on_click=_ask, args=(question,), icon=":material/chat_bubble:")

    debug_turns = []
    for index, turn in enumerate(turns):
        with st.chat_message("user", avatar=":material/person:"):
            st.markdown(turn["question"])
        _render_answer(agent, turn, index, debug_turns)

    typed = st.chat_input("Ask a question about the tunnel data", key="ask-input")
    pending = typed or st.session_state.pop("_ask_pending", None)
    if pending:
        with st.chat_message("user", avatar=":material/person:"):
            st.markdown(pending)
        with st.status("Working on it", expanded=True) as status:
            answer = agent.ask(pending, on_step=lambda text: status.write(text))
            status.update(label="Done", state="complete", expanded=False)
        turns.append({"question": pending, "answer": answer})
        st.rerun()

    p.debug["params"]["context"] = context
    p.debug["params"]["question"] = prefilled
    p.debug["ask"] = {"turns": debug_turns, "context": {"page": ctx.page, "focus": ctx.focus,
                                                        "component": ctx.component, "recent": ctx.recent},
                      "count": len(turns), "starters": not turns}
    p.finish()
