"""EV-S1, EV-S2, EV-S5, EV-S6, EV-S7 and EV-S8 unit tests: trace parser, minute windows, data minimisation, checksums,
comparison and the reductions register."""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path

import duckdb
import pytest

from deploy import build_serving_db as build
from deploy import common, equality, trace

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- S1 trace parser
@pytest.fixture()
def mirror(tmp_path):
    con = duckdb.connect(str(tmp_path / "m.duckdb"))
    con.execute("CREATE TABLE fact_measurement (signal_id SMALLINT, ts_utc TIMESTAMPTZ, v_avg DOUBLE, v_max DOUBLE, null_mask UTINYINT, month VARCHAR)")
    con.execute("CREATE TABLE dim_signal (signal_id SMALLINT, quantity VARCHAR, object_key VARCHAR, signal_name VARCHAR)")
    con.execute("SET disabled_optimizers = 'statistics_propagation'")
    con.execute("SET TimeZone='UTC'")
    return con


def test_explain_names_tables_columns_and_filters(mirror):
    scans = trace.explain(mirror, "SELECT m.signal_id, avg(v_avg) FROM fact_measurement m JOIN dim_signal s USING (signal_id) "
                                  "WHERE m.ts_utc >= ? AND s.quantity = 'Motorstroom' GROUP BY 1", ["2026-07-15"])
    by_table = {s["table"]: s for s in scans}
    assert set(by_table) == {"fact_measurement", "dim_signal"}
    used = set(by_table["fact_measurement"]["columns"]) | trace._filter_columns(by_table["fact_measurement"]["filters"])
    assert used == {"signal_id", "v_avg", "ts_utc"}
    assert "v_max" not in used and "month" not in used
    assert "quantity" in trace._filter_columns(by_table["dim_signal"]["filters"]) | set(by_table["dim_signal"]["columns"])
    assert "2026-07-15" in by_table["fact_measurement"]["filters"]


def test_select_star_marks_all_columns_used(mirror):
    scans = trace.explain(mirror, "SELECT * FROM dim_signal", None)
    assert set(scans[0]["columns"]) == {"signal_id", "quantity", "object_key", "signal_name"}


def test_filter_columns_parser():
    assert trace._filter_columns("(ts_utc >= '2026'::TIMESTAMP) AND (signal_id IN (1, 2)) AND (quantity IS NOT NULL)") == {"ts_utc", "signal_id", "quantity"}


def test_bare_boolean_filter_columns_are_found(monkeypatch):
    """Regression (issue I-01): views.sql filters on a bare boolean column; dropping it broke every connection."""
    monkeypatch.setitem(trace.TABLE_COLUMNS, "fact_episode", ["episode_id", "is_primary_for_analysis", "state", "family_group"])
    found = trace.columns_in_filter("fact_episode", "(family_group = 'component_unavailable') AND is_primary_for_analysis")
    assert found == {"family_group", "is_primary_for_analysis"}


def test_classify_file(tmp_path):
    stage, main = tmp_path / "stage", tmp_path / "main"
    (stage / "eda_output" / "serving_full" / "derived").mkdir(parents=True)
    path = stage / "eda_output" / "serving_full" / "derived" / "h_base-abc.pkl"
    assert trace.classify_file(str(path), stage, main) == {"kind": "cache_derived", "path": "eda_output/serving_full/derived/h_base-abc.pkl", "name": "h_base"}
    assert trace.classify_file(str(stage / "bettl_analytics" / "x.py"), stage, main) is None
    assert trace.classify_file(str(main / "data" / "a" / "b.parquet"), stage, main)["kind"] == "raw_data"
    assert trace.classify_file(str(stage / "prod_output" / "round9" / "agent_catalog.json"), stage, main)["kind"] == "runtime_artefact"


