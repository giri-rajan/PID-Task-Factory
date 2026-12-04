# P&ID Visual Task Factory

**Can AI be trusted to read the drawings that decide which valve to close?**

A generator of verifiable visual tasks on Piping & Instrumentation Diagrams (P&IDs), plus a
harness that measures exactly where multimodal models stop being reliable.
Built for the Innodata AI Hackathon 2026, Challenge 02 (Visual Task Factory).

**Start here:** [technical explanation](docs/TECHNICAL.md) ·
[validation log](samples/VALIDATION.md) · [levels report](samples/levels/report.md) ·
[sweeps report](samples/sweeps/report.md) · [sample sheets with every model's answers](samples/levels/sheets/)

## Why this matters

- P&IDs are a legally required basis for process safety studies (HAZOP/PHA, Management of
  Change). Incidents have been traced to drawings that did not match the plant.
- Plants hold millions of scanned legacy sheets and are turning to AI to read them as
  experienced engineers retire.
- Vision-language models describe these drawings fluently but invent or miss connections,
  misread small tags, confuse pipe crossings with junctions, and rarely say "I can't see that".
- Fixed benchmarks leak into training data and are often answerable without the image.

This factory answers the question a plant owner actually has: *up to what drawing
complexity and scan quality can I trust model X for task Y?*

## How it works

```
seed + dials ──► process graph ──► rendered P&ID ──► questions with computed answers
                 (source of truth)   (+ scan noise)     (+ mirror twins)
                                                          │
                       Azure OpenAI deployments ◄─────────┘
                                │
                       scoring ─► report: accuracy, risk-weighted score, hallucination,
                                  calibration, twin consistency, trust envelope
```

1. **Graph first.** A realistic plant is generated as a graph: pumps with suction/discharge
   isolation, control stations (tee, gate, control valve, gate, tee, with a bypass), ISA-5.1
   control loops (LT-203 → LIC-203 → LV-203), and transfer lines that cross other lines.
2. **Render.** The graph is drawn with standard symbols, flow arrows, junction dots and
   jump-over hops. Difficulty dials control density, crossings, font size, resolution, scan
   noise and skew.
3. **Ask.** Questions are generated from the graph, so every answer is computed, never
   hand-labelled.
4. **Verify by construction.** Sheets with overlapping or missing labels are rejected,
   duplicate topologies are dropped, yes/no answers are balanced, and an oracle run must
   score 100%.
5. **Evaluate.** The same seeded tasks go to each model, with and without the image.

## Task families

| Family | What it tests | Risk weight |
|---|---|---|
| count | count valves, pumps, instruments, pipe crossings | 1 |
| tag_lookup | read the tag of the pump on a named line | 2 |
| line_connected | are two lines connected? (crossing ≠ connection) | 3 |
| flow_path | following arrows, can fluid flow from A to B? | 3 |
| next_equipment | first equipment reached downstream of a valve | 3 |
| loop_measured | which equipment does controller X's transmitter measure? | 3 |
| isolation | which hand valves must close to isolate an item (bypass trap included) | 5 |
| absent | question about an item that is not on the drawing; correct answer is ABSENT | 4 |

**Mirror twins:** some sheets get a twin that is identical except one transfer line flows
the other way. The question text is the same and the answer flips, so a model only scores
on the pair if it actually reads the arrows.

## Difficulty dials

| Dial | Range | Real-world meaning |
|---|---|---|
| rows | 2–6 | sheet density |
| transfer_lines | 0–6 | cross-connections and pipe crossings |
| tag_font_px | 18–8 | small text on large sheets |
| resolution | 1.0–0.35 | scan DPI |
| noise | 0–1 | photocopy grain, blur, JPEG artefacts |
| rotation_deg | 0–3 | skewed scan |
| crossing_style | hop / plain | drafting convention |

Five combined levels (`L1`–`L5`) give the trust envelope; one-dial sweeps (all else held at
L2) show which factor breaks each model.

## Metrics

- **Accuracy** and **risk-weighted accuracy** (an isolation error costs 5x a miscount)
- **Partial credit**: set F1 for valve lists, error size for counts
- **Hallucination rate**: answers about items that do not exist
- **95% intervals**: every accuracy carries a Wilson interval; trust-board cells whose interval
  crosses the threshold are drawn dashed (not enough tasks to call it)
- **Confidence, two ways**: the confidence the model *states*, and the probability it put on its
  answer tokens (logprobs). Report: share of answers stated at 1.0, confident & wrong, ECE and
  AUROC (does confidence separate right from wrong; 0.5 = no signal) for each
- **Yes/no bias**: share of "no" answers minus the true share
- **Wrong kind of answer**: a tag answer naming the wrong class of item (a valve when equipment
  was asked for); **invented tag**: a tag that is not on the drawing
- **Effective text size**: tag text height after the API's own image resizing (high detail
  scales the short side to 768 px), so scan resolution and font size are compared on what the
  model actually sees
