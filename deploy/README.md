# Serving database and deployment package

This folder builds a slim, read-only copy of the foundation data (the serving database) and a deployment package, so the
production app (prod_app) and the chat agent (bettl_agent) can run on Streamlit Community Cloud with the same results as
on the full foundation for every situation the dashboard, the agent evaluation and the tour use. Everything here runs
locally; nothing is uploaded.

## Files
| File | Purpose |
| --- | --- |
| grid.py | The parameter grid (defaults, every dashboard control, the round 10 agent calls, the E2E tool calls, the tour) frozen in prod_output/serving/grid.json |
| runner.py | Runs grid calls inside a stage folder; optional SQL and file logging (trace) and re-key mode (serving keys of the full side's caches) |
| trace.py | S1 access trace: tables, columns, filters, raw files and caches per call (EXPLAIN on an empty mirror database) |
| build_serving_db.py | S2, S3, S5, S6: the serving database (used tables and columns only, minute windows, privacy drops, checksums) |
| bundle.py | S4, S10: stage, ship the full side's caches under serving keys, pack the zip and manifest, verify |
| report.py | The results page (prompt section 7) from the JSON outputs |
| equality.py | S7: every grid call on the full foundation and on the installed package, compared; uses reductions.yaml |
| reductions.yaml | S8: what the deployed version cannot do, with the caveat text and the affected functions |
| budgets.py | S9: package size, cold start and peak memory |
| fetch_data.py | S11: downloader for a private GitHub release asset (verifies checksums, resumes, skips when cached) |
| grid.py --probe | Out-of-grid probe (all components, detectors, episodes and windows, fan runs, incidents) for the reductions |
| common.py | Paths, stage folders, retries on OneDrive locks, result normalisation and comparison |

## How it works
- Stage folders (prod_output/serving/stage/) imitate the cloud: `git archive dev` with LF line endings (as a Linux
  checkout) plus data. `stage/full` reads the full foundation of the main checkout; `stage/app` holds only the unpacked
  package.
- The heavy derived tables are computed from all minute rows, so they cannot be recomputed on the reduced data. The warm
  step runs the grid once on the full side and records, for every cache key, the key the serving database gives the same
  call (runner.py re-key mode); the full side's own cache files then ship under those keys, byte for byte. The database
  modification time, part of the key, is set to the source commit time and restored by fetch_data after unpacking.
  Recomputing the caches instead is not exact, because some of them keep tied rows in DuckDB's arbitrary order.
- The serving database keeps the table, view and macro names the functions expect, so no function changes.

## Build and test
```bash
python deploy/grid.py
python deploy/trace.py run && python deploy/trace.py analyse
python deploy/build_serving_db.py --check-twice
python deploy/bundle.py all
python deploy/equality.py all
python tests/run_serving.py            # unit tests, equality, budgets, smoke test (port 8620)
```
Outputs go to prod_output/serving/ (git-ignored). Changes needed in existing files after the round 11 merge are in
prod_output/serving/merge_notes.md.
