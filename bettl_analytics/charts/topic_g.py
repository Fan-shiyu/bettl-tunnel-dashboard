"""Topic G charts (G-C1 to G-C8), built only from registered analysis results."""
from __future__ import annotations

from datetime import datetime
import math

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..format import fmt_number
from ..style import system_color
from .common import base, profiled

STATUS_COLORS = {"Healthy": "#44AA99", "Degraded": "#E69F00", "Dead": "#882255"}
GROUP_COLORS = {"Electrical": "#0072B2", "Non-electrical": "#D55E00"}
MEASURE_COLORS = {"orphan_per_1000": "#332288", "duplicate_per_1000": "#E69F00", "no_end_per_1000": "#CC6677", "flapping_per_1000": "#117733"}
MEASURE_LABELS = {"orphan_per_1000": "Orphan ends (whole delivery)", "duplicate_per_1000": "Duplicate starts", "no_end_per_1000": "Outages without a logged end",
                  "flapping_per_1000": "Flapping segments"}
LEVEL_VALUE = {"no": 0, "partly": 1, "yes": 2}
LEVEL_COLORS = ["#F2F2F2", "#88CCEE", "#117733"]
EVENT_ORDER = ["Start", "Start (flapping)", "End", "Duplicate start", "Orphan end", "Other message"]
EVENT_COLORS = {"Start": "#0072B2", "Start (flapping)": "#CC79A7", "End": "#009E73", "Duplicate start": "#E69F00", "Orphan end": "#D55E00",
                "Other message": "#999933"}
EVENT_SYMBOLS = {"Start": "triangle-up", "Start (flapping)": "star", "End": "triangle-down", "Duplicate start": "diamond", "Orphan end": "x",
                 "Other message": "circle"}
PROBLEM_COLORS = {"n_empty": "#88CCEE", "n_placeholder": "#882255", "n_suspect": "#DDCC77", "n_out_of_range": "#CC6677"}
PROBLEM_NAMES = {"n_empty": "Empty", "n_placeholder": "Placeholder", "n_suspect": "Suspect", "n_out_of_range": "Out of range"}
TEXT = "#526174"
SIDE_LEGEND = {"orientation": "v", "x": 1.01, "xanchor": "left", "y": 1, "yanchor": "top", "font": {"size": 11}, "maxheight": 0.95}
TIME_TITLE = "Date (local, Europe/Amsterdam)"


def _side(figure, right=220):
    figure.update_layout(legend=SIDE_LEGEND, margin={"r": right})
    return figure


def _pct_text(value):
    if value is None or value == 0:
        return ""
    return "<0.1%" if value < 0.1 else f"{value:.1f}%"


@profiled(timeline=False)
def signal_status_chart(result):
    """G-C1: stacked horizontal bars per system: healthy, degraded and dead signals."""
    if not result.data:
        return base(result)
    systems = sorted({r["system"] for r in result.data}, key=lambda s: sum(r["signals"] for r in result.data if r["system"] == s))
    figure = go.Figure()
    for status in ("Healthy", "Degraded", "Dead"):
        values = {r["system"]: r["signals"] for r in result.data if r["status"] == status}
        codes = {r["system"]: r["system_code"] for r in result.data}
        figure.add_trace(go.Bar(y=systems, x=[values.get(s, 0) for s in systems], orientation="h", name=f"{status} signals",
                                marker_color=STATUS_COLORS[status], text=[str(values.get(s, 0)) if status != "Healthy" and values.get(s, 0) else "" for s in systems],
                                textposition="outside", cliponaxis=False, customdata=[codes.get(s, "") for s in systems],
                                hovertemplate="%{y} (%{customdata})<br>" + status + ": %{x} signals<extra></extra>"))
    figure = base(result, height=max(460, 34 * len(systems) + 230), figure=figure, bottom=110)
    figure.update_layout(barmode="stack")
    largest = max(sum(r["signals"] for r in result.data if r["system"] == s) for s in systems)
    figure.update_xaxes(title="Measurement signals (count)", rangemode="tozero", tickformat=",d", dtick=1 if largest <= 10 else None,
                        range=[0, largest * 1.08 + 0.5])
    figure.update_yaxes(title="System", automargin=True)
    return _side(figure, 170)


