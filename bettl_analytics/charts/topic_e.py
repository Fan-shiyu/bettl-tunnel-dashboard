"""Topic E charts (E-C1 to E-C10), built only from registered analysis results (no computation of numbers here)."""
from __future__ import annotations

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..registry import attach_charts
from ..style import current_profile
from .common import base, profiled

DIRECTION_COLORS = {"clockwise": "#0072B2", "anticlockwise": "#E69F00"}
DIRECTION_FILL = {"clockwise": "rgba(0,114,178,0.12)", "anticlockwise": "rgba(230,159,0,0.14)"}
DIRECTION_NAMES = {"clockwise": "Clockwise", "anticlockwise": "Anticlockwise"}
TREND_COLORS = {"clockwise": "#332288", "anticlockwise": "#AA4499"}
TUBE_COLORS = {1: "#117733", 2: "#CC79A7"}
SUCCESS, FAILURE = "#009E73", "#D55E00"
REASON_COLORS = {"Peer outlier": "#882255", "Current drift (indicative)": "#44AA99", "Start failures": "#D55E00"}
GREY_BAND = "rgba(153,153,153,0.22)"
TEXT = "#526174"
SIDE_LEGEND = {"orientation": "v", "x": 1.01, "xanchor": "left", "y": 1, "yanchor": "top", "font": {"size": 11}, "maxheight": 0.95}
TIME_TITLE = "Time (local, Europe/Amsterdam)"
DATE_TITLE = "Date (local, Europe/Amsterdam)"
GROUP_ORDER = ("Outer fans (1 and 16, both tubes)", "Inner fans, tube 1", "Inner fans, tube 2")


def _naive(text):
    """Local ISO timestamp without its offset, so Plotly shows the local wall-clock time."""
    return str(text)[:19].replace("T", " ") if text else None


def _side(figure, right=200):
    figure.update_layout(legend=SIDE_LEGEND, margin={"r": right})
    return figure


def _fan_order(rows):
    """Fans ordered by peer group, then tube and position (top to bottom)."""
    keyed = sorted(rows, key=lambda r: (GROUP_ORDER.index(r["fan_group"]) if r.get("fan_group") in GROUP_ORDER else 9, r["tube"], r["position"]))
    seen, out = set(), []
    for r in keyed:
        if r["fan"] not in seen:
            seen.add(r["fan"])
            out.append(r["fan"])
    return out


