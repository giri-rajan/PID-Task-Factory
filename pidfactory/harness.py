"""Run vision-language models on a generated suite.

Providers
  azure:<deployment>   Azure OpenAI deployment (e.g. azure:gpt-4o). Needs env vars
                       AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY, AZURE_OPENAI_API_VERSION
  azure:<dep>@low      same deployment, image sent with detail=low (512 px thumbnail)
  azure:<dep>@tiles    whole drawing plus four zoomed-in overlapping quarters (tests whether
                       the API's image downscaling is what limits small-text reading)
  oracle               returns the true answer (sanity check of the scorer: must score 100%)
  random               type-aware random guesser (chance floor)
  template             reads ONLY the question text and answers by wording rules: a leak
                       detector. It must not beat the share of ABSENT answers per wording.

Modes
  image      question + drawing (normal)
  text_only  question WITHOUT the drawing: measures how much a model can answer from
             priors/tag patterns alone. A good benchmark keeps this near chance.

Results are cached as JSONL (one line per task) so interrupted runs resume for free.
"""
from __future__ import annotations

import base64
import json
import math
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .tasks import ANSWER_FORMAT

SYSTEM = (
    "You are an experienced process engineer reading a Piping and Instrumentation Diagram (P&ID). "
    "Answer strictly from what is drawn. Flow direction is shown by arrowheads on the pipes. "
    "A filled dot marks a pipe junction (connected); pipes that cross without a dot, or with a small "
    "jump-over arc, are NOT connected. If the item the question asks about does not appear on the "
    "drawing, answer exactly ABSENT. Do not guess tags that you cannot read.\n"
    "Reply with JSON only: {\"answer\": <answer>, \"confidence\": <number 0-1>, "
    "\"evidence\": [<tags on the drawing you relied on>]}"
)


def user_prompt(task: dict, text_only: bool) -> str:
    fmt = ANSWER_FORMAT[task["answer_type"]]
    p = f"Question: {task['question']}\nAnswer format: {fmt}, or ABSENT if the item is not on the drawing."
    if text_only:
        p = ("The drawing is NOT available to you. Give your best guess anyway.\n" + p)
    return p


# ------------------------------------------------------------------ providers
class Azure:
    def __init__(self, deployment: str, detail: str = "high", tiles: bool = False):
        from openai import AzureOpenAI
        self.client = AzureOpenAI(
            azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT"],
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            api_version=os.environ.get("AZURE_OPENAI_API_VERSION", "2024-10-21"),
        )
        self.deployment = deployment
        self.detail = detail
        self.tiles = tiles
        self.use_logprobs = True
        self.use_temperature = True
        self.token_param = "max_completion_tokens"

    def ask(self, task, image_path, text_only):
        prompt = user_prompt(task, text_only)
        content = [{"type": "text", "text": prompt}]
        if not text_only:
            with open(image_path, "rb") as f:
                content.append(_image_part(f.read(), self.detail))
            if self.tiles:
                content[0]["text"] = TILE_NOTE + prompt
                for png in make_tiles(image_path):
                    content.append(_image_part(png, "high"))
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]
        for attempt in range(6):
            kw = {self.token_param: 2000}
            if self.use_temperature:
                kw["temperature"] = 0
            if self.use_logprobs:
                kw["logprobs"] = True
            try:
                t0 = time.time()
                r = self.client.chat.completions.create(
                    model=self.deployment, messages=msgs,
                    response_format={"type": "json_object"}, **kw)
                txt = r.choices[0].message.content or ""
                usage = r.usage.model_dump() if r.usage else {}
                meta = {"latency_s": round(time.time() - t0, 2), "usage": usage}
                lp = getattr(r.choices[0], "logprobs", None)
                if lp and lp.content:
                    meta["answer_prob"] = answer_prob(txt, [(t.token, t.logprob) for t in lp.content])
                return txt, meta
            except Exception as e:  # adapt to model-specific parameter support, back off on limits
                msg = str(e)
                if "logprobs" in msg and self.use_logprobs:
                    self.use_logprobs = False
                    continue
                if "temperature" in msg and self.use_temperature:
                    self.use_temperature = False
                    continue
                if "max_completion_tokens" in msg and self.token_param == "max_completion_tokens":
                    self.token_param = "max_tokens"
                    continue
                if "content_filter" in msg or "ResponsibleAIPolicyViolation" in msg:
                    return "", {"error": "content_filter"}
                if any(k in msg for k in ("429", "RateLimit", "timeout", "Timeout", "500", "502", "503")):
                    time.sleep(min(60, 2 ** attempt + random.random()))
                    continue
                return "", {"error": msg[:300]}
        return "", {"error": "retries_exhausted"}


