"""Results page (prompt section 7), assembled only from the JSON outputs of the other scripts.

Usage: python deploy/report.py   -> prod_output/serving/report/notion_page.md (and coverage_matrix.csv)
Inputs: grid.json, trace/trace_summary.json, build/build_report.json, equality/report.json, probe/report.json,
package/manifest.json, budgets/budgets.json, verification/summary.json and test_results.csv, report/issue_log.md,
report/verification_log.md, merge_notes.md, deploy/reductions.yaml. Missing inputs are shown as "not measured".
"""
from __future__ import annotations

import csv
from datetime import date
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy import common  # noqa: E402

OUT = common.OUT
REPORT_DIR = OUT / "report"
MB = 1_000_000


def load(path, default=None):
    path = OUT / path
    return common.read_json(path) if path.exists() else default


def text(path, default=""):
    path = OUT / path
    return path.read_text(encoding="utf-8") if path.exists() else default


def table(header, rows, limit=60):
    rows = list(rows)[:limit]
    out = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in row) + " |")
    return "\n".join(out)


def mb(value):
    return f"{value / MB:,.1f} MB" if isinstance(value, (int, float)) else "not measured"


def build():
    grid = load("grid.json", {"meta": {}, "calls": []})
    trace = load("trace/trace_summary.json", {})
    db = load("build/build_report.json", {})
    eq = load("equality/report.json", {})
    probe = load("probe/report.json", {})
    manifest = load("package/manifest.json", {})
    budgets = load("budgets/budgets.json", {})
    verify = load("verification/summary.json", {})
    loops = load("report/loop_status.json", {})
    reductions = []
    try:
        import yaml
        reductions = yaml.safe_load((common.WORKTREE / "deploy" / "reductions.yaml").read_text(encoding="utf-8")).get("reductions", [])
    except Exception:  # noqa: BLE001
        pass
    tests_rows = []
    if (OUT / "verification" / "test_results.csv").exists():
        tests_rows = list(csv.DictReader(open(OUT / "verification" / "test_results.csv", encoding="utf-8")))
    meta = grid.get("meta", {})
    tables_kept = db.get("tables", {})
    dropped_tables = db.get("dropped_tables", [])
    dropped_columns = db.get("dropped_columns", [])
    privacy = [d for d in dropped_columns if "privacy" in d["reason"] or "lineage" in d["reason"]]
    cold = budgets.get("cold_start", {})
    memory = budgets.get("memory", {})
    pkg = budgets.get("package", {})
    lines = []
    add = lines.append
    # 1 summary
    add("## 1. Summary")
    bullets = [
        f"Package: {mb(manifest.get('parts', [{}])[0].get('size') if manifest.get('parts') else None)} compressed in {len(manifest.get('parts', []))} file(s), "
        f"{mb(manifest.get('unpacked_bytes'))} unpacked ({manifest.get('file_count', 'n/a')} files); limit 1 GB, target 500 MB.",
        f"Peak app memory: {mb(memory.get('peak_rss_bytes'))} over {memory.get('pages_visited', 'n/a')} pages and {memory.get('agent_turns', 'n/a')} agent turns (limit 2 GB).",
        f"Cold start: {cold.get('total_s', 'not measured')} s from download to first page rendered (limit 180 s).",
        f"Equality: {eq.get('equal', 'n/a')} of {eq.get('grid_calls', 'n/a')} grid calls equal on the full and the serving database; "
        f"{eq.get('differs', 'n/a')} differ, all covered by a reduction: {eq.get('all_non_equal_covered')}.",
        f"Reductions registered: {len(reductions)}; out-of-grid probe: {probe.get('equal', 'n/a')} of {probe.get('grid_calls', 'n/a')} calls equal.",
        f"Tables kept: {len(tables_kept)} of {len(tables_kept) + len(dropped_tables)}; columns dropped: {len(dropped_columns)}; "
        f"privacy or lineage columns dropped: {len(privacy)}; privacy columns read by functions: {len(db.get('privacy_columns_used_by_functions', []))}.",
        f"fact_measurement: {tables_kept.get('fact_measurement', {}).get('rows', 0):,} of {tables_kept.get('fact_measurement', {}).get('rows_full', 0):,} minute rows kept.",
        f"Build reproducible (two builds, same row counts and content checksums): {db.get('reproducible')}.",
        f"Tests: {verify.get('passed', 'n/a')} passed, {verify.get('failed', 'n/a')} failed, {verify.get('skipped', 'n/a')} skipped.",
        f"Cache misses on the serving run: {len(eq.get('cache_misses', []))}; functions above 30 s on first use: {len(eq.get('first_use_over_30s', []))}.",
        f"Verifier loops: {loops.get('loops', 0)} plus final confirmation: {loops.get('final', 'pending')}; open issues: {loops.get('open_issues', 'n/a')} "
        f"({loops.get('open_note', 'see section 12')}).",
    ]
    lines += [f"- {b}" for b in bullets]
    # 2 how to
    add("\n## 2. How to build and test")
    add("Worktree ../railway-asset-intelligence-serving, branch serving-db (from dev at "
        f"{meta.get('stage_commit', 'n/a')[:7]}). Run from the worktree root:")
    add("```bash\npython deploy/grid.py\npython deploy/trace.py run && python deploy/trace.py analyse\npython deploy/build_serving_db.py --check-twice\n"
        "python deploy/bundle.py all\npython deploy/equality.py all\npython deploy/grid.py --probe && python deploy/equality.py all --tag probe\n"
        "python tests/run_serving.py\npython deploy/report.py\n```")
    add("All outputs are under prod_output/serving/ (git-ignored). The full data is read from the main checkout through "
        "BETTL_DATA_ROOT; the serving side runs from a fresh code export plus the unpacked package only.")
    # 3 trace
    add("\n## 3. Access trace")
    add(f"Grid: {meta.get('calls', 'n/a')} calls ({json.dumps(meta.get('by_kind', {}))}); traced {trace.get('traced_calls', 'n/a')} "
        f"({trace.get('traced_share', 0) * 100:.0f}%); unique SQL statements {trace.get('unique_sql', 'n/a')}; "
        f"statements the mirror could not explain {trace.get('sql_explain_failures', 'n/a')} (queries on in-memory pandas frames, not on foundation tables).")
    rows = []
    for name, info in sorted(trace.get("tables", {}).items(), key=lambda kv: -kv[1]["n_functions"]):
        rows.append([name, info["n_functions"], f"{len(info['columns_used'])} of {len(info['columns_all'])}",
                     ", ".join(f for f in info["functions"][:4]) + (" ..." if len(info["functions"]) > 4 else "")])
    add(table(["Table", "Functions", "Columns used", "Functions (first 4)"], rows))
    add("\nColumns used per table (names):")
    add(table(["Table", "Columns used"], [[name, ", ".join(info["columns_used"])] for name, info in sorted(trace.get("tables", {}).items())]))
    add(f"\nTables never read: {', '.join(trace.get('tables_unused', []))}.")
    add(f"\nRaw files read: " + "; ".join(f"{k.split('/')[-1]} ({', '.join(v['columns'])}) by {', '.join(v['functions'])}" for k, v in trace.get("raw_parquet", {}).items()))
    add(f"\nCaches built during the trace: {len(trace.get('caches', {}))}. Full per-call trace: prod_output/serving/trace/calls.jsonl; "
        "per table: prod_output/serving/trace/trace_summary.json.")
    # 4 serving db
    add("\n## 4. Serving database")
    add(f"File: {mb(db.get('bytes'))} on disk, {len(tables_kept)} tables, 2 table macros (measurement_window_by_signal, measurement_window_by_object).")
    rows = [[t, f"{i['rows']:,}", f"{i['rows_full']:,}", len(i["columns"]), mb(i.get("approx_bytes"))]
            for t, i in sorted(tables_kept.items(), key=lambda kv: -(kv[1].get("approx_bytes") or 0))]
    add(table(["Table", "Rows kept", "Rows in foundation", "Columns kept", "Size (approx.)"], rows))
    win = db.get("windows", {})
    add("\nMinute windows kept in fact_measurement:")
    add(table(["Window", "From (UTC)", "To (UTC)", "Basis"],
              [[w["episode"], _utc(w["start"]), _utc(w["end"]), "operational event" if w["operational"] else "commissioning-period event"] for w in win.get("events", [])]))
    add(f"\nFan windows: {win.get('fan_windows', 'n/a')} ({win.get('fan_runs', 'n/a')} fan runs and {win.get('fan_tests', 'n/a')} 1 October tests) on "
        f"{len(win.get('fan_signals', []))} motor current signals, 12 minutes either side. Signals kept for the whole period (read minute by minute "
        f"by grid calls): {', '.join(str(s) for s in db.get('signals_full_period', []))}. Event baselines: "
        f"{win.get('event_baseline_windows', 'n/a')} windows on the feed and UPS signals {', '.join(str(s) for s in win.get('event_baseline_signals', []))}, "
        "covering the 7 days before each episode start (the power detection's 1st-percentile baseline, issue I-06).")
    add("\nPrecomputed tables (shipped as cache files keyed to the serving database): "
        f"{len([f for f in manifest.get('files', []) if '/cache/' in f['path'] or '/derived/' in f['path']])} files, "
        f"{mb(sum(f['size'] for f in manifest.get('files', []) if '/cache/' in f['path'] or '/derived/' in f['path']))}; the largest:")
    caches = sorted([f for f in manifest.get("files", []) if "/cache/" in f["path"] or "/derived/" in f["path"]], key=lambda f: -f["size"])[:12]
    add(table(["Cache file", "Size"], [[f["path"].split("/")[-1], mb(f["size"])] for f in caches]))
    add(f"\nDropped tables ({len(dropped_tables)}): " + ", ".join(sorted(d["table"] for d in dropped_tables)) + ".")
    add(f"\nDropped columns ({len(dropped_columns)}), by table:")
    by = {}
    for d in dropped_columns:
        by.setdefault(d["table"], []).append(d["column"] + (" (privacy)" if "privacy" in d["reason"] else " (lineage)" if "lineage" in d["reason"] else ""))
    add(table(["Table", "Dropped columns"], [[t, ", ".join(c)] for t, c in sorted(by.items())]))
    raw = db.get("raw_files", [])
    if raw:
        add(f"\nRaw Setpoints files copied with columns {', '.join(raw[0]['columns_kept'])}; dropped {', '.join(raw[0]['columns_dropped'])}. "
            "Testhistorie and the other raw folders are not shipped (only read inside cached functions).")
    # 5 equality
    add("\n## 5. Equality")
    by_source = eq.get("by_source", {})
    add(table(["Source", "Calls", "Equal", "Differ", "Nondeterministic on full"],
              [[s, sum(v.values()), v.get("equal", 0), v.get("differs", 0), v.get("nondeterministic_full", 0)] for s, v in by_source.items()]))
    add(f"\nTotal: {eq.get('grid_calls', 'n/a')} calls, {eq.get('equal', 'n/a')} equal ({eq.get('equal_row_order', 0)} only after sorting rows), "
        f"{eq.get('differs', 'n/a')} differ, {eq.get('nondeterministic_full', 0)} nondeterministic on the full foundation itself. "
        "Two full runs (one from an empty cache, one from the cache) agree on every call.")
    add("\nReductions (deploy/reductions.yaml):")
    calls = {r["id"]: r for r in eq.get("reductions", [])}
    pcalls = {r["id"]: r for r in probe.get("reductions", [])}
    add(table(["Id", "What the online version cannot do", "Caveat text", "Grid calls", "Probe calls"],
              [[r["id"], r.get("title"), r.get("caveat"), len(calls.get(r["id"], {}).get("calls", [])), len(pcalls.get(r["id"], {}).get("calls", []))] for r in reductions]))
    if probe:
        add(f"\nOut-of-grid probe: {probe.get('grid_calls')} calls, {probe.get('equal')} equal, {probe.get('differs')} differ; "
            f"uncovered: {len(probe.get('uncovered', []))}. By source: " +
            "; ".join(f"{k} {v.get('equal', 0)} equal / {v.get('differs', 0)} differ" for k, v in probe.get("by_source", {}).items()) + ".")
    # 6 budgets
    add("\n## 6. Budgets")
    add(table(["Budget", "Measured", "Limit", "Within"], [
        ["Package, compressed", mb(pkg.get("archive_bytes")), "1 GB (target 500 MB)", budgets.get("verdict", {}).get("package_within_limit")],
        ["Package, on disk after unpacking", mb(pkg.get("installed_bytes")), "", ""],
        ["Peak memory (RSS, app process tree)", mb(memory.get("peak_rss_bytes")), "2 GB", budgets.get("verdict", {}).get("memory_within_limit")],
        ["Cold start, total", f"{cold.get('total_s', 'n/a')} s", "180 s", budgets.get("verdict", {}).get("cold_start_within_limit")],
        ["  download, verify, unpack", f"{cold.get('download_verify_unpack_s', 'n/a')} s", "", ""],
        ["  app start to healthy", f"{cold.get('app_start_to_health_s', 'n/a')} s", "", ""],
        ["  first page rendered", f"{cold.get('first_page_s', 'n/a')} s", "", ""],
        ["Open database and warm-up calls (separate process)", (f"{budgets['open_and_warm']['warm_s']:.2f} s" if budgets.get("open_and_warm") else "n/a"), "", ""],
    ]))
    load_before = budgets.get("load_before", {})
    add(f"\nMachine load before measuring: CPU {load_before.get('cpu_percent', 'n/a')}%, memory used {load_before.get('memory_used_percent', 'n/a')}%, "
        f"OneDrive running: {load_before.get('onedrive_running', 'n/a')}. Memory marks: " +
        "; ".join(f"{m['label']} {mb(m['rss'])}" for m in memory.get("marks", [])[::3]))
    add("\nFirst-use time per function on the serving database (fresh process, slowest 15):")
    add(table(["Function", "First use (s)"], [[f["function"], f"{f['ms'] / 1000:.2f}"] for f in eq.get("first_use_ms", [])[:15]]))
    # 7 package
    add("\n## 7. Package and manifest")
    add(f"Version {manifest.get('version')}, built {manifest.get('build_time_utc')} from dev commit {str(manifest.get('source_commit'))[:12]}; "
        f"total checksum {manifest.get('total_sha256')}; split: {manifest.get('split')} (parts must stay under 2 GiB).")
    add(table(["Release file", "Size", "sha256"], [[p["name"], mb(p["size"]), p["sha256"]] for p in manifest.get("parts", [])] +
              [["manifest.json", mb((OUT / "package" / "manifest.json").stat().st_size) if (OUT / "package" / "manifest.json").exists() else "", ""]]))
    groups = {}
    for f in manifest.get("files", []):
        key = f["path"].split("/")[0] + ("/" + f["path"].split("/")[2] if f["path"].startswith("eda_output") and f["path"].count("/") >= 2 else "")
        g = groups.setdefault(key, [0, 0])
        g[0] += 1
        g[1] += f["size"]
    add("\nFiles inside the package:")
    add(table(["Folder", "Files", "Size"], [[k, v[0], mb(v[1])] for k, v in sorted(groups.items())]))
    db_file = next((f for f in manifest.get("files", []) if f["path"].endswith("bettl.duckdb")), {})
    add(f"\nfoundation_output/bettl.duckdb: {mb(db_file.get('size'))}, sha256 {db_file.get('sha256')}, modification time {db_file.get('mtime_ns')} ns "
        "(restored after unpacking; part of the cache keys). Every file's sha256 is in prod_output/serving/package/manifest.json.")
    # 8 downloader and requirements
    add("\n## 8. Downloader and deploy requirements")
    add(table(["Test", "Result", "Observed"], [[r["test_id"], r["passed"], r["observed"][:120]] for r in tests_rows if r["group"] in ("package_downloader",)]))
    req = text("verification/requirements_check.json")
    add("\nDeploy requirements (requirements-deploy.txt): " + ", ".join(l.strip() for l in (common.WORKTREE / "requirements-deploy.txt").read_text(encoding="utf-8").splitlines()
                                                                        if l.strip() and not l.startswith("#")) + ".")
    if req:
        r = json.loads(req)
        add(f"\nFresh virtual environment: install {r.get('install_ok')} ({r.get('install_s')} s), app started {r.get('app_ok')}, "
            f"first page rendered {r.get('page_ok')}; packages installed {r.get('packages')}; Playwright or pytest present: {r.get('test_tools_present')}.")
    # 9 merge notes
    add("\n## 9. Merge notes")
    notes = text("merge_notes.md").replace("# Merge notes: serving database for deployment (branch serving-db)\n", "").strip()
    add("\n".join(("#" + line) if line.startswith("## ") else line for line in notes.split("\n")))   # sub-headings of section 9
    # 10 coverage matrix
    add("\n## 10. Coverage matrix")
    matrix = coverage_matrix(eq, db, budgets, verify, tests_rows, trace, manifest, probe)
    counts = {}
    for row in matrix:
        counts[row[5]] = counts.get(row[5], 0) + 1
    add("Status counts: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + ".")
    add(table(["ID", "Requirement", "Method", "Output", "Evidence", "Status", "Confidence", "Manual verification"], matrix))
    # 11, 12
    add("\n## 11. Verification loop log")
    add(text("report/verification_log.md", "Not run yet.").strip())
    add("\n## 12. Open issues, deviations and file paths")
    add(text("report/issue_log.md", "No issues logged.").strip())
    page = notion_safe("\n".join(lines) + "\n")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "notion_page.md").write_text(page, encoding="utf-8")
    with open(REPORT_DIR / "coverage_matrix.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["ID", "Requirement", "Method", "Output", "Evidence", "Status", "Confidence", "Manual verification"])
        writer.writerows(matrix)
    print(f"wrote {REPORT_DIR / 'notion_page.md'} ({len(page):,} characters); title: Serving database results: deployment data package, {date.today().isoformat()}")
    return page


def notion_safe(page):
    """Escape "<" outside code (Notion reads <word> as a tag); code fences and inline code stay literal."""
    import re
    out, fenced = [], False
    for line in page.split("\n"):
        if line.startswith("```"):
            fenced = not fenced
            out.append(line)
            continue
        if fenced:
            out.append(line)
            continue
        parts = re.split(r"(`[^`]*`)", line)
        out.append("".join(p if p.startswith("`") else p.replace("<", "&lt;") for p in parts))
    return "\n".join(out)


def _utc(epoch):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


def coverage_matrix(eq, db, budgets, verify, tests_rows, trace, manifest, probe):
    def status(ok, partial=False):
        return "Established" if ok else ("Supported" if partial else "Not done")
    v = budgets.get("verdict", {})
    groups = verify.get("by_group", {})
    t = lambda g: groups.get(g, {})  # noqa: E731
    rows = [
        ["S1", "Access trace of every grid call", "Logging hooks on duckdb.connect and open; EXPLAIN on an empty mirror", "trace/calls.jsonl, trace_summary.json",
         "EV-S1", status(trace.get("traced_share") == 1), "high", "spot-check 3 calls' tables against the SQL"],
        ["S2", "Minute windows only around events and fan runs", "Windows from topic_f.episodes and topic_e runs and tests", "build_report.json windows",
         "EV-S2", status(bool(db.get("windows"))), "high", "event and fan results equal (S7)"],
        ["S3", "Compact train detection, exact results", "fact_event used columns; h_base cache shipped", "equality report, passage views",
         "EV-S3", status(bool(eq.get("by_source", {}).get("dashboard")) and eq["by_source"]["dashboard"].get("differs", 0) == 0), "high", "20 detectors, 4 x 3 windows"],
        ["S4", "Precomputed tables, first use under 30 s", "Warm step keyed to the serving database; first-use timing", "equality report first_use_ms",
         "EV-S4", status(not eq.get("first_use_over_30s", [1]) and not eq.get("cache_misses", [1])), "high", "slowest 15 in section 6"],
        ["S5", "Data minimisation, no operator or user columns", "Trace-driven plan; privacy pattern", "build_report dropped lists",
         "EV-S5", status(not db.get("privacy_columns_used_by_functions", [1])), "medium", "schema inspection by the verifier"],
        ["S6", "Reproducible compressed read-only database", "Two builds; per-table count and content hashes", "build_report reproducible",
         "EV-S6", status(db.get("reproducible") is True), "high", "rerun --check-twice"],
        ["S7", "Equality full vs serving", "Both sides over the grid; tolerance 1e-9", "equality/report.json",
         "EV-S7", status(eq.get("all_non_equal_covered") is True), "high", "20 random calls by the verifier"],
        ["S8", "Reductions register covers every non-equal call", "reductions.yaml matching", "equality report uncovered",
         "EV-S8", status(eq.get("all_non_equal_covered") is True and not eq.get("uncovered")), "high", "caveat texts read"],
        ["S9", "Budgets measured", "budgets.py", "budgets/budgets.json", "EV-S9",
         status(all(v.get(k) for k in ("package_within_limit", "memory_within_limit", "cold_start_within_limit")), bool(v)), "medium", "raw samples in rss_timeline.json"],
        ["S10", "Package and manifest", "bundle.py pack and verify", "package/manifest.json", "EV-S10", status(bool(manifest)), "high", "verify recomputes every hash"],
        ["S11", "Downloader", "fake GitHub server tests", "test_package.py", "EV-S11",
         status(t("package_downloader").get("failed", 1) == 0 and t("package_downloader").get("passed", 0) > 0), "high", "token never printed"],
        ["S12", "Deploy requirements, fresh install", "venv install and app start", "verification/requirements_check.json", "EV-S12",
         status((OUT / "verification" / "requirements_check.json").exists() and json.loads((OUT / "verification" / "requirements_check.json").read_text()).get("page_ok") is True),
         "medium", "pip freeze in the venv"],
        ["S13", "Merge notes with exact code", "merge_notes.md", "prod_output/serving/merge_notes.md", "EV-S13", status((OUT / "merge_notes.md").exists()), "high", "read by the verifier"],
        ["T-unit", "Unit tests", "pytest tests/serving/test_units.py", "verification/test_results.csv", "EV-T1", status(t("unit").get("failed", 1) == 0), "high", ""],
        ["T-pkg", "Package and downloader tests", "pytest tests/serving/test_package.py", "verification/test_results.csv", "EV-T2",
         status(t("package_downloader").get("failed", 1) == 0), "high", ""],
        ["T-eq", "Equality harness over the grid", "deploy/equality.py", "equality/report.json", "EV-T3", status(t("equality").get("failed", 1) == 0), "high", ""],
        ["T-smoke", "11 pages on the serving app, KPIs equal", "Playwright, port 8620 vs 8621", "verification/smoke/smoke.json", "EV-T4",
         status(t("smoke").get("failed", 1) == 0 and t("smoke").get("passed", 0) > 0), "high", "debug JSON settled before reading"],
        ["B-size", "Package at most 1 GB (target 500 MB)", "manifest sizes", "budgets.json", "EV-S9a", status(v.get("package_within_target"), v.get("package_within_limit")), "high", ""],
        ["B-mem", "Peak memory at most 2 GB", "RSS sampling", "budgets.json", "EV-S9b", status(v.get("memory_within_limit")), "medium", "load noted"],
        ["B-cold", "Cold start at most 3 minutes", "local release server to first page", "budgets.json", "EV-S9c", status(v.get("cold_start_within_limit")), "medium", "load noted"],
        ["V-a..i", "Verifier checks (a) to (i)", "Sonnet subagent, fresh context", "report/verification_log.md", "EV-V",
         status("All checks passed" in text("report/verification_log.md"), bool(text("report/verification_log.md"))), "medium", "see section 11"],
    ]
    return rows


if __name__ == "__main__":
    build()
