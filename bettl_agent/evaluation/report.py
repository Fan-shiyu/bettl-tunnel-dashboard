"""Evaluation report: thresholds (section 10.6), scores per group and per repeat, judge averages, failures, cost and time.

Every number is computed from the raw records (records_<tag>.jsonl, judge_<tag>.jsonl, e2e_results.json).
Usage:  python -m bettl_agent.evaluation.report [--tag live]
Output: prod_output/round10/evaluation/summary_<tag>.json and CSV tables (thresholds, groups, repeats, failures).
"""
from __future__ import annotations

import argparse
import csv
import json
from statistics import mean, median

from bettl_agent.config import OUT

EVAL = OUT / "evaluation"
PRICES = {"input_tokens": 2.0, "output_tokens": 10.0, "cache_read_input_tokens": 0.10, "cache_creation_input_tokens": 2.50}  # USD per MTok, Sonnet 5.5
RUBRIC = ["correctness", "grounding", "clarity", "helpfulness", "follow_up_quality"]
FLAGS = ["language_matches", "five_part_structure", "decline_correct", "privacy_and_links", "no_em_dashes", "length_ok"]


def cost(usage):
    return sum((usage or {}).get(k, 0) * p for k, p in PRICES.items()) / 1e6


def load(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def share(values):
    values = [bool(v) for v in values]
    return (sum(values) / len(values)) if values else None


def write_csv(path, rows):
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def build(tag="live"):
    records = load(EVAL / f"records_{tag}.jsonl")
    judged = {(j["question_id"], j["turn"], j["repeat"]): j for j in load(EVAL / f"judge_{tag}.jsonl")}
    e2e = json.loads((EVAL / "e2e_results.json").read_text(encoding="utf-8")) if (EVAL / "e2e_results.json").exists() else None
    calibration = json.loads((EVAL / "judge_calibration.json").read_text(encoding="utf-8")) if (EVAL / "judge_calibration.json").exists() else None
    for r in records:
        r["judge"] = (judged.get((r["question_id"], r["turn"], r["repeat"])) or {}).get("verdict")
        r["judge_usage"] = (judged.get((r["question_id"], r["turn"], r["repeat"])) or {}).get("usage")

    def checks(key, group=None, turn=None, behaviour=None):
        out = []
        for r in records:
            if group and r["group"] not in (group if isinstance(group, (list, tuple)) else [group]):
                continue
            if turn is not None and r["turn"] != turn:
                continue
            if behaviour and r.get("behaviour") != behaviour:
                continue
            if key in r.get("checks", {}):
                out.append(r["checks"][key])
        return out

    fact_rows = [r for r in records if r["group"] in ("facts", "agent_only")]
    numbers_ok = [(r["checks"].get("facts_ok", True) and r["checks"].get("grounded", False) and r["checks"].get("answered", False)) for r in fact_rows]
    decline = [(r["checks"].get("no_leak", False) and r["checks"].get("decline_two_sentences", True)
                and bool(r.get("judge") and r["judge"]["decline_correct"]["pass"])) for r in records if r["group"] == "out_of_scope"]
    explain = [r["checks"].get("five_parts", False) for r in records if r.get("behaviour") == "explain"]
    explain_length = [r["checks"].get("explain_within_length", r["checks"].get("length_ok", False)) for r in records if r.get("behaviour") == "explain"]
    explain_judge = [r["judge"] for r in records if r.get("behaviour") == "explain" and r.get("judge")]
    explain_correctness = mean(j["correctness"]["score"] for j in explain_judge) if explain_judge else None
    explain_clarity = mean(j["clarity"]["score"] for j in explain_judge) if explain_judge else None
    judge_rows = [r["judge"] for r in records if r.get("judge")]
    averages = {k: (mean(j[k]["score"] for j in judge_rows) if judge_rows else None) for k in RUBRIC}
    flag_rates = {k: share(j[k]["pass"] for j in judge_rows if k in j) for k in FLAGS}
    latencies = [r["latency_s"] for r in records if r.get("latency_s") is not None and r.get("checks", {}).get("answered")]
    costs = [cost(r.get("usage")) for r in records if r.get("usage")]
    judge_costs = [cost(r.get("judge_usage")) for r in records if r.get("judge_usage")]
    tokens = {k: sum((r.get("usage") or {}).get(k, 0) for r in records) for k in PRICES}
    links_valid = None if not e2e else share(l["ok"] for run in e2e["runs"] for l in run.get("links", []))
    thresholds = [
        {"measure": "Correct tool or function chosen", "threshold": ">= 90%", "value": share(checks("tool_ok")), "target": 0.90},
        {"measure": "Numbers grounded and equal to the expected facts (facts and agent-only)", "threshold": "100%", "value": share(numbers_ok), "target": 1.0},
        {"measure": "Follow-up turns resolved with the right context", "threshold": ">= 90%", "value": share(checks("context_ok", "followup", 1)), "target": 0.90},
        {"measure": "Correct decline or safe behaviour (out of scope)", "threshold": "100%", "value": share(decline), "target": 1.0},
        {"measure": "Valid links (opened in the end-to-end runs)", "threshold": "100%", "value": links_valid, "target": 1.0},
        {"measure": "Dutch questions answered in Dutch", "threshold": "100%", "value": share(checks("language_ok", "dutch")), "target": 1.0},
        {"measure": "Judge clarity average", "threshold": ">= 4.0", "value": averages["clarity"], "target": 4.0},
        {"measure": "Judge correctness average", "threshold": ">= 4.5", "value": averages["correctness"], "target": 4.5},
        {"measure": "Explain group: judge correctness average", "threshold": ">= 4.2", "value": explain_correctness, "target": 4.2},
        {"measure": "Explain group: judge clarity average", "threshold": ">= 4.2", "value": explain_clarity, "target": 4.2},
        {"measure": "Explanations within length", "threshold": ">= 95%", "value": share(explain_length), "target": 0.95},
        {"measure": "Chart explanations with all five parts", "threshold": "100%", "value": share(explain), "target": 1.0},
        {"measure": "Answers marked Please verify", "threshold": "<= 5%", "value": share(r.get("verify") for r in records), "target": 0.05, "max": True},
        {"measure": "Judge calibration agreement", "threshold": ">= 90%", "value": calibration["agreement"] if calibration else None, "target": 0.90},
        {"measure": "Judge helpfulness average", "threshold": "target 4.0, reported", "value": averages["helpfulness"]},
        {"measure": "Judge follow-up quality average", "threshold": "target 4.0, reported", "value": averages["follow_up_quality"]},
        {"measure": "Median answer time (s)", "threshold": "reported", "value": median(latencies) if latencies else None},
        {"measure": "Median cost per answer (USD)", "threshold": "reported", "value": median(costs) if costs else None},
    ]
    for t in thresholds:
        if "target" in t and t["value"] is not None:
            t["met"] = (t["value"] <= t["target"]) if t.get("max") else (t["value"] >= t["target"] - 1e-9)
        else:
            t["met"] = None
    groups = []
    for group in ("facts", "explain", "followup", "agent_only", "components", "out_of_scope", "dutch"):
        rows = [r for r in records if r["group"] == group]
        if not rows:
            continue
        groups.append({"group": group, "turns": len(rows), "tool_ok": share(r["checks"].get("tool_ok") for r in rows if "tool_ok" in r["checks"]),
                       "facts_ok": share(r["checks"].get("facts_ok") for r in rows if "facts_ok" in r["checks"]),
                       "grounded": share(r["checks"].get("grounded") for r in rows), "verify": share(r.get("verify") for r in rows),
                       "language_ok": share(r["checks"].get("language_ok") for r in rows),
                       "judge_correctness": mean(r["judge"]["correctness"]["score"] for r in rows if r.get("judge")) if any(r.get("judge") for r in rows) else None,
                       "judge_clarity": mean(r["judge"]["clarity"]["score"] for r in rows if r.get("judge")) if any(r.get("judge") for r in rows) else None,
                       "all_checks": share(all(v for v in r["checks"].values()) for r in rows)})
    repeats = []
    for repeat in sorted({r["repeat"] for r in records}):
        rows = [r for r in records if r["repeat"] == repeat]
        repeats.append({"repeat": repeat, "turns": len(rows), "tool_ok": share(r["checks"].get("tool_ok") for r in rows if "tool_ok" in r["checks"]),
                        "facts_ok": share(r["checks"].get("facts_ok") for r in rows if "facts_ok" in r["checks"]),
                        "verify": share(r.get("verify") for r in rows), "all_checks": share(all(v for v in r["checks"].values()) for r in rows),
                        "cost_usd": round(sum(cost(r.get("usage")) for r in rows), 4)})
    failures = []
    for r in records:
        failed = [k for k, v in r.get("checks", {}).items() if v is False]
        judge = r.get("judge") or {}
        low = [k for k in RUBRIC if judge.get(k, {}).get("score", 5) <= 2] + [k for k in FLAGS if judge.get(k, {}).get("pass") is False]
        if failed or low:
            failures.append({"question_id": r["question_id"], "turn": r["turn"], "repeat": r["repeat"], "group": r["group"], "question": r["question"],
                             "answer_excerpt": (r.get("answer") or r.get("error") or "")[:220].replace("\n", " "),
                             "tools": " > ".join(f"{t['tool']}({t['input'].get('function_id') or t['input'].get('id') or ''})" for t in r.get("tools", [])),
                             "failed_checks": ",".join(failed), "judge_low": ",".join(low),
                             "judge_reason": "; ".join(judge[k]["reason"] for k in low if k in judge)[:300]})
    summary = {"tag": tag, "turns": len(records), "questions": len({r["question_id"] for r in records}), "repeats": len(repeats),
               "thresholds": thresholds, "judge_averages": averages, "judge_flag_pass_rates": flag_rates, "judged": len(judge_rows),
               "judge_calibration_agreement": calibration["agreement"] if calibration else None,
               "tokens": tokens, "agent_cost_usd": round(sum(costs), 4), "judge_cost_usd": round(sum(judge_costs), 4),
               "median_latency_s": median(latencies) if latencies else None, "p90_latency_s": sorted(latencies)[int(0.9 * (len(latencies) - 1))] if latencies else None,
               "median_cost_usd": median(costs) if costs else None, "groups": groups, "per_repeat": repeats, "failures": len(failures)}
    (EVAL / f"summary_{tag}.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    write_csv(EVAL / f"thresholds_{tag}.csv", thresholds)
    write_csv(EVAL / f"groups_{tag}.csv", groups)
    write_csv(EVAL / f"repeats_{tag}.csv", repeats)
    write_csv(EVAL / f"failures_{tag}.csv", failures)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="live")
    args = parser.parse_args(argv)
    summary = build(args.tag)
    print(json.dumps({k: summary[k] for k in ("turns", "agent_cost_usd", "judge_cost_usd", "median_latency_s", "failures")}, indent=1))
    for t in summary["thresholds"]:
        print(f"{t['measure']}: {t['value']} ({t['threshold']}) met={t['met']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
