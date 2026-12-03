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
"""
from __future__ import annotations

import json
import os
import re
from collections import defaultdict

from .harness import load_jsonl
from .tasks import ABSENT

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


def score_one(task: dict, reply: dict) -> dict:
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
    ev = {norm_tag(e) for e in reply.get("evidence") or []}
    need = {norm_tag(e) for e in task.get("evidence") or []}
    r["evidence_recall"] = len(ev & need) / len(need) if need else None
    r["grounded_correct"] = bool(r["correct"] and (r["evidence_recall"] is None or r["evidence_recall"] >= 0.5))
    r["confidence"] = reply.get("confidence")
    r["error"] = bool(reply.get("meta", {}).get("error"))
    return r


def _acc(rows, key="correct"):
    rows = [x for x in rows if not x["error"]]
    return round(sum(bool(x[key]) for x in rows) / len(rows), 4) if rows else None


def _ece(rows, bins=10):
    rows = [x for x in rows if x["confidence"] is not None and not x["error"]]
    if not rows:
        return None
    tot = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        bucket = [x for x in rows if lo <= x["confidence"] < hi or (b == bins - 1 and x["confidence"] == 1)]
        if bucket:
            conf = sum(x["confidence"] for x in bucket) / len(bucket)
            acc = sum(x["correct"] for x in bucket) / len(bucket)
            tot += len(bucket) / len(rows) * abs(conf - acc)
    return round(tot, 4)


def summarize(tasks: dict, scored: list[dict], threshold=0.8) -> dict:
    rows = []
    for s in scored:
        t = tasks[s["task_id"]]
        rows.append({**s, "family": t["family"], "risk": t["risk"], "level": t.get("level"),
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
    out["by_family"] = {f: {"n": len(v), "accuracy": _acc(v),
                            "partial": round(sum(x["partial"] for x in v if not x["error"]) / max(1, len([x for x in v if not x["error"]])), 4)}
                        for f, v in sorted(by_fam.items())}
    out["by_level"] = {str(k): {"n": len(v), "accuracy": _acc(v)} for k, v in sorted(by_lvl.items())}
    out["by_family_level"] = {f"{f}|{l}": _acc(v) for (f, l), v in sorted(by_fam_lvl.items())}
    out["by_sweep"] = {d: {val: {"n": len(v), "accuracy": _acc(v)} for val, v in vals.items()}
                       for d, vals in by_sweep.items()}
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
    # a suite without difficulty levels (e.g. one-dial sweeps) has no envelope: report null, not L0
    out["trust_envelope"] = {"threshold": threshold, "max_safe_level": env if by_lvl else None}
    return out


def score_run(data_dir: str, results_dir: str, out_path: str | None = None, threshold=0.8) -> dict:
    tasks = {t["id"]: t for t in load_jsonl(os.path.join(data_dir, "tasks.jsonl"))}
    report = {"data": data_dir, "runs": {}}
    files = sorted(f for f in os.listdir(results_dir) if f.endswith(".jsonl"))
    for fn in files:
        replies = load_jsonl(os.path.join(results_dir, fn))
        scored = [score_one(tasks[r["task_id"]], r) for r in replies if r["task_id"] in tasks]
        key = fn[:-6]
        report["runs"][key] = summarize(tasks, scored, threshold)
        with open(os.path.join(results_dir, key + ".scored.json"), "w") as f:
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
        with open(out_path, "w") as f:
            json.dump(report, f, indent=2)
    return report


def _diff(a, b):
    return None if a is None or b is None else round(a - b, 4)