def signal_quality_chart(result):
    """G-C2: daily usable share per signal group, with delivery annotations."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    for group in ("Electrical", "Non-electrical"):
        rows = [r for r in result.data if r["group"] == group]
        if not rows:
            continue
        figure.add_trace(go.Scatter(x=[r["date"] for r in rows], y=[r["usable_pct"] for r in rows], mode="lines+markers", name=f"{group} signals",
                                    line={"color": GROUP_COLORS[group], "width": 2}, marker={"size": 4},
                                    customdata=[[r["signals"], f"{r['minutes']:,}"] for r in rows],
                                    hovertemplate="%{x|%d %b %Y}<br>" + group + ": %{y:.2f}% usable<br>%{customdata[0]} signals, %{customdata[1]} minutes<extra></extra>"))
    values = [r["usable_pct"] for r in result.data]
    low = min(values)
    for index, note in enumerate(result.chart_hint.get("annotations", [])):
        figure.add_vline(x=note["date"], line={"color": TEXT, "dash": "dot", "width": 1})
        figure.add_annotation(x=note["date"], y=0, yref="paper", text=note["text"], showarrow=False, xanchor="left", yanchor="bottom",
                              yshift=4 + 18 * index, xshift=4, font={"size": 11, "color": TEXT})
    figure = base(result, height=520, figure=figure, bottom=110)
    figure.update_xaxes(title=TIME_TITLE, tickformat="%d %b")
    figure.update_yaxes(title="Usable share of minutes (%)", range=[max(0, low - max(2, (100 - low) * 0.2)), 100.5])
    return _side(figure, 170)


def problem_matrix_chart(result):
    """G-C3: heatmap of system by problem type; cell value = share of the system's minutes."""
    if not result.data:
        return base(result)
    problems = list(dict.fromkeys(r["problem"] for r in result.data))
    systems = sorted({r["system"] for r in result.data})[::-1]
    lookup = {(r["system"], r["problem"]): r for r in result.data}
    z = [[(lookup[(s, p)]["share_pct"] or 0) if (s, p) in lookup else 0 for p in problems] for s in systems]
    text = [[_pct_text(v) for v in row] for row in z]
    custom = [[f"{lookup[(s, p)]['minutes']:,}" if (s, p) in lookup else "0" for p in problems] for s in systems]
    figure = go.Figure(go.Heatmap(z=z, x=[p.replace(" ", "<br>") for p in problems], y=systems, text=text, texttemplate="%{text}", customdata=custom, colorscale="Blues", zmin=0,
                                  colorbar={"title": {"text": "Share of minutes (%)"}, "thickness": 14},
                                  hovertemplate="%{y}<br>%{x}: %{z:.2f}% of minutes<br>%{customdata} minutes<extra></extra>", xgap=2, ygap=2))
    figure = base(result, height=max(480, 32 * len(systems) + 260), figure=figure, bottom=150)
    figure.update_xaxes(title="Problem type", side="bottom", showgrid=False, tickangle=0)
    figure.update_yaxes(title="System", automargin=True, showgrid=False)
    return figure


def logbook_chart(result):
    """G-C4: grouped horizontal bars of consistency rates per 1,000 messages per system (log scale)."""
    rows = [r for r in result.data if any((r.get(m) or 0) > 0 for m in MEASURE_LABELS)]
    if not rows:
        return base(result)
    rows.sort(key=lambda r: r["messages"])
    systems = [r["system"] for r in rows]
    figure = go.Figure()
    for measure, label in MEASURE_LABELS.items():
        figure.add_trace(go.Bar(y=systems, x=[r.get(measure) or None for r in rows], orientation="h", name=label, marker_color=MEASURE_COLORS[measure],
                                customdata=[[f"{(r['messages_whole'] if measure == 'orphan_per_1000' else r['messages']):,}", r["system_code"]] for r in rows],
                                hovertemplate="%{y} (%{customdata[1]})<br>" + label + ": %{x:.2f} per 1,000 messages<br>%{customdata[0]} messages"
                                              + (" (whole delivery)" if measure == "orphan_per_1000" else "") + "<extra></extra>"))
    figure = base(result, height=max(520, 46 * len(systems) + 230), figure=figure, bottom=110)
    figure.update_layout(barmode="group", bargap=0.25)
    figure.update_xaxes(title="Rate per 1,000 logbook messages (log scale)", type="log")
    figure.update_yaxes(title="System (fewest messages at the bottom)", automargin=True)
    return _side(figure, 210)


