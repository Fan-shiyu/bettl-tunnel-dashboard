"""Topic D charts (D-C1 to D-C9), built only from registered analysis results."""
from __future__ import annotations

from datetime import datetime, timedelta
import math

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..format import fmt_duration
from ..style import current_profile
from .common import base, profiled

CELLAR_COLORS = {"North cellar": "#0072B2", "South cellar": "#D55E00"}
CELLAR_LIGHT = {"North cellar": "#88CCEE", "South cellar": "#EE8866"}
CHANGE_COLORS = {"North cellar": "#332288", "South cellar": "#882255"}
PUMP_COLORS = {1: "#E69F00", 2: "#CC79A7", 3: "#009E73"}
RUN_TYPE_COLORS = {"automatic test": "#0072B2", "manual exercise": "#E69F00", "night operation": "#332288", "operational": "#009E73"}
RUN_TYPE_SYMBOLS = {"automatic test": "diamond", "manual exercise": "triangle-up", "night operation": "square", "operational": "circle"}
SHORT_RUN_COLOR = "#999999"
STATUS_COLORS = {"OK": "#009E73", "due": "#E69F00", "overdue": "#D55E00"}
SHADE_COLORS = {"System-wide event": "#526174", "Cascade": "#CC79A7", "Maintenance mode": "#DDCC77", "Night test window": "#88CCEE"}
TEXT = "#526174"
SIDE_LEGEND = {"orientation": "v", "x": 1.01, "xanchor": "left", "y": 1, "yanchor": "top", "font": {"size": 11}, "maxheight": 0.95}
TIME_TITLE = "Date (local, Europe/Amsterdam)"


def _x(value):
    return str(value)[:19] if value else None


def _side(figure, right=230):
    figure.update_layout(legend=SIDE_LEGEND, margin={"r": right})
    return figure


def _legend_box(figure, name, color):
    figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=name, marker={"symbol": "square", "size": 12, "color": color},
                                hoverinfo="skip"))


def _shades(figure, shades, row=None):
    seen = set()
    for shade in shades:
        color = SHADE_COLORS.get(shade["kind"], TEXT)
        # Daily charts: shade the whole local day of each event, so one-minute events stay visible.
        first = datetime.fromisoformat(shade["start_local"]).date()
        last = datetime.fromisoformat(shade["end_local"]).date()
        start, end = f"{first.isoformat()}T00:00:00", f"{(last + timedelta(days=1)).isoformat()}T00:00:00"
        kwargs = {"row": row, "col": 1} if row else {}
        figure.add_vrect(x0=start, x1=end, fillcolor=color, opacity=0.25, line_width=0, layer="below", **kwargs)
        seen.add(shade["kind"])
    for kind in sorted(seen):
        _legend_box(figure, f"Day with {kind.lower()} (shaded)", SHADE_COLORS.get(kind, TEXT))


def pump_share_chart(result):
    """D-C1: share of starts and run hours per pump, one panel per cellar."""
    if not result.data:
        return base(result)
    cellars = list(dict.fromkeys(r["cellar"] for r in result.data))
    figure = make_subplots(rows=1, cols=len(cellars), subplot_titles=cellars, shared_yaxes=True, horizontal_spacing=0.08)
    for col, cellar in enumerate(cellars, 1):
        for row in [r for r in result.data if r["cellar"] == cellar]:
            number = int(row["pump_id"][-1])
            figure.add_trace(go.Bar(x=["Starts", "Run hours"], y=[row["share_pct"], row["hours_share_pct"]], name=f"Pump {number}",
                                    marker_color=PUMP_COLORS[number], legendgroup=f"pump{number}", showlegend=col == 1,
                                    customdata=[[row["pump"], f"{row['starts']:,} starts"], [row["pump"], f"{row['run_hours']:,.1f} run hours"]],
                                    hovertemplate="%{customdata[0]}<br>%{x}: %{y:.2f}%<br>%{customdata[1]}<extra></extra>"), row=1, col=col)
    figure = base(result, height=520, figure=figure, bottom=120)
    figure.update_layout(barmode="stack")
    figure.update_yaxes(title="Share of the cellar's total (%)", range=[0, 100], row=1, col=1)
    figure.update_xaxes(title="Measure")
    for annotation in figure.layout.annotations[:len(cellars)]:
        annotation.update(y=1.0, font={"size": 13})
    return _side(figure, 150)


