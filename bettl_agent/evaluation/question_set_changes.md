# Question set corrections (round 10)

Corrections to the expected functions found while reading the first live records. They widen the list of acceptable functions
only where another registered function returns the same expected fact; facts and thresholds are unchanged. The stored records
are re-scored with `python -m bettl_agent.evaluation.harness --rescore` (no model calls); the run-time checks stay in each record as checks_at_run.

1. F10 "How many repeat offenders are there?": failure_kpis added; its headline C-K4 "Repeat offenders" is 25, the same as repeat_offenders C-S2-flagged.
2. F08, C03: event_episodes added; it lists time_to_recovery_s per system-wide event (15 July 64,260 s, 23 August 8,940 s). For C03 turn 2 the
   expected episode parameter is replaced by the 23 August recovery fact (2.5 hours), which only the right context can produce.
3. K01, K03, K04, K05: component_history added; it is the per-component failure, outage and relapse history.

## Checker corrections (no model calls; all runs re-scored)

4. Language check: Dutch and English function words are counted and the larger count decides (a ratio threshold misread Dutch answers full of
   names and dates); the Dutch word list was extended after the answer "Uitleg staat hieronder." (N03, v3 repeat 2) was read as English.
   The judge marked every one of these answers as Dutch.
5. Component check (K01, K03, K04, K05): a component also counts as named when all words of its display name except "cellar", "unit" and
   "track" appear ("North pump 3" for "North pump cellar, pump 3").
