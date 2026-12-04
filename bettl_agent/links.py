"""Links for shown results, built by the app (never by the model).

- "Open in dashboard": the result's function is on a production page and every parameter exists there (fixed element
  parameters equal, the rest carried by page controls, filters within the dashboard's filter options).
- "Closest dashboard view (standard settings)": the function is on the dashboard but the agent used a variant.
- "Download data (CSV)": agent-only results; with a "Closest dashboard view" when the catalogue names a close element (F4).
- "Open component": the Component page for a component named in the answer.
"""
from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from bettl_analytics import Filters

from . import catalog

# Page controls: function parameter -> URL parameter.
PAGE_CONTROLS = {"P1": {"as_of": "asof"}, "P3": {"rule_group": "group"}, "P5": {"detector": "det"}, "P6": {"episode": "episode"},
                 "P7": {"lens": "lens"}, "P9": {"component": "comp"}}
DASHBOARD_LOCATIONS = {"all", "T.00", "T.10", "T.20"}
DEFAULT_FILTERS = Filters()


def _iso(value):
    return value.isoformat() if isinstance(value, date) else value


def defaults(function_id):
    from bettl_analytics.registry import REGISTRY
    props = REGISTRY[function_id].parameters_schema.get("properties", {})
    return {k: v.get("default") for k, v in props.items() if k != "filters" and "default" in v}


def full_params(function_id, params):
    out = defaults(function_id)
    out.update({k: _iso(v) for k, v in (params or {}).items()})
    return out


def elements_for(function_id):
    return [e for key, e in catalog.entries().items() if e.get("element_id") and e["function_id"] == function_id]


def dashboard_filters_ok(filters):
    return (filters.location in DASHBOARD_LOCATIONS and not filters.include_commissioning
            and filters.min_duration_s == DEFAULT_FILTERS.min_duration_s and filters.selected_id is None)


def _filter_query(filters):
    if not dashboard_filters_ok(filters):
        filters = Filters(date_from=max(filters.date_from, DEFAULT_FILTERS.date_from), date_to=filters.date_to,
                          location=filters.location if filters.location in DASHBOARD_LOCATIONS else "all")
    url = filters.to_url()
    return {"from": url["from"], "to": url["to"], "loc": url["loc"]}


def match(function_id, params, filters):
    """(kind, element) with kind 'exact', 'closest' or None."""
    candidates = elements_for(function_id)
    if not candidates:
        return None, None
    call = full_params(function_id, params)
    best = None
    for element in candidates:
        page = element["element_id"].split("-")[0]
        controls = PAGE_CONTROLS.get(page, {})
        fixed = full_params(function_id, element.get("default_params") or {})
        same = all(call.get(k) == fixed.get(k) for k in set(call) | set(fixed) if k not in controls)
        if same and dashboard_filters_ok(filters):
            # Prefer a chart, then a table, then a KPI as the focus target.
            rank = {"chart": 0, "table": 1, "KPI": 2}.get(element["kind"], 3)
            if best is None or rank < best[0]:
                best = (rank, element)
    if best:
        return "exact", best[1]
    ranked = sorted(candidates, key=lambda e: {"chart": 0, "table": 1, "KPI": 2}.get(e["kind"], 3))
    return "closest", ranked[0]


def dashboard_url(element, params, filters, exact=True):
    page = element["element_id"].split("-")[0]
    meta = catalog.pages()[page]
    query = _filter_query(filters)
    if exact:
        for parameter, url_name in PAGE_CONTROLS.get(page, {}).items():
            if params and parameter in params and params[parameter] is not None:
                query[url_name] = _iso(params[parameter])
    query["focus"] = element["element_id"]
    return f"{meta['url']}?{urlencode(query)}"


def component_url(object_key, filters):
    query = _filter_query(filters)
    query["comp"] = object_key
    return f"/Component?{urlencode(query)}"


def links_for(shown, filters_by_result, components=()):
    """shown: list of {result_id, function_id, params}; returns a list of link dicts in display order."""
    links = []
    for item in shown:
        filters = filters_by_result.get(item["result_id"], DEFAULT_FILTERS)
        kind, element = match(item["function_id"], item.get("params"), filters)
        if kind == "exact":
            links.append({"type": "dashboard", "label": "Open in dashboard", "url": dashboard_url(element, item.get("params"), filters),
                          "result_id": item["result_id"], "element_id": element["element_id"]})
        elif kind == "closest":
            links.append({"type": "closest", "label": "Closest dashboard view (standard settings)",
                          "url": dashboard_url(element, item.get("params"), filters, exact=False), "result_id": item["result_id"],
                          "element_id": element["element_id"]})
        else:
            links.append({"type": "csv", "label": "Download data (CSV)", "result_id": item["result_id"]})
            # F4: an agent-only result with a closely related dashboard element (catalogue closest_element) also links there.
            closest = (catalog.function_entry(item["function_id"]) or {}).get("closest_element")
            element = catalog.entries().get(closest) if closest else None
            if element and element.get("element_id"):
                links.append({"type": "closest", "label": "Closest dashboard view (standard settings)",
                              "url": dashboard_url(element, None, filters, exact=False), "result_id": item["result_id"],
                              "element_id": element["element_id"]})
    for key in components:
        name = catalog.components().get(key, {}).get("name", key)
        filters = next(iter(filters_by_result.values()), DEFAULT_FILTERS)
        links.append({"type": "component", "label": "Open component", "name": name, "url": component_url(key, filters), "object_key": key})
    return links