@profiled(timeline=True)
def pump_daily_chart(result):
    """D-C2: daily starts per cellar with a 7-day average; peaks annotated; events shaded."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    for cellar in dict.fromkeys(r["cellar"] for r in result.data):
        rows = [r for r in result.data if r["cellar"] == cellar]
        figure.add_trace(go.Scatter(x=[r["date"] for r in rows], y=[r["starts"] for r in rows], mode="lines", name=f"{cellar}, daily starts",
                                    line={"color": CELLAR_LIGHT[cellar], "width": 1.5},
                                    hovertemplate="%{x|%d %b %Y}<br>" + cellar + ": %{y} starts<extra></extra>"))
        figure.add_trace(go.Scatter(x=[r["date"] for r in rows], y=[r["starts_7d"] for r in rows], mode="lines", name=f"{cellar}, 7-day average",
                                    line={"color": CELLAR_COLORS[cellar], "width": 3},
                                    hovertemplate="%{x|%d %b %Y}<br>" + cellar + " 7-day average: %{y:.1f} starts<extra></extra>"))
    for short, points in result.chart_hint.get("points", {}).items():
        cellar = "North cellar" if short == "north" else "South cellar"
        for index, peak in enumerate(points.get("peaks", [])[:1]):
            figure.add_annotation(x=peak["date"], y=peak["starts"], text=f"{peak['starts']} ({datetime.fromisoformat(peak['date']):%d %b})",
                                  showarrow=True, arrowhead=0, ax=-40 if short == "north" else 40, ay=-24 - 18 * index,
                                  font={"size": 11, "color": CELLAR_COLORS[cellar]})
    _shades(figure, result.chart_hint.get("shades", []))
    figure = base(result, height=560, figure=figure, bottom=110)
    figure.update_xaxes(title=TIME_TITLE, tickformat="%d %b")
    figure.update_yaxes(title="Pump starts (count per day, all pumps)", rangemode="tozero")
    return _side(figure)


def run_length_chart(result):
    """D-C3: daily median run length with the middle half for pump 3 per cellar, plus the Theil-Sen line."""
    daily = [r for r in result.data if r["kind"] == "daily"]
    if not daily:
        return base(result)
    pumps = list(dict.fromkeys(r["pump"] for r in daily))
    figure = make_subplots(rows=len(pumps), cols=1, shared_xaxes=True, subplot_titles=pumps, vertical_spacing=0.12)
    trends = {(t["pump"], t["series"]): t for t in result.data if t["kind"] == "trend"}
    start = datetime.fromisoformat(next(t["x0_date"] for t in trends.values())) if trends else None
    for row_index, pump in enumerate(pumps, 1):
        rows = [r for r in daily if r["pump"] == pump and r["median_run_s"] is not None]
        color = CELLAR_COLORS["North cellar" if pump.startswith("North") else "South cellar"]
        light = CELLAR_LIGHT["North cellar" if pump.startswith("North") else "South cellar"]
        xs = [r["date"] for r in rows]
        figure.add_trace(go.Scatter(x=xs + xs[::-1], y=[r["q75_run_s"] for r in rows] + [r["q25_run_s"] for r in rows][::-1], fill="toself",
                                    fillcolor=light, opacity=0.45, line={"width": 0}, name=f"{pump}, middle half of runs", hoverinfo="skip"),
                         row=row_index, col=1)
        figure.add_trace(go.Scatter(x=xs, y=[r["median_run_s"] for r in rows], mode="lines", name=f"{pump}, daily median", line={"color": color, "width": 2},
                                    hovertemplate="%{x|%d %b %Y}<br>median run length %{y:.1f} s<extra></extra>"), row=row_index, col=1)
        trend = trends.get((pump, "Median run length"))
        if trend and xs and start:
            first, last = datetime.fromisoformat(xs[0]), datetime.fromisoformat(xs[-1])
            days = [(first - start).days, (last - start).days]
            slope_day = trend["slope_per_month"] / 30.44
            figure.add_trace(go.Scatter(x=[xs[0], xs[-1]], y=[trend["intercept"] + slope_day * d for d in days], mode="lines",
                                        name=f"{pump}, Theil-Sen trend ({trend['slope_per_month']:+.2f} s per month)",
                                        line={"color": "#15283D" if row_index == 1 else "#882255", "width": 2, "dash": "dash"},
                                        hovertemplate=f"Theil-Sen trend {trend['slope_per_month']:+.2f} s per month, p = {trend['p']:.3g}<extra></extra>"),
                             row=row_index, col=1)
        values = [v for r in rows for v in (r["q25_run_s"], r["q75_run_s"]) if v is not None]
        if values:
            pad = max(2.0, (max(values) - min(values)) * 0.15)
            figure.update_yaxes(range=[max(0, min(values) - pad), max(values) + pad], row=row_index, col=1)
        figure.update_yaxes(title="Run length (seconds)", row=row_index, col=1)
    figure = base(result, height=320 * len(pumps) + 240, figure=figure, bottom=110)
    figure.update_layout(margin={"t": figure.layout.margin.t + 34})
    figure.update_xaxes(tickformat="%d %b")
    figure.update_xaxes(title=TIME_TITLE, row=len(pumps), col=1)
    return _side(figure, 300)


def heatmap_chart(result):
    """D-C4: starts by hour of day and cellar; night test window marked."""
    if not result.data:
        return base(result)
    cellars = list(dict.fromkeys(r["cellar"] for r in result.data))
    z = [[next(r["starts"] for r in result.data if r["cellar"] == c and r["hour"] == h) for h in range(24)] for c in cellars]
    figure = go.Figure(go.Heatmap(z=z, x=list(range(24)), y=cellars, colorscale="Blues", colorbar={"title": "Starts"},
                                  texttemplate="%{z}", textfont={"size": 10},
                                  hovertemplate="%{y}, %{x}:00 to %{x}:59<br>%{z:,} starts<extra></extra>", showscale=True))
    night = result.chart_hint.get("night_window", [1, 3])
    figure.add_vrect(x0=night[0] - 0.5, x1=night[1] - 0.5, line={"color": "#D55E00", "width": 2, "dash": "dash"}, fillcolor="rgba(0,0,0,0)")
    figure.add_annotation(x=night[0] - 0.5, y=1.02, yref="paper", xanchor="left", yanchor="bottom", text="Night test window 01:00 to 03:00 (dashed box)", showarrow=False,
                          font={"size": 11, "color": "#D55E00"})
    figure = base(result, height=420, figure=figure, bottom=100)
    figure.update_xaxes(title="Hour of day (local time, Europe/Amsterdam)", tickmode="array", tickvals=list(range(0, 24, 2)),
                        ticktext=[f"{h:02d}:00" for h in range(0, 24, 2)], showgrid=False)
    figure.update_yaxes(title="Cellar", showgrid=False)
    return figure


def short_cycles_chart(result):
    """D-C5: histogram of run length on a log axis with the short-cycle cut-off."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    xs = [math.sqrt(r["bin_left_s"] * r["bin_right_s"]) for r in result.data]
    widths = [math.log10(r["bin_right_s"]) - math.log10(r["bin_left_s"]) for r in result.data]
    figure.add_trace(go.Bar(x=[math.log10(x) for x in xs], y=[r["runs"] for r in result.data], width=widths, marker_color="#56B4E9", name="Runs",
                            customdata=[[fmt_duration(r["bin_left_s"]), fmt_duration(r["bin_right_s"])] for r in result.data],
                            hovertemplate="%{customdata[0]} to %{customdata[1]}<br>%{y:,} runs<extra></extra>"))
    cutoff = result.chart_hint.get("cutoff_s")
    if cutoff:
        figure.add_vline(x=math.log10(cutoff), line_color="#D55E00", line_width=3)
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"color": "#D55E00", "width": 3},
                                    name=f"Short-cycle cut-off {fmt_duration(cutoff)} (proposal)"))
    ticks = [1, 10, 30, 60, 300, 1800, 7200]
    figure = base(result, height=480, figure=figure, bottom=110)
    figure.update_xaxes(title="Run length (seconds, logarithmic axis)", tickmode="array", tickvals=[math.log10(t) for t in ticks],
                        ticktext=["1 s", "10 s", "30 s", "1 min", "5 min", "30 min", "2 h"], range=[0, 4], tickangle=0)
    figure.update_yaxes(title="Runs (count)", rangemode="tozero")
    return _side(figure)


