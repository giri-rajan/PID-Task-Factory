"""Export suites + results into app/data so the web app runs from static files."""
from __future__ import annotations

import json
import os
import shutil
import time

from .harness import load_jsonl
from .score import score_run, score_one

APP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")


def export(pairs: list[tuple[str, str]], app_dir: str = APP_DIR, threshold=0.8) -> str:
    """pairs = [(data_dir, results_dir), ...]; one suite per pair."""
    out_data = os.path.join(app_dir, "data")
    os.makedirs(out_data, exist_ok=True)
    bundle = {"generated_at": time.strftime("%Y-%m-%d %H:%M"), "threshold": threshold, "suites": {}}
    simulated = set()
    for data_dir, res_dir in pairs:
        name = os.path.basename(data_dir.rstrip("/"))
        sheets = load_jsonl(os.path.join(data_dir, "sheets.jsonl"))
        tasks = load_jsonl(os.path.join(data_dir, "tasks.jsonl"))
        tmap = {t["id"]: t for t in tasks}
        smap = {s["sheet_id"]: s for s in sheets}
        with open(os.path.join(data_dir, "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        img_out = os.path.join(out_data, name, "images")
        os.makedirs(img_out, exist_ok=True)
        light = []
        for s in sheets:
            src = os.path.join(data_dir, s["image"])
            dst = os.path.join(img_out, os.path.basename(s["image"]))
            if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
                shutil.copy2(src, dst)
            light.append({
                "id": s["sheet_id"], "image": f"data/{name}/images/{os.path.basename(s['image'])}",
                "size": s["image_size"], "sheet": [s["width"], s["height"]], "scale": s.get("scale", s["dials"]["resolution"]),
                "rotation": s.get("rotation", 0.0), "group": s["group"], "level": s.get("level"),
                "sweep_dial": s.get("sweep_dial"), "sweep_value": s.get("sweep_value"), "dials": s["dials"],
                "seed": s["seed"], "twin_of": s.get("twin_of"), "flipped": s.get("flipped"),
                "nodes": [[n["tag"], n["kind"], n["x"], n["y"]] for n in s["nodes"] if n["tag"]],
                "crossings": s["crossings"], "connectors": s["connectors"],
            })
        results, report = {}, None
        if res_dir and os.path.isdir(res_dir):
            report = score_run(data_dir, res_dir, os.path.join(res_dir, "report.json"), threshold)
            for fn in sorted(os.listdir(res_dir)):
                if not fn.endswith(".jsonl"):
                    continue
                key = fn[:-6]
                rows = {}
                for r in load_jsonl(os.path.join(res_dir, fn)):
                    t = tmap.get(r["task_id"])
                    if not t:
                        continue
                    sc = score_one(t, r, smap.get(t["sheet_id"]))
                    rows[r["task_id"]] = [r.get("answer"), r.get("confidence"), int(bool(sc["correct"])),
                                          round(sc["partial"], 3), r.get("evidence") or [], int(sc["error"]),
                                          (r.get("meta") or {}).get("answer_prob")]
                    if r.get("meta", {}).get("simulated"):
                        simulated.add(key)
                results[key] = rows
        bundle["suites"][name] = {"manifest": {k: v for k, v in manifest.items() if k != "groups"},
                                  "sheets": light, "tasks": tasks, "results": results, "report": report}
    bundle["simulated_runs"] = sorted(simulated)
    path = os.path.join(out_data, "bundle.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(bundle, f, separators=(",", ":"))
    return path
