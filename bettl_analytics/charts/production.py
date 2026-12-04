"""Production charts (round 9): Watch now open items (P1-C1) and the Component timeline (P9-C1)."""
from __future__ import annotations

from datetime import datetime

import plotly.graph_objects as go

from .common import base, profiled

CATEGORY_COLORS = {"Long outage": "#D55E00", "Overdue standby asset": "#0072B2", "Failed fan starts": "#E69F00",
                   "Lingering after an event": "#CC79A7"}
CATEGORY_SHORT = {"Long outage": "out", "Overdue standby asset": "overdue run", "Failed fan starts": "failed starts",
                  "Lingering after an event": "still out after an event"}
LANE_COLORS = {"Failures": "#D55E00", "Outage segments": "#E69F00", "Outage chains": "#882255", "Relapses": "#CC79A7", "Flapping": "#999933",
               "Warnings it drove": "#0072B2", "Runs": "#009E73", "System-wide events": "#56B4E9"}
TIME_TITLE = "Date (local, Europe/Amsterdam)"


@profiled(timeline=False)
def watch_now_chart(result):
    """P1-C1: open items as of the date, days open or overdue, coloured by category; each bar carries its Component link."""
    items = [r for r in result.data if r.get("kind") == "item"][:25]
    if not items:
        return base(result)
    items = items[::-1]
    figure = go.Figure()
    for category in result.chart_hint.get("categories", list(CATEGORY_COLORS)):
        rows = [r for r in items if r["category"] == category]
        if not rows:
            continue
        figure.add_trace(go.Bar(orientation="h", y=[f"{r['component']} ({CATEGORY_SHORT[category]})" for r in rows], x=[r["days"] for r in rows],
                                name=category, marker_color=CATEGORY_COLORS[category],
                                customdata=[[r["object_key"], r["detail"]] for r in rows],
                                hovertemplate="%{y}<br>%{x:.0f} days<br>%{customdata[1]}<br>Click to open the component<extra></extra>"))
    figure = base(result, height=max(320, 24 * len(items) + 160), figure=figure, bottom=90)
    figure.update_layout(barmode="overlay", legend={"orientation": "h", "y": -0.12, "x": 0})
    figure.update_xaxes(title="Days open or overdue (as of the date)", rangemode="tozero")
    figure.update_yaxes(title=None, automargin=True, tickmode="linear", dtick=1, tickfont={"size": 9 if len(items) > 28 else 10 if len(items) > 20 else 12},
                        categoryorder="array", categoryarray=[f"{r['component']} ({CATEGORY_SHORT[r['category']]})" for r in items])
    return figure


def _x(value):
    return str(value)[:19] if value else None


@profiled(timeline=True)
def component_timeline_chart(result):
    """P9-C1: one lane per event kind on a shared time axis; intervals as bars, instants as markers."""
    if not result.data:
        return base(result)
    lanes = result.chart_hint.get("lanes") or sorted({r["lane"] for r in result.data})
    figure = go.Figure()
    stamp = lambda text: datetime.fromisoformat(text).timestamp()
    times = [stamp(t) for r in result.data for t in (r["start_local"], r.get("end_local")) if t]
    # Spans shorter than 0.5% of the time axis would be invisible as bars, so they are drawn as markers.
    shortest = (max(times) - min(times)) * 0.005 if times else 0
    is_span = lambda r: bool(r.get("end_local")) and stamp(r["end_local"]) - stamp(r["start_local"]) > shortest
    for lane in lanes:
        rows = [r for r in result.data if r["lane"] == lane]
        spans = [r for r in rows if is_span(r)]
        points = [r for r in rows if not is_span(r)]
        color = LANE_COLORS.get(lane, "#526174")
        if spans:
            xs, ys, text = [], [], []
            for r in spans:
                xs += [_x(r["start_local"]), _x(r["end_local"]), None]
                ys += [lane, lane, None]
                text += [r["label"], r["label"], None]
            figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"color": color, "width": 14}, name=lane, text=text,
                                        hovertemplate="%{y}<br>%{x|%d %b %Y %H:%M}<br>%{text}<extra></extra>", legendgroup=lane))
        if points:
            figure.add_trace(go.Scatter(x=[_x(r["start_local"]) for r in points], y=[lane] * len(points), mode="markers",
                                        marker={"symbol": "diamond", "size": 11, "color": color, "line": {"width": 1, "color": "#15283D"}},
                                        name=lane, showlegend=not spans, legendgroup=lane, text=[r["label"] for r in points],
                                        hovertemplate="%{y}<br>%{x|%d %b %Y %H:%M}<br>%{text}<extra></extra>"))
    figure = base(result, height=max(320, 46 * len(lanes) + 170), figure=figure, bottom=80)
    figure.update_layout(showlegend=False)
    figure.update_xaxes(title=TIME_TITLE, type="date", tickformat="%d %b")
    figure.update_yaxes(title=None, categoryorder="array", categoryarray=lanes[::-1], automargin=True)
    return figure


CHARTS = {"P1-C1": watch_now_chart, "P9-C1": component_timeline_chart}
CHART_FUNCTION = {"P1-C1": "watch_now_items", "P9-C1": "component_timeline"}


def register_charts():
    from ..registry import attach_charts
    for chart_id, function_id in CHART_FUNCTION.items():
        attach_charts(function_id, CHARTS[chart_id])
