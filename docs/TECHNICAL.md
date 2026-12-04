# P&ID Visual Task Factory: technical explanation

Innodata AI Hackathon 2026, Challenge 02 (Visual Task Factory). Generator version 0.2.0.
All numbers below come from the committed reports in `samples/` and can be regenerated with
the commands in the README.

## 1. Problem framing

Piping and Instrumentation Diagrams (P&IDs) are the drawings that process-safety work runs on:
hazard studies, management of change, and the decision of which valves to close before
maintenance. Plants hold large archives of scanned sheets and are starting to use
vision-language models to read them. Those models describe drawings fluently, but nobody can
say for which questions, and up to what drawing quality, their answers can be trusted.

Fixed benchmarks do not answer that. They leak into training data, they are hand-labelled
(so the label itself can be wrong), and many of their questions can be answered without
looking at the image. We wanted a **generator** instead: a source of fresh drawings whose
every answer is computed, with dials that make the drawing harder one factor at a time, and
a harness that reports where each model stops being reliable.

The output a plant owner gets is a **trust envelope**: "model X stays above 80% accuracy on
task Y up to difficulty level n", with 95% intervals on every number.

## 2. Pipeline

```
seed + dials -> plant graph -> rendered sheet (+ scan noise) -> questions with computed answers
                (answer key)                                  (+ mirror twins)
             -> integrity checks -> suite on disk (images, sheets.jsonl, tasks.jsonl, manifest)
             -> model harness (with and without the image) -> scorer -> report, charts, web app
```

| Stage | Module | What it does |
|---|---|---|
| Dials | `pidfactory/dials.py` | 10 named factors; 5 combined levels; 7 one-dial sweeps around level 2 |
| Plant graph | `pidfactory/plant.py` | process lines between off-page connectors, pumps with isolation valves, control stations with bypass, ISA-5.1 loops, transfer lines that cross other lines |
| Render | `pidfactory/render.py` | standard symbols, flow arrows placed clear of crossings, junction dots, jump-over hops, then resolution, noise and skew |
| Questions | `pidfactory/tasks.py` | 8 families, answers by graph search; mirror twins with one transfer line reversed |
| Suite builder | `pidfactory/factory.py` | integrity checks, de-duplication, yes/no balance, manifest |
| Harness | `pidfactory/harness.py` | Azure OpenAI (high detail, low detail, zoom tiles), oracle, random, wording-only baselines; cached, resumable |
| Scoring | `pidfactory/score.py` | accuracy with Wilson intervals, risk weighting, hallucination, token-probability confidence, answer habits, trust envelope |
| Evidence | `report.py`, `validate.py`, `samples.py`, `audit.py` | report and charts, validation log, sample sheets, human reading check |
| App | `app/`, `pidfactory/server.py` | trust board, break points, sheet viewer, twins, live generator studio |

`(seed, dials)` fully determines a sheet, its image and its answer key: the same command
gives the same suite on any machine (checked by a unit test).

## 3. Key design decisions and why

- **Graph first, picture second.** The plant graph is the answer key; the image is drawn from
  it. Every answer is a graph query (reachability, first equipment downstream, isolation
  boundary, loop membership), so no answer is hand-labelled and none can be mislabelled.
- **Verified by construction.** A sheet is rejected if a tag is not printed exactly once, a
  label overlaps another label or symbol, a flow arrow sits within 24 units of a pipe
  crossing, or its topology duplicates another sheet. An oracle that returns the computed
  answer must score 100% (it does: 1,319 / 1,319 and 3,190 / 3,190).
- **Domain-realistic structure.** Pumps get suction and discharge isolation valves; control
  valves sit in a tee–gate–CV–gate–tee station with a bypass hand valve; loops follow ISA-5.1
  (LT-203 → LIC-203 → LV-203). The bypass is what makes isolation questions hard: closing the
  two gates around a control valve does not isolate it.
- **Crossings are not connections.** Transfer lines cross other process lines on purpose;
  `line_connected` and `flow_path` test whether a model tells a crossing from a junction.
- **Mirror twins.** A twin sheet is identical except one transfer line flows the other way;
  the question text is the same and the answer flips. Only a model that reads arrows gets both.
- **Shortcut checks built in.** Every question is also asked without the image, and a
  wording-only baseline (`template`) answers from the question text alone. A large vision
  gain and a template at chance show the questions need the drawing.
- **Risk weighting.** A wrong isolation answer counts 5× a miscount, an invented answer about
  an absent item 4×.
- **Uncertainty first.** Every accuracy has a 95% Wilson interval; trust-board cells whose
  interval crosses the 80% threshold are drawn dashed.
- **Confidence from token probabilities.** gpt-4.1-mini states confidence 1.0 on every
  answer, so calibration uses the probability it put on its answer tokens (logprobs).
