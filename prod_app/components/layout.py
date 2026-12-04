"""Production page frame: header chrome, KPI row, chart and table elements with stable ids, info and Ask icons,
focus links and the debug JSON. Numbers always come from registered analysis functions; this module only lays them out.
"""
from __future__ import annotations

import contextvars
import html
import json

import streamlit as st
import streamlit.components.v1 as components

from bettl_analytics import Filters
from bettl_analytics.catalog.elements import ELEMENT_INDEX, PAGES
from bettl_analytics.charts.common import fit_title
from bettl_analytics.charts.helpers import data_fingerprint
from bettl_analytics.labels import LOCATION_LABELS
from eda_app.components.state import url_control

CHART_CONFIG = {"displaylogo": False, "displayModeBar": False}
LOCATION_SHORT = {"all": "all locations", "T.00": "platform", "T.10": "tube 1", "T.20": "tube 2"}
# Pages are set by app.py (st.Page objects) so that elements can link to them.
NAV = {}
# Set while rendering inside a grid column, so chart titles are wrapped for the narrower width.
_HALF = contextvars.ContextVar("prod_half", default=False)
HALF_TITLE_LIMIT = 46
STYLE = """
<style>
.prod-chip {display:inline-block; padding:2px 10px; border-radius:12px; background:#E3EBF3; color:#15283D; font-size:0.85rem;}
.prod-sub {color:#3B4A5C; font-size:1.05rem; margin-top:-0.6rem;}
[class*="st-key-el-"] [data-testid="stMetricLabel"] p {font-size:0.92rem;}
/* Chart heading row (U1, U2): the title column wraps; a narrow icon column on the right holds two identical icon-only buttons,
   top-aligned with the first line of the title. The heading sits directly above the chart. */
.prod-chart-title {font-size:1.06rem; font-weight:600; color:#15283D; line-height:1.5rem; margin:0;}
[class*="st-key-head-"] {align-items:flex-start; flex-wrap:nowrap !important;}
[class*="st-key-head-"] > div:first-child {flex:1 1 auto; min-width:0;}
/* Streamlit gives markdown a -1rem bottom margin; inside the heading row it would let a wrapped title overflow onto the chart. */
[class*="st-key-head-"] [data-testid="stMarkdownContainer"], [class*="st-key-head-"] [data-testid="stMarkdown"] {margin-bottom:0 !important;}
[class*="st-key-tools-"] {gap:0.1rem; flex:0 0 auto; flex-wrap:nowrap !important;}
[class*="st-key-tools-"] button {color:#6B7A8C !important; background:transparent !important; border:none !important; box-shadow:none !important;
  padding:0 !important; min-height:1.5rem !important; height:1.5rem; width:1.6rem; line-height:1.5rem;}
[class*="st-key-tools-"] button:hover {color:#15283D !important; background:#E3EBF3 !important;}
[class*="st-key-tools-"] [data-testid="stIconMaterial"] {color:#6B7A8C !important; font-size:1.15rem;}
[class*="st-key-el-"] {gap:0.25rem !important;}
[class*="st-key-el-"] [data-testid="stPlotlyChart"] {margin-top:0;}
/* Ask page (U3): compact answer parts and five labelled explanation lines (B2). */
[data-testid="stChatMessageContent"] [data-testid="stVerticalBlock"] {gap:0.6rem;}
.ask-parts {margin:0;}
.ask-part {margin:0.1rem 0; line-height:1.45;}
.ask-part-label {font-weight:600; color:#15283D;}
/* Guided tour banner: slim, at the top of the page. */
[class*="st-key-chrome-tour"] {background:#FFF4DB; border:1px solid #E6B85C; border-radius:8px; padding:0.35rem 0.6rem;
  box-shadow:0 2px 6px rgba(21,40,61,0.12);}
/* V-01: the banner stays in view while the focus scrolls. Streamlit wraps it in an element of its own height, so the wrapper is
   the sticky element (sticky inside the full-height main block). */
[data-testid="stLayoutWrapper"]:has(> [class*="st-key-chrome-tour"]), [data-testid="stElementContainer"]:has(> [class*="st-key-chrome-tour"]),
div:has(> [class*="st-key-chrome-tour"]) {position:sticky; top:3.75rem; z-index:1000;}
.tour-banner {color:#15283D; font-size:0.98rem; line-height:1.4;}
.tour-step {display:inline-block; margin-right:0.6rem; padding:1px 8px; border-radius:10px; background:#E69F00; color:#FFFFFF;
  font-size:0.8rem; font-weight:600;}
.ask-kpi-label {font-size:0.9rem; color:#3B4A5C; line-height:1.3; min-height:2.4rem;}
.ask-kpi-value {font-size:1.9rem; color:#15283D; line-height:1.3; margin-bottom:0.6rem;}
[class*="st-key-chrome-scope"] {align-items:center;}
</style>
"""


