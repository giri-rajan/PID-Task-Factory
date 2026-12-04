"""Trust gate. A lookup in the measured trust envelope: is this question family, on a
drawing of this difficulty, asked in this language at this noise level, inside what we
measured? Saathi acts only inside it; outside, it says so and escalates.

The table is written by `voicefactory score` (spoken questions, end to end) and by
`pidfactory extract-score` (vision-read drawings). Cells:
  "<family>|<level>|<language>|<noise>"  -> {n, accuracy, ci:[lo, hi], simulated?}
  "vision|<level>"                        -> isolation-set agreement of vision-read graphs
A cell counts only if n >= TRUST_MIN_N and the lower 95% bound >= TRUST_THRESHOLD."""
from __future__ import annotations

import json
import os

from .. import config
from ..context import Ctx
from ..drawings import get_drawing

SAFETY_FAMILIES = {"isolation", "loto"}
NOISE_LEVELS = ["quiet", "low", "medium", "high", "extreme"]
_cache: dict = {}


def _read(path: str) -> tuple[float | None, dict]:
    mt = os.path.getmtime(path) if os.path.exists(path) else None
    if mt is None:
        return None, {"cells": {}}
    with open(path, encoding="utf-8") as f:
        return mt, json.load(f)


def demo_table_path() -> str:
    return os.path.join(config.LOCAL_DIR, "demo_trust_table.json")


def load_table(path: str | None = None) -> dict:
    """The measured table, plus labelled demo placeholder cells (seed-demo --demo-envelope)
    only where nothing was measured. Measured cells always win."""
    path = path or config.TRUST_TABLE
    try:                                   # Cloud Run: newest table from the Voice Task Factory job
        from ..sync import pull
        pull()
    except Exception:
        pass
    demo = demo_table_path()
    mts = (os.path.getmtime(path) if os.path.exists(path) else None,
           os.path.getmtime(demo) if os.path.exists(demo) else None)
    if _cache.get("key") != (path, demo) or _cache.get("mtime") != mts:
        _, table = _read(path)
        _, extra = _read(demo)
        cells = dict(extra.get("cells", {}))
        cells.update(table.get("cells", {}))
        table = dict(table, cells=cells)
        _cache.update(key=(path, demo), mtime=mts, table=table)
    return _cache["table"]


def _cell_ok(cell: dict | None) -> tuple[str, dict | None]:
    if not cell:
        return "unmeasured", None
    if cell.get("n", 0) < config.TRUST_MIN_N:
        return "too_few_samples", cell
    if cell["ci"][0] >= config.TRUST_THRESHOLD:
        return "inside", cell
    return "outside", cell


def trust_check(ctx: Ctx, family: str, sheet_id: str | None = None, language: str | None = None,
                noise: str | None = None) -> dict:
    """Decide whether Saathi may answer or act. Safety families must be measured and
    inside; other families outside the envelope are answered with an explicit 'please
    verify'. Drawings read by the Vision agent also need the vision cell for their level."""
    table = load_table()
    cells = table.get("cells", {})
    doc = get_drawing(sheet_id or ctx.sheet_id) if (sheet_id or ctx.sheet_id) else None
    level = (doc or {}).get("level") or 5          # unknown difficulty: assume the hardest
    lang = language or ctx.language
    nz = noise or ctx.noise
    key = f"{family}|{level}|{lang}|{nz}"
    status, cell = _cell_ok(cells.get(key))
    reasons = [] if status == "inside" else [f"{key}: {status}"]
    if doc and doc.get("source") == "scanned":
        vs, vcell = _cell_ok(cells.get(f"vision|{level}"))
        if vs != "inside":
            status = "outside" if status == "inside" else status
            reasons.append(f"vision|{level}: {vs}")
    safety = family in SAFETY_FAMILIES
    allowed = status == "inside" or not safety
    out = {
        "family": family, "level": level, "language": lang, "noise": nz, "status": status,
        "allowed": allowed, "safety": safety, "reasons": reasons,
        "measured": cell, "simulated": bool((cell or {}).get("simulated") or (cell and table.get("simulated"))),
        "threshold": config.TRUST_THRESHOLD,
    }
    if not allowed:
        out["say"] = "outside_envelope_escalate"
        out["escalate_to"] = "engineer"
        # louder than it should be: suggest moving rather than refusing outright
        quieter = NOISE_LEVELS[:NOISE_LEVELS.index(nz)] if nz in NOISE_LEVELS else []
        for q in reversed(quieter):
            if _cell_ok(cells.get(f"{family}|{level}|{lang}|{q}"))[0] == "inside":
                out["suggest"] = f"move_somewhere_quieter ({q} noise is inside the envelope)"
                break
    elif status != "inside":
        out["say"] = "answer_with_please_verify"
    ctx.event("trust", family=family, key=key, status=status, allowed=allowed, safety=safety,
              simulated=out["simulated"], source=(cell or {}).get("source"),
              ci=(cell or {}).get("ci"), n=(cell or {}).get("n"), reasons=reasons)
    return out
