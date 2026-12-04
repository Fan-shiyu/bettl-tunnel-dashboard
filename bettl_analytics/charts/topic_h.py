"""Topic H charts (H-C1 to H-C9), built only from registered analysis results."""
from __future__ import annotations

import plotly.graph_objects as go

from ..style import current_profile
from .common import base, profiled

TRACK_COLORS = {"AB": "#0072B2", "BB": "#E69F00", "CB": "#009E73", "DB": "#CC79A7"}
TRACK_NAMES = {"AB": "Tube 1 track AB", "BB": "Tube 1 track BB", "CB": "Tube 2 track CB", "DB": "Tube 2 track DB"}
OUTLINE = "#15283D"
FLAG_OUTLINE = "#D55E00"   # vermillion: visible on both the light and the darkest heatmap cells
MISSED = "#D55E00"
SELECTED = "#332288"
REFERENCE_GREY = "#999999"
SIDE_LEGEND = {"orientation": "v", "x": 1.01, "xanchor": "left", "y": 1, "yanchor": "top", "font": {"size": 11}, "maxheight": 0.95}
TIME_TITLE = "Date (local, Europe/Amsterdam)"


def _side(figure, right=200):
    figure.update_layout(legend=SIDE_LEGEND, margin={"r": right})
    return figure


def _wrap(title, limit=90):
    if len(title) > limit:
        for mark in ("? ", ": "):
            if mark in title:
                head, tail = title.split(mark, 1)
                return f"{head}{mark.strip()}<br>{tail}"
    return title


def _base(result, height, figure, bottom=110):
    title = _wrap(result.title)
    figure = base(result, title=title, height=height, figure=figure, bottom=bottom)
    if "<br>" in title:
        figure.update_layout(margin={"t": figure.layout.margin.t + 40})
    return figure


def _track_code(row):
    return row.get("track_code") or row.get("track")


@profiled(timeline=False)
def detection_heatmap_chart(result):
    """H-C1: detection rate per detector, x position along the track, y track; unreliable detectors outlined."""
    if not result.data:
        return base(result)
    tracks = [t for t in ("DB", "CB", "BB", "AB") if any(r["track"] == t for r in result.data)]
    positions = sorted({r["position"] for r in result.data})
    cell = {(r["track"], r["position"]): r for r in result.data}
    z, text, custom = [], [], []
    for t in tracks:
        z.append([cell[(t, p)]["rate_pct"] if (t, p) in cell else None for p in positions])
        text.append([f"{cell[(t, p)]['rate_pct']:.1f}" if (t, p) in cell and cell[(t, p)]["rate_pct"] is not None else "" for p in positions])
        custom.append([[cell[(t, p)]["detector"], cell[(t, p)]["checks"], cell[(t, p)]["ci_low_pct"], cell[(t, p)]["ci_high_pct"],
                        cell[(t, p)]["tag_code"], cell[(t, p)]["status"]] if (t, p) in cell else ["", 0, None, None, "", ""] for p in positions])
    rates = [r["rate_pct"] for r in result.data if r["rate_pct"] is not None]
    # The colour scale starts at 90%: almost every detector is above it, and lower rates all show in the darkest colour.
    low = max(90.0, min(rates)) if rates else 90.0
    figure = go.Figure(go.Heatmap(
        x=positions, y=[TRACK_NAMES[t] for t in tracks], z=z, text=text, texttemplate="%{text}", textfont={"size": 10},
        customdata=custom, colorscale="Cividis", zmin=low, zmax=100, xgap=2, ygap=2, name="Detection rate",
        colorbar={"title": {"text": "Detection rate (%)", "side": "right"}, "ticksuffix": "%", "len": 0.9,
                  "tickvals": [low, (low + 100) / 2, 100], "ticktext": [f"{low:.0f}% or less", f"{(low + 100) / 2:.0f}%", "100%"]},
        hovertemplate="%{customdata[0]} (%{customdata[4]})<br>rate %{z:.1f}% (95% interval %{customdata[2]:.1f} to %{customdata[3]:.1f}%)"
                      "<br>%{customdata[1]:,} checks<br>%{customdata[5]}<extra></extra>"))
    weak = [r for r in result.data if r["status"] == "Unreliable"]
    if weak:
        figure.add_trace(go.Scatter(x=[r["position"] for r in weak], y=[TRACK_NAMES[r["track"]] for r in weak], mode="markers",
                                    marker={"symbol": "square-open", "size": 30, "color": FLAG_OUTLINE, "line": {"width": 3.5, "color": FLAG_OUTLINE}},
                                    name="Unreliable (below the track's normal range)", hoverinfo="skip"))
    off = [r for r in result.data if r.get("fault_reporting_off")]
    if off and current_profile() == "production":  # production marks fault reporting off in the cell (EDA shows it in the hover text)
        figure.add_trace(go.Scatter(x=[r["position"] + 0.41 for r in off], y=[TRACK_NAMES[r["track"]] for r in off], mode="markers",
                                    marker={"symbol": "circle", "size": 6, "color": "#15283D", "line": {"width": 1, "color": "#FFFFFF"}},
                                    name="Fault reporting switched off", hoverinfo="skip"))
    figure = _base(result, 440, figure, bottom=130)
    blank = [r for r in result.data if not r["checks"]]
    if blank and current_profile() != "production":  # production names the blank cells behind the info icon
        figure.add_annotation(x=1, y=0, xref="paper", yref="paper", xanchor="right", yanchor="top", yshift=-62, showarrow=False,
                              font={"size": 11, "color": "#526174"},
                              text="Blank cells: no checks (both neighbours silent, " + ", ".join(f"{r['track']} {r['position']}" for r in blank) + ")")
    figure.update_xaxes(title="Detector number along the track (1 = lowest kilometre)", dtick=1, showgrid=False, range=[0.5, max(positions) + 0.5])
    figure.update_yaxes(title="Track", showgrid=False, automargin=True)
    figure.update_layout(showlegend=bool(weak) or (bool(off) and current_profile() == "production"), legend={"orientation": "h", "x": 1, "xanchor": "right", "y": 1.0, "yanchor": "bottom", "font": {"size": 11}})
    return figure