TILE_NOTE = ("You get the whole drawing first, then four zoomed-in quarters of it (top-left, top-right, "
             "bottom-left, bottom-right) that overlap slightly. Use the quarters to read small text.\n")


def _image_part(png: bytes, detail: str) -> dict:
    b64 = base64.b64encode(png).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}", "detail": detail}}


def make_tiles(image_path: str, overlap: float = 0.08, target_short: int = 768, max_up: float = 2.0) -> list[bytes]:
    """Four overlapping quarters, each enlarged so its short side reaches the API's 768 px
    (at most 2x), so small tags cover more of the model's vision patches."""
    import io
    from PIL import Image
    im = Image.open(image_path).convert("RGB")
    w, h = im.size
    out = []
    for fy in (0, 1):
        for fx in (0, 1):
            x0 = max(0, int(w * (fx * 0.5 - overlap)))
            x1 = min(w, int(w * (fx * 0.5 + 0.5 + overlap)))
            y0 = max(0, int(h * (fy * 0.5 - overlap)))
            y1 = min(h, int(h * (fy * 0.5 + 0.5 + overlap)))
            t = im.crop((x0, y0, x1, y1))
            k = min(max_up, max(1.0, target_short / min(t.size)))
            if k > 1:
                t = t.resize((round(t.size[0] * k), round(t.size[1] * k)), Image.LANCZOS)
            buf = io.BytesIO()
            t.save(buf, format="PNG")
            out.append(buf.getvalue())
    return out


def answer_prob(txt: str, tokens: list[tuple[str, float]]) -> float | None:
    """Probability the model gave to the tokens of its "answer" value (temperature-0 decode).
    A real confidence signal, unlike the self-reported confidence field."""
    m = re.search(r'"answer"\s*:\s*', txt)
    if not m:
        return None
    start = m.end()
    end_m = re.search(r',\s*"(confidence|evidence)"', txt[start:])
    end = start + end_m.start() if end_m else len(txt)
    pos, total, used = 0, 0.0, False
    for tok, lp in tokens:
        a, b = pos, pos + len(tok)
        pos = b
        if b > start and a < end and tok.strip(' "[],'):
            total += lp
            used = True
    return round(min(1.0, math.exp(total)), 4) if used else None


class Oracle:
    def ask(self, task, image_path, text_only):
        return json.dumps({"answer": task["answer"], "confidence": 1.0, "evidence": task["evidence"]}), {}


TAG_PAT = re.compile(r"'[^']*'|\b[A-Z]{1,4}-\d+\b")


def wording(question: str) -> str:
    """Question text with every tag and connector label replaced by X."""
    return TAG_PAT.sub("X", question)


# Wordings that generator 0.1 used ONLY for items not on the drawing (found by tabulating
# its levels and sweeps suites). Frozen here so the same rules can be run on any suite.
ABSENT_ONLY_V01 = {
    "Following the flow arrows, which equipment item does pump X discharge into first?",
    "Following the flow arrows from hand valve X, which pump or equipment item does the fluid reach first?",
}