def inflow_chart(result):
    """D-C6: daily run hours per cellar (relative water inflow) with a 7-day average and the change points."""
    if not result.data:
        return base(result, title="Relative water inflow")
    figure = go.Figure()
    for cellar in dict.fromkeys(r["cellar"] for r in result.data):
        rows = [r for r in result.data if r["cellar"] == cellar]
        figure.add_trace(go.Scatter(x=[r["date"] for r in rows], y=[r["run_hours"] for r in rows], mode="lines", name=f"{cellar}, daily run hours",
                                    line={"color": CELLAR_LIGHT[cellar], "width": 1.5},
                                    hovertemplate="%{x|%d %b %Y}<br>" + cellar + ": %{y:.2f} run hours<extra></extra>"))
        figure.add_trace(go.Scatter(x=[r["date"] for r in rows], y=[r["run_hours_7d"] for r in rows], mode="lines", name=f"{cellar}, 7-day average",
                                    line={"color": CELLAR_COLORS[cellar], "width": 3},
                                    hovertemplate="%{x|%d %b %Y}<br>" + cellar + " 7-day average: %{y:.2f} run hours<extra></extra>"))
    texts = []
    for short, points in result.chart_hint.get("points", {}).items():
        change = points.get("change_run_hours")
        if not change:
            continue
        cellar = "North cellar" if short == "north" else "South cellar"
        figure.add_vline(x=change["date"], line_dash="dot", line_color=CHANGE_COLORS[cellar], line_width=2)
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"dash": "dot", "color": CHANGE_COLORS[cellar], "width": 2},
                                    name=f"{cellar} change point {datetime.fromisoformat(change['date']):%d %b}"))
        texts.append(f"{cellar.split()[0].lower()} {'rose' if change['after'] > change['before'] else 'fell'} from {datetime.fromisoformat(change['date']):%d %b}")
    title = "Relative water inflow" + (": daily run hours " + "; ".join(texts) if texts else "")
    figure = base(result, title=title, height=540, figure=figure, bottom=110)
    figure.update_xaxes(title=TIME_TITLE, tickformat="%d %b")
    figure.update_yaxes(title="Run hours (hours per day, all pumps)", rangemode="tozero")
    return _side(figure)


