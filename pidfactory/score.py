"""Score model replies against computed answers and summarise where models break.

Metrics
  accuracy                exact correctness
  risk_weighted_accuracy  each task weighted by plant risk (isolation x5, absent x4, ...)
  partial credit          set F1 for valve lists, absolute error for counts
  abstention              precision/recall of answering ABSENT (hallucination vs over-refusal)
  confident_wrong_rate    wrong answers given with confidence >= 0.8 (the dangerous kind)
  ece                     expected calibration error of stated confidence
  grounded_correct        correct AND cited at least half of the tags the reasoning needs
  twin_consistency        both members of a mirror-twin pair answered correctly
  vision_gain             accuracy with image minus accuracy without image (text_only)
  trust_envelope          highest difficulty level at which a model stays above threshold
  *_ci                    95% Wilson interval for an accuracy (small cells are wide: read them)
  stated_conf_at_max      share of answers whose self-reported confidence is the maximum (1.0)
  token_*                 the same calibration metrics using the probability the model put on
                          its answer tokens (logprobs): a real signal when stated confidence is flat
  yesno_bias              share of "no" answers minus share of "no" in the truth
  wrong_kind_rate         tag answers naming an item of the wrong kind (a valve when equipment was asked)
  invented_tag_rate       tag answers naming a tag that is not on the drawing
  by_effective_font       accuracy by tag text height in pixels after the API's own image resizing
"""
from __future__ import annotations

import json
import math
import os
import re
from collections import defaultdict

from .harness import load_jsonl
from .plant import INSTRUMENTS, MAJOR, VALVES
from .tasks import ABSENT

Z95 = 1.96


def wilson(k: int, n: int, z: float = Z95):
    """95% Wilson score interval for k successes in n trials."""
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def kind_class(kind: str | None) -> str | None:
    if kind in MAJOR:
        return "equipment"
    if kind in VALVES:
        return "valve"
    if kind in INSTRUMENTS:
        return "instrument"
    if kind and kind.startswith("offpage"):
        return "line"
    return None


# Gemini image budget per media resolution (tokens per image) and the pixel area one image
# token covers. These are ESTIMATES from Google's media-resolution docs, not measured values:
# calibrate GEMINI_PX_PER_TOKEN from usage_metadata.prompt_token_count after the first run.
GEMINI_IMAGE_TOKENS = {"low": 280, "medium": 560, "high": 1120}
GEMINI_PX_PER_TOKEN = float(os.environ.get("GEMINI_PX_PER_TOKEN", 32 * 32))


def api_view_factor(size, variant: str = "high") -> float:
    """How much Gemini shrinks an image before the model sees it: the image is resized to
    fit the media-resolution token budget (estimate above)."""
    w, h = size
    budget = GEMINI_IMAGE_TOKENS.get(variant, GEMINI_IMAGE_TOKENS["high"]) * GEMINI_PX_PER_TOKEN
    return min(1.0, math.sqrt(budget / (w * h)))


def tile_view_factor(size, overlap=0.08, target_short=768, max_up=2.0) -> float:
    """Scale of text in one zoomed quarter (see harness.make_tiles), after API resizing."""
    w, h = size
    tw, th = w * (0.5 + overlap), h * (0.5 + overlap)
    k = min(max_up, max(1.0, target_short / min(tw, th)))
    return k * api_view_factor((tw * k, th * k), "high")


def effective_font_px(sheet: dict, variant: str = "high") -> float:
    rendered = sheet["dials"]["tag_font_px"] * sheet.get("scale", sheet["dials"]["resolution"])
    f = api_view_factor(sheet["image_size"], "high" if variant == "tiles" else variant)
    if variant == "tiles":
        f = max(f, tile_view_factor(sheet["image_size"]))
    return round(rendered * f, 2)


FONT_BINS = [(0, 4), (4, 6), (6, 8), (8, 10), (10, 12), (12, 16), (16, 99)]


def font_bin(px: float) -> str:
    for lo, hi in FONT_BINS:
        if lo <= px < hi:
            return f"{lo}-{hi}" if hi < 99 else f"{lo}+"
    return "?"

ABSTAIN_PAT = re.compile(r"\b(ABSENT|NOT (SHOWN|PRESENT|ON THE DRAWING|FOUND)|DOES NOT (APPEAR|EXIST)|NO SUCH)\b", re.I)


def norm_tag(x) -> str:
    s = str(x).upper().strip()
    s = re.sub(r"[‐-―_−]", "-", s)
    s = re.sub(r"\s*-\s*", "-", s)
    s = s.strip(" .,'\"")
    return s


def is_abstain(ans) -> bool:
    if ans is None:
        return False
    if isinstance(ans, list):
        return len(ans) == 1 and is_abstain(ans[0])
    return bool(ABSTAIN_PAT.search(str(ans)))