# ---------------------------------------------------------------- S2 minute windows, S5 minimisation, S6 checksums
@pytest.fixture()
def source(tmp_path):
    path = tmp_path / "src.duckdb"
    con = duckdb.connect(str(path))
    con.execute("SET TimeZone='UTC'")
    con.execute("CREATE TABLE fact_measurement (signal_id SMALLINT, ts_utc TIMESTAMPTZ, v_avg DOUBLE, month VARCHAR)")
    rows = []
    base = datetime(2026, 7, 1, tzinfo=timezone.utc).timestamp()
    for signal in (1, 2, 3):
        for minute in range(0, 3 * 24 * 60, 60):            # hourly points over 3 days, enough for window tests
            rows.append((signal, base + minute * 60, float(minute), "2026-07"))
    con.executemany("INSERT INTO fact_measurement VALUES (?, to_timestamp(?), ?, ?)", rows)
    con.execute("CREATE TABLE dim_object (object_key VARCHAR, operator_name VARCHAR, display_name_en VARCHAR, plc VARCHAR)")
    con.execute("INSERT INTO dim_object VALUES ('a', 'Jan', 'Fan', 'PLC1'), ('b', 'Piet', 'Pump', 'PLC2')")
    con.close()
    return path, base


def test_minute_windows_keep_only_selected_rows(tmp_path, source):
    path, base = source
    wins = {"events": [{"start": base + 3600 * 10, "end": base + 3600 * 12}],
            "fans": [{"signal_id": 2, "start": base + 3600 * 30, "end": base + 3600 * 31}]}
    keep = {"fact_measurement": ["signal_id", "ts_utc", "v_avg"]}
    out = tmp_path / "out.duckdb"
    stats = build.build(out, keep, wins, full_signals=[3], log=lambda *_: None, source_db=path, macros=False)
    con = duckdb.connect(str(out), read_only=True)
    rows = con.execute("SELECT signal_id, epoch(ts_utc) - ? AS s FROM fact_measurement ORDER BY 1, 2", [base]).fetchall()
    columns = [r[0] for r in con.execute("DESCRIBE fact_measurement").fetchall()]
    con.close()
    assert columns == ["signal_id", "ts_utc", "v_avg"]                          # month dropped (unused)
    event_rows = {(s, t) for s, t in rows if s in (1, 2) and 36000 <= t <= 43200}
    assert {(1, 36000.0), (1, 39600.0), (1, 43200.0)} <= event_rows             # all signals inside the event window
    assert {(2, 108000.0), (2, 111600.0)} <= {(s, t) for s, t in rows}          # fan window on signal 2 only
    assert (1, 108000.0) not in {(s, t) for s, t in rows}                       # not on other signals
    assert sum(1 for s, _ in rows if s == 3) == 72                              # full-period signal keeps every row
    assert stats["fact_measurement"]["rows_full"] == 216


def test_plan_drops_privacy_and_unused():
    summary = {"tables": {"dim_object": {"columns_used": ["object_key", "operator_name", "display_name_en"],
                                         "columns_all": ["object_key", "operator_name", "display_name_en", "plc"]},
                          "fact_event": {"columns_used": ["event_id", "source_file"], "columns_all": ["event_id", "source_file", "melding"]}},
               "tables_unused": ["fact_episode_v1"]}
    keep, dropped_tables, dropped_columns, privacy_hits = build.plan(summary)
    assert keep == {"dim_object": ["object_key", "display_name_en"], "fact_event": ["event_id"]}
    reasons = {(d["table"], d["column"]): d["reason"] for d in dropped_columns}
    assert "privacy" in reasons[("dim_object", "operator_name")]
    assert "not read" in reasons[("dim_object", "plc")]
    assert privacy_hits == ["dim_object.operator_name"]
    assert dropped_tables[0]["table"] == "fact_episode_v1"


