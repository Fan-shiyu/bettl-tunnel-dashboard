"""PR-HARNESS: production dashboard runner (round 9). Builds the agent catalogue, runs the unit tests, starts the production app on
port 8610 and runs the browser tests, then writes the results, the layout budgets and the screenshot manifest.

Usage (from the repository root):  python tests/run_prod.py
Outputs go to prod_output/round9/: verification/test_results.csv, verification/test_summary.json, verification/layout_budgets.csv,
verification/screenshot_manifest.csv, screenshots/<test id>/, agent_catalog.json, catalog_coverage.csv. Set PROD_UI=0 to skip the
browser tests. The EDA regression is a separate run: EDA_ROUND=prod_eda_reg python tests/run_eda.py.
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
ROUND = os.environ.setdefault("EDA_ROUND", "round9")
# PROD_OUT redirects the verification and screenshots (for example round10/prod_regression); the catalogue stays in round9.
OUT_DIR = ROOT / "prod_output" / os.environ.get("PROD_OUT", "round9")
OUT = OUT_DIR / "verification"
SHOTS = OUT_DIR / "screenshots"
PORT = int(os.environ.get("PROD_PORT", "8610"))
UNIT_TESTS = "tests/prod/test_prod_unit.py"
UI_TESTS = "tests/prod/test_prod_ui.py"
PAGES = ["Watch_now", "Warnings", "Safety_margin", "Standby_assets", "Train_detection", "Event_replay", "Failures_and_priorities",
         "Data_health", "Component", "Ask", "Methods"]
REQUIRED_UI = ([f"PR-UI-1-{p}" for p in PAGES] + [f"PR-LB-{p}" for p in PAGES] + [f"PR-UI-{n}" for n in range(2, 13)] + ["PR-SP-1"])


def read_junit(path, kind):
    rows = []
    if not path.exists():
        return rows
    for case in ET.parse(path).iter("testcase"):
        props = {p.attrib["name"]: p.attrib.get("value", "") for p in case.findall("properties/property")}
        problem = case.find("failure") if case.find("failure") is not None else case.find("error")
        skipped = case.find("skipped")
        rows.append({"test_id": props.get("test_id", case.attrib.get("name", "unknown")), "passed": problem is None and skipped is None,
                     "observed": props.get("observed", "") if problem is None else (problem.attrib.get("message", "")[:1500] + " | " + props.get("observed", "")[:1500]),
                     "expected": props.get("expected", "All assertions pass"), "screenshot_paths": props.get("screenshot_paths", "[]"),
                     "duration_ms": round(float(case.attrib.get("time", "0")) * 1000, 1), "kind": kind})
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
            raise RuntimeError("Streamlit exited during startup; see verification/streamlit_prod.log.")
        try:
            with urllib.request.urlopen(url + "/_stcore/health", timeout=1) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"Streamlit did not become healthy within {seconds} seconds.")


def layout_rows():
    rows = []
    for page in PAGES:
        state = SHOTS / f"PR-LB-{page}" / "PR-UI-state.json"
        observed = json.loads(state.read_text(encoding="utf-8"))["observed"] if state.exists() else {}
        rows.append({"page": page, "kpis": observed.get("kpis"), "tables": ",".join(observed.get("table_ids", [])), "expanders": observed.get("expanders"),
                     "controls": observed.get("controls"), "text_blocks": observed.get("text_blocks"), "height_px": observed.get("height"),
                     "height_limit_px": 3500 if page in ("Component", "Train_detection") else 3000})
    return rows


def manifest():
    rows = []
    for test_id in REQUIRED_UI:
        state = SHOTS / test_id / "PR-UI-state.json"
        paths = json.loads(state.read_text(encoding="utf-8"))["screenshot_paths"] if state.exists() else []
        needs = test_id.startswith("PR-UI-1-")
        if needs and not paths:
            rows.append({"test_id": test_id, "path": "", "kind": "missing", "exists": False, "required": True})
        for path in paths:
            name = Path(path).name
            kind = "chart" if "-P" in name and name.split("-P")[-1][:1].isdigit() else "full page"
            rows.append({"test_id": test_id, "path": path, "kind": kind, "exists": (ROOT / path).exists(), "required": needs})
    return rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONPATH=str(ROOT), EDA_ROUND=ROUND, PROD_BASE_URL=f"http://127.0.0.1:{PORT}")
    started = time.perf_counter()
    outcomes = {"port": PORT}
    for kind in ("unit", "ui"):
        (OUT / f"{kind}_results_prod.xml").unlink(missing_ok=True)
    step = time.perf_counter()
    outcomes["catalog_exit_code"] = subprocess.run([sys.executable, "-m", "prod_app.build_catalog"], cwd=ROOT, env=env,
                                                   capture_output=True, text=True, encoding="utf-8", errors="replace").returncode
    outcomes["catalog_duration_ms"] = (time.perf_counter() - step) * 1000
    step = time.perf_counter()
    command = [sys.executable, "-m", "pytest", UNIT_TESTS, "-q", "-p", "no:cacheprovider", "--junitxml", str(OUT / "unit_results_prod.xml"), "-o", "junit_family=legacy"]
    outcomes["unit_exit_code"] = subprocess.run(command, cwd=ROOT, env=env).returncode
    outcomes["unit_duration_ms"] = (time.perf_counter() - step) * 1000
    app = log_handle = None
    if os.environ.get("PROD_UI", "1") != "0":
        try:
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", PORT)) == 0:
                    raise RuntimeError(f"Port {PORT} is already in use. Stop the existing process or set PROD_PORT.")
            log_handle = (OUT / "streamlit_prod.log").open("w", encoding="utf-8")
            command = [sys.executable, "-m", "prod_app.serve", f"--server.port={PORT}", "--server.address=127.0.0.1", "--server.headless=true",
                       "--browser.gatherUsageStats=false"]
            app = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log_handle, stderr=subprocess.STDOUT)
            wait_health(env["PROD_BASE_URL"], app, 900)
            deadline = time.monotonic() + 900
            while time.monotonic() < deadline:
                log_handle.flush()
                text = (OUT / "streamlit_prod.log").read_text(encoding="utf-8", errors="replace")
                if "Warm-up visit finished" in text or "Warm-up visit skipped" in text:
                    outcomes["warm_visit"] = "finished" if "finished" in text else "skipped"
                    break
                time.sleep(0.5)
            else:
                outcomes["warm_visit"] = "timeout"
            step = time.perf_counter()
            command = [sys.executable, "-m", "pytest", UI_TESTS, "-q", "-p", "no:cacheprovider", "--junitxml", str(OUT / "ui_results_prod.xml"), "-o", "junit_family=legacy"]
            outcomes["ui_exit_code"] = subprocess.run(command, cwd=ROOT, env=env).returncode
            outcomes["ui_duration_ms"] = (time.perf_counter() - step) * 1000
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
    rows = read_junit(OUT / "unit_results_prod.xml", "unit") + read_junit(OUT / "ui_results_prod.xml", "ui")
    seen = {r["test_id"] for r in rows}
    if os.environ.get("PROD_UI", "1") != "0":
        for test_id in REQUIRED_UI:
            if test_id not in seen:
                rows.append(dict(test_id=test_id, passed=False, observed="Test did not complete; see the pytest XML and the harness error",
                                 expected="Test completes and all assertions pass", screenshot_paths="[]", duration_ms=0, kind="ui"))
    if "harness_error" in outcomes:
        rows.append(dict(test_id="PR-HARNESS", passed=False, observed=outcomes["harness_error"], expected="Local app and browser tests run",
                         screenshot_paths="[]", duration_ms=0, kind="ui"))
    write_csv(OUT / "test_results.csv", rows, ["test_id", "passed", "observed", "expected", "screenshot_paths", "duration_ms", "kind"])
    budgets = layout_rows()
    write_csv(OUT / "layout_budgets.csv", budgets, list(budgets[0]))
    shots = manifest()
    write_csv(OUT / "screenshot_manifest.csv", shots, ["test_id", "path", "kind", "exists", "required"])
    outcomes.update(tests=len(rows), passed=sum(1 for r in rows if r["passed"]), failed=[r["test_id"] for r in rows if not r["passed"]],
                    screenshots={"listed": len(shots), "existing": sum(1 for s in shots if s["exists"]),
                                 "required_missing": sum(1 for s in shots if s["required"] and not s["exists"])},
                    total_duration_ms=(time.perf_counter() - started) * 1000)
    (OUT / "test_summary.json").write_text(json.dumps(outcomes, indent=2), encoding="utf-8")
    print(json.dumps(outcomes, indent=2))
    return int(bool(outcomes["failed"]) or outcomes["unit_exit_code"] != 0 or outcomes.get("ui_exit_code", 0) != 0)


if __name__ == "__main__":
    raise SystemExit(main())