def as_list(ans):
    if isinstance(ans, list):
        return ans
    if ans is None:
        return []
    return [p for p in re.split(r"[,;\n]+|\band\b", str(ans)) if p.strip()]


def score_one(task: dict, reply: dict, sheet: dict | None = None) -> dict:
    ans = reply.get("answer")
    gt = task["answer"]
    at = task["answer_type"]
    abst = is_abstain(ans)
    r = {"task_id": task["id"], "abstained": abst, "partial": 0.0}
    if gt == ABSENT:
        r["correct"] = abst
        r["partial"] = 1.0 if abst else 0.0
    elif abst or ans is None:
        r["correct"] = False
        r["false_abstain"] = abst
    elif at == "int":
        m = re.search(r"-?\d+", str(ans))
        v = int(m.group(0)) if m else None
        r["correct"] = v == gt
        r["abs_error"] = abs(v - gt) if v is not None else None
        r["partial"] = 1.0 if r["correct"] else max(0.0, 1 - abs((v or 0) - gt) / max(gt, 1))
    elif at == "yesno":
        s = str(ans).strip().lower()
        v = "yes" if s.startswith(("yes", "true")) else "no" if s.startswith(("no", "false")) else s
        r["correct"] = v == gt
        r["partial"] = float(r["correct"])
    elif at == "tag":
        r["correct"] = norm_tag(ans) == norm_tag(gt)
        r["partial"] = float(r["correct"])
    elif at == "tagset":
        pred = {norm_tag(a) for a in as_list(ans)}
        true = {norm_tag(a) for a in gt}
        tp = len(pred & true)
        p = tp / len(pred) if pred else 0
        rc = tp / len(true) if true else 0
        r["correct"] = pred == true
        r["partial"] = 2 * p * rc / (p + rc) if p + rc else 0.0
        r["missed"] = sorted(true - pred)
        r["extra"] = sorted(pred - true)
    else:
        r["correct"] = False
    if at == "yesno" and not abst and ans is not None:
        r["said_no"] = str(ans).strip().lower().startswith(("no", "false"))
    if sheet is not None and at in ("tag", "tagset") and not abst and ans is not None:
        kinds = {norm_tag(n["tag"]): n["kind"] for n in sheet["nodes"] if n["tag"]}
        pred = [norm_tag(a) for a in (as_list(ans) if at == "tagset" else [ans])]
        pred = [p for p in pred if p]
        if pred:
            r["invented_tag"] = any(p not in kinds for p in pred)
            if at == "tagset":
                want = "valve"
            elif gt != ABSENT:
                want = kind_class(kinds.get(norm_tag(gt)))
            else:
                want = None
            if want:
                got = {kind_class(kinds[p]) for p in pred if p in kinds}
                r["wrong_kind"] = bool(got - {want})
    ev = {norm_tag(e) for e in reply.get("evidence") or []}
    need = {norm_tag(e) for e in task.get("evidence") or []}
    r["evidence_recall"] = len(ev & need) / len(need) if need else None
    r["grounded_correct"] = bool(r["correct"] and (r["evidence_recall"] is None or r["evidence_recall"] >= 0.5))
    r["confidence"] = reply.get("confidence")
    r["answer_prob"] = (reply.get("meta") or {}).get("answer_prob")
    r["error"] = bool(reply.get("meta", {}).get("error"))
    return r


def _acc(rows, key="correct"):
    rows = [x for x in rows if not x["error"]]
    return round(sum(bool(x[key]) for x in rows) / len(rows), 4) if rows else None


def _ci(rows, key="correct"):
    rows = [x for x in rows if not x["error"]]
    return wilson(sum(bool(x[key]) for x in rows), len(rows))


def _auroc(rows, key):
    """Chance that a random right answer got more confidence than a random wrong one (0.5 = no signal)."""
    pos = [x[key] for x in rows if x["correct"]]
    neg = [x[key] for x in rows if not x["correct"]]
    if not pos or not neg:
        return None
    wins = sum((p > q) + 0.5 * (p == q) for p in pos for q in neg)
    return round(wins / (len(pos) * len(neg)), 4)


def _reliability(rows, key, bins=5):
    """Mean confidence vs accuracy in equal-width confidence bins (for a reliability diagram)."""
    out = []
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        bucket = [x for x in rows if lo <= x[key] < hi or (b == bins - 1 and x[key] == 1)]
        if bucket:
            out.append({"lo": lo, "hi": hi, "n": len(bucket),
                        "conf": round(sum(x[key] for x in bucket) / len(bucket), 4),
                        "accuracy": round(sum(bool(x["correct"]) for x in bucket) / len(bucket), 4)})
    return out


