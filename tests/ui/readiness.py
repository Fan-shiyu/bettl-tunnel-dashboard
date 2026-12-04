"""AP-2 screenshot and reading readiness, shared by Topic A, Topic B and the verifier.

A page is ready when (a) the Streamlit status widget (Running indicator and Stop control)
is hidden, (b) no loading skeletons are present, (c) every chart listed in the debug JSON
has rendered its Plotly SVG, and (d) the debug JSON run counter is unchanged for one second
and shows the intended page, tab, filters and topic parameters.
"""
from __future__ import annotations

import json
import time

READY_JS = """([previous, intended, params, tab, pageName]) => {
  const element = document.getElementById('debug-json');
  if (!element) return null;
  let state; try { state = JSON.parse(element.textContent); } catch { return null; }
  const visible = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 &&
      getComputedStyle(e).visibility !== 'hidden' && getComputedStyle(e).display !== 'none'; };
  const status = [...document.querySelectorAll('[data-testid="stStatusWidget"]')].some(visible);
  const running = [...document.querySelectorAll('[data-testid="stStatusWidget"], header')]
      .some(e => /Running|Stop/.test(e.innerText || '') && visible(e));
  if (status || running) return null;
  if (document.querySelector('[data-testid="stSkeleton"], .stSkeleton, [data-testid="stAppSkeleton"]')) return null;
  if (state.run_counter <= previous || state.page !== pageName) return null;
  if (tab && state.tab !== tab) return null;
  if (intended && !Object.entries(intended).every(([k, v]) => JSON.stringify(state.filters[k]) === JSON.stringify(v))) return null;
  if (params && !Object.entries(params).every(([k, v]) => JSON.stringify((state.params || {})[k]) === JSON.stringify(v))) return null;
  const charts = [...document.querySelectorAll('[data-testid="stPlotlyChart"]')];
  if (charts.length < (state.charts || []).length) return null;
  if (!charts.every(c => c.querySelector('.main-svg'))) return null;
  return state.run_counter;
}"""


def read_debug(page):
    element = page.locator("#debug-json")
    if element.count() == 0:
        return None
    return json.loads(element.text_content())


def settle(page, previous, intended=None, tab=None, page_name="warnings", params=None, timeout=45000):
    """Wait until the page meets AP-2 (a) to (d); return the settled debug state."""
    deadline = time.monotonic() + timeout / 1000
    while True:
        remaining = max(1000, int((deadline - time.monotonic()) * 1000))
        handle = page.wait_for_function(READY_JS, arg=[previous, intended, params, tab, page_name], timeout=remaining)
        counter = handle.json_value()
        page.wait_for_timeout(1000)
        again = page.evaluate(READY_JS, [previous, intended, params, tab, page_name])
        if again is not None and again == counter:
            return read_debug(page)
        if time.monotonic() > deadline:
            raise TimeoutError("Page did not stay ready for one second.")


def assert_clean(page):
    """Screenshot guard used before every capture: no skeleton, Running indicator or Stop control."""
    problems = page.evaluate("""() => {
      const visible = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
      const out = [];
      if (document.querySelector('[data-testid="stSkeleton"], .stSkeleton')) out.push('skeleton');
      if ([...document.querySelectorAll('[data-testid="stStatusWidget"]')].some(visible)) out.push('status widget');
      if ([...document.querySelectorAll('button')].some(b => /^Stop$/.test(b.innerText.trim()) && visible(b))) out.push('stop control');
      return out;
    }""")
    assert not problems, problems