def filters():
    return st.session_state.get("_prod_filters") or Filters()


def scope_text(f):
    return f"{f.date_from.day} {f.date_from:%b} to {f.date_to.day} {f.date_to:%b %Y}, {LOCATION_SHORT.get(f.location, f.location)}, standard settings"


class Page:
    """One production page: chrome, elements in screen order and the debug JSON."""

    def __init__(self, page_id):
        self.id = page_id
        self.meta = PAGES[page_id]
        self.filters = filters()
        st.session_state["_run_counter"] = st.session_state.get("_run_counter", 0) + 1
        self.debug = {"page": self.meta["url"].lower(), "tab": "main", "page_id": page_id, "filters": self.filters.model_dump(mode="json"),
                      "params": {}, "kpis": [], "charts": [], "tables": [], "elements": [], "controls": [],
                      "run_counter": st.session_state["_run_counter"]}
        st.markdown(STYLE, unsafe_allow_html=True)
        self.tour_step = self._tour_banner()
        with st.container(key="chrome-head"):
            st.title(self.meta["name"])
            st.markdown(f'<div class="prod-sub">{html.escape(self.meta["question"])}</div>', unsafe_allow_html=True)
            with st.container(key="chrome-scope", horizontal=True, gap="small"):
                st.markdown(f'<span class="prod-chip">{html.escape(scope_text(self.filters))}</span>', unsafe_allow_html=True)
                if page_id != "P10" and "P10" in NAV:
                    st.page_link(NAV["P10"], label="Ask about this page", icon=":material/chat:",
                                 query_params={"context": page_id, **self.filters.to_url(), **self._debug_param()},
                                 help=f"Ask the assistant about the {self.meta['name']} page")
                if page_id == "P1" and not self.tour_step:
                    if st.button("Take the tour", key="tour-start", icon=":material/tour:", type="tertiary",
                                 help="Six steps through the main findings"):
                        self._tour_go(1)

    # ---------------------------------------------------------------- guided tour (tour=<step> in the URL)
    def _tour_go(self, step):
        from prod_app import tour
        target = tour.steps()[step - 1]
        st.switch_page(NAV[target["page"]], query_params={"tour": str(step), "focus": target["element"], **Filters().to_url(),
                                                          **self._debug_param()})

    def _tour_banner(self):
        from prod_app import tour
        raw = st.query_params.get("tour")
        try:
            step = int(raw) if raw else 0
        except ValueError:
            step = 0
        if not 1 <= step <= tour.count():
            return 0
        text = tour.text(step)
        total = tour.count()
        with st.container(key="chrome-tour", horizontal=True, vertical_alignment="center", gap="small"):
            st.markdown(f'<div class="tour-banner"><span class="tour-step">{step} of {total}</span>{html.escape(text)}</div>',
                        unsafe_allow_html=True, width="stretch")
            back = st.button("Back", key="tour-back", icon=":material/arrow_back:", disabled=step == 1)
            forward = st.button("Next" if step < total else "Finish", key="tour-next", icon=":material/arrow_forward:", type="primary")
            stop = st.button("Exit", key="tour-exit", icon=":material/close:")
        self.debug["tour"] = {"step": step, "of": total, "text": text,
                              "numbers": tour.numbers(tour.steps()[step - 1])}
        if back and step > 1:
            self._tour_go(step - 1)
        if forward and step < total:
            self._tour_go(step + 1)
        if stop or (forward and step == total):
            for name in ("tour", "focus"):
                if name in st.query_params:
                    del st.query_params[name]
            st.rerun()
        return step

    # ---------------------------------------------------------------- controls (page parameters, in the URL)
    def control(self, widget, label, key, parameter, default, width=2, **kwargs):
        column, _ = st.columns([width, 6 - width])
        with column:
            value = url_control(widget, label, f"p_{self.id}_{key}", parameter, default, **kwargs)
        self.debug["params"][key] = value.isoformat() if hasattr(value, "isoformat") else value
        self.debug["controls"].append({"label": label, "parameter": parameter})
        return value

    # ---------------------------------------------------------------- element tools: info popover and Ask link (icon only)
    def _debug_param(self):
        return {"debug": "1"} if st.query_params.get("debug") == "1" else {}

    def _tools(self, element_id, kind):
        """Two icon-only buttons of the same type and size (U2): info opens a small dialog, Ask opens the Ask page with context."""
        question = "Explain this number" if kind == "KPI" else "Explain this chart" if kind == "chart" else "Explain this table"
        with st.container(key=f"tools-{element_id}", horizontal=True, horizontal_alignment="right", gap="small", width="content"):
            if st.button("", icon=":material/info:", key=f"info-{element_id}", help="What is this?", type="tertiary"):
                _info_dialog(element_id)
            if "P10" in NAV and st.button("", icon=":material/chat:", key=f"ask-{element_id}", help=f"Ask the assistant: {question.lower()}",
                                          type="tertiary"):
                # F2: the page's control values (for example the component on the Component page) travel with the context,
                # so the assistant explains what the page shows instead of the element's standard parameters.
                controls = {c["parameter"]: st.query_params[c["parameter"]] for c in self.debug["controls"] if c["parameter"] in st.query_params}
                st.switch_page(NAV["P10"], query_params={"context": element_id, "q": question, **self.filters.to_url(), **controls,
                                                         **self._debug_param()})

    def _anchor(self, element_id):
        st.markdown(f'<div id="{element_id}" class="prod-anchor"></div>', unsafe_allow_html=True)

    # ---------------------------------------------------------------- KPI row (at most 4)
    def kpis(self, items):
        """items: dicts with id, label (at most 25 characters), text (formatted value), function, metric, params."""
        columns = st.columns(len(items))
        for column, item in zip(columns, items):
            with column, st.container(key=f"el-{item['id']}"):
                self._anchor(item["id"])
                explain = ELEMENT_INDEX.get(item["id"], {}).get("explain_what") or None
                st.metric(item["label"], item["text"], delta=item.get("note"), delta_color="off", delta_arrow="off", help=explain)
            record = {"id": item["id"], "function_id": item["function"], "metric": item["metric"], "parameters": item.get("params", {}),
                      "value": item.get("value"), "label": item["label"], "text": item["text"]}
            self.debug["kpis"].append(record)
            self.debug["elements"].append({"id": item["id"], "kind": "KPI", "function_id": item["function"]})

    # ---------------------------------------------------------------- chart element
    def chart(self, element_id, result, builder, function_id, params=None, on_select=None):
        figure = builder(result, profile="production")
        if _HALF.get():
            fit_title(figure, HALF_TITLE_LIMIT)
        heading = heading_row(figure)
        with st.container(key=f"el-{element_id}"):
            self._anchor(element_id)
            with st.container(key=f"head-{element_id}", horizontal=True, gap="small"):
                st.markdown(f'<div class="prod-chart-title">{html.escape(heading)}</div>', unsafe_allow_html=True, width="stretch")
                self._tools(element_id, "chart")
            event = st.plotly_chart(figure, width="stretch", key=f"chart-{element_id}", config=CHART_CONFIG, theme=None,
                                    on_select="rerun" if on_select else "ignore", selection_mode="points")
        title = heading
        record = {"id": element_id, "row_count": len(result.data), "data_fingerprint": data_fingerprint(result.data),
                  "function_id": function_id, "parameters": params or {}, "title": title, "height": figure.layout.height}
        self.debug["charts"].append(record)
        self.debug["elements"].append({"id": element_id, "kind": "chart", "function_id": function_id})
        if on_select and event and getattr(event, "selection", None) and event.selection.points:
            on_select(event.selection.points[0])
        return figure

    # ---------------------------------------------------------------- table element (only the three agreed tables)
    def table(self, element_id, rows, function_id, params=None, column_config=None, download=None, max_height=420, row_height=35, static=False):
        import pandas as pd
        with st.container(key=f"el-{element_id}"):
            self._anchor(element_id)
            self._tools(element_id, "table")
            frame = pd.DataFrame(rows)
            if static:   # a short table whose text must wrap (no truncated cells)
                st.table(frame, hide_index=True, border="horizontal")
            else:
                st.dataframe(frame, hide_index=True, width="stretch", column_config=column_config, key=f"table-{element_id}", row_height=row_height,
                             height=min(35 + row_height * len(frame) + 3, max_height))  # header, rows and border: no blank row, no cut row
            if download:
                name, data = download
                st.download_button("Download all rows (CSV)", data=data, file_name=name, mime="text/csv", key=f"dl-{element_id}")
        self.debug["tables"].append({"id": element_id, "row_count": len(rows), "function_id": function_id, "parameters": params or {}})
        self.debug["elements"].append({"id": element_id, "kind": "table", "function_id": function_id})

    # ---------------------------------------------------------------- text block (counted by the layout budget)
    def text(self, markdown):
        st.markdown(markdown)

    # ---------------------------------------------------------------- focus and debug JSON (no footer, by request)
    def finish(self):
        focus = st.query_params.get("focus")
        if focus and focus in {e["id"] for e in self.debug["elements"]}:
            self.debug["focus"] = focus
            components.html(f"""<script>
            const doc = window.parent.document;
            function go(n) {{
              const el = doc.querySelector('.st-key-el-{focus}');
              if (!el) {{ if (n < 60) setTimeout(() => go(n + 1), 250); return; }}
              // V-09: during a tour the sticky banner (top 60 px, one or two lines) sits over the page, so the element's top is
              // scrolled to just below the banner instead of centring it.
              const banner = doc.querySelector('[class*="st-key-chrome-tour"]');
              if (banner) {{
                el.style.scrollMarginTop = (60 + banner.getBoundingClientRect().height + 16) + 'px';
                el.scrollIntoView({{block: 'start'}});
                // The page may still be rendering after a step change; repeat the scroll once the layout has settled.
                [700, 1800].forEach(t => setTimeout(() => {{ if (el.isConnected) el.scrollIntoView({{block: 'start'}}); }}, t));
              }} else {{
                el.scrollIntoView({{block: 'center'}});
              }}
              el.style.outline = '3px solid #E69F00'; el.style.outlineOffset = '6px'; el.style.borderRadius = '6px';
              const r = el.getBoundingClientRect();
              doc.body.dataset.prodFocusOutline = el.style.outline;
              doc.body.dataset.prodFocusInView = String(r.top < (doc.defaultView || window).innerHeight && r.bottom > 0);
              doc.body.dataset.prodFocus = '{focus}';
              // During a tour step the outline stays on; otherwise it clears after 2 seconds.
              setTimeout(() => {{ if (!{str(bool(self.tour_step)).lower()}) el.style.outline = ''; doc.body.dataset.prodFocusDone = '{focus}'; }}, 2000);
            }}
            go(0);
            </script>""", height=0)
        if st.query_params.get("debug") == "1":
            payload = html.escape(json.dumps(self.debug, ensure_ascii=False, default=str))
            st.markdown(f'<div id="debug-json" hidden>{payload}</div>', unsafe_allow_html=True)


