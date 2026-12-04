"""Warning charts built exclusively from registered analysis results."""
from __future__ import annotations

import math
import textwrap

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..labels import display_name, readable_hours, system_label
from ..style import EMPTY_MESSAGE, local_time, system_color
from .common import base, profiled


def _value(row, *keys, default=None):
    return next((row[key] for key in keys if row.get(key) is not None), default)


def _system(row):
    return _value(row, "system_code", "driver_system_code", "driver_system", default="Unattributed")


def _system_label(row):
    return display_name(_value(row, "system_label", "system_name", "driver_system_label", "driver_system_name", "driver_system", default=system_label(_system(row))))


def _base(result, title=None, height=500, figure=None):
    return base(result, title, height, figure)


def _repair_limit(figure, row=None, col=None, show=True):
    if not show:
        return
    kwargs = {"row": row, "col": col} if row else {}
    figure.add_vline(x=36, line_dash="dash", line_color="#606770", **kwargs)
    figure.add_annotation(x=math.log10(36), y=1.04, xref="x", yref="paper",
                          text="36-hour repair limit", showarrow=False, font={"size": 12, "color": "#606770"})


def warnings_timeline(result):
    figure = _base(result, title=result.chart_hint.get("timeline_title", result.title))
    for row in result.data:
        duration = float(row.get("duration_h", 0))
        figure.add_trace(go.Scatter(
            x=[_value(row, "start_local", default=local_time(row.get("start_utc")))], y=[_system_label(row)],
            mode="markers", showlegend=False,
            marker={"size": 9 + 6 * math.log10(1 + duration * 60), "color": system_color(_system(row)),
                    "symbol": "circle" if row.get("expiry_reached") else "circle-open", "line": {"width": 2}},
            customdata=[[f"{duration:,.1f} h ({readable_hours(duration)})", display_name(_value(row, "driver_name", "driver_display_name", default="Unattributed")), _value(row, "object_key", "driver_object_key", default="")]],
            hovertemplate="%{x}<br>%{y}<br>%{customdata[0]}<br>%{customdata[1]}<br>%{customdata[2]}<extra></extra>",
        ))
    figure.update_xaxes(title="Warning start (Europe/Amsterdam local time)", type="date", tickformat="%d %b")
    figure.update_yaxes(title="Candidate driver system")
    if result.data:
        # Shape keys: open and filled circles; distinct greys so no two legend series share a colour (CP-11a).
        for name, symbol, color in (("Within repair limit", "circle-open", "#526174"), ("Past repair limit", "circle", "#15283D")):
            figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=name,
                                       marker={"size": 12, "color": color, "symbol": symbol, "line": {"width": 2}}, hoverinfo="skip"))
    return figure


@profiled(timeline=False)
def warning_durations(result):
    figure = _base(result, title=result.chart_hint.get("duration_title", result.title), height=max(480, 27 * len(result.data) + 180))
    rows = sorted(result.data, key=lambda row: row.get("duration_h", 0))
    labels = []
    for index, row in enumerate(rows):
        start = str(_value(row, "start_local", default=local_time(row.get("start_utc"))))
        label = f"{start[5:10]} {start[11:16]} | {_system_label(row)}"
        labels.append(label)
        duration = row.get("duration_h", 0)
        figure.add_trace(go.Bar(x=[max(duration, 0.000001)], y=[label], orientation="h", showlegend=False,
                               marker_color=system_color(_system(row)),
                               customdata=[[readable_hours(duration), _value(row, "driver_object_key", "object_key", default="")]],
                               hovertemplate="%{y}<br>%{x:,.1f} hours (%{customdata[0]})<br>%{customdata[1]}<extra></extra>"))
    figure.update_xaxes(type="log", title="Warning duration (hours, logarithmic scale)", tickvals=[1/60, 0.1, 1, 10, 36, 100, 1000], ticktext=["1 min", "0.1", "1", "10", "36", "100", "1,000"])
    figure.update_yaxes(title="Warning start and driver", automargin=True)
    _repair_limit(figure, show=bool(result.data))
    return figure


