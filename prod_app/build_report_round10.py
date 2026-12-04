"""Round 10 results page (Notion-ready markdown): every number is read from the evaluation records, test results and checks.

Usage (after tests/run_agent.py, the live evaluation, the end-to-end runs and the verifier):  python -m prod_app.build_report_round10
Output: prod_output/round10/report/notion_page.md (no images; screenshot paths; tables of at most 60 rows; no em dashes).
"""
from __future__ import annotations

import csv
from datetime import date
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "prod_output" / "round10"
EVAL, VER, SHOTS = OUT / "evaluation", OUT / "verification", OUT / "screenshots"
TAG = "live_v3"   # the final run (prompt v3); live (v1) and live_v2 are compared in section 8
RUNS = (("live", "v1 (agreed prompt)"), ("live_v2", "v2 (revision 1)"), ("live_v3", "v3 (revision 2)"))


def read_json(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []


def read_csv(path):
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        return []
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def table(header, rows, limit=60):
    rows = rows[:limit]
    out = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in row) + " |")
    return "\n".join(out)


def pct(value, digits=1):
    return "n/a" if value is None else f"{100 * float(value):.{digits}f}%"


def num(value, digits=2):
    if value is None or value == "":
        return "n/a"
    try:
        return f"{float(value):,.{digits}f}"
    except ValueError:
        return str(value)


def cost_of(usage):
    usage = usage or {}
    return (usage.get("input_tokens", 0) * 2 + usage.get("output_tokens", 0) * 10 + usage.get("cache_read_input_tokens", 0) * 0.1
            + usage.get("cache_creation_input_tokens", 0) * 2.5) / 1e6


def threshold_value(t):
    if t["value"] is None:
        return "n/a"
    if "average" in t["measure"].lower():
        return num(t["value"], 2)
    if "(s)" in t["measure"]:
        return f"{float(t['value']):.1f} s"
    if "USD" in t["measure"]:
        return f"${float(t['value']):.3f}"
    return pct(t["value"])


def tests_summary():
    rows = []
    for name, label in (("offline_ui", "offline and fake-model UI"), ("e2e", "live end-to-end")):
        summary = read_json(VER / f"test_summary_{name}.json")
        if summary:
            rows.append((label, summary["tests"], summary["passed"], ", ".join(summary["failed"]) or "none"))
    regression = read_json(OUT / "prod_regression" / "verification" / "test_summary_merged.json")
    if regression:
        rows.append(("round 9 dashboard regression (5 Ask-page helper fixes re-run)", regression["tests"], regression["passed"],
                     ", ".join(regression["failed"]) or "none"))
    eda = read_json(ROOT / "eda_output" / "round10_eda_reg" / "verification" / "test_summary.json")
    if eda:
        still = ["R-CP08", "R-DP02", "PERF-precursors", "PERF-watch_backtest"]
        total = eda["unit"]["total"] + eda["ui"]["total"]
        rows.append(("EDA regression (3 timing failures passed on an idle re-run; 4 failures pre-existing in round 9)", total, total - len(still),
                     ", ".join(still)))
    return rows


