"""Run grid calls inside one stage folder and write one JSON line per call (used by trace, warm and equality).

Usage (always as a separate process, so the analytics code is imported from the stage and not from the worktree):
    python deploy/runner.py --stage DIR --grid prod_output/serving/grid.json --out FILE.jsonl
        [--trace SQL_LOG.pkl] [--warm-db PATH] [--ids G0001,G0002] [--limit N]

--trace     log every SQL statement (with its parameters), every DuckDB connection and every file opened per call.
--rekey-db  re-key mode (used by bundle.py): run on the full side, reading its caches, and write to --rekey-out the
            serving-database key of every cache key used, so the very same cache files can ship under serving keys.
--warm-db   warm mode: the data is read from BETTL_DATA_ROOT (the full foundation), but the disk-cache keys are computed
            for PATH (the serving database), so the caches written are valid for the serving database.
The environment (BETTL_DATA_ROOT, EDA_ROUND) is set by the caller; see common.stage_env.
"""
from __future__ import annotations

import argparse
import builtins
import importlib
import io
import json
import os
from pathlib import Path
import pickle
import sys
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy import common  # noqa: E402

CURRENT = {"call": None}
SQL_LOG: list = []          # (call id, connection label, sql, params)
FILE_LOG: list = []         # (call id, path, mode)
CONNECTIONS: list = []      # (call id, label)


# ---------------------------------------------------------------------------------------------------- hooks
class _Proxy:
    """Logging wrapper around a DuckDB connection or cursor; everything else is passed through."""

    def __init__(self, real, label):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_label", label)

    def _log(self, sql, params):
        try:
            frozen = pickle.dumps(params)
        except Exception:  # noqa: BLE001
            frozen = pickle.dumps(repr(params))
        SQL_LOG.append((CURRENT["call"], self._label, str(sql), frozen))

    def execute(self, sql, parameters=None, *args, **kwargs):
        self._log(sql, parameters)
        result = self._real.execute(sql, parameters, *args, **kwargs) if parameters is not None else self._real.execute(sql, *args, **kwargs)
        return self if result is self._real else result

    def sql(self, sql, *args, **kwargs):
        self._log(sql, kwargs.get("params"))
        return self._real.sql(sql, *args, **kwargs)

    query = sql

    def cursor(self):
        return _Proxy(self._real.cursor(), self._label)

    def __getattr__(self, name):
        return getattr(self._real, name)

    def __setattr__(self, name, value):
        setattr(self._real, name, value)

    def __enter__(self):
        self._real.__enter__()
        return self

    def __exit__(self, *exc):
        return self._real.__exit__(*exc)


def install_trace_hooks():
    import duckdb
    real_connect = duckdb.connect

    def connect(database=":memory:", *args, **kwargs):
        label = str(database) if database not in (None, "", ":memory:") else ":memory:"
        CONNECTIONS.append((CURRENT["call"], label))
        return _Proxy(real_connect(database, *args, **kwargs), label)

    duckdb.connect = connect
    real_open = io.open

    def logged_open(file, mode="r", *args, **kwargs):
        try:
            if isinstance(file, (str, os.PathLike)):
                FILE_LOG.append((CURRENT["call"], os.fspath(file), mode))
        except Exception:  # noqa: BLE001
            pass
        return real_open(file, mode, *args, **kwargs)

    io.open = logged_open
    builtins.open = logged_open


REKEY: list = []            # (full-side key, serving key), both full sha256 hex digests


class _RekeyHash:
    """sha256 that also computes the digest the same input would have with the serving database's fingerprint."""

    def __init__(self, real, full_fp, serving_fp, data=b""):
        self._h, self._alt, self._full, self._serving, self._touched = real.sha256(), real.sha256(), full_fp, serving_fp, False
        if data:
            self.update(data)

    def update(self, data):
        self._h.update(data)
        raw = bytes(data)
        if self._full in raw:
            self._touched = True
            raw = raw.replace(self._full, self._serving)
        self._alt.update(raw)

    def hexdigest(self):
        value = self._h.hexdigest()
        if self._touched:
            REKEY.append((value, self._alt.hexdigest()))
        return value

    def digest(self):
        return self._h.digest()


class _RekeyHashlib:
    def __init__(self, real, full_fp, serving_fp):
        self._real, self._full, self._serving = real, full_fp, serving_fp

    def sha256(self, data=b""):
        return _RekeyHash(self._real, self._full, self._serving, data)

    def __getattr__(self, name):
        return getattr(self._real, name)


def install_rekey(serving_db, serving_fingerprint=None):
    """Re-key mode: run on the full side (reading its caches) and record, for every cache key, the serving database's key.

    The three cache layers hash "<database path>|<size>|<mtime_ns>" into their keys (cache._fingerprint,
    topic_g._fingerprint, topic_h._source_hash); the stand-in hashlib replaces that part in a second digest.
    """
    import hashlib
    cache = importlib.import_module("bettl_analytics.cache")
    stat = cache.DATABASE.stat()
    full_fp = f"{cache.DATABASE}|{stat.st_size}|{stat.st_mtime_ns}".encode()
    serving = Path(serving_db)
    sstat = serving.stat()
    serving_fp = (serving_fingerprint or f"{serving}|{sstat.st_size}|{sstat.st_mtime_ns}").encode()
    for name in ("bettl_analytics.cache", "bettl_analytics.queries.topic_g", "bettl_analytics.queries.topic_h"):
        importlib.import_module(name).hashlib = _RekeyHashlib(hashlib, full_fp, serving_fp)
    return {"full_fingerprint": full_fp.decode(), "serving_fingerprint": serving_fp.decode()}


