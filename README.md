# BETTL tunnel asset intelligence

A dashboard and chat assistant for the railway tunnel at Best (BETTL), built for the ProRail Data Challenge 2026. It turns
five months of tunnel sensor readings, equipment states and the fault logbook (8 June to 27 October 2026) into answers
for asset managers. It shows what needs attention today, why safety warnings happened, how much safety margin was left,
which standby assets are overdue for a test run, how well the train detectors work, and how the tunnel recovered from a
power loss. Every number on the dashboard and in the assistant's answers comes from one set of tested analysis functions.

**Live app:** `<live URL, added after deployment>`
**Access code:** `<access code, added after deployment>`

The app sleeps after 12 hours without visitors. The first visit after that wakes it up, which takes a few minutes.

## Demo

[![Demo: Watch now, the Component page and the chat assistant (1 min 46 s)](docs/media/demo-flow-poster.png)](docs/media/demo-flow.mp4)

**[Watch the full demo (MP4, 1 min 46 s)](docs/media/demo-flow.mp4):** start on Watch now, open the longest open item
(tube 1 fan 14), ask the assistant to explain its timeline, click a follow-up question, then ask a question in Dutch.

| Watch now | Train detection | Event replay |
| --- | --- | --- |
| [![What needs attention today](docs/media/watch-now.gif)](docs/media/watch-now.mp4) | [![Detection reliability heatmap](docs/media/train-detection.gif)](docs/media/train-detection.mp4) | [![15 July power loss, minute by minute](docs/media/event-replay.gif)](docs/media/event-replay.mp4) |
| The open items, longest first | The weakest detector in the heatmap | The 15 July power loss, minute by minute |

The clips were recorded on 2 December 2026 from `dev` (commit `2fd7bea`) with a scripted browser. The assistant's answers
in the full demo are replayed from a live run. The round 12 fixes came later: the assistant now reads the selected
component and the card numbers, so its wording in the current version differs a little from the recording. Click a
preview to open the full-resolution MP4.

## Main findings

The numbers below are the ones the dashboard's guided tour shows. The tour computes them from the analysis functions.

- One system, public address and alarm, caused 96.1% of all warning hours.
- Tube 1 fan 14 was out of service for 144.3 days without any warning.
- At the end of the period, the standby drainage pumps had not run for 143 days, and the fire pumps had not had a counted run for
  142 days (their 16 July runs were shorter than the 60-second minimum).
- All 5 train detectors whose fault reporting was switched off show real problems: missed trains or false detections.
- On 15 July, 180 components went out after a power loss. Everything was back after 17.9 hours.

## Screenshots

| Watch now | Event replay | Ask |
| --- | --- | --- |
| ![Watch now page](docs/img/watch_now.png) | ![Event replay page](docs/img/event_replay.png) | ![Ask page](docs/img/ask.png) |

## Architecture

```mermaid
flowchart LR
    raw["Challenge data<br/>(parquet, logbook,<br/>IW-OAW workbook)"] --> foundation["foundation/<br/>build scripts"]
    foundation --> db[("bettl.duckdb<br/>read-only")]
    db --> analytics["bettl_analytics/<br/>122 registered functions<br/>+ chart builders"]
    analytics --> eda["eda_app/<br/>evidence app"]
    analytics --> prod["prod_app/<br/>production dashboard"]
    analytics --> agent["bettl_agent/<br/>chat agent (7 tools)"]
    agent --> prod
    db --> deploy["deploy/<br/>serving database<br/>+ package"]
    deploy --> cloud["Streamlit Community Cloud"]
```

The design rule is one source of truth: the apps and the agent never compute numbers themselves. They call registered
analysis functions, which take one shared `Filters` model and return an `AnalysisResult`. Chart functions take an
`AnalysisResult` and return a Plotly figure.