@profiled(timeline=False)
def driver_pareto(result):
    metric = result.chart_hint.get("pareto", result.chart_hint.get("metric", "hours"))
    field = "warnings" if metric == "count" else "hours"
    rows = result.data
    labels = [_system_label(row) for row in rows]
    figure = make_subplots(specs=[[{"secondary_y": True}]])
    figure.add_trace(go.Bar(x=labels, y=[_value(row, field, "warning_count" if metric == "count" else "duration_h", default=0) for row in rows],
                            marker_color=[system_color(_system(row)) for row in rows], name="Warnings" if metric == "count" else "Warning hours",
                            customdata=[[_system(row)] for row in rows], hovertemplate="%{x}<br>%{y:,.1f}<br>%{customdata[0]}<extra></extra>"), secondary_y=False)
    figure.add_trace(go.Scatter(x=labels, y=[_value(row, "cumulative_percent", "cumulative_pct", default=0) for row in rows], mode="lines+markers", name="Cumulative share", cliponaxis=False, line={"color": "#303B49", "width": 2}, hovertemplate="%{x}<br>%{y:.1f}% cumulative<extra></extra>"), secondary_y=True)
    figure = _base(result, figure=figure, height=660)
    figure.update_layout(margin={"b": 250}, legend={"y": -130 / 310, "yanchor": "top"})
    for annotation in figure.layout.annotations:
        if str(annotation.text).startswith("Source:"):
            annotation.yshift = -205
    figure.update_xaxes(title="Candidate driver system", tickangle=-20, automargin=True)
    figure.update_yaxes(title_text="Warnings (count)" if metric == "count" else "Warning duration (hours)", secondary_y=False, rangemode="tozero")
    figure.update_yaxes(title_text="Cumulative share (%)", range=[0, 100], tickvals=[0, 20, 40, 60, 80, 100], secondary_y=True)
    return figure


def recovery_curve_chart(result):
    figure = _base(result)
    groups = {}
    for row in result.data:
        group = _value(row, "group", "system_label", "system_name", "system", "series", default="All warnings")
        groups.setdefault(str(group), []).append(row)
    for group, rows in groups.items():
        figure.add_trace(go.Scatter(x=[max(_value(row, "elapsed_h", "duration_h", "hours", "time_h", default=1/60), 1/60) for row in rows],
                                   y=[_value(row, "percent_open", "still_open_pct", "survival_pct", "remaining_pct", default=0) for row in rows],
                                   mode="lines", name=f"{display_name(group)} (n = {rows[0]['n']})", line={"shape": "hv", "width": 3, "color": "#15283D" if group == "All warnings" else system_color(_system(rows[0]))},
                                   hovertemplate="%{x:,.2f} hours<br>%{y:.1f}% still open<extra>%{fullData.name}</extra>"))
    figure.update_xaxes(type="log", range=[math.log10(1/60), 3], title="Time since warning start (hours, logarithmic scale)", tickvals=[1/60, 0.1, 1, 10, 36, 100, 1000], ticktext=["1 min", "0.1", "1", "10", "36", "100", "1,000"])
    figure.update_yaxes(title="Warnings still open (%)", range=[0, 103])
    _repair_limit(figure, show=bool(result.data))
    return figure


EVENT_SYMBOLS = {"failure_strict": "x", "failure_broad": "cross", "strict failure": "x", "broad failure only": "cross", "unavailable start": "triangle-up", "unavailable end": "triangle-down", "fault start": "square", "fault end": "square-open", "other state change": "circle"}


def incident_timeline(result):
    panels = list(dict.fromkeys(str(_value(row, "panel", default="Warning window")) for row in result.data))
    hint = result.chart_hint
    if hint.get("two_panels") or hint.get("duration_h", 0) > 24:
        panels = panels if len(panels) == 2 else ["Start", "End"]
    panels = panels or ["Warning window"]
    figure = make_subplots(rows=len(panels), cols=1, shared_xaxes=False, vertical_spacing=0.18,
                           subplot_titles=["Around warning start" if str(panel).lower() == "start" else "Around warning end" if str(panel).lower() == "end" else display_name(panel) for panel in panels])
    seen_kinds = set()
    for index, panel in enumerate(panels, 1):
        rows = [row for row in result.data if str(_value(row, "panel", default="Warning window")) == panel]
        for kind in dict.fromkeys(str(_value(row, "event_kind", "kind", default="Other state change")) for row in rows):
            subset = [row for row in rows if str(_value(row, "event_kind", "kind", default="Other state change")) == kind]
            figure.add_trace(go.Scatter(x=[_value(row, "ts_local", default=local_time(row.get("ts_utc"))) for row in subset],
                                       y=[display_name(_value(row, "object_name", "display_name", "display_name_en", default="Component")) for row in subset], mode="markers", name=kind.replace("_", " ").capitalize(),
                                       legendgroup=kind, showlegend=kind not in seen_kinds, marker={"size": 10, "symbol": EVENT_SYMBOLS.get(kind.lower(), "circle"), "color": [system_color(_system(row)) for row in subset]},
                                       customdata=[[row.get("object_key", "")] for row in subset], hovertemplate="%{x}<br>%{y}<br>%{customdata[0]}<extra>%{fullData.name}</extra>"), row=index, col=1)
            seen_kinds.add(kind)
        start, end = hint.get("start_local"), hint.get("end_local")
        if start and end:
            figure.add_vrect(x0=start, x1=end, fillcolor="#0072B2", opacity=0.08, line_width=0, row=index, col=1)
        figure.update_xaxes(title_text="Europe/Amsterdam local time", tickformat="%d %b %H:%M", row=index, col=1)
        panel_scope = next((item for item in hint.get("panels", []) if item.get("panel") == panel), None)
        if panel_scope:
            figure.update_xaxes(range=[panel_scope["start_local"], panel_scope["end_local"]], row=index, col=1)
        figure.update_yaxes(title_text="Component", automargin=True, row=index, col=1)
    if hint.get("start_local") and hint.get("end_local"):
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Warning period (shaded)",
                                    marker={"size": 12, "symbol": "square", "color": "rgba(0,114,178,0.25)"}), row=1, col=1)
    figure = _base(result, figure=figure, height=max(550, len(panels) * 340 + 170))
    figure.update_layout(legend={"font": {"size": 11}})
    return figure