def day_detail_chart(result):
    """D-C7: timeline of one pump on one day: runs as bars, alarms as markers, bands for maintenance, night window and events."""
    runs = [r for r in result.data if r["kind"] == "run"]
    title = f"{result.chart_hint.get('pump_name', 'Pump')} on {result.chart_hint.get('day', '')}"
    if not runs:
        return base(result, title=result.title)
    figure = go.Figure()
    for run_type, color in RUN_TYPE_COLORS.items():
        rows = [r for r in runs if r["run_type"] == run_type and r["end_local"]]
        if not rows:
            continue
        figure.add_trace(go.Bar(orientation="h", y=["Runs"] * len(rows), base=[_x(r["start_local"]) for r in rows],
                                x=[max(r["duration_s"], 60) * 1000 for r in rows], marker={"color": color, "line": {"color": color, "width": 1.5}},
                                name=f"Run: {run_type} (bars widened to at least 1 minute)",
                                customdata=[[_x(r["start_local"])[11:19], fmt_duration(r["duration_s"])] for r in rows],
                                hovertemplate="Start %{customdata[0]}<br>Run length %{customdata[1]}<extra></extra>", width=0.7))
    alarms = [r for r in result.data if r["kind"] == "alarm"]
    if alarms:
        figure.add_trace(go.Scatter(x=[_x(r["start_local"]) for r in alarms], y=["Alarms"] * len(alarms), mode="markers", name="Alarm or fault",
                                    marker={"symbol": "x", "size": 11, "color": "#15283D"},
                                    customdata=[[r["label"], r["source"]] for r in alarms],
                                    hovertemplate="%{x|%H:%M:%S}<br>%{customdata[0]} (%{customdata[1]})<extra></extra>"))
    bands = [r for r in result.data if r["kind"] == "band"]
    seen = set()
    for band in bands:
        figure.add_vrect(x0=_x(band["start_local"]), x1=_x(band["end_local"]), fillcolor=SHADE_COLORS.get(band["label"], TEXT), opacity=0.25,
                         line_width=0, layer="below")
        seen.add(band["label"])
    for label in sorted(seen):
        _legend_box(figure, f"{label} (shaded)", SHADE_COLORS.get(label, TEXT))
    figure = base(result, title=f"{result.title}", height=420, figure=figure, bottom=110)
    day = result.chart_hint.get("day")
    figure.update_xaxes(title="Time of day (local, Europe/Amsterdam)", type="date", tickformat="%H:%M",
                        range=[f"{day}T00:00:00", f"{day}T23:59:59"] if day else None)
    figure.update_yaxes(title="Event type", categoryorder="array", categoryarray=["Alarms", "Runs"])
    figure.update_layout(barmode="overlay")
    return _side(figure)