def detection_weekly_chart(result):
    """H-C2: weekly detection rate per track; the strike week is annotated."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    for t in TRACK_NAMES:
        rows = [r for r in result.data if r["track_code"] == t]
        if not rows:
            continue
        figure.add_trace(go.Scatter(x=[r["week"] for r in rows], y=[r["rate_pct"] for r in rows], mode="lines+markers", name=TRACK_NAMES[t],
                                    line={"color": TRACK_COLORS[t], "width": 2}, marker={"size": 6},
                                    customdata=[r["checks"] for r in rows],
                                    hovertemplate="Week of %{x|%d %b %Y}<br>" + TRACK_NAMES[t] + ": %{y:.2f}%<br>%{customdata:,} checks<extra></extra>"))
    strike = result.chart_hint.get("strike_week")
    if strike and any(r["week"] == strike for r in result.data):
        figure.add_vline(x=strike, line={"color": "#526174", "dash": "dot", "width": 1})
        figure.add_annotation(x=strike, y=1.0, yref="paper", text="Strike week (9 September, very little traffic)", showarrow=False,
                              xanchor="left", yanchor="bottom", font={"size": 11, "color": "#526174"})
    figure = _base(result, 460, figure)
    figure.update_xaxes(title="Week starting (Monday, local time)", tickformat="%d %b")
    figure.update_yaxes(title="Detection rate (%)", ticksuffix="%")
    return _side(figure, 170)


@profiled(timeline=False)
def speed_effect_chart(result):
    """H-C3: detection rate per speed band and track, bars with 95% intervals."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    bands = ["Slow", "Medium", "Fast"]
    ranges = {b["band"]: b["speed_range"] for b in result.chart_hint.get("bands", [])}
    plain = result.chart_hint.get("band_labels")
    labels = [plain[b] for b in bands] if plain else [f"{b}<br>({ranges.get(b, '')})" for b in bands]
    for t in TRACK_NAMES:
        rows = {r["band"]: r for r in result.data if r["track_code"] == t}
        if not rows:
            continue
        ys = [rows[b]["rate_pct"] if b in rows else None for b in bands]
        figure.add_trace(go.Bar(x=labels, y=ys, name=TRACK_NAMES[t], marker_color=TRACK_COLORS[t],
                                error_y={"type": "data", "symmetric": False, "color": OUTLINE, "thickness": 1.2, "width": 3,
                                         "array": [(rows[b]["ci_high_pct"] - rows[b]["rate_pct"]) if b in rows and rows[b]["rate_pct"] is not None else 0 for b in bands],
                                         "arrayminus": [(rows[b]["rate_pct"] - rows[b]["ci_low_pct"]) if b in rows and rows[b]["rate_pct"] is not None else 0 for b in bands]},
                                customdata=[[rows[b]["checks"], rows[b]["ci_low_pct"], rows[b]["ci_high_pct"]] if b in rows else [0, None, None] for b in bands],
                                hovertemplate=TRACK_NAMES[t] + ", %{x}<br>rate %{y:.2f}% (95% interval %{customdata[1]:.2f} to %{customdata[2]:.2f}%)"
                                              "<br>%{customdata[0]:,} checks<extra></extra>"))
    values = [r["ci_low_pct"] for r in result.data if r["ci_low_pct"] is not None]
    figure = _base(result, 480, figure)
    figure.update_layout(barmode="group")
    figure.update_xaxes(title="Passage speed band (from detector timing)" if plain else "Speed band (passage speed from detector timing, km/h)")
    bottom_axis = max(0, int((min(values) if values else 80) - 3))
    figure.update_yaxes(title=f"Detection rate (%, axis starts at {bottom_axis}%)", ticksuffix="%", range=[bottom_axis, 100.5])
    return _side(figure, 170)


