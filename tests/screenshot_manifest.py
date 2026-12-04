"""Screenshot manifest (section 7.4): every required screenshot and whether the file exists.

Required: for each tab of each page in its default state, one full-page screenshot and one per chart
(Home: one full page). Other states: the screenshots their tests record (KPI area, changed charts).
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

DEFAULT_STATES = {"Home": ("UI-12", ("home",)), "Warnings": ("UI-10", ("overview", "causes", "drilldown", "early")),
                  "Silent outages": ("B-UI-DEF", ("overview", "patterns", "drilldown", "early")),
                  "Failure landscape": ("C-UI-10", ("overview", "patterns", "drilldown", "early")),
                  "Pumps and standby assets": ("D-UI-7", ("overview", "patterns", "drilldown", "early")),
                  "Event replay": ("F-UI-7", ("overview", "timeline", "drilldown", "early")),
                  "Data health": ("G-UI-7", ("overview", "patterns", "drilldown", "early")),
                  "Train detection": ("H-UI-7", ("overview", "patterns", "drilldown", "early")),
                  "Fan health": ("E-UI-7", ("overview", "patterns", "drilldown", "early"))}


def _state_file(root, test_id):
    path = root / "screenshots" / test_id / "EV-EDA-UI-state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def build_manifest(out_dir: Path, repo_root: Path):
    rows, seen = [], set()

    def add(path, test_id, page, tab, kind, required):
        if path in seen:
            return
        seen.add(path)
        target = repo_root / path
        rows.append({"screenshot": path, "test_id": test_id, "page": page, "tab": tab, "kind": kind, "required": required,
                     "exists": target.exists() and target.stat().st_size > 0})

    for page, (test_id, tabs) in DEFAULT_STATES.items():
        evidence = _state_file(out_dir, test_id)
        charts_by_tab = {}
        for state in (evidence or {}).get("states", []):
            charts_by_tab[state["tab"]] = len(state.get("charts", []))
        for tab in tabs:
            base = f"eda_output/{out_dir.name}/screenshots/{test_id}/{tab}"
            add(f"{base}.png", test_id, page, tab, "full page", True)
            for index in range(1, charts_by_tab.get(tab, 0) + 1):
                add(f"{base}-chart-{index}.png", test_id, page, tab, "chart", True)
    for evidence_path in sorted((out_dir / "screenshots").glob("*/EV-EDA-UI-state.json")):
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        # Round 3 state tests follow the policy (KPI area and changed charts): their screenshots are required.
        # Earlier rounds' tests also save full pages and every chart: listed as extras, not required.
        required = evidence["test_id"].startswith(("C-UI-", "D-UI-", "CP-UI-", "F-UI-", "DP-UI-", "G-UI-", "G-SP-", "G-SMOKE", "H-UI-", "H-SP-", "H-SMOKE", "E-UI-", "E-SP-", "E-SMOKE")) or evidence["test_id"] in ("B-UI-10", "B-UI-11")
        for path in evidence.get("screenshot_paths", []):
            kind = "chart" if "chart" in path or "scatter" in path or "weekly" in path or "status-" in path or "still-" in path or "window-" in path else "kpi area" if "kpis" in path else "full page"
            add(path.replace("\\", "/"), evidence["test_id"], "", "", kind, required)
    verification = out_dir / "verification"
    verification.mkdir(parents=True, exist_ok=True)
    with (verification / "screenshot_manifest.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["screenshot", "test_id", "page", "tab", "kind", "required", "exists"])
        writer.writeheader()
        writer.writerows(rows)
    return rows