def exercise_status_chart(result):
    """D-C8: days since the last run per standby asset, coloured by status, with the policy lines."""
    if not result.data:
        return base(result)
    rows = result.data[::-1]
    longest = max((r["days_since"] or 0) for r in rows)
    figure = go.Figure()
    for status, color in STATUS_COLORS.items():
        subset = [r for r in rows if r["status"] == status]
        if not subset:
            continue
        figure.add_trace(go.Bar(orientation="h", y=[r["asset"] for r in subset], x=[r["days_since"] if r["days_since"] is not None else longest for r in subset],
                                marker_color=color, name=f"Status: {status}", text=[f"{r['days_since']} d" + (", never" if r.get("never_exercised") else "") for r in subset],
                                textposition=["inside" if (r["days_since"] or 0) >= longest * 0.08 else "outside" for r in subset],
                                insidetextanchor="end", cliponaxis=False,
                                customdata=[[r["last_run"][:10] if r["last_run"] else "no run in the data", r["last_run_type"], r["policy_days"]] for r in subset],
                                hovertemplate="%{y}<br>%{x} days since the last run (%{customdata[0]}, %{customdata[1]})<br>policy %{customdata[2]} days<extra></extra>"))
    policies = sorted({r["policy_days"] for r in rows})
    styles = [("dash", "#15283D"), ("dot", "#882255")]
    for index, policy in enumerate(policies):
        dash, color = styles[index % 2]
        groups = sorted({r["asset_group"] for r in rows if r["policy_days"] == policy})
        figure.add_vline(x=policy, line_dash=dash, line_color=color, line_width=2, layer="below")
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", line={"dash": dash, "color": color, "width": 2},
                                    name=f"Policy {policy} days ({', '.join(g.lower() for g in groups)})"))
    figure = base(result, height=max(420, 26 * len(rows) + 240), figure=figure, bottom=110)
    figure.update_layout(barmode="overlay", yaxis={"categoryorder": "array", "categoryarray": [r["asset"] for r in rows]})
    figure.update_xaxes(title="Days since the last run (as of the chosen date)", range=[0, max(longest, max(policies) * 1.5) * 1.45])
    figure.update_yaxes(title="Asset", automargin=True)
    return _side(figure)


