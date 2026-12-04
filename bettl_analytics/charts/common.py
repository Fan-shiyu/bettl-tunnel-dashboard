"""Shared figure frame for every topic: takeaway title, scope subtitle, one source note, empty state.

SP-1: every figure uses the "bettl" template, a transparent copy of plotly_white, so charts show
the dashboard's own background colour; axes created at any time inherit the subtle grey grid.
"""
from __future__ import annotations

import copy
import functools

import plotly.graph_objects as go
import plotly.io as pio

from ..style import (AXIS_STYLE, EMPTY_MESSAGE, PLOT_LAYOUT, PRODUCTION_MAX_HEIGHT, PRODUCTION_TIMELINE_MAX_HEIGHT, TRANSPARENT,
                     chart_profile, current_profile, scope_caption, source_note)


def _template():
    template = copy.deepcopy(pio.templates["plotly_white"])
    template.layout.update(paper_bgcolor=TRANSPARENT, plot_bgcolor=TRANSPARENT,
                           legend={"bgcolor": TRANSPARENT}, hoverlabel={"namelength": -1})
    for axis in ("xaxis", "yaxis"):
        template.layout[axis].update(**AXIS_STYLE)
    template.layout.annotationdefaults = {"bgcolor": TRANSPARENT}
    return template


pio.templates["bettl"] = _template()


def base(result, title=None, height=500, figure=None, bottom=150):
    if current_profile() == "production":
        return _production_base(result, title, height, figure, bottom)
    figure = figure or go.Figure()
    scope = result.chart_hint.get("scope_caption") or scope_caption(result)
    top = 100
    if len(scope) > 150:
        # A long scope wraps at a separator so the subtitle is never cut off at the figure edge.
        parts = scope.split(" | ")
        half, running = 0, 0
        for index, part in enumerate(parts):
            running += len(part) + 3
            if running >= len(scope) / 2:
                half = index + 1
                break
        scope = " | ".join(parts[:half]) + "<br>" + " | ".join(parts[half:])
        top = 122
    figure.update_layout(
        title={"text": f"{title or result.title}<br><sup>{scope}</sup>", "font": {"size": 20}, "x": 0},
        template="bettl", height=height, font={"family": "Arial, sans-serif", "size": 13, "color": "#15283D"},
        margin={"l": 20, "r": 36, "t": top, "b": bottom},
        legend={"orientation": "h", "y": -48 / max(height - 250, 200), "x": 0, "maxheight": 60, "bgcolor": TRANSPARENT},
        hoverlabel={"namelength": -1}, separators=".,", **PLOT_LAYOUT,
    )
    figure.update_xaxes(**AXIS_STYLE)
    figure.update_yaxes(**AXIS_STYLE)
    if not result.data:
        # Empty state: only the message, without axes or gridlines.
        figure.add_annotation(text=result.chart_hint.get("empty_message", EMPTY_MESSAGE), x=0.5, y=0.5,
                              xref="paper", yref="paper", showarrow=False, font={"size": 15})
        figure.update_xaxes(visible=False)
        figure.update_yaxes(visible=False)
        figure.update_layout(showlegend=False)
    figure.add_annotation(text=source_note(result), x=0, y=0, xref="paper", yref="paper",
                          xanchor="left", yanchor="top", yshift=-(bottom - 38), showarrow=False,
                          font={"size": 10, "color": "#526174"})
    return figure


def _production_base(result, title=None, height=500, figure=None, bottom=150):
    """Production profile: takeaway title only (no scope subtitle, no source note), compact legend, transparent background.

    The page shows the scope once (scope chip) and the source once (footer), so the chart does not repeat them.
    """
    figure = figure or go.Figure()
    text = title or result.title
    lines = text.count("<br>") + 1
    top = 34 + 26 * lines
    bottom = max(56, bottom - 70)
    figure.update_layout(
        title={"text": text, "font": {"size": 17}, "x": 0},
        template="bettl", height=height, font={"family": "Arial, sans-serif", "size": 12, "color": "#15283D"},
        margin={"l": 20, "r": 30, "t": top, "b": bottom},
        legend={"orientation": "h", "y": -40 / max(height - 200, 200), "x": 0, "maxheight": 48, "bgcolor": TRANSPARENT, "font": {"size": 11}},
        hoverlabel={"namelength": -1}, separators=".,", **PLOT_LAYOUT,
    )
    figure.update_xaxes(**AXIS_STYLE)
    figure.update_yaxes(**AXIS_STYLE)
    if not result.data:
        figure.add_annotation(text=result.chart_hint.get("empty_message", EMPTY_MESSAGE), x=0.5, y=0.5,
                              xref="paper", yref="paper", showarrow=False, font={"size": 14})
        figure.update_xaxes(visible=False)
        figure.update_yaxes(visible=False)
        figure.update_layout(showlegend=False)
    return figure


def _wrap_title(text, limit=72):
    """Break a long takeaway title once, at the last separator before the limit, so it is never cut off."""
    if "<br>" in text or len(text) <= limit:
        return text
    for mark in (": ", "; ", ", ", " "):
        cut = text.rfind(mark, 0, limit)
        if cut > 20:
            return text[:cut + len(mark.rstrip())] + "<br>" + text[cut + len(mark):]
    return text


