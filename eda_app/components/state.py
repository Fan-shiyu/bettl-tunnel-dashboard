"""URL state, sidebar filters, chart metadata and debug output."""
from __future__ import annotations

import html
import json

import streamlit as st

from bettl_analytics import Filters
from bettl_analytics.charts.helpers import data_fingerprint
from bettl_analytics.labels import BASE_LOCATIONS, LOCATION_LABELS, PUMP_PAGE_LOCATIONS, display_name
from bettl_analytics.style import scope_caption, source_note

TAB_LABELS = {"overview": "Overview", "causes": "Causes", "drilldown": "Drill-down", "early": "Early warning"}


def sync_url(**values):
    for key, value in values.items():
        if value is None:
            if key in st.query_params:
                del st.query_params[key]
        elif st.query_params.get(key) != str(value):
            st.query_params[key] = str(value)


HIDDEN_DURATION_PAGES = {"outages", "failures", "pumps", "events", "data_health", "train_detection", "fan_health"}  # pages without the warning minimum-duration slider


def sidebar(page="warnings"):
    """Render stable widgets and return the validated shared filters.

    On the Silent outages page the warning minimum-duration slider is hidden (outages have
    their own minimum control); its URL value is kept unchanged.
    """
    initial, warnings = Filters.from_url(dict(st.query_params))
    if "_date_from_explicit" not in st.session_state:
        st.session_state["_date_from_explicit"] = "from" in st.query_params
    initial_values = initial.model_dump()
    state_signature = tuple(sorted((key, str(value)) for key, value in st.query_params.items() if key in {"from", "to", "loc", "min_dur", "commissioning"}))
    previous_signature = st.session_state.get("_filter_url")
    if previous_signature is not None and "from" in st.query_params:
        previous_from = dict(previous_signature).get("from")
        if previous_from != st.query_params.get("from"):
            st.session_state["_date_from_explicit"] = True
    locations = PUMP_PAGE_LOCATIONS if page == "pumps" else BASE_LOCATIONS
    if initial_values["location"] not in locations:
        warnings.append("This location is not available on this page; showing All locations.")
        initial_values["location"] = "all"
        initial = initial.model_copy(update={"location": "all"})
    if st.session_state.get("location") not in locations:
        st.session_state["location"] = initial_values["location"]
    if st.session_state.get("_filter_url") != state_signature:
        for key in ("date_from", "date_to", "include_commissioning", "location", "min_duration_s"):
            st.session_state[key] = initial_values[key]
        st.session_state["_filter_url"] = state_signature
    with st.sidebar:
        st.markdown("### Explore BETTL")
        query = {"debug": "1"} if st.query_params.get("debug") == "1" else {}
        st.page_link("app.py", label="Home", query_params=query)
        st.page_link("pages/1_Warnings.py", label="Warnings", query_params=query)
        st.page_link("pages/2_Silent_outages.py", label="Silent outages", query_params=query)
        st.page_link("pages/3_Failure_landscape.py", label="Failure landscape", query_params=query)
        st.page_link("pages/4_Pumps_and_standby_assets.py", label="Pumps and standby assets", query_params=query)
        st.page_link("pages/5_Event_replay.py", label="Event replay", query_params=query)
        st.page_link("pages/6_Data_health.py", label="Data health", query_params=query)
        st.page_link("pages/7_Train_detection.py", label="Train detection", query_params=query)
        st.page_link("pages/8_Fan_health.py", label="Fan health", query_params=query)
        with st.expander("Filters", expanded=True):
            def date_from_changed():
                st.session_state["_date_from_explicit"] = True
            st.date_input("Date from", key="date_from", format="YYYY-MM-DD", on_change=date_from_changed)
            st.date_input("Date to", key="date_to", format="YYYY-MM-DD")
            def commissioning_changed():
                if st.session_state.include_commissioning and not st.session_state["_date_from_explicit"]:
                    from datetime import date
                    st.session_state.date_from = date(2026, 6, 1)
                elif not st.session_state.include_commissioning and not st.session_state["_date_from_explicit"]:
                    from datetime import date
                    if st.session_state.date_from == date(2026, 6, 1):
                        st.session_state.date_from = Filters().date_from
            st.checkbox("Include commissioning", key="include_commissioning", on_change=commissioning_changed)
            st.selectbox("Location", list(locations), format_func=LOCATION_LABELS.get, key="location")
            if page == "pumps":
                st.caption("Pump cellars apply to the drainage pumps (fire pumps stand in the south cellar); tubes apply to the fans.")
            elif page in HIDDEN_DURATION_PAGES:
                st.caption("Location applies to the component. Components outside the platform and the tubes appear only for All locations.")
            else:
                st.select_slider("Minimum duration", options=[0, 60, 300, 3600],
                                 format_func=lambda value: {0: "0 s", 60: "60 s", 300: "5 min", 3600: "1 h"}[value],
                                 key="min_duration_s")
        st.caption("Local analysis | Europe/Amsterdam")
    # Streamlit drops a widget's session value after any run in which the widget is not drawn.
    # The warning minimum-duration slider is hidden on topic pages, so its value comes from the URL there.
    values = {key: st.session_state.get(key, initial_values[key])
              for key in ("date_from", "date_to", "include_commissioning", "location", "min_duration_s")}
    if page in HIDDEN_DURATION_PAGES:
        values["min_duration_s"] = initial_values["min_duration_s"]
    values["selected_id"] = st.query_params.get("incident")
    try:
        filters = Filters(**values)
    except ValueError:
        filters = initial
        warnings.append("Invalid filter combination. Default valid values are shown.")
    sync_url(**filters.to_url())
    st.session_state["_filter_url"] = tuple(sorted((key, str(value)) for key, value in st.query_params.items() if key in {"from", "to", "loc", "min_dur", "commissioning"}))
    for warning in warnings:
        st.warning(warning)
    return filters