def install_warm_keys(serving_db):
    """Disk-cache keys for the serving database while the data still comes from the full foundation."""
    serving_db = Path(serving_db)
    for name in ("bettl_analytics.cache", "bettl_analytics.queries.topic_g", "bettl_analytics.queries.topic_h"):
        module = importlib.import_module(name)
        module.DATABASE = serving_db


# ---------------------------------------------------------------------------------------------------- execution
def _figure_json(figure):
    import plotly.io as pio
    spec = json.loads(pio.to_json(figure, remove_uids=True))
    spec.get("layout", {}).pop("template", None)
    return spec


def _resolve(dotted):
    module_name, attribute = dotted.split(":")
    return getattr(importlib.import_module(module_name), attribute)


def execute(entry):
    """Run one grid entry and return its normalised output (or raise)."""
    from bettl_analytics import Filters, REGISTRY, run_analysis
    from bettl_analytics.registry import clear_cache
    kind = entry["kind"]
    if kind == "analysis":
        clear_cache()
        filters = Filters(**entry.get("filters", {}))
        result = run_analysis(entry["function"], filters, **entry.get("params", {}))
        out = {"title": result.title, "data": result.data, "columns": [c.model_dump() for c in result.columns],
               "headline": [m.model_dump() for m in result.headline], "n": result.n, "caveats": result.caveats,
               "chart_hint": result.chart_hint, "scope_filters": result.provenance.get("filters")}
        figures = {}
        for function in REGISTRY[entry["function"]].chart_functions:
            figures[f"{function.__module__}:{function.__name__}"] = _figure_json(function(result.model_copy(deep=True)))
        if entry.get("chart"):
            builder = _resolve(entry["chart"])
            figures[f"page {entry['chart']}"] = _figure_json(builder(result.model_copy(deep=True), profile="production"))
        out["figures"] = figures
        return common.normalise(out)
    if kind == "helper":
        return common.normalise(_resolve(entry["function"])(*entry.get("args", [])))
    if kind == "tool":
        clear_cache()
        from bettl_agent.tools import Session, execute as run_tool
        output, is_error = run_tool(Session(), entry["function"], dict(entry.get("params", {})))
        return common.normalise({"output": output, "is_error": is_error})
    raise ValueError(f"unknown kind {kind}")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", required=True)
    parser.add_argument("--grid", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--trace")
    parser.add_argument("--warm-db")
    parser.add_argument("--rekey-db", help="re-key mode: record serving-database cache keys for every key used")
    parser.add_argument("--rekey-out")
    parser.add_argument("--serving-fingerprint", help="cloud keys (after merge note 1): the BETTL_CACHE_FINGERPRINT value")
    parser.add_argument("--ids")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args(argv)
    grid = common.read_json(args.grid)["calls"]
    if args.ids:
        wanted = set(args.ids.split(","))
        grid = [g for g in grid if g["id"] in wanted]
    if args.limit:
        grid = grid[: args.limit]
    out_path = Path(args.out).resolve()
    trace_path = Path(args.trace).resolve() if args.trace else None
    grid_order = [g["function"] for g in grid]
    common.use_stage(args.stage)
    if trace_path:
        install_trace_hooks()
    started = time.perf_counter()
    import bettl_analytics  # noqa: F401  (registers the functions and charts)
    import_ms = (time.perf_counter() - started) * 1000
    if args.warm_db:
        install_warm_keys(args.warm_db)
    rekey_info = install_rekey(args.rekey_db, args.serving_fingerprint) if args.rekey_db else None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"meta": {"stage": args.stage, "data_root": os.environ.get("BETTL_DATA_ROOT"),
                                          "eda_round": os.environ.get("EDA_ROUND"), "import_ms": import_ms,
                                          "warm_db": args.warm_db, "calls": len(grid)}}) + "\n")
        for i, entry in enumerate(grid):
            CURRENT["call"] = entry["id"]
            first = entry["function"] not in seen
            seen.add(entry["function"])
            begin = time.perf_counter()
            record = {"id": entry["id"], "function": entry["function"], "kind": entry["kind"], "first_use": first}
            try:
                record["output"] = execute(entry)
                record["ok"] = True
            except Exception as exc:  # noqa: BLE001
                record["ok"] = False
                record["error"] = f"{type(exc).__name__}: {exc}"
                record["traceback"] = traceback.format_exc()[-2000:]
            record["ms"] = (time.perf_counter() - begin) * 1000
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            handle.flush()
            if (i + 1) % 25 == 0:
                print(f"{i + 1}/{len(grid)} calls, {time.perf_counter() - started:.0f} s", flush=True)
    CURRENT["call"] = None
    if trace_path:
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        with open(trace_path, "wb") as handle:
            pickle.dump({"sql": SQL_LOG, "files": FILE_LOG, "connections": CONNECTIONS, "grid_order": grid_order}, handle)
    if rekey_info:
        common.write_json(args.rekey_out, {**rekey_info, "pairs": sorted(set(REKEY))})
    print(f"done: {len(grid)} calls in {time.perf_counter() - started:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