- **Measure what the model sees.** The API shrinks large images before the model sees them;
  text size is also reported after that resizing (`score.effective_font_px`).

## 4. Assumptions

- Synthetic sheets stand in for real ones: one drafting style, black on white, one font
  (DejaVu Sans), standard ISA-like symbols. Scan damage is simulated (noise, blur, JPEG,
  skew, down-sampling), not taken from real scans.
- Topology follows common P&ID practice but is simpler than a real plant: lines run left to
  right, no recycle loops, no vendor packages, no line numbers or specs.
- Questions are posed in English with a fixed answer format; answers are scored by exact
  match after tag normalisation (case, spaces, dashes), set F1 for valve lists.
- The API's image resizing is assumed to follow OpenAI's published rules for high detail (fit
  within 2048 × 2048, then the short side to 768 px) and low detail (512 × 512).
- 80% is used as the trust threshold; it is a parameter (`--threshold`).

## 5. Variation strategy

Every factor that can make a P&ID harder to read is a named dial:

| Dial | Range | Real-world meaning |
|---|---|---|
| rows | 2–6 | sheet density |
| transfer_lines | 0–6 | cross-connections and pipe crossings |
| tag_font_px | 18–8 | small text on large sheets |
| resolution | 1.0–0.35 | scan DPI |
| noise | 0–1 | photocopy grain, blur, JPEG artefacts |
| rotation_deg | 0–3 | skewed scan |
| crossing_style | hop / plain | drafting convention |

(plus equipment per row, control-station probability and gauge density.)

- **Levels L1–L5** turn all dials together, from a clean 2-line CAD export to a dense,
  noisy, skewed scan without hops. They give the trust envelope.
- **Sweeps** hold everything at L2 and turn one dial through 5 values, to find which factor
  breaks a model.
- **Seeds** give unlimited fresh sheets per setting; duplicate topologies are dropped with a
  Weisfeiler–Lehman graph hash.
- **Task families** vary the kind of reasoning: counting, tag reading, connectivity, flow
  direction, next equipment, control loops, isolation, and honesty about absent items.

Suites used here: levels (16 sheets per level, 106 sheets with twins, 1,319 questions) and
sweeps (6 sheets per point, 257 sheets, 3,190 questions).

## 6. Reused components

| Component | Used for |
|---|---|
| NetworkX | plant graph, reachability, Weisfeiler–Lehman hash for de-duplication |
| Pillow, NumPy | drawing, scan degradation, tiles |
| Matplotlib | report charts |
| OpenAI Python SDK | Azure OpenAI calls (JSON mode, logprobs) |
| python-dotenv | credentials from `.env` |
| DejaVu Sans font | tag text (bundled in `pidfactory/assets/`, free licence) |
| ISA-5.1 conventions | tag letters and loop numbering (a standard, not code) |

Everything else (generator, renderer, question families, scorer, report, app) was written
for this project. The web app is plain HTML, CSS and JavaScript with no dependencies.

## 7. Models and tools

| Model or tool | Role |
|---|---|
| Azure OpenAI **gpt-4.1-mini**, image detail high | main model under test (levels with and without the image, sweeps) |
| gpt-4.1-mini, image detail low | cheaper setting, L4–L5 |
| gpt-4.1-mini, zoom tiles (drawing + 4 enlarged quarters) | tests whether resizing limits reading, L4–L5 |
| Oracle, random, wording-only template | baselines |
| **Claude Code (Anthropic Claude)** | AI coding assistant used throughout to write and review code, tests and documentation |
| Python 3.11 / 3.12, unittest | runtime and tests |

All model calls use temperature 0, JSON output, and `logprobs` for answer-token probability.

## 8. Manual interventions and failed runs

1. **Pilot run (335 questions, generator 0.1).** First gpt-4.1-mini results; used in an early
   deck. Superseded by the runs below.
2. **Simulated models.** Two fake models were used to build the web app before real results
   existed; they were always labelled Simulated and were deleted before any real run.
3. **Stale report.** A sweeps report was scored while its run was still going (some sweep
   values missing). Reports are now regenerated only after runs finish.
4. **Rate limiting.** The Azure deployment is quota-limited; about 5% of calls failed after
   six retries. The harness caches successes and re-running retries only failures; every
   reported run ends with 0 errors.
5. **Generator 0.1 runs discarded.** Full 4× runs on generator 0.1 (1,328 + 3,230 questions,
   three setups) were stopped and discarded when the two defects in section 9 were found;
   everything was regenerated with 0.2.0 and re-run.
6. **Scope cuts for quota.** Zoom tiles cost about 5× the tokens; tiles and low detail were
   run on L4–L5 only, where the text is small enough to test them.