def fingerprint_chart(result):
    """E-C1: one dot per fan and direction (steady current), peer band per group, outliers outlined, fans without runs marked."""
    dots = result.chart_hint.get("dots", [])
    if not result.data:
        return base(result)
    order = list(reversed(_fan_order(result.data)))
    figure = go.Figure()
    xs = [d["steady_a"] for d in dots] + [b["band_low_a"] for b in result.chart_hint.get("bands", []) if b["band_low_a"] is not None] \
        + [b["band_high_a"] for b in result.chart_hint.get("bands", []) if b["band_high_a"] is not None]
    low = min(xs) if xs else 0
    high = max(xs) if xs else 100
    pad = max((high - low) * 0.15, 2)
    group_rows = {}
    for r in result.data:
        group_rows.setdefault(r["fan_group"], []).append(order.index(r["fan"]))
    for band in result.chart_hint.get("bands", []):
        rows = group_rows.get(band["group"])
        if not rows or band["band_low_a"] is None:
            continue
        figure.add_shape(type="rect", x0=band["band_low_a"], x1=band["band_high_a"], y0=min(rows) - 0.45, y1=max(rows) + 0.45,
                         fillcolor=DIRECTION_FILL[band["direction"]], line={"width": 0}, layer="below")
    for direction in ("clockwise", "anticlockwise"):
        part = [d for d in dots if d["direction"] == direction]
        if not part:
            continue
        figure.add_trace(go.Scatter(
            x=[d["steady_a"] for d in part], y=[order.index(d["fan"]) for d in part], mode="markers", name=f"{DIRECTION_NAMES[direction]} steady current",
            marker={"color": DIRECTION_COLORS[direction], "size": [13 if d["outlier"] else 10 for d in part],
                    "line": {"color": ["#15283D" if d["outlier"] else "rgba(0,0,0,0)" for d in part], "width": 2.5}},
            customdata=[[d["fan"], d["n_runs"], d["peer_z"] if d["peer_z"] is not None else "not available", d["group_median_a"], d["object_key"]] for d in part],
            hovertemplate="%{customdata[0]} (%{customdata[4]})<br>" + DIRECTION_NAMES[direction] + ": %{x:.1f} A over %{customdata[1]} runs"
                          "<br>Peer median %{customdata[3]:.1f} A, robust z %{customdata[2]}<extra></extra>"))
    for direction in ("clockwise", "anticlockwise"):
        if any(b["direction"] == direction and b["band_low_a"] is not None for b in result.chart_hint.get("bands", [])):
            figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=f"Peer band, {DIRECTION_NAMES[direction].lower()} (median ± 3.5 robust deviations)",
                                        marker={"symbol": "square", "size": 14, "color": DIRECTION_FILL[direction].replace("0.12", "0.35").replace("0.14", "0.4")}))
    if any(d["outlier"] for d in dots):
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Peer outlier (outlined)",
                                    marker={"size": 13, "color": "rgba(0,0,0,0)", "line": {"color": "#15283D", "width": 2.5}}))
    no_runs = [r for r in result.data if not r["valid_runs"]]
    if no_runs:
        figure.add_trace(go.Scatter(
            x=[low - pad * 0.6] * len(no_runs), y=[order.index(r["fan"]) for r in no_runs], mode="markers+text", name="No runs with current",
            marker={"symbol": "x-thin", "size": 10, "color": TEXT, "line": {"width": 2, "color": TEXT}},
            text=["no runs (see Pumps and standby assets)" if r["fan"] == "Tube 1 fan 14" else "no runs with current in this selection"
                  for r in no_runs], textposition="middle right", textfont={"size": 11, "color": TEXT},
            hovertemplate="%{y}<extra></extra>"))
    figure = base(result, height=max(560, 24 * len(order) + 260), figure=figure, bottom=120)
    figure.update_yaxes(tickmode="array", tickvals=list(range(len(order))), ticktext=order, title="Fan", range=[-0.7, len(order) - 0.3], automargin=True)
    figure.update_xaxes(title="Steady current (A)", range=[low - pad, high + pad])
    for label, rows in group_rows.items():
        figure.add_annotation(text=label, x=1, xref="paper", xanchor="right", y=max(rows) + 0.5, yanchor="bottom", showarrow=False,
                              font={"size": 11, "color": TEXT})
    return _side(figure, 250)


def operation_heatmap_chart(result):
    """E-C2: running minutes by hour of day and month, night test window outlined."""
    if not result.data:
        return base(result)
    months = list(dict.fromkeys(r["month_label"] for r in result.data))
    z = [[next((r["running_minutes"] for r in result.data if r["month_label"] == m and r["hour"] == h), 0) for h in range(24)] for m in months]
    figure = go.Figure(go.Heatmap(z=z, x=list(range(24)), y=months, colorscale="Blues", colorbar={"title": {"text": "Running minutes"}},
                                  hovertemplate="%{y}, %{x}:00 to %{x}:59<br>%{z:,.0f} running minutes<extra></extra>", name="Running minutes"))
    figure = base(result, height=max(420, 50 * len(months) + 260), figure=figure, bottom=110)
    figure.add_shape(type="rect", x0=0.5, x1=2.5, y0=-0.5, y1=len(months) - 0.5, line={"color": FAILURE, "width": 2.5, "dash": "dash"}, fillcolor="rgba(0,0,0,0)")
    figure.add_annotation(text="Night test window (01:00 to 03:00)", x=0.5, y=-0.5, xanchor="left", yanchor="bottom", showarrow=False,
                          font={"size": 11, "color": FAILURE})
    figure.update_xaxes(title="Hour of day (local, Europe/Amsterdam)", tickmode="array", tickvals=list(range(0, 24, 2)),
                        ticktext=[f"{h:02d}:00" for h in range(0, 24, 2)], showgrid=False)
    figure.update_yaxes(title="Month", autorange="reversed", showgrid=False)
    return figure


