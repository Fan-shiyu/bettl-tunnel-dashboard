"""Topic F charts (F-C1 to F-C8), built only from registered analysis results."""
from __future__ import annotations

from datetime import datetime
import math

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..format import fmt_duration
from ..style import current_profile, system_color
from .common import base, profiled

TEXT = "#526174"
SIDE_LEGEND = {"orientation": "v", "x": 1.01, "xanchor": "left", "y": 1, "yanchor": "top", "font": {"size": 11}, "maxheight": 0.95}
TIME_TITLE = "Local time (Europe/Amsterdam)"
MOMENT_STYLE = {"Mains loss": ("#D55E00", "dash"), "Mains back": ("#009E73", "dash"), "Warning start": ("#E69F00", "dot"),
                "Warning end": ("#E69F00", "dot"), "Recovery end": ("#15283D", "dashdot")}
LEGEND_KEY = {"Warning start": "Warning start and end", "Warning end": "Warning start and end"}
LINE_PALETTE = ["#0072B2", "#E69F00", "#CC79A7", "#56B4E9", "#332288", "#882255"]
SIGNAL_PALETTE = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#332288", "#882255", "#117733", "#DDCC77"]
RECOVERY_COLORS = {"automatic": "#56B4E9", "manual": "#D55E00", "not recovered": "#999999"}
KIND_STYLE = {"outage start": ("triangle-down", "#D55E00"), "outage end": ("triangle-up", "#009E73"), "command": ("x", "#15283D"),
              "warning start": ("diamond", "#E69F00"), "warning end": ("diamond-open", "#996600"), "power": ("star", "#CC79A7")}
OTHER_COLOR = "#A8B3C2"


def _x(value):
    return str(value)[:19] if value else None


def _side(figure, right=260):
    figure.update_layout(legend=SIDE_LEGEND, margin={"r": right})
    return figure


def _moment_lines(figure, moments, names=("Mains loss (logbook)", "Mains back (logbook)", "Warning start", "Warning end", "Recovery end"), row=None):
    """Vertical lines for key moments, each named once in the legend."""
    used = set()
    for m in moments:
        key = next((k for k in MOMENT_STYLE if m["moment"].startswith(k)), None)
        if key is None or not any(m["moment"].startswith(n.split(" (")[0]) for n in names):
            continue
        if m["moment"].endswith("(measurements)"):
            continue
        color, dash = MOMENT_STYLE[key]
        kwargs = {"row": row, "col": 1} if row else {}
        figure.add_vline(x=_x(m["time_local"]), line_color=color, line_dash=dash, line_width=2, **kwargs)
        legend = LEGEND_KEY.get(key, key)
        if legend not in used:
            name = legend if key in LEGEND_KEY else f"{key} ({_x(m['time_local'])[11:16]})"
            figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"color": color, "dash": dash, "width": 2}, name=name))
            used.add(legend)


FEED_NAMES = {"EKC001-CU01": "Station supply feed 1", "EKC002-CU01": "Station supply feed 2", "EKC003-CU01": "Station supply feed 3",
              "EKB001-CU01": "400 volt distribution feed 1", "EKB002-CU01": "400 volt distribution feed 2"}


def _feed_name(signal):
    """Plain feed name without equipment codes, for example 'Station supply feed 1, voltage phase L1 (V)'."""
    for code, name in FEED_NAMES.items():
        if code in signal:
            measure = signal.split("), ", 1)[-1] if "), " in signal else signal
            return f"{name}, {measure}"
    return signal