def tab_switcher(labels=TAB_LABELS, key="warning_tab", title="Warning view"):
    requested = st.query_params.get("tab", "overview")
    if requested not in labels:
        st.warning("Invalid tab. Showing Overview.")
        requested = "overview"
    tracking = f"_{key}_url"
    if st.session_state.get(tracking) != requested:
        st.session_state[key] = requested
    tab = st.segmented_control(title, list(labels), format_func=labels.get,
                               key=key, selection_mode="single") or "overview"
    sync_url(tab=tab)
    st.session_state[tracking] = tab
    return tab


def url_control(widget, label, key, parameter, default, *, options=None, labels=None, parse=str, dump=str,
                valid=None, **kwargs):
    """A widget whose value round-trips through one URL parameter (invalid values fall back with a warning)."""
    raw = st.query_params.get(parameter)
    requested = default
    check = valid or ((lambda value: value in options) if options is not None else (lambda value: True))
    if raw is not None:
        try:
            requested = parse(raw)
            if not check(requested):
                raise ValueError(raw)
        except (ValueError, TypeError, KeyError):
            st.warning(f"Invalid {label.lower()} in the URL. Showing the default.")
            requested = default
    tracking = f"_{key}_url"
    # The URL value wins whenever it differs from the last value written to the URL, and also when the widget has no
    # value (Streamlit drops a widget's state when its page is left, while the tracking key stays): without this, a link
    # back to the page with the same parameter showed the widget's first option (round 12, F1).
    if st.session_state.get(tracking) != dump(requested) or key not in st.session_state:
        st.session_state[key] = requested
    if options is not None:
        if labels:
            kwargs.setdefault("format_func", labels.get)
        value = widget(label, options, key=key, **kwargs)
    else:
        value = widget(label, key=key, **kwargs)
    if value is None:
        value = default
    sync_url(**{parameter: dump(value) or None})
    st.session_state[tracking] = dump(value)
    return value


def debug_state(page, tab, filters):
    st.session_state["_run_counter"] = st.session_state.get("_run_counter", 0) + 1
    return {"page": page, "tab": tab, "filters": filters.model_dump(mode="json"), "params": {},
            "kpis": [], "charts": [], "tables": [], "run_counter": st.session_state["_run_counter"]}


def render_chart(chart_id, result, builder, debug, function_id=None, parameters=None):
    figure = builder(result)
    # theme=None keeps the figure's own transparent template (SP-1) instead of Streamlit's chart theme.
    st.plotly_chart(figure, width="stretch", key=chart_id, config={"displaylogo": False, "displayModeBar": False}, theme=None)
    debug["charts"].append({"id": chart_id, "row_count": len(result.data),
                            "data_fingerprint": data_fingerprint(result.data),
                            "function_id": function_id or result.id,
                            "parameters": parameters or {},
                            "title": figure.layout.title.text.split("<br>")[0]})


