"""S7 equality harness: every grid call on the full foundation and on the installed serving package, compared.

Usage:
    python deploy/equality.py run-full       # stage/full (full foundation, its caches): equality/full_run.jsonl
    python deploy/equality.py run-serving    # fresh stage/app from the package (fetch_data.install_local), no access to
                                             # the full data: equality/serving_run.jsonl, runtime SQL log, cache misses
    python deploy/equality.py compare        # equality/report.json and equality/differences.jsonl
    python deploy/equality.py all            # the three steps (the command to rerun on the merged dev)

Compared per call: title, data rows (floats within 1e-9 absolute or relative), columns, headline values, n, caveats,
chart hint, figure data and layout of every registered chart and page chart; for agent tools the full tool output.
A call is equal when everything matches; rows that only differ in order count as equal and are flagged.
Every non-equal call must be covered by an entry in deploy/reductions.yaml. The trace run (trace/full_run.jsonl, built
from an empty cache) is a second full run: calls that differ between the two full runs are nondeterministic on the
full foundation itself and are reported separately.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy import common  # noqa: E402

EQ_DIR = common.OUT / "equality"
FULL_RUN = EQ_DIR / "full_run.jsonl"
FULL_RUN_2 = common.OUT / "trace" / "full_run.jsonl"
SERVING_RUN = EQ_DIR / "serving_run.jsonl"
SERVING_SQL = EQ_DIR / "serving_sql.pkl"
REPORT = EQ_DIR / "report.json"
DIFFS = EQ_DIR / "differences.jsonl"
REDUCTIONS = Path(__file__).with_name("reductions.yaml")
GRID = common.OUT / "grid.json"


def configure(tag=None):
    """tag=None: the acceptance grid (equality/). tag="probe": the out-of-grid probe (probe/, from probe_grid.json),
    used to find what the deployed version cannot do; it is not part of the acceptance."""
    global EQ_DIR, FULL_RUN, FULL_RUN_2, SERVING_RUN, SERVING_SQL, REPORT, DIFFS, GRID
    if not tag:
        return
    EQ_DIR = common.OUT / tag
    FULL_RUN, SERVING_RUN, SERVING_SQL = EQ_DIR / "full_run.jsonl", EQ_DIR / "serving_run.jsonl", EQ_DIR / "serving_sql.pkl"
    REPORT, DIFFS, GRID = EQ_DIR / "report.json", EQ_DIR / "differences.jsonl", common.OUT / f"{tag}_grid.json"
    FULL_RUN_2 = EQ_DIR / "none.jsonl"


def _runner(stage, side, out, extra=None, trace=None, env_extra=None):
    env = common.stage_env(stage, side, env_extra)
    command = [sys.executable, str(Path(__file__).with_name("runner.py")), "--stage", str(stage), "--grid", str(GRID), "--out", str(out)]
    if trace:
        command += ["--trace", str(trace)]
    command += extra or []
    started = time.time()
    result = subprocess.run(command, env=env)
    return {"returncode": result.returncode, "seconds": time.time() - started}


def run_full():
    stage = common.make_full_stage()
    meta = _runner(stage, "full", FULL_RUN)
    common.write_json(EQ_DIR / "full_meta.json", meta)
    return meta


def cache_listing(stage):
    base = Path(stage) / "eda_output" / common.SERVING_ROUND
    return sorted(p.relative_to(stage).as_posix() for p in base.rglob("*") if p.is_file()) if base.exists() else []


def install_serving(stage=common.STAGE_APP, package=None):
    """Fresh code export plus the package installed with the downloader's local mode (same checks as a download)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from deploy import fetch_data
    package = package or (common.OUT / "package")
    common.rmtree(stage)
    common.export_code(stage)
    status = fetch_data.install_local(package, stage)
    return status


