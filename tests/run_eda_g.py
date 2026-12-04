"""EV-EDA-HARNESS-G: Topic G (data health) runner. Unit tests, then the app on port 8602 and the browser tests.

Usage (from the repository root):  python tests/run_eda_g.py
Outputs go to eda_output/round6/: verification/test_results.csv, verification/screenshot_manifest.csv,
verification/test_summary.json, screenshots/<test id>/, registry_g.json. This runner is separate from tests/run_eda.py
(owned by the parallel Topic F session); merge_notes.md lists the change that would fold Topic G into it.
"""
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
ROUND = os.environ.setdefault("EDA_ROUND", "round6")
OUT_DIR = ROOT / "eda_output" / ROUND
OUT = OUT_DIR / "verification"
SHOTS = OUT_DIR / "screenshots"
PORT = int(os.environ.get("EDA_PORT_G", "8602"))
UNIT_TESTS = "tests/unit/test_EV_EDA_TOPIC_G.py"
UI_TESTS = "tests/ui/test_EV_EDA_UI_G.py"
G_FUNCTIONS = ["signal_health_kpis", "signal_status_by_system", "signal_quality_daily", "problem_type_matrix", "logbook_consistency",
               "monitoring_coverage", "signal_detail", "component_message_sequence", "signal_watchlist", "signal_health_catalogue",
               "issue_register", "configuration_findings", "delivery_notes", "unit_plausibility", "backup_agreement"]
REQUIRED = {"unit": [f"R-G{n:02}" for n in range(1, 12)] + ["G-K", "SUM-C1", "SUM-C3", "G-C2-DIP", "REGISTRY-G"]
                    + [f"JSON-{f}" for f in G_FUNCTIONS] + [f"PERF-{f}" for f in G_FUNCTIONS],
            "ui": [f"G-UI-{n}" for n in range(1, 8)] + ["G-SP-1", "G-SMOKE"]}
UI_IDS = REQUIRED["ui"]
WARM = """
import os, sys
os.environ.setdefault('EDA_ROUND', 'round6')
sys.path.insert(0, '.')
import bettl_analytics
from bettl_analytics.queries import topic_g as g
from bettl_analytics.warmup import warm
print(warm(extra_calls=g.WARM_CALLS))
"""


def read_junit(path, kind):
    rows = []
    if not path.exists():
        return rows
    for case in ET.parse(path).iter("testcase"):
        props = {p.attrib["name"]: p.attrib.get("value", "") for p in case.findall("properties/property")}
        problem = case.find("failure") if case.find("failure") is not None else case.find("error")
        skipped = case.find("skipped")
        rows.append({"test_id": props.get("test_id", case.attrib.get("name", "unknown")), "passed": problem is None and skipped is None,
                     "observed": props.get("observed", problem.attrib.get("message", "")[:2000] if problem is not None else "Passed"),
                     "expected": props.get("expected", "All assertions pass"), "screenshot_paths": props.get("screenshot_paths", "[]"),
                     "duration_ms": round(float(case.attrib.get("time", "0")) * 1000, 3), "kind": kind})
    return rows


def write_csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def wait_health(url, app, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if app.poll() is not None:
            raise RuntimeError("Streamlit exited during startup; see verification/streamlit_g.log.")
        try:
            with urllib.request.urlopen(url + "/_stcore/health", timeout=1) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"Streamlit did not become healthy within {seconds} seconds.")


