# P&ID Visual Task Factory: evaluation report

Accuracy is shown with its 95% Wilson interval. Where intervals overlap, the difference may be noise.

| Run | Tasks | Accuracy (95% CI) | Risk-weighted | Partial | Grounded | Hallucination (absent items) | Twin consistency |
|---|---|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 3190 | 60% (58%–62%) | 58% | 69% | 60% | 78% | 12% |
| Oracle | 3190 | 100% (100%–100%) | 100% | 100% | 100% | 0% | 100% |
| Random guess | 3190 | 16% (15%–18%) | 16% | 19% | 1% | 88% | 21% |
| Wording only (template) | 3190 | 20% (19%–22%) | 20% | 23% | 3% | 74% | 0% |

## Confidence

Stated confidence is what the model writes in its reply. Token probability is the probability it gave to the tokens of its answer. AUROC is the chance that a random right answer gets more confidence than a random wrong one (0.5 means no signal).

| Run | Stated conf. = 1.0 | Stated: confident & wrong | Token prob.: AUROC | Token prob.: ECE | Token prob. ≥ 0.8 & wrong |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 100% | 40% | 0.7843 | 0.2737 | 23% |

**Finding:** stated confidence was 1.0 on at least 99% of answers for gpt-4.1-mini, high detail, so stated confidence carries no information and a calibration score built on it is meaningless. Use token probability instead.

## Answer habits

| Run | Says "no" | Truth is "no" | Yes/no bias | Wrong kind of item | Invented tag |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 57% | 50% | +7% | 8% | 0% |

Wrong kind: a tag answer that names an item of the wrong class, such as a valve or an instrument when equipment was asked for. Invented tag: a tag that is not on the drawing.

## Accuracy by text size the model actually sees

The API shrinks large images before the model sees them (high detail: short side to 768 px). These bins use the tag text height after that resizing.

| Run | 0-4 | 4-6 | 6-8 | 8-10 | 10-12 | 12-16 | 16+ px |
|---|---|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | - | 53% (n=104) | 55% (n=429) | 63% (n=388) | 58% (n=48) | 61% (n=2221) | - |

## One-dial sweeps (accuracy, 95% interval, tasks per point)

**Crossing style**

| Run | hop | plain |
|---|---|---|
| gpt-4.1-mini, high detail | 70% (61%–78%) n=101 | 58% (49%–68%) n=101 |
| Oracle | 100% (96%–100%) n=101 | 100% (96%–100%) n=101 |
| Random guess | 21% (14%–30%) n=101 | 15% (9%–23%) n=101 |
| Wording only (template) | 23% (16%–32%) n=101 | 19% (12%–28%) n=101 |

**Scan noise**

| Run | 0.0 | 0.25 | 0.5 | 0.75 | 1.0 |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 59% (50%–68%) n=103 | 63% (53%–72%) n=98 | 63% (53%–72%) n=99 | 57% (47%–66%) n=98 | 57% (47%–66%) n=97 |
| Oracle | 100% (96%–100%) n=103 | 100% (96%–100%) n=98 | 100% (96%–100%) n=99 | 100% (96%–100%) n=98 | 100% (96%–100%) n=97 |
| Random guess | 20% (14%–29%) n=103 | 18% (12%–27%) n=98 | 12% (7%–20%) n=99 | 22% (15%–32%) n=98 | 19% (12%–27%) n=97 |
| Wording only (template) | 19% (13%–28%) n=103 | 19% (13%–28%) n=98 | 22% (15%–31%) n=99 | 19% (13%–28%) n=98 | 23% (15%–32%) n=97 |

**Scan resolution**

| Run | 1.0 | 0.8 | 0.6 | 0.45 | 0.35 |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 66% (57%–74%) n=109 | 53% (43%–62%) n=97 | 65% (55%–74%) n=95 | 53% (44%–63%) n=105 | 53% (43%–62%) n=104 |
| Oracle | 100% (97%–100%) n=109 | 100% (96%–100%) n=97 | 100% (96%–100%) n=95 | 100% (96%–100%) n=105 | 100% (96%–100%) n=104 |
| Random guess | 18% (12%–27%) n=109 | 15% (10%–24%) n=97 | 6% (3%–13%) n=95 | 15% (10%–23%) n=105 | 15% (10%–24%) n=104 |
| Wording only (template) | 24% (17%–33%) n=109 | 18% (11%–26%) n=97 | 16% (10%–24%) n=95 | 22% (15%–31%) n=105 | 22% (15%–31%) n=104 |