def run_serving(install=True):
    stage = common.STAGE_APP
    status = install_serving(stage) if install else {"status": "reused"}
    before = cache_listing(stage)
    meta = _runner(stage, "serving", SERVING_RUN, trace=SERVING_SQL)
    after = cache_listing(stage)
    meta.update({"install": status, "cache_files_before": len(before), "cache_files_after": len(after),
                 "cache_misses": sorted(set(after) - set(before))})
    common.write_json(EQ_DIR / "serving_meta.json", meta)
    return meta


# ---------------------------------------------------------------------------------------------------- comparison
def load_run(path):
    rows = {}
    meta = None
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            if "meta" in record:
                meta = record["meta"]
                continue
            rows[record["id"]] = record
    return meta, rows


def _sorted_rows(rows):
    def key(row):
        def r(v):
            return round(v, 6) if isinstance(v, float) else v
        return json.dumps({k: r(v) for k, v in row.items()} if isinstance(row, dict) else r(row), sort_keys=True, default=str)
    return sorted(rows, key=key)


def compare_records(full, serving):
    """(status, differences): status is equal, equal_row_order, differs or error_mismatch."""
    if not full.get("ok") or not serving.get("ok"):
        if full.get("ok") == serving.get("ok") and (full.get("error") == serving.get("error")):
            return "equal", []
        return "differs", [{"path": "error", "full": full.get("error"), "serving": serving.get("error")}]
    a, b = full["output"], serving["output"]
    diffs = common.compare(a, b)
    if not diffs:
        return "equal", []
    if isinstance(a, dict) and isinstance(b, dict) and isinstance(a.get("data"), list) and isinstance(b.get("data"), list):
        a2 = dict(a, data=_sorted_rows(a["data"]))
        b2 = dict(b, data=_sorted_rows(b["data"]))
        a2.pop("figures", None)
        b2.pop("figures", None)
        if not common.compare(a2, b2):
            figure_diffs = common.compare(a.get("figures"), b.get("figures"), "figures")
            if not figure_diffs:
                return "equal_row_order", []
    return "differs", diffs


def load_reductions():
    import yaml
    if not REDUCTIONS.exists():
        return []
    return (yaml.safe_load(REDUCTIONS.read_text(encoding="utf-8")) or {}).get("reductions", [])


def _function_of(entry):
    if entry["kind"] == "tool" and entry["function"] == "run_analysis":
        return entry["params"].get("function_id")
    if entry["kind"] == "tool" and entry["function"] == "explain_element":
        try:
            from bettl_analytics.catalog.elements import ELEMENT_INDEX  # noqa: F401  (only available in a stage)
        except ImportError:
            pass
        return entry["params"].get("id")
    return entry["function"]


def matches(reduction, entry, diffs):
    function = _function_of(entry)
    names = set(reduction.get("functions", []))
    elements = set(reduction.get("elements", []))
    if function not in names and function not in elements and entry["function"] not in names:
        return False
    if reduction.get("kinds") and entry["kind"] not in reduction["kinds"]:
        return False
    params = entry["params"].get("params", entry["params"]) if entry["kind"] == "tool" else entry["params"]
    for name, allowed in (reduction.get("params") or {}).items():
        value = params.get(name)
        if isinstance(allowed, dict) and "not_in" in allowed:
            if value in allowed["not_in"]:
                return False
        elif value not in (allowed if isinstance(allowed, list) else [allowed]):
            return False
    paths = reduction.get("paths")
    if paths and diffs:
        if not all(any(p in d["path"] for p in paths) for d in diffs):
            return False
    return True


