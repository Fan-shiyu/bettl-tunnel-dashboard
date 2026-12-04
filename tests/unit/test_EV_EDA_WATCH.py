"""EV-EDA-WATCH: synthetic watch extension and burden reconciliation."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from bettl_analytics import Filters, run_analysis
from bettl_analytics.queries.topic_a import _watch_episodes

LOCAL = ZoneInfo("Europe/Amsterdam")


def test_watch_extends_at_each_qualifying_midnight(record_property):
    record_property("test_id", "WATCH-EXTENSION")
    start = date(2026, 6, 8)
    days = [start + timedelta(days=i) for i in range(20)]
    # Activity on 7 June qualifies midnight 8 through 14 June, extending to 21 June.
    event = datetime(2026, 6, 7, 12, tzinfo=LOCAL).timestamp()
    watches = _watch_episodes([event], days, 1)
    assert watches == [(datetime(2026, 6, 8, tzinfo=LOCAL), datetime(2026, 6, 21, tzinfo=LOCAL))]
    assert _watch_episodes([event], days, 2) == []
    # A second event refreshes activity and extends the same episode, rather than opening another.
    second = datetime(2026, 6, 13, 12, tzinfo=LOCAL).timestamp()
    extended = _watch_episodes([event, second], days, 1)
    assert extended == [(datetime(2026, 6, 8, tzinfo=LOCAL), datetime(2026, 6, 27, tzinfo=LOCAL))]
    record_property("observed", "1 episode, 13 days; refreshed episode, 19 days; threshold 2 gives 0 episodes")
    record_property("expected", "Every qualifying midnight extends the current watch by 7 days")


def test_watch_totals_reconcile_and_burden_bounded(record_property):
    record_property("test_id", "WATCH-BURDEN")
    rows = run_analysis("watch_backtest", Filters()).data
    totals = [r for r in rows if r["row_type"] == "total"]
    assert len(totals) == 6
    for total in totals:
        systems = [r for r in rows if r["row_type"] == "system" and r["scope"] == total["scope"] and r["k"] == total["k"]]
        for key in ("watches", "hits", "misses", "false_alarms", "incomplete_followup", "watch_days", "operational_system_days", "n"):
            assert total[key] == pytest.approx(sum(r[key] for r in systems)), key
        assert total["hits"] + total["misses"] == total["n"]
        assert 0 <= total["watch_days"] <= total["operational_system_days"]
        assert total["watch_share_pct"] == pytest.approx(100 * total["watch_days"] / total["operational_system_days"])
    record_property("observed", f"6 totals reconcile against {len(rows) - 6} system rows")
    record_property("expected", "6 threshold/scope totals; burden between 0 and 100 percent; hits plus misses equals warnings")
