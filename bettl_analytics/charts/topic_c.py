"""Topic C charts (C-C1 to C-C9), built only from registered analysis results."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
import math

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..format import fmt_duration, fmt_number
from ..style import current_profile, system_color
from .common import base, profiled

OTHER_COLOR = "#A8B3C2"
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = {6: "Jun", 7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct"}
SIDE_LEGEND = {"orientation": "v", "x": 1.01, "xanchor": "left", "y": 1, "yanchor": "top", "maxheight": 0.95, "font": {"size": 11}}


def _x(value):
    return str(value)[:19] if value else None


def _side(figure):
    figure.update_layout(legend=SIDE_LEGEND, margin={"r": 240})
    return figure


def failure_weekly_chart(result):
    """C-C1: weekly failures stacked by system (top 8 plus Other), go-live and mass events marked."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    order = result.chart_hint.get("systems_order") or sorted({r["system"] for r in result.data})
    for system in order:
        rows = [r for r in result.data if r["system"] == system]
        if not rows:
            continue
        code = rows[0]["system_code"]
        figure.add_trace(go.Bar(x=[r["week_start"] for r in rows], y=[r["failures"] for r in rows], name=system,
                                marker_color=OTHER_COLOR if system == "Other" else system_color(code),
                                hovertemplate="Week of %{x|%d %b}<br>" + system + ": %{y} failures<extra></extra>"))
    weeks = sorted({r["week_start"] for r in result.data})
    go_live = result.chart_hint.get("go_live")
    if go_live and weeks and weeks[0] <= go_live:
        figure.add_vline(x=go_live, line_dash="dash", line_color="#526174")
        figure.add_annotation(x=go_live, y=1.02, yref="paper", text="Go-live 8 June", showarrow=False, xanchor="left", font={"size": 11, "color": "#526174"})
    mass = result.chart_hint.get("mass_events", [])
    if mass:
        weekly_total = {}
        for r in result.data:
            weekly_total[r["week_start"]] = weekly_total.get(r["week_start"], 0) + r["failures"]
        peak = max(weekly_total.values()) if weekly_total else 1
        per_week = defaultdict(list)
        for w in mass:
            moment = datetime.fromisoformat(_x(w["start_local"]))
            monday = (moment - timedelta(days=moment.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
            per_week[monday].append(moment.strftime("%d %b %H:%M"))
        weeks_marked = sorted(per_week)
        figure.add_trace(go.Scatter(x=[m + timedelta(days=3.5) for m in weeks_marked], y=[peak * 1.08] * len(weeks_marked), mode="markers+text",
                                    name="System-wide events in the week (marker above the bars, count shown)",
                                    marker={"symbol": "triangle-down", "size": 11, "color": "#15283D"},
                                    text=[str(len(per_week[m])) if len(per_week[m]) > 1 else "" for m in weeks_marked], textposition="top center",
                                    textfont={"size": 11, "color": "#15283D"},
                                    customdata=[", ".join(per_week[m]) for m in weeks_marked],
                                    hovertemplate="System-wide events in the week: %{customdata}<extra></extra>"))
        figure.update_yaxes(range=[0, peak * 1.22])
    figure = base(result, height=560, figure=figure, bottom=110)
    figure.update_layout(barmode="stack", bargap=0.15)
    _side(figure)
    figure.update_xaxes(title="Week starting (local date, Europe/Amsterdam)", tickformat="%d %b")
    figure.update_yaxes(title="Failures (count per week)")
    if not mass:
        figure.update_yaxes(rangemode="tozero")
    return figure


QUADRANTS = (("Frequent and costly", 1, 1), ("Rare but costly", 0, 1), ("Frequent, low impact", 1, 0), ("Rare and low impact", 0, 0))


@profiled(timeline=False)
def frequency_impact_chart(result):
    """C-C2: frequency against impact on log axes, zero strip, median lines and labelled quadrants."""
    if not result.data:
        return base(result)
    hint = result.chart_hint
    positive_y = [r["y"] for r in result.data if r["y"] > 0]
    strip = (min(positive_y) / 4) if positive_y else 0.1
    figure = go.Figure()
    seen = set()
    for row in sorted(result.data, key=lambda r: r["system"]):
        y = row["y"] if row["y"] > 0 else strip
        size = 10 + 6 * math.sqrt(max(row["components"], 1)) if hint.get("level") == "system" else 10
        figure.add_trace(go.Scatter(x=[row["x"]], y=[y], mode="markers",
                                    name=row["system"], legendgroup=row["system"], showlegend=row["system"] not in seen,
                                    marker={"size": size, "color": system_color(row["system_code"]), "opacity": 0.85, "line": {"color": "#15283D", "width": 0.5}},
                                    customdata=[[row["label"], fmt_number(row["x"]), fmt_number(row["y"]), row["components"]]],
                                    hovertemplate="%{customdata[0]}<br>x: %{customdata[1]}<br>impact: %{customdata[2]}<br>components: %{customdata[3]}<extra></extra>"))
        seen.add(row["system"])
    if hint.get("median_x"):
        figure.add_vline(x=hint["median_x"], line_dash="dash", line_color="#8A95A5")
    if hint.get("median_y"):
        figure.add_hline(y=max(hint["median_y"], strip), line_dash="dash", line_color="#8A95A5")
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"dash": "dash", "color": "#8A95A5"}, name="Median (dashed lines)"))
    has_zero = len(positive_y) < len(result.data)
    if has_zero:
        figure.add_hrect(y0=strip / 1.6, y1=strip * 1.6, fillcolor="rgba(168,179,194,0.18)", line_width=0)
    # Quadrant names sit just above the plot (top row) and just above the zero strip (bottom row), clear of the points.
    for label, right, top in QUADRANTS:
        figure.add_annotation(x=0.995 if right else 0.005, y=1.0 if top else 0.0, xref="paper", yref="paper", text=label, showarrow=False,
                              xanchor="right" if right else "left", yanchor="bottom" if top else "top", yshift=2 if top else -26,
                              font={"size": 11, "color": "#526174"})
    figure = base(result, height=800, figure=figure, bottom=290)
    figure.update_layout(legend={"orientation": "h", "x": 0, "xanchor": "left", "y": -0.16, "yanchor": "top", "font": {"size": 11}, "itemwidth": 40, "maxheight": 0.4})
    low = max(-2, math.floor(math.log10(strip * 3)) if has_zero else math.floor(math.log10(min(positive_y or [1]))))  # labels from 0.01 up
    high = math.ceil(math.log10(max(positive_y or [1])))
    decades = [10.0 ** d for d in range(low, high + 1)]
    tickvals = ([strip] if has_zero else []) + [d for d in decades if not has_zero or d >= strip * 3]
    ticktext = (["none (0)"] if has_zero else []) + [fmt_number(d) for d in decades if not has_zero or d >= strip * 3]
    xmax = max([r["x"] for r in result.data if r["x"] > 0] or [1])
    xmin = min([r["x"] for r in result.data if r["x"] > 0] or [1])
    xticks = [10.0 ** d for d in range(math.floor(math.log10(xmin)), math.ceil(math.log10(xmax)) + 1)]
    # CP-11b: pad both log axes so no bubble is clipped at the plot edge.
    figure.update_xaxes(type="log", title=hint.get("x_title", "Failures (count)"), tickvals=xticks, ticktext=[fmt_number(t) for t in xticks],
                        range=[math.log10(xmin) - 0.3, math.log10(xmax) + 0.3])
    # One bubble radius below the none strip (largest bubbles are about 60 px on a plot of about 450 px).
    ylow = math.log10(strip) - 0.9 if has_zero else math.log10(min(positive_y or [1])) - 0.5
    figure.update_yaxes(type="log", title=hint.get("y_title", "Impact"), tickvals=tickvals, ticktext=ticktext,
                        range=[ylow, math.log10(max(positive_y or [1])) + 0.4])
    # CP-11c: a size note for the bubbles.
    size_note = ("Bubble size: number of components in the system (larger bubble, more components)" if hint.get("level") == "system"
                 else "All points have the same size (one component each)")
    if current_profile() == "production":
        figure.update_traces(cliponaxis=False, selector={"type": "scatter"})
        # U5: the quadrant labels sit in the margins outside the plot area, and the axes leave a bubble radius of headroom on every
        # side, so no bubble can reach a corner label; no empty band below the chart.
        figure.update_yaxes(range=[ylow, math.log10(max(positive_y or [1])) + 1.4])
        figure.update_xaxes(range=[math.log10(xmin) - 0.35, math.log10(xmax) + 0.4])
        for annotation in figure.layout.annotations:
            if annotation.text in {label for label, _, _ in QUADRANTS}:
                annotation.yshift = 4 if annotation.y == 1.0 else -30
        figure.update_layout(margin={"b": 80})
    if current_profile() != "production":  # production explains the bubble size behind the info icon
        figure.add_annotation(text=size_note, x=1, y=0, xref="paper", yref="paper", xanchor="right", yanchor="top", yshift=-252,
                              showarrow=False, font={"size": 10, "color": "#526174"})
    return figure


