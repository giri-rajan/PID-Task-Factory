"""Benchmark results for voice questions on the trust board ("Which question types are
safe at level 3?", "Where does Pro break?"). Reads the scored report the app also uses."""
from __future__ import annotations

import json
import os

from pidfactory.report import run_label
from pidfactory.score import is_model_run

REPORTS = ["results/levels/report.json", "results/sweeps/report.json"]


def _load():
    out = {}
    for p in REPORTS:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                out[p.split("/")[1]] = json.load(f)
    return out


def query(family: str | None = None, level: int | None = None, model: str | None = None,
          threshold: float = 0.8) -> dict:
    reps = _load()
    rows = []
    for suite, rep in reps.items():
        for key, s in rep.get("runs", {}).items():
            if not (is_model_run(key) or key.startswith(("oracle", "random", "template", "human"))):
                continue
            if model and model.lower() not in key.lower():
                continue
            row = {"suite": suite, "run": key, "label": run_label(key), "n": s["n"],
                   "accuracy": s["accuracy"], "ci": s.get("accuracy_ci")}
            if family:
                fam = s.get("by_family", {}).get(family)
                row["family"] = fam
            if level is not None:
                row["level"] = s.get("by_level", {}).get(str(level))
            if family and level is not None:
                row["family_level"] = {"accuracy": s.get("by_family_level", {}).get(f"{family}|{level}"),
                                       **(s.get("by_family_level_ci", {}).get(f"{family}|{level}") or {})}
            env = s.get("trust_envelope")
            if env:
                row["trust_envelope"] = env
            rows.append(row)
    safe = []
    for r in rows:
        if family and level is not None and r.get("family_level", {}).get("ci"):
            if r["family_level"]["ci"][0] >= threshold:
                safe.append(r["label"])
    return {"rows": rows[:12], "safe_at_threshold": safe, "threshold": threshold,
            "note": "runs marked historical come from the earlier harness; Gemini runs replace them"}
