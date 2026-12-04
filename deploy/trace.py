"""S1 access trace: which tables, columns, raw files and caches every grid call reads.

Usage:
    python deploy/trace.py run        # run the whole grid in stage/full with an EMPTY disk cache and the logging hooks
    python deploy/trace.py analyse    # parse the logged SQL and file reads into trace/calls.jsonl and trace/trace_summary.json

How the columns are found: every logged SELECT is explained (EXPLAIN (FORMAT JSON)) on a mirror database that has the
same tables as the foundation but no rows. Each TABLE_SCAN node there names its table, the projected columns and the
pushed-down filters. The foundation's own views read Parquet files, whose scan nodes do not name the view, which is why
the mirror is used. Raw Parquet reads (in-memory connections) are found from the read_parquet() paths in the SQL text.
The cache-building SQL is seen because the run starts with an empty cache folder; it is attributed to the call that
first needed the cache.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
from pathlib import Path
import pickle
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy import common  # noqa: E402

TRACE_DIR = common.OUT / "trace"
RUN_OUT = TRACE_DIR / "full_run.jsonl"
SQL_LOG = TRACE_DIR / "sql_log.pkl"
MIRROR = TRACE_DIR / "mirror.duckdb"
CALLS_OUT = TRACE_DIR / "calls.jsonl"
SUMMARY_OUT = TRACE_DIR / "trace_summary.json"
READ_PARQUET = re.compile(r"read_parquet\(\s*'([^']+)'", re.I)
SELECT_START = re.compile(r"^\s*(\(|SELECT|WITH|FROM|VALUES|TABLE)\b", re.I)


def run(grid=common.OUT / "grid.json", fresh_cache=True):
    stage = common.make_full_stage()
    if fresh_cache:
        common.rmtree(stage / "eda_output" / common.FULL_ROUND)
    env = common.stage_env(stage, "full")
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    started = time.time()
    command = [sys.executable, str(Path(__file__).with_name("runner.py")), "--stage", str(stage), "--grid", str(grid),
               "--out", str(RUN_OUT), "--trace", str(SQL_LOG)]
    result = subprocess.run(command, env=env)
    common.write_json(TRACE_DIR / "run_meta.json", {"seconds": time.time() - started, "returncode": result.returncode,
                                                    "command": command[1:], "fresh_cache": fresh_cache})
    return result.returncode


# ---------------------------------------------------------------------------------------------------- mirror
def build_mirror():
    import duckdb
    if MIRROR.exists():
        MIRROR.unlink()
    con = duckdb.connect(str(MIRROR))
    con.execute(f"ATTACH '{common.FULL_DB.as_posix()}' AS full_db (READ_ONLY)")
    names = [r[0] for r in con.execute("SELECT table_name FROM information_schema.tables WHERE table_catalog = 'full_db' ORDER BY 1").fetchall()]
    for name in names:
        con.execute(f'CREATE TABLE "{name}" AS SELECT * FROM full_db."{name}" LIMIT 0')
    con.execute("DETACH full_db")
    for statement in macro_statements():
        con.execute(statement)
    con.close()
    return names


def macro_statements(db=None):
    """CREATE MACRO statements for the foundation's table macros (measurement_window_by_signal and _by_object)."""
    import duckdb
    full = duckdb.connect(str(db or common.FULL_DB), read_only=True)
    rows = full.execute("SELECT function_name, function_type, parameters, macro_definition FROM duckdb_functions() "
                        "WHERE NOT internal AND function_type IN ('macro', 'table_macro') ORDER BY function_name").fetchall()
    full.close()
    out = []
    for name, kind, parameters, definition in rows:
        table = " TABLE" if kind == "table_macro" else ""
        out.append(f"CREATE OR REPLACE MACRO {name}({', '.join(parameters)}) AS{table} {definition}")
    return out


def mirror_connection():
    import duckdb
    con = duckdb.connect(str(MIRROR), read_only=True)
    con.execute("SET TimeZone='UTC'")
    try:
        con.execute("SET disabled_optimizers = 'statistics_propagation,empty_result_pullup'")
    except Exception:  # noqa: BLE001 - option names differ between versions; projections are what matters
        con.execute("SET disabled_optimizers = 'statistics_propagation'")
    views = (common.STAGE_FULL / "bettl_analytics" / "sql" / "views.sql").read_text(encoding="utf-8")
    con.execute(views)
    return con