7. **Arrow fallback.** The first version of the arrow fix (24 units from every junction dot)
   left 797 short pipe stubs without a flow arrow. A fallback (16 units from a dot, never
   from a crossing) brought that to 49, close to the 25 of the old rule.
8. **Trust envelope bugs.** The envelope first showed L0 for sweeps (which have no levels)
   and later "≤ L5" for runs that skipped L1–L3; both now report no envelope.

## 9. A task that did not behave as expected

Two defects in our own benchmark, both found by measuring it rather than by looking at model
scores. Full tables: `samples/VALIDATION.md`.

**Flow arrows sat on pipe crossings.** Each pipe's flow arrow was drawn at the middle of its
longest segment. Rows share slot widths, and transfer lines are placed at the centre of a
gap, so the two points coincided. On sheets drawn without hops (L4–L5) an arrowhead on a
crossing looks like a junction dot, which is exactly what `line_connected` and `flow_path`
ask about.

| | Old rule | New rule |
|---|---|---|
| Crossings with an arrowhead within 12 units (levels) | 171 of 172 | 0 of 172 |
| Crossings with an arrowhead within 12 units (sweeps) | 131 of 131 | 0 of 131 |
| Sheets the new integrity check rejects (levels / sweeps) | 52 of 80 / 115 of 192 | 0 / 0 |

Fix: arrows are placed by search (longest segment first; 50%, 30%, 70%, 20%, 80% along it;
at least 24 units from every crossing), a new check `arrow_near_crossing` rejects any
violation, and a unit test checks every crossing.

**Question wording gave away ABSENT.** Two wordings were used only for items not on the
drawing ("which equipment item does pump X discharge into first?" and the next-equipment
question without the "(tag starting P-, T-, V- or E-)" hint the real one had). A model could
answer ABSENT from the text alone. We added a `template` baseline that sees only the
question text and answers ABSENT to those wordings.

| | Generator 0.1 | Generator 0.2 |
|---|---|---|
| Wordings used only for absent items | 2 of 4 | 0 of 4 |
| Template accuracy on absent-item questions (levels) | 50.6% | 29.4% |
| Template accuracy on absent-item questions (sweeps) | 52.3% | 26.0% |

Fix: present and absent versions share one wording each (the pump-discharge question is now
also asked about real pumps), phantom controllers take a prefix used on that sheet, and a
unit test checks that every wording that can have the answer ABSENT also occurs with a
present item. On 0.2 the template scores no more than each wording's ABSENT share.

## 10. Results, limitations and next steps

**Results (gpt-4.1-mini, levels, 1,319 questions).** Accuracy 55% (95% CI 52–57%), falling
from 73% (67–79%) at L1 to 28% (23–34%) at L5; 12% without the image (vision gain +43
points); random 15%, wording-only 19%. It gives an invented answer to 80% of questions about
items that are not on the drawing, gets 38% of isolation questions right, and answers both
mirror twins correctly in 17% of pairs (random: 17%). Its stated confidence is 1.0 on every
answer; its answer-token probability does separate right from wrong (AUROC 0.83). It answers
"no" on 63% of yes/no questions where the truth is 50%. Trust envelope at 80%: only tag
reading and control loops hold, up to L4.

At L4–L5, low image detail scores 19% / 16%, the level of random guessing (15% / 16%): at
low detail the text is about 2–3.5 px high. Zoom tiles (the drawing plus four enlarged
quarters, which lift L4 tag text from about 6 px to 10 px after resizing) score 53% at L4 and
29% at L5, against 54% and 28% for high detail: no gain. Tag reading alone rose from 88% to
100% (L4) and 25% to 34% (L5), within the noise of about 32 questions per cell; flow,
isolation and absent-item questions did not improve, so small text is not what limits them.

**Limitations.**
- Synthetic sheets only, in one drawing style and one font; real scans have stamps,
  handwriting, revision clouds and far more symbols.
- One model family: only gpt-4.1-mini was available on our Azure resource (three settings
  of it are compared).
- Per-cell sample sizes are modest: 24–68 questions per family and level (most about 30),
  so a cell's 95% interval is often ±15–20 points. Single-dial sweeps (~100 questions per point) are
  mostly flat within their intervals; the combined levels show the clear drop.
- After the API's resizing, L5 tag text is about 4.5–5.5 px high. Without a human check at
  that size, "the model fails at L5" cannot be fully separated from "L5 is unreadable";
  `python -m pidfactory audit` produces that check.
- At L1 there are no line-connectivity questions: with no transfer lines every pair of
  lines is unconnected, and those single-class questions are dropped to keep yes/no balanced.

**Next steps.** More models (other Azure deployments need no code change); a human reading
check per level; real scanned sheets for a style-transfer check; recycle loops and multi-sheet
references; and using the generator as a source of training data with the answer key as
supervision.
