"""Access code gate for the deployed app (round 12, D6).

When BETTL_ACCESS_CODE is set (a Streamlit secret on Community Cloud, which root-level secrets also expose as an
environment variable), every new session first sees one "Access code" input. The code is compared in constant time and the
result is kept in the session. The page path and the query parameters (focus, tour, filters, Ask context) are not touched,
so a deep link opens as requested once the code is entered. Without the variable (local development and tests) there is no
gate. The entered code is never logged or written to the URL.
"""
from __future__ import annotations

import hmac
import os

import streamlit as st
import streamlit.components.v1 as components

SESSION_KEY = "_access_ok"

# Streamlit serves its own index.html, so the app cannot add a meta tag to the first HTML response. This script adds
# <meta name="robots" content="noindex, nofollow"> to the parent document's head once the page has rendered, which
# crawlers that execute JavaScript (for example Googlebot) read; others only see the gate.
_NOINDEX = """<script>
const doc = window.parent.document;
if (!doc.querySelector('meta[name="robots"]')) {
  const meta = doc.createElement('meta'); meta.name = 'robots'; meta.content = 'noindex, nofollow';
  doc.head.appendChild(meta);
}
</script>"""


def required_code() -> str:
    """The configured access code, or an empty string when there is no gate."""
    code = os.environ.get("BETTL_ACCESS_CODE", "")
    if not code:
        try:
            code = str(st.secrets.get("BETTL_ACCESS_CODE", "") or "")
        except Exception:  # noqa: BLE001 - no secrets file locally
            code = ""
    return code.strip()


def matches(entered: str, code: str) -> bool:
    """Constant-time comparison of the entered code with the configured one."""
    return hmac.compare_digest((entered or "").strip().encode("utf-8"), code.encode("utf-8"))


def noindex():
    """Ask search engines not to index the app (see _NOINDEX for what this can and cannot achieve)."""
    components.html(_NOINDEX, height=0)


def gate():
    """Stop the script run until the right access code has been entered in this session; no-op without a code."""
    code = required_code()
    if not code:
        return
    if st.session_state.get(SESSION_KEY):
        return
    # Every new session passes the gate first and the tag stays in the document head across page changes, so it is
    # added here only (no extra empty frame on the dashboard pages).
    noindex()
    st.markdown("### BETTL tunnel dashboard")
    st.caption("Asset intelligence for the BETTL tunnel, built for the ProRail Data Challenge 2026. "
               "Enter the access code to open the dashboard.")
    with st.form("access-gate", clear_on_submit=True, border=False):
        entered = st.text_input("Access code", type="password", key="access-code")
        submitted = st.form_submit_button("Open dashboard", type="primary")
    if submitted:
        if matches(entered, code):
            st.session_state[SESSION_KEY] = True
            st.rerun()
        st.error("That access code is not right. Please try again.")
    st.stop()
