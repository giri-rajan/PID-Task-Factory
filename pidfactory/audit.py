"""Human check: can a person answer the questions from the image the model actually receives?

  python -m pidfactory audit --data data/levels --out audit          # writes audit/index.html
  (a person who did not write the generator answers it and downloads human_answers.json)
  python -m pidfactory audit-score --data data/levels --answers human_answers.json

The page holds 8 questions per level, one per task family, each image shrunk by the same
factor the API applies before the model sees it (score.api_view_factor). The answer key is NOT
in the page. audit-score writes the replies as a run named `human` so the report and the web
app show human accuracy per level next to the models.
"""
from __future__ import annotations

import html
import json
import os
import random

from PIL import Image

from .harness import load_jsonl
from .score import api_view_factor, score_one
from .tasks import ANSWER_FORMAT

FAMILY_ORDER = ["count", "tag_lookup", "line_connected", "flow_path", "next_equipment",
                "loop_measured", "isolation", "absent"]


def pick_tasks(tasks: list[dict], per_level: int = 8, seed: str = "audit") -> list[dict]:
    rng = random.Random(seed)
    out = []
    for lv in sorted({t["level"] for t in tasks if t.get("level") is not None}):
        pool = [t for t in tasks if t.get("level") == lv]
        rng.shuffle(pool)
        chosen, used_sheets = [], set()
        for fam in FAMILY_ORDER:  # one per family, preferring different sheets
            cand = [t for t in pool if t["family"] == fam and t["sheet_id"] not in used_sheets] or \
                   [t for t in pool if t["family"] == fam]
            if cand:
                chosen.append(cand[0])
                used_sheets.add(cand[0]["sheet_id"])
        rest = [t for t in pool if t not in chosen]
        chosen += rest[: max(0, per_level - len(chosen))]
        out += chosen[:per_level]
    return out


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>P&amp;ID reading check</title>
<style>
 body {{ font: 16px/1.5 system-ui, sans-serif; margin: 0; background: #f4f5f7; color: #1d2127; }}
 main {{ max-width: 1100px; margin: 0 auto; padding: 24px; }}
 .q {{ background: #fff; border: 1px solid #dde1e6; border-radius: 10px; padding: 16px; margin: 0 0 20px; }}
 .img {{ overflow: auto; border: 1px solid #dde1e6; background: #fff; max-height: 80vh; }}
 .img img {{ display: block; image-rendering: auto; }}
 label {{ display: block; font-weight: 600; margin: 12px 0 4px; }}
 input[type=text] {{ width: 100%; max-width: 520px; font: inherit; padding: 8px 10px; border: 1px solid #b8bfc8; border-radius: 6px; }}
 .meta {{ color: #5b6470; font-size: 14px; }}
 button {{ font: inherit; padding: 10px 18px; border-radius: 6px; border: 0; background: #1f4e8c; color: #fff; cursor: pointer; }}
 .bar {{ position: sticky; bottom: 0; background: #fff; border-top: 1px solid #dde1e6; padding: 12px 24px; display: flex; gap: 16px; align-items: center; }}
</style></head><body><main>
<h1>Can you read these drawings?</h1>
<p>Answer each question from the drawing only. Each image is shown at the size the AI model receives it, so
some text is small: zooming the page is fine. If the item asked about is not on the drawing, answer <b>ABSENT</b>.
Leave a box empty if you cannot tell. Your answers stay in this page until you press <b>Download answers</b>.</p>
<label for="who">Your initials</label><input type="text" id="who" autocomplete="off">
{items}
</main>
<div class="bar"><button type="button" id="dl">Download answers</button><span class="meta" id="count"></span></div>
<script>
 const ids = {ids};
 const key = "pid-audit-" + location.pathname;
 const saved = JSON.parse(localStorage.getItem(key) || "{{}}");
 const count = () => document.getElementById("count").textContent =
   ids.filter((i) => document.getElementById("a-" + i).value.trim()).length + " of " + ids.length + " answered";
 for (const i of ids) {{
   const el = document.getElementById("a-" + i);
   if (saved[i]) el.value = saved[i];
   el.addEventListener("input", () => {{ saved[i] = el.value; localStorage.setItem(key, JSON.stringify(saved)); count(); }});
 }}
 count();
 document.getElementById("dl").addEventListener("click", () => {{
   const answers = {{}};
   for (const i of ids) answers[i] = document.getElementById("a-" + i).value.trim();
   const blob = new Blob([JSON.stringify({{ who: document.getElementById("who").value.trim(), answers }}, null, 2)], {{ type: "application/json" }});
   const a = document.createElement("a");
   a.href = URL.createObjectURL(blob); a.download = "human_answers.json"; a.click();
 }});
</script></body></html>
"""


def export_audit(data_dir: str, out_dir: str = "audit", per_level: int = 8) -> str:
    tasks = load_jsonl(os.path.join(data_dir, "tasks.jsonl"))
    sheets = {s["sheet_id"]: s for s in load_jsonl(os.path.join(data_dir, "sheets.jsonl"))}
    chosen = pick_tasks(tasks, per_level)
    os.makedirs(os.path.join(out_dir, "images"), exist_ok=True)
    items = []
    for n, t in enumerate(chosen, 1):
        s = sheets[t["sheet_id"]]
        img_name = f"{t['sheet_id']}.png"
        dst = os.path.join(out_dir, "images", img_name)
        if not os.path.exists(dst):
            im = Image.open(os.path.join(data_dir, s["image"]))
            k = api_view_factor(im.size, "high")
            if k < 1:
                im = im.resize((round(im.size[0] * k), round(im.size[1] * k)), Image.LANCZOS)
            im.save(dst)
        fmt = ANSWER_FORMAT[t["answer_type"]]
        items.append(
            f'<section class="q"><div class="meta">Question {n} of {len(chosen)}</div>'
            f'<div class="img"><img src="images/{html.escape(img_name)}" alt="P&amp;ID drawing {html.escape(t["sheet_id"])}"></div>'
            f'<label for="a-{html.escape(t["id"])}">{html.escape(t["question"])}</label>'
            f'<div class="meta">Answer format: {html.escape(fmt)}, or ABSENT.</div>'
            f'<input type="text" id="a-{html.escape(t["id"])}" autocomplete="off"></section>')
    page = PAGE.format(items="\n".join(items), ids=json.dumps([t["id"] for t in chosen]))
    path = os.path.join(out_dir, "index.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    with open(os.path.join(out_dir, "questions.json"), "w", encoding="utf-8") as f:
        json.dump([t["id"] for t in chosen], f, indent=1)
    return path


def score_audit(data_dir: str, answers_path: str, results_dir: str) -> dict:
    """Store the human's answers as run `human` (image mode) and return accuracy per level."""
    tasks = {t["id"]: t for t in load_jsonl(os.path.join(data_dir, "tasks.jsonl"))}
    with open(answers_path, encoding="utf-8") as f:
        sub = json.load(f)
    os.makedirs(results_dir, exist_ok=True)
    per_level = {}
    with open(os.path.join(results_dir, "human__image.jsonl"), "w", encoding="utf-8") as f:
        for tid, ans in sub["answers"].items():
            t = tasks[tid]
            a = ans.strip()
            if t["answer_type"] == "tagset":
                a = [x.strip() for x in a.replace(";", ",").split(",") if x.strip()]
            rec = {"task_id": tid, "model": "human", "mode": "image", "raw": ans,
                   "answer": a if a else None, "confidence": None, "evidence": [],
                   "meta": {"who": sub.get("who", "")}}
            f.write(json.dumps(rec) + "\n")
            ok = bool(score_one(t, rec)["correct"])
            lv = per_level.setdefault(t["level"], [0, 0])
            lv[0] += ok
            lv[1] += 1
    return {lv: {"correct": k, "n": n, "accuracy": round(k / n, 3)} for lv, (k, n) in sorted(per_level.items())}
