# AGENTS.md

Shared rules for coding agents (Codex, Claude Code) working in this repository.

## Purpose
Analysis and dashboard work for the ProRail Data Challenge 2026 (Spoortunnel Best, called BETTL in the data). Phases: data investigation, exploratory data analysis (EDA), a data pipeline that produces chart-ready tables, and a dashboard web application.

## Writing rules
- Never use em dashes (the long dash character) in any writing: code comments, documentation, reports, commit messages, Notion pages. Use a comma, colon, parentheses, a hyphen, or rewrite the sentence.
- The reader has a data and AI background but no railway domain knowledge. Explain railway and tunnel terms in one plain sentence at first use.

## Data rules
- The ProRail data is confidential and may only be used for the Data Challenge 2026. Keep it under data/ and out of git.
- Never upload full datasets to public AI models or other services that may use the data for training.
- Source data is read-only. Never modify, move or delete it.
- Never print raw logbook text, RVO free text, personal names or initials. Show at most 5 extract rows per claim in reports; local evidence extracts hold at most 200 rows from cleaned data.
- Use DuckDB on the Parquet files for exploration and processing. Do not load full measurement tables into pandas. Do not SELECT * on measurement tables.
- Treat each monthly measurement file as its own unit. Do not merge the monthly files on disk. Report statistics per month.

## Traceability and coverage (habit for every round)
- Before starting an investigation or analysis task, create a coverage matrix: one row per requirement with ID, input, method, output, evidence IDs, status, confidence, manual verification, impact on analysis. Complete it at the end. No row may stay Not started.
- Status vocabulary: Established, Supported, Inconclusive, Contradicted, Not testable, Not done. Every row except Not done needs evidence.
- Every query or script that produces a result is saved and named after its evidence ID. Keep an evidence register (ID, requirement, source files, query path, parameters, result file, row count, timestamp, sha256).
- Every factual claim in a report cites evidence IDs and carries a label: Established, Supported, Hypothesis or Question. Hypotheses are never written as findings.
- Parameters (windows, tolerances, thresholds, rules): report the sensitivity of the result; do not silently pick a final value. List defaults in an assumptions log.
- Run a verification pass: re-run 3 random evidence items per requirement group and compare the results. Keep a manual verification list for everything not Established.

## Results workflow
- Publish every result (reports, findings, roadmaps) as a NEW page in the Notion database "Library" (<internal Notion link>). Never overwrite or delete existing pages. Include the Notion page URL in your final message.
- Keep scripts in profile_scripts/ (or the folder named by the current task) and generated outputs in profile_output/.
- Files that guide coding agents belong in this repository (AGENTS.md, CLAUDE.md), not only in Notion.

## To be extended
More rules (coding style, testing, pipeline conventions, dashboard stack) will be added later.