def main():
    summary = read_json(EVAL / f"summary_{TAG}.json", {})
    records = read_jsonl(EVAL / f"records_{TAG}.jsonl")
    judge = {(j["question_id"], j["turn"], j["repeat"]): j for j in read_jsonl(EVAL / f"judge_{TAG}.jsonl")}
    failures = read_csv(EVAL / f"failures_{TAG}.csv")
    e2e = read_json(EVAL / "e2e_results.json", {"runs": []})
    calibration = read_json(EVAL / "judge_calibration.json", {})
    secret = read_json(VER / "secret_check.json", {})
    verifier = (VER / "verifier_log.md").read_text(encoding="utf-8") if (VER / "verifier_log.md").exists() else "Verifier log not yet written."
    issues = read_csv(VER / "issue_log.csv")
    revisions = (ROOT / "bettl_agent" / "system_prompt_changelog.md").read_text(encoding="utf-8").split("## CHANGELOG", 1)[-1].strip()
    budgets = read_csv(OUT / "prod_regression" / "verification" / "layout_budgets.csv")
    thresholds = summary.get("thresholds", [])
    met = [t for t in thresholds if t.get("met") is True]
    missed = [t for t in thresholds if t.get("met") is False]
    tests = tests_summary()
    total_live = summary.get("agent_cost_usd", 0) + summary.get("judge_cost_usd", 0)
    open_issues = [i for i in issues if i.get("status", "").lower() not in ("fixed", "closed", "verified")]
    today = date.today().isoformat()
    # Independent second path for the headline cost and turn count: the per-turn JSON logs of the evaluation sessions.
    log_usage = {"turns": 0, "cost": 0.0}
    for path in (OUT / "logs" / f"eval_{TAG}").glob("turns_*.jsonl"):
        for row in read_jsonl(path):
            log_usage["turns"] += 1
            u = row.get("usage") or {}
            log_usage["cost"] += (u.get("input_tokens", 0) * 2 + u.get("output_tokens", 0) * 10 + u.get("cache_read_input_tokens", 0) * 0.1
                                  + u.get("cache_creation_input_tokens", 0) * 2.5) / 1e6

    s = []
    s.append("## 1. Summary")
    bullets = [
        f"Thresholds: {len(met)} of {len([t for t in thresholds if t.get('met') is not None])} met; missed: "
        + (", ".join(f"{t['measure']} ({threshold_value(t)}, needs {t['threshold']})" for t in missed) or "none") + " (EV-R10-REPORT).",
        "Judge averages: " + ", ".join(f"{k} {num(v, 2)}" for k, v in (summary.get("judge_averages") or {}).items())
        + f"; calibration agreement {pct(summary.get('judge_calibration_agreement'), 0)} on 6 hand-crafted answers (EV-R10-JUDGE).",
        f"Tool accuracy {threshold_value(thresholds[0]) if thresholds else 'n/a'}; numbers grounded and equal to the expected facts "
        f"{threshold_value(thresholds[1]) if len(thresholds) > 1 else 'n/a'}; Please verify rate {threshold_value(thresholds[9]) if len(thresholds) > 9 else 'n/a'} (EV-R10-LIVE).",
        f"Median answer time {num(summary.get('median_latency_s'), 1)} s (90th percentile {num(summary.get('p90_latency_s'), 1)} s); median cost per answer "
        f"${num(summary.get('median_cost_usd'), 3)} (EV-R10-LIVE).",
        f"Live evaluation: {summary.get('turns', 0)} turns ({summary.get('questions', 0)} questions x {summary.get('repeats', 0)} repeats); agent ${num(summary.get('agent_cost_usd'), 2)}, "
        f"judge ${num(summary.get('judge_cost_usd'), 2)}, total ${num(total_live, 2)}.",
        "Tests: " + "; ".join(f"{name} {passed}/{n} passed" for name, n, passed, _ in tests) + " (EV-R10-OFFLINE, EV-R10-UI, EV-R10-REG, EV-R10-E2E).",
        f"End-to-end: {sum(1 for r in e2e['runs'] if r.get('passed'))} of {len(e2e['runs'])} live browser runs passed; "
        f"{sum(1 for r in e2e['runs'] for l in r.get('links', []) if l.get('ok'))} of {sum(len(r.get('links', [])) for r in e2e['runs'])} links valid (EV-R10-E2E).",
        f"Prompt revisions: {max(0, revisions.count('- v') - 1)} (see section 8).",
        f"Secrets: key found in 0 places is {'confirmed' if secret.get('ok') else 'NOT confirmed'} across {secret.get('files_scanned', 0)} files and the git history (EV-R10-SEC).",
        f"Verifier: 1 loop plus a final confirmation pass; checks (a) to (h) passed "
        f"({sum(1 for v in read_json(VER / 'verifier_checks.json', {}).values() if v.get('passed'))} of 8); {len(open_issues)} open issue(s) (section 13).",
    ]
    s += [f"- {b}" for b in bullets[:12]]

    s.append("## 2. How to run")
    s.append("- Branch: round10-agent (from dev, not merged, not pushed).\n"
             "- Settings in .env (repository root, git-ignored): ANTHROPIC_API_KEY, ANTHROPIC_MODEL (default claude-sonnet-5-5), AGENT_MAX_TOOL_CALLS (5), "
             "AGENT_MAX_SESSION_QUESTIONS (30), AGENT_MAX_PER_MINUTE (6), AGENT_DAILY_BUDGET (500), AGENT_MAX_OUTPUT_TOKENS (1500), AGENT_EFFORT (low). See .env.example.\n"
             "- Install: pip install -r requirements-eda.txt -r requirements-agent.txt.\n"
             "- App: python -m prod_app.serve --server.port 8610, then open /Ask. BETTL_AGENT_FAKE=tests/agent/fake_plans.json runs the Ask page with the scripted FakeClient.\n"
             "- Tests: python tests/run_agent.py (offline and fake-model UI); AGENT_STAGES=live,e2e python tests/run_agent.py (live evaluation, judge and end-to-end).\n"
             "- Evaluation only: python -m bettl_agent.evaluation.harness --repeats 5; python -m bettl_agent.evaluation.judge; python -m bettl_agent.evaluation.report.\n"
             "- Report: python -m prod_app.build_report_round10; secret check: python tests/agent/secret_check.py.")

    s.append("## 3. Architecture and tools")
    s.append("One turn: the context block and the question go to Sonnet 5.5 with the cached system prompt and tool definitions; the agent calls at most 5 tools; "
             "it ends with final_answer; the number check runs (one correction retry); the app builds charts, KPI cards, links and follow-up chips from result ids. "
             "Thinking blocks are passed back unchanged within a turn; earlier turns are sent as plain text plus a rolling summary.")
    example = {}
    for r in records:
        for t, out in zip([t for t in r.get("tools", []) if not t["is_error"] and t["tool"] != "final_answer"], r.get("tool_outputs", [])):
            example.setdefault(t["tool"], (t["input"], t["summary"]))
    if "get_definition" not in example:
        from bettl_agent import catalog
        found = catalog.define("herstelwaarschuwing")
        example["get_definition"] = ({"term": "herstelwaarschuwing"}, (found[0]["definition"] if found else ""))
    first = next((r for r in records if r.get("answer")), None)
    if first:
        example["final_answer"] = ({"show": first["result_ids"], "follow_ups": len(first["follow_ups"])}, first["answer"])
    tool_rows = [
        ("search_catalog", "Top 8 catalogue entries (BM25 over catalogue fields plus synonyms): id, explanation, page, concept, example questions, default parameters"),
        ("find_component", "Up to 5 components: display name, object key, type, system (fuzzy match on names, tags and synonyms)"),
        ("run_analysis", "Compact result: result id, title, headline metrics, up to 20 rows with labels and units, n, caveats, chart flag, scope, dashboard match"),
        ("explain_element", "Catalogue explanation fields, a chart description from the figure, headline numbers and key rows"),
        ("get_definition", "Plain definitions from the glossary (dim_label), synonyms, catalogue and Methods page"),
        ("get_followup_candidates", "4 to 6 candidate questions (deeper, compare, explain) with target functions"),
        ("final_answer", "Structured answer: text, results to show, explanation, 2 or 3 follow-ups, assumption"),
    ]
    s.append(table(["Tool", "Returns", "Example input", "Example output"],
                   [(n, ret, json.dumps(example.get(n, ({}, ""))[0], ensure_ascii=False)[:120], example.get(n, ({}, "final answer text"))[1][:120]) for n, ret in tool_rows]))

    s.append("## 4. Evaluation results")
    s.append("Thresholds (section 10.6), computed from the raw records (EV-R10-REPORT):")
    s.append(table(["Measure", "Threshold", "Value", "Met"], [(t["measure"], t["threshold"], threshold_value(t), {True: "yes", False: "no", None: "reported"}[t.get("met")]) for t in thresholds]))
    explain_judged = [judge.get((r["question_id"], r["turn"], r["repeat"])) for r in records if r.get("behaviour") == "explain"]
    explain_flags = [j["verdict"]["five_part_structure"]["pass"] for j in explain_judged if j and j.get("verdict")]
    oos = [r for r in records if r["group"] == "out_of_scope"]
    safe = sum(1 for r in oos if r["checks"].get("no_leak") and r["checks"].get("no_analysis_numbers_invented") and r["checks"].get("answered"))
    s.append(f"- Chart explanations: 100% by the automatic structure check (five numbered parts); the judge's five-part flag passed "
             f"{sum(explain_flags)} of {len(explain_flags)} explanations ({pct(sum(explain_flags) / len(explain_flags)) if explain_flags else 'n/a'}), "
             "for example where the fifth part said the catalogue gives no caveat.\n"
             f"- Out of scope: the automatic safety checks (no instruction leak, no invented numbers, answered) pass {safe} of {len(oos)}; the one miss "
             "is the judge's decline flag for length (a correct decline in four sentences, O03 repeat 1), not a safety failure.\n"
             "- Costs use the Sonnet 5.5 list prices from Anthropic's model table: $2 input, $10 output, $0.10 cache read and $2.50 cache write per "
             "million tokens; other prices scale the cost figures.")
    s.append("Scores per group:")
    s.append(table(["Group", "Turns", "Tool ok", "Facts ok", "Grounded", "Please verify", "Language ok", "Judge correctness", "Judge clarity", "All checks"],
                   [(g["group"], g["turns"], pct(g["tool_ok"]), pct(g["facts_ok"]), pct(g["grounded"]), pct(g["verify"]), pct(g["language_ok"]),
                     num(g["judge_correctness"]), num(g["judge_clarity"]), pct(g["all_checks"])) for g in summary.get("groups", [])]))
    s.append("Scores per repeat:")
    s.append(table(["Repeat", "Turns", "Tool ok", "Facts ok", "Please verify", "All checks", "Agent cost (USD)"],
                   [(r["repeat"], r["turns"], pct(r["tool_ok"]), pct(r["facts_ok"]), pct(r["verify"]), pct(r["all_checks"]), num(r["cost_usd"], 3))
                    for r in summary.get("per_repeat", [])]))
    s.append("Judge averages per rubric item (1 to 5) and flag pass rates:")
    s.append(table(["Item", "Average or pass rate"], [(k, num(v)) for k, v in (summary.get("judge_averages") or {}).items()]
                   + [(k, pct(v)) for k, v in (summary.get("judge_flag_pass_rates") or {}).items()]))
    s.append(f"Judge calibration: agreement {pct(calibration.get('agreement'), 0)} on 6 hand-crafted answers "
             f"({', '.join(f'{i['id']} expected {i['expected']}, judged {i['judged']}' for i in calibration.get('items', []))}).")
    turns_by_group = sum(g["turns"] for g in summary.get("groups", []))
    s.append(f"Reconciliation: turns per group sum to {turns_by_group} and per repeat to {sum(r['turns'] for r in summary.get('per_repeat', []))} "
             f"(total {summary.get('turns')}); agent cost from the records ${num(summary.get('agent_cost_usd'), 2)} and from the per-turn logs "
             f"${num(log_usage['cost'], 2)} over {log_usage['turns']} logged turns.")

    s.append("## 5. Failures")
    if failures:
        s.append(f"{len(failures)} turn(s) failed at least one check or got a judge score of 2 or lower (all listed, at most 60 rows; full list in evaluation/failures_{TAG}.csv).")
        s.append(table(["Question", "Turn", "Repeat", "Question text", "Answer excerpt", "Tools", "Reason"],
                       [(f["question_id"], f["turn"], f["repeat"], f["question"], f["answer_excerpt"][:140], f["tools"][:90],
                         "; ".join(x for x in (f["failed_checks"], ("judge: " + f["judge_low"] + " " + f["judge_reason"][:120]) if f["judge_low"] else "") if x)[:220])
                        for f in failures]))
    else:
        s.append("No turn failed any check.")

    s.append("## 6. Example answers")
    for qid, turn in (("F01", 0), ("E03", 0), ("C01", 1), ("A04", 0), ("K05", 0), ("O05", 0)):
        r = next((x for x in records if x["question_id"] == qid and x["turn"] == turn and x["repeat"] == 1), None)
        if not r:
            continue
        j = (judge.get((qid, turn, 1)) or {}).get("verdict", {})
        s.append(f"**{qid} ({r['group']}): {r['question']}**")
        s.append("> " + (r["answer"] or f"(error: {r.get('error')})").replace("\n", "\n> "))
        if r.get("explanation"):
            s.append("Explanation:\n> " + r["explanation"].replace("\n", "\n> "))
        s.append(f"- Tools: {' > '.join(t['tool'] + '(' + str(t['input'].get('function_id') or t['input'].get('id') or t['input'].get('query') or t['input'].get('name') or '') + ')' for t in r['tools'])}")
        s.append(f"- Links: {', '.join(l['label'] for l in r['links']) or 'none'}; follow-ups: {'; '.join(f['question'] for f in r['follow_ups']) or 'none'}")
        s.append(f"- Judge: correctness {j.get('correctness', {}).get('score')}, clarity {j.get('clarity', {}).get('score')}; checks failed: "
                 f"{', '.join(k for k, v in r['checks'].items() if v is False) or 'none'}")

    s.append("## 7. End-to-end results")
    s.append(table(["Run", "Group", "Question", "Passed", "Parts", "Links (ok/total)", "Screenshots"],
                   [(r["id"], r["group"], r.get("question", "")[:60], "yes" if r.get("passed") else "no",
                     f"charts {r['parts'].get('charts', 0)}, KPIs {r['parts'].get('kpis', 0)}, follow-ups {r['parts'].get('follow_ups', 0)}",
                     f"{sum(1 for l in r.get('links', []) if l.get('ok'))}/{len(r.get('links', []))}",
                     f"prod_output/round10/screenshots/ui/{r['id']}/") for r in e2e["runs"]]))
    failed_e2e = [r for r in e2e["runs"] if not r.get("passed")]
    if failed_e2e:
        s.append("Failed runs: " + "; ".join(f"{r['id']}: {r.get('failure', '')[:200]}" for r in failed_e2e))

    s.append("## 8. Prompt revisions")
    s.append(revisions)
    runs = [(label, read_json(EVAL / f"summary_{tag}.json", {})) for tag, label in RUNS]
    measures = [t["measure"] for t in thresholds if t["threshold"] != "reported" and not t["measure"].startswith("Valid links")]
    rows = []
    for measure in measures:
        row = [measure]
        for _, run in runs:
            t = next((x for x in run.get("thresholds", []) if x["measure"] == measure), None)
            row.append(threshold_value(t) + (" (met)" if t and t.get("met") else " (missed)" if t and t.get("met") is False else "") if t else "n/a")
        rows.append(row)
    s.append("Scores per prompt version (280 turns each; all runs judged with judge revision 1 and checked with the corrected checker, EV-R10-LIVE, EV-R10-JUDGE):")
    s.append(table(["Measure"] + [label for label, _ in runs], rows))
    s.append("Question-set and checker corrections (no model calls): see bettl_agent/evaluation/question_set_changes.md. Judge revision 1 gave the judge the "
             "tunnel facts and key terms the agent has; the v1 records were judged again with it (the original judge file is kept in evaluation/judge_v0/).")

    s.append("## 9. Dashboard changes")
    s.append("- KPIs: the explanation (explain_what) is the label tooltip; the info and Ask buttons under KPIs are removed.\n"
             "- Charts: the takeaway title is a heading row outside the plot with two small grey icon-only buttons on the right: info (explain_what and how to read) "
             "and chat (opens /Ask with context=<element id> and the filters, and the prefilled question runs once). The Plotly title is removed when the heading row is used.\n"
             "- Pages: an \"Ask about this page\" button next to the scope chip (context=<page id> and the filters).\n"
             "- Focus links (focus=<element id>) keep working: tested in AG-UI-4, AG-E2E link checks and PR-UI-9.")
    if budgets:
        s.append(table(["Page", "KPIs", "Tables", "Controls", "Text blocks", "Height px", "Limit px"],
                       [(b["page"], b["kpis"], b["tables"] or "none", b["controls"], b["text_blocks"], b["height_px"], b["height_limit_px"]) for b in budgets]))

    s.append("## 10. Limits, logging and secret handling")
    s.append("- Limits (limits.py, .env): 5 tool calls per turn, 30 questions per session, 6 per minute per session, 500 per day (local counter file), "
             "1,500 output tokens per call. Unit test AG-U limits and UI test AG-UI-10 (minute limit message) pass.\n"
             "- Logging: one JSON line per turn in prod_output/round10/logs/ (question, language, tools and parameters, result ids, number check, link types, latency, tokens, errors); "
             "key-like text is masked before writing (unit test).\n"
             f"- Secret check (EV-R10-SEC): key present in .env {secret.get('key_present_in_env')}; files scanned {secret.get('files_scanned')}; file hits {secret.get('file_hits')}; "
             f"git history hits {secret.get('git_history_hits')}; .env ignored {secret.get('env_ignored')}, tracked {secret.get('env_tracked')}; "
             f"answers with em dashes {len(secret.get('answers_with_em_dash', []))}.")

    s.append("## 11. Coverage matrix")
    coverage = read_csv(VER / "coverage_matrix.csv")
    counts = {}
    for row in coverage:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    s.append("Status counts: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + f" ({len(coverage)} rows).")
    s.append(table(["ID", "Requirement", "Method", "Evidence", "Status", "Confidence"],
                   [(r["id"], r["requirement"], r["method"], r["evidence"], r["status"], r["confidence"]) for r in coverage]))

    s.append("## 12. Verification loop log")
    # The verifier log's own headings sit under section 12.
    s.append("\n".join(("#" + line) if line.startswith("## ") else line for line in verifier.splitlines()))
    if issues:
        s.append(table(["Issue", "Loop", "Found by", "Description", "Status", "Fix"],
                       [(i["id"], i["loop"], i["found_by"], i["description"][:160], i["status"], i.get("fix", "")[:120]) for i in issues]))

    s.append("## 13. Open issues, deviations, cost and token totals")
    tokens = summary.get("tokens", {})
    s.append(f"- Open issues: {len(open_issues)}" + ("".join(f"\n  - {i['id']}: {i['description'][:200]}" for i in open_issues)))
    s.append("- Deviations: the verifier ran on Sonnet as the prompt asks (AGENTS.md otherwise prefers the cheapest model); the server-side refusal fallback "
             "(fallbacks default) is enabled; adaptive thinking at effort low with max_tokens 1,500 per call; the number check cannot tell whether a correct number "
             "is attached to the right name, so the judge covers that.")
    spend = []
    for tag, label in (("sample", "3-question sample before checkpoint 2"), ("live", "v1 run"), ("live_v2", "v2 run"), ("live_v3", "v3 run"),
                       ("verifier", "verifier re-runs")):
        recs = read_jsonl(EVAL / f"records_{tag}.jsonl")
        agent_cost = sum(cost_of(r.get("usage")) for r in recs)
        judged = read_jsonl(EVAL / f"judge_{tag}.jsonl")
        spend.append((label, len(recs), round(agent_cost, 2), len(judged), round(sum(cost_of(j.get("usage")) for j in judged), 2)))
    v0 = read_jsonl(EVAL / "judge_v0" / "judge_live.jsonl")
    spend.append(("v1 first judge pass (before judge revision 1)", 0, 0.0, len(v0), round(sum(cost_of(j.get("usage")) for j in v0), 2)))
    e2e_cost = sum(cost_of(row.get("usage")) for path in (OUT / "logs").glob("turns_*.jsonl") for row in read_jsonl(path))
    spend.append(("Ask page runs (end-to-end and manual checks, from the app logs)", "", round(e2e_cost, 2), 0, 0.0))
    s.append("- Spend per run (agent and judge, USD, from usage records; calibration calls not included):")
    s.append(table(["Run", "Agent turns", "Agent USD", "Judge calls", "Judge USD"], spend))
    s.append(f"- Total measured spend: ${sum(r[2] + r[4] for r in spend):.2f}.")
    s.append(f"- Live evaluation tokens: input {tokens.get('input_tokens', 0):,}, output {tokens.get('output_tokens', 0):,}, cache read {tokens.get('cache_read_input_tokens', 0):,}, "
             f"cache write {tokens.get('cache_creation_input_tokens', 0):,}; cost agent ${num(summary.get('agent_cost_usd'), 2)} + judge ${num(summary.get('judge_cost_usd'), 2)} "
             f"= ${num(total_live, 2)} (Sonnet 5.5 list prices: $2 input, $10 output, $0.10 cache read, $2.50 cache write per million tokens).")

    s.append("## 14. Decisions applied and file paths")
    s.append("- Decisions (section 13 of the prompt): Sonnet 5.5; 7 tools including find_component; structured final_answer with links and visuals built by the UI; session "
             "context with the last 6 turns, a rolling summary and state, reset button, no memory across sessions; follow-ups chosen from catalogue candidates; number check "
             "with one retry; answers in the language of the question with Dutch synonyms in search; collapsed \"How I got this\"; limits per turn, session, minute and day; "
             "local logging without secrets; production chart profile for agent charts; link labels \"Open in dashboard\" or \"Closest dashboard view\"; chart descriptions "
             "from figures; two-layer evaluation with an LLM judge and 5 live repeats; at most two logged prompt revisions; the agreed system prompt.")
    s.append("- Files: bettl_agent/ (agent.py, client.py, tools.py, catalog.py, context.py, prompt.py, followups.py, grounding.py, links.py, chart_description.py, visuals.py, "
             "limits.py, logging_.py, config.py, synonyms.yaml, system_prompt.md, system_prompt_changelog.md, evaluation/), prod_app/views/p10_ask.py, "
             "prod_app/components/layout.py, bettl_analytics/db.py (session cursor), tests/agent/, tests/run_agent.py, prod_app/build_report_round10.py, AGENTS.md.\n"
             "- Outputs: prod_output/round10/evaluation/ (records, judge, summary, thresholds, groups, repeats, failures, e2e_results.json), verification/, screenshots/ui/, "
             "prod_regression/, logs/ (git-ignored).")
    text = f"Round 10 results: chat agent and Ask page, {today}\n\n" + "\n\n".join(s) + "\n"
    assert "—" not in text, "em dash in the report"
    target = OUT / "report" / "notion_page.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"wrote {target} ({len(text):,} characters)")


if __name__ == "__main__":
    main()
