"""Compact text description of a Plotly figure: type, title, axes, legend colours, reference lines and bands, annotations, sizes."""
from __future__ import annotations

import re

COLOUR_NAMES = {
    "#0072B2": "blue", "#E69F00": "orange", "#009E73": "green", "#D55E00": "orange-red", "#CC79A7": "pink", "#56B4E9": "sky blue",
    "#F0E442": "yellow", "#000000": "black", "#999999": "grey", "#882255": "wine red", "#44AA99": "teal", "#117733": "dark green",
    "#332288": "indigo", "#DDCC77": "sand", "#AA4499": "purple", "#88CCEE": "light blue", "#661100": "brown", "#6699CC": "steel blue",
    "#888888": "grey", "#15283D": "dark navy", "#526174": "slate grey", "#B8C2CE": "light grey", "#D5DCE5": "light grey",
    "#CC6677": "rose", "#999933": "olive", "#EE8866": "salmon", "#77AADD": "light blue", "#225555": "dark teal", "#FFAABB": "light pink",
    "#663333": "dark brown", "#BBCC33": "lime", "#666633": "dark olive", "#222255": "dark indigo", "#EE3377": "magenta",
    "#5B3A29": "brown", "#AA3377": "plum", "#AAAA00": "mustard", "#44BB99": "mint", "#225522": "forest green", "#A8B3C2": "blue grey",
}


def _strip(text):
    return re.sub(r"<[^>]+>", " ", str(text or "")).replace("  ", " ").strip()


def colour_name(value):
    if not value:
        return None
    text = str(value).strip()
    if text.upper() in COLOUR_NAMES:
        return COLOUR_NAMES[text.upper()]
    match = re.match(r"#([0-9a-fA-F]{6})", text)
    rgb = None
    if match:
        rgb = tuple(int(match.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    else:
        m = re.match(r"rgba?\((\d+),\s*(\d+),\s*(\d+)", text)
        if m:
            rgb = tuple(int(x) for x in m.groups())
    if not rgb:
        return text
    best, distance = text, 1e9
    for hex_code, name in COLOUR_NAMES.items():
        ref = tuple(int(hex_code[i:i + 2], 16) for i in (1, 3, 5))
        d = sum((a - b) ** 2 for a, b in zip(rgb, ref))
        if d < distance:
            best, distance = name, d
    return best


def _trace_colour(trace):
    for path in (("marker", "color"), ("line", "color"), ("fillcolor",)):
        obj = trace
        try:
            for part in path:
                obj = obj[part]
        except (KeyError, TypeError, ValueError):
            obj = None
        if isinstance(obj, str):
            return colour_name(obj)
    return None


def _count(trace):
    for key in ("x", "y", "z", "values"):
        try:
            values = trace[key]
        except (KeyError, ValueError):
            values = None
        if values is not None:
            try:
                return len(values)
            except TypeError:
                return None
    return None


def describe(figure):
    if figure is None:
        return "No chart for this result."
    layout = figure.layout
    lines = []
    types = sorted({t.type for t in figure.data}) or ["empty"]
    lines.append(f"Chart type: {', '.join(types)}" + (" (horizontal bars)" if any(getattr(t, "orientation", None) == "h" for t in figure.data) else ""))
    title = _strip(layout.title.text) if layout.title else ""
    if title:
        lines.append(f"Title: {title}")
    for name in sorted(k for k in layout if k.startswith(("xaxis", "yaxis"))):
        axis = layout[name]
        text = _strip(axis.title.text) if axis.title else ""
        if text:
            lines.append(f"{'X' if name.startswith('x') else 'Y'} axis{name[5:] and ' ' + name[5:]}: {text}")
    legend = []
    for trace in figure.data:
        if trace.name and trace.showlegend is not False:
            colour = _trace_colour(trace)
            legend.append(f"{_strip(trace.name)}" + (f" ({colour})" if colour else ""))
    if legend:
        lines.append("Legend: " + "; ".join(dict.fromkeys(legend)))
    shapes = []
    for shape in layout.shapes or []:
        kind = "band" if shape.type == "rect" else "line"
        dash = f"{shape.line.dash} " if shape.line and shape.line.dash else ""
        colour = colour_name(shape.line.color if shape.line and shape.line.color else shape.fillcolor)
        where = ""
        if shape.type == "line" and shape.x0 == shape.x1:
            where = f" at x = {shape.x0}"
        elif shape.type == "line" and shape.y0 == shape.y1:
            where = f" at y = {shape.y0}"
        elif shape.type == "rect":
            where = f" from {shape.x0} to {shape.x1}" if shape.xref and str(shape.xref).startswith("x") else f" from {shape.y0} to {shape.y1}"
        label = _strip(shape.label.text) if getattr(shape, "label", None) and shape.label.text else ""
        shapes.append(f"{dash}{colour or ''} {kind}{where}{(' labelled ' + label) if label else ''}".strip())
    if shapes:
        lines.append("Reference lines and bands: " + "; ".join(shapes[:8]))
    notes = [_strip(a.text) for a in layout.annotations or [] if _strip(a.text)]
    if notes:
        lines.append("Annotations: " + "; ".join(notes[:6]))
    counts = [c for c in (_count(t) for t in figure.data) if c]
    if counts:
        what = "bars" if "bar" in types else "cells" if "heatmap" in types else "points"
        lines.append(f"Size: {sum(counts)} {what} in {len(figure.data)} series")
    return "\n".join(lines)