def test_checksums_ignore_row_order(tmp_path):
    a, b = tmp_path / "a.duckdb", tmp_path / "b.duckdb"
    for path, order in ((a, "ASC"), (b, "DESC")):
        con = duckdb.connect(str(path))
        con.execute(f"CREATE TABLE t AS SELECT range AS x, range * 1.5 AS y FROM range(1000) ORDER BY x {order}")
        con.close()
    assert build.checksums(a) == build.checksums(b)
    con = duckdb.connect(str(b))
    con.execute("UPDATE t SET y = y + 1 WHERE x = 7")
    con.close()
    assert build.checksums(a) != build.checksums(b)


# ---------------------------------------------------------------- S7 comparison
def test_normalise_and_compare_tolerance():
    a = common.normalise({"x": 1.0, "nan": math.nan, "d": datetime(2026, 1, 1)})
    assert a == {"x": 1.0, "nan": "__nan__", "d": "2026-01-01T00:00:00"}
    assert not common.compare({"v": 1.0}, {"v": 1.0 + 1e-12})
    assert common.compare({"v": 1.0}, {"v": 1.001})
    assert not common.compare({"v": 1e12}, {"v": 1e12 + 1e-4})                 # relative tolerance for large values
    assert common.compare([1, 2], [1, 2, 3])[0]["path"] == "[len]"


def test_compare_records_row_order_and_errors():
    full = {"ok": True, "output": {"data": [{"a": 1}, {"a": 2}], "title": "t", "figures": {}}}
    serving = {"ok": True, "output": {"data": [{"a": 2}, {"a": 1}], "title": "t", "figures": {}}}
    assert equality.compare_records(full, serving)[0] == "equal_row_order"
    assert equality.compare_records({"ok": False, "error": "E"}, {"ok": False, "error": "E"})[0] == "equal"
    assert equality.compare_records(full, {"ok": False, "error": "E"})[0] == "differs"


# ---------------------------------------------------------------- S8 reductions register
def test_reductions_register_is_complete():
    reductions = equality.load_reductions()
    assert reductions, "reductions.yaml has no entries"
    ids = [r["id"] for r in reductions]
    assert len(ids) == len(set(ids))
    for r in reductions:
        assert r.get("caveat") and len(r["caveat"]) > 40, r["id"]
        assert r.get("functions") or r.get("elements"), r["id"]
        assert chr(0x2014) not in r["caveat"]


def test_reduction_matching():
    reduction = {"id": "RX", "functions": ["signal_detail"], "params": {"signal": {"not_in": [412]}}, "caveat": "x" * 50}
    assert equality.matches(reduction, {"kind": "analysis", "function": "signal_detail", "params": {"signal": 99}}, [])
    assert not equality.matches(reduction, {"kind": "analysis", "function": "signal_detail", "params": {"signal": 412}}, [])
    tool = {"kind": "tool", "function": "run_analysis", "params": {"function_id": "signal_detail", "params": {"signal": 99}}}
    assert equality.matches(reduction, tool, [])
    assert not equality.matches(reduction, {"kind": "analysis", "function": "warnings_kpis", "params": {}}, [])


def test_coverage_check_on_report():
    """Every non-equal call in the latest equality report is covered by a reduction (skipped before the first run)."""
    report = equality.REPORT
    if not report.exists():
        pytest.skip("no equality report yet")
    data = common.read_json(report)
    assert data["all_non_equal_covered"], data["uncovered"][:10]


# ---------------------------------------------------------------- house rules
def test_no_em_dashes_in_new_files():
    files = list((ROOT / "deploy").rglob("*.py")) + list((ROOT / "deploy").glob("*.yaml")) + list((ROOT / "deploy").glob("*.md"))
    files += list((ROOT / "tests" / "serving").glob("*.py")) + list((ROOT / "tests" / "serving").glob("*.json"))
    files += [p for p in (ROOT / "requirements-deploy.txt", ROOT / "tests" / "run_serving.py") if p.exists()]
    report_dir = common.OUT / "report"
    files += list(report_dir.glob("*.md")) + [p for p in (common.OUT / "merge_notes.md",) if p.exists()]
    offenders = [str(p) for p in files if chr(0x2014) in p.read_text(encoding="utf-8")]
    assert not offenders, offenders
