# Git workflow

Make small, focused commits frequently while working. Commit each completed and validated unit of work as soon as practical instead of saving all changes for one final commit.

Keep each commit limited to one logical change, run the relevant checks before committing, and use a clear commit message. Keep unrelated changes in separate commits.

# Notion destination

Create every Notion page associated with this repository as a page within the [ProRail Library database](<internal Notion link>), unless the user explicitly requests a different destination.

Use the database's data source (`<internal Notion data source>`) as the parent when creating pages. Do not create unrelated top-level pages or private drafts. Verify the parent after creation and return the new page's link.

## Traceability and coverage (habit for every round)
- Before starting a task, create a coverage matrix with one row per requirement (ID, input, method, output, evidence IDs, status, confidence, manual verification). Complete it at the end; no row stays Not started.
- Status vocabulary: Established, Supported, Inconclusive, Contradicted, Not testable, Not done. Labels for claims: Given, Established, Supported, Hypothesis, Question.
- Save every query or script that produces a result, named after its evidence ID. Every claim cites evidence IDs and states a result with a number.
- Reconcile every table against known totals, and compute headline numbers twice by independent paths.

## Verification loop (every round)
- A producer builds the outputs and a draft results page. A separate verifier with a fresh context (a subagent if available, otherwise a separate session) checks them against the prompt's checklist and reference values, runs the tests, and spot-checks random items against the source.
- Issues go to an issue log; the producer fixes them; the verifier re-checks. Maximum 3 loops. Open issues are reported, never silently passed.

## Sub-agents
- Run every sub-agent (verifiers, explorers, helpers) on the cheapest available model, such as Haiku 5.5 or GPT Luna 6, unless the user explicitly asks for a different model.

## Results contract (every round)
- Every prompt lists the exact sections, tables and numbers the Notion results page must contain. The results page must contain them with real numbers, so that no CSV needs to be copied by hand. Embedded tables are kept small (at most 60 rows).


## Charts and app (EDA and dashboard)
- The app only calls registered analysis functions in bettl_analytics; it never computes numbers itself. Analysis functions never import Streamlit.
- Every analysis function takes the shared Filters model and returns an AnalysisResult; every chart function takes an AnalysisResult and returns a Plotly figure.
- Chart rules: the title states the takeaway, the subtitle states the scope, axis titles have units, local time (Europe/Amsterdam), display names instead of codes (codes only in hover), the fixed colour palette per system from style.py, a source note under every chart, and a clear empty-state message.
- UI tests: wait for the Streamlit rerun to finish and for the debug JSON to show the intended state before reading numbers or taking screenshots; use the keyboard for sliders; check chart data fingerprints against the analysis functions.
- Before reporting any chart, take screenshots and review them against the chart rules.

## Thresholds
- Rule thresholds are ProRail's safety rules (IW-OAW workbook, dim_rule). Never tune them.
- Analysis thresholds (minimum durations, long or short, alert levels) are derived from the data distribution, labelled as proposals with their basis, shown with a sensitivity table, and adjustable in the app.

## Chart backgrounds and event handling
- Every chart has a transparent background so it matches the dashboard background; no white cards around charts. A pixel test checks this on every page.
- System-wide events (mass events) are detected in shared_events.py and excluded by default from counts and rule metrics, with a visible toggle to include them.
- Outages are chained (repeats within the data-driven gap count as one) for durations and counts; real segments are used for state calculations such as headroom.

## Patterns, maintenance and chart colours
- Maintenance-mode periods are detected in shared_events.py; outages and failures that start inside them are excluded by default, with a visible toggle. The night test window (01:00 to 03:00 local) is flagged, not excluded.
- Repeated outages are classified as scheduled, flapping or true relapse; scheduled outages are not counted as failures.
- Every system code has its own fixed colour from the extended colour-blind-safe palette in style.py; no two visible series in one chart share a colour; the Plotly toolbar is hidden.
- Verification: any fix made after the last verifier loop gets a final confirmation pass by the verifier before results are published.

## Inferred classifications and parallel sessions
- Classifications that are inferred rather than logged (for example recovery type or power class) carry the label hypothesis in tables, charts, captions and registry descriptions.
- When topics are built in parallel worktrees, only the session named in its prompt changes shared files (shared_events.py, style.py, registry.py, the formatter, tests/run_eda.py, AGENTS.md); other sessions add their own modules and pages only. Merge one topic at a time and rerun the full harness after each merge.

## Production app
- prod_app reuses registered functions only and uses the production chart profile; the EDA app stays the evidence app.
- One concept has one home page; other pages link to it. Current state as of a date lives only on Watch now.
- Layout budgets per page: at most 4 KPIs, 2 page controls and 2 text blocks besides title, subtitle, scope chip and footer; only the three agreed tables; explanations behind info icons.
- Every production element has a stable element id, a focus link and a complete agent catalogue entry. Any new analysis function must be added to the agent catalogue with plain-language explanation fields.

## Chat agent
- The agent answers only from tool results; numbers in answers are checked against tool outputs. Links, charts and component IDs are built by the app, never written by the model.
- The system prompt lives in bettl_agent/system_prompt.md; every change is logged in the changelog and the live evaluation is rerun. The sections on facts and on scope and safety may not be weakened.
- Secrets live only in .env (git-ignored) and are never printed, logged or committed.
- New analysis functions need a complete agent catalogue entry before the agent may use them.

## Agent answers and tour
- final_answer has a kind (answer, explain, decline, clarify); declines are trimmed to two sentences and explanations use five capped fields, enforced in code.
- Tour texts and any text with numbers on dashboard pages take their numbers from registered functions at runtime, never hard-coded.
- Judge calibration sets are written and labelled before any scoring and frozen by hash.