@profiled(timeline=True)
def unavailable_curve_chart(result):
    """F-C1: minute-level stacked area of unavailable components by system, with key moments."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    for system in result.chart_hint.get("systems_order", []):
        rows = [r for r in result.data if r["system"] == system]
        code = rows[0]["system_code"] if rows else ""
        color = OTHER_COLOR if system == "Other" else system_color(code)
        figure.add_trace(go.Scatter(x=[_x(r["time_local"]) for r in rows], y=[r["count"] for r in rows], mode="lines", stackgroup="one",
                                    name=system, line={"width": 0.5, "color": color}, fillcolor=color,
                                    hovertemplate="%{x|%d %b %H:%M}<br>" + system + ": %{y} unavailable<extra></extra>"))
    _moment_lines(figure, result.chart_hint.get("moments", []))
    cascades = result.chart_hint.get("cascades", [])
    if cascades:
        figure.add_trace(go.Scatter(x=[_x(c["start_local"]) for c in cascades], y=[0] * len(cascades), mode="markers", name="Cascade inside one system",
                                    marker={"symbol": "triangle-up", "size": 12, "color": "#000000"},
                                    customdata=[[c["system"], c["components"]] for c in cascades],
                                    hovertemplate="Cascade %{x|%H:%M}<br>%{customdata[0]}: %{customdata[1]} components<extra></extra>"))
    figure = base(result, height=560, figure=figure, bottom=120)
    figure.update_xaxes(title=TIME_TITLE, tickformat="%H:%M<br>%d %b", nticks=10)
    figure.update_yaxes(title="Unavailable components (count)", rangemode="tozero")
    return _side(figure)


def episodes_chart(result):
    """F-C2: time to recovery and components affected per episode; the selected episode highlighted."""
    if not result.data:
        return base(result)
    rows = result.data
    labels = [f"{r['episode'][:10]} {r['episode'][11:13]}:{r['episode'][13:]}" for r in rows]
    figure = make_subplots(rows=1, cols=2, subplot_titles=["Time to recovery (hours)", "Components affected (count)"], horizontal_spacing=0.18)
    colors = ["#D55E00" if r["selected"] else "#56B4E9" for r in rows]
    figure.add_trace(go.Bar(orientation="h", y=labels, x=[(r["time_to_recovery_s"] or 0) / 3600 for r in rows], marker_color=colors, showlegend=False,
                            text=[fmt_duration(r["time_to_recovery_s"]) if r["time_to_recovery_s"] else "not reached" for r in rows], textposition="outside",
                            cliponaxis=False, hovertemplate="%{y}<br>time to recovery %{text}<extra></extra>"), row=1, col=1)
    figure.add_trace(go.Bar(orientation="h", y=labels, x=[r["components"] for r in rows], marker_color=colors, showlegend=False,
                            text=[str(r["components"]) for r in rows], textposition="outside", cliponaxis=False,
                            hovertemplate="%{y}<br>%{x} components<extra></extra>"), row=1, col=2)
    figure.add_trace(go.Bar(x=[None], y=[None], marker_color="#D55E00", name="Selected episode"))
    figure.add_trace(go.Bar(x=[None], y=[None], marker_color="#56B4E9", name="Other episodes"))
    selected = next((r for r in rows if r["selected"]), None)
    ranked = sorted(rows, key=lambda r: -(r["time_to_recovery_s"] or 0))
    title = "How this event compares"
    if selected and len(rows) > 1:
        place = ranked.index(selected) + 1
        title += f": recovery {'the longest' if place == 1 else f'number {place}'} of {len(rows)} episodes, {selected['components']} components affected"
    figure = base(result, title=title, height=max(380, 70 * len(rows) + 240), figure=figure, bottom=110)
    longest = max((r["time_to_recovery_s"] or 0) / 3600 for r in rows)
    figure.update_xaxes(title="Hours", range=[0, longest * 1.35 + 0.5], row=1, col=1)
    figure.update_xaxes(title="Components", range=[0, max(r["components"] for r in rows) * 1.25 + 1], row=1, col=2)
    figure.update_yaxes(title="Episode start (local)", type="category", row=1, col=1)
    figure.update_yaxes(showticklabels=False, type="category", row=1, col=2)
    return _side(figure, 170)


def sequence_chart(result):
    """F-C3: swimlanes per system with outage starts and ends, commands, warnings and power moments."""
    if not result.data:
        return base(result)
    lanes = result.chart_hint.get("lanes", [])
    figure = go.Figure()
    for kind, (symbol, color) in KIND_STYLE.items():
        rows = [r for r in result.data if r["kind"] == kind]
        if not rows:
            continue
        figure.add_trace(go.Scatter(x=[_x(r["time_local"]) for r in rows], y=[r["system"] for r in rows], mode="markers",
                                    name={"outage start": "Outage starts", "outage end": "Outage ends (recovery type is a hypothesis)",
                                          "command": "Command, acknowledgement or reset", "warning start": "Warning starts",
                                          "warning end": "Warning ends", "power": "Power moment"}[kind],
                                    marker={"symbol": symbol, "size": 9 if kind != "power" else 13, "color": color, "opacity": 0.8,
                                            "line": {"width": 1, "color": color}},
                                    customdata=[[r["detail"]] for r in rows], hovertemplate="%{x|%d %b %H:%M:%S}<br>%{customdata[0]}<extra></extra>"))
    for i, c in enumerate(c for c in result.chart_hint.get("cascades", []) if not c["in_mass_event"]):
        figure.add_annotation(x=_x(c["start_local"]), y=1.0, yref="paper", yanchor="bottom", text=f"Cascade {c['start_local'][11:16]} ({c['components']} components)",
                              showarrow=False, yshift=4 + 14 * (i % 2), font={"size": 10, "color": "#882255"}, bgcolor="rgba(0,0,0,0)")
        figure.add_vline(x=_x(c["start_local"]), line_color="#882255", line_dash="dot", line_width=1)
    title = "Sequence of events"
    cas = [c for c in result.chart_hint.get("cascades", []) if not c["in_mass_event"]]
    if cas:
        title += ": " + ", ".join(f"{c['system'].lower()} cascade at {c['start_local'][11:16]}" for c in cas[:2])
    figure = base(result, title=title, height=max(480, 30 * len(lanes) + 240), figure=figure, bottom=110)
    figure.update_xaxes(title=TIME_TITLE, tickformat="%H:%M<br>%d %b")
    figure.update_yaxes(title="System", categoryorder="array", categoryarray=lanes[::-1], automargin=True)
    return _side(figure, 300)


@profiled(timeline=True)
def power_chart(result):
    """F-C4: feed measurements (voltage, frequency, power), one subplot per unit, with logbook moments."""
    series = [r for r in result.data if r["kind"] == "series"]
    if not series:
        return base(result, title="Power supply during the event: no measurements in this window")
    units = list(dict.fromkeys(r["unit"] for r in series))
    figure = make_subplots(rows=len(units), cols=1, shared_xaxes=True, vertical_spacing=0.08,
                           subplot_titles=[{"V": "Voltage (V)", "Hz": "Frequency (Hz)", "kW": "Active power (kW)"}.get(u, u) for u in units])
    palette = LINE_PALETTE
    signals = list(dict.fromkeys(r["signal"] for r in series))
    for row_index, unit in enumerate(units, 1):
        for i, signal in enumerate(s for s in signals if any(r["signal"] == s and r["unit"] == unit for r in series)):
            rows = [r for r in series if r["signal"] == signal]
            short = _feed_name(signal)
            figure.add_trace(go.Scatter(x=[_x(r["time_local"]) for r in rows], y=[r["value"] for r in rows], mode="lines", name=short,
                                        line={"color": palette[signals.index(signal) % len(palette)], "width": max(1.2, 4 - 1.2 * i),
                                              "dash": ("solid", "dash", "dot", "dashdot")[i % 4]},
                                        hovertemplate="%{x|%d %b %H:%M}<br>" + short + ": %{y:.1f} " + unit + "<extra></extra>"), row=row_index, col=1)
        figure.update_yaxes(title=unit, row=row_index, col=1)
    moments = [r for r in result.data if r["kind"] == "moment"]
    for row_index in range(1, len(units) + 1):
        for m in moments:
            for key, color in (("Mains loss (logbook)", "#D55E00"), ("Mains back (logbook)", "#009E73")):
                if m["moment"] == key:
                    figure.add_vline(x=_x(m["time_local"]), line_color=color, line_dash="dash", line_width=1.5, row=row_index, col=1)
    for key, color in (("Mains loss (logbook)", "#D55E00"), ("Mains back (logbook)", "#009E73")):
        m = next((m for m in moments if m["moment"] == key), None)
        if m:
            figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"color": color, "dash": "dash"}, name=f"{key} {_x(m['time_local'])[11:16]}"))
    figure = base(result, height=260 * len(units) + 260, figure=figure, bottom=150)
    figure.update_layout(margin={"t": figure.layout.margin.t + 30})
    if current_profile() != "production":  # production shows this caveat behind the info icon instead
        figure.add_annotation(text="UPS battery charge reads 0 throughout the data and battery runtime is a placeholder value, so both are left out.",
                              x=0, y=0, xref="paper", yref="paper", xanchor="left", yanchor="top", yshift=-88, showarrow=False, font={"size": 10, "color": TEXT})
    figure.update_xaxes(tickformat="%H:%M<br>%d %b")
    figure.update_xaxes(title=TIME_TITLE, row=len(units), col=1)
    return _side(figure, 300)


def headroom_chart(result):
    """F-C5: step lines of headroom per rule group over the event window."""
    if not result.data:
        return base(result)
    palette = {"RG-1": "#0072B2", "RG-2": "#D55E00", "RG-3": "#009E73", "RG-5a": "#CC79A7", "RG-5b": "#E69F00", "RG-6": "#56B4E9", "RG-4": "#332288"}
    figure = go.Figure()
    for group in dict.fromkeys(r["rule_group"] for r in result.data):
        rows = [r for r in result.data if r["rule_group"] == group]
        xs, ys = [], []
        for r in rows:
            xs += [_x(r["start_local"]), _x(r["end_local"])]
            ys += [r["headroom"], r["headroom"]]
        figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"shape": "hv", "width": 2, "color": palette.get(group, TEXT)},
                                    name=f"{rows[0]['rule_group_label']} ({group})", hovertemplate="%{x|%d %b %H:%M}<br>headroom %{y}<extra></extra>"))
    figure.add_hline(y=0, line_dash="dash", line_color="#15283D")
    figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"dash": "dash", "color": "#15283D"}, name="0: rule condition met"))
    figure = base(result, height=520, figure=figure, bottom=110)
    figure.update_xaxes(title=TIME_TITLE, tickformat="%H:%M<br>%d %b")
    figure.update_yaxes(title="Headroom (further failures before a warning)")
    return _side(figure, 300)


@profiled(timeline=False)
def recovery_chart(result):
    """F-C6: recovery duration per component by system on a log axis, coloured by recovery type (hypothesis)."""
    rows = [r for r in result.data if r["kind"] == "component"]
    if not rows:
        return base(result)
    order = [r["system"] for r in result.data if r["kind"] == "system"]
    figure = go.Figure()
    for kind, color in RECOVERY_COLORS.items():
        subset = [r for r in rows if r["recovery_type"] == kind]
        if not subset:
            continue
        figure.add_trace(go.Box(x=[max(r["duration_s"], 1) / 3600 for r in subset], y=[r["system"] for r in subset], orientation="h", boxpoints="all",
                                jitter=0.4, pointpos=0, fillcolor="rgba(0,0,0,0)", line={"color": "rgba(0,0,0,0)"},
                                marker={"color": color, "size": 6, "opacity": 0.8}, name=f"{kind.capitalize()} recovery (hypothesis)",
                                customdata=[[r["component"], fmt_duration(r["duration_s"])] for r in subset],
                                hovertemplate="%{customdata[0]}<br>%{customdata[1]}<extra></extra>"))
    figure = base(result, height=max(460, 28 * len(order) + 240), figure=figure, bottom=110)
    figure.update_layout(boxmode="overlay")
    ticks = [1 / 3600, 1 / 60, 0.1, 1, 6, 24, 24 * 7, 24 * 40]
    figure.update_xaxes(type="log", title="Recovery duration (logarithmic axis, from seconds to weeks)", tickvals=ticks,
                        ticktext=["1 s", "1 min", "6 min", "1 h", "6 h", "1 d", "7 d", "40 d"], tickangle=0)
    hours = [max(r["duration_s"], 1) / 3600 for r in rows]
    if current_profile() == "production" and sum(min(hours) <= t <= max(hours) for t in ticks) < 2:
        # All recoveries fall between two ticks (for example the 23 August event): widen the axis to the neighbouring ticks.
        low = max([t for t in ticks if t <= min(hours)] or ticks[:1])
        high = min([t for t in ticks if t >= max(hours)] or ticks[-1:])
        figure.update_xaxes(range=[math.log10(low) - 0.15, math.log10(high) + 0.15])
    figure.update_yaxes(title="System", categoryorder="array", categoryarray=order[::-1], automargin=True)
    return _side(figure, 280)


def system_detail_chart(result):
    """F-C7: outage bars of the chosen system's components above their measurements."""
    outages = [r for r in result.data if r["kind"] == "outage"]
    series = [r for r in result.data if r["kind"] == "series"]
    if not outages:
        return base(result)
    comps = sorted({r["component"] for r in outages}, key=lambda c: (c.split()[0:2], int(c.split()[-1]) if c.split()[-1].isdigit() else 0, c))
    figure = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.62, 0.38], vertical_spacing=0.08,
                           subplot_titles=["Component outages", "Measurements"])
    for kind, color in RECOVERY_COLORS.items():
        rows = [r for r in outages if r["recovery_type"] == kind]
        if not rows:
            continue
        widths = [(datetime.fromisoformat(_x(r["end_local"])) - datetime.fromisoformat(_x(r["start_local"]))).total_seconds() * 1000 for r in rows]
        figure.add_trace(go.Bar(orientation="h", y=[r["component"] for r in rows], base=[_x(r["start_local"]) for r in rows], x=[max(w, 60000) for w in widths],
                                marker_color=color, name=f"Outage, {kind} recovery (hypothesis)", width=0.7,
                                hovertemplate="%{y}<br>%{base|%d %b %H:%M}<extra></extra>"), row=1, col=1)
    palette = SIGNAL_PALETTE
    for i, signal in enumerate(dict.fromkeys(r["signal"] for r in series)):
        rows = [r for r in series if r["signal"] == signal]
        figure.add_trace(go.Scatter(x=[_x(r["time_local"]) for r in rows], y=[r["value"] for r in rows], mode="lines", name=signal,
                                    line={"color": palette[i % len(palette)], "width": 1.2}), row=2, col=1)
    figure = base(result, height=max(620, 18 * len(comps) + 420), figure=figure, bottom=110)
    figure.update_layout(barmode="overlay", margin={"t": figure.layout.margin.t + 26})
    figure.update_yaxes(title="Component", categoryorder="array", categoryarray=comps[::-1], automargin=True, tickmode="array", tickvals=comps,
                        tickfont={"size": 10}, row=1, col=1)
    units = sorted({r["unit"] for r in series})
    figure.update_yaxes(title=(f"Measured value ({units[0]})" if len(units) == 1 else "Measured value (units in the legend)"), row=2, col=1)
    figure.update_xaxes(type="date", tickformat="%H:%M<br>%d %b")
    figure.update_xaxes(title=TIME_TITLE, row=2, col=1)
    if not series:
        figure.add_annotation(text="No varying measurements for these components in this window", x=0.5, y=0.17, xref="paper", yref="paper",
                              showarrow=False, font={"size": 12, "color": TEXT})
    return _side(figure, 320)