**Skew (degrees)**

| Run | 0.0 | 0.5 | 1.0 | 2.0 | 3.0 |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 65% (56%–73%) n=114 | 59% (49%–68%) n=104 | 65% (55%–74%) n=103 | 64% (54%–72%) n=102 | 53% (44%–62%) n=107 |
| Oracle | 100% (97%–100%) n=114 | 100% (96%–100%) n=104 | 100% (96%–100%) n=103 | 100% (96%–100%) n=102 | 100% (97%–100%) n=107 |
| Random guess | 14% (9%–22%) n=114 | 12% (7%–19%) n=104 | 17% (11%–26%) n=103 | 11% (6%–18%) n=102 | 17% (11%–25%) n=107 |
| Wording only (template) | 23% (16%–31%) n=114 | 19% (13%–28%) n=104 | 19% (13%–28%) n=103 | 22% (15%–30%) n=102 | 21% (14%–29%) n=107 |

**Process lines**

| Run | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 64% (53%–73%) n=91 | 55% (45%–64%) n=99 | 61% (51%–70%) n=100 | 57% (47%–66%) n=111 | 51% (42%–60%) n=111 |
| Oracle | 100% (96%–100%) n=91 | 100% (96%–100%) n=99 | 100% (96%–100%) n=100 | 100% (97%–100%) n=111 | 100% (97%–100%) n=111 |
| Random guess | 15% (9%–24%) n=91 | 16% (10%–25%) n=99 | 19% (13%–28%) n=100 | 17% (11%–25%) n=111 | 20% (13%–28%) n=111 |
| Wording only (template) | 21% (14%–30%) n=91 | 22% (15%–31%) n=99 | 15% (9%–23%) n=100 | 22% (15%–30%) n=111 | 19% (13%–27%) n=111 |

**Tag text size (px)**

| Run | 18 | 15 | 12 | 10 | 8 |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 58% (48%–67%) n=107 | 60% (50%–69%) n=98 | 59% (49%–68%) n=98 | 67% (57%–76%) n=95 | 59% (49%–68%) n=102 |
| Oracle | 100% (97%–100%) n=107 | 100% (96%–100%) n=98 | 100% (96%–100%) n=98 | 100% (96%–100%) n=95 | 100% (96%–100%) n=102 |
| Random guess | 16% (10%–24%) n=107 | 18% (12%–27%) n=98 | 13% (8%–21%) n=98 | 21% (14%–30%) n=95 | 16% (10%–24%) n=102 |
| Wording only (template) | 20% (13%–28%) n=107 | 20% (14%–29%) n=98 | 18% (12%–27%) n=98 | 22% (15%–31%) n=95 | 22% (15%–30%) n=102 |

**Transfer lines**

| Run | 0 | 1 | 2 | 4 | 6 |
|---|---|---|---|---|---|
| gpt-4.1-mini, high detail | 70% (59%–79%) n=80 | 60% (50%–69%) n=95 | 64% (53%–73%) n=91 | 63% (53%–73%) n=87 | 58% (48%–68%) n=88 |
| Oracle | 100% (95%–100%) n=80 | 100% (96%–100%) n=95 | 100% (96%–100%) n=91 | 100% (96%–100%) n=87 | 100% (96%–100%) n=88 |
| Random guess | 10% (5%–19%) n=80 | 19% (12%–28%) n=95 | 14% (9%–23%) n=91 | 20% (13%–29%) n=87 | 15% (9%–24%) n=88 |
| Wording only (template) | 15% (9%–24%) n=80 | 19% (12%–28%) n=95 | 20% (13%–29%) n=91 | 20% (13%–29%) n=87 | 20% (13%–30%) n=88 |