@profiled(timeline=False)
def counter_validation_chart(result):
    """H-C4: per detector, our misses (x) against the increase of the system's missed-detection counter (y)."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    for t in TRACK_NAMES:
        rows = [r for r in result.data if r["track"] == t]
        if not rows:
            continue
        figure.add_trace(go.Scatter(x=[r["our_misses"] for r in rows], y=[r["counter_increase"] for r in rows], mode="markers", name=TRACK_NAMES[t],
                                    marker={"color": TRACK_COLORS[t], "size": 9, "line": {"width": 0.5, "color": OUTLINE}},
                                    customdata=[[r["detector"], r["tag_code"], r["checks"], "yes" if r["fault_reporting_off"] else "no"] for r in rows],
                                    hovertemplate="%{customdata[0]} (%{customdata[1]})<br>our misses %{x:,}<br>counter increase %{y:,.0f}"
                                                  "<br>%{customdata[2]:,} checks<br>fault reporting switched off: %{customdata[3]}<extra></extra>"))
    ratio = next((m.value for m in result.headline if m.id == "H-S4-ratio"), None)
    top = max(r["our_misses"] for r in result.data)
    if ratio:
        figure.add_trace(go.Scatter(x=[0, top], y=[0, top * ratio], mode="lines", name=f"Overall ratio ({ratio:.2f} counts per miss)",
                                    line={"color": REFERENCE_GREY, "dash": "dash", "width": 1}, hoverinfo="skip"))
    figure = _base(result, 540, figure)
    figure.update_layout(margin={"t": figure.layout.margin.t + 36})
    figure.update_xaxes(title="Our missed detections (count)", rangemode="tozero", tickformat=",d")
    figure.update_yaxes(title={"text": "Counter increase (count)", "standoff": 12}, rangemode="tozero", tickformat=",d", automargin=True)
    return _side(figure, 220)


@profiled(timeline=False)
def false_activations_chart(result):
    """H-C5: false activations per 1,000 checks for the top 20 detectors, coloured by track."""
    rows = [r for r in result.data if r["false_per_1000"] is not None][:20]
    if not rows:
        return base(result)
    rows = rows[::-1]
    figure = go.Figure()
    for t in TRACK_NAMES:
        subset = [r for r in rows if r["track"] == t]
        if not subset:
            continue
        figure.add_trace(go.Bar(y=[r["detector"] for r in subset], x=[r["false_per_1000"] for r in subset], orientation="h", name=TRACK_NAMES[t],
                                marker_color=TRACK_COLORS[t],
                                marker_pattern_shape=(["/" if r["fault_reporting_off"] else "" for r in subset] if current_profile() == "production" else None),
                                customdata=[[r["tag_code"], r["false_activations"], r["checks"], "yes" if r["fault_reporting_off"] else "no"] for r in subset],
                                hovertemplate="%{y} (%{customdata[0]})<br>%{x:.1f} per 1,000 checks<br>%{customdata[1]:,} false activations, "
                                              "%{customdata[2]:,} checks<br>fault reporting switched off: %{customdata[3]}<extra></extra>"))
    if current_profile() == "production" and any(r["fault_reporting_off"] for r in rows):
        figure.add_trace(go.Bar(x=[None], y=[None], orientation="h", name="Hatched: fault reporting switched off",
                                marker={"color": "#FFFFFF", "pattern": {"shape": "/", "fgcolor": "#15283D"}, "line": {"color": "#15283D", "width": 1}}))
    figure = _base(result, max(460, 26 * len(rows) + 230), figure)
    figure.update_xaxes(title="False activations per 1,000 checks", rangemode="tozero")
    figure.update_yaxes(title="Detector", categoryorder="array", categoryarray=[r["detector"] for r in rows], automargin=True)
    return _side(figure, 170)


@profiled(timeline=True)
def passage_chart(result):
    """H-C6: the detectors of one track in order (y), time (x), detections as bars and missed checks as crosses."""
    if not result.data:
        return base(result)
    hint = result.chart_hint
    order = hint.get("order") or sorted({r["detector"] for r in result.data})
    track = hint.get("track", "AB")
    figure = go.Figure()
    groups = (("Detection", False, TRACK_COLORS.get(track, "#0072B2"), "Detection"),
              ("Detection", True, SELECTED, f"Detection at {hint.get('detector_name', 'the chosen detector')}"))
    for kind, selected, color, name in groups:
        rows = [r for r in result.data if r["kind"] == kind and r["selected"] == selected]
        if not rows:
            continue
        xs, ys, custom = [], [], []
        for r in rows:
            xs += [r["time_local"][:19], r["end_local"][:19], None]
            ys += [r["detector"], r["detector"], None]
            custom += [[r["tag_code"], r["duration_s"]]] * 2 + [[None, None]]
        figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"color": color, "width": 9}, name=name, customdata=custom,
                                    hovertemplate="%{y} (%{customdata[0]})<br>%{x|%H:%M:%S}<br>held %{customdata[1]:.0f} seconds<extra></extra>"))
    missed = [r for r in result.data if r["kind"] == "Missed check"]
    if missed:
        figure.add_trace(go.Scatter(x=[r["time_local"][:19] for r in missed], y=[r["detector"] for r in missed], mode="markers", name="Missed check (silent detector)",
                                    marker={"symbol": "x", "size": 13, "color": MISSED, "line": {"width": 2, "color": MISSED}},
                                    customdata=[[r["tag_code"], r.get("speed_kmh")] for r in missed],
                                    hovertemplate="%{y} (%{customdata[0]})<br>missed around %{x|%H:%M:%S}<br>passage speed %{customdata[1]:.0f} km/h<extra></extra>"))
    figure = _base(result, max(520, 22 * len(order) + 240), figure)
    figure.update_xaxes(title="Time (local, Europe/Amsterdam)", tickformat="%H:%M")
    figure.update_yaxes(title="Detector (in order along the track)", categoryorder="array", categoryarray=order, automargin=True,
                        tickmode="array", tickvals=order, ticktext=hint.get("order_short") or order)
    return _side(figure, 240)


@profiled(timeline=True)
def detector_daily_chart(result):
    """H-C7: one detector's daily detection rate with the 95% interval band; outages from Silent outages as grey reference bands."""
    if not result.data:
        return base(result)
    rows = result.data
    xs = [r["date"] for r in rows]
    figure = go.Figure()
    figure.add_trace(go.Scatter(x=xs + xs[::-1], y=[r["ci_high_pct"] for r in rows] + [r["ci_low_pct"] for r in rows][::-1], fill="toself",
                                fillcolor="rgba(0,114,178,0.18)", line={"width": 0}, name="95% interval", hoverinfo="skip"))
    figure.add_trace(go.Scatter(x=xs, y=[r["rate_pct"] for r in rows], mode="lines+markers", name="Daily detection rate", line={"color": "#0072B2", "width": 1.6},
                                marker={"size": 4}, customdata=[[r["checks"], r["ci_low_pct"], r["ci_high_pct"]] for r in rows],
                                hovertemplate="%{x|%d %b %Y}<br>rate %{y:.1f}% (95% interval %{customdata[1]:.1f} to %{customdata[2]:.1f}%)"
                                              "<br>%{customdata[0]:,} checks<extra></extra>"))
    bands = result.chart_hint.get("outages") or []
    for band in bands:
        figure.add_vrect(x0=band["start_local"][:19], x1=band["end_local"][:19], fillcolor=REFERENCE_GREY, opacity=0.25, line_width=0, layer="below")
    if bands:
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", marker={"symbol": "square", "size": 12, "color": REFERENCE_GREY},
                                    name="Outage (reference, see Silent outages)"))
    figure = _base(result, 460, figure)
    figure.update_xaxes(title=TIME_TITLE, tickformat="%d %b")
    figure.update_yaxes(title="Detection rate (%)", ticksuffix="%", range=[max(0, min(r["ci_low_pct"] for r in rows) - 2), 101])
    return _side(figure, 230)