| Part | Folder | What it does |
| --- | --- | --- |
| Profiling | `profile_scripts/` | Read-only profiling of the raw delivery: inventory, schema, coverage, linkage between logbook and measurements. Writes `profile_output/` |
| Foundation | `foundation/` | Builds one DuckDB database from the raw challenge files: cleaned measurements, equipment states, episodes, the fault logbook and ProRail's safety rules (IW-OAW). Every check has a saved SQL file in `foundation/sql/` named after its evidence ID |
| Analytics layer | `bettl_analytics/` | Registered analysis functions, the `Filters` and `AnalysisResult` models, chart builders, the fixed colour palette and the agent catalogue |
| Evidence app | `eda_app/` | The exploratory dashboard used to build and verify every analysis (8 topic pages, debug JSON for tests) |
| Production app | `prod_app/` | The 11-page dashboard, the guided tour and the access code gate. It only calls registered functions |
| Chat agent | `bettl_agent/` | A Claude-based assistant on the Ask page. It answers only from analysis tool results, checks its numbers against them, and links each answer back to the dashboard |
| Serving package | `deploy/` | Builds a slim read-only copy of the database for the cloud and proves it gives the same answers as the full one |
| Reports | `reports/` | Builders for the per-round results pages (Notion-ready markdown) |
| Tests | `tests/`, `foundation/tests/` | Unit tests, Playwright browser tests and the round harnesses |

### Data foundation

`foundation/src/build.py` (F1) builds the event model from the equipment state files and the logbook,
`f1_patch.py` applies the F1 patches (object classes, plain-English display names) and `f2_build.py` (F2) pivots the
five monthly measurement files into minute tables. The result is `foundation_output/bettl.duckdb` with:

- dimensions: `dim_object`, `dim_system`, `dim_signal`, `dim_rule` (the 50 IW-OAW workbook rules), `dim_calendar`, `dim_label`;
- facts: `fact_event`, `fact_episode` (state periods such as outages and runs), `fact_incident`, `fact_test_run`,
  `fact_measurement`, `link_incident_driver`;
- daily aggregates and the `measurement_window` macros for minute windows around any moment.

Timestamps are stored as UTC instants; grouping and display use local time (Europe/Amsterdam). The full data dictionary,
with the meaning of every column, is in [foundation/README.md](foundation/README.md).

### Analytics layer (`bettl_analytics/`)

| Module | Role |
| --- | --- |
| `filters.py` | `Filters`: date range, commissioning period, location (`all`, `T.00`, `T.10`, `T.20`, `T.81`, `T.95`), minimum duration and a selected id. Frozen, validated, and round-trips to URL parameters |
| `registry.py` | `@register(id=..., question=..., when_to_use=..., how_to_read=..., outputs=...)` adds a function with a typed parameter schema (pydantic). `run_analysis(id, filters, **params)` validates, runs and caches it in memory |
| `result.py` | `AnalysisResult`: `data` rows, `columns` with labels and units, `headline` metrics, `n`, `caveats`, `provenance` and a `chart_hint`. Always JSON-safe |
| `queries/` | The analysis functions, one module per topic (below) plus `shared_events.py` and `production.py` |
| `charts/` | Plotly builders per topic, with an EDA profile and a production profile |
| `style.py`, `format.py`, `labels.py` | Fixed colour-blind-safe colour per system code, local-time formatting, display names instead of codes |
| `cache.py` | Disk cache for heavy queries, keyed by the database file, the module source and the arguments |
| `catalog/` | Plain-language entries for every production element and every registered function, used by the info icons and the agent |

| Topic | Module | Question | Functions |
| --- | --- | --- | --- |
| A | `topic_a.py` | What caused warnings, and how long did they last? | 12 |
| B | `topic_b.py` | Which outages were silent, and how close did safety rules come to firing (headroom)? | 16 |
| C | `topic_c.py` | What fails most, does it matter, and where should maintenance look first? | 14 |
| D | `topic_d.py` | How hard do the pumps work, and are standby assets exercised? | 13 |
| E | `topic_e.py` | How healthy are the 32 jet fans? | 14 |
| F | `topic_f.py` | What happened minute by minute during a system-wide event? | 11 |
| G | `topic_g.py` | How far can the data and the monitoring be trusted? | 15 |
| H | `topic_h.py` | How reliably does each train detector see passing trains? | 13 |
| Shared | `shared_events.py` | System-wide (mass) events, maintenance periods, outage chains, relapses | 8 |
| Production | `production.py` | Watch now and the Component page | 6 |

Two kinds of thresholds are kept apart. Rule thresholds are ProRail's safety rules from the IW-OAW workbook and are never
tuned. Analysis thresholds (minimum durations, alert levels, chaining gaps) are derived from the data distribution,
labelled as proposals with their basis, and adjustable in the app. System-wide events and maintenance periods are
excluded from counts by default, with a visible toggle to include them. Classifications that are inferred rather than
logged carry the label "hypothesis".