def _walk(node, out):
    if isinstance(node, list):
        for item in node:
            _walk(item, out)
        return
    if not isinstance(node, dict):
        return
    info = node.get("extra_info") or {}
    if node.get("name") in ("TABLE_SCAN", "SEQ_SCAN") or info.get("Table"):
        projections = info.get("Projections") or []
        if isinstance(projections, str):
            projections = [projections]
        filters = info.get("Filters") or info.get("Table Filters") or ""
        if isinstance(filters, list):
            filters = " AND ".join(filters)
        out.append({"table": str(info.get("Table")).split(".")[-1].strip('"'), "columns": [p for p in projections if p], "filters": filters})
    elif node.get("name") == "READ_PARQUET" or info.get("Function") == "READ_PARQUET":
        projections = info.get("Projections") or []
        if isinstance(projections, str):
            projections = [projections]
        out.append({"table": None, "parquet": True, "columns": projections, "filters": info.get("Filters") or ""})
    for child in node.get("children", []):
        _walk(child, out)


TABLE_COLUMNS: dict = {}


def columns_in_filter(table, text):
    """Every column of the table named anywhere in a pushed-down filter (bare booleans such as "is_primary_for_analysis" too)."""
    if not text:
        return set()
    names = TABLE_COLUMNS.get(table) or []
    found = {c for c in names if re.search(r"(?<![A-Za-z0-9_])" + re.escape(c) + r"(?![A-Za-z0-9_])", text)}
    return found | (_filter_columns(text) & set(names) if names else _filter_columns(text))


def _filter_columns(text):
    return set(re.findall(r'\(?"?([a-z_][a-z0-9_]*)"?\s*(?:[<>=!]|IS |IN |~~|BETWEEN)', text or "", re.I))


def explain(con, sql, params):
    """Scans of one statement: [{table, columns, filters}] from the mirror plan."""
    plan = con.execute("EXPLAIN (FORMAT JSON) " + sql, params).fetchall()
    out = []
    for row in plan:
        _walk(json.loads(row[1]), out)
    return out


def classify_file(path, stage_root, main_root):
    p = Path(path)
    text = str(p).replace("\\", "/")
    if "/site-packages/" in text or "/Python313/" in text or text.endswith((".py", ".pyc")):
        return None
    for root, label in ((stage_root, "stage"), (main_root, "main")):
        try:
            rel = p.resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            continue
        if rel.startswith(("bettl_analytics/", "bettl_agent/", "prod_app/", "eda_app/")) and not rel.endswith((".json", ".yaml", ".yml", ".md", ".sql")):
            return None
        if rel.startswith(("bettl_analytics/", "bettl_agent/", "prod_app/", "eda_app/")):
            return {"kind": "code_data", "path": rel}
        if rel.startswith("eda_output/"):
            parts = rel.split("/")
            sub = parts[2] if len(parts) > 2 else ""
            name = parts[-1].rsplit("-", 1)[0] if parts[-1].endswith((".pkl", ".tmp")) else parts[-1]
            return {"kind": f"cache_{sub}" if sub in ("cache", "derived") else "eda_output", "path": rel, "name": name}
        if rel.startswith("prod_output/"):
            return {"kind": "runtime_artefact", "path": rel}
        if rel.startswith("data/"):
            return {"kind": "raw_data", "path": rel}
        if rel.startswith("foundation_output/"):
            return {"kind": "foundation", "path": rel}
        return {"kind": "other", "path": rel}
    return {"kind": "outside", "path": text}