def repeat_offenders_chart(result):
    """C-C3: top 20 excess failures (observed minus expected), coloured by system, significant ones marked."""
    rows = [r for r in result.data if r["excess"] > 0][:20]
    if not rows:
        return base(result)
    rows = rows[::-1]
    figure = go.Figure()
    seen = set()
    for row in rows:
        figure.add_trace(go.Bar(orientation="h", y=[row["component"]], x=[row["excess"]], name=row["system"], legendgroup=row["system"],
                                showlegend=row["system"] not in seen,
                                marker={"color": system_color(row["system_code"]), "line": {"color": "#15283D" if row["flag"] else "rgba(0,0,0,0)", "width": 2}},
                                text=[f"{row['observed']} / {fmt_number(row['expected'])}" + (" (significant)" if row["flag"] else "")],
                                textposition="outside", cliponaxis=False,
                                customdata=[[row["observed"], fmt_number(row["expected"]), fmt_number(row["q"]) if row["q"] is not None else "n/a", row["object_key"]]],
                                hovertemplate="%{y}<br>observed %{customdata[0]}, expected %{customdata[1]}<br>q = %{customdata[2]}<br>%{customdata[3]}<extra></extra>"))
        seen.add(row["system"])
    figure.add_trace(go.Bar(x=[None], y=[None], orientation="h", name="Significant (dark outline)",
                            marker={"color": "rgba(0,0,0,0)", "line": {"color": "#15283D", "width": 2}}))
    figure = base(result, height=max(520, 30 * len(rows) + 220), figure=figure, bottom=110)
    _side(figure)
    figure.update_layout(barmode="overlay")
    # Room on the right so the longest bar's "observed / expected" label never touches the legend.
    figure.update_xaxes(title="Excess failures (observed minus expected, count); label: observed / expected",
                        range=[0, max(r["excess"] for r in rows) * 1.5])
    figure.update_yaxes(title="Component", categoryorder="array", categoryarray=[r["component"] for r in rows], automargin=True)
    return figure