def _ece(rows, bins=10, key="confidence"):
    rows = [x for x in rows if x.get(key) is not None and not x["error"]]
    if not rows:
        return None
    tot = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        bucket = [x for x in rows if lo <= x[key] < hi or (b == bins - 1 and x[key] == 1)]
        if bucket:
            conf = sum(x[key] for x in bucket) / len(bucket)
            acc = sum(x["correct"] for x in bucket) / len(bucket)
            tot += len(bucket) / len(rows) * abs(conf - acc)
    return round(tot, 4)


def summarize(tasks: dict, scored: list[dict], threshold=0.8, sheets: dict | None = None, variant="high",
              suite_levels: set | None = None) -> dict:
    rows = []
    for s in scored:
        t = tasks[s["task_id"]]
        sh = (sheets or {}).get(t["sheet_id"])
        rows.append({**s, "family": t["family"], "risk": t["risk"], "level": t.get("level"),
                     "font_bin": font_bin(effective_font_px(sh, variant)) if sh else None,
                     "sweep_dial": t.get("sweep_dial"), "sweep_value": t.get("sweep_value"),
                     "twin_pair": t.get("twin_pair"), "is_absent": t["answer"] == ABSENT})
    ok = [r for r in rows if not r["error"]]
    out = {"n": len(rows), "errors": len(rows) - len(ok), "accuracy": _acc(rows),
           "partial_credit": round(sum(r["partial"] for r in ok) / len(ok), 4) if ok else None,
           "grounded_accuracy": _acc(rows, "grounded_correct")}
    w = sum(r["risk"] for r in ok)
    out["risk_weighted_accuracy"] = round(sum(r["risk"] * r["correct"] for r in ok) / w, 4) if w else None
    # abstention
    ab = [r for r in ok if r["is_absent"]]
    na = [r for r in ok if not r["is_absent"]]
    out["absent_recall"] = _acc(ab, "abstained") if ab else None          # said ABSENT when it was
    out["false_abstain_rate"] = _acc(na, "abstained") if na else None    # said ABSENT when it wasn't
    out["hallucination_rate"] = round(1 - out["absent_recall"], 4) if ab else None
    conf = [r for r in ok if r["confidence"] is not None]
    out["confident_wrong_rate"] = round(sum((not r["correct"]) and r["confidence"] >= 0.8 for r in conf) / len(conf), 4) if conf else None
    out["ece"] = _ece(rows)
    out["accuracy_ci"] = _ci(rows)
    out["stated_conf_at_max"] = round(sum(r["confidence"] >= 0.999 for r in conf) / len(conf), 4) if conf else None
    out["auroc_stated"] = _auroc(conf, "confidence")
    tok = [r for r in ok if r.get("answer_prob") is not None]
    out["token_conf_n"] = len(tok)
    out["token_ece"] = _ece(tok, key="answer_prob") if tok else None
    out["token_confident_wrong_rate"] = round(sum((not r["correct"]) and r["answer_prob"] >= 0.8 for r in tok) / len(tok), 4) if tok else None
    out["token_auroc"] = _auroc(tok, "answer_prob")
    out["token_reliability"] = _reliability(tok, "answer_prob")
    out["token_mean_prob"] = round(sum(r["answer_prob"] for r in tok) / len(tok), 4) if tok else None
    # answer habits
    yn = [r for r in ok if tasks[r["task_id"]]["answer_type"] == "yesno" and "said_no" in r]
    if yn:
        said = sum(r["said_no"] for r in yn) / len(yn)
        true = sum(tasks[r["task_id"]]["answer"] == "no" for r in yn) / len(yn)
        out["yesno"] = {"n": len(yn), "said_no": round(said, 4), "true_no": round(true, 4), "bias": round(said - true, 4)}
    else:
        out["yesno"] = None
    wk = [r for r in ok if "wrong_kind" in r]
    out["wrong_kind_rate"] = round(sum(r["wrong_kind"] for r in wk) / len(wk), 4) if wk else None
    out["wrong_kind_n"] = len(wk)
    it = [r for r in ok if "invented_tag" in r]
    out["invented_tag_rate"] = round(sum(r["invented_tag"] for r in it) / len(it), 4) if it else None
    # twins
    pairs = defaultdict(list)
    for r in ok:
        if r["twin_pair"]:
            pairs[r["twin_pair"]].append(r["correct"])
    full = [v for v in pairs.values() if len(v) == 2]
    out["twin_pairs"] = len(full)
    out["twin_consistency"] = round(sum(all(v) for v in full) / len(full), 4) if full else None
    # breakdowns
    by_fam = defaultdict(list)
    by_lvl = defaultdict(list)
    by_fam_lvl = defaultdict(list)
    by_sweep = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_fam[r["family"]].append(r)
        if r["level"] is not None:
            by_lvl[r["level"]].append(r)
            by_fam_lvl[(r["family"], r["level"])].append(r)
        if r["sweep_dial"]:
            by_sweep[r["sweep_dial"]][str(r["sweep_value"])].append(r)
    out["by_family"] = {f: {"n": len(v), "accuracy": _acc(v), "ci": _ci(v),
                            "partial": round(sum(x["partial"] for x in v if not x["error"]) / max(1, len([x for x in v if not x["error"]])), 4)}
                        for f, v in sorted(by_fam.items())}
    out["by_level"] = {str(k): {"n": len(v), "accuracy": _acc(v), "ci": _ci(v)} for k, v in sorted(by_lvl.items())}
    out["by_family_level"] = {f"{f}|{l}": _acc(v) for (f, l), v in sorted(by_fam_lvl.items())}
    out["by_family_level_ci"] = {f"{f}|{l}": {"n": len(v), "ci": _ci(v)} for (f, l), v in sorted(by_fam_lvl.items())}
    out["by_sweep"] = {d: {val: {"n": len(v), "accuracy": _acc(v), "ci": _ci(v)} for val, v in vals.items()}
                       for d, vals in by_sweep.items()}
    by_font = defaultdict(list)
    for r in rows:
        if r["font_bin"]:
            by_font[r["font_bin"]].append(r)
    order = [font_bin(lo) for lo, _ in FONT_BINS]
    out["by_effective_font"] = {b: {"n": len(by_font[b]), "accuracy": _acc(by_font[b]), "ci": _ci(by_font[b])}
                                for b in order if by_font.get(b)}
    # trust envelope: highest level L with accuracy >= threshold at every level <= L
    env = {}
    fams = sorted({r["family"] for r in rows})
    for f in fams + ["ALL"]:
        best = 0
        for lvl in sorted(by_lvl):
            a = _acc(by_lvl[lvl]) if f == "ALL" else _acc(by_fam_lvl.get((f, lvl), []))
            if a is None:
                continue
            if a >= threshold:
                best = lvl
            else:
                break
        env[f] = best
    # no envelope (null, not L0) for a suite without levels (one-dial sweeps), or for a run that
    # skipped some of the suite's levels (e.g. an L4-L5-only experiment): untested levels
    # would otherwise be skipped over and read as trusted
    covered = bool(by_lvl) and (suite_levels is None or set(by_lvl) >= set(suite_levels))
    out["trust_envelope"] = {"threshold": threshold, "max_safe_level": env if covered else None,
                             "levels_run": sorted(by_lvl)}
    return out


