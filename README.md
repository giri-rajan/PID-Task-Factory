# P&ID Saathi

**Talk to your plant drawings, and get an approved, logged isolation permit, by voice.**

An operator on the plant floor holds a tablet and says, in Tamil, Hindi, English, Tanglish or
Hinglish: *"P-101 seal replacement, isolate pannanum."* Saathi finds P-101 on the drawing,
works out the isolation boundary from the drawing's graph (not from a language model's
guess), checks the business rules, reads the plan back and waits for a spoken "confirm",
drafts the LOTO permit and work order, and sends an approval card to the permit issuer in
Google Chat. After approval it walks the operator through each valve and will not close the
job until the named gauge reads zero. Every step is on screen, undoable for 10 minutes,
and logged.

It runs on Google services only: Gemini Live (voice), Gemini Pro (reading scanned drawings),
Gemini Flash (reasoning, summaries), Gemini-TTS, ADK on Cloud Run and Agent Engine, Gemini
Enterprise, Firestore, Cloud Storage, Vertex AI Search, Google Chat, BigQuery, Cloud Logging,
Cloud Scheduler, Identity Platform and Firebase Hosting.

Saathi only acts where it has been **measured** to be reliable. That measurement comes from
the second half of this repo, the **P&ID Visual Task Factory**: a generator of verifiable
questions on drawings, now extended with spoken questions (the Voice Task Factory) in five
language variants and five noise levels. Outside that trust envelope Saathi refuses a safety
question and escalates to an engineer.

**Start here:** [technical explanation](docs/TECHNICAL.md) · [design rules](DESIGN.md) ·
[validation log](samples/VALIDATION.md) · [levels report](samples/levels/report.md)

## Saathi: run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                       # GOOGLE_CLOUD_PROJECT, region, model IDs
gcloud auth application-default login      # Gemini on Vertex AI uses your Google credentials

python -m pidfactory generate --suite demo --n 3 --out data/demo   # drawings with pump drains and gauges
python -m saathi seed-demo                 # register PID-03 Pump area etc. and demo users
python -m pidfactory serve                 # http://localhost:8765/#/field
```

`seed-demo` writes no trust cells, so Saathi refuses every isolation as *unmeasured* until
the Voice Task Factory has run. For a first look, `seed-demo --demo-envelope` writes
placeholder cells in `.saathi/` that are labelled **demo placeholder (not measured)** wherever
they appear; measured cells always take precedence.

Without Google credentials the drawings, permit desk, log and handover screens still work;
the voice bar says that Gemini is not configured.

| Screen | What it is for |
|---|---|
| `#/field` | the operator's tablet: drawing with highlights, hold-to-talk mic, read-back card, current valve in large type, action timeline with tool latency, trust badge |
| `#/permits` | permit desk: drafts, approval card for issuers (approve / reject), PDFs |
| `#/handover` | shift handover rewritten for the incoming operator, the engineer and the manager, each in their language, with audio |
| `#/ingest` | upload a scanned PDF or image; Gemini Pro reads it; an admin reviews and accepts it |
| every other screen | a voice bar: the same voice session, limited to what a click could do |

### Safety rules enforced in code (`saathi/safety.py`, `tests/test_saathi.py`)
1. No write without a spoken read-back and an explicit "confirm", taken from the operator's own
   transcript (the model cannot confirm for them). Silence is never consent.
2. There is no approve tool. Only a signed-in issuer approves, in the app or in Google Chat;
   the requester cannot approve their own permit.
3. No isolation is complete without the zero-energy reading from the named instrument.
4. Outside the measured trust envelope a safety question is refused and escalated.
5. Every tool call, transcript turn and approval is logged with the operator's identity.

Also handled: unclear or unknown tags (Saathi spells candidates and asks), a tag on several
sheets, an active permit on the asset, equipment still running, an open boundary, a valve known
to pass, high noise (move, use push-to-talk or type), lost connection (the workflow resumes),
an approver who does not answer within 15 minutes (re-sent to the backup issuer), and
"stop" / "cancel" at any point.

### Voice Task Factory

