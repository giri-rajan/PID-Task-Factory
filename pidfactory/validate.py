"""Write samples/VALIDATION.md: the evidence that the suites are valid, regenerated from data.

  python -m pidfactory validate --suite data/levels --suite data/sweeps \
      [--old data_v01/levels:results_v01/levels]

Sections: suite sizes and seeds; integrity filter (rejections by reason, and the arrow check
run on the old arrow placement to show it fires); yes/no balance; baselines (oracle, random,
template); ABSENT share and template accuracy per question wording, for this suite and,
with --old, the generator-0.1 suite; arrow clearance before and after; unit-test output.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from collections import Counter, defaultdict

from .dials import Dials
from .factory import check_sheet
from .harness import load_jsonl, wording
from .plant import generate
from .render import ARROW_CLEAR, render
from .score import score_one, score_run
from .tasks import ABSENT

BASELINES = ("oracle__image", "random__image", "template__image")

# runs the unit tests and prints one clean line per test (test output itself is discarded)
_TEST_RUNNER = """
import io, sys, unittest, contextlib
suite = unittest.defaultTestLoader.discover("tests")
def ids(s):
    for x in s:
        yield from (ids(x) if isinstance(x, unittest.TestSuite) else [x.id()])
names = list(ids(suite))   # before running: a suite drops its tests as they finish
res = unittest.TestResult()
buf = io.StringIO()
with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
    suite.run(res)
bad = {t.id(): 'FAIL' for t, _ in res.failures}
bad.update({t.id(): 'ERROR' for t, _ in res.errors})
for i in names:
    print('RESULT', i.rsplit('.', 1)[-1], '...', bad.get(i, 'ok'))
