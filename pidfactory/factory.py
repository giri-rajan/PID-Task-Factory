"""Build a benchmark suite: sheets + images + tasks + validation manifest.

Integrity checks run at build time ("verified by construction"):
  * render <-> graph consistency: every tag in the graph is printed exactly once
  * no label overlaps another label or another item's symbol (ambiguous reading)
  * no flow arrow sits within ARROW_CLEAR of a pipe crossing (it would read as a junction dot)
  * duplicate topologies are dropped (Weisfeiler-Lehman graph hash)
  * yes/no answers are balanced per family
  * every rejection is counted with its reason
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
from collections import Counter, defaultdict

from . import __version__
from .dials import Dials, LEVELS, SWEEPS, SWEEP_BASE
from .plant import generate, Plant
from .render import ARROW_CLEAR, render
from .tasks import generate_tasks, flip_transfer_twin, twin_questions


def _seed(*parts) -> int:
    h = hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()
    return int(h[:8], 16)


def _overlap(a, b, pad=1.0):
    return not (a[2] - pad <= b[0] or b[2] - pad <= a[0] or a[3] - pad <= b[1] or b[3] - pad <= a[1])


def check_sheet(plant: Plant, meta: dict):
    """Return None if the sheet is unambiguous, else a rejection reason."""
    texts = meta["texts"]
    # render <-> graph: each tag printed once (bubble tags print as two parts)
    printed = Counter()
    for s, _, nid in texts:
        if nid:
            printed[nid] += 1
    for n in plant.nodes.values():
        if n.tag:
            want = 2 if n.kind in ("transmitter", "controller", "gauge") else 1
            if printed[n.id] != want:
                return "tag_not_rendered"
    # label vs label
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            if texts[i][2] != texts[j][2] and _overlap(texts[i][1], texts[j][1]):
                return "label_overlap"
    # flow arrow on (or next to) a pipe crossing reads as a junction dot
    for ax, ay, _ in meta.get("arrows", []):
        for cx, cy, *_ in plant.crossings:
            if math.hypot(ax - cx, ay - cy) < ARROW_CLEAR:
                return "arrow_near_crossing"
    # label vs someone else's symbol
    for s, box, nid in texts:
        for sid, sbox in meta["symbols"].items():
            if sid != nid and _overlap(box, sbox, pad=0.5):
                return "label_on_symbol"
    return None


def sheet_record(plant: Plant, sheet_id: str, group: dict) -> dict:
    return {
        "sheet_id": sheet_id, "seed": plant.seed, "dials": plant.dials.to_dict(), **group,
        "structure_hash": plant.structure_hash(),
        "width": plant.width, "height": plant.height,
        "nodes": [dict(id=n.id, kind=n.kind, tag=n.tag, x=round(n.x, 1), y=round(n.y, 1), row=n.row)
                  for n in plant.nodes.values()],
        "edges": [dict(src=e.src, dst=e.dst, kind=e.kind, role=e.role) for e in plant.edges],
        "crossings": [(round(x, 1), round(y, 1)) for x, y, *_ in plant.crossings],
        "connectors": plant.row_connectors,
    }


def _sample(tasks: list[dict], rng: random.Random, per_family: int) -> list[dict]:
    by = defaultdict(list)
    for t in tasks:
        by[t["family"]].append(t)
    out = []
    for fam, ts in by.items():
        if fam in ("line_connected", "flow_path"):
            yes = [t for t in ts if t["answer"] == "yes"]
            no = [t for t in ts if t["answer"] == "no"]
            n = max(1, per_family // 2)
            out += yes[:n] + no[:n]
        else:
            rng.shuffle(ts)
            out += ts[:per_family]
    return out


def build(out_dir: str, groups: list[tuple[dict, Dials, int]], per_family=2, twin_frac=0.35,
          base_seed="pidtf", save_images=True) -> dict:
    os.makedirs(os.path.join(out_dir, "images"), exist_ok=True)
    rejects = Counter()
    hashes = set()
    sheets, tasks = [], []
    for group, dials, n_sheets in groups:
        gname = group["group"]
        made, attempt = 0, 0
        while made < n_sheets and attempt < n_sheets * 20:
            attempt += 1
            seed = _seed(base_seed, gname, attempt)
            plant = generate(seed, dials)
            h = plant.structure_hash()
            if h in hashes:
                rejects["duplicate_topology"] += 1
                continue
            img, meta = render(plant)
            why = check_sheet(plant, meta)
            if why:
                rejects[why] += 1
                continue
            hashes.add(h)
            made += 1
            sid = f"{gname}-{made:03d}"
            rng = random.Random(seed)
            ts = _sample(generate_tasks(plant, rng), rng, per_family)
            pending = [(plant, sid, img, ts, meta)]
            # mirror twin: same sheet, one transfer line reversed
            if rng.random() < twin_frac:
                twin, flipped = flip_transfer_twin(plant, rng)
                if twin is not None:
                    pairs = twin_questions(plant, twin, rng)
                    if pairs:
                        timg, tmeta = render(twin)
                        tid = sid + "-twin"
                        ta_list, tb_list = [], []
                        for k, (ta, tb) in enumerate(pairs):
                            pid = f"{sid}-pair{k}"
                            ta["twin_pair"] = tb["twin_pair"] = pid
                            ta_list.append(ta)
                            tb_list.append(tb)
                        ts += ta_list
                        pending.append((twin, tid, timg, tb_list, tmeta))
            for p, sheet_id, im, tlist, mt in pending:
                path = os.path.join("images", f"{sheet_id}.png")
                if save_images:
                    im.save(os.path.join(out_dir, path), optimize=True)
                rec = sheet_record(p, sheet_id, group)
                rec["image"] = path
                rec["image_size"] = im.size
                rec["rotation"] = mt.get("rotation", 0.0)
                rec["scale"] = mt["scale"]
                if sheet_id.endswith("-twin"):
                    rec["twin_of"] = sheet_id[:-5]
                    rec["flipped"] = flipped
                sheets.append(rec)
                for k, t in enumerate(tlist):
                    t.update(id=f"{sheet_id}-q{k:02d}", sheet_id=sheet_id, image=path, **group)
                    tasks.append(t)

    tasks = _balance_unpaired(tasks)
    with open(os.path.join(out_dir, "sheets.jsonl"), "w", encoding="utf-8") as f:
        for s in sheets:
            f.write(json.dumps(s) + "\n")
    with open(os.path.join(out_dir, "tasks.jsonl"), "w", encoding="utf-8") as f:
        for t in tasks:
            f.write(json.dumps(t) + "\n")
    manifest = make_manifest(sheets, tasks, rejects, groups, base_seed)
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return manifest


def _balance_unpaired(tasks: list[dict]) -> list[dict]:
    """Single-class line_connected questions (sheets where every pair of lines is connected,
    or none is) skew the yes/no split. Within each group, drop just enough of the majority
    class among those to balance it; paired questions are never dropped."""
    drop = set()
    by_group = defaultdict(list)
    for t in tasks:
        if t["family"] == "line_connected":
            by_group[t["group"]].append(t)
    for ts in by_group.values():
        yes = [t for t in ts if t["answer"] == "yes"]
        no = [t for t in ts if t["answer"] == "no"]
        big, small = (yes, no) if len(yes) > len(no) else (no, yes)
        surplus = len(big) - len(small)
        for t in [t for t in big if t.get("unpaired")][:surplus]:
            drop.add(t["id"])
    return [t for t in tasks if t["id"] not in drop]


def make_manifest(sheets, tasks, rejects, groups, base_seed):
    fam = Counter(t["family"] for t in tasks)
    yn = defaultdict(Counter)
    for t in tasks:
        if t["answer_type"] == "yesno":
            yn[t["family"]][t["answer"]] += 1
    return {
        "generator_version": __version__,
        "base_seed": base_seed,
        "sheets": len(sheets),
        "twin_sheets": sum(1 for s in sheets if s["sheet_id"].endswith("-twin")),
        "tasks": len(tasks),
        "tasks_by_family": dict(fam),
        "yes_no_balance": {k: dict(v) for k, v in yn.items()},
        "rejected_sheets": dict(rejects),
        "groups": [dict(g, dials=d.to_dict(), sheets=n) for g, d, n in groups],
    }


# ------------------------------------------------------------------ suites
def suite_groups(name: str, n: int):
    if name == "levels":
        return [({"group": f"L{lv}", "level": lv}, d, n) for lv, d in LEVELS.items()]
    if name == "sweeps":
        out = []
        for dial, values in SWEEPS.items():
            for v in values:
                out.append(({"group": f"S-{dial}-{v}", "sweep_dial": dial, "sweep_value": v},
                            SWEEP_BASE.with_(**{dial: v}), n))
        return out
    if name == "demo":   # Saathi demo drawings: every pump has a casing drain and a discharge gauge
        return [({"group": f"D{lv}", "level": lv}, LEVELS[lv].with_(drain_prob=1.0, gauge_prob=1.0), n)
                for lv in (2, 3, 4)]
    if name == "quick":
        return [({"group": f"L{lv}", "level": lv}, d, n) for lv, d in LEVELS.items()]
    if name == "full":
        return suite_groups("levels", n) + suite_groups("sweeps", max(1, n // 2))
    raise ValueError(name)