FULL_WIDTH_PX, HALF_WIDTH_PX = 860, 400   # chart widths at a 1280 px window (the narrowest supported)


def _legend_items(figure):
    """Names shown in the legend (one per legend group), or [] when the chart shows no legend."""
    if figure.layout.showlegend is False:
        return []
    names, groups = [], set()
    for trace in figure.data:
        if trace.showlegend is False or not trace.name or trace.type in ("heatmap", "histogram2d", "contour"):
            continue
        group = trace.legendgroup or trace.name
        if group in groups:
            continue
        groups.add(group)
        names.append(str(trace.name))
    return names if (len(names) > 1 or figure.layout.showlegend) else []


def _legend_rows(names, width):
    """Rows of a horizontal Plotly legend: one row when all entries fit, otherwise Plotly aligns entries in columns as
    wide as the widest entry."""
    if not names:
        return 0
    items = [40 + 5.2 * len(name) for name in names]   # Arial 11 px: about 5 px per character, plus the symbol
    if sum(items) <= width - 30:
        return 1
    per_row = max(1, int((width - 30) // max(items)))
    return -(-len(names) // per_row)


def _layout_top(figure, width):
    """Title at the top, then the legend in one or more rows, then the plot: the legend never meets the x-axis title or ticks."""
    height = figure.layout.height or 450
    lines = str(figure.layout.title.text or "").count("<br>") + 1
    pad = 8 + 18 * (lines - 1)   # Plotly places a multi-line title with yanchor top too high; the pad moves it down
    title_px = pad + 2 + 22 * lines
    rows = _legend_rows(_legend_items(figure), width)
    legend_px = 20 * rows + (14 if rows else 0)   # a small gap between the legend and the plot
    subplot_px = 22 if any(a.yanchor == "bottom" and a.y is not None and a.y >= 0.98 and a.yref in (None, "paper")
                           for a in figure.layout.annotations) else 0
    margin = figure.layout.margin
    figure.update_layout(
        title={"y": 1, "yanchor": "top", "yref": "container", "pad": {"t": pad}},
        margin={"t": title_px + legend_px + subplot_px + 10, "r": 30, "b": max(margin.b if margin.b is not None else 60, 60),
                "l": margin.l if margin.l is not None else 20},
        legend={"orientation": "h", "x": 0.01, "xanchor": "left", "xref": "container", "yref": "container", "y": 1 - (title_px + 4) / height, "yanchor": "top",
                "font": {"size": 11}, "bgcolor": "rgba(0,0,0,0)", "traceorder": "normal",
                "maxheight": 20 * max(rows, 1) + 60})   # in px: never a scrolling legend that hides entries
    figure.update_xaxes(automargin=True)
    return figure


def _production_finish(figure):
    """Production layout: wrapped title, compact horizontal legend between the title and the plot, small right margin."""
    title = str(figure.layout.title.text or "")
    wrapped = _wrap_title(title)
    if wrapped != title:
        figure.update_layout(title={"text": wrapped})
    return _layout_top(figure, FULL_WIDTH_PX)


def fit_title(figure, limit):
    """Re-wrap a production title into lines of at most `limit` characters (for half-width charts) and redo the top layout."""
    title = str(figure.layout.title.text or "")
    if title:
        lines = [""]
        for word in title.replace("<br>", " ").split():
            if lines[-1] and len(lines[-1]) + 1 + len(word) > limit:
                lines.append(word)
            else:
                lines[-1] = f"{lines[-1]} {word}".strip()
        figure.update_layout(title={"text": "<br>".join(lines)})
    # Long x-axis titles are centred on a narrow plot area and can run past the chart edge: break them once.
    for name in [k for k in figure.layout if k.startswith("xaxis")]:
        axis = figure.layout[name]
        text = str(axis.title.text or "") if axis.title else ""
        if len(text) > 26 and "<br>" not in text:
            cut = text.rfind(" ", 0, len(text) // 2 + 6)
            if cut > 0:
                axis.title.text = text[:cut] + "<br>" + text[cut + 1:]
    return _layout_top(figure, HALF_WIDTH_PX)


def profiled(timeline=False):
    """Give a chart builder a `profile` keyword ("eda" by default, unchanged output; or "production").

    In the production profile the builder runs inside style.chart_profile("production"), so base() drops the scope
    subtitle and the source note, and the height is capped at 500 px (600 px for timelines).
    """
    def decorate(builder):
        @functools.wraps(builder)
        def wrapper(result, *args, profile="eda", **kwargs):
            with chart_profile(profile):
                figure = builder(result, *args, **kwargs)
            if profile == "production":
                cap = PRODUCTION_TIMELINE_MAX_HEIGHT if timeline else PRODUCTION_MAX_HEIGHT
                if (figure.layout.height or 0) > cap:
                    figure.update_layout(height=cap)
                # Annotations that some builders place below the plot (source-like footers) are removed in production;
                # a builder marks the ones to keep with name="keep".
                kept = [a for a in figure.layout.annotations if not (str(a.text or "").startswith("Source:"))]
                figure.layout.annotations = kept
                _production_finish(figure)
            return figure
        wrapper.profiled = True
        wrapper.timeline = timeline
        return wrapper
    return decorate