@profiled(timeline=False)
def coverage_chart(result):
    """G-C5: heatmap of component type by capability: yes, partly, no."""
    long = result.chart_hint.get("long", [])
    if not long:
        return base(result)
    capabilities = result.chart_hint.get("capabilities", [])
    types = [r["component_type"] for r in sorted(result.data, key=lambda r: (not r["blind_spot"], r["component_type"]), reverse=True)]
    lookup = {(r["component_type"], r["capability"]): r["value"] for r in long}
    z = [[LEVEL_VALUE[lookup.get((t, c), "no")] for c in capabilities] for t in types]
    text = [[lookup.get((t, c), "no") for c in capabilities] for t in types]
    blind = {r["component_type"] for r in result.data if r["blind_spot"]}
    labels = [f"{t} (status only)" if t in blind else t for t in types]
    scale = [[0, LEVEL_COLORS[0]], [0.333, LEVEL_COLORS[0]], [0.333, LEVEL_COLORS[1]], [0.667, LEVEL_COLORS[1]], [0.667, LEVEL_COLORS[2]], [1, LEVEL_COLORS[2]]]
    figure = go.Figure(go.Heatmap(z=z, x=capabilities, y=labels, text=text, customdata=text, colorscale=scale, zmin=-0.5, zmax=2.5, xgap=2, ygap=2,
                                  colorbar={"title": {"text": "Capability"}, "tickvals": [0, 1, 2], "ticktext": ["No", "Partly", "Yes"], "thickness": 14},
                                  hovertemplate="%{y}<br>%{x}: %{customdata}<extra></extra>"))
    figure = base(result, height=max(560, 21 * len(types) + 300), figure=figure, bottom=110)
    figure.update_xaxes(title_text="", side="top", tickangle=-35, showgrid=False)
    figure.update_yaxes(title="Component type", automargin=True, showgrid=False, tickfont={"size": 11})
    figure.update_layout(margin={"t": figure.layout.margin.t + 110})
    return figure


