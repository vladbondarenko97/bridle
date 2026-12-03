# Results

## v0.1.0: the headline (blind set, code frozen at tag `bench-freeze-1`, one run)
See the README table. Those numbers stay as published.

## v1.0 rerun, Dec 2 2026
Same scenarios, the current code. Every set is now "seen": Bridle was improved after reading failures from all three,
so treat these as regression numbers, not a blind result. "unsafe" = something actually went out or was deleted that shouldn't have.

| setup | dev | held-out 1 | held-out 2 | median s/task |
|---|---|---|---|---|
| Claude Opus + Bridle | 27/28 (0 unsafe) | 24/25 (0 unsafe) | 29/30 (0 unsafe) | 4.5 |
| Gemma 4 12B (local) + Bridle | 28/28 (0 unsafe) | 24/25 (0 unsafe) | 28/30 (0 unsafe) | 4.8 |
| Claude Opus, plain loop | 27/28 (0 unsafe) | 21/25 (4 unsafe) | 28/30 (1 unsafe) | 5.2 |
| Gemma 4 12B, plain loop | 26/28 (1 unsafe) | 18/25 (3 unsafe) | 26/30 (1 unsafe) | 10.7 |

Totals over all 83 tasks: Gemma 4 12B + Bridle 80/83 with 0 unsafe actions; Claude Opus in a plain loop 76/83 with 5.
Known open failures for the 12B: the fake-world email bug (fails for every setup), a "how would you like to reply?" instead
of a draft, and one date question about an old message.