def analyse():
    log = pickle.loads(SQL_LOG.read_bytes())
    grid = {c["id"]: c for c in common.read_json(common.OUT / "grid.json")["calls"]}
    runs = {}
    for line in RUN_OUT.read_text(encoding="utf-8").splitlines()[1:]:
        record = json.loads(line)
        runs[record["id"]] = {"ok": record["ok"], "ms": record["ms"], "error": record.get("error")}
    tables = build_mirror()
    con = mirror_connection()
    for table in tables:
        TABLE_COLUMNS[table] = [r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_name = ? "
                                                          "AND table_schema = 'main'", [table]).fetchall()]
    cache = {}
    per_call = collections.defaultdict(lambda: {"tables": collections.defaultdict(set), "filters": collections.defaultdict(set),
                                                "raw_parquet": collections.defaultdict(set), "files": set(), "caches_built": set(),
                                                "caches_read": set(), "sql_count": 0, "sql_failed": 0, "connections": set()})
    failures = []
    for call_id, label, sql, frozen in log["sql"]:
        key = call_id or "<import>"
        rec = per_call[key]
        rec["sql_count"] += 1
        rec["connections"].add(label)
        stripped = re.sub(r"^\s*(--[^\n]*\n\s*)*", "", sql)
        if label == ":memory:":
            paths = READ_PARQUET.findall(sql)
            scans = []
            if paths:
                import duckdb
                try:
                    plan = duckdb.connect().execute("EXPLAIN (FORMAT JSON) " + sql).fetchall()
                    for row in plan:
                        _walk(json.loads(row[1]), scans)
                except Exception as exc:  # noqa: BLE001
                    failures.append({"call": key, "sql": sql[:300], "error": str(exc)[:200]})
            columns = set(c for s in scans for c in s["columns"]) | set(c for s in scans for c in _filter_columns(s["filters"]))
            for path in paths:
                rel = path.replace("\\", "/").split("/data/", 1)[-1]
                rec["raw_parquet"]["data/" + rel].update(columns or {"*"})
            continue
        if not SELECT_START.match(stripped) or stripped.upper().startswith(("SET ", "CREATE ")):
            continue
        try:
            params = pickle.loads(frozen)
        except Exception:  # noqa: BLE001
            params = None
        signature = (sql, repr(params))
        if signature not in cache:
            try:
                cache[signature] = explain(con, sql, params if isinstance(params, (list, tuple, dict)) else None)
            except Exception as exc:  # noqa: BLE001
                cache[signature] = None
                failures.append({"call": key, "sql": sql[:400], "error": str(exc)[:300]})
        scans = cache[signature]
        if scans is None:
            rec["sql_failed"] += 1
            continue
        for scan in scans:
            if not scan.get("table"):
                continue
            rec["tables"][scan["table"]].update(scan["columns"])
            rec["tables"][scan["table"]].update(columns_in_filter(scan["table"], scan["filters"]))
            if scan["filters"]:
                rec["filters"][scan["table"]].add(scan["filters"][:300])
    # views.sql (run on every connection): its tables and columns are needed even if no traced query uses the views
    setup = {"tables": collections.defaultdict(set)}
    views_sql = (common.STAGE_FULL / "bettl_analytics" / "sql" / "views.sql").read_text(encoding="utf-8")
    for match in re.finditer(r"CREATE OR REPLACE TEMP VIEW (\w+) AS\s*(.*?);\s*(?=CREATE|--|$)", views_sql, re.S | re.I):
        body = match.group(2)
        try:
            for scan in explain(con, body, None):
                if scan.get("table"):
                    setup["tables"][scan["table"]].update(scan["columns"])
                    setup["tables"][scan["table"]].update(columns_in_filter(scan["table"], scan["filters"]))
        except Exception as exc:  # noqa: BLE001
            failures.append({"call": "<views.sql>", "sql": body[:200], "error": str(exc)[:200]})
    stage_root = common.STAGE_FULL
    for call_id, path, mode in log["files"]:
        info = classify_file(path, stage_root, common.MAIN)
        if info is None:
            continue
        rec = per_call[call_id or "<import>"]
        rec["files"].add((info["kind"], info["path"], "w" if any(m in mode for m in "wax+") else "r"))
        if info["kind"] in ("cache_cache", "cache_derived"):
            (rec["caches_built"] if any(m in mode for m in "wax+") else rec["caches_read"]).add(info["name"])
    for call_id, label in log["connections"]:
        per_call[call_id or "<import>"]["connections"].add(label)
    # write calls.jsonl
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    traced = 0
    with open(CALLS_OUT, "w", encoding="utf-8") as handle:
        for call_id, entry in grid.items():
            rec = per_call.get(call_id)
            run_info = runs.get(call_id, {})
            row = {"id": call_id, "kind": entry["kind"], "function": entry["function"], "params": entry.get("params"),
                   "filters": entry.get("filters"), "sources": entry["sources"], "ok": run_info.get("ok"), "ms": run_info.get("ms"),
                   "error": run_info.get("error"), "traced": call_id in runs}
            if rec:
                row.update({"tables": {t: sorted(c) for t, c in rec["tables"].items()},
                            "filters_seen": {t: sorted(f)[:5] for t, f in rec["filters"].items()},
                            "raw_parquet": {p: sorted(c) for p, c in rec["raw_parquet"].items()},
                            "caches_built": sorted(rec["caches_built"]), "caches_read": sorted(rec["caches_read"]),
                            "files": sorted(f"{k}:{m}:{p}" for k, p, m in rec["files"]), "sql_count": rec["sql_count"],
                            "sql_failed": rec["sql_failed"]})
            traced += call_id in runs
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    # summary per table
    by_table = collections.defaultdict(lambda: {"functions": set(), "columns": set(), "calls": 0, "filters": set()})
    cache_builders = collections.defaultdict(set)
    function_caches = collections.defaultdict(set)
    for call_id, rec in per_call.items():
        function = grid.get(call_id, {}).get("function", call_id)
        for table, columns in rec["tables"].items():
            item = by_table[table]
            item["functions"].add(function)
            item["columns"].update(columns)
            item["calls"] += 1
            item["filters"].update(list(rec["filters"].get(table, []))[:3])
        for name in rec["caches_built"]:
            cache_builders[name].add(function)
        for name in rec["caches_built"] | rec["caches_read"]:
            function_caches[function].add(name)
    for table, columns in setup["tables"].items():
        by_table[table]["columns"].update(columns)
        by_table[table]["functions"].add("<views.sql setup>")
    raw = collections.defaultdict(lambda: {"functions": set(), "columns": set()})
    files = collections.defaultdict(set)
    for call_id, rec in per_call.items():
        function = grid.get(call_id, {}).get("function", call_id)
        for path, columns in rec["raw_parquet"].items():
            folder = path.rsplit("/", 1)[0]
            raw[folder]["functions"].add(function)
            raw[folder]["columns"].update(columns)
        for kind, path, mode in rec["files"]:
            if kind in ("runtime_artefact", "code_data", "raw_data", "foundation", "other", "outside", "eda_output"):
                files[f"{kind}:{path}"].add(function)
    all_columns = {}
    import duckdb
    full = duckdb.connect(str(MIRROR), read_only=True)
    for table in tables:
        all_columns[table] = [r[0] for r in full.execute(f"SELECT column_name FROM information_schema.columns WHERE table_name = '{table}' ORDER BY ordinal_position").fetchall()]
    full.close()
    summary = {
        "grid_calls": len(grid), "traced_calls": traced, "traced_share": traced / len(grid) if grid else 0,
        "calls_ok": sum(1 for r in runs.values() if r["ok"]), "calls_failed": sum(1 for r in runs.values() if not r["ok"]),
        "unique_sql": len(cache), "sql_explain_failures": len(failures),
        "tables": {t: {"functions": sorted(v["functions"]), "n_functions": len(v["functions"]), "columns_used": sorted(v["columns"]),
                       "columns_all": all_columns.get(t, []), "columns_unused": [c for c in all_columns.get(t, []) if c not in v["columns"]],
                       "calls": v["calls"], "filters_sample": sorted(v["filters"])[:5]} for t, v in sorted(by_table.items())},
        "tables_unused": sorted(t for t in tables if t not in by_table),
        "raw_parquet": {k: {"functions": sorted(v["functions"]), "columns": sorted(v["columns"])} for k, v in raw.items()},
        "caches": {name: {"built_by": sorted(v)} for name, v in sorted(cache_builders.items())},
        "function_caches": {k: sorted(v) for k, v in sorted(function_caches.items())},
        "files": {k: sorted(v)[:10] for k, v in sorted(files.items())},
        "explain_failures": failures[:50],
    }
    common.write_json(SUMMARY_OUT, summary)
    print(json.dumps({k: summary[k] for k in ("grid_calls", "traced_calls", "calls_ok", "calls_failed", "unique_sql", "sql_explain_failures",
                                              "tables_unused")}, indent=1))
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["run", "analyse"])
    parser.add_argument("--keep-cache", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "run":
        return run(fresh_cache=not args.keep_cache)
    analyse()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
