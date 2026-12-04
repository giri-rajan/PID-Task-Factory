# P&ID Saathi and the Visual Task Factory: technical explanation

Generator version 0.2.0. Every product service is Google's: Gemini on Vertex AI (Live, Pro,
Flash, Gemini-TTS), ADK, Agent Engine, Gemini Enterprise, Cloud Run, Firestore, Cloud Storage,
Vertex AI Search, Google Chat, BigQuery, Cloud Logging, Cloud Scheduler, Identity Platform and
Firebase Hosting. All numbers below come from stored results in `results/` and `samples/`
and can be regenerated with the commands in the README; no model number is reported until a
Gemini run has been stored.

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
| Harness | `pidfactory/harness.py` | Gemini on Vertex AI (media resolution low / medium / high, zoom tiles; Cloud Run Jobs or local), oracle, random, wording-only baselines; cached, resumable |
| Scoring | `pidfactory/score.py` | accuracy with Wilson intervals, risk weighting, hallucination, token-probability confidence, answer habits, trust envelope |
| Evidence | `report.py`, `validate.py`, `samples.py`, `audit.py` | report and charts, validation log, sample sheets, human reading check |
| App | `app/`, `saathi/gateway.py` | trust board, break points, sheet viewer, twins, live generator studio, and the Saathi voice screens |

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
- **Confidence from token probabilities.** Stated confidence is often 1.0 on every answer, so
  calibration uses the probability the model put on its answer tokens (Gemini
  `response_logprobs`); where a model does not return log-probabilities, the harness uses
  agreement across five samples at temperature 1 instead, and says which it used.
- **Measure what the model sees.** Gemini fits each image into a media-resolution token
  budget; text size is also reported after that resizing (`score.effective_font_px`).

## 4. Assumptions

- Synthetic sheets stand in for real ones: one drafting style, black on white, one font
  (DejaVu Sans), standard ISA-like symbols. Scan damage is simulated (noise, blur, JPEG,
  skew, down-sampling), not taken from real scans.
- Topology follows common P&ID practice but is simpler than a real plant: lines run left to
  right, no recycle loops, no vendor packages, no line numbers or specs.
- Questions are posed in English with a fixed answer format; answers are scored by exact
  match after tag normalisation (case, spaces, dashes), set F1 for valve lists.
- Gemini's image handling is estimated from its media-resolution token budgets (low 280,
  medium 560, high 1120 tokens) and an assumed pixel area per token (`GEMINI_PX_PER_TOKEN`,
  default 32 × 32). This is an estimate, to be calibrated from `usage_metadata` after the first
  run.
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
| Google Gen AI SDK (`google-genai`) | Gemini on Vertex AI: JSON output, logprobs, media resolution, Live |
| Agent Development Kit (`google-adk`) | agents, function tools, live streaming (`run_live`) |
| Google Cloud client libraries | Firestore, Storage, Logging, BigQuery, Text-to-Speech, Discovery Engine |
| FastAPI, uvicorn | the gateway (HTTP and WebSockets) |
| reportlab, pypdfium2 | permit PDFs, reading uploaded PDFs |
| python-dotenv | settings from `.env` |
| DejaVu Sans font | tag text (bundled in `pidfactory/assets/`, free licence) |
| ISA-5.1 conventions | tag letters and loop numbering (a standard, not code) |

Everything else (generator, renderer, question families, scorer, report, app) was written
for this project. The web app is plain HTML, CSS and JavaScript with no dependencies.

## 7. Models and tools

| Model or tool | Role |
|---|---|
| **gemini-3.8-flash** | models under test in the benchmark; Saathi's coordinator and tool reasoning, summaries, handover rewrites |
| **gemini-3.1-pro** | models under test; the Vision agent that reads scanned drawings (`box_2d` on tiles) |
| **gemini-3.8-live** (fallback gemini-live-2.5-flash-native-audio) | Saathi's voice loop |
| **gemini-2.5-flash-tts / gemini-2.5-pro-tts** (Cloud Text-to-Speech) | spoken test items, handover audio |
| Oracle, random, wording-only template | baselines |
| **Claude Code (Anthropic Claude)** | AI coding assistant used throughout to write and review code, tests and documentation |
| Python 3.11 / 3.12, unittest | runtime and tests |

Benchmark calls use temperature 0, JSON output, and log-probabilities for answer-token probability. Model IDs are pinned in `saathi/config.py` and can be overridden by environment variables.

## 8. Manual interventions and failed runs

1. **Model runs removed.** The first model runs used another provider's API. The project is
   now Google-only, so that harness and all of its stored results were deleted; the reports
   currently hold baselines only, until the Gemini runs are stored.
2. **Simulated models.** Two fake models were used to build the web app before real results
   existed; they were always labelled Simulated and were deleted before any real run.
3. **Stale report.** A sweeps report was scored while its run was still going (some sweep
   values missing). Reports are now regenerated only after runs finish.
4. **Retries.** The harness caches successes and re-running retries only failures (HTTP 429,
   500, 503); a run is reported only when it ends with 0 errors.
