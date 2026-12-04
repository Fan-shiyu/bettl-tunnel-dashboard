"""EV-EDA-HARNESS: run reproducible local unit and browser verification."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bettl_analytics.paths import VERIFY_DIR as OUT  # noqa: E402


def read_junit(path, kind):
    rows = []
    if not path.exists():
        return rows
    for case in ET.parse(path).iter("testcase"):
        props = {p.attrib["name"]: p.attrib.get("value", "") for p in case.findall("properties/property")}
        failure = case.find("failure")
        error = case.find("error")
        skipped = case.find("skipped")
        problem = failure if failure is not None else error
        rows.append({"test_id": props.get("test_id", case.attrib.get("name", "unknown")),
                     "passed": problem is None and skipped is None,
                     "observed": props.get("observed", (problem.attrib.get("message", "") if problem is not None else "Passed")),
                     "expected": props.get("expected", "All assertions pass"),
                     "screenshot_paths": props.get("screenshot_paths", "[]"),
                     "duration_ms": round(float(case.attrib.get("time", "0")) * 1000, 3), "kind": kind})
    return rows


def write_csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    # The harness uses its own port so a dashboard left running on 8599 is not disturbed.
    port = int(os.environ.get("EDA_PORT", "8597"))
    env = dict(os.environ, PYTHONPATH=str(ROOT), EDA_BASE_URL=f"http://127.0.0.1:{port}")
    started = time.perf_counter()
    outcomes = {}
    (OUT / "function_timings.csv").unlink(missing_ok=True)
    screenshot_root = (OUT.parent / "screenshots").resolve()
    for pattern in ("UI-*/*.png", "UI-*/EV-EDA-UI-state.json", "B-UI-*/*.png", "B-UI-*/EV-EDA-UI-state.json",
                    "C-UI-*/*.png", "C-UI-*/EV-EDA-UI-state.json", "SP-UI-*/*.png", "SP-UI-*/EV-EDA-UI-state.json",
                    "D-UI-*/*.png", "D-UI-*/EV-EDA-UI-state.json", "CP-UI-*/*.png", "CP-UI-*/EV-EDA-UI-state.json",
                    "F-UI-*/*.png", "F-UI-*/EV-EDA-UI-state.json", "DP-UI-*/*.png", "DP-UI-*/EV-EDA-UI-state.json",
                    "G-UI-*/*.png", "G-UI-*/EV-EDA-UI-state.json", "G-SP-1/*", "G-SMOKE/*",
                    "H-UI-*/*.png", "H-UI-*/EV-EDA-UI-state.json", "H-SP-1/*", "H-SMOKE/*",
                    "E-UI-*/*.png", "E-UI-*/EV-EDA-UI-state.json", "E-SP-1/*", "E-SMOKE/*"):
        for artifact in screenshot_root.glob(pattern):
            if artifact.resolve().is_relative_to(screenshot_root):
                artifact.unlink()
    for kind in ("unit", "ui"):
        xml = OUT / f"{kind}_results.xml"
        xml.unlink(missing_ok=True)
    unit_command = [sys.executable, "-m", "pytest", "tests/unit", "-q", "--junitxml", str(OUT / "unit_results.xml"), "-o", "junit_family=legacy"]
    unit_start = time.perf_counter()
    outcomes["unit_exit_code"] = subprocess.run(unit_command, cwd=ROOT, env=env).returncode
    outcomes["unit_duration_ms"] = (time.perf_counter() - unit_start) * 1000
    app = None
    log_handle = None
    try:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                raise RuntimeError(f"Port {port} is already in use. Stop the existing process or set EDA_PORT.")
        log_handle = (OUT / "streamlit.log").open("w", encoding="utf-8")
        # AP-1: the launcher warms DuckDB, imports and the result cache before the server accepts sessions.
        command = [sys.executable, "-m", "eda_app.serve", f"--server.port={port}", "--server.address=127.0.0.1", "--server.headless=true", "--browser.gatherUsageStats=false"]
        app = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log_handle, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if app.poll() is not None:
                raise RuntimeError("Streamlit exited during startup; see verification/streamlit.log.")
            try:
                with urllib.request.urlopen(env["EDA_BASE_URL"] + "/_stcore/health", timeout=1) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("Streamlit did not become healthy within 120 seconds.")
        # The launcher's warm-up visit belongs to app start; wait for it (at most 3 minutes) before measuring.
        visit_deadline = time.monotonic() + 180
        while time.monotonic() < visit_deadline:
            log_handle.flush()
            text = (OUT / "streamlit.log").read_text(encoding="utf-8", errors="replace")
            if "Warm-up visit finished" in text or "Warm-up visit skipped" in text:
                outcomes["warm_visit"] = "finished" if "finished" in text.split("Warm-up visit")[-1][:12] else "skipped"
                break
            time.sleep(0.5)
        else:
            outcomes["warm_visit"] = "timeout"
        ui_start = time.perf_counter()
        command = [sys.executable, "-m", "pytest", "tests/ui", "-q", "--junitxml", str(OUT / "ui_results.xml"), "-o", "junit_family=legacy"]
        outcomes["ui_exit_code"] = subprocess.run(command, cwd=ROOT, env=env).returncode
        outcomes["ui_duration_ms"] = (time.perf_counter() - ui_start) * 1000
    except Exception as error:
        outcomes["ui_exit_code"] = 1
        outcomes["harness_error"] = str(error)
    finally:
        if app is not None:
            app.terminate()
            try:
                app.wait(timeout=10)
            except subprocess.TimeoutExpired:
                app.kill()
                app.wait(timeout=10)
        if log_handle is not None:
            log_handle.close()
    rows = read_junit(OUT / "unit_results.xml", "unit") + read_junit(OUT / "ui_results.xml", "ui")
    existing_ids = {row["test_id"] for row in rows}
    required_ids = (("unit", [f"R-A{n:02}" for n in range(1, 15)] + [f"R-B{n:02}" for n in (1, 2, 3, 4, 6, 7)]
                     + ["R-C01", "R-C02", "R-C03", "R-C04", "R-C09", "R-BP01", "R-BP02", "R-BP04"]
                     + ["AP-3", "AP-4", "AP-6", "B-S1", "B-S3-MWU"]
                     + [f"R-D{n:02}" for n in range(1, 7)] + [f"R-CP{n:02}" for n in range(1, 11)]
                     + ["D-SUMS", "D-C9-FAN14", "CP-10-SUPPRESSED", "D-S2-THEILSEN", "D-S2-MK", "D-S4-CHANGEPOINT", "D-S3-SCIPY"]
                     + [f"R-F{n:02}" for n in range(1, 11)] + ["R-DP01", "R-DP02", "F-SUMS", "F-KPIS-EPISODES"]
                     + [f"R-G{n:02}" for n in range(1, 12)] + ["G-K", "SUM-C1", "SUM-C3", "G-C2-DIP", "REGISTRY-G"]
                     + [f"R-H{n:02}" for n in range(1, 7)]
                     + ["H-K-defaults", "H-K-track-AB", "H-K-speed-fast", "H-K-include_unavailable-True", "SUM-H-C1", "SUM-H-C2", "SUM-H-T2",
                        "SUM-H-C3", "SUM-H-C9", "H-EMPTY", "REGISTRY-H"]
                     + [f"INDEP-{code}" for code in ("CSA110-CS004", "CSA110-CS001", "CSA210-CS002", "CSA220-CS019")]
                     + [f"R-E{n:02}" for n in range(1, 8)] + ["E-K", "SUM-DEFAULT", "SUM-FULL", "IND-STEADY", "IND-K2", "E-ATTEMPTS", "STYLE-E", "REGISTRY-E"]),
                    ("ui", ["AP-1"] + [f"UI-{n}" for n in range(1, 18)] + [f"B-UI-{n}" for n in range(1, 12)]
                     + ["B-UI-REG-1", "B-UI-DEF", "SP-UI-1"] + [f"C-UI-{n}" for n in range(1, 11)]
                     + [f"D-UI-{n}" for n in range(1, 8)] + [f"CP-UI-{n}" for n in range(1, 4)]
                     + [f"F-UI-{n}" for n in range(1, 8)] + ["DP-UI-1", "DP-UI-2"]
                     + [f"G-UI-{n}" for n in range(1, 8)] + ["G-SP-1", "G-SMOKE"]
                     + [f"H-UI-{n}" for n in range(1, 8)] + ["H-SP-1", "H-SMOKE"]
                     + [f"E-UI-{n}" for n in range(1, 8)] + ["E-SP-1", "E-SMOKE"]))
    for kind, required in required_ids:
        for test_id in required:
            if test_id not in existing_ids:
                rows.append(dict(test_id=test_id, passed=False, observed="Test did not complete; inspect pytest XML and harness error", expected="Test completes and all assertions pass", screenshot_paths="[]", duration_ms=0, kind=kind))
    if "harness_error" in outcomes:
        rows.append(dict(test_id="EV-EDA-HARNESS", passed=False, observed=outcomes["harness_error"], expected="Local app and browser tests run", screenshot_paths="[]", duration_ms=0, kind="ui"))
    write_csv(OUT / "test_results.csv", rows, ["test_id", "passed", "observed", "expected", "screenshot_paths", "duration_ms", "kind"])
    refs = [row for row in rows if row["test_id"].startswith(("R-A", "R-B", "R-C", "R-D", "R-F", "R-G", "R-H", "R-E"))]
    write_csv(OUT / "reference_results.csv", refs, ["test_id", "passed", "observed", "expected", "duration_ms"])
    for kind in ("unit", "ui"):
        subset = [row for row in rows if row["kind"] == kind]
        outcomes[kind] = {"total": len(subset), "passed": sum(row["passed"] for row in subset), "failed": sum(not row["passed"] for row in subset)}
    page_timings = []
    state_records = []
    for evidence_path in sorted((OUT.parent / "screenshots").glob("*UI-*/EV-EDA-UI-state.json")):
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        state_records.append(evidence)
        for index, state in enumerate(evidence["states"]):
            page_timings.append({"test_id": evidence["test_id"], "state_index": index, "page": state["page"], "tab": state["tab"], "page_ms": state.get("page_ms"), "initial_load_ms": evidence["observed"].get("initial_page_ms") if index == 0 else None})
    from tests.screenshot_manifest import build_manifest
    manifest = build_manifest(OUT.parent, ROOT)
    outcomes["screenshots"] = {"listed": len(manifest), "required": sum(r["required"] for r in manifest),
                               "required_missing": sum(1 for r in manifest if r["required"] and not r["exists"]),
                               "missing": sum(1 for r in manifest if not r["exists"])}
    write_csv(OUT / "page_timings.csv", page_timings, ["test_id", "state_index", "page", "tab", "page_ms", "initial_load_ms"])
    (OUT / "ui_state_records.json").write_text(json.dumps(state_records, indent=2), encoding="utf-8")
    outcomes["total_duration_ms"] = (time.perf_counter() - started) * 1000
    (OUT / "test_summary.json").write_text(json.dumps(outcomes, indent=2), encoding="utf-8")
    print(json.dumps(outcomes, indent=2))
    return int(any(not row["passed"] for row in rows) or outcomes["unit_exit_code"] != 0 or outcomes["ui_exit_code"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
