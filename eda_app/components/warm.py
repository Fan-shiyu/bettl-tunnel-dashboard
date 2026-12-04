"""Start the AP-1 cache warm-up once per server process, in the background."""
from __future__ import annotations

import threading

import streamlit as st


@st.cache_resource(show_spinner=False)
def start_warmup():
    import os
    if os.environ.get("BETTL_WARMED") == "1":
        return None  # started by eda_app.serve, which warmed this process before serving
    from bettl_analytics.queries.shared_events import WARM_CALLS as SHARED_CALLS
    from bettl_analytics.queries.topic_b import WARM_CALLS
    from bettl_analytics.queries.topic_c import WARM_CALLS as C_CALLS
    from bettl_analytics.queries.topic_d import WARM_CALLS as D_CALLS
    from bettl_analytics.queries.topic_f import WARM_CALLS as F_CALLS
    from bettl_analytics.queries.topic_g import WARM_CALLS as G_CALLS
    from bettl_analytics.queries.topic_h import WARM_CALLS as H_CALLS
    from bettl_analytics.queries.topic_e import WARM_CALLS as E_CALLS
    from bettl_analytics.warmup import warm
    thread = threading.Thread(target=warm, kwargs={"extra_calls": [*WARM_CALLS, *SHARED_CALLS, *C_CALLS, *D_CALLS, *F_CALLS, *G_CALLS, *H_CALLS, *E_CALLS]}, name="bettl-warmup", daemon=True)
    thread.start()
    return thread