@st.dialog("What is this?", width="medium")
def _info_dialog(element_id):
    entry = ELEMENT_INDEX.get(element_id, {})
    st.markdown(f"**{html.escape(entry.get('explain_what', ''))}**")
    steps = entry.get("explain_how_to_read") or []
    if steps:
        st.markdown("\n".join(f"{i}. {html.escape(s)}" for i, s in enumerate(steps, 1)))
    if entry.get("caveat"):
        st.caption(entry["caveat"])


def heading_row(figure):
    """Move the Plotly title into the page heading row (U1): returns the title text, removes it from the figure and puts a
    horizontal legend directly above the plot area, so the top margin is only the legend's height (Plotly expands the margin
    to fit the legend)."""
    import re
    text = re.sub(r"<[^>]+>", " ", str(figure.layout.title.text or "")).replace("  ", " ").strip()
    if text:
        figure.update_layout(title={"text": ""})
    legend = figure.layout.legend
    items = sum(1 for t in figure.data if t.showlegend is not False and t.name)
    shows_legend = figure.layout.showlegend is not False and items > 0
    # Labels at the top edge of the plot (subplot titles sit at y = 0.9999999999999999, so a small tolerance).
    top_annotations = any((a.yref or "").startswith("paper") and (a.y or 0) >= 0.99 for a in figure.layout.annotations or [])
    # A horizontal legend moves directly above the plot area. Plotly caps how far it auto-expands the top margin, so the margin is
    # set explicitly to the legend's estimated height: rows of items wrapped at the chart width (about 6.3 px per character
    # at 11 px plus about 40 px for the symbol and spacing per item).
    if shows_legend and legend.orientation in (None, "h"):
        from bettl_analytics.charts.common import FULL_WIDTH_PX, HALF_WIDTH_PX
        width = HALF_WIDTH_PX if _HALF.get() else FULL_WIDTH_PX
        rows, used = 1, 0
        for trace in figure.data:
            if trace.showlegend is False or not trace.name:
                continue
            item = 40 + 6.3 * len(re.sub(r"<[^>]+>", "", str(trace.name)))
            if used and used + item > width:
                rows, used = rows + 1, 0
            used += item
        legend_height = 19 * rows + 6
        if top_annotations:
            # Labels above the plot (quadrant names, panel titles) keep a band of their own: the legend goes to the very top of
            # the figure (container coordinates) and the labels sit between it and the plot (V-02, V-03).
            figure.update_layout(legend={"orientation": "h", "x": 0, "xanchor": "left", "y": 1.0, "yanchor": "top", "yref": "container",
                                         "xref": "paper", "entrywidthmode": "pixels"},
                                 margin={"t": legend_height + 30, "autoexpand": True})
        else:
            figure.update_layout(legend={"orientation": "h", "x": 0, "xanchor": "left", "y": 1.0, "yanchor": "bottom", "yref": "paper",
                                         "xref": "paper", "entrywidthmode": "pixels"},
                                 margin={"t": legend_height, "autoexpand": True})
    else:
        figure.update_layout(margin={"t": 26 if top_annotations else 8, "autoexpand": True})
    return text


class _Column:
    """A grid column that marks its charts as half width while it is open."""

    def __init__(self, column):
        self.column = column

    def __enter__(self):
        self.token = _HALF.set(True)
        return self.column.__enter__()

    def __exit__(self, *exc):
        _HALF.reset(self.token)
        return self.column.__exit__(*exc)


def grid(n=2):
    return [_Column(c) for c in st.columns(n, gap="large")]
