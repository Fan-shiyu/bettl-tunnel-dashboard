# ProRail read-only profiler

Run these commands from the repository root with Python 3.13 on Windows:

```powershell
python -m pip install -r profile_scripts/requirements.txt
python -u profile_scripts/profile.py --stage all
python profile_scripts/verify.py --supplement
python profile_scripts/workbook_types.py
python profile_scripts/report.py
python -m unittest discover -s profile_scripts -p test_profile.py
python profile_scripts/verify.py
```

The scripts make no network calls. Package installation is the only network operation in these commands. Publishing reviewed results to Notion is a separate, explicitly authorized operation.

The source folder is read-only. All generated artifacts, the temporary DuckDB catalog, query spill files, integrity manifests and report are written under `profile_output/`. Scripts and pinned dependencies are under `profile_scripts/`. The DuckDB catalog contains locally imported workbook contents, including confidential RVO text; it is ignored by Git and must not be uploaded. No raw samples are printed or included in the report.

For staged execution or troubleshooting:

```powershell
python profile_scripts/profile.py --stage inventory
python profile_scripts/profile.py --stage schema
python -u profile_scripts/profile.py --stage analysis
python profile_scripts/verify.py --supplement
python profile_scripts/workbook_types.py
python profile_scripts/report.py
python profile_scripts/verify.py
```

To reuse completed daily aggregates after an interrupted analysis, run `python -u profile_scripts/profile.py --stage analysis --reuse-daily`. Reuse requires an unchanged source manifest and an exact reconciliation to source row totals. The local clock helper converts each distinct measurement instant once; benchmarks use this canonical profiling view and a warm local catalog.

If measurement and logbook exports already completed, `python -u profile_scripts/profile.py --stage finalize` resumes coverage, linkage, comparison and benchmarks from those exports after checking source integrity. Run the supplement, report, tests and verification commands afterward.

Inventory must precede schema and analysis because it imports reference worksheets and registers Parquet views. Each stage replaces its generated tables or CSVs. The timing ledger appends observations across runs. An interrupted analysis can be rerun; partially generated analysis outputs must not be treated as complete until verification passes. The complete measurement aggregation runs one local calendar day at a time to bound memory while preserving exact counts and DST behavior.

DuckDB uses four threads and a 3 GB execution-memory limit. Sampled process RSS includes Python, buffers and the DuckDB allocator, so it can exceed that limit. Spilling is restricted to `profile_output/tmp/`. Only small workbook tables and aggregate query results enter Python; measurement tables are never loaded into pandas.

## Outputs

- `data_profile_report.md`: the twelve required report sections, fewer than 600 lines.
- `01_inventory.csv`, `01_cleaned_vs_uncleaned.csv`: physical inventory and overlap comparison.
- `02_schema_*.csv`, `schema.json`, `storage_schemas.json`: exact column statistics and original Parquet types/timezones.
- `workbook_storage_types.json`: observed native Excel cell types; workbook statistics use a VARCHAR projection and preserve source type evidence separately.
- `03_*.csv`: daily coverage, sampled missing slots and cadence, timestamp offsets and DST evidence.
- `04_signal_inventory.csv`: one row per source variant, signal name and month. `04_signal_aggregations.csv` preserves aggregation-specific statistics.
- `05_*.csv`: logbook distributions, transitions, backup matching, tests and BI escalation records.
- `06_*.csv`: measurement feasibility and reviewed message distributions by asset group.
- `07_*.csv`: dictionary matches, unmatched/absent names, intervention rules and RVO linkage.
- `08_known_events.csv`: counts only for the requested dates.
- `09_*.csv`: benchmark aggregates and sampled runtime/memory ledger.
- `source_manifest_before.json`, `source_integrity.json`, `validation.json`, `output_manifest.csv`: integrity and reconciliation evidence.

Exact distinct counts, null percentages and top values are computed without approximation. Potentially sensitive column values are suppressed. Message exports include only reference-dictionary message strings. Personal names and initials cannot be reliably excluded from raw descriptions, so all raw descriptions are withheld. No failure diagnosis or causal interpretation is performed.

Missing-slot queries check the 15-minute grid on the first, middle and last observed day per month; separate cadence tables describe observed per-signal intervals. Open observation boundaries affect transition pairing. Backup matching is greedy, chronological and one-to-one within 60 seconds. RVO temporal linkage uses ±1 calendar day and does not establish causality. Strict dictionary matching intentionally exposes formatting differences.

The production storage recommendation is not implemented. The local DuckDB file exists only to hold profiling intermediates and reference worksheets. No source data is cleaned, rewritten, moved or deleted.