5. **Generator 0.1 discarded.** Generator 0.1 runs were stopped and discarded when the two
   defects in section 9 were found; everything was regenerated with 0.2.0.
6. **Arrow fallback.** The first version of the arrow fix (24 units from every junction dot)
   left 797 short pipe stubs without a flow arrow. A fallback (16 units from a dot, never
   from a crossing) brought that to 49, close to the 25 of the old rule.
7. **Trust envelope bugs.** The envelope first showed L0 for sweeps (which have no levels)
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

## 10. P&ID Saathi: the voice workflow on top of the factory

```
tablet (PWA, Firebase Hosting) --16 kHz PCM, 40 ms chunks--> Cloud Run gateway (FastAPI)
   hold-to-talk, barge-in, latency           ADK run_live -> Gemini Live (session resumption,
   timeline, read-back card, trust badge     context compression, transcription both ways)
                                                  |  function calls
             tools: topology / isolation / trust / knowledge / actions / vision (saathi/tools)
                                                  |
       Firestore (workflows, permits, undo, log) · Cloud Storage (drawings, PDFs) · Chat (approvals)
       Cloud Logging (every call) · Vertex AI Search (SOPs) · BigQuery (evaluation) · Scheduler
```

- **The language model chooses; the graph answers.** Every topology and isolation answer is a
  NetworkX query on the drawing's graph (`Plant.from_record`), the same code that computes the
  benchmark's answer key. The model picks the tool and phrases the result; it never invents a
  path or a valve. Each answer carries a citation (sheet and tags) and lights them up.
- **Workflow as a state machine** (`saathi/workflow.py`): requested → located → boundary
  traced → rules checked → read back → draft created → approved → valves isolated → verified →
  complete, plus blocked, escalated, rejected and cancelled. State lives in Firestore, so a
  dropped connection or a shift change resumes where it stopped; a correction ("illa,
  P-101") changes one slot and re-runs only what depends on it.
- **Safety rules in code** (`saathi/safety.py`, `saathi/actions.py`): read-back and an explicit
  spoken confirm taken from the operator's own transcript; no approve tool; no completion
  without the zero reading on the named instrument; refusal outside the trust envelope;
  everything logged. Undo for 10 minutes, through the issuer after approval. Approver timeout
  after 15 minutes goes to the backup issuer (Cloud Scheduler → `/tasks/approval-sweep`).
- **Spoken tags** (`saathi/tools/parse_tag.py`): letter names and number words in English,
  Tamil and Hindi, digit by digit or as whole numbers ("P nooru onnu", "P ek sau ek"),
  scored against the drawing's tags; near misses are spelled back, never silently accepted.
- **Trust gate** (`saathi/tools/trust.py`): cells `family|level|language|noise` from the Voice
  Task Factory and `vision|level` from `extract-score`. A cell counts only with n ≥ 20 and a
  lower 95% bound ≥ 90%. Safety families outside are refused; others are answered with
  "please verify". Synthetic evidence is labelled in the app.
- **Voice Task Factory** (`voicefactory/`): the benchmark questions in five variants (English,
  Tamil, Hindi, Tanglish, Hinglish), Gemini-TTS voices and styles, plant noise at five SNR
  levels (recorded beds when present, otherwise a labelled synthetic bed), fillers, false
  starts, mid-question corrections and barge-in. The runner plays them into the gateway like a
  tablet; the scorer reports accuracy with intervals, unsafe completions, tag recognition,
  correction handling, latency (median, p95) and barge-in stop time, and writes the trust
  table and BigQuery.

## 11. Results, limitations and next steps

**Results stored today (baselines only).** On levels (1,319 questions) the oracle scores 100%
(95% CI 99.7–100%), random guessing 15.3% (13.5–17.4%) and the wording-only template 19.5%
(17.4–21.7%); on sweeps (3,190 questions) 100%, 16.2% and 20.2%. The template scores 29.4%
(levels) and 26.0% (sweeps) on absent-item questions, no more than the share of ABSENT answers
for its wordings, so the questions cannot be answered from the text alone. Gemini model
results, the Vision agent's extraction scores and the Voice Task Factory's spoken-question
results will be added here only once they are stored.

**Limitations.**
- Synthetic sheets only, in one drawing style and one font; real scans have stamps,
  handwriting, revision clouds and far more symbols.
- Per-cell sample sizes are modest: 24–68 questions per family and level (most about 30),
  so a cell's 95% interval is often ±15–20 points.
- Gemini's image handling is estimated (section 4) until calibrated.
- Spoken test items are synthetic speech until the real recordings are collected; they are
  labelled synthetic wherever they appear.
- At L1 there are no line-connectivity questions: with no transfer lines every pair of
  lines is unconnected, and those single-class questions are dropped to keep yes/no balanced.

**Next steps.** Gemini runs on levels and sweeps (Cloud Run Jobs); `extract-score` on scanned
sheets; the Voice Task Factory at full size plus 200 consented real recordings; a human reading
check per level; recycle loops and multi-sheet references.