def direction_chart(result):
    """E-C3: paired dots per inner fan, clockwise against anticlockwise."""
    if not result.data:
        return base(result)
    rows = sorted(result.data, key=lambda r: (r["tube"], r["position"]), reverse=True)
    names = [r["fan"] for r in rows]
    figure = go.Figure()
    for r in rows:
        figure.add_trace(go.Scatter(x=[r["clockwise_a"], r["anticlockwise_a"]], y=[r["fan"], r["fan"]], mode="lines", line={"color": "#B8C2CE", "width": 2},
                                    showlegend=False, hoverinfo="skip"))
    for direction, key in (("clockwise", "clockwise_a"), ("anticlockwise", "anticlockwise_a")):
        runs = "runs_cw" if direction == "clockwise" else "runs_acw"
        figure.add_trace(go.Scatter(x=[r[key] for r in rows], y=names, mode="markers", name=DIRECTION_NAMES[direction],
                                    marker={"color": DIRECTION_COLORS[direction], "size": 11},
                                    customdata=[[r[runs], r["difference_a"], r["object_key"]] for r in rows],
                                    hovertemplate="%{y} (%{customdata[2]})<br>" + DIRECTION_NAMES[direction] + ": %{x:.1f} A over %{customdata[0]} runs"
                                                  "<br>Clockwise minus anticlockwise: %{customdata[1]:+.1f} A<extra></extra>"))
    figure = base(result, height=max(460, 26 * len(rows) + 240), figure=figure, bottom=110)
    figure.update_xaxes(title="Steady current (A)")
    figure.update_yaxes(title="Inner fan", automargin=True)
    return _side(figure, 170)


def start_peak_chart(result):
    """E-C4: start peak against steady current per run, coloured by tube; runs of peer-outlier fans labelled."""
    if not result.data:
        return base(result)
    figure = go.Figure()
    for tube in (1, 2):
        part = [r for r in result.data if r["tube"] == tube]
        if not part:
            continue
        figure.add_trace(go.Scatter(
            x=[r["steady_a"] for r in part], y=[r["start_peak_a"] for r in part], mode="markers", name=f"Tube {tube} runs",
            marker={"color": TUBE_COLORS[tube], "size": 7, "opacity": 0.75, "line": {"color": ["#15283D" if r["outlier_fan"] else "rgba(0,0,0,0)" for r in part], "width": 1.5}},
            customdata=[[r["fan"], _naive(r["start_local"]), r["direction"], r["run_type"], r["object_key"]] for r in part],
            hovertemplate="%{customdata[0]} (%{customdata[4]})<br>%{customdata[1]}, %{customdata[2]}, %{customdata[3]}"
                          "<br>Steady %{x:.1f} A, start peak %{y:.0f} A<extra></extra>"))
    labelled = [r for r in result.data if r["outlier_fan"]]
    seen = set()
    for r in labelled:
        if r["fan"] in seen:
            continue
        seen.add(r["fan"])
        figure.add_annotation(x=r["steady_a"], y=r["start_peak_a"], text=f"{r['fan']} (peer outlier)", showarrow=True, arrowhead=0, ax=40, ay=-30,
                              font={"size": 11, "color": "#15283D"})
    figure = base(result, height=560, figure=figure, bottom=110)
    figure.update_xaxes(title="Steady current (A)")
    figure.update_yaxes(title="Start peak (A)", rangemode="tozero")
    return _side(figure, 150)