class Template:
    """Text-only leak detector: ABSENT for a wording that was absent-only in generator 0.1,
    otherwise a fixed guess per answer type. Never looks at the drawing or the answer key."""
    FIXED = {"yesno": "no", "int": 2, "tag": "UNKNOWN", "tagset": []}   # tag guess never scores

    def ask(self, task, image_path, text_only):
        if wording(task["question"]) in ABSENT_ONLY_V01:
            a = "ABSENT"
        else:
            a = self.FIXED.get(task["answer_type"])
        return json.dumps({"answer": a, "confidence": 1.0, "evidence": []}), {}


class RandomGuess:
    def __init__(self, sheets):
        self.tags = {s["sheet_id"]: [n["tag"] for n in s["nodes"] if n["tag"]] for s in sheets}

    def ask(self, task, image_path, text_only):
        rng = random.Random(task["id"])
        tags = self.tags[task["sheet_id"]]
        at = task["answer_type"]
        if rng.random() < 0.1:
            a = "ABSENT"
        elif at == "int":
            a = rng.randint(0, 20)
        elif at == "yesno":
            a = rng.choice(["yes", "no"])
        elif at == "tag":
            a = rng.choice(tags)
        else:
            hv = [t for t in tags if t.startswith("HV")]
            a = rng.sample(hv, min(len(hv), rng.randint(1, 3)))
        return json.dumps({"answer": a, "confidence": rng.random(), "evidence": []}), {}


class Simulated:
    """A FAKE model for building and testing the app before real runs exist.
    Its accuracy falls with sheet difficulty and it makes plausible mistakes
    (misses bypass valves, invents tags, flips arrows). Its results are always
    labelled SIMULATED in reports and in the app. Never present them as real."""

    PROFILES = {"frontier": (1.02, 0.55), "small": (0.92, 0.95)}
    FAMILY_EASE = {"count": -0.08, "tag_lookup": 0.0, "line_connected": -0.05, "flow_path": -0.04,
                   "next_equipment": -0.02, "loop_measured": 0.0, "isolation": -0.12, "absent": -0.18}

    def __init__(self, name, sheets):
        self.base, self.strength = self.PROFILES.get(name, (0.9, 0.9))
        self.sheets = {s["sheet_id"]: s for s in sheets}

    @staticmethod
    def difficulty(d):
        return (0.18 * (d["rows"] - 2) / 4 + 0.18 * d["transfer_lines"] / 6 + 0.22 * max(0, 18 - d["tag_font_px"]) / 10
                + 0.17 * (1 - d["resolution"]) / 0.65 + 0.15 * d["noise"] + 0.05 * d["rotation_deg"] / 3
                + 0.05 * (d["crossing_style"] == "plain"))

    def ask(self, task, image_path, text_only):
        s = self.sheets[task["sheet_id"]]
        rng = random.Random(f"{task['id']}|{self.base}|{text_only}")
        p = self.base + self.FAMILY_EASE[task["family"]] - self.strength * self.difficulty(s["dials"])
        if text_only:
            p = 0.15 if task["answer_type"] != "yesno" else 0.5
        ok = rng.random() < max(0.02, min(0.99, p))
        tags = [n["tag"] for n in s["nodes"] if n["tag"]]
        gt = task["answer"]
        if ok:
            a, conf, ev = gt, rng.uniform(0.75, 0.99), task["evidence"]
        else:
            conf = rng.uniform(0.55, 0.97)
            ev = task["evidence"][:1]
            at = task["answer_type"]
            if gt == "ABSENT":
                a = rng.choice([t for t in tags if t[0] in "TVEP"] or tags)
            elif at == "int":
                a = max(0, gt + rng.choice([-2, -1, 1, 2]))
            elif at == "yesno":
                a = "no" if gt == "yes" else "yes"
            elif at == "tag":
                a = rng.choice([t for t in tags if t != gt and t[0] == gt[0]] or ["ABSENT"])
            else:
                a = gt[:-1] if len(gt) > 1 else gt + [rng.choice([t for t in tags if t.startswith("HV")])]
        return json.dumps({"answer": a, "confidence": round(conf, 2), "evidence": ev}), {"simulated": True}