```bash
python -m voicefactory build --data data/demo --run runs/voice/v1 --per-family 10
python -m voicefactory synth --run runs/voice/v1               # Gemini-TTS, 5 noise levels
SAATHI_LOCAL_DIR=.saathi-eval python -m pidfactory serve --port 8766 &
python -m voicefactory run   --run runs/voice/v1 --gateway http://127.0.0.1:8766
python -m voicefactory score --run runs/voice/v1 --bq          # trust cells + BigQuery
```

Synthetic speech is labelled synthetic in the trust table and in the app. Real recordings
(`recordings/manifest.csv`, consented speakers only) are scored with `voicefactory real` and
reported separately.

### Deploy

`PROJECT=<id> ./deploy/deploy.sh` enables the APIs, creates least-privilege service accounts,
the bucket, Firestore and the BigQuery dataset, builds one image, deploys the gateway (Cloud
Run, WebSockets), three Cloud Run Jobs (benchmark, voice factory, ingest) and the approval
sweep (Cloud Scheduler), publishes the app to Firebase Hosting, seeds Firestore and deploys the
text agent to Agent Engine (and Gemini Enterprise when `GE_APP` is set). The Chat app settings
are in `deploy/chat-app.json`.

---

# The P&ID Visual Task Factory

**Can AI be trusted to read the drawings that decide which valve to close?**

A generator of verifiable visual tasks on Piping & Instrumentation Diagrams (P&IDs), plus a
harness that measures exactly where multimodal models stop being reliable.
Built for the Innodata AI Hackathon 2026, Challenge 02 (Visual Task Factory).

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
                       Gemini on Vertex AI ◄──────────────┘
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
- **Effective text size**: tag text height after Gemini's own image handling, so scan
  resolution and font size are compared on what the model actually sees (an estimate from
  media-resolution token budgets, `GEMINI_PX_PER_TOKEN`, until calibrated)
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
gcloud auth application-default login      # Gemini on Vertex AI

# 1. generate (reproducible: same seed, same suite)
python -m pidfactory generate --suite levels --n 8 --out data/levels
python -m pidfactory generate --suite sweeps --n 4 --out data/sweeps

# 2. sanity check: oracle must score 100%, random gives the chance floor, and template
#    (question text only) must not beat the share of ABSENT answers
python -m pidfactory run   --data data/levels --models oracle,random,template
# 3. real models (Gemini model IDs after "gemini:"; add --cloud to run as a Cloud Run Job)
python -m pidfactory run   --data data/levels --models gemini:gemini-3.8-flash,gemini:gemini-3.1-pro --text-only --workers 4
#    other setups: @low / @medium = media resolution, @tiles = drawing + 4 zoomed quarters
python -m pidfactory run   --data data/levels --models gemini:gemini-3.8-flash@low,gemini:gemini-3.8-flash@tiles
python -m pidfactory run   --data data/sweeps --models gemini:gemini-3.8-flash@tiles --dials tag_font_px,resolution
#    the Vision agent's drawing reading, scored against the answer key (tag F1, edge F1, isolation sets)
python -m pidfactory extract-score --data data/levels --limit 20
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

`tests/test_saathi.py` checks every safety rule, the workflow (correction, resume, undo
window, out-of-sequence steps, approver timeout), spoken tags in each language and the
Vision agent's scoring; `tests/test_voicefactory.py` checks spoken tag forms, items, noise
SNR and voice scoring. All run offline.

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
python -m pidfactory serve                                          # open http://localhost:8765 (app + Saathi gateway)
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
  harness.py   Gemini (media resolution, tiles; logprob or agreement confidence) / oracle / random / template
  bq.py        BigQuery writer
  score.py     metrics, 95% intervals, token confidence, trust envelope
  report.py    charts and markdown
  validate.py  samples/VALIDATION.md
  samples.py   samples/ export
  audit.py     human reading check
  appdata.py   export for the web app
saathi/        voice agent: gateway (FastAPI, Gemini Live via ADK), agents, tools, workflow,
               safety rules, actions, Chat, handover, ingest, trust gate, deploy_agent
voicefactory/  spoken questions: templates, Gemini-TTS, noise, disfluency, runner, scoring
deploy/        Dockerfile, deploy.sh, Firebase, Firestore rules, Chat app, Agent Engine package
app/           web app and PWA (no build step); saathi.js adds the voice screens and voice bar
docs/          TECHNICAL.md
samples/       committed reports, charts, validation log, sample sheets
tests/         unit tests (python -m unittest discover tests)
```