def operation_triggers_chart(result):
    """E-C5: running share of operational runs by tunnel temperature band and hour of day (June to September)."""
    if not result.data:
        return base(result)
    bands = sorted({(r["band_low_c"], r["temp_band"]) for r in result.data})
    labels = [b[1] for b in bands]
    lookup = {(r["temp_band"], r["hour"]): r for r in result.data}
    z = [[(lookup.get((label, h)) or {}).get("share_pct") for h in range(24)] for label in labels]
    custom = [[[(lookup.get((label, h)) or {}).get("running_minutes", 0), (lookup.get((label, h)) or {}).get("minutes", 0)] for h in range(24)] for label in labels]
    figure = go.Figure(go.Heatmap(z=z, x=list(range(24)), y=labels, colorscale="YlOrRd", customdata=custom, colorbar={"title": {"text": "Running share (%)"}},
                                  hovertemplate="%{y}, %{x}:00<br>Running share %{z:.1f}%<br>%{customdata[0]:,} of %{customdata[1]:,} tube-minutes<extra></extra>",
                                  name="Running share"))
    figure = base(result, height=max(460, 26 * len(labels) + 260), figure=figure, bottom=110)
    figure.update_xaxes(title="Hour of day (local, Europe/Amsterdam)", tickmode="array", tickvals=list(range(0, 24, 2)),
                        ticktext=[f"{h:02d}:00" for h in range(0, 24, 2)], showgrid=False)
    figure.update_yaxes(title="Tunnel temperature (°C)", showgrid=False, automargin=True)
    return figure


def start_reliability_chart(result):
    """E-C6: commanded starts per fan split into successful and failed (failures highlighted)."""
    if not result.data:
        return base(result)
    rows = list(reversed(result.data))
    names = [r["fan"] for r in rows]
    figure = go.Figure()
    figure.add_trace(go.Bar(y=names, x=[r["successful"] for r in rows], orientation="h", name="Successful starts", marker_color=SUCCESS,
                            customdata=[[r["commanded"], r["median_response_s"] or 0, r["object_key"]] for r in rows],
                            hovertemplate="%{y} (%{customdata[2]})<br>%{x} of %{customdata[0]} commanded starts succeeded"
                                          "<br>Median response %{customdata[1]:.0f} s<extra></extra>"))
    figure.add_trace(go.Bar(y=names, x=[r["failures"] for r in rows], orientation="h", name="Start failures", marker_color=FAILURE,
                            text=[str(r["failures"]) if r["failures"] else "" for r in rows], textposition="outside", cliponaxis=False,
                            customdata=[[r["commanded"], r["object_key"]] for r in rows],
                            hovertemplate="%{y} (%{customdata[1]})<br>%{x} of %{customdata[0]} commanded starts failed<extra></extra>"))
    figure = base(result, height=max(440, 26 * len(rows) + 230), figure=figure, bottom=110)
    largest = max(r["commanded"] for r in rows)
    figure.update_layout(barmode="stack")
    figure.update_xaxes(title="Commanded starts (count)", rangemode="tozero", range=[0, largest * 1.12 + 1], dtick=1 if largest <= 10 else None)
    figure.update_yaxes(title="Fan or tube", automargin=True)
    return _side(figure, 160)