def manifest():
    """Every screenshot a G UI test recorded, whether it exists, and its kind; all are required by the screenshot policy."""
    rows = []
    for test_id in UI_IDS:
        state_file = SHOTS / test_id / "EV-EDA-UI-state.json"
        paths = json.loads(state_file.read_text(encoding="utf-8"))["screenshot_paths"] if state_file.exists() else []
        if not paths:
            rows.append({"test_id": test_id, "path": "", "kind": "missing", "exists": False, "required": True})
        for path in paths:
            name = Path(path).name
            kind = "chart" if "-chart-" in name or "g-c" in name else "KPI area" if name.endswith("-kpis.png") else "alert" if "flag" in name else "full page"
            rows.append({"test_id": test_id, "path": path, "kind": kind, "exists": (ROOT / path).exists(), "required": True})
    return rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONPATH=str(ROOT), EDA_ROUND=ROUND, EDA_BASE_URL=f"http://127.0.0.1:{PORT}")
    started = time.perf_counter()
    outcomes = {"port": PORT}
    (OUT / "function_timings_g.csv").unlink(missing_ok=True)
    for test_id in UI_IDS:
        for artifact in (SHOTS / test_id).glob("*") if (SHOTS / test_id).exists() else []:
            artifact.unlink()
    for kind in ("unit", "ui"):
        (OUT / f"{kind}_results_g.xml").unlink(missing_ok=True)
    warm_start = time.perf_counter()
    outcomes["warm_exit_code"] = subprocess.run([sys.executable, "-c", WARM], cwd=ROOT, env=env, capture_output=True, text=True).returncode
    outcomes["warm_duration_ms"] = (time.perf_counter() - warm_start) * 1000
    unit_start = time.perf_counter()
    command = [sys.executable, "-m", "pytest", UNIT_TESTS, "-q", "--junitxml", str(OUT / "unit_results_g.xml"), "-o", "junit_family=legacy"]
    outcomes["unit_exit_code"] = subprocess.run(command, cwd=ROOT, env=env).returncode
    outcomes["unit_duration_ms"] = (time.perf_counter() - unit_start) * 1000
    app = log_handle = None
    try:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", PORT)) == 0:
                raise RuntimeError(f"Port {PORT} is already in use. Stop the existing process or set EDA_PORT_G.")
        log_handle = (OUT / "streamlit_g.log").open("w", encoding="utf-8")
        command = [sys.executable, "-m", "eda_app.serve", f"--server.port={PORT}", "--server.address=127.0.0.1", "--server.headless=true",
                   "--browser.gatherUsageStats=false"]
        app = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log_handle, stderr=subprocess.STDOUT)
        wait_health(env["EDA_BASE_URL"], app, 900)
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            log_handle.flush()
            text = (OUT / "streamlit_g.log").read_text(encoding="utf-8", errors="replace")
            if "Warm-up visit finished" in text or "Warm-up visit skipped" in text:
                outcomes["warm_visit"] = "finished" if "Warm-up visit finished" in text else "skipped"
                break
            time.sleep(0.5)
        else:
            outcomes["warm_visit"] = "timeout"
        ui_start = time.perf_counter()
        command = [sys.executable, "-m", "pytest", UI_TESTS, "-q", "--junitxml", str(OUT / "ui_results_g.xml"), "-o", "junit_family=legacy"]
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
        if log_handle is not None:
            log_handle.close()
    rows = read_junit(OUT / "unit_results_g.xml", "unit") + read_junit(OUT / "ui_results_g.xml", "ui")
    seen = {r["test_id"] for r in rows}
    for kind, required in REQUIRED.items():
        for test_id in required:
            if test_id not in seen:
                rows.append(dict(test_id=test_id, passed=False, observed="Test did not complete; inspect the pytest XML and the harness error",
                                 expected="Test completes and all assertions pass", screenshot_paths="[]", duration_ms=0, kind=kind))
    if "harness_error" in outcomes:
        rows.append(dict(test_id="EV-EDA-HARNESS-G", passed=False, observed=outcomes["harness_error"], expected="Local app and browser tests run",
                         screenshot_paths="[]", duration_ms=0, kind="ui"))
    write_csv(OUT / "test_results.csv", rows, ["test_id", "passed", "observed", "expected", "screenshot_paths", "duration_ms", "kind"])
    shots = manifest()
    write_csv(OUT / "screenshot_manifest.csv", shots, ["test_id", "path", "kind", "exists", "required"])
    outcomes.update(tests=len(rows), passed=sum(1 for r in rows if r["passed"]), failed=[r["test_id"] for r in rows if not r["passed"]],
                    screenshots={"listed": len(shots), "existing": sum(1 for s in shots if s["exists"]),
                                 "required_missing": sum(1 for s in shots if s["required"] and not s["exists"])},
                    total_duration_ms=(time.perf_counter() - started) * 1000)
    (OUT / "test_summary.json").write_text(json.dumps(outcomes, indent=2), encoding="utf-8")
    print(json.dumps(outcomes, indent=2))
    return int(bool(outcomes["failed"]) or outcomes["unit_exit_code"] != 0 or outcomes.get("ui_exit_code", 1) != 0)


if __name__ == "__main__":
    raise SystemExit(main())