def compare_runs():
    grid = {c["id"]: c for c in common.read_json(GRID)["calls"]}
    _, full = load_run(FULL_RUN)
    _, serving = load_run(SERVING_RUN)
    full2 = load_run(FULL_RUN_2)[1] if FULL_RUN_2.exists() else {}
    reductions = load_reductions()
    status_counts = collections.Counter()
    by_source = collections.defaultdict(collections.Counter)
    covered = collections.defaultdict(list)
    uncovered, nondeterministic, missing = [], [], []
    EQ_DIR.mkdir(parents=True, exist_ok=True)
    with open(DIFFS, "w", encoding="utf-8") as handle:
        for call_id, entry in grid.items():
            if call_id not in full or call_id not in serving:
                missing.append(call_id)
                status_counts["missing"] += 1
                continue
            status, diffs = compare_records(full[call_id], serving[call_id])
            nondet = False
            if status == "differs" and call_id in full2:
                status_full, _ = compare_records(full[call_id], full2[call_id])
                nondet = status_full == "differs"
            label = "equal" if status.startswith("equal") else ("nondeterministic_full" if nondet else "differs")
            status_counts[status if label == "equal" else label] += 1
            for source in {s.split(":")[0] for s in entry["sources"]}:
                by_source[source][label] += 1
            if label == "equal":
                continue
            row = {"id": call_id, "kind": entry["kind"], "function": entry["function"], "params": entry["params"],
                   "filters": entry.get("filters"), "sources": entry["sources"], "label": label,
                   "differences": [{**d, "full": common.short(d["full"]), "serving": common.short(d["serving"])} for d in diffs[:10]]}
            if label == "nondeterministic_full":
                nondeterministic.append(row)
            else:
                hit = next((r for r in reductions if matches(r, entry, diffs)), None)
                row["reduction"] = hit["id"] if hit else None
                if hit:
                    covered[hit["id"]].append(call_id)
                else:
                    uncovered.append(call_id)
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    serving_meta = common.read_json(EQ_DIR / "serving_meta.json") if (EQ_DIR / "serving_meta.json").exists() else {}
    first_use = sorted(({"function": r["function"], "ms": r["ms"], "id": r["id"]} for r in serving.values() if r.get("first_use")),
                       key=lambda x: -x["ms"])
    report = {
        "grid_calls": len(grid), "compared": len(grid) - len(missing), "missing": missing[:50],
        "status": dict(status_counts),
        "equal": status_counts["equal"] + status_counts["equal_row_order"], "equal_row_order": status_counts["equal_row_order"],
        "differs": status_counts["differs"], "nondeterministic_full": status_counts["nondeterministic_full"],
        "covered_by_reduction": {k: len(v) for k, v in covered.items()}, "uncovered": uncovered,
        "all_non_equal_covered": not uncovered,
        "by_source": {k: dict(v) for k, v in sorted(by_source.items())},
        "reductions": [{"id": r["id"], "title": r.get("title"), "caveat": r.get("caveat"), "calls": covered.get(r["id"], [])} for r in reductions],
        "nondeterministic": [{"id": r["id"], "function": r["function"], "paths": [d["path"] for d in r["differences"][:5]]} for r in nondeterministic],
        "first_use_ms": first_use, "first_use_over_30s": [x for x in first_use if x["ms"] > 30000],
        "serving_errors": sorted({r["error"] for r in serving.values() if not r.get("ok")})[:20],
        "cache_misses": serving_meta.get("cache_misses", []),
    }
    common.write_json(REPORT, report)
    print(json.dumps({k: report[k] for k in ("grid_calls", "compared", "status", "covered_by_reduction", "all_non_equal_covered")}, indent=1))
    print("uncovered:", len(uncovered), uncovered[:20])
    print("cache misses:", len(report["cache_misses"]), "first use > 30 s:", len(report["first_use_over_30s"]))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["run-full", "run-serving", "compare", "all"])
    parser.add_argument("--no-install", action="store_true", help="reuse the installed stage/app (debugging only)")
    parser.add_argument("--tag", help="probe: run the out-of-grid probe (prod_output/serving/probe_grid.json) instead")
    args = parser.parse_args(argv)
    configure(args.tag)
    if args.command in ("run-full", "all"):
        print(run_full())
    if args.command in ("run-serving", "all"):
        print(run_serving(install=not args.no_install))
    if args.command in ("compare", "all"):
        report = compare_runs()
        return 0 if report["all_non_equal_covered"] and not report["missing"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
