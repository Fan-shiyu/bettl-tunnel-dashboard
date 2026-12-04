"""Test harness for the serving database (prompt section 5).

Usage:
    python tests/run_serving.py              # unit tests, equality (compare on the latest runs), budgets, smoke test
    python tests/run_serving.py --rerun      # also rerun both equality sides (about 15 minutes) before comparing
    python tests/run_serving.py --skip-budgets --skip-smoke

Writes prod_output/serving/verification/test_results.csv and summary.json (one row per test or check, with the observed
and expected value), in the style of tests/run_eda.py.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deploy import common  # noqa: E402

VERIFY = common.OUT / "verification"


def pytest_rows(target, name, extra=None):
    xml = VERIFY / f"{name}.xml"
    started = time.time()
    command = [sys.executable, "-m", "pytest", target, "-q", "-p", "no:cacheprovider", f"--junitxml={xml}", *(extra or [])]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    rows = []
    if xml.exists():
        for case in ET.parse(xml).getroot().iter("testcase"):
            failure = case.find("failure") if case.find("failure") is not None else case.find("error")
            skipped = case.find("skipped") is not None
            rows.append({"test_id": f"{case.get('classname').split('.')[-1]}::{case.get('name')}", "group": name,
                         "passed": "skipped" if skipped else failure is None,
                         "observed": (failure.get("message") or "")[:300] if failure is not None else ("skipped" if skipped else "ok"),
                         "expected": "pass", "duration_ms": round(float(case.get("time", 0)) * 1000)})
    if not rows:
        rows.append({"test_id": name, "group": name, "passed": False, "observed": (result.stdout + result.stderr)[-300:], "expected": "pass",
                     "duration_ms": round((time.time() - started) * 1000)})
    return rows


def step(command, name):
    started = time.time()
    result = subprocess.run([sys.executable, *command], cwd=ROOT, capture_output=True, text=True)
    (VERIFY / f"{name}.log").write_text(result.stdout + "\n" + result.stderr, encoding="utf-8")
    return result.returncode, round((time.time() - started) * 1000)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--rerun", action="store_true")
    parser.add_argument("--skip-budgets", action="store_true")
    parser.add_argument("--skip-smoke", action="store_true")
    args = parser.parse_args(argv)
    VERIFY.mkdir(parents=True, exist_ok=True)
    rows = pytest_rows("tests/serving/test_units.py", "unit") + pytest_rows("tests/serving/test_package.py", "package_downloader")
    # equality harness
    if args.rerun:
        code, ms = step(["deploy/equality.py", "all"], "equality")
    else:
        code, ms = step(["deploy/equality.py", "compare"], "equality")
    report = common.read_json(common.OUT / "equality" / "report.json")
    rows.append({"test_id": "EV-S7-equality", "group": "equality", "passed": report["all_non_equal_covered"] and not report["missing"],
                 "observed": json.dumps({"compared": report["compared"], "status": report["status"], "uncovered": len(report["uncovered"])}),
                 "expected": "every grid call equal or covered by a reduction", "duration_ms": ms})
    rows.append({"test_id": "EV-S8-reductions-coverage", "group": "equality", "passed": not report["uncovered"],
                 "observed": json.dumps(report["covered_by_reduction"]), "expected": "0 uncovered", "duration_ms": 0})
    rows.append({"test_id": "EV-S4-first-use", "group": "equality", "passed": not report["first_use_over_30s"],
                 "observed": f"slowest first use {report['first_use_ms'][0]['function']} {report['first_use_ms'][0]['ms']:.0f} ms" if report["first_use_ms"] else "none",
                 "expected": "no function above 30 s on first use", "duration_ms": 0})
    # budgets
    if not args.skip_budgets:
        budget_file = common.OUT / "budgets" / "budgets.json"
        if budget_file.exists():
            budget_file.unlink()
        code, ms = step(["deploy/budgets.py"], "budgets")
        if not budget_file.exists():
            rows.append({"test_id": "EV-S9-budgets", "group": "budgets", "passed": False, "observed": "budgets.py failed; see budgets.log",
                         "expected": "budgets measured", "duration_ms": ms})
            budget_file = None
    if not args.skip_budgets and budget_file:
        budgets = common.read_json(budget_file)
        verdict = budgets["verdict"]
        for key, label, observed in (("package_within_limit", "EV-S9-package", budgets["package"]["archive_bytes"]),
                                     ("memory_within_limit", "EV-S9-memory", budgets["memory"]["peak_rss_bytes"]),
                                     ("cold_start_within_limit", "EV-S9-cold-start", budgets["cold_start"]["total_s"])):
            rows.append({"test_id": label, "group": "budgets", "passed": verdict[key], "observed": observed,
                         "expected": {"EV-S9-package": "<= 1 GB", "EV-S9-memory": "<= 2 GB", "EV-S9-cold-start": "<= 180 s"}[label],
                         "duration_ms": ms if label == "EV-S9-package" else 0})
        rows.append({"test_id": "EV-S9-agent-turns", "group": "budgets", "passed": verdict.get("agent_turns_ok", False),
                     "observed": json.dumps([t.get("error") for t in budgets.get("agent_turns", [])])[:300],
                     "expected": "10 agent turns, each running its tools (no limit message)", "duration_ms": 0})
    if not args.skip_smoke:
        rows += pytest_rows("tests/serving/test_smoke.py", "smoke")
    with open(VERIFY / "test_results.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["test_id", "group", "passed", "observed", "expected", "duration_ms"])
        writer.writeheader()
        writer.writerows(rows)
    summary = {"tests": len(rows), "passed": sum(1 for r in rows if r["passed"] is True), "failed": sum(1 for r in rows if r["passed"] is False),
               "skipped": sum(1 for r in rows if r["passed"] == "skipped"),
               "by_group": {g: {"passed": sum(1 for r in rows if r["group"] == g and r["passed"] is True),
                                "failed": sum(1 for r in rows if r["group"] == g and r["passed"] is False)} for g in sorted({r["group"] for r in rows})}}
    common.write_json(VERIFY / "summary.json", summary)
    print(json.dumps(summary, indent=1))
    for r in rows:
        if r["passed"] is False:
            print("FAILED", r["test_id"], str(r["observed"])[:200])
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