def render_debug(debug):
    if st.query_params.get("debug") == "1":
        payload = html.escape(json.dumps(debug, ensure_ascii=False, default=str))
        st.markdown(f'<div id="debug-json" hidden>{payload}</div>', unsafe_allow_html=True)


def registry_caption(name):
    from bettl_analytics.registry import REGISTRY
    entry = REGISTRY[name]
    for attr in ("how_to_read", "how_to_read_output", "description"):
        value = getattr(entry, attr, None)
        if value:
            st.caption(value)
            return


TABLE_FIELDS = {
    # The selectable catalogue keeps six columns so the grid fits the page width (full table in the report).
    "A-T1": ["start_local", "duration_readable", "max_level", "driver_display_name", "match_type", "expiry_reached"],
    "A-T2": ["driver_system", "warnings", "hours", "share_pct", "cumulative_pct", "median_duration_h", "max_duration_h", "expired_warnings"],
    "A-T3": ["display_name_en", "class_label", "match_type", "offset_s", "relations", "in_rules", "rank_score"],
    "A-T4": ["start_local", "driver_display_name", "window_label", "driver_events", "ratio_label"],
    "A-T5": ["driver_system", "start_local", "days_since_previous", "same_day_cluster"],
    "A-S4": ["scope", "k", "driver_system", "watches", "hits", "misses", "false_alarms", "incomplete_followup", "median_lead_h", "watch_share_pct"],
    "HOME-GLOSSARY": ["label_type", "label_en", "explanation_en"],
    "B-T1": ["component", "system", "class_label", "location", "start_local", "end_text", "full_duration_s", "outage_type",
             "rule_groups", "long", "repair_day"],
    "B-T2": ["rule_group_label", "members", "threshold_text", "lowest_headroom", "time_at_1_s", "time_at_0_s", "first_at_1",
             "related_warnings", "status"],
    "B-T3": ["system", "components", "outages", "component_days", "median_s", "p90_s", "silent_share_pct"],
    "B-T4": ["date", "outages_ended", "systems_involved"],
    "B-T5": ["component", "system", "days_open", "rule_group_label", "headroom_text", "alert_reason"],
    "B-T6": ["minimum", "outages", "components", "component_days", "basis"],
    "B-S4": ["rule_group_label", "ours_min", "indicator_min", "both_min", "ours_only_min", "indicator_only_min"],
    "B-S5": ["start_local", "driver_system", "related_groups", "lowest_headroom_text"],
    "B-RG": ["rule_group_label", "rule_ids", "threshold_text", "members", "status", "evidence"],
    "C-T1": ["system", "components", "failures", "rate_30d", "share_pct", "unavailable_days", "warning_hours", "trend"],
    "C-T2": ["component", "system", "class_label", "observed", "expected", "ratio", "q", "flag", "common_cause_group", "independent",
             "fault_reporting_suppressed"],
    "C-T3": ["component", "system", "failures", "unavailable_days", "near_miss_hours", "relapses", "last_failure_local", "priority_rank",
             "fault_reporting_suppressed"],
    "C-T4": ["component", "system", "recent", "baseline_rate_28d", "rate_ratio", "p"],
    "C-T6": ["system", "messages", "strict_events", "episodes", "chained"],
    "C-T7": ["rank", "component", "system", "score", "part_rate", "part_impact", "part_margin", "part_rule", "rank_range"],
    "C-T5": ["component", "system", "outage_end_local", "restart_local", "gap_s", "in_mass_event", "pattern"],
    "D-T1": ["pump", "cellar", "starts", "run_hours", "share_pct", "median_run_s", "median_gap_s", "short_cycles", "busiest_day", "last_run"],
    "D-T2": ["cellar", "date", "starts", "run_hours", "flags"],
    "D-T3": ["asset", "asset_group", "last_run", "last_run_type", "days_since", "runs_automatic", "runs_manual", "runs_night", "runs_operational",
             "runs_too_short", "policy_days", "status"],
    "D-T4": ["pump", "date", "measure", "value", "normal_band", "direction"],
    "D-T5": ["start_local", "end_local", "duration_s", "gap_before_s", "run_type"],
    "D-T6": ["pump", "series", "slope_per_month", "ci_text", "p", "label"],
    "D-S1": ["cutoff_s", "short_cycles", "share_pct"],
    "D-S3": ["measure", "value"],
    "F-T1": ["start_local", "end_local", "label", "windows", "components", "systems", "time_to_recovery_s", "warning_hours", "lowest_margin", "lingering"],
    "F-T2": ["component", "system", "start_local", "end_text", "duration_s", "recovery_type", "power_class", "lingering_flag"],
    "F-T3": ["system", "components", "outages", "median_recovery_s", "max_recovery_s", "manual_share_pct", "not_recovered"],
    "F-T4": ["moment", "time_local", "value", "source"],
    "F-T5": ["category", "system", "items", "detail", "check"],
    "F-T6": ["component", "system", "start_local", "end_text", "days"],
    "C-T8": ["start_local", "end_local", "components", "systems", "label", "label_basis"],
    "C-S4": ["system", "failures", "chi_square", "p", "top_hours"],
}
TABLE_LABELS = {"A-T4": {"start_local": "Warning start", "driver_display_name": "Driver component", "window_label": "Window",
                         "driver_events": "Events by the driver", "ratio_label": "Ratio to baseline"},
                "A-S4": {"k": "Threshold (failures in 7 days)", "median_lead_h": "Median lead time", "watch_share_pct": "Share of days under watch"},
                "B-S4": {"rule_group_label": "Rule group", "ours_min": "Our rule-met minutes", "indicator_min": "Warning minutes",
                         "both_min": "Minutes in both", "ours_only_min": "Ours only (minutes)", "indicator_only_min": "Warning only (minutes)"},
                "B-S5": {"start_local": "Warning start", "driver_system": "Warning system", "related_groups": "Related rule groups",
                         "lowest_headroom_text": "Lowest headroom in the 7 days before"},
                "B-RG": {"rule_ids": "Workbook rules", "threshold_text": "Threshold", "evidence": "Resolution evidence"},
                "C-T8": {"systems": "Systems"},
                "D-T6": {"slope_per_month": "Slope per month (seconds or starts)"},
                "D-S1": {"cutoff_s": "Cut-off", "short_cycles": "Short cycles", "share_pct": "Share of runs"},
                "C-S4": {"chi_square": "Chi-square statistic", "top_hours": "Busiest 3 hours"}}