print('SUMMARY', res.testsRun, 'tests,', len(bad), 'failed')
"""


def _pct(x):
    return "-" if x is None else f"{x:.1%}"


def arrow_audit(data_dir: str) -> dict:
    """Re-render every original sheet with the old and the new arrow rule."""
    out = {}
    sheets = [s for s in load_jsonl(os.path.join(data_dir, "sheets.jsonl")) if not s.get("twin_of")]
    for legacy in (True, False):
        c = Counter()
        for s in sheets:
            plant = generate(s["seed"], Dials(**s["dials"]))
            _, meta = render(plant, legacy_arrows=legacy)
            c["sheets"] += 1
            c["crossings"] += len(plant.crossings)
            c["arrows"] += len(meta["arrows"])
            c["edges_without_arrow"] += len(meta["edges_without_arrow"])
            for cx, cy, *_ in plant.crossings:
                d = min((math.hypot(ax - cx, ay - cy) for ax, ay, _ in meta["arrows"]), default=1e9)
                c["crossing_arrow_lt12"] += d < 12
                c["crossing_arrow_lt24"] += d < ARROW_CLEAR
            why = check_sheet(plant, meta)
            if why:
                c[f"rejected:{why}"] += 1
        out["old rule (midpoint of longest segment)" if legacy else "new rule (search, clear of crossings)"] = dict(c)
    return out


def wording_table(data_dir: str, res_dir: str | None) -> list[tuple]:
    tasks = load_jsonl(os.path.join(data_dir, "tasks.jsonl"))
    tmap = {t["id"]: t for t in tasks}
    rows = defaultdict(lambda: {"present": 0, "absent": 0, "tpl_ok": 0, "tpl_n": 0})
    for t in tasks:
        r = rows[wording(t["question"])]
        r["absent" if t["answer"] == ABSENT else "present"] += 1
    path = res_dir and os.path.join(res_dir, "template__image.jsonl")
    if path and os.path.exists(path):
        for rep in load_jsonl(path):
            t = tmap.get(rep["task_id"])
            if t:
                r = rows[wording(t["question"])]
                r["tpl_n"] += 1
                r["tpl_ok"] += bool(score_one(t, rep)["correct"])
    return [(w, r) for w, r in rows.items() if r["absent"]]


def _suite_section(name, data_dir, res_dir, L):
    m = json.load(open(os.path.join(data_dir, "manifest.json"), encoding="utf-8"))
    L += [f"## Suite `{name}`", "",
          f"Generator {m['generator_version']}, base seed `{m['base_seed']}`: {m['sheets']} sheets "
          f"({m['twin_sheets']} mirror twins), {m['tasks']} questions.", ""]
    rej = m.get("rejected_sheets") or {}
    L += ["**Integrity filter, rejected while building:** " +
          (", ".join(f"{k.replace('_', ' ')} {v}" for k, v in rej.items()) if rej else "none") + ".", ""]
    L += ["**Yes/no balance:** " + "; ".join(f"{f.replace('_', ' ')} {c.get('yes', 0)} yes / {c.get('no', 0)} no"
                                             for f, c in m["yes_no_balance"].items()) + ".", ""]
    if res_dir and os.path.isdir(res_dir):
        runs = score_run(data_dir, res_dir)["runs"]
        L += ["**Baselines**", "", "| Baseline | Accuracy (95% CI) | Absent-item questions |", "|---|---|---|"]
        for k in BASELINES:
            if k in runs:
                s = runs[k]
                ci = s.get("accuracy_ci") or [None, None]
                L.append(f"| {k.split('__')[0]} | {_pct(s['accuracy'])} ({_pct(ci[0])}–{_pct(ci[1])}) | "
                         f"{_pct(s['by_family'].get('absent', {}).get('accuracy'))} |")
        L += ["", "Oracle must be 100%: it checks the scorer. Random is the chance floor. Template sees only "
              "the question text and answers ABSENT for the wordings that generator 0.1 used only for absent items.", ""]
    L += _wording_md(wording_table(data_dir, res_dir))


def _wording_md(rows):
    L = ["**ABSENT share by question wording** (tags replaced by X)", "",
         "| Wording | Present | Absent | Absent share | Template correct |", "|---|---|---|---|---|"]
    for w, r in sorted(rows, key=lambda x: -x[1]["absent"]):
        n = r["present"] + r["absent"]
        tpl = f"{r['tpl_ok']}/{r['tpl_n']} ({r['tpl_ok'] / r['tpl_n']:.0%})" if r["tpl_n"] else "-"
        L.append(f"| {w} | {r['present']} | {r['absent']} | {r['absent'] / n:.0%} | {tpl} |")
    return L + [""]


def _sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_validation(pairs, old_pairs=(), out_path="samples/VALIDATION.md", run_tests=True) -> str:
    L = ["# Validation log", "",
         "Generated by `python -m pidfactory validate`; every number below is recomputed from the "
         "suites and results on disk.", "",
         "## Reproducibility", "",
         "A suite is fully determined by its seed and dials. Rebuild these suites and compare hashes; "
         "the model answers are committed in `results/`, so the reports and the web app can be "
         "rebuilt without an API key.", "", "```"]
    for data_dir, _ in pairs:
        m = json.load(open(os.path.join(data_dir, "manifest.json"), encoding="utf-8"))
        n = max(g["sheets"] for g in m["groups"])
        name = os.path.basename(data_dir.rstrip("/"))
        L.append(f"python -m pidfactory generate --suite {name} --n {n} --seed {m['base_seed']} --out {data_dir}")
    L += ["```", "", "| File | SHA-256 |", "|---|---|"]
    for data_dir, _ in pairs:
        for fn in ("tasks.jsonl", "sheets.jsonl"):
            L.append(f"| `{os.path.join(data_dir, fn)}` | `{_sha256(os.path.join(data_dir, fn))}` |")
    L.append("")
    for data_dir, res_dir in pairs:
        _suite_section(os.path.basename(data_dir.rstrip("/")), data_dir, res_dir, L)

    L += ["## Before and after: flow arrows on pipe crossings", "",
          "Generator 0.1 put each pipe's flow arrow at the middle of its longest segment. Rows share "
          "slot widths, so transfer lines cross rows exactly there, and on sheets drawn without hops an "
          "arrowhead on a crossing looks like a junction dot. Each original sheet below is rebuilt from "
          "its seed and rendered with both rules; the integrity filter is then run on each.", ""]
    for data_dir, _ in pairs:
        audit = arrow_audit(data_dir)
        L += [f"**`{os.path.basename(data_dir.rstrip('/'))}`**", "",
              "| Arrow rule | Sheets | Crossings with an arrow < 12 units | < 24 units | Sheets rejected (arrow near crossing) | Edges without an arrow |",
              "|---|---|---|---|---|---|"]
        for rule, c in audit.items():
            L.append(f"| {rule} | {c['sheets']} | {c['crossing_arrow_lt12']} of {c['crossings']} | "
                     f"{c['crossing_arrow_lt24']} | {c.get('rejected:arrow_near_crossing', 0)} | {c['edges_without_arrow']} |")
        L.append("")
    if os.path.exists(os.path.join(os.path.dirname(out_path), "validation", "arrows_old_vs_new_L4.png")):
        L += ["Two L4 sheets (drawn without hops), cropped around a crossing; left old rule, right new rule:", "",
              "![Old and new arrow placement](validation/arrows_old_vs_new_L4.png)", ""]

    if old_pairs:
        L += ["## Before and after: wording that gave away ABSENT", "",
              "Generator 0.1 asked two questions only about items that were not on the drawing, so the "
              "text alone gave the answer. The template baseline exploits exactly that.", ""]
        for data_dir, res_dir in old_pairs:
            name = os.path.basename(data_dir.rstrip("/"))
            if res_dir and os.path.isdir(res_dir):
                s = score_run(data_dir, res_dir)["runs"].get("template__image")
                if s:
                    L += [f"Generator 0.1 `{name}`: template accuracy on absent-item questions "
                          f"**{_pct(s['by_family'].get('absent', {}).get('accuracy'))}**.", ""]
            L += [f"**Generator 0.1 `{name}`**", ""] + _wording_md(wording_table(data_dir, res_dir))
        for data_dir, res_dir in pairs:
            if res_dir and os.path.exists(os.path.join(res_dir, "template__image.jsonl")):
                s = score_run(data_dir, res_dir)["runs"]["template__image"]
                rows = wording_table(data_dir, res_dir)
                worst = max((r["tpl_ok"] / r["tpl_n"] - r["absent"] / (r["present"] + r["absent"]) for _, r in rows if r["tpl_n"]), default=0)
                verdict = ("on every wording it scores no more than that wording's ABSENT share, i.e. the text gives it no edge"
                           if worst <= 1e-9 else f"it beats a wording's ABSENT share by up to {worst:.0%}: CHECK")
                L += [f"Generator 0.2 `{os.path.basename(data_dir.rstrip('/'))}`: template accuracy on absent-item "
                      f"questions **{_pct(s['by_family'].get('absent', {}).get('accuracy'))}**; {verdict}.", ""]

    if run_tests:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = subprocess.run([sys.executable, "-c", _TEST_RUNNER], cwd=root,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        lines = [ln for ln in p.stdout.splitlines() if ln.startswith(("RESULT ", "SUMMARY "))]
        lines = [ln.split(" ", 1)[1] for ln in lines]
        L += ["## Unit tests", "", "```", *lines, "```", ""]

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return out_path