def run_profile_chart(result):
    """E-C7: minute average with the Min to Max band, running-state bands, test window and command markers."""
    hint = result.chart_hint
    figure = go.Figure()
    if result.data:
        x = [_naive(r["ts_local"]) for r in result.data]
        figure.add_trace(go.Scatter(x=x, y=[r["max_a"] for r in result.data], mode="lines", line={"width": 0}, showlegend=False, hoverinfo="skip"))
        figure.add_trace(go.Scatter(x=x, y=[r["min_a"] for r in result.data], mode="lines", line={"width": 0}, fill="tonexty",
                                    fillcolor="rgba(0,114,178,0.18)", name="Lowest to highest current in the minute", hoverinfo="skip"))
        figure.add_trace(go.Scatter(x=x, y=[r["avg_a"] for r in result.data], mode="lines+markers", name="Average current in the minute",
                                    line={"color": "#0072B2", "width": 2}, marker={"size": 5},
                                    customdata=[[r["min_a"], r["max_a"], "running" if r["running"] else "not running"] for r in result.data],
                                    hovertemplate="%{x|%d %b %H:%M}<br>Average %{y:.1f} A (lowest %{customdata[0]}, highest %{customdata[1]})"
                                                  "<br>Logged state: %{customdata[2]}<extra></extra>"))
    figure = base(result, height=520, figure=figure, bottom=130)
    for state in hint.get("states", []):
        figure.add_vrect(x0=_naive(state["start_local"]), x1=_naive(state["end_local"]), fillcolor="rgba(0,158,115,0.15)", line_width=0, layer="below")
    if hint.get("states"):
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Logged running state", marker={"symbol": "square", "size": 14, "color": "rgba(0,158,115,0.4)"}))
    test = hint.get("test")
    if test:
        color = FAILURE if test["outcome"] == "failed" else SUCCESS
        figure.add_vrect(x0=_naive(test["start_local"]), x1=_naive(test["end_local"]), line={"color": color, "width": 2, "dash": "dash"},
                         fillcolor="rgba(0,0,0,0)", layer="above")
        figure.add_annotation(x=_naive(test["start_local"]), y=1, yref="paper", yanchor="bottom", xanchor="left", showarrow=False,
                              text=f"Automatic test: {test['outcome']} after {test['minutes_to_outcome'] * 60:.0f} s (outcome from Pumps and standby assets)"
                              if test.get("minutes_to_outcome") is not None and test["minutes_to_outcome"] < 1 else
                              f"Automatic test: {test['outcome']} (outcome from Pumps and standby assets)", font={"size": 11, "color": color})
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="lines", name=f"Test window ({test['outcome']})", line={"color": color, "dash": "dash", "width": 2}))
    commands = hint.get("commands", [])
    if commands:
        ys = [r["max_a"] for r in result.data if r["max_a"] is not None]
        top = (max(ys) if ys else 10) * 1.05 + 1
        figure.add_trace(go.Scatter(x=[_naive(c["ts_local"]) for c in commands], y=[top] * len(commands), mode="markers", name="Command",
                                    marker={"symbol": "triangle-down", "size": 12, "color": "#882255"}, customdata=[c["command"] for c in commands],
                                    hovertemplate="%{x|%d %b %H:%M:%S}<br>Command: %{customdata}<extra></extra>"))
    if hint.get("low_limit_a") is not None:
        figure.add_hline(y=hint["low_limit_a"], line={"color": "#999999", "dash": "dot", "width": 1.5},
                         annotation_text=f"Low-current setting {hint['low_limit_a']:g} A (control system, reference)", annotation_position="top right",
                         annotation_font={"size": 10, "color": TEXT})
    figure.update_xaxes(title=TIME_TITLE, tickformat="%H:%M<br>%d %b")
    figure.update_yaxes(title="Motor current (A)", rangemode="tozero")
    return _side(figure, 230)


