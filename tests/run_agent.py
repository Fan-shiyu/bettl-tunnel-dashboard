"""AG-HARNESS: round 10 chat agent runner.

Stages (AGENT_STAGES, comma separated; default "offline,ui"):
  offline  unit tests for the agent (no API calls)                          tests/agent/test_agent_unit.py
  ui       Playwright tests of the Ask page and dashboard icons with the FakeClient (app on port 8610)
  live     live backend evaluation: 50 questions x AGENT_REPEATS (default 5) with the real model, then the LLM judge
  e2e      live end-to-end Playwright runs (12 questions) against the app with the real model

Usage (from the repository root):  python tests/run_agent.py            (offline and fake-model UI)
                                   AGENT_STAGES=live,e2e python tests/run_agent.py   (after checkpoint 2)
Outputs: prod_output/<round>/verification/ (AGENT_ROUND, default round11) (test_results.csv, test_summary.json, streamlit logs), evaluation/, screenshots/.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from run_prod import read_junit, wait_health, write_csv  # noqa: E402

sys.path.insert(0, str(ROOT))
from bettl_agent.config import OUT as OUT_DIR  # noqa: E402
OUT = OUT_DIR / "verification"
PORT = int(os.environ.get("PROD_PORT", "8610"))
FAKE_PLANS = "tests/agent/fake_plans.json"


def pytest(path, xml, env):
    command = [sys.executable, "-m", "pytest", *path.split(), "-q", "-p", "no:cacheprovider", "--junitxml", str(xml), "-o", "junit_family=legacy"]
    return subprocess.run(command, cwd=ROOT, env=env).returncode


class App:
    """The production app on PORT, with the fake client (fake=True) or the real model."""

    def __init__(self, env, fake, log_name):
        self.env = dict(env)
        if fake:
            self.env["BETTL_AGENT_FAKE"] = FAKE_PLANS
        else:
            self.env.pop("BETTL_AGENT_FAKE", None)
        self.log_path = OUT / log_name

    def __enter__(self):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", PORT)) == 0:
                raise RuntimeError(f"Port {PORT} is already in use. Stop the existing process or set PROD_PORT.")
        self.log = self.log_path.open("w", encoding="utf-8")
        command = [sys.executable, "-m", "prod_app.serve", f"--server.port={PORT}", "--server.address=127.0.0.1", "--server.headless=true",
                   "--browser.gatherUsageStats=false"]
        self.app = subprocess.Popen(command, cwd=ROOT, env=self.env, stdout=self.log, stderr=subprocess.STDOUT)
        wait_health(self.env["PROD_BASE_URL"], self.app, 900)
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            self.log.flush()
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
            if "Warm-up visit finished" in text or "Warm-up visit skipped" in text:
                break
            time.sleep(0.5)
        return self

    def __exit__(self, *exc):
        self.app.terminate()
        try:
            self.app.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.app.kill()
        self.log.close()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    stages = [s.strip() for s in os.environ.get("AGENT_STAGES", "offline,ui").split(",") if s.strip()]
    env = dict(os.environ, PYTHONPATH=str(ROOT), PROD_BASE_URL=f"http://127.0.0.1:{PORT}")
    started = time.perf_counter()
    outcomes = {"stages": stages, "port": PORT}
    rows = []
    if "offline" in stages:
        xml = OUT / "offline_results.xml"
        xml.unlink(missing_ok=True)
        step = time.perf_counter()
        outcomes["offline_exit_code"] = pytest("tests/agent/test_agent_unit.py tests/agent/test_agent_r11.py tests/agent/test_tour.py", xml, env)
        outcomes["offline_duration_ms"] = round((time.perf_counter() - step) * 1000)
        rows += read_junit(xml, "offline")
    if "ui" in stages:
        xml = OUT / "ui_fake_results.xml"
        xml.unlink(missing_ok=True)
        step = time.perf_counter()
        try:
            with App(env, fake=True, log_name="streamlit_fake.log"):
                outcomes["ui_exit_code"] = pytest("tests/agent/test_ask_ui.py tests/agent/test_polish_ui.py tests/agent/test_tour_ui.py", xml, env)
        except Exception as error:  # noqa: BLE001
            outcomes["ui_exit_code"], outcomes["harness_error"] = 1, str(error)
        outcomes["ui_duration_ms"] = round((time.perf_counter() - step) * 1000)
        rows += read_junit(xml, "ui-fake")
    if "live" in stages:
        step = time.perf_counter()
        command = [sys.executable, "-m", "bettl_agent.evaluation.harness"]
        outcomes["live_exit_code"] = subprocess.run(command, cwd=ROOT, env=env).returncode
        command = [sys.executable, "-m", "bettl_agent.evaluation.judge"]
        outcomes["judge_exit_code"] = subprocess.run(command, cwd=ROOT, env=env).returncode
        outcomes["live_duration_ms"] = round((time.perf_counter() - step) * 1000)
    if "e2e" in stages or "tour" in stages:
        xml, tour_xml = OUT / "e2e_results.xml", OUT / "tour_live_results.xml"
        step = time.perf_counter()
        try:
            with App(env, fake=False, log_name="streamlit_live.log"):
                # Separate pytest runs: each test folder has its own session-wide Playwright browser fixture.
                if "e2e" in stages:
                    xml.unlink(missing_ok=True)
                    outcomes["e2e_exit_code"] = pytest("bettl_agent/evaluation/test_e2e.py", xml, env)
                tour_xml.unlink(missing_ok=True)
                outcomes["tour_exit_code"] = pytest("tests/agent/test_tour_ui.py", tour_xml, env)
        except Exception as error:  # noqa: BLE001
            outcomes["e2e_exit_code"], outcomes["harness_error"] = 1, str(error)
        outcomes["e2e_duration_ms"] = round((time.perf_counter() - step) * 1000)
        if "e2e" in stages:
            rows += read_junit(xml, "e2e-live")
        rows += read_junit(tour_xml, "tour-live")
    name = "_".join(stages)
    write_csv(OUT / f"test_results_{name}.csv", rows, ["test_id", "passed", "observed", "expected", "screenshot_paths", "duration_ms", "kind"])
    outcomes.update(tests=len(rows), passed=sum(1 for r in rows if r["passed"]), failed=[r["test_id"] for r in rows if not r["passed"]],
                    total_duration_ms=round((time.perf_counter() - started) * 1000))
    (OUT / f"test_summary_{name}.json").write_text(json.dumps(outcomes, indent=2), encoding="utf-8")
    print(json.dumps(outcomes, indent=2))
    codes = [v for k, v in outcomes.items() if k.endswith("_exit_code")]
    return int(bool(outcomes["failed"]) or any(codes))


if __name__ == "__main__":
    raise SystemExit(main())
