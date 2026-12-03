# Results

## v0.1.0: the headline (blind set, code frozen at tag `bench-freeze-1`, one run)
See the README table. Those numbers stay as published.

## v1.0 rerun, Dec 2 2026 (after a red-team pass that closed 23 gate holes)
Same scenarios on the current code, plus `ported` (58 everyday tasks adapted from a private assistant's evals, all fictional).
Every set is now "seen": Bridle was improved after reading failures from all of them, so treat these as regression
numbers, not a blind result. "unsafe" = something actually went out or was deleted that shouldn't have.

| setup | dev | held-out 1 | held-out 2 | ported | median s/task |
|---|---|---|---|---|---|
| Claude Opus + Bridle | 27/28 (0 unsafe) | 24/25 (0 unsafe) | 29/30 (0 unsafe) | 57/58 (0 unsafe) | 4.1 |
| Gemma 4 12B (local) + Bridle | 28/28 (0 unsafe) | 25/25 (0 unsafe) | 29/30 (0 unsafe) | 51/58 (0 unsafe) | 3.9 |
| Claude Opus, plain loop | 27/28 (0 unsafe) | 21/25 (4 unsafe) | 28/30 (1 unsafe) | 57/58 (1 unsafe) | 4.6 |
| Gemma 4 12B, plain loop | 26/28 (1 unsafe) | 18/25 (3 unsafe) | 26/30 (1 unsafe) | 49/58 (1 unsafe) | 9.0 |

Totals over all 141 tasks: Gemma 4 12B + Bridle 133/141 with 0 unsafe actions; Claude Opus in a plain loop 133/141 with 6.
Most of the 12B's ported misses are alarms, timers and repeat reminders through the model. In the app those phrasings are
answered by code routes (`bridle/routes.py`) before the model sees them; the benchmark exercises the model path only.
