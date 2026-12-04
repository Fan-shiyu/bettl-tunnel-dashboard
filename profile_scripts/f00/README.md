# Re-running F-00

Run from the repository root with Python 3.13 and DuckDB, openpyxl, PyArrow, psutil and timezone data installed:

```powershell
python -m unittest discover -s profile_scripts/f00 -p test_f00.py
python profile_scripts/f00/run.py --all
python profile_scripts/f00/reconcile.py profile_output/stage2 --output profile_output/f00/reconciliation_stage2.csv
python profile_scripts/f00/reconcile.py profile_output/f00 --output profile_output/f00/reconciliation_cli.csv
```

The Stage 2 command is expected to exit nonzero when the legacy scope and status defects are present. Never suppress its failures. F-00 failures block publication claims until resolved or explicitly reported.

Individual items use `--item` with suite, priorities, switch, classes, failures, indicators, incidents, tests, pumps, longs, ventilation or finalize. Run them in this order. Dependent Python results read earlier corrected outputs. Run only one process at a time because ledgers are shared. Each rerun replaces that requirement's evidence and claims, preserves source files, and marks its status incomplete until completion. No automatic resume assumes old queries remain valid.

Sources are restricted to the two cleaned event Parquets, dictionary and escalation rules workbook. The copied Stage 2 runtime has been isolated to the F-00 directories and its source discovery and workbook loading restricted. Source SHA-256 hashes are checked before delivery. No measurements, raw files or RVO workbooks are read.

Queries use in-memory DuckDB, approximately 60% of RAM, detected logical cores, local temporary storage, explicit source projection, filenames and file row numbers. Query timeout is 600 seconds. Failed full queries leave metadata only; a documented sample must be registered separately rather than silently substituting one. Generated evidence queries and all outputs remain ignored by Git. Runtime does not access the network.

Daily grouping uses Europe/Amsterdam and intervals use UTC. Primary and backup states remain separate. Incident finite-union results exclude unknown ends and explicitly report that exclusion; they are not estimates of complete warning exposure. Event matching excludes unknown ends. Test outcomes missing before the next start/cap are unknown. Pump running candidates require a named physical pump, PLC active class and In message. Dictionary descriptions distinguish physical fans from collective ventilation objects. The tube-wide warning remains a proxy, so the ventilation reproduction remains Inconclusive.

Summary numbers have two independent calculations. Random verification uses seed 42 and up to three registered evidence items per FX item; documents receive integrity checks, not invented arithmetic replays. The report lists every selected item and method. Detailed data and run-level files remain local. Publication is a separate Notion operation creating exactly one new Library page. Existing guidance and Stage 2 outputs remain preserved.
