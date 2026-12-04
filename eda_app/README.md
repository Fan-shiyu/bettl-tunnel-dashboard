# Local BETTL exploration app

Use the same Python environment as the foundation. From the repository root:

```powershell
python -m pip install -r requirements-eda.txt
python -m playwright install chromium
python -m streamlit run eda_app/app.py --server.address 127.0.0.1 --server.port 8599
```

Open `http://127.0.0.1:8599`. Navigate to Warnings in the sidebar. URL parameters reproduce date, location, duration, commissioning, tab, selected incident, Pareto metric and drill-down window. Add `debug=1` to expose the hidden verification JSON.

```powershell
python tests/run_eda.py
python reports/build_report.py
```

Stop the app before running the test harness. The harness starts its own server on port 8599. To keep an interactive preview open during tests, start that preview with `--server.port 8598`.

The app opens the foundation database read-only through registered analysis functions. Do not deploy it or share screenshots externally. Telemetry is disabled. Plotly assets ship locally; no network assets are requested. Generated reports and screenshots stay under `eda_output/round1/` and are not committed.

Round-one verification retains two limitations: cold browser navigation can exceed the five-second target, and the screenshot wait can miss Streamlit's Stop indicator or table placeholders. Passing automated assertions do not establish complete visual acceptance. Consult the local report and issue log before relying on screenshot evidence.