def current_history_chart(result):
    """E-C8: steady current per run over time with the peer band, the drift line and unavailability bands (reference)."""
    hint = result.chart_hint
    figure = go.Figure()
    for direction in ("clockwise", "anticlockwise"):
        part = [r for r in result.data if r["direction"] == direction]
        if not part:
            continue
        figure.add_trace(go.Scatter(x=[_naive(r["start_local"]) for r in part], y=[r["steady_a"] for r in part], mode="markers",
                                    name=f"{DIRECTION_NAMES[direction]} runs", marker={"color": DIRECTION_COLORS[direction], "size": 8},
                                    customdata=[[r["run_type"], r["duration_min"]] for r in part],
                                    hovertemplate="%{x|%d %b %Y %H:%M}<br>Steady current %{y:.1f} A<br>%{customdata[0]}, %{customdata[1]:.0f} min<extra></extra>"))
    for trend in hint.get("trends", []):
        figure.add_trace(go.Scatter(x=[_naive(trend["start_local"]), _naive(trend["end_local"])], y=[trend["y0"], trend["y1"]], mode="lines",
                                    name=f"Trend, {trend['direction']} ({trend['slope_a_per_30d']:+.2f} A per 30 days{', flagged' if trend['flag'] else ''})",
                                    line={"color": TREND_COLORS[trend["direction"]], "width": 2.5, "dash": "solid" if trend["flag"] else "dot"}, hoverinfo="skip"))
    figure = base(result, height=520, figure=figure, bottom=130)
    if not result.data:
        return figure
    for band in hint.get("bands", []):
        if band["band_low_a"] is None:
            continue
        figure.add_hrect(y0=band["band_low_a"], y1=band["band_high_a"], fillcolor=DIRECTION_FILL[band["direction"]], line_width=0, layer="below")
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=f"Peer band, {band['direction']}",
                                    marker={"symbol": "square", "size": 14, "color": DIRECTION_FILL[band["direction"]].replace("0.12", "0.35").replace("0.14", "0.4")}))
    for outage in hint.get("outages", []):
        figure.add_vrect(x0=_naive(outage["start_local"]), x1=_naive(outage["end_local"]), fillcolor=GREY_BAND, line_width=0, layer="below")
    if hint.get("outages"):
        figure.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Unavailable (reference, Silent outages)",
                                    marker={"symbol": "square", "size": 14, "color": "rgba(153,153,153,0.5)"}))
    figure.update_xaxes(title=DATE_TITLE, tickformat="%d %b")
    figure.update_yaxes(title="Steady current (A)")
    return _side(figure, 260)


def watchlist_chart(result):
    """E-C9: bars of peer deviation, drift and start failures for flagged fans."""
    if not result.data:
        return base(result)
    panels = [("Peer outlier", "Peer deviation (robust z)"), ("Current drift (indicative)", "Drift (A per 30 days)"), ("Start failures", "Start failures (count)")]
    present = [p for p in panels if any(r["reason"] == p[0] for r in result.data)]
    figure = make_subplots(rows=1, cols=len(present), shared_yaxes=True, horizontal_spacing=0.08)
    labels = list(dict.fromkeys(f"{r['fan']}" + (f", {r['direction']}" if r["direction"] else "") for r in result.data))
    for index, (reason, title) in enumerate(present, 1):
        part = [r for r in result.data if r["reason"] == reason]
        figure.add_trace(go.Bar(y=[f"{r['fan']}" + (f", {r['direction']}" if r["direction"] else "") for r in part], x=[r["value"] for r in part], orientation="h",
                                name=reason, marker_color=REASON_COLORS[reason], text=[f"{r['value']:.2f}" if isinstance(r["value"], float) else str(r["value"]) for r in part],
                                textposition="outside", cliponaxis=False, customdata=[[r["since"], r["object_key"]] for r in part],
                                hovertemplate="%{y} (%{customdata[1]})<br>" + reason + ": %{x:.2f}<br>Since %{customdata[0]}<extra></extra>"), row=1, col=index)
        figure.update_xaxes(title_text=title, row=1, col=index, rangemode="tozero")
    figure = base(result, height=max(380, 40 * len(labels) + 260), figure=figure, bottom=120)
    figure.update_yaxes(title_text="Fan", row=1, col=1, automargin=True, categoryorder="array", categoryarray=list(reversed(labels)))
    return _side(figure, 200)


