"""S9 budgets: package size, cold start and peak app memory, measured against the free hosting limits.

Usage: python deploy/budgets.py [--port 8620] [--repeat 1]

Cold start (what a fresh Community Cloud container does, timed from the moment the code is present):
    download the package from a local server that imitates the GitHub release endpoints (tests/serving/fake_github.py),
    verify and unpack (fetch_data.ensure_data), start Streamlit on prod_app/app.py (as Community Cloud does),
    open the database and render the first page (Watch now, settled per the debug JSON).
Peak memory: resident set size of the Streamlit process tree, sampled every 0.2 s, while a browser visits all 11 pages and
then asks 10 questions on the Ask page; the agent is the scripted FakeClient (no API calls) and runs real tools
(search_catalog, run_analysis, explain_element, find_component).
Budgets: package at most 1 GB (target 500 MB), peak memory at most 2 GB, cold start at most 3 minutes.
The machine load is checked before measuring (OneDrive and other apps make timings noisy); a busy machine is reported.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy import common, fetch_data  # noqa: E402

BUDGET_DIR = common.OUT / "budgets"
PACKAGE_DIR = common.OUT / "package"
PLANS = common.WORKTREE / "tests" / "serving" / "fake_plans_budget.json"
PAGES = ["Watch_now", "Warnings", "Safety_margin", "Standby_assets", "Train_detection", "Event_replay", "Failures_and_priorities",
         "Data_health", "Component", "Ask", "Methods"]
LIMITS = {"package_bytes": 1_000_000_000, "package_target_bytes": 500_000_000, "peak_rss_bytes": 2_000_000_000, "cold_start_s": 180}


class RssSampler(threading.Thread):
    def __init__(self, pid, interval=0.2):
        super().__init__(daemon=True)
        self.pid, self.interval = pid, interval
        self.peak, self.samples, self.stop_flag, self.marks = 0, [], False, []

    def mark(self, label):
        self.marks.append({"t": time.time(), "label": label, "rss": self.current()})

    def current(self):
        import psutil
        try:
            proc = psutil.Process(self.pid)
            procs = [proc] + proc.children(recursive=True)
        except psutil.Error:
            return 0
        total = 0
        for p in procs:
            try:
                total += p.memory_info().rss
            except psutil.Error:
                pass
        return total

    def run(self):
        while not self.stop_flag:
            value = self.current()
            self.peak = max(self.peak, value)
            self.samples.append((time.time(), value))
            time.sleep(self.interval)


def machine_load(seconds=3):
    import psutil
    cpu = psutil.cpu_percent(interval=seconds)
    memory = psutil.virtual_memory()
    busy = [p.info["name"] for p in psutil.process_iter(["name", "cpu_percent"]) if (p.info.get("cpu_percent") or 0) > 20]
    return {"cpu_percent": cpu, "memory_used_percent": memory.percent, "memory_available_bytes": memory.available,
            "onedrive_running": any("onedrive" in (p.info["name"] or "").lower() for p in psutil.process_iter(["name"])),
            "busy_processes": busy[:10]}


def free_port(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def app_env(stage, extra=None):
    env = common.stage_env(stage, "serving", {"BETTL_AGENT_FAKE": str(PLANS), "AGENT_ROUND": "serving_budget"})
    env.update(extra or {})
    return env


def start_app(stage, port, env):
    command = [sys.executable, "-m", "streamlit", "run", "prod_app/app.py", "--server.port", str(port), "--server.headless", "true",
               "--browser.gatherUsageStats", "false", "--server.fileWatcherType", "none", "--server.address", "127.0.0.1"]
    log = open(BUDGET_DIR / f"app_{port}.log", "w", encoding="utf-8")
    return subprocess.Popen(command, cwd=stage, env=env, stdout=log, stderr=subprocess.STDOUT)


def wait_health(port, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            time.sleep(0.25)
    raise TimeoutError(f"app on {port} did not become healthy")


def stop_app(proc):
    import psutil
    try:
        parent = psutil.Process(proc.pid)
        for child in parent.children(recursive=True):
            child.kill()
        parent.kill()
    except psutil.Error:
        pass
    proc.wait(timeout=30)


def settle(page, page_name, timeout=300000):
    sys.path.insert(0, str(common.WORKTREE / "tests" / "ui"))
    from readiness import settle as readiness_settle
    return readiness_settle(page, 0, page_name=page_name, timeout=timeout)


def visit(page, base, path):
    page.goto(f"{base}/{path}?debug=1", wait_until="domcontentloaded")
    state = settle(page, path.lower())
    errors = page.locator('[data-testid="stException"]').count()
    return state, errors


def ask_turns(page, base, questions):
    sys.path.insert(0, str(common.WORKTREE / "tests" / "agent"))
    page.goto(f"{base}/Ask?debug=1", wait_until="domcontentloaded")
    settle(page, "ask")
    timings, starts = [], []
    for i, question in enumerate(questions, 1):
        # The agent allows at most 6 questions per minute per session (bettl_agent limits, AGENT_MAX_PER_MINUTE); the budget
        # run keeps that production setting and waits instead, so every turn runs its tools.
        if len(starts) >= 6:
            wait = starts[-6] + 61 - time.time()
            if wait > 0:
                time.sleep(wait)
        started = time.time()
        starts.append(started)
        box = page.locator('[data-testid="stChatInputTextArea"]')
        box.click()
        box.fill(question)
        box.press("Enter")
        page.wait_for_function("(n) => { const e = document.getElementById('debug-json'); if (!e) return false; "
                               "try { const s = JSON.parse(e.textContent); return s.ask && s.ask.count === n; } catch { return false; } }",
                               arg=i, timeout=300000)
        state = settle(page, "ask")
        turn = state["ask"]["turns"][-1]
        timings.append({"question": question, "seconds": round(time.time() - started, 2),
                        "tools": [s.get("tool") if isinstance(s, dict) else str(s) for s in turn.get("steps", turn.get("tools", []))] if isinstance(turn, dict) else None,
                        "error": turn.get("error") if isinstance(turn, dict) else None})
    return timings


def measure(port=8620):
    from playwright.sync_api import sync_playwright
    sys.path.insert(0, str(common.WORKTREE / "tests" / "serving"))
    from fake_github import FakeGitHub
    BUDGET_DIR.mkdir(parents=True, exist_ok=True)
    if not free_port(port):
        raise SystemExit(f"port {port} is in use")
    manifest = common.read_json(PACKAGE_DIR / "manifest.json")
    load_before = machine_load()
    stage = common.STAGE_APP
    # the code checkout exists before the app starts (Community Cloud clones the repository first); not timed
    common.rmtree(stage)
    common.export_code(stage)
    assets = {"manifest.json": PACKAGE_DIR / "manifest.json", **{p["name"]: PACKAGE_DIR / p["name"] for p in manifest["parts"]}}
    token = "budget-test-token"
    result = {"limits": LIMITS, "load_before": load_before, "package": {
        "archive_bytes": sum(p["size"] for p in manifest["parts"]), "unpacked_bytes": manifest["unpacked_bytes"],
        "files": manifest["file_count"], "split": manifest["split"], "version": manifest["version"]}}
    with FakeGitHub(assets, token=token) as gh:
        t0 = time.time()
        status = fetch_data.ensure_data("owner/repo", "v1", stage, token=token, api=gh.api, log=lambda *_: None)
        t_download = time.time()
        installed = sum((stage / f["path"]).stat().st_size for f in manifest["files"])
        env = app_env(stage)
        proc = start_app(stage, port, env)
        sampler = RssSampler(proc.pid)
        sampler.start()
        try:
            wait_health(port)
            t_health = time.time()
            base = f"http://127.0.0.1:{port}"
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                page = browser.new_context(viewport={"width": 1440, "height": 1000}).new_page()
                first_state, first_errors = visit(page, base, "Watch_now")
                t_first = time.time()
                sampler.mark("first page")
                pages = {}
                for path in PAGES:
                    if path == "Ask":
                        continue
                    started = time.time()
                    state, errors = visit(page, base, path)
                    pages[path] = {"seconds": round(time.time() - started, 2), "errors": errors,
                                   "kpis": {k["id"]: k["value"] for k in state.get("kpis", [])}}
                    sampler.mark(path)
                questions = list(common.read_json(PLANS))
                turns = ask_turns(page, base, questions)
                pages["Ask"] = {"turns": len(turns)}
                sampler.mark("10 agent turns")
                browser.close()
        finally:
            sampler.stop_flag = True
            sampler.join(timeout=5)
            stop_app(proc)
        result["cold_start"] = {"download_verify_unpack_s": round(t_download - t0, 2), "app_start_to_health_s": round(t_health - t_download, 2),
                                "first_page_s": round(t_first - t_health, 2), "total_s": round(t_first - t0, 2),
                                "install_status": status["status"], "first_page_errors": first_errors}
        result["package"]["installed_bytes"] = installed
        result["memory"] = {"peak_rss_bytes": sampler.peak, "samples": len(sampler.samples), "marks": sampler.marks,
                            "pages_visited": len(pages), "agent_turns": len(turns)}
        result["pages"] = pages
        result["agent_turns"] = turns
    result["load_after"] = machine_load()
    result["verdict"] = {
        "package_within_limit": result["package"]["archive_bytes"] <= LIMITS["package_bytes"],
        "package_within_target": result["package"]["archive_bytes"] <= LIMITS["package_target_bytes"],
        "memory_within_limit": result["memory"]["peak_rss_bytes"] <= LIMITS["peak_rss_bytes"],
        "cold_start_within_limit": result["cold_start"]["total_s"] <= LIMITS["cold_start_s"],
        "page_errors": sum(p.get("errors", 0) for p in pages.values()),
        "agent_turns_ok": len(turns) == 10 and all(not t.get("error") for t in turns),
    }
    common.write_json(BUDGET_DIR / "budgets.json", result)
    timeline = [{"t": round(t - sampler.samples[0][0], 1), "rss": v} for t, v in sampler.samples[:: max(1, len(sampler.samples) // 400)]]
    common.write_json(BUDGET_DIR / "rss_timeline.json", timeline)
    return result


def open_and_warm(stage=common.STAGE_APP):
    """Open the serving database and run the default warm-up calls in a fresh process (reported next to the cold start)."""
    env = common.stage_env(stage, "serving")
    code = ("import time, json, sys, os; sys.path.insert(0, os.getcwd()); t=time.perf_counter(); "
            "from bettl_analytics.warmup import warm; t1=time.perf_counter(); timings=warm(); "
            "print(json.dumps({'import_s': t1-t, 'warm_s': time.perf_counter()-t1, 'calls': len(timings)}))")
    out = subprocess.run([sys.executable, "-c", code], cwd=stage, env=env, capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8620)
    args = parser.parse_args(argv)
    result = measure(args.port)
    result["open_and_warm"] = open_and_warm()
    common.write_json(BUDGET_DIR / "budgets.json", result)
    print(json.dumps({"package": result["package"], "cold_start": result["cold_start"],
                      "peak_rss_mb": round(result["memory"]["peak_rss_bytes"] / 1e6, 1), "verdict": result["verdict"],
                      "open_and_warm": result["open_and_warm"], "load_before": result["load_before"]}, indent=1))
    ok = all(v for k, v in result["verdict"].items() if k.endswith("limit")) and not result["verdict"]["page_errors"]
    return 0 if ok and result["verdict"]["agent_turns_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
