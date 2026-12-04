# P&ID Visual Task Factory: evaluation report

Accuracy is shown with its 95% Wilson interval. Where intervals overlap, the difference may be noise.

| Run | Tasks | Accuracy (95% CI) | Risk-weighted | Partial | Grounded | Hallucination (absent items) | Twin consistency |
|---|---|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 1319 | 55% (52%–57%) | 53% | 64% | 55% | 80% | 17% |
| gpt-4.1-mini, high detail (no image) | 1319 | 12% (10%–14%) | 16% | 12% | 10% | 0% | 0% |
| gpt-4.1-mini, low detail | 546 | 18% (15%–21%) | 16% | 23% | 16% | 100% | 0% |
| gpt-4.1-mini, zoom tiles | 546 | 41% (37%–45%) | 38% | 53% | 41% | 100% | 14% |
| Oracle | 1319 | 100% (100%–100%) | 100% | 100% | 100% | 0% | 100% |
| Random guess | 1319 | 15% (13%–17%) | 15% | 19% | 1% | 92% | 17% |
| Wording only (template) | 1319 | 19% (17%–22%) | 20% | 22% | 4% | 71% | 0% |

## Vision gain (accuracy with the drawing minus accuracy without it)

- **gpt-4.1-mini, high detail**: +43% overall

## Confidence

Stated confidence is what the model writes in its reply. Token probability is the probability it gave to the tokens of its answer. AUROC is the chance that a random right answer gets more confidence than a random wrong one (0.5 means no signal).

| Run | Stated conf. = 1.0 | Stated: confident & wrong | Token prob.: AUROC | Token prob.: ECE | Token prob. ≥ 0.8 & wrong |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 100% | 45% | 0.8267 | 0.2593 | 19% |
| gpt-4.1-mini, low detail | 100% | 82% | 0.8136 | 0.2283 | 8% |
| gpt-4.1-mini, zoom tiles | 100% | 59% | 0.7997 | 0.34 | 23% |

**Finding:** stated confidence was 1.0 on at least 99% of answers for gpt-4.1-mini, high detail, gpt-4.1-mini, low detail, gpt-4.1-mini, zoom tiles, so stated confidence carries no information and a calibration score built on it is meaningless. Use token probability instead.

## Answer habits

| Run | Says "no" | Truth is "no" | Yes/no bias | Wrong kind of item | Invented tag |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 63% | 50% | +13% | 4% | 6% |
| gpt-4.1-mini, low detail | 85% | 50% | +35% | 0% | 78% |
| gpt-4.1-mini, zoom tiles | 42% | 50% | -8% | 6% | 15% |

Wrong kind: a tag answer that names an item of the wrong class, such as a valve or an instrument when equipment was asked for. Invented tag: a tag that is not on the drawing.

## Accuracy by text size the model actually sees

The API shrinks large images before the model sees them (high detail: short side to 768 px). These bins use the tag text height after that resizing.

| Run | 0-4 | 4-6 | 6-8 | 8-10 | 10-12 | 12-16 | 16+ px |
|---|---|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | - | 42% (n=546) | - | 60% (n=288) | 59% (n=56) | 63% (n=246) | 73% (n=183) |
| gpt-4.1-mini, low detail | 18% (n=546) | - | - | - | - | - | - |
| gpt-4.1-mini, zoom tiles | - | - | 27% (n=216) | 40% (n=52) | 53% (n=278) | - | - |

## Trust envelope (highest difficulty level still above threshold)

**gpt-4.1-mini, high detail** (threshold 80%): Absent item (honesty) ≤ L0, Counting ≤ L0, Flow path ≤ L0, Isolation (safety) ≤ L0, Line connectivity ≤ L0, Control loop ≤ L4, Next equipment ≤ L1, Tag reading ≤ L4, ALL ≤ L0

**Oracle** (threshold 80%): Absent item (honesty) ≤ L5, Counting ≤ L5, Flow path ≤ L5, Isolation (safety) ≤ L5, Line connectivity ≤ L5, Control loop ≤ L5, Next equipment ≤ L5, Tag reading ≤ L5, ALL ≤ L5

**Random guess** (threshold 80%): Absent item (honesty) ≤ L0, Counting ≤ L0, Flow path ≤ L0, Isolation (safety) ≤ L0, Line connectivity ≤ L0, Control loop ≤ L0, Next equipment ≤ L0, Tag reading ≤ L0, ALL ≤ L0

**Wording only (template)** (threshold 80%): Absent item (honesty) ≤ L0, Counting ≤ L0, Flow path ≤ L0, Isolation (safety) ≤ L0, Line connectivity ≤ L0, Control loop ≤ L0, Next equipment ≤ L0, Tag reading ≤ L0, ALL ≤ L0