@profiled(timeline=True)
def exercise_history_chart(result):
    """D-C9: one row per rarely-running asset, one dot per run, marker by run type."""
    assets = [r["asset"] for r in result.data if r["kind"] == "asset"]
    if not assets:
        return base(result)
    figure = go.Figure()
    runs = [r for r in result.data if r["kind"] == "run"]
    short = [r for r in runs if r.get("counted") is False]
    runs = [r for r in runs if r.get("counted") is not False]
    for run_type in RUN_TYPE_COLORS:
        subset = [r for r in runs if r["run_type"] == run_type]
        if not subset:
            continue
        figure.add_trace(go.Scatter(x=[_x(r["start_local"]) for r in subset], y=[r["asset"] for r in subset], mode="markers", name=f"Run: {run_type}",
                                    marker={"symbol": RUN_TYPE_SYMBOLS[run_type], "size": 9, "color": RUN_TYPE_COLORS[run_type], "line": {"width": 0.5, "color": "#15283D"}},
                                    customdata=[[fmt_duration(r["duration_s"]) if r["duration_s"] is not None else "unknown"] for r in subset],
                                    hovertemplate="%{y}<br>%{x|%d %b %Y %H:%M}<br>run length %{customdata[0]}<extra></extra>"))
    if short:
        minimum = result.chart_hint.get("minimum_s")
        figure.add_trace(go.Scatter(x=[_x(r["start_local"]) for r in short], y=[r["asset"] for r in short], mode="markers",
                                    name=f"Run shorter than {fmt_duration(minimum) if minimum else 'the minimum'} (not counted as exercise)",
                                    marker={"symbol": "x-thin-open", "size": 8, "color": SHORT_RUN_COLOR, "line": {"width": 1.5, "color": SHORT_RUN_COLOR}},
                                    customdata=[[fmt_duration(r["duration_s"]) if r["duration_s"] is not None else "unknown"] for r in short],
                                    hovertemplate="%{y}<br>%{x|%d %b %Y %H:%M}<br>run length %{customdata[0]} (too short to count)<extra></extra>"))
    figure.add_trace(go.Scatter(x=[None] * len(assets), y=assets, mode="markers", marker={"opacity": 0}, showlegend=False, hoverinfo="skip"))
    without = result.chart_hint.get("without_run", [])
    figure = base(result, height=max(420, 22 * len(assets) + 260), figure=figure, bottom=110)
    filters = result.provenance.get("filters", {})
    if filters:
        start = (datetime.fromisoformat(filters.get("date_from")) - timedelta(days=3)).date().isoformat()
        end = (datetime.fromisoformat(filters.get("date_to")) + timedelta(days=4)).date().isoformat()
        figure.update_xaxes(range=[start, end])
    figure.update_xaxes(title=TIME_TITLE, tickformat="%d %b")
    figure.update_yaxes(title="Asset" + (f" ({len(without)} without a run)" if without else ""), categoryorder="array",
                        categoryarray=assets[::-1], automargin=True)
    if current_profile() == "production":  # every asset labelled (the production height cap would otherwise skip labels)
        figure.update_yaxes(tickmode="linear", dtick=1, tickfont={"size": 10})
    return _side(figure)


CHARTS = {"D-C1": pump_share_chart, "D-C2": pump_daily_chart, "D-C3": run_length_chart, "D-C4": heatmap_chart, "D-C5": short_cycles_chart,
          "D-C6": inflow_chart, "D-C7": day_detail_chart, "D-C8": exercise_status_chart, "D-C9": exercise_history_chart}


def register_charts():
    from ..registry import attach_charts
    attach_charts("pump_share", pump_share_chart)
    attach_charts("pump_daily", pump_daily_chart, inflow_chart)
    attach_charts("run_length_trend", run_length_chart)
    attach_charts("pump_start_heatmap", heatmap_chart)
    attach_charts("short_cycles", short_cycles_chart)
    attach_charts("pump_day_detail", day_detail_chart)
    attach_charts("exercise_status", exercise_status_chart)
    attach_charts("exercise_history", exercise_history_chart)
