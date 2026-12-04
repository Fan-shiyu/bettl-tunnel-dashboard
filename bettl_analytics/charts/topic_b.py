"""Topic B charts (B-C1 to B-C9), built only from registered analysis results."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import math

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..format import fmt_duration
from ..style import current_profile, system_color
from .common import base, profiled

TIME_AXIS = "Local time (Europe/Amsterdam)"
BAND_COLORS = {"3 or more": "#B7D7E8", "2": "#6BAED6", "1": "#E69F00", "0 or less (rule met)": "#C0392B"}
NEAR_MISS = "rgba(230,159,0,0.16)"
RULE_MET = "rgba(192,57,43,0.14)"
SIDE_LEGEND = {"orientation": "v", "x": 1.01, "xanchor": "left", "y": 1, "yanchor": "top", "maxheight": None,
               "font": {"size": 11}}


def _side_legend(figure):
    """Long system legends go to the right of the plot, clear of the source note."""
    figure.update_layout(legend=SIDE_LEGEND, margin={"r": 250})
    return figure


def _x(value):
    """Plotly has no time zones: pass local wall-clock time without the offset."""
    return str(value)[:19] if value else None


def _ms(start, end):
    return (datetime.fromisoformat(str(end)) - datetime.fromisoformat(str(start))).total_seconds() * 1000


def _empty(result, title=None, height=420):
    return base(result, title, height)


@profiled(timeline=True)
def outage_timeline(result):
    """B-C1: one row per component, one bar per outage."""
    components = result.chart_hint.get("chart_components") or []
    rows = [row for row in result.data if row["object_key"] in set(components)]
    if not rows:
        return _empty(result)
    order = {key: index for index, key in enumerate(components)}
    labels = {row["object_key"]: row["component"] for row in rows}
    height = max(520, 22 * len(components) + 260)
    figure = go.Figure()
    seen = set()
    groups = defaultdict(list)
    for row in rows:
        groups[(row["system_code"], row["system"], row["outage_type"])].append(row)
    for (code, system, kind), items in sorted(groups.items(), key=lambda item: item[0][1]):
        warned = kind == "warned"
        start_field = "start_local"
        figure.add_trace(go.Bar(
            orientation="h", y=[labels[r["object_key"]] for r in items],
            base=[_x(max(r[start_field], _range_start(result))) for r in items],
            x=[_ms(max(r[start_field], _range_start(result))[:19], _bar_end(r, result)) for r in items],
            marker={"color": system_color(code), "line": {"color": "#15283D" if warned else system_color(code), "width": 2 if warned else 0}},
            name=system, legendgroup=system, showlegend=system not in seen,
            customdata=[[r["component"], system, fmt_duration(r["full_duration_s"]), kind, r["end_text"], r["object_key"]] for r in items],
            hovertemplate="%{customdata[0]}<br>%{customdata[1]}<br>Duration %{customdata[2]} (%{customdata[3]})<br>End: %{customdata[4]}<br>%{customdata[5]}<extra></extra>"))
        seen.add(system)
    ongoing = [row for row in rows if row["ongoing"]]
    if ongoing:
        figure.add_trace(go.Scatter(x=[_bar_end(r, result) for r in ongoing], y=[labels[r["object_key"]] for r in ongoing],
                                    mode="markers", marker={"symbol": "triangle-right", "size": 11, "color": "#15283D"},
                                    name="Ongoing at the end of the data", hoverinfo="skip"))
    figure.add_trace(go.Bar(x=[None], y=[None], orientation="h", name="Warned (dark outline)",
                            marker={"color": "rgba(0,0,0,0)", "line": {"color": "#15283D", "width": 2}}, hoverinfo="skip"))
    figure = base(result, height=height, figure=figure, bottom=110)
    figure.update_layout(barmode="overlay", bargap=0.35)
    _side_legend(figure)
    figure.update_xaxes(type="date", title=TIME_AXIS, tickformat="%d %b", range=[_range_start(result), _range_end(result)])
    figure.update_yaxes(title="Component (most unavailable time at the top)", categoryorder="array",
                        categoryarray=[labels[key] for key in sorted(labels, key=lambda key: -order.get(key, 0))], automargin=True)
    return figure


def _range_start(result):
    return f"{result.provenance['filters']['date_from']}T00:00:00"


def _range_end(result):
    return f"{result.provenance['filters']['date_to']}T23:59:59"


def _bar_end(row, result):
    end = row["end_local"] or "2026-10-28T00:00:00"
    return min(str(end)[:19], _range_end(result))


def outage_backlog_chart(result):
    """B-C2: daily average unavailable components, stacked by system, dotted silent-only line."""
    if not result.data:
        return _empty(result)
    figure = go.Figure()
    systems = defaultdict(list)
    for row in result.data:
        systems[(row["system_code"], row["system"])].append(row)
    dates = sorted({row["date"] for row in result.data})
    ranked = sorted(systems, key=lambda key: -sum(r["component_days"] for r in systems[key]))
    for code, label in ranked:
        by_date = {row["date"]: row["avg_unavailable"] for row in systems[(code, label)]}
        figure.add_trace(go.Scatter(x=dates, y=[by_date.get(day, 0) for day in dates], name=label, stackgroup="systems",
                                    mode="lines", line={"width": 0.5, "color": system_color(code)}, fillcolor=system_color(code),
                                    hovertemplate="%{x|%d %b %Y}<br>" + label + ": %{y:.2f} components<extra></extra>"))
    silent = defaultdict(float)
    for row in result.data:
        silent[row["date"]] += row["silent_avg_unavailable"]
    figure.add_trace(go.Scatter(x=dates, y=[silent[day] for day in dates], name="Silent outages only (all systems)", mode="lines",
                                line={"dash": "dot", "color": "#15283D", "width": 2},
                                hovertemplate="%{x|%d %b %Y}<br>Silent only: %{y:.2f} components<extra></extra>"))
    figure = base(result, height=620, figure=figure, bottom=110)
    _side_legend(figure)
    figure.update_xaxes(title="Local date (Europe/Amsterdam)", tickformat="%d %b")
    figure.update_yaxes(title="Average components unavailable (count)", rangemode="tozero")
    return figure


def _steps(rows):
    xs, ys, custom = [], [], []
    for row in rows:
        xs.append(_x(row["start_local"]))
        ys.append(max(row["headroom"], 0))
        custom.append([row["headroom"], row["failures"], row["segment"], fmt_duration(row["duration_s"])])
    if rows:
        xs.append(_x(rows[-1]["end_local"]))
        ys.append(max(rows[-1]["headroom"], 0))
        custom.append(custom[-1])
    return xs, ys, custom


HOVER_STEP = "%{x|%d %b %Y %H:%M}<br>Headroom %{customdata[0]} (failures %{customdata[1]})<br>Worst segment: %{customdata[2]}<br>Lasted %{customdata[3]}<extra></extra>"



def _headroom_grid(result, groups):
    """Production layout of B-C3: rule groups in a grid of two columns (2 by 2 for four groups), shared time axis."""
    cols = 2 if len(groups) > 1 else 1
    rows_n = math.ceil(len(groups) / cols)
    short = {"Train standstill detection (detectors)": "Train standstill detectors",
             "Train standstill detection (detection points)": "Train standstill detection points"}
    figure = make_subplots(rows=rows_n, cols=cols, shared_xaxes=True, vertical_spacing=0.14, horizontal_spacing=0.08,
                           subplot_titles=[short.get(g["label"], g["label"]) + f" (fires at {g['threshold']})" for g in groups])
    marks = result.chart_hint.get("warnings", [])
    shown_warning = False
    for index, group in enumerate(groups):
        r, c = index // cols + 1, index % cols + 1
        rows = [row for row in result.data if row["rule_group"] == group["rule_group"]]
        xs, ys, custom = _steps(rows)
        top = max(ys + [3]) + 0.5
        figure.add_hrect(y0=-0.5, y1=0.5, fillcolor=RULE_MET, line_width=0, row=r, col=c, exclude_empty_subplots=False)
        figure.add_hrect(y0=0.5, y1=1.5, fillcolor=NEAR_MISS, line_width=0, row=r, col=c, exclude_empty_subplots=False)
        figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"shape": "hv", "color": "#0072B2", "width": 2},
                                    name="Headroom (failures remaining)", legendgroup="headroom", showlegend=index == 0,
                                    customdata=custom, hovertemplate=HOVER_STEP), row=r, col=c)
        group_marks = [m for m in marks if m["rule_group"] == group["rule_group"]]
        if group_marks:
            figure.add_trace(go.Scatter(x=[_x(m["start_local"]) for m in group_marks], y=[top - 0.3] * len(group_marks), mode="markers",
                                        marker={"symbol": "triangle-down", "size": 9, "color": "#D55E00"},
                                        name="Warning raised by a member", legendgroup="warning", showlegend=not shown_warning,
                                        hovertemplate="Warning %{x|%d %b %H:%M}<extra></extra>"), row=r, col=c)
            shown_warning = True
        figure.update_yaxes(range=[-0.5, top], dtick=1, row=r, col=c, title_text="Headroom (count)" if c == 1 else None, title_font={"size": 11})
    figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", marker={"symbol": "square", "size": 12, "color": "rgba(230,159,0,0.5)"},
                                name="Near miss (headroom 1)"))
    figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", marker={"symbol": "square", "size": 12, "color": "rgba(192,57,43,0.45)"},
                                name="Rule met (headroom 0 or below)"))
    figure = base(result, height=240 * rows_n + 140, figure=figure, bottom=110)
    for annotation in figure.layout.annotations:
        if annotation.text and annotation.text != result.chart_hint.get("empty_message"):
            annotation.font = {"size": 12}
    figure.update_xaxes(type="date", tickformat="%d %b")
    return figure

@profiled(timeline=True)
def headroom_chart(result):
    """B-C3: one small step chart per rule group, near-miss and rule-met bands, warnings marked."""
    groups = result.chart_hint.get("groups", [])
    if not result.data or not groups:
        return _empty(result)
    if current_profile() == "production":
        return _headroom_grid(result, groups)
    figure = make_subplots(rows=len(groups), cols=1, shared_xaxes=True, vertical_spacing=0.045,
                           subplot_titles=[f"{g['label']} ({g['rule_group']}; fires at {g['threshold']}"
                                           f"{' in a row' if g['rule_type'] == 'consecutive' else ' metres' if g['rule_type'] == 'distance' else ' unavailable'})"
                                           for g in groups])
    marks = result.chart_hint.get("warnings", [])
    for index, group in enumerate(groups, 1):
        rows = [row for row in result.data if row["rule_group"] == group["rule_group"]]
        xs, ys, custom = _steps(rows)
        top = max(ys + [3]) + 0.5
        figure.add_hrect(y0=-0.5, y1=0.5, fillcolor=RULE_MET, line_width=0, row=index, col=1, exclude_empty_subplots=False)
        figure.add_hrect(y0=0.5, y1=1.5, fillcolor=NEAR_MISS, line_width=0, row=index, col=1, exclude_empty_subplots=False)
        figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"shape": "hv", "color": "#0072B2", "width": 2},
                                    name="Headroom (failures remaining)", legendgroup="headroom", showlegend=index == 1,
                                    customdata=custom, hovertemplate=HOVER_STEP), row=index, col=1)
        group_marks = [m for m in marks if m["rule_group"] == group["rule_group"]]
        if group_marks:
            figure.add_trace(go.Scatter(x=[_x(m["start_local"]) for m in group_marks], y=[top - 0.3] * len(group_marks), mode="markers",
                                        marker={"symbol": "triangle-down", "size": 10, "color": "#D55E00"},
                                        name="Warning raised by a member", legendgroup="warning", showlegend=not any(
                                            m["rule_group"] in [g["rule_group"] for g in groups[:index - 1]] for m in marks),
                                        hovertemplate="Warning %{x|%d %b %H:%M}<extra></extra>"), row=index, col=1)
        figure.update_yaxes(range=[-0.5, top], dtick=1, row=index, col=1, title_text="Headroom (count)", title_font={"size": 11})
    figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", marker={"symbol": "square", "size": 12, "color": "rgba(230,159,0,0.5)"},
                                name="Near miss (headroom 1)"))
    figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", marker={"symbol": "square", "size": 12, "color": "rgba(192,57,43,0.45)"},
                                name="Rule met (headroom 0 or below)"))
    height = 190 * len(groups) + 260
    figure = base(result, height=height, figure=figure, bottom=170)
    figure.update_layout(legend={"y": -70 / (height - 270), "yanchor": "top"})
    for annotation in figure.layout.annotations:
        if str(annotation.text).startswith("Source:"):
            annotation.yshift = -140
        elif annotation.text and annotation.text != result.chart_hint.get("empty_message"):
            annotation.font = {"size": 12}
    figure.update_xaxes(type="date", tickformat="%d %b")
    figure.update_xaxes(title_text=TIME_AXIS, row=len(groups), col=1)
    return figure


def headroom_share_chart(result):
    """B-C4: stacked horizontal bar per rule group, share of time at each margin."""
    if not result.data:
        return _empty(result)
    figure = go.Figure()
    labels = list(dict.fromkeys(f"{row['rule_group_label']} ({row['rule_group']})" for row in result.data))
    for band, color in BAND_COLORS.items():
        rows = [row for row in result.data if row["headroom_band"] == band]
        figure.add_trace(go.Bar(orientation="h", y=[f"{r['rule_group_label']} ({r['rule_group']})" for r in rows], x=[r["share_pct"] for r in rows],
                                name=f"Headroom {band}", marker_color=color,
                                customdata=[[fmt_duration(r["time_s"])] for r in rows],
                                hovertemplate="%{y}<br>%{x:.1f}% of the time (%{customdata[0]})<extra>Headroom " + band + "</extra>"))
    figure = base(result, height=max(420, 60 * len(labels) + 260), figure=figure)
    figure.update_layout(barmode="stack")
    figure.update_xaxes(title="Share of the selected period (%)", range=[0, 100], ticksuffix="%")
    figure.update_yaxes(title="Rule group", categoryorder="array", categoryarray=labels[::-1], automargin=True)
    return figure


CUTOFF_LABELS = {60: "1 minute", 3600: "1 hour", 86400: "1 day", 604800: "7 days"}
TICKS = [1, 10, 60, 600, 3600, 36000, 86400, 864000, 8640000]
TICK_TEXT = ["1 s", "10 s", "1 min", "10 min", "1 h", "10 h", "1 day", "10 days", "100 days"]


@profiled(timeline=False)
def duration_histogram(result):
    """B-C5: histogram of outage durations on a log axis with cut-offs, the proposal and system 90th percentiles."""
    if not result.data:
        return _empty(result)
    hint = result.chart_hint
    figure = go.Figure()
    centres = [math.sqrt(row["bin_left_s"] * row["bin_right_s"]) for row in result.data]
    widths = [math.log10(row["bin_right_s"]) - math.log10(row["bin_left_s"]) for row in result.data]
    figure.add_trace(go.Bar(x=[math.log10(c) for c in centres], y=[row["outages"] for row in result.data], width=widths,
                            marker_color="#56B4E9", name="Outages",
                            customdata=[[fmt_duration(r["bin_left_s"]), fmt_duration(r["bin_right_s"])] for r in result.data],
                            hovertemplate="%{customdata[0]} to %{customdata[1]}: %{y} outages<extra></extra>"))
    peak = max(row["outages"] for row in result.data)
    for value in hint.get("cutoffs_s", []):
        figure.add_vline(x=math.log10(value), line_dash="dash", line_color="#8A95A5", line_width=1)
        figure.add_annotation(x=math.log10(value), y=peak * 1.02, text=CUTOFF_LABELS.get(value, fmt_duration(value)), showarrow=False, yanchor="bottom",
                              font={"size": 11, "color": "#526174"})
    proposal = hint.get("proposal_s")
    if proposal:
        figure.add_vline(x=math.log10(proposal), line_color="#D55E00", line_width=3)
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"color": "#D55E00", "width": 3},
                                    name=f"Proposed minimum: {fmt_duration(proposal)}"))
    p90 = [item for item in hint.get("p90", []) if item.get("p90_s")]
    if p90:
        figure.add_trace(go.Scatter(x=[math.log10(item["p90_s"]) for item in p90], y=[-peak * 0.06] * len(p90), mode="markers",
                                    marker={"symbol": "line-ns-open", "size": 14, "color": [system_color(i["system_code"]) for i in p90], "line": {"width": 3}},
                                    name="System 90th percentile (long outage cut-off)",
                                    customdata=[[i["system_code"], fmt_duration(i["p90_s"]), i["n"], " (overall value, fewer than 5 outages)" if i["fallback"] else ""] for i in p90],
                                    hovertemplate="%{customdata[0]}: long above %{customdata[1]} (n = %{customdata[2]})%{customdata[3]}<extra></extra>"))
    figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"dash": "dash", "color": "#8A95A5"}, name="Candidate cut-offs"))
    figure = base(result, height=560, figure=figure)
    figure.update_xaxes(title="Outage duration (logarithmic scale)", tickvals=[math.log10(t) for t in TICKS], ticktext=TICK_TEXT,
                        range=[-1, 7.3])
    figure.update_yaxes(title="Outages (count)", range=[-peak * 0.12, peak * 1.12])
    return figure


def silent_warned_chart(result):
    """B-C6: durations of silent and warned outages side by side, log axis, with n."""
    if not result.data:
        return _empty(result)
    stats = result.chart_hint.get("stats", {})
    figure = go.Figure()
    for kind, color in (("silent", "#56B4E9"), ("warned", "#D55E00")):
        rows = [row for row in result.data if row["outage_type"] == kind]
        if not rows:
            continue
        label = f"{kind.capitalize()} (n = {len(rows)})"
        figure.add_trace(go.Box(y=[math.log10(max(r["full_duration_s"], 0.1)) for r in rows], name=label, marker_color=color,
                                boxpoints="all", jitter=0.4, pointpos=0, marker={"size": 4, "opacity": 0.45},
                                customdata=[[r["component"], fmt_duration(r["full_duration_s"]), r["system"]] for r in rows],
                                hovertemplate="%{customdata[0]}<br>%{customdata[2]}<br>%{customdata[1]}<extra></extra>"))
    p = result.chart_hint.get("p")
    figure = base(result, height=560, figure=figure)
    figure.update_layout(showlegend=False)
    figure.update_yaxes(title="Outage duration (logarithmic scale)", tickvals=[math.log10(t) for t in TICKS], ticktext=TICK_TEXT)
    figure.update_xaxes(title="Outage type (n = number of outages)")
    if p is not None:
        p_text = "below 0.01" if p < 0.01 else f"= {p:.2f}"
        figure.add_annotation(text=f"Mann-Whitney U test p {p_text} (indicative)", x=1, y=1.02, xref="paper", yref="paper",
                              showarrow=False, xanchor="right", font={"size": 12, "color": "#526174"})
    return figure


def repair_days_chart(result):
    """B-C7: outages ended per local day, repair days highlighted."""
    if not result.data:
        return _empty(result)
    threshold = result.chart_hint.get("threshold")
    figure = go.Figure()
    for flag, color, name in ((False, "#8FB8DE", "Other days"), (True, "#D55E00", "Repair day (above the 95th percentile)")):
        rows = [row for row in result.data if row["repair_day"] == flag]
        figure.add_trace(go.Bar(x=[row["date"] for row in rows], y=[row["outages_ended"] for row in rows], marker_color=color, name=name,
                                customdata=[[row["systems_involved"] or "None"] for row in rows],
                                hovertemplate="%{x|%d %b %Y}: %{y} outages ended<br>%{customdata[0]}<extra></extra>"))
    if threshold is not None:
        figure.add_hline(y=threshold, line_dash="dash", line_color="#526174")
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"dash": "dash", "color": "#526174"},
                                    name=f"95th percentile: {threshold:.1f} per day"))
    # Labels of neighbouring repair days are staggered so they never overlap.
    previous = None
    level = 0
    for row in result.data:
        if row["repair_day"]:
            day = datetime.fromisoformat(row["date"])
            level = level + 1 if previous is not None and (day - previous).days <= 3 else 0
            previous = day
            figure.add_annotation(x=row["date"], y=row["outages_ended"], text=day.strftime("%d %b"), showarrow=level > 0,
                                  arrowhead=0, ax=0, ay=-16 - 16 * level, yanchor="bottom", font={"size": 10, "color": "#D55E00"})
    figure = base(result, height=520, figure=figure)
    figure.update_layout(barmode="overlay", bargap=0.1)
    figure.update_xaxes(title="Local date (Europe/Amsterdam)", tickformat="%d %b")
    figure.update_yaxes(title="Outages ended (count per day)", rangemode="tozero")
    return figure


@profiled(timeline=True)
def rule_group_chart(result):
    """B-C8: headroom step line above, one row per member with its outages below, shared time axis."""
    head = [row for row in result.data if row["kind"] == "headroom"]
    outages = [row for row in result.data if row["kind"] == "outage"]
    members = result.chart_hint.get("members", [])
    if not head and not outages:
        return _empty(result)
    figure = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.28, 0.72], vertical_spacing=0.06,
                           subplot_titles=["Headroom (failures remaining before the rule fires)", "Member outages"])
    if head:
        xs, ys, custom = _steps(head)
        figure.add_hrect(y0=-0.5, y1=0.5, fillcolor=RULE_MET, line_width=0, row=1, col=1, exclude_empty_subplots=False)
        figure.add_hrect(y0=0.5, y1=1.5, fillcolor=NEAR_MISS, line_width=0, row=1, col=1, exclude_empty_subplots=False)
        figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"shape": "hv", "color": "#0072B2", "width": 2},
                                    name="Headroom", customdata=custom, hovertemplate=HOVER_STEP), row=1, col=1)
        figure.update_yaxes(range=[-0.5, max(ys + [3]) + 0.5], dtick=1, title_text="Headroom (count)", row=1, col=1)
    for kind, color in (("silent", "#56B4E9"), ("warned", "#D55E00")):
        rows = [row for row in outages if row["outage_type"] == kind]
        if rows:
            figure.add_trace(go.Bar(orientation="h", y=[r["component"] for r in rows], base=[_x(r["start_local"]) for r in rows],
                                    x=[_ms(_x(r["start_local"]), _x(r["end_local"])) for r in rows], marker_color=color,
                                    name=f"{kind.capitalize()} outage", customdata=[[fmt_duration(r["duration_s"]), r["object_key"]] for r in rows],
                                    hovertemplate="%{y}<br>%{base|%d %b %H:%M}, %{customdata[0]}<br>%{customdata[1]}<extra></extra>"), row=2, col=1)
    height = max(620, 22 * len(members) + 420)
    figure = base(result, height=height, figure=figure)
    figure.update_layout(barmode="overlay")
    figure.update_xaxes(type="date", tickformat="%d %b")
    figure.update_xaxes(title_text=TIME_AXIS, row=2, col=1)
    figure.update_xaxes(range=[_range_start(result), _range_end(result)])
    figure.update_yaxes(title_text="Member component", categoryorder="array", categoryarray=members[::-1], automargin=True, row=2, col=1)
    return figure


def watchlist_chart(result):
    """B-C9: open outages by days open, coloured by system; alert rows outlined."""
    if not result.data:
        return _empty(result)
    rows = sorted(result.data, key=lambda r: r["days_open"])
    figure = go.Figure()
    seen = set()
    for row in rows:
        figure.add_trace(go.Bar(orientation="h", y=[row["component"]], x=[row["days_open"]], name=row["system"],
                                legendgroup=row["system"], showlegend=row["system"] not in seen,
                                marker={"color": system_color(row["system_code"]),
                                        "line": {"color": "#C0392B" if row["alert"] else "rgba(0,0,0,0)", "width": 3}},
                                customdata=[[row["alert_reason"], row["rule_group_label"], row["object_key"]]],
                                hovertemplate="%{y}<br>Open %{x:.1f} days<br>%{customdata[0]}<br>Rule group: %{customdata[1]}<br>%{customdata[2]}<extra></extra>"))
        seen.add(row["system"])
    figure.add_trace(go.Bar(x=[None], y=[None], orientation="h", name="Alert (red outline)",
                            marker={"color": "rgba(0,0,0,0)", "line": {"color": "#C0392B", "width": 3}}, hoverinfo="skip"))
    height = max(480, 26 * len(rows) + 300)
    figure = base(result, height=height, figure=figure, bottom=110)
    figure.update_layout(barmode="overlay")
    _side_legend(figure)
    figure.update_xaxes(title="Days open on the chosen date (days)", rangemode="tozero")
    figure.update_yaxes(title="Component", categoryorder="array", categoryarray=[r["component"] for r in rows], automargin=True)
    return figure


CHARTS = {"B-C1": outage_timeline, "B-C2": outage_backlog_chart, "B-C3": headroom_chart, "B-C4": headroom_share_chart,
          "B-C5": duration_histogram, "B-C6": silent_warned_chart, "B-C7": repair_days_chart, "B-C8": rule_group_chart,
          "B-C9": watchlist_chart}


def register_charts():
    from ..registry import attach_charts
    for function_id, functions in {"outage_catalogue": (outage_timeline,), "outage_backlog": (outage_backlog_chart,),
                                   "headroom_series": (headroom_chart,), "headroom_time_share": (headroom_share_chart,),
                                   "outage_durations": (duration_histogram,), "silent_vs_warned": (silent_warned_chart,),
                                   "repair_days": (repair_days_chart,), "rule_group_detail": (rule_group_chart,),
                                   "watchlist": (watchlist_chart,)}.items():
        attach_charts(function_id, *functions)
