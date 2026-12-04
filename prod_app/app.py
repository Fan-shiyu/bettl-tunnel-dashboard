"""Production dashboard entry point: navigation (Now, Explain, Investigate, Ask, About), global filters and the page.

Run with:  python -m prod_app.serve --server.port 8610
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json as _json
import os as _os

_ROOT = Path(__file__).resolve().parents[1]
if _os.environ.get("BETTL_DATA_RELEASE"):            # "owner/repo@tag", from Streamlit secrets (root-level secrets are env vars)
    from deploy.fetch_data import ensure_data
    _repo, _tag = _os.environ["BETTL_DATA_RELEASE"].split("@", 1)
    _marker = _ROOT / ".serving_manifest.json"
    if not _marker.exists() or _json.loads(_marker.read_text(encoding="utf-8")).get("tag") != _tag:
        ensure_data(_repo, _tag, _ROOT)                # token from BETTL_DATA_TOKEN or st.secrets; never printed
    _os.environ.setdefault("BETTL_DATA_ROOT", str(_ROOT))
    _os.environ.setdefault("EDA_ROUND", "serving")
    _manifest = _json.loads(_marker.read_text(encoding="utf-8"))
    _os.environ.setdefault("BETTL_CACHE_FINGERPRINT", f"bettl-serving|{_manifest['db_sha256']}")
    _os.environ.setdefault("BETTL_SERVING", "1")

import streamlit as st  # noqa: E402

st.set_page_config(page_title="BETTL tunnel dashboard", layout="wide", initial_sidebar_state="expanded")

from bettl_analytics import Filters  # noqa: E402
from bettl_analytics.catalog.elements import PAGES  # noqa: E402
from eda_app.components.state import sync_url  # noqa: E402
from prod_app.components import access, layout  # noqa: E402
from prod_app.views import (p01_watch_now, p02_warnings, p03_safety_margin, p04_standby_assets, p05_train_detection,  # noqa: E402
                            p06_event_replay, p07_failures, p08_data_health, p09_component, p10_ask, p11_methods)

VIEWS = {"P1": p01_watch_now.render, "P2": p02_warnings.render, "P3": p03_safety_margin.render, "P4": p04_standby_assets.render,
         "P5": p05_train_detection.render, "P6": p06_event_replay.render, "P7": p07_failures.render, "P8": p08_data_health.render,
         "P9": p09_component.render, "P10": p10_ask.render, "P11": p11_methods.render}
GROUPS = ("Now", "Explain", "Investigate", "Ask", "About")
LOCATIONS = {"all": "All locations", "T.00": "Platform", "T.10": "Tube 1", "T.20": "Tube 2"}
LAST = date(2026, 10, 27)

pages = {pid: st.Page(view, title=PAGES[pid]["name"], url_path=PAGES[pid]["url"]) for pid, view in VIEWS.items()}
# The landing page (/) shows Watch now; Streamlit serves the default page only at the root, so it is a hidden copy.
pages_alias = [st.Page(lambda: VIEWS["P1"](), title=PAGES["P1"]["name"], url_path="start", default=True, visibility="hidden")]
layout.NAV.clear()
layout.NAV.update(pages)
current = st.navigation(list(pages.values()) + pages_alias, position="hidden")
# Round 12: access code gate (only when BETTL_ACCESS_CODE is set). After st.navigation, so the requested page and its
# query parameters are kept and open once the code is right.
access.gate()


def _sidebar():
    initial, _ = Filters.from_url(dict(st.query_params))
    if initial.location not in LOCATIONS:
        initial = initial.model_copy(update={"location": "all"})
    signature = tuple(sorted((k, str(v)) for k, v in st.query_params.items() if k in ("from", "to", "loc")))
    if st.session_state.get("_prod_filter_url") != signature and any(k in st.query_params for k in ("from", "to", "loc")):
        st.session_state["g_from"], st.session_state["g_to"], st.session_state["g_loc"] = initial.date_from, initial.date_to, initial.location
    st.session_state.setdefault("g_from", initial.date_from)
    st.session_state.setdefault("g_to", initial.date_to)
    st.session_state.setdefault("g_loc", initial.location)
    debug = {"debug": "1"} if st.query_params.get("debug") == "1" else {}
    with st.sidebar:
        st.markdown("### BETTL tunnel")
        for group in GROUPS:
            st.caption(group.upper())
            for pid, meta in PAGES.items():
                if meta["group"] == group:
                    st.page_link(pages[pid], label=meta["name"], query_params=debug)
        st.divider()
        st.date_input("Date from", key="g_from", format="YYYY-MM-DD", min_value=date(2026, 6, 1), max_value=LAST)
        st.date_input("Date to", key="g_to", format="YYYY-MM-DD", min_value=date(2026, 6, 1), max_value=LAST)
        st.selectbox("Location", list(LOCATIONS), format_func=LOCATIONS.get, key="g_loc")
    try:
        f = Filters(date_from=st.session_state["g_from"], date_to=st.session_state["g_to"], location=st.session_state["g_loc"])
    except ValueError:
        st.sidebar.warning("The end date is before the start date; the default period is shown.")
        f = Filters()
    url = f.to_url()
    sync_url(**{"from": url["from"], "to": url["to"], "loc": url["loc"]})
    st.session_state["_prod_filter_url"] = tuple(sorted((k, str(v)) for k, v in st.query_params.items() if k in ("from", "to", "loc")))
    st.session_state["_prod_filters"] = f
    return f


_sidebar()
current.run()
