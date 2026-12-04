# Stage 2 investigation

Run from the repository root with the dependencies pinned by the Stage 1 profiler:

```powershell
python -m pip install -r profile_scripts/requirements.txt
python -m unittest discover -s profile_scripts/stage2 -p test_stage2.py
python -u profile_scripts/stage2/run.py --all
```

The full runner executes S2-01, S2-06, S2-04, S2-02, S2-03 and S2-05 in that order, then verifies evidence and renders the Notion-ready report. Individual work can be rerun with `--item S2-01` (or another item), `--requirement S2-04.g`, `--verify` or `--render`. A requirement rerun preserves completed results for the other requirements. Inspect the coverage matrix for actual completion.

All results, evidence, extracts, checkpoints and temporary files remain under `profile_output/stage2/`. This directory is ignored by Git. Source Parquet files are read-only and queried through in-memory DuckDB views with explicit projections. No source dataset is imported into a persistent database. Source row identities use relative file paths and DuckDB's zero-based file_row_number.

`--resume` reuses completed requirements only after checking source hashes, saved query text, parameters and result hashes. Legacy streamed evidence without producer fingerprints must be rerun explicitly. The runner creates the source manifest on first use. Verification reruns three successful query-backed evidence items per investigation group, selected with seed 42. Failed-query metadata and documents are retained for review but are not successful-result replay candidates.

Before publication, render once, run verification and render again when running the stages separately:

```powershell
python profile_scripts/stage2/run.py --render
python -u profile_scripts/stage2/run.py --verify
python profile_scripts/stage2/run.py --render
```

Sentinel neighbors are evaluated within each monthly file, so the first and last observation of a month can lack a neighbor. Data-driven candidate screening ranks up to fourteen values per signal-count scenario in addition to the four specified candidates. These screening defaults do not establish invalidity or exhaustively identify every possible placeholder. Missing-slot checks avoid a per-stream join when arithmetic establishes that an entire timestamp is absent from all streams.

The runner uses 60% of detected RAM, the detected logical core count and a 600-second query timeout. Saved queries are named after their evidence IDs. Generated query files remain local and ignored because they include local input paths and invocation parameters. The committed modules reproduce them. No script performs network calls. Publishing is a separate Notion MCP operation that creates exactly one new page in the ProRail Library database.

The later user instruction authorizes small commits and pushes of implementation work. Generated Stage 2 evidence, extracts and prototype episodes remain local and are not committed. Existing AGENTS.md is preserved; its supplied replacement is saved only as AGENTS.proposed.md under Stage 2 outputs. CLAUDE.md is created only because it did not exist.

Source hash verification, coverage statuses, evidence hashes and claim labels are part of the investigation contract. A failed or unsupported check must remain visible in the coverage matrix rather than becoming an asserted finding.
