"""Command line.

  python -m pidfactory generate --suite levels --n 10 --out data/levels
  python -m pidfactory run      --data data/levels --models gemini:gemini-3.8-flash,gemini:gemini-3.1-pro@tiles --text-only
  python -m pidfactory score    --data data/levels --results results/levels
  python -m pidfactory show     --data data/levels --task L3-001-q04
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from dotenv import load_dotenv


def main():
    # Windows consoles default to a legacy code page: never crash on ≤ or – in printed reports
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    load_dotenv()
    ap = argparse.ArgumentParser(prog="pidfactory")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="build a suite of sheets, images and tasks")
    g.add_argument("--suite", default="levels", choices=["quick", "levels", "sweeps", "full", "demo"])
    g.add_argument("--n", type=int, default=8, help="sheets per group")
    g.add_argument("--out", required=True)
    g.add_argument("--per-family", type=int, default=2)
    g.add_argument("--seed", default="pidtf")

    r = sub.add_parser("run", help="ask models the suite's questions")
    r.add_argument("--data", required=True)
    r.add_argument("--models", required=True, help="comma list: gemini:<model>[@low|@medium|@high|@tiles], oracle, random, template")
    r.add_argument("--results", default=None)
    r.add_argument("--text-only", action="store_true", help="also run without the image (shortcut check)")
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--workers", type=int, default=4)
    r.add_argument("--detail", default="high", choices=["high", "medium", "low"], help="Gemini media resolution")
    r.add_argument("--families", default=None)
    r.add_argument("--dials", default=None, help="sweeps only: comma list of swept dials to run")
    r.add_argument("--levels", default=None, help="levels only: comma list of levels to run, e.g. 4,5")
    r.add_argument("--cloud", action="store_true",
                   help="run as the Cloud Run Job 'pidfactory-bench' instead of on this machine")

    xs = sub.add_parser("extract-score", help="score the Gemini Vision agent's graphs against ground truth")
    xs.add_argument("--data", required=True)
    xs.add_argument("--out", default=None)
    xs.add_argument("--limit", type=int, default=None)
    xs.add_argument("--levels", default=None)
    xs.add_argument("--model", default=None, help="Gemini model for vision (default SAATHI_PRO_MODEL)")
    xs.add_argument("--trust-table", default="results/levels/trust_table.json",
                    help="merge vision|<level> cells into this trust table ('' to skip)")

    s = sub.add_parser("score", help="score results, write report.json, report.md and charts")
    s.add_argument("--data", required=True)
    s.add_argument("--results", default=None)
    s.add_argument("--threshold", type=float, default=0.8)

    ex = sub.add_parser("app", help="export suites + results for the web app")
    ex.add_argument("--suite", action="append", required=True,
                    help="data_dir[:results_dir]; repeat for several suites")
    ex.add_argument("--threshold", type=float, default=0.8)

    sm = sub.add_parser("samples", help="copy reports, charts and a few sheets into samples/ for readers")
    sm.add_argument("--suite", action="append", required=True, help="data_dir[:results_dir]; repeat")
    sm.add_argument("--out", default="samples")

    va = sub.add_parser("validate", help="write samples/VALIDATION.md from suites and baseline results")
    va.add_argument("--suite", action="append", required=True, help="data_dir[:results_dir]; repeat")
    va.add_argument("--old", action="append", default=[], help="generator-0.1 data_dir[:results_dir] for before/after")
    va.add_argument("--out", default="samples/VALIDATION.md")
    va.add_argument("--no-tests", action="store_true")

    au = sub.add_parser("audit", help="export a human reading check (HTML) at the size the model sees")
    au.add_argument("--data", required=True)
    au.add_argument("--out", default="audit")
    au.add_argument("--per-level", type=int, default=8)
    aus = sub.add_parser("audit-score", help="score a human's downloaded answers as run 'human'")
    aus.add_argument("--data", required=True)
    aus.add_argument("--answers", required=True)
    aus.add_argument("--results", default=None)

    sv = sub.add_parser("serve", help="run the web app and the Saathi gateway locally (FastAPI)")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--host", default="127.0.0.1")

    sh = sub.add_parser("show", help="print one task with its answer")
    sh.add_argument("--data", required=True)
    sh.add_argument("--task", required=True)

    a = ap.parse_args()
    if a.cmd == "generate":
        from .factory import build, suite_groups
        m = build(a.out, suite_groups(a.suite, a.n), per_family=a.per_family, base_seed=a.seed)
        print(json.dumps({k: v for k, v in m.items() if k != "groups"}, indent=2))
    elif a.cmd == "run" and a.cloud:
        import shlex
        import subprocess
        args = [x for x in sys.argv[2:] if x != "--cloud"]   # deploy/bench.sh takes the run arguments
        cmd = ["gcloud", "run", "jobs", "execute", os.environ.get("SAATHI_BENCH_JOB", "pidfactory-bench"),
               "--region", os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"), "--args", ",".join(args)]
        print("$", shlex.join(cmd))
        subprocess.run(cmd, check=True)
    elif a.cmd == "extract-score":
        from saathi import config as scfg
        from saathi.vision_eval import extract_score
        lvls = [int(x) for x in a.levels.split(",")] if a.levels else None
        out = a.out or os.path.join("results", os.path.basename(a.data.rstrip("/")), "vision")
        rep = extract_score(a.data, out, a.limit, a.model or scfg.PRO_MODEL, lvls, trust_table=a.trust_table or None)
        print(json.dumps(rep["by_level"], indent=2))
    elif a.cmd == "run":
        from .harness import run
        res = a.results or os.path.join("results", os.path.basename(a.data.rstrip("/")))
        fams = a.families.split(",") if a.families else None
        dials = a.dials.split(",") if a.dials else None
        lvls = [int(x) for x in a.levels.split(",")] if a.levels else None
        for m in a.models.split(","):
            run(a.data, m.strip(), res, False, a.limit, a.workers, a.detail, fams, dials=dials, levels=lvls)
            if a.text_only:
                run(a.data, m.strip(), res, True, a.limit, a.workers, a.detail, fams, dials=dials, levels=lvls)
    elif a.cmd == "score":
        from .score import score_run
        from .report import charts, markdown
        res = a.results or os.path.join("results", os.path.basename(a.data.rstrip("/")))
        rep = score_run(a.data, res, os.path.join(res, "report.json"), a.threshold)
        rep["threshold"] = a.threshold
        charts(rep, os.path.join(res, "charts"))
        md = markdown(rep)
        with open(os.path.join(res, "report.md"), "w", encoding="utf-8") as f:
            f.write(md)
        print(md)
    elif a.cmd == "app":
        from .appdata import export
        pairs = []
        for s in a.suite:
            d, _, r = s.partition(":")
            pairs.append((d, r or os.path.join("results", os.path.basename(d.rstrip("/")))))
        print("wrote", export(pairs, threshold=a.threshold))
    elif a.cmd == "samples":
        from .samples import export_samples
        pairs = []
        for x in a.suite:
            d, _, r = x.partition(":")
            pairs.append((d, r or os.path.join("results", os.path.basename(d.rstrip("/")))))
        for p in export_samples(pairs, a.out):
            print("wrote", p)
    elif a.cmd == "validate":
        from .validate import write_validation

        def _pairs(items):
            out = []
            for x in items:
                d, _, r = x.partition(":")
                out.append((d, r or os.path.join("results", os.path.basename(d.rstrip("/")))))
            return out
        print("wrote", write_validation(_pairs(a.suite), _pairs(a.old), a.out, not a.no_tests))
    elif a.cmd == "audit":
        from .audit import export_audit
        print("wrote", export_audit(a.data, a.out, a.per_level))
    elif a.cmd == "audit-score":
        from .audit import score_audit
        res = a.results or os.path.join("results", os.path.basename(a.data.rstrip("/")))
        for lv, r in score_audit(a.data, a.answers, res).items():
            print(f"L{lv}: {r['correct']}/{r['n']} correct ({r['accuracy']:.0%})")
    elif a.cmd == "serve":
        import uvicorn
        uvicorn.run("saathi.gateway:app", host=a.host, port=a.port)
    elif a.cmd == "show":
        from .harness import load_jsonl
        t = next(t for t in load_jsonl(os.path.join(a.data, "tasks.jsonl")) if t["id"] == a.task)
        print(json.dumps(t, indent=2))


if __name__ == "__main__":
    main()