def still_out_chart(result):
    """F-C8: components still unavailable at the chosen time, coloured by system."""
    rows = [r for r in result.data if r["kind"] == "still_out"][::-1]
    if not rows:
        return base(result)
    figure = go.Figure()
    for system in dict.fromkeys(r["system"] for r in rows):
        subset = [r for r in rows if r["system"] == system]
        figure.add_trace(go.Bar(orientation="h", y=[r["component"] for r in subset], x=[r["days"] for r in subset], name=system,
                                marker_color=system_color(subset[0]["system_code"]), text=[f"{r['days']:.1f} d" for r in subset],
                                textposition="outside", cliponaxis=False, hovertemplate="%{y}<br>%{x:.1f} days unavailable<extra></extra>"))
    figure = base(result, height=max(380, 34 * len(rows) + 240), figure=figure, bottom=110)
    figure.update_xaxes(title="Days unavailable (from outage start to end or to the end of the data)", range=[0, max(r["days"] for r in rows) * 1.2])
    figure.update_yaxes(title="Component", categoryorder="array", categoryarray=[r["component"] for r in rows], automargin=True)
    return _side(figure, 220)


CHARTS = {"F-C1": unavailable_curve_chart, "F-C2": episodes_chart, "F-C3": sequence_chart, "F-C4": power_chart, "F-C5": headroom_chart,
          "F-C6": recovery_chart, "F-C7": system_detail_chart, "F-C8": still_out_chart}


def register_charts():
    from ..registry import attach_charts
    attach_charts("event_unavailable_curve", unavailable_curve_chart)
    attach_charts("event_episodes", episodes_chart)
    attach_charts("event_sequence", sequence_chart)
    attach_charts("event_power", power_chart)
    attach_charts("event_headroom", headroom_chart)
    attach_charts("event_recovery", recovery_chart)
    attach_charts("event_system_detail", system_detail_chart)
    attach_charts("event_still_out", still_out_chart)