def watchlist_chart(result):
    """H-C8: drop of the 7-day rate below the earlier median for the flagged detectors, coloured by track."""
    if not result.data:
        return base(result)
    rows = sorted(result.data, key=lambda r: r["drop_pct"])
    figure = go.Figure()
    for t in TRACK_NAMES:
        subset = [r for r in rows if r["track"] == t]
        if not subset:
            continue
        figure.add_trace(go.Bar(y=[r["detector"] for r in subset], x=[r["drop_pct"] for r in subset], orientation="h", name=TRACK_NAMES[t],
                                marker_color=TRACK_COLORS[t],
                                customdata=[[r["rate_7d_pct"], r["baseline_pct"], r["flagged_since"], r["tag_code"], r["checks_7d"]] for r in subset],
                                hovertemplate="%{y} (%{customdata[3]})<br>drop %{x:.2f} percentage points<br>last 7 days %{customdata[0]:.2f}% "
                                              "(%{customdata[4]:,} checks), earlier median %{customdata[1]:.2f}%<br>flagged since %{customdata[2]}<extra></extra>"))
    figure = _base(result, max(400, 34 * len(rows) + 250), figure)
    figure.update_xaxes(title="Drop of the 7-day rate below the earlier median (percentage points)", rangemode="tozero")
    figure.update_yaxes(title="Detector", categoryorder="array", categoryarray=[r["detector"] for r in rows], automargin=True)
    return _side(figure, 170)