@profiled(timeline=False)
def failure_heatmap_chart(result):
    """C-C4: hour of day by weekday, average failures per week."""
    if not result.data:
        return base(result)
    z = [[0.0] * 24 for _ in range(7)]
    for row in result.data:
        z[row["weekday"]][row["hour"]] = row["failures_per_week"]
    figure = go.Figure(go.Heatmap(z=z, x=[f"{h:02d}" for h in range(24)], y=WEEKDAYS, colorscale="Blues",
                                  colorbar={"title": {"text": "Failures per week"}, "thickness": 12},
                                  hovertemplate="%{y} %{x}:00<br>%{z:.2f} failures per week<extra></extra>"))
    figure = base(result, height=480, figure=figure)
    figure.update_xaxes(title="Hour of day (local time, Europe/Amsterdam)")
    figure.update_yaxes(title="Weekday", autorange="reversed")
    return figure


def failure_trends_chart(result):
    """C-C5: monthly failure rate per system with the fitted Poisson trend and its label."""
    if not result.data:
        return base(result)
    systems = list(dict.fromkeys(r["system"] for r in result.data))
    cols = 3
    rows_n = math.ceil(len(systems) / cols)
    labels = {r["system"]: r["trend"] for r in result.data}
    figure = make_subplots(rows=rows_n, cols=cols, subplot_titles=[f"{s} ({labels[s]})" for s in systems], vertical_spacing=0.14, horizontal_spacing=0.07)
    for index, system in enumerate(systems):
        row, col = index // cols + 1, index % cols + 1
        items = [r for r in result.data if r["system"] == system]
        code = items[0]["system_code"]
        figure.add_trace(go.Bar(x=[MONTHS[r["month"]] for r in items], y=[r["rate_30d"] for r in items], marker_color=system_color(code),
                                name="Monthly rate", showlegend=index == 0, legendgroup="rate",
                                hovertemplate="%{x}: %{y:.1f} failures per 30 days<extra>" + system + "</extra>"), row=row, col=col)
        if items[0]["fitted_30d"] is not None:
            figure.add_trace(go.Scatter(x=[MONTHS[r["month"]] for r in items], y=[r["fitted_30d"] for r in items], mode="lines",
                                        line={"color": "#15283D", "dash": "dot"}, name="Fitted trend (Poisson)", showlegend=index == 0,
                                        legendgroup="fit", hoverinfo="skip"), row=row, col=col)
        figure.update_yaxes(title_text="Failures per 30 days" if col == 1 else None, rangemode="tozero", row=row, col=col)
    figure = base(result, height=260 * rows_n + 220, figure=figure)
    for annotation in figure.layout.annotations:
        if annotation.text and annotation.text.endswith(")") and "(" in annotation.text:
            annotation.font = {"size": 11}
    figure.update_xaxes(title_text="Month (2026)", row=rows_n, col=1)
    return figure