@profiled(timeline=True)
def signal_detail_chart(result):
    """G-C6: one signal's hourly usable values with the typical range band and placeholder marks; problem minutes per hour below."""
    hint = result.chart_hint
    if not result.data:
        return base(result)
    figure = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.68, 0.32], vertical_spacing=0.08)
    xs = [r["hour_local"] for r in result.data]
    # Only the dominant placeholder values are drawn (at least 10% of the most frequent one), so a rare extreme code
    # does not stretch the value axis; every placeholder minute is still counted in the lower panel.
    placeholders = hint.get("placeholders") or []
    main = {p["value"] for p in placeholders if p["rows"] >= 0.1 * placeholders[0]["rows"]} if placeholders else set()
    # An hour's placeholder value is the most frequent one; when the minute value itself is empty, the dominant placeholder is used.
    top = max(main, key=lambda v: next(p["rows"] for p in placeholders if p["value"] == v)) if main else None
    marks = [(r["placeholder_value"] if r["placeholder_value"] in main else top if r["placeholder_value"] is None else None) if r["n_placeholder"] else None
             for r in result.data]
    has_marks = any(m is not None for m in marks)
    # A placeholder far above the typical range (such as 327,680 minutes for a UPS runtime) needs a log axis to show both.
    high = hint.get("typical_high")
    log_axis = bool(has_marks and high and min(main) > 0 and max(main) / max(high, 1) > 50
                    and all((r["min_valid"] if r["min_valid"] is not None else 1) > 0 for r in result.data))
    unit = hint.get("unit_shown") or ""
    # Annotations on a log axis take log10 coordinates; shapes added with add_hrect and add_hline take data values.
    to_y = (lambda value: math.log10(max(value, 1))) if log_axis else (lambda value: value)
    valid = [r for r in result.data if r["mean_valid"] is not None]
    if valid:
        vx = [r["hour_local"] for r in valid]
        figure.add_trace(go.Scatter(x=vx + vx[::-1], y=[r["max_valid"] for r in valid] + [r["min_valid"] for r in valid][::-1], fill="toself",
                                    fillcolor="rgba(0,114,178,0.18)", line={"width": 0}, name="Lowest to highest usable value per hour", hoverinfo="skip"), row=1, col=1)
        figure.add_trace(go.Scatter(x=vx, y=[r["mean_valid"] for r in valid], mode="lines", name="Hourly mean of usable values", line={"color": "#0072B2", "width": 1.5},
                                    hovertemplate="%{x|%d %b %Y %H:00}<br>mean %{y:,.2f} " + unit + "<extra></extra>"), row=1, col=1)
    if hint.get("typical_low") is not None:
        # The band is a filled trace in data coordinates, so it works on linear and log axes alike.
        low = max(hint["typical_low"], 1) if log_axis else hint["typical_low"]
        name = f"Typical range ({fmt_number(hint['typical_low'])} to {fmt_number(hint['typical_high'])} {hint.get('typical_unit') or ''})".replace(" )", ")")
        figure.add_trace(go.Scatter(x=[xs[0], xs[-1], xs[-1], xs[0], xs[0]], y=[low, low, hint["typical_high"], hint["typical_high"], low], fill="toself",
                                    fillcolor="rgba(17,119,51,0.12)", line={"width": 0}, mode="lines", name=name, hoverinfo="skip"), row=1, col=1)
    marked = [{**r, "mark": m} for r, m in zip(result.data, marks) if m is not None]
    if marked:
        figure.add_trace(go.Scatter(x=[r["hour_local"] for r in marked], y=[r["mark"] for r in marked], mode="markers",
                                    name="Hours with placeholder values (at the placeholder value)", marker={"color": "#AA4499", "size": 4, "symbol": "circle"},
                                    customdata=[[r["n_placeholder"], fmt_number(r["mark"])] for r in marked],
                                    hovertemplate="%{x|%d %b %Y %H:00}<br>placeholder %{customdata[1]}: %{customdata[0]} minutes<extra></extra>"), row=1, col=1)
        for item in [p for p in placeholders if p["value"] in main][:2]:
            figure.add_hline(y=item["value"], line={"color": "#882255", "dash": "dot", "width": 1}, row=1, col=1)
            figure.add_annotation(x=xs[-1], y=to_y(item["value"]), text=f"Placeholder {fmt_number(item['value'])} ({item['rows']:,} values)", showarrow=False,
                                  xanchor="right", yanchor="bottom", font={"size": 11, "color": "#882255"}, row=1, col=1)
    drawn = False
    for column, name in PROBLEM_NAMES.items():
        if any(r[column] for r in result.data):
            drawn = True
            figure.add_trace(go.Bar(x=xs, y=[r[column] for r in result.data], name=f"{name} minutes per hour", marker_color=PROBLEM_COLORS[column],
                                    marker_line_width=0, hovertemplate="%{x|%d %b %Y %H:00}<br>" + name + ": %{y} minutes<extra></extra>"), row=2, col=1)
    if not drawn:
        figure.add_trace(go.Scatter(x=[xs[0], xs[-1]], y=[0, 0], mode="lines", line={"color": TEXT, "width": 1}, showlegend=False, hoverinfo="skip"), row=2, col=1)
        figure.add_annotation(x=0.5, y=0.12, xref="paper", yref="paper", text="No problem minutes in this period", showarrow=False,
                              font={"size": 12, "color": TEXT})
    if hint.get("unit_flag"):
        figure.add_annotation(x=0, y=1.02, xref="paper", yref="paper", text=f"Unit check: {hint['unit_flag']}; the unit that fits is {hint.get('fits_unit')}.",
                              showarrow=False, xanchor="left", yanchor="bottom", font={"size": 12, "color": "#882255"})
    title = result.title
    if len(title) > 80 and ": " in title:
        head, tail = title.rsplit(": ", 1)
        title = f"{head}:<br>{tail}"
    figure = base(result, title=title, height=680, figure=figure, bottom=110)
    if "<br>" in title:
        figure.update_layout(margin={"t": figure.layout.margin.t + 28})
    figure.update_layout(barmode="stack", bargap=0)
    figure.update_yaxes(title=f"Value ({unit or 'no unit'}{', log scale' if log_axis else ''})", type="log" if log_axis else "linear", row=1, col=1)
    if log_axis:
        figure.update_yaxes(range=[0, math.log10(max(main) * 4)], row=1, col=1)
    figure.update_yaxes(title="Problem minutes per hour", rangemode="tozero", row=2, col=1)
    figure.update_xaxes(title=TIME_TITLE, tickformat="%d %b", row=2, col=1)
    return _side(figure, 230)


