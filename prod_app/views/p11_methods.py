"""P11 Methods: definitions, fixed analysis defaults, data-driven cut-offs and data coverage."""
from __future__ import annotations

from bettl_analytics import run_analysis
from bettl_analytics.charts.topic_b import duration_histogram
from bettl_analytics.charts.topic_h import counter_validation_chart
from prod_app.components.layout import Page

DEFINITIONS = """
**Definitions and standard settings**

- **Warning**: raised when a ProRail safety rule's condition is met; warnings within 10 seconds of each other count as one. Rule thresholds are ProRail's and are never changed.
- **Safety margin (headroom)**: how many more failures a safety rule can take before it raises a warning; 1 is a near miss, 0 means the rule is met.
- **Outage**: a period in which the control system reports a component as not available. Repeats within a data-driven gap are joined into one outage (chain); short flickers below a data-driven cut-off are left out.
- **Silent outage**: an outage that no warning named as its cause.
- **Failure**: a logged fault that counts as a failure under the strict definition; repeats close together count as one.
- **Standard settings (fixed in this dashboard)**: system-wide events (many components down at once, such as a power loss) and maintenance-mode periods are left out of counts; the commissioning period before 8 June is left out; outages are counted as chains; only full unavailability counts; failures use the strict definition; train detector checks leave out unavailable periods. The analysis app shows the effect of each setting.
- **Data-driven cut-offs**: cut-offs such as the flicker limit, the outage chaining gap, the dead-signal limit or the unreliable-detector band come from the data distribution and are proposals; their basis and sensitivity are documented in the analysis app.
"""


def render():
    p = Page("P11")
    p.text(DEFINITIONS)
    # Full width: the duration histogram's tick labels overlap at half width.
    p.chart("P11-C1", run_analysis("outage_durations", p.filters), duration_histogram, "outage_durations")
    p.chart("P11-C2", run_analysis("counter_validation", p.filters), counter_validation_chart, "counter_validation")
    notes = run_analysis("delivery_notes")
    coverage = "; ".join(r["note"] for r in notes.data[:4])
    p.text("**Early warnings and data coverage**\n\n- Rules based on counting failures showed little lift in backtests; watching the safety margin works.\n"
           f"- Data covers 1 June to 27 October 2026 (logbook) and June to October (measurements). Delivery notes: {coverage}.")
    p.finish()