def traffic_chart(result):
    """C-C6: daily failures against daily train passages, strike day highlighted."""
    if not result.data:
        return base(result)
    daily = defaultdict(lambda: [0, 0])
    for row in result.data:
        day = str(row["hour_local"])[:10]
        daily[day][0] += row["failures"]
        daily[day][1] += row["trains"]
    days = sorted(daily)
    figure = make_subplots(specs=[[{"secondary_y": True}]])
    figure.add_trace(go.Bar(x=days, y=[daily[d][1] for d in days], name="Train passages (distinct train numbers)", marker_color="#B7D7E8",
                            hovertemplate="%{x}: %{y} passages<extra></extra>"), secondary_y=False)
    figure.add_trace(go.Scatter(x=days, y=[daily[d][0] for d in days], name="Failures", mode="lines", line={"color": "#D55E00", "width": 2},
                                hovertemplate="%{x}: %{y} failures<extra></extra>"), secondary_y=True)
    strike = result.chart_hint.get("strike")
    if strike in daily:
        figure.add_vrect(x0=f"{strike}T00:00:00", x1=f"{strike}T23:59:59", fillcolor="rgba(230,159,0,0.25)", line_width=0)
        figure.add_annotation(x=strike, y=1.02, yref="paper", text="Strike 9 September", showarrow=False, font={"size": 11, "color": "#8A5A00"})
    figure = base(result, height=520, figure=figure)
    figure.update_xaxes(title="Local date (Europe/Amsterdam)", tickformat="%d %b")
    figure.update_yaxes(title_text="Train passages (count per day)", secondary_y=False, rangemode="tozero")
    figure.update_yaxes(title_text="Failures (count per day)", secondary_y=True, rangemode="tozero", showgrid=False, tickformat=",d", nticks=6)
    return figure


TRACKS = ["System-wide events", "Warnings", "Outage chain", "Outage segments", "Relapses", "Failures"]


def component_history_chart(result):
    """C-C7: component timeline with failures, outage segments and chains, relapses, warnings and mass events."""
    if not result.data:
        return base(result)
    figure = go.Figure()

    def bars(kind, track, color, name):
        rows = [r for r in result.data if r["kind"] == kind and r["end_local"]]
        if not rows:
            return
        starts = [_x(r["start_local"]) for r in rows]
        widths = [(datetime.fromisoformat(_x(r["end_local"])) - datetime.fromisoformat(_x(r["start_local"]))).total_seconds() * 1000 for r in rows]
        figure.add_trace(go.Bar(orientation="h", y=[track] * len(rows), base=starts, x=[max(w, 60000) for w in widths], marker_color=color, name=name,
                                customdata=[[r["label"]] for r in rows], hovertemplate="%{base|%d %b %H:%M}<br>%{customdata[0]}<extra>" + name + "</extra>"))

    bars("mass_event", "System-wide events", "rgba(82,97,116,0.55)", "System-wide event")
    bars("warning", "Warnings", "#E69F00", "Warning triggered by this component")
    bars("chain", "Outage chain", "#0072B2", "Outage chain")
    bars("segment", "Outage segments", "#56B4E9", "Outage segment")
    bars("scheduled", "Outage segments", "#DDCC77", "Scheduled outage (planned switch-off, not counted)")
    bars("flapping", "Outage segments", "#CC6677", "Flapping outage (on and off within hours)")
    for kind, track, symbol, color, name in (("relapse", "Relapses", "triangle-up", "#C0392B", "Relapse (repair did not hold)"),
                                             ("failure", "Failures", "line-ns-open", "#15283D", "Failure")):
        rows = [r for r in result.data if r["kind"] == kind]
        if rows:
            figure.add_trace(go.Scatter(x=[_x(r["start_local"]) for r in rows], y=[track] * len(rows), mode="markers", name=name,
                                        marker={"symbol": symbol, "size": 12, "color": color, "line": {"width": 2, "color": color}},
                                        customdata=[[r["label"]] for r in rows], hovertemplate="%{x|%d %b %H:%M}<br>%{customdata[0]}<extra>" + name + "</extra>"))
    figure = base(result, height=470, figure=figure, bottom=110)
    figure.update_layout(barmode="overlay")
    _side(figure)
    figure.update_xaxes(type="date", title="Local time (Europe/Amsterdam)", tickformat="%d %b",
                        range=[f"{result.provenance['filters']['date_from']}T00:00:00", f"{result.provenance['filters']['date_to']}T23:59:59"])
    figure.update_yaxes(title="Event type", categoryorder="array", categoryarray=TRACKS, automargin=True)
    return figure