- **Grounded accuracy**: correct AND cites the tags the reasoning needs
- **Twin consistency**: both twins right
- **Vision gain**: accuracy with image minus accuracy without it (should be large; if not,
  the task is answerable from priors)
- **Trust envelope**: highest difficulty level at which each family stays ≥ threshold

## Quick start

```bash
# Python 3.11 or 3.12
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
                                   # then fill in your Azure OpenAI endpoint, key and API version

# 1. generate (reproducible: same seed, same suite)
python -m pidfactory generate --suite levels --n 8 --out data/levels
python -m pidfactory generate --suite sweeps --n 4 --out data/sweeps

# 2. sanity check: oracle must score 100%, random gives the chance floor, and template
#    (question text only) must not beat the share of ABSENT answers
python -m pidfactory run   --data data/levels --models oracle,random,template
# 3. real models (Azure deployment names after "azure:")
python -m pidfactory run   --data data/levels --models azure:gpt-4o,azure:gpt-4o-mini --text-only --workers 4
#    same deployment, other setups: @low = image detail low, @tiles = drawing + 4 zoomed quarters
python -m pidfactory run   --data data/levels --models azure:gpt-4o@low,azure:gpt-4o@tiles
python -m pidfactory run   --data data/sweeps --models azure:gpt-4o@tiles --dials tag_font_px,resolution
# 4. score + charts + markdown report
python -m pidfactory score --data data/levels
# 5. copy reports, charts and sample sheets with model replies into samples/ (kept in git)
python -m pidfactory samples  --suite data/levels --suite data/sweeps
# 6. validation log: baselines, rejections, balance, before/after checks, unit tests
python -m pidfactory validate --suite data/levels --suite data/sweeps
# 7. optional human check at the size the model sees: open audit/index.html, answer,
#    download human_answers.json, then score it as run "human"
python -m pidfactory audit --data data/levels --out audit
python -m pidfactory audit-score --data data/levels --answers human_answers.json
```

Outputs go to `results/<suite>/`: one JSONL per model and mode (cached, so re-running
resumes), `report.json`, `report.md` and `charts/`.

Tip: start with `--limit 40` to check cost and rate limits before a full run.

The trust envelope needs difficulty levels, so it is reported for `levels` (and `quick`, a
small levels suite for smoke tests) but is `null` for `sweeps`, which vary one dial at a time.

## Tests

```bash
python -m unittest discover tests
```

Builds a small suite in a temp folder and checks reproducibility (same seed, same tasks),
that every task points at a rendered sheet, that the oracle scores 100%, answer parsing and
scoring for each answer type, that sweeps report no trust envelope, the Wilson interval, the
API resize model, token-probability extraction, zoom tiles, and the wrong-kind / invented-tag
checks.

## Web app

A responsive app for phone, tablet and desktop: trust board, break points, sheet explorer
and viewer (zoom, pan, answer-key overlays, evidence highlights), mirror-twin compare,
generator studio (live sheets from dials), run-command builder and validation page.

```bash
python -m pidfactory app --suite data/levels --suite data/sweeps   # export results for the app
python -m pidfactory serve                                          # open http://localhost:8765
```

`app/` is static: after `app` export it can also be hosted on any static site (the Studio's
live generation needs `serve`). Results from `simulated:*` runs are fake models used only to
test the app; they are labelled Simulated everywhere and must be replaced with real runs.

## Data layout

```
data/<suite>/
  images/<sheet>.png     rendered drawings
  sheets.jsonl           answer key: full graph, dials, seed, crossings per sheet
  tasks.jsonl            questions, computed answers, risk, evidence tags, twin pairs
  manifest.json          counts, yes/no balance, rejected sheets with reasons
```

## Project structure

```
pidfactory/
  dials.py     difficulty dials, levels, sweeps
  plant.py     graph-first plant generator and layout, crossing geometry
  render.py    symbol drawing, hops, arrows, scan degradation
  tasks.py     question families, computed answers, mirror twins
  factory.py   suite builder and integrity checks
  harness.py   Azure OpenAI (high, low, tiles) / oracle / random / template runners
  score.py     metrics, 95% intervals, token confidence, trust envelope
  report.py    charts and markdown
  validate.py  samples/VALIDATION.md
  samples.py   samples/ export
  audit.py     human reading check
  appdata.py   export for the web app; server.py serves it
app/           static web app (no build step)
docs/          TECHNICAL.md
samples/       committed reports, charts, validation log, sample sheets
tests/         unit tests (python -m unittest discover tests)
```