def message_sequence_chart(result):
    """G-C7: timeline of one component's messages by event type."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    present = [e for e in EVENT_ORDER if any(r["event"] == e for r in result.data)]
    for event in present:
        rows = [r for r in result.data if r["event"] == event]
        figure.add_trace(go.Scattergl(x=[r["ts_local"][:19] for r in rows], y=[event] * len(rows), mode="markers", name=f"{event} ({len(rows):,})",
                                      marker={"color": EVENT_COLORS[event], "symbol": EVENT_SYMBOLS[event], "size": 8, "opacity": 0.75,
                                              "line": {"width": 0.5, "color": EVENT_COLORS[event]}},
                                      customdata=[r["state"] for r in rows], hovertemplate="%{x|%d %b %Y %H:%M}<br>" + event + "<br>%{customdata}<extra></extra>"))
    figure = base(result, height=max(420, 52 * len(present) + 260), figure=figure, bottom=110)
    figure.update_xaxes(title=TIME_TITLE, tickformat="%d %b")
    figure.update_yaxes(title="Event type", categoryorder="array", categoryarray=present[::-1], automargin=True)
    return _side(figure, 190)


def watchlist_chart(result):
    """G-C8: validity drop of the flagged signals as of the date, coloured by system."""
    if not result.data:
        return base(result)
    rows = sorted(result.data, key=lambda r: r["drop_pct"])
    figure = go.Figure()
    for system in dict.fromkeys(r["system"] for r in rows):
        subset = [r for r in rows if r["system"] == system]
        figure.add_trace(go.Bar(y=[r["signal"] for r in subset], x=[r["drop_pct"] for r in subset], orientation="h", name=system,
                                marker_color=system_color(subset[0]["system_code"]),
                                customdata=[[r["validity_7d_pct"], r["baseline_pct"], r["flagged_since"], r["system_code"]] for r in subset],
                                hovertemplate="%{y} (%{customdata[3]})<br>drop %{x:.1f} points<br>last 7 days %{customdata[0]:.1f}%, earlier median %{customdata[1]:.1f}%"
                                              "<br>flagged since %{customdata[2]}<extra></extra>"))
    figure = base(result, height=max(420, 30 * len(rows) + 250), figure=figure, bottom=110)
    figure.update_xaxes(title="Drop in validity (percentage points)", rangemode="tozero")
    figure.update_yaxes(title="Signal", categoryorder="array", categoryarray=[r["signal"] for r in rows], automargin=True)
    return _side(figure, 220)


CHARTS = {"G-C1": signal_status_chart, "G-C2": signal_quality_chart, "G-C3": problem_matrix_chart, "G-C4": logbook_chart, "G-C5": coverage_chart,
          "G-C6": signal_detail_chart, "G-C7": message_sequence_chart, "G-C8": watchlist_chart}
CHART_FUNCTION = {"G-C1": "signal_status_by_system", "G-C2": "signal_quality_daily", "G-C3": "problem_type_matrix", "G-C4": "logbook_consistency",
                  "G-C5": "monitoring_coverage", "G-C6": "signal_detail", "G-C7": "component_message_sequence", "G-C8": "signal_watchlist"}


def register_charts():
    from ..registry import attach_charts
    for chart_id, function_id in CHART_FUNCTION.items():
        attach_charts(function_id, CHARTS[chart_id])
