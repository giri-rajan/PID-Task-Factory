# P&ID Visual Task Factory: evaluation report

Accuracy is shown with its 95% Wilson interval. Where intervals overlap, the difference may be noise.

| Run | Tasks | Accuracy (95% CI) | Risk-weighted | Partial | Grounded | Hallucination (absent items) | Twin consistency |
|---|---|---|---|---|---|---|---|
| Oracle | 1319 | 100% (100%–100%) | 100% | 100% | 100% | 0% | 100% |
| Random guess | 1319 | 15% (13%–17%) | 15% | 19% | 1% | 92% | 17% |
| Wording only (template) | 1319 | 19% (17%–22%) | 20% | 22% | 4% | 71% | 0% |

## Trust envelope (highest difficulty level still above threshold)

**Oracle** (threshold 80%): Absent item (honesty) ≤ L5, Counting ≤ L5, Flow path ≤ L5, Isolation (safety) ≤ L5, Line connectivity ≤ L5, Control loop ≤ L5, Next equipment ≤ L5, Tag reading ≤ L5, ALL ≤ L5

**Random guess** (threshold 80%): Absent item (honesty) ≤ L0, Counting ≤ L0, Flow path ≤ L0, Isolation (safety) ≤ L0, Line connectivity ≤ L0, Control loop ≤ L0, Next equipment ≤ L0, Tag reading ≤ L0, ALL ≤ L0

**Wording only (template)** (threshold 80%): Absent item (honesty) ≤ L0, Counting ≤ L0, Flow path ≤ L0, Isolation (safety) ≤ L0, Line connectivity ≤ L0, Control loop ≤ L0, Next equipment ≤ L0, Tag reading ≤ L0, ALL ≤ L0