### Production dashboard (`prod_app/`)

| Group | Page | Question |
| --- | --- | --- |
| Now | Watch now | What needs attention today? |
| Explain | Warnings | What caused warnings and how long did they last? |
| Explain | Safety margin | How close did safety rules come to firing, and what was silently out? |
| Explain | Standby assets | Are rarely-running assets still exercised and healthy? |
| Explain | Train detection | Which detectors miss trains? |
| Explain | Event replay | What happened during a system-wide event? |
| Explain | Failures and priorities | What fails, does it matter, and where to look first? |
| Explain | Data health | How far can the data be trusted? |
| Investigate | Component | Everything about one component |
| Ask | Ask | Ask a question about the tunnel data |
| About | Methods | How are the numbers made? |

- `prod_app/components/layout.py` is the page frame. Every KPI, chart and table has a stable element id (for example
  `P5-C1`), an info icon with the catalogue explanation and an Ask icon that opens the assistant with that element as context.
- Filters, page controls and the focused element live in the URL, so every view is a shareable deep link. `?focus=<id>`
  scrolls to and outlines an element. `?debug=1` adds a hidden JSON block with the page state, which the browser tests read.
- The guided tour (`tour.yaml`, `tour.py`) has 6 steps. Its numbers are filled in at runtime from registered functions.
- `components/access.py` adds an access code gate when `BETTL_ACCESS_CODE` is set (the deployed app only).
- `serve.py` warms the DuckDB connection and the caches for the default views, starts Streamlit in the same process and
  then opens every page once in a headless browser so the first real visit is fast.

### Chat agent (`bettl_agent/`)

One turn is: context block, then the model with tools (at most 5 tool calls), then `final_answer`, then a grounding check.

- **Tools** (`tools.py`): `search_catalog` (BM25 over the catalogue, with Dutch and English synonyms), `find_component`,
  `run_analysis`, `explain_element`, `get_definition`, `get_followup_candidates` and `final_answer`. The full
  `AnalysisResult` stays on the server; the model receives a compact version.
- **Answers** have a kind: answer, explain, decline or clarify. Chart explanations have five capped parts (what you see,
  how to read it, what stands out, what it means, caveat). Declines are trimmed to two sentences in code.
- **Grounding** (`grounding.py`): every number, percentage, duration, date and time in an answer must appear in this
  turn's tool outputs, the context block or the stated facts, within rounding tolerance and unit conversions.
- **Links and charts** (`links.py`, `visuals.py`) are built by the app from result ids, never written by the model:
  "Open in dashboard", "Closest dashboard view", "Open component" and a CSV download.
- **Limits and cost** (`limits.py`, `spend.py`): tool calls per turn, questions per session and per minute, a daily
  budget and a spending ledger with a hard cap for live runs.
- **System prompt**: `system_prompt.md`, with every change logged in `system_prompt_changelog.md`.
- **Model**: `claude-sonnet-5-5` by default (`ANTHROPIC_MODEL`), adaptive thinking at low effort.
- **Evaluation** (`evaluation/`): 50 questions in `questions.yaml`, a live harness with repeats, an LLM judge with a
  frozen calibration set, end-to-end browser runs and a report.
- `client.py` also has a `FakeClient` that replays scripted tool plans, so the Ask page can be tested without the API.

### Deployment (`deploy/`)

The cloud app runs on Streamlit Community Cloud from `prod_app/requirements.txt`. At start-up it downloads a serving
package from a private GitHub release (`deploy/fetch_data.py`, checksums verified). The package holds a slim read-only
database (only the tables and columns the functions use, minute windows instead of all minute rows) and the
precomputed caches. `deploy/equality.py` runs every dashboard, agent and tour call on the full foundation and on the
installed package and compares the results; `deploy/reductions.yaml` lists the few things the cloud version cannot do,
with the caveat text shown in the app. See [deploy/README.md](deploy/README.md).

## Run locally

The data is not part of this repository (see the data notice below), so the app cannot run from a fresh clone alone.
With the challenge data in `data/`, using Python 3.13:

```bash
python -m pip install -r requirements-eda.txt -r requirements-agent.txt
python -m playwright install chromium               # browser tests and the warm-up visit

python foundation/src/build.py                      # F1: events, episodes, logbook, rules
python foundation/src/f1_patch.py                   # F1 patches: object classes, display names
python foundation/src/f2_build.py                   # F2: minute measurement tables

python -m prod_app.serve --server.port 8610         # production app on http://127.0.0.1:8610
python -m eda_app.serve --server.port 8599          # evidence app on http://127.0.0.1:8599
```

To use the chat agent, copy `.env.example` to `.env` and add an Anthropic API key. To try the Ask page without an API
key, set `BETTL_AGENT_FAKE=tests/agent/fake_plans.json` before starting the app. To run the deployed version on top of
the serving package, copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`, fill in the values, and use
`prod_app/requirements.txt`. Both `.env` and `.streamlit/secrets.toml` are git-ignored.

### Configuration

| Variable | Where | Effect |
| --- | --- | --- |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | `.env` or secrets | Key and model for the agent. The key is never printed or logged |
| `AGENT_MAX_TOOL_CALLS`, `AGENT_MAX_SESSION_QUESTIONS`, `AGENT_MAX_PER_MINUTE`, `AGENT_DAILY_BUDGET`, `AGENT_MAX_OUTPUT_TOKENS`, `AGENT_EFFORT` | `.env` or secrets | Agent limits (defaults 5, 30, 6, 500, 1500, low) |
| `AGENT_SPEND_CAP_USD` | environment | Hard spending cap for live evaluation runs |
| `BETTL_AGENT_FAKE` | environment | Path to a plans JSON: the Ask page uses the scripted `FakeClient` |
| `BETTL_DATA_ROOT` | environment | Folder with `foundation_output/`. By default the repository, or the main checkout when run from a git worktree |
| `BETTL_DISK_CACHE` | environment | `0` turns off the disk cache |
| `BETTL_WARM_VISIT` | environment | `0` skips the headless warm-up visit in `prod_app.serve` |
| `EDA_ROUND`, `AGENT_ROUND` | environment | Output folder under `eda_output/` and `prod_output/` |
| `BETTL_DATA_RELEASE`, `BETTL_DATA_TOKEN` | secrets | Private release (`owner/repo@tag`) and token for the serving package |
| `BETTL_ACCESS_CODE` | secrets | Turns on the access code gate |

## Tests

Each harness starts its own app on a fixed port and writes results, a summary and screenshots to a git-ignored output
folder. Stop any app on the same port first.

| Command | Covers | Port |
| --- | --- | --- |
| `python foundation/tests/run_all.py` | Foundation checks (row counts, keys, independent recomputations) | none |
| `python tests/run_eda.py` | Analysis unit tests and evidence app browser tests | 8599 |
| `python tests/run_prod.py` | Agent catalogue build, production unit tests, browser tests, layout budgets | 8610 |
| `python tests/run_agent.py` | Agent unit tests and Ask page browser tests with the `FakeClient` (stages `offline,ui`) | 8610 |
| `AGENT_STAGES=live,e2e python tests/run_agent.py` | Live evaluation with the real model, LLM judge and end-to-end runs (costs money, capped) | 8610 |
| `python tests/run_serving.py` | Serving database: unit tests, equality with the full foundation, budgets, smoke test | 8620 |

Browser tests wait for each Streamlit rerun to finish and for the debug JSON to show the intended state before they read
numbers or take screenshots. Chart tests compare the plotted data with the analysis function's output. A pixel test
checks that every chart has a transparent background.

## How the work is organised

The repository was built in rounds, each with a written prompt, a coverage matrix, saved evidence scripts named after
their evidence ID, a separate verifier and a results page. The working rules (traceability, thresholds, chart rules, the
agent's safety sections, secrets) are in [AGENTS.md](AGENTS.md); the chart style is in
[docs/style_guide.md](docs/style_guide.md).

## Data notice

ProRail and WCM provided the data for the ProRail Data Challenge 2026. It is **not included** in this repository and may
only be used for the challenge. The app reads a processed copy from a private location. Screenshots and recordings show
only what the dashboard shows.

## Licence

The code is released under the MIT licence (see [LICENSE](LICENSE)). The licence covers the code only, not the data.
