"""Live sheet generation for the Generator Studio (served by the Saathi gateway at
/api/generate; `python -m pidfactory serve` runs the gateway locally)."""
from __future__ import annotations

import base64
import io
import random

from .dials import Dials, LEVELS
from .factory import check_sheet
from .plant import generate
from .render import render
from .tasks import generate_tasks

NUM = {"rows": int, "transfer_lines": int, "tag_font_px": int, "resolution": float, "noise": float,
       "rotation_deg": float, "max_equipment_per_row": int, "control_station_prob": float, "gauge_prob": float}


def make_sheet(q: dict) -> dict:
    level = int(q.get("level", 2))
    d = LEVELS.get(level, LEVELS[2])
    kw = {}
    for k, cast in NUM.items():
        if k in q:
            kw[k] = cast(q[k])
    if q.get("crossing_style") in ("hop", "plain"):
        kw["crossing_style"] = q["crossing_style"]
    d = d.with_(**kw)
    d = d.with_(rows=max(1, min(8, d.rows)), transfer_lines=max(0, min(10, d.transfer_lines)),
                tag_font_px=max(6, min(24, d.tag_font_px)), resolution=max(0.25, min(1.5, d.resolution)),
                noise=max(0.0, min(1.0, d.noise)), rotation_deg=max(0.0, min(5.0, d.rotation_deg)))
    seed = int(q.get("seed", random.randint(1, 10**6)))
    plant = generate(seed, d)
    img, meta = render(plant)
    issue = check_sheet(plant, meta)
    tasks = generate_tasks(plant, random.Random(seed))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return {
        "seed": seed, "dials": d.to_dict(), "issue": issue,
        "image": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
        "size": img.size, "sheet": [plant.width, plant.height], "scale": meta["scale"],
        "rotation": meta.get("rotation", 0.0),
        "nodes": [[n.tag, n.kind, round(n.x, 1), round(n.y, 1)] for n in plant.nodes.values() if n.tag],
        "crossings": [(round(x, 1), round(y, 1)) for x, y, *_ in plant.crossings],
        "tasks": [{k: t[k] for k in ("family", "question", "answer", "answer_type", "risk", "evidence")} for t in tasks],
    }