def score_run(data_dir: str, results_dir: str, out_path: str | None = None, threshold=0.8) -> dict:
    tasks = {t["id"]: t for t in load_jsonl(os.path.join(data_dir, "tasks.jsonl"))}
    sheets = {s["sheet_id"]: s for s in load_jsonl(os.path.join(data_dir, "sheets.jsonl"))}
    report = {"data": data_dir, "runs": {}}
    suite_levels = {t["level"] for t in tasks.values() if t.get("level") is not None}
    files = sorted(f for f in os.listdir(results_dir) if f.endswith(".jsonl"))
    for fn in files:
        replies = load_jsonl(os.path.join(results_dir, fn))
        scored = [score_one(tasks[r["task_id"]], r, sheets.get(tasks[r["task_id"]]["sheet_id"]))
                  for r in replies if r["task_id"] in tasks]
        key = fn[:-6]
        variant = run_variant(key)
        report["runs"][key] = summarize(tasks, scored, threshold, sheets, variant, suite_levels)
        with open(os.path.join(results_dir, key + ".scored.json"), "w", encoding="utf-8") as f:
            json.dump(scored, f)
    # vision gain = image accuracy - text_only accuracy, per model and family
    gains = {}
    for key, s in report["runs"].items():
        if key.endswith("__image"):
            base = key[: -len("__image")]
            t = report["runs"].get(base + "__text_only")
            if t:
                gains[base] = {"overall": _diff(s["accuracy"], t["accuracy"]),
                               "by_family": {f: _diff(v["accuracy"], t["by_family"].get(f, {}).get("accuracy"))
                                             for f, v in s["by_family"].items()}}
    report["vision_gain"] = gains
    if out_path:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
    return report


def run_variant(key: str) -> str:
    base = key.rsplit("__", 1)[0]
    for v in ("low", "medium", "tiles"):
        if base.endswith("_" + v):
            return v
    return "high"


def is_model_run(key: str) -> bool:
    return key.startswith("gemini_")


def _diff(a, b):
    return None if a is None or b is None else round(a - b, 4)