def rising_rate_chart(result):
    """C-C8: rate ratio with 95% confidence interval for flagged components."""
    if not result.data:
        return base(result)
    rows = result.data[::-1]
    figure = go.Figure(go.Bar(orientation="h", y=[r["component"] for r in rows], x=[r["rate_ratio"] for r in rows],
                              showlegend=False, marker_color=[system_color(r["system_code"]) for r in rows],
                              error_x={"type": "data", "symmetric": False,
                                       "array": [(r["ci_high"] - r["rate_ratio"]) if r["ci_high"] else 0 for r in rows],
                                       "arrayminus": [(r["rate_ratio"] - r["ci_low"]) if r["ci_low"] is not None else 0 for r in rows]},
                              customdata=[[r["recent"], fmt_number(r["baseline_rate_28d"]), fmt_number(r["p"])] for r in rows],
                              hovertemplate="%{y}<br>ratio %{x:.1f}<br>%{customdata[0]} failures in 28 days (earlier %{customdata[1]})<br>p = %{customdata[2]}<extra></extra>"))
    figure.add_vline(x=2, line_dash="dash", line_color="#526174")
    # DP-3: the line is labelled in the legend, so no label can touch the line, a bar or the subtitle.
    figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"dash": "dash", "color": "#526174"}, name="Flag at ratio 2 (proposal)"))
    figure = base(result, height=max(420, 34 * len(rows) + 240), figure=figure)
    figure.update_xaxes(title="Rate ratio: last 28 days against the earlier rate (with 95% interval)", rangemode="tozero")
    figure.update_yaxes(title="Component", automargin=True)
    _side(figure)
    return figure


@profiled(timeline=False)
def priority_chart(result):
    """C-C9: the three score parts for the top 15 components."""
    rows = result.data[:15][::-1]
    if not rows:
        return base(result)
    figure = go.Figure()
    labels = result.chart_hint.get("part_labels", {})
    for key, name, color in (("part_rate", "Failure rate", "#0072B2"), ("part_impact", "Unavailable days", "#E69F00"),
                             ("part_margin", labels.get("part_margin", "Safety margin consumed"),
                              "#882255" if "part_margin" in labels else "#CC79A7"), ("part_rule", "Rule relevance", "#009E73")):
        figure.add_trace(go.Bar(orientation="h", y=[f"{r['rank']}. {r['component']}" for r in rows], x=[r[key] for r in rows], name=name, marker_color=color,
                                hovertemplate="%{y}<br>" + name + ": %{x:.2f}<extra></extra>"))
    repeat = set(result.chart_hint.get("repeat_offenders") or [])
    marked = [r for r in rows if r["object_key"] in repeat]
    if marked:
        figure.add_trace(go.Scatter(x=[r["score"] + 0.03 for r in marked], y=[f"{r['rank']}. {r['component']}" for r in marked], mode="markers",
                                    marker={"symbol": "star", "size": 12, "color": "#332288"}, name="Repeat offender" if current_profile() == "production" else "Repeat offender (fails more often than expected)",
                                    hovertemplate="%{y}: repeat offender<extra></extra>"))
    figure = base(result, height=max(520, 30 * len(rows) + 240), figure=figure)
    figure.update_layout(barmode="stack")
    figure.update_xaxes(title="Priority score (0 to 1; sum of four parts, each a quarter of a percentile rank)", range=[0, 1])
    figure.update_yaxes(title="Component (rank)", automargin=True)
    return figure


CHARTS = {"C-C1": failure_weekly_chart, "C-C2": frequency_impact_chart, "C-C3": repeat_offenders_chart, "C-C4": failure_heatmap_chart,
          "C-C5": failure_trends_chart, "C-C6": traffic_chart, "C-C7": component_history_chart, "C-C8": rising_rate_chart, "C-C9": priority_chart}


def register_charts():
    from ..registry import attach_charts
    for function_id, function in {"failure_weekly": failure_weekly_chart, "frequency_impact": frequency_impact_chart,
                                  "repeat_offenders": repeat_offenders_chart, "failure_heatmap": failure_heatmap_chart,
                                  "failure_trends": failure_trends_chart, "traffic_context": traffic_chart,
                                  "component_history": component_history_chart, "rising_rate": rising_rate_chart,
                                  "priority_ranking": priority_chart}.items():
        attach_charts(function_id, function)
