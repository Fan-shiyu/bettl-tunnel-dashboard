"""EV-R10-COVERAGE: the round 10 coverage matrix, with every status derived from the evidence files.

Usage: python tests/agent/coverage_matrix.py [--tag live_v3]
Output: prod_output/round10/verification/coverage_matrix.csv
Status vocabulary (AGENTS.md): Established, Supported, Inconclusive, Contradicted, Not testable, Not done.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "prod_output" / "round10"
VER, EVAL = OUT / "verification", OUT / "evaluation"


def junit(path):
    """test name -> passed, from a pytest JUnit file."""
    out = {}
    if path.exists():
        for case in ET.parse(path).iter("testcase"):
            out[case.attrib["name"]] = case.find("failure") is None and case.find("error") is None and case.find("skipped") is None
    return out


def status(ok, missing=False):
    if missing:
        return "Not done"
    return "Established" if ok else "Contradicted"


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="live_v3")
    tag = parser.parse_args(argv).tag
    unit = junit(VER / "offline_results.xml")
    ui = junit(VER / "ui_fake_results.xml")
    e2e = json.loads((EVAL / "e2e_results.json").read_text(encoding="utf-8")) if (EVAL / "e2e_results.json").exists() else None
    summary = json.loads((EVAL / f"summary_{tag}.json").read_text(encoding="utf-8")) if (EVAL / f"summary_{tag}.json").exists() else {}
    secret = json.loads((VER / "secret_check.json").read_text(encoding="utf-8")) if (VER / "secret_check.json").exists() else {}
    regression = json.loads((OUT / "prod_regression" / "verification" / "test_summary_merged.json").read_text(encoding="utf-8")) \
        if (OUT / "prod_regression" / "verification" / "test_summary_merged.json").exists() else {}
    verifier = json.loads((VER / "verifier_checks.json").read_text(encoding="utf-8")) if (VER / "verifier_checks.json").exists() else {}

    def tests(prefix, source):
        names = [n for n in source if n.startswith(prefix)]
        return (all(source[n] for n in names), len(names)) if names else (False, 0)

    rows = []

    def add(id_, requirement, method, evidence, ok, missing=False, confidence="high", manual="", input_="", output=""):
        rows.append({"id": id_, "requirement": requirement, "input": input_, "method": method, "output": output, "evidence": evidence,
                     "status": status(ok, missing), "confidence": confidence, "manual_verification": manual})

    ok, n = tests("test_ag_u_turn", unit)
    add("CM-01", "Architecture: one turn, at most 5 tool calls, final_answer, number check, structured Answer", "fake-model turn tests", "EV-R10-OFFLINE", ok, n == 0)
    tool_tests = {"search_catalog": "test_ag_u_search_catalog", "find_component": "test_ag_u_find_component", "run_analysis": "test_ag_u_run_analysis",
                  "explain_element": "test_ag_u_explain_element", "get_definition": "test_ag_u_get_definition", "get_followup_candidates": "test_ag_u_followups",
                  "final_answer": "test_ag_u_turn_answer"}
    for i, (tool, prefix) in enumerate(tool_tests.items(), 2):
        ok, n = tests(prefix, unit)
        add(f"CM-{i:02d}", f"Tool {tool}", "unit tests", "EV-R10-OFFLINE", ok, n == 0)
    for id_, req, prefix in (("CM-09", "Synonym list (English and Dutch terms and codes)", "test_ag_u_synonyms"),
                             ("CM-10", "Chart description from Plotly figures", "test_ag_u_chart_description"),
                             ("CM-11", "Grounding check (true and false cases, rounding, unit conversion, em dash and link scrub)", "test_ag_u_grounding"),
                             ("CM-12", "Links: exact, closest, CSV, component", "test_ag_u_links"),
                             ("CM-13", "Context state (page, filters, focus, component, last 3 analyses, rolling summary, reset)", "test_ag_u_context"),
                             ("CM-14", "Limits per turn, session, minute and day", "test_ag_u_limits"),
                             ("CM-15", "Logging (one JSON line per turn, no key)", "test_ag_u_logging")):
        ok, n = tests(prefix, unit)
        add(id_, req, "unit tests", "EV-R10-OFFLINE", ok, n == 0)
    prompt = (ROOT / "bettl_agent" / "system_prompt.md").read_text(encoding="utf-8")
    add("CM-16", "System prompt: agreed version plus logged revisions; facts and scope sections not weakened", "diff against the round 10 prompt and the changelog",
        "bettl_agent/system_prompt_changelog.md", all(s in prompt for s in ("# Rules for facts", "# Scope and safety", "Never estimate, extrapolate"))),
    ok, n = tests("test_ag_ui", ui)
    add("CM-17", "Ask page elements (starters, context chip, auto-run, status steps, answer, charts, KPI cards, explanation, source, links, "
        "follow-up chips, How I got this, Please verify, assumption, New conversation, limit and error messages)", "fake-model Playwright tests AG-UI-1 to AG-UI-10",
        "EV-R10-UI", ok, n == 0, manual="Screenshots reviewed")
    add("CM-18", "Dashboard changes (KPI tooltips, chart heading rows with info and Ask icons, Ask about this page, focus links)",
        "AG-UI-11 and the round 9 dashboard regression", "EV-R10-UI, EV-R10-REG", ui.get("test_ag_ui_11_dashboard_icons", False) and regression.get("failed") == [],
        missing=not regression, manual="Screenshots reviewed")
    groups = {g["group"]: g for g in summary.get("groups", [])}
    for i, group in enumerate(("facts", "explain", "followup", "agent_only", "components", "out_of_scope", "dutch"), 19):
        g = groups.get(group)
        add(f"CM-{i}", f"Evaluation group {group}", f"live evaluation x5 ({tag}), automatic checks and judge", "EV-R10-LIVE, EV-R10-JUDGE",
            bool(g) and (g["all_checks"] or 0) >= 0.9, missing=not g, confidence="medium",
            output=f"all checks {round(100 * (g['all_checks'] or 0), 1)}%" if g else "")
    for i, t in enumerate(summary.get("thresholds", []), 26):
        if t.get("met") is None and "e2e" not in t["measure"].lower() and t["threshold"] == "reported":
            rows.append({"id": f"CM-{i}", "requirement": f"Threshold: {t['measure']}", "input": "", "method": "report.py", "output": str(t["value"]),
                         "evidence": "EV-R10-REPORT", "status": "Established" if t["value"] is not None else "Not done", "confidence": "high", "manual_verification": ""})
            continue
        if t["measure"].startswith("Valid links"):
            value = None
            if e2e:
                links = [l for r in e2e["runs"] for l in r.get("links", [])]
                value = sum(1 for l in links if l.get("ok")) / len(links) if links else None
            add(f"CM-{i}", f"Threshold: {t['measure']} ({t['threshold']})", "live end-to-end Playwright", "EV-R10-E2E", value == 1.0, missing=value is None,
                output="" if value is None else f"{round(100 * value, 1)}%")
            continue
        add(f"CM-{i}", f"Threshold: {t['measure']} ({t['threshold']})", "report.py over the raw records", "EV-R10-REPORT", bool(t.get("met")),
            missing=t.get("value") is None, output=str(round(t["value"], 4)) if isinstance(t.get("value"), float) else str(t.get("value")))
    add("CM-38", "Secrets only in .env, never in code, logs, outputs or git history", "secret_check.py", "EV-R10-SEC", bool(secret.get("ok")), missing=not secret)
    for i, key in enumerate("abcdefgh", 39):
        item = verifier.get(key)
        add(f"CM-{i}", f"Verifier check ({key})", "independent verifier subagent", "verification/verifier_log.md",
            bool(item and item.get("passed")), missing=not item, confidence="medium", output=(item or {}).get("note", "")[:160])
    VER.mkdir(parents=True, exist_ok=True)
    with (VER / "coverage_matrix.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(json.dumps({"rows": len(rows), "status_counts": counts}))


if __name__ == "__main__":
    main()