def backtest_chart(result):
    """H-C9: lead time from a detector's first reliability drop to its next failure or outage, one dot per flagged detector."""
    rows = [r for r in result.data if r["lead_days"] is not None]
    if not result.data:
        return base(result)
    rows = sorted(rows, key=lambda r: r["lead_days"])
    figure = go.Figure()
    groups = (("Followed within 14 days", True, "#117733"), ("Later failure or outage", False, "#AA4499"))
    for name, followed, color in groups:
        subset = [r for r in rows if r["followed"] == followed]
        if not subset:
            continue
        figure.add_trace(go.Scatter(x=[r["lead_days"] for r in subset], y=[r["detector"] for r in subset], mode="markers", name=name,
                                    marker={"color": color, "size": 11, "line": {"width": 0.5, "color": OUTLINE}},
                                    customdata=[[r["first_drop"], r["next_event"], r["event_kind"], r["tag_code"]] for r in subset],
                                    hovertemplate="%{y} (%{customdata[3]})<br>first drop %{customdata[0]}<br>next %{customdata[2]}: %{customdata[1]}"
                                                  "<br>lead time %{x:.1f} days<extra></extra>"))
    figure.add_vline(x=14, line={"color": "#526174", "dash": "dot", "width": 1})
    figure.add_annotation(x=14, y=1.0, yref="paper", text="14-day horizon", showarrow=False, xanchor="left", yanchor="bottom", font={"size": 11, "color": "#526174"})
    none = len(result.data) - len(rows)
    if none:
        figure.add_annotation(x=1, y=1.0, xref="paper", yref="paper", xanchor="right", yanchor="bottom", showarrow=False,
                              text=f"{none} flagged detector{'s' if none != 1 else ''} had no later failure or outage", font={"size": 11, "color": "#526174"})
    order = [r["detector"] for r in rows]
    figure = _base(result, max(420, 24 * len(order) + 260), figure, bottom=130)
    figure.update_xaxes(title="Lead time from the first drop to the next failure or outage (days)", rangemode="tozero")
    figure.update_yaxes(title="Detector", categoryorder="array", categoryarray=order[::-1], automargin=True)
    return _side(figure, 200)


CHARTS = {"H-C1": detection_heatmap_chart, "H-C2": detection_weekly_chart, "H-C3": speed_effect_chart, "H-C4": counter_validation_chart,
          "H-C5": false_activations_chart, "H-C6": passage_chart, "H-C7": detector_daily_chart, "H-C8": watchlist_chart, "H-C9": backtest_chart}
CHART_FUNCTION = {"H-C1": "detection_heatmap", "H-C2": "detection_weekly", "H-C3": "speed_effect", "H-C4": "counter_validation",
                  "H-C5": "false_activations", "H-C6": "passage_view", "H-C7": "detector_daily_rate", "H-C8": "reliability_watchlist",
                  "H-C9": "reliability_backtest"}


def register_charts():
    from ..registry import attach_charts
    for chart_id, function_id in CHART_FUNCTION.items():
        attach_charts(function_id, CHARTS[chart_id])
