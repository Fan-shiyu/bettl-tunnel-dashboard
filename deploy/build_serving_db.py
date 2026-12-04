"""S2, S3, S5 and S6: build the slim read-only serving database from the full foundation.

Usage: python deploy/build_serving_db.py [--out prod_output/serving/build/bettl.duckdb] [--check-twice]

What it keeps (driven by trace/trace_summary.json, the S1 access trace):
- every table and column the trace shows as read, plus the tables and columns views.sql needs (it runs on every
  connection), under the same names, so the functions run unchanged;
- fact_measurement only inside these minute windows (S2):
    * each system-wide event episode, from 3 hours before its start to 7 days after its end (the widest Event replay
      window is 7 days after the start);
    * each fan run and each 1 October fan test, on that fan's motor current signal, from 12 minutes before the run to
      12 minutes after it (fan_run_profile shows 10 minutes either side);
    * the feed and UPS signals over the 7 days before each episode start (the power detection's baseline);
    * the full period for the signals that grid calls read minute by minute at run time (signal_detail follow-ons and
      agent calls), listed in KEEP_SIGNALS_FULL; other signals get the reduction R1 (see reductions.yaml);
- fact_event, fact_episode and the other tables with all rows but only the used columns (train detection activations
  are fact_event rows; the detection checks and counter increases ship as precomputed caches, see bundle.py).
What it always drops (S5): operator or user columns and free text not used as a category (PRIVACY pattern), every
table, view and column the trace does not show as used, and the *_v1 version copies unless used.
The raw Parquet files read at run time (data/...) are copied with only the used columns.
Rows keep the foundation's own scan order (preserve_insertion_order; only fact_measurement is sorted, see SORTED): some
functions pick the first of tied rows, so a different order would change their answers (issue I-02). The order is deterministic (files are read in name
order) and every table is checksummed; --check-twice
builds a second copy and compares the checksums (S6 acceptance).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy import common  # noqa: E402

BUILD_DIR = common.OUT / "build"
SUMMARY = common.OUT / "trace" / "trace_summary.json"
EVENT_BEFORE_S = 3 * 3600
EVENT_AFTER_S = 7 * 86400
FAN_MARGIN_S = 12 * 60
PRIVACY = re.compile(r"(operator|user|gebruiker|medewerker|bediener|initial|person|author|login|employee|naam_|e_?mail)", re.I)
FREE_TEXT_ALWAYS_DROP = {"fact_event": ["source_file", "file_row_number"]}   # lineage only; never a category
# Only fact_measurement is re-sorted (by signal and time): it compresses far better (353 MB instead of 504 MB) and every
# run-time reader of it sorts explicitly (signal_detail, fan_run_profile, the window macros). Other tables keep scan order.
SORTED = {"fact_measurement"}
ORDER = {"fact_measurement": ["signal_id", "ts_utc"], "fact_event": ["event_id"], "fact_episode": ["episode_id"],
         "agg_signal_hourly": ["signal_id", "hour_start_utc"], "agg_signal_daily": ["signal_id", "local_date"]}
# Columns the trace cannot see because a function reads them through SELECT * into pandas and uses them in Python.
# Filled from equality failures; every entry has a reason.
EXTRA_COLUMNS: dict[str, dict[str, str]] = {}
RAW_FOLDERS_RUNTIME = ["Data Challenge - Spoortunnel Best/niet opgeschoonde data/Setpoints"]


def keep_signals_full(grid_path=common.OUT / "grid.json"):
    """Signals read minute by minute over the whole period by grid calls (signal_detail, run_analysis signal_detail)."""
    out = set()
    for call in common.read_json(grid_path)["calls"]:
        params = call.get("params") or {}
        if call["kind"] == "analysis" and call["function"] == "signal_detail":
            out.add(int(params.get("signal", 412)))
        if call["kind"] == "tool" and params.get("function_id") == "signal_detail":
            inner = params.get("params") or {}
            if isinstance(inner, dict) and str(inner.get("signal", "412")).isdigit():
                out.add(int(inner.get("signal", 412)))
    return sorted(out)


def windows():
    """Minute windows from the analytics code itself (runs in stage/full, from its caches)."""
    from bettl_analytics.queries import topic_e, topic_f
    events = []
    for ep in topic_f.episodes():
        events.append({"episode": ep["episode_id"], "start": ep["start"] - EVENT_BEFORE_S, "end": (ep["end"] or ep["start"]) + EVENT_AFTER_S,
                       "operational": ep["operational"]})
    # The power detection compares the feed signals with their 1st percentile over the 7 days before the episode start
    # (topic_f.MAINS_LOOKBACK_S), so those signals keep that baseline too (found by the out-of-grid probe, issue I-06).
    baseline_signals = sorted(set(topic_f.FEED_SIGNALS) | set(topic_f.UPS_CHARGE_SIGNALS) | set(topic_f.UPS_RUNTIME_SIGNALS))
    baseline = []
    for ep in topic_f.episodes():
        for signal in baseline_signals:
            baseline.append({"signal_id": int(signal), "start": ep["start"] - topic_f.MAINS_LOOKBACK_S - topic_f.PRE_S - 3600,
                             "end": ep["start"], "kind": "event_baseline"})
    fans = topic_e.fans()
    fan_windows = list(baseline)
    for run in topic_e.runs_all():
        info = fans.get(run["fan"])
        if info is None or info.get("signal_id") is None:
            continue
        end = run["end"] if run["end"] is not None else run["start"]
        fan_windows.append({"signal_id": int(info["signal_id"]), "start": run["start"] - FAN_MARGIN_S,
                            "end": max(end, run["start"] + 60) + FAN_MARGIN_S + 60, "kind": "run"})
    for test in topic_e.test_rows_all():
        info = fans.get(test["object_key"])
        if info is None or info.get("signal_id") is None:
            continue
        end = test.get("end") or test["start"]
        fan_windows.append({"signal_id": int(info["signal_id"]), "start": test["start"] - FAN_MARGIN_S,
                            "end": max(end, test["start"] + 60) + FAN_MARGIN_S + 60, "kind": "test"})
    return {"events": events, "fans": fan_windows}


def plan(summary):
    """Tables and columns to keep, from the trace, minus privacy columns; with the reason for every drop."""
    keep, dropped_columns, privacy_hits = {}, [], []
    for table, info in summary["tables"].items():
        used = set(info["columns_used"]) | set(EXTRA_COLUMNS.get(table, {}))
        columns = []
        for column in info["columns_all"]:
            if column in FREE_TEXT_ALWAYS_DROP.get(table, []) and column not in EXTRA_COLUMNS.get(table, {}):
                dropped_columns.append({"table": table, "column": column, "reason": "lineage or free text, never a category"})
            elif PRIVACY.search(column):
                dropped_columns.append({"table": table, "column": column, "reason": "operator or user column (privacy)"})
                if column in used:
                    privacy_hits.append(f"{table}.{column}")
            elif column in used:
                columns.append(column)
            else:
                dropped_columns.append({"table": table, "column": column, "reason": "not read by any grid call"})
        if columns:
            keep[table] = columns
    dropped_tables = [{"table": t, "reason": "not read by any grid call"} for t in summary["tables_unused"]]
    dropped_tables += [{"table": t, "reason": "no column used"} for t in summary["tables"] if t not in keep]
    return keep, dropped_tables, dropped_columns, privacy_hits


def _select(table, columns):
    return ", ".join(f'"{c}"' for c in columns)


def _order(table, columns):
    order = [c for c in ORDER.get(table, []) if c in columns] or columns
    return ", ".join(f'"{c}"' for c in order)


def build(out_path, keep, wins, full_signals, log=print, source_db=None, macros=True):
    import duckdb
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", ".wal"):
        candidate = Path(str(out_path) + suffix)
        if candidate.exists():
            candidate.unlink()
    # Cap DuckDB memory (default is 80% of RAM): both builds run in one process, and an uncapped first build left
    # the second paging for hours on a busy 16 GB laptop. Beyond the cap DuckDB spills to disk; the output is the same.
    con = duckdb.connect(str(out_path), config={"memory_limit": os.environ.get("BETTL_BUILD_MEMORY", "3GB")})
    con.execute("SET TimeZone='UTC'")
    con.execute("SET preserve_insertion_order = true")
    con.execute(f"ATTACH '{Path(source_db or common.FULL_DB).as_posix()}' AS full_db (READ_ONLY)")
    con.execute("CREATE TEMP TABLE event_window (start_utc TIMESTAMPTZ, end_utc TIMESTAMPTZ)")
    con.executemany("INSERT INTO event_window VALUES (to_timestamp(?), to_timestamp(?))", [(w["start"], w["end"]) for w in wins["events"]])
    con.execute("CREATE TEMP TABLE fan_window (signal_id SMALLINT, start_utc TIMESTAMPTZ, end_utc TIMESTAMPTZ)")
    con.executemany("INSERT INTO fan_window VALUES (?, to_timestamp(?), to_timestamp(?))", [(w["signal_id"], w["start"], w["end"]) for w in wins["fans"]])
    con.execute("CREATE TEMP TABLE full_signal (signal_id SMALLINT)")
    con.executemany("INSERT INTO full_signal VALUES (?)", [(s,) for s in full_signals])
    stats = {}
    for table, columns in sorted(keep.items()):
        started = time.time()
        source = f'full_db."{table}"'
        where = ""
        if table == "fact_measurement":
            where = ("WHERE EXISTS (SELECT 1 FROM event_window w WHERE m.ts_utc BETWEEN w.start_utc AND w.end_utc) "
                     "OR EXISTS (SELECT 1 FROM fan_window w WHERE w.signal_id = m.signal_id AND m.ts_utc BETWEEN w.start_utc AND w.end_utc) "
                     "OR m.signal_id IN (SELECT signal_id FROM full_signal)")
        order = f" ORDER BY {_order(table, columns)}" if table in SORTED else ""
        sql = f'CREATE TABLE "{table}" AS SELECT {_select(table, columns)} FROM {source} m {where}{order}'
        con.execute(sql)
        rows = con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
        full_rows = con.execute(f"SELECT count(*) FROM {source}").fetchone()[0]
        stats[table] = {"rows": rows, "rows_full": full_rows, "columns": columns, "seconds": round(time.time() - started, 1)}
        log(f"{table}: {rows:,} of {full_rows:,} rows, {len(columns)} columns ({stats[table]['seconds']} s)")
    con.execute("DETACH full_db")
    if macros:
        from deploy.trace import macro_statements
        for statement in macro_statements(source_db):
            con.execute(statement)
    con.execute("CHECKPOINT")
    con.close()
    return stats


def table_sizes(path):
    import duckdb
    con = duckdb.connect(str(path), read_only=True)
    sizes = {}
    block = con.execute("SELECT block_size FROM pragma_database_size()").fetchone()[0]
    for (table,) in con.execute("SELECT table_name FROM information_schema.tables WHERE table_type = 'BASE TABLE' ORDER BY 1").fetchall():
        blocks = con.execute(f"SELECT count(DISTINCT block_id) FROM pragma_storage_info('{table}') WHERE block_id >= 0").fetchone()[0]
        sizes[table] = int(blocks) * int(block)
    con.close()
    return sizes


def checksums(path):
    """Per table: row count and two order-independent content hashes (S6 reproducibility)."""
    import duckdb
    con = duckdb.connect(str(path), read_only=True)
    out = {}
    for (table,) in con.execute("SELECT table_name FROM information_schema.tables WHERE table_type = 'BASE TABLE' ORDER BY 1").fetchall():
        n, x, s = con.execute(f'SELECT count(*), bit_xor(hash(t)), sum(hash(t) % 1000000007) FROM "{table}" t').fetchone()
        out[table] = {"rows": n, "xor": str(x), "sum": str(s)}
    con.close()
    return out


def copy_raw(keep_raw, summary, out_dir, log=print):
    """Copy the raw Parquet folders read at run time with only the used columns (privacy columns dropped)."""
    import duckdb
    copied = []
    raw = summary.get("raw_parquet", {})
    for folder in keep_raw:
        source = common.MAIN / "data" / folder
        if not source.exists():
            continue
        used = set()
        for key, info in raw.items():
            if key.replace("\\", "/").rstrip("/").endswith(folder.split("/")[-1]):
                used |= set(info["columns"])
        for path in sorted(source.glob("*.parquet")):
            con = duckdb.connect()
            all_columns = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path.as_posix()}')").fetchall()]
            columns = [c for c in all_columns if (c in used or "*" in used) and not PRIVACY.search(c)]
            target = Path(out_dir) / "data" / folder / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            select = ", ".join(f'"{c}"' for c in columns) or "1 AS placeholder"
            con.execute(f"COPY (SELECT {select} FROM read_parquet('{path.as_posix()}')) TO '{target.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)")
            con.close()
            copied.append({"file": f"data/{folder}/{path.name}", "columns_kept": columns,
                           "columns_dropped": [c for c in all_columns if c not in columns]})
            log(f"raw {path.name}: kept {columns}")
    return copied


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(BUILD_DIR / "bettl.duckdb"))
    parser.add_argument("--check-twice", action="store_true")
    args = parser.parse_args(argv)
    os.environ.update(common.stage_env(common.make_full_stage(), "full"))
    common.use_stage(common.STAGE_FULL)
    summary = common.read_json(SUMMARY)
    keep, dropped_tables, dropped_columns, privacy_hits = plan(summary)
    wins = windows()
    full_signals = keep_signals_full()
    started = time.time()
    common.rmtree(BUILD_DIR / "data")
    stats = build(args.out, keep, wins, full_signals)
    raw = copy_raw(RAW_FOLDERS_RUNTIME, summary, BUILD_DIR)
    sums = checksums(args.out)
    sizes = table_sizes(args.out)
    report = {"database": args.out, "bytes": Path(args.out).stat().st_size, "seconds": round(time.time() - started, 1),
              "tables": {t: {**stats[t], **sums.get(t, {}), "approx_bytes": sizes.get(t)} for t in stats},
              "dropped_tables": dropped_tables, "dropped_columns": dropped_columns, "privacy_columns_used_by_functions": privacy_hits,
              "raw_files": raw, "windows": {"events": wins["events"], "fan_windows": sum(1 for w in wins["fans"] if w["kind"] in ("run", "test")),
                                            "fan_signals": sorted({w["signal_id"] for w in wins["fans"] if w["kind"] in ("run", "test")}),
                                            "fan_runs": sum(1 for w in wins["fans"] if w["kind"] == "run"),
                                            "event_baseline_windows": sum(1 for w in wins["fans"] if w["kind"] == "event_baseline"),
                                            "event_baseline_signals": sorted({w["signal_id"] for w in wins["fans"] if w["kind"] == "event_baseline"}),
                                            "fan_tests": sum(1 for w in wins["fans"] if w["kind"] == "test")},
              "signals_full_period": full_signals, "extra_columns": EXTRA_COLUMNS,
              "rules": {"event_before_s": EVENT_BEFORE_S, "event_after_s": EVENT_AFTER_S, "fan_margin_s": FAN_MARGIN_S}}
    if args.check_twice:
        second = Path(args.out).with_name("bettl_check.duckdb")
        build(second, keep, wins, full_signals, log=lambda *_: None)
        sums2 = checksums(second)
        report["reproducible"] = sums2 == sums
        report["second_build_checksums_equal_tables"] = sum(1 for t in sums if sums2.get(t) == sums[t])
        second.unlink()
    common.write_json(BUILD_DIR / "build_report.json", report)
    print(json.dumps({"bytes": report["bytes"], "tables": len(stats), "seconds": report["seconds"], "privacy_hits": privacy_hits,
                      "reproducible": report.get("reproducible")}, indent=1))
    for t, info in sorted(report["tables"].items(), key=lambda kv: -(kv[1]["approx_bytes"] or 0)):
        print(f"  {t:32s} {info['rows']:>12,} rows  ~{(info['approx_bytes'] or 0) / 1e6:8.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
