"""Copy evidence into samples/ so readers can inspect results without running anything:
each suite's report and charts, plus a few sheets (one per level, one mirror-twin pair)
with their questions, computed answers and every model's replies."""
from __future__ import annotations

import json
import os
import shutil

from .harness import load_jsonl
from .report import run_label


def _sheet_pick(sheets: list[dict]) -> list[dict]:
    pick, seen = [], set()
    for s in sheets:  # first sheet of each level
        lv = s.get("level")
        if lv is not None and lv not in seen and not s.get("twin_of"):
            seen.add(lv)
            pick.append(s)
    twin = next((s for s in sheets if s.get("twin_of")), None)
    if twin:
        orig = next((s for s in sheets if s["sheet_id"] == twin["twin_of"]), None)
        pick += [x for x in (orig, twin) if x and x not in pick]
    return pick


def export_samples(pairs: list[tuple[str, str]], out_dir: str = "samples") -> list[str]:
    made = []
    for data_dir, res_dir in pairs:
        name = os.path.basename(data_dir.rstrip("/"))
        dst = os.path.join(out_dir, name)
        if os.path.isdir(dst):
            shutil.rmtree(dst)
        os.makedirs(dst)
        for fn in ("report.md", "report.json"):
            src = os.path.join(res_dir, fn)
            if os.path.exists(src):
                shutil.copy2(src, os.path.join(dst, fn))
        if os.path.isdir(os.path.join(res_dir, "charts")):
            shutil.copytree(os.path.join(res_dir, "charts"), os.path.join(dst, "charts"))
        shutil.copy2(os.path.join(data_dir, "manifest.json"), os.path.join(dst, "manifest.json"))

        sheets = load_jsonl(os.path.join(data_dir, "sheets.jsonl"))
        if name == "levels" or any(s.get("level") is not None for s in sheets):
            tasks = load_jsonl(os.path.join(data_dir, "tasks.jsonl"))
            replies = {}
            if os.path.isdir(res_dir):
                for fn in sorted(os.listdir(res_dir)):
                    if fn.endswith(".jsonl") and fn.endswith("__image.jsonl") and not fn.startswith(("oracle", "random")):
                        for r in load_jsonl(os.path.join(res_dir, fn)):
                            replies.setdefault(r["task_id"], {})[run_label(fn[:-6])] = {
                                "answer": r.get("answer"), "stated_confidence": r.get("confidence"),
                                "answer_token_prob": (r.get("meta") or {}).get("answer_prob")}
            os.makedirs(os.path.join(dst, "sheets"))
            for s in _sheet_pick(sheets):
                sid = s["sheet_id"]
                shutil.copy2(os.path.join(data_dir, s["image"]), os.path.join(dst, "sheets", f"{sid}.png"))
                qs = [{"id": t["id"], "family": t["family"], "question": t["question"], "answer": t["answer"],
                       "twin_pair": t.get("twin_pair"), "model_replies": replies.get(t["id"], {})}
                      for t in tasks if t["sheet_id"] == sid]
                meta = {"sheet_id": sid, "level": s.get("level"), "dials": s["dials"], "seed": s["seed"],
                        "twin_of": s.get("twin_of"), "flipped_line": s.get("flipped"), "questions": qs}
                with open(os.path.join(dst, "sheets", f"{sid}.json"), "w", encoding="utf-8") as f:
                    json.dump(meta, f, indent=2)
        made.append(dst)
    return made