@profiled(timeline=False)
def test_profile_chart(result):
    """E-C10: current per fan during its 1 October test run, by direction; failed tests marked (outcome from Pumps and standby assets)."""
    if not result.data:
        return base(result)
    rows = sorted(result.data, key=lambda r: (r["tube"], r["position"]), reverse=True)
    names = [r["fan"] for r in rows]
    figure = go.Figure()
    for direction in ("clockwise", "anticlockwise", "No running state logged"):
        part = [r for r in rows if r["direction"] == direction and r["current_a"] is not None]
        if not part:
            continue
        color = DIRECTION_COLORS.get(direction, "#999933")
        figure.add_trace(go.Scatter(x=[r["current_a"] for r in part], y=[r["fan"] for r in part], mode="markers",
                                    name=f"{DIRECTION_NAMES.get(direction, direction)} test current", marker={"color": color, "size": 11},
                                    customdata=[[r["current_minutes"], r["peer_z"] if r["peer_z"] is not None else "not available", r["test_outcome"], r["object_key"]] for r in part],
                                    hovertemplate="%{y} (%{customdata[3]})<br>%{x:.1f} A over %{customdata[0]} minutes<br>Robust z %{customdata[1]}"
                                                  "<br>Test %{customdata[2]}<extra></extra>"))
    failed = [r for r in rows if r["test_outcome"] == "Failed"]
    values = [r["current_a"] for r in rows if r["current_a"] is not None]
    low = min(values) if values else 0
    if failed:
        figure.add_trace(go.Scatter(x=[r["current_a"] if r["current_a"] is not None else low - 6 for r in failed], y=[r["fan"] for r in failed],
                                    mode="markers+text", name="Test failed" if current_profile() == "production" else "Test failed (outcome from Pumps and standby assets)",
                                    marker={"symbol": "circle-open", "size": 20, "color": FAILURE, "line": {"width": 3}},
                                    text=["failed, no full minute of current" if r["current_a"] is None else "failed" for r in failed], textposition="middle right",
                                    textfont={"size": 11, "color": FAILURE},
                                    customdata=[[r["minutes_to_outcome"] * 60 if r["minutes_to_outcome"] is not None else 0, r["object_key"]] for r in failed],
                                    hovertemplate="%{y} (%{customdata[1]})<br>Test failed after %{customdata[0]:.0f} seconds<extra></extra>"))
    figure = base(result, height=max(560, 22 * len(rows) + 260), figure=figure, bottom=120)
    high = max(values) if values else 100
    if any(r["current_a"] is None for r in failed):
        figure.add_vline(x=low - 3, line={"color": "#999999", "dash": "dot", "width": 1.5})
        figure.add_annotation(x=low - 3, y=1, yref="paper", xanchor="right", yanchor="bottom", showarrow=False,
                              text="No current measured (left of the line)", font={"size": 10, "color": TEXT})
    figure.update_xaxes(title="Current during the test (A)", range=[low - 10, high + 12])
    figure.update_yaxes(title="Fan", automargin=True, categoryorder="array", categoryarray=names)
    return _side(figure, 250)


def register_charts():
    attach_charts("fan_fingerprint", fingerprint_chart)
    attach_charts("fan_operation_heatmap", operation_heatmap_chart)
    attach_charts("direction_asymmetry", direction_chart)
    attach_charts("start_peak_scatter", start_peak_chart)
    attach_charts("operation_triggers", operation_triggers_chart)
    attach_charts("start_reliability", start_reliability_chart)
    attach_charts("fan_run_profile", run_profile_chart)
    attach_charts("fan_current_history", current_history_chart)
    attach_charts("fan_watchlist", watchlist_chart)
    attach_charts("test_current_profile", test_profile_chart)


CHARTS = {"E-C1": ("fan_fingerprint", fingerprint_chart), "E-C2": ("fan_operation_heatmap", operation_heatmap_chart),
          "E-C3": ("direction_asymmetry", direction_chart), "E-C4": ("start_peak_scatter", start_peak_chart),
          "E-C5": ("operation_triggers", operation_triggers_chart), "E-C6": ("start_reliability", start_reliability_chart),
          "E-C7": ("fan_run_profile", run_profile_chart), "E-C8": ("fan_current_history", current_history_chart),
          "E-C9": ("fan_watchlist", watchlist_chart), "E-C10": ("test_current_profile", test_profile_chart)}