def make_provider(spec: str, sheets, detail="high"):
    if spec == "oracle":
        return Oracle()
    if spec == "random":
        return RandomGuess(sheets)
    if spec == "template":
        return Template()
    if spec.startswith("simulated:"):
        return Simulated(spec.split(":", 1)[1], sheets)
    if spec.startswith("azure:"):
        dep, _, variant = spec.split(":", 1)[1].partition("@")
        if variant not in ("", "low", "tiles"):
            raise ValueError(f"unknown variant @{variant} (use @low or @tiles)")
        return Azure(dep, detail="low" if variant == "low" else detail, tiles=variant == "tiles")
    raise ValueError(f"unknown model spec {spec!r} (use azure:<deployment>, oracle, random or template)")


# ------------------------------------------------------------------ parsing
def parse_reply(txt: str) -> dict:
    if not txt:
        return {"answer": None, "confidence": None, "evidence": [], "parse_error": True}
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        d = json.loads(m.group(0) if m else txt)
        conf = d.get("confidence")
        try:
            conf = max(0.0, min(1.0, float(conf)))
        except (TypeError, ValueError):
            conf = None
        ev = d.get("evidence") or []
        if isinstance(ev, str):
            ev = [ev]
        return {"answer": d.get("answer"), "confidence": conf, "evidence": [str(x) for x in ev]}
    except Exception:
        return {"answer": txt.strip(), "confidence": None, "evidence": [], "parse_error": True}


# ------------------------------------------------------------------ runner
def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def run(data_dir: str, model: str, out_dir: str, text_only=False, limit=None, workers=4,
        detail="high", families=None, seed=0, dials=None, levels=None) -> str:
    tasks = load_jsonl(os.path.join(data_dir, "tasks.jsonl"))
    sheets = load_jsonl(os.path.join(data_dir, "sheets.jsonl"))
    if families:
        tasks = [t for t in tasks if t["family"] in families]
    if dials:
        tasks = [t for t in tasks if t.get("sweep_dial") in dials]
    if levels:
        tasks = [t for t in tasks if t.get("level") in levels]
    if limit:
        rng = random.Random(seed)
        rng.shuffle(tasks)
        tasks = tasks[:limit]
    provider = make_provider(model, sheets, detail)
    os.makedirs(out_dir, exist_ok=True)
    mode = "text_only" if text_only else "image"
    safe = model.replace(":", "_").replace("/", "_").replace("@", "_")
    path = os.path.join(out_dir, f"{safe}__{mode}.jsonl")
    done = set()
    if os.path.exists(path):
        done = {r["task_id"] for r in load_jsonl(path) if not r.get("meta", {}).get("error")}
        # rewrite without errored rows so they are retried
        keep = [r for r in load_jsonl(path) if r["task_id"] in done]
        with open(path, "w", encoding="utf-8") as f:
            for r in keep:
                f.write(json.dumps(r) + "\n")
    todo = [t for t in tasks if t["id"] not in done]
    print(f"[{model} | {mode}] {len(todo)} to run, {len(done)} cached -> {path}")
    lock = threading.Lock()

    def one(t):
        txt, meta = provider.ask(t, os.path.join(data_dir, t["image"]), text_only)
        rec = {"task_id": t["id"], "model": model, "mode": mode, "raw": txt, **parse_reply(txt), "meta": meta}
        with lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        return rec

    n_err = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, t) for t in todo]
        for i, fu in enumerate(as_completed(futs), 1):
            r = fu.result()
            if r["meta"].get("error"):
                n_err += 1
            if i % 25 == 0 or i == len(futs):
                print(f"  {i}/{len(futs)} done ({n_err} errors)")
    return path