def table_rows(table_id, result):
    from bettl_analytics.format import display_rows
    return display_rows(result, TABLE_FIELDS.get(table_id), TABLE_LABELS.get(table_id))


def render_table(table_id, result, debug, selectable=False):
    rows = table_rows(table_id, result)
    selected = None
    if selectable:
        # One selection mechanism: native row selection. Pages pair it with one dropdown.
        dataset = data_fingerprint(result.data)
        # Tall enough to show every row (35 px each, plus header) so each row is directly selectable.
        grid = st.dataframe(rows, hide_index=True, width="stretch", key=f"{table_id}_{dataset[:16]}",
                            on_select="rerun", selection_mode="single-row",
                            height=min(35 * (len(rows) + 1) + 3, 1400))
        selected_rows = tuple(grid.selection.rows)
        selection_token = (dataset, selected_rows)
        tracking_key = f"_table_selection_{table_id}"
        if st.session_state.get(tracking_key) != selection_token:
            st.session_state[tracking_key] = selection_token
            if selected_rows:
                selected = selected_rows[0]
    else:
        # Static tables wrap long text, so nothing is cut off on screen or in screenshots. Longer tables show
        # their first 25 rows statically and keep every row in a scrollable grid inside an expander.
        if not rows:
            st.caption("No rows in this selection.")
        else:
            st.table(rows[:25], hide_index=True)
            if len(rows) > 25:
                with st.expander(f"All {len(rows):,} rows (showing the first 25 above)"):
                    st.dataframe(rows, hide_index=True, width="stretch", key=table_id, height=min(35 * (len(rows) + 1) + 3, 738))
    debug["tables"].append({"id": table_id, "row_count": len(result.data)})
    return selected
