"""EV-S12: requirements-deploy.txt installs in a fresh virtual environment and the app starts on the serving package.

Usage: python tests/serving/evidence/EV-S12_fresh_venv.py [--port 8622]
Creates prod_output/serving/venv_check, installs requirements-deploy.txt (network only for the package index), starts
prod_app/app.py with the venv's Python on stage/app (the installed package) and renders all 11 pages (browser from the
system Python, waiting for the debug JSON to settle). Writes prod_output/serving/verification/requirements_check.json.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from deploy import budgets, common  # noqa: E402

VENV = common.OUT / "venv_check"


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8622)
    parser.add_argument("--venv", help="venv folder; on Windows use a short path: some anthropic file names push the deep "
                                       "OneDrive path past the 260-character limit (not an issue on Linux)")
    args = parser.parse_args(argv)
    global VENV
    if args.venv:
        VENV = Path(args.venv)
    if not (common.STAGE_APP / ".serving_manifest.json").exists():
        raise SystemExit("install the package in stage/app first (deploy/equality.py run-serving)")
    result = {"venv": str(VENV)}
    common.rmtree(VENV)
    subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
    python = VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    started = time.time()
    install = subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(ROOT / "requirements-deploy.txt")],
                             capture_output=True, text=True)
    result["install_ok"] = install.returncode == 0
    result["install_s"] = round(time.time() - started, 1)
    result["install_tail"] = (install.stdout + install.stderr)[-800:]
    freeze = subprocess.run([str(python), "-m", "pip", "freeze"], capture_output=True, text=True).stdout.splitlines()
    result["packages"] = len(freeze)
    result["test_tools_present"] = sorted(p for p in freeze if p.lower().startswith(("pytest", "playwright")))
    result["duckdb"] = next((p for p in freeze if p.lower().startswith("duckdb==")), None)
    result["app_ok"] = result["page_ok"] = False
    if result["install_ok"]:
        env = budgets.app_env(common.STAGE_APP)
        command = [str(python), "-m", "streamlit", "run", "prod_app/app.py", "--server.port", str(args.port), "--server.headless", "true",
                   "--browser.gatherUsageStats", "false", "--server.address", "127.0.0.1"]
        budgets.BUDGET_DIR.mkdir(parents=True, exist_ok=True)
        log = open(common.OUT / "verification" / "venv_app.log", "w", encoding="utf-8")
        proc = subprocess.Popen(command, cwd=common.STAGE_APP, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            budgets.wait_health(args.port)
            result["app_ok"] = True
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                page = browser.new_page()
                pages = {}
                for path in budgets.PAGES:      # all 11 pages, so a module missing on any page is caught
                    state, errors = budgets.visit(page, f"http://127.0.0.1:{args.port}", path)
                    pages[path] = {"errors": errors, "kpis": len(state.get("kpis", []))}
                result["pages"] = pages
                result["page_ok"] = all(p["errors"] == 0 for p in pages.values()) and pages["Watch_now"]["kpis"] == 4
                browser.close()
        finally:
            budgets.stop_app(proc)
    common.write_json(common.OUT / "verification" / "requirements_check.json", result)
    print(json.dumps({k: v for k, v in result.items() if k != "install_tail"}, indent=1))
    return 0 if result["page_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