def sensor_chart(result):
    units = list(dict.fromkeys(str(_value(row, "unit", default="Reported unit")) for row in result.data)) or ["Reported unit"]
    figure = make_subplots(rows=len(units), cols=1, shared_xaxes=True, vertical_spacing=min(0.1, 0.4 / len(units)))
    legend_line_counts = []
    for index, unit in enumerate(units, 1):
        rows = [row for row in result.data if str(_value(row, "unit", default="Reported unit")) == unit]
        signals = list(dict.fromkeys((str(_value(row, "signal_id", default="Signal")), row.get("panel")) for row in rows))
        for signal, panel in signals:
            subset = [row for row in rows if str(_value(row, "signal_id", default="Signal")) == signal and row.get("panel") == panel]
            # Sensor names retain unit parentheses while source equipment codes
            # remain hidden. Every legend label is wrapped without truncation.
            name = display_name(_value(subset[0], "signal_label", "display_name_en", "signal_name", default="Sensor reading"))
            wrapped = textwrap.wrap(name, width=40, break_long_words=False, break_on_hyphens=False) or [name]
            if panel != "End":
                legend_line_counts.append(len(wrapped))
            figure.add_trace(go.Scatter(x=[_value(row, "ts_local", default=local_time(row.get("ts_utc"))) for row in subset], y=[_value(row, "value", "v_value", "v_avg") for row in subset], mode="lines", name=name,
                                       legendgroup=signal, showlegend=panel != "End", connectgaps=False,
                                       line={"width": 1.5, "color": system_color(_system(subset[0]))}, hovertemplate="%{x}<br>%{y:,.2f}<extra>%{fullData.name}</extra>"), row=index, col=1)
            figure.data[-1].name = "<br>".join(wrapped)
        figure.update_yaxes(title_text=f"Reading ({unit})", row=index, col=1)
    figure.update_xaxes(title_text="Europe/Amsterdam local time", tickformat="%d %b %H:%M", row=len(units), col=1)
    figure = _base(result, figure=figure, height=max(460, len(units) * 250 + 160))
    if legend_line_counts:
        legend_height = sum(max(legend_line_counts[index:index + 2]) * 16 + 16
                            for index in range(0, len(legend_line_counts), 2))
        plot_height = max(300, len(units) * 250)
        bottom_margin = legend_height + 145
        figure.update_layout(height=plot_height + 100 + bottom_margin,
                             margin={"b": bottom_margin},
                             legend={"orientation": "h", "x": 0, "y": -65 / plot_height,
                                     "xanchor": "left", "yanchor": "top", "entrywidth": 0.48,
                                     "entrywidthmode": "fraction", "maxheight": None,
                                     "font": {"size": 12}, "tracegroupgap": 0})
        for annotation in figure.layout.annotations:
            if str(annotation.text).startswith("Source:"):
                annotation.yshift = -(legend_height + 100)
    if not result.data:
        figure.layout.annotations = tuple(annotation for annotation in figure.layout.annotations if annotation.text != EMPTY_MESSAGE)
        figure.add_annotation(text="These components have no sensor data.", x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False)
    return figure


CHARTS = {"A-C1": warnings_timeline, "A-C2": warning_durations, "A-C3": driver_pareto,
          "A-C4": recovery_curve_chart, "A-C5": incident_timeline, "A-C6": sensor_chart}

timeline = warnings_timeline
durations = warning_durations
pareto = driver_pareto
recovery = recovery_curve_chart
events = incident_timeline
sensors = sensor_chart


def register_charts():
    from ..registry import attach_charts
    for function_id, functions in {
        "warnings_list": (warnings_timeline, warning_durations), "driver_summary": (driver_pareto,),
        "recovery_curve": (recovery_curve_chart,), "incident_events": (incident_timeline,),
        "incident_sensors": (sensor_chart,),
    }.items():
        attach_charts(function_id, *functions)
