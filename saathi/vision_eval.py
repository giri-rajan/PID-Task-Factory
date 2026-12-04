"""Score the Vision agent against the generator's ground truth (`pidfactory extract-score`).

For each sheet: tag precision/recall/F1, kind accuracy on matched tags, connection F1 on
the tag-level graph (untagged tees and check valves contracted away, direction kept),
and isolation agreement: for every isolation task on the sheet, does isolation_set on the
vision graph give exactly the true valve set? Isolation agreement per level, with Wilson
intervals, becomes the `vision|<level>` cells of the trust table."""
from __future__ import annotations

import json
import os
import random

import networkx as nx

from pidfactory.harness import load_jsonl
from pidfactory.plant import Plant
from pidfactory.score import norm_tag, wilson
from pidfactory.tasks import isolation_set


def tag_graph(rec: dict) -> nx.DiGraph:
    """Directed graph between tagged process items; untagged nodes contracted."""
    p = Plant.from_record(rec)
    g = p.process_graph()
    tg = nx.DiGraph()
    tagged = {n for n in g if p.nodes[n].tag}
    for s in tagged:
        stack, seen = [s], {s}
        while stack:
            u = stack.pop()
            for v in g.successors(u):
                if v in seen:
                    continue
                seen.add(v)
                if v in tagged:
                    tg.add_edge(norm_tag(p.nodes[s].tag), norm_tag(p.nodes[v].tag))
                else:
                    stack.append(v)
    return tg


def _f1(tp, fp, fn):
    pr = tp / (tp + fp) if tp + fp else 1.0
    rc = tp / (tp + fn) if tp + fn else 1.0
    return round(2 * pr * rc / (pr + rc), 4) if pr + rc else 0.0, round(pr, 4), round(rc, 4)


def score_sheet(truth: dict, read: dict, tasks: list[dict]) -> dict:
    tt = {norm_tag(n["tag"]): n["kind"] for n in truth["nodes"] if n.get("tag")}
    rt = {norm_tag(n["tag"]): n["kind"] for n in read["nodes"] if n.get("tag")}
    tp = len(tt.keys() & rt.keys())
    tag_f1, tag_p, tag_r = _f1(tp, len(rt.keys() - tt.keys()), len(tt.keys() - rt.keys()))
    kind_ok = sum(1 for t in tt.keys() & rt.keys() if tt[t] == rt[t])
    ge, gr = set(tag_graph(truth).edges), set(tag_graph(read).edges)
    edge_f1, edge_p, edge_r = _f1(len(ge & gr), len(gr - ge), len(ge - gr))
    rp = Plant.from_record(read)
    iso = []
    for t in tasks:
        if t["family"] != "isolation":
            continue
        n = rp.by_tag(t["target"])
        got = sorted(isolation_set(rp, n.id) or []) if n else None
        iso.append({"task_id": t["id"], "target": t["target"], "truth": t["answer"], "read": got,
                    "agree": got == t["answer"]})
    return {"sheet_id": truth["sheet_id"], "level": truth.get("level"), "tag_f1": tag_f1, "tag_precision": tag_p,
            "tag_recall": tag_r, "kind_accuracy": round(kind_ok / tp, 4) if tp else None, "edge_f1": edge_f1,
            "edge_precision": edge_p, "edge_recall": edge_r, "isolation": iso,
            "missed_tags": sorted(tt.keys() - rt.keys())[:20], "invented_tags": sorted(rt.keys() - tt.keys())[:20]}


def extract_score(data_dir: str, out_dir: str, limit: int | None = None, model: str | None = None,
                  levels=None, parse_fn=None, seed: int = 0, trust_table: str | None = None) -> dict:
    """Parse sheets with the Vision agent (cached in out_dir/vision_graphs.jsonl) and score them."""
    from .tools.vision import parse_sheet
    parse_fn = parse_fn or (lambda rec, path: parse_sheet(path, rec["sheet_id"], level=rec.get("level"), model=model))
    sheets = [s for s in load_jsonl(os.path.join(data_dir, "sheets.jsonl")) if not s["sheet_id"].endswith("-twin")]
    if levels:
        sheets = [s for s in sheets if s.get("level") in levels]
    tasks = load_jsonl(os.path.join(data_dir, "tasks.jsonl"))
    if limit:
        random.Random(seed).shuffle(sheets)
        sheets = sheets[:limit]
    os.makedirs(out_dir, exist_ok=True)
    cache_path = os.path.join(out_dir, "vision_graphs.jsonl")
    cache = {r["sheet_id"]: r for r in load_jsonl(cache_path)} if os.path.exists(cache_path) else {}
    rows = []
    for s in sheets:
        if s["sheet_id"] not in cache:
            try:
                read = parse_fn(s, os.path.join(data_dir, s["image"]))
            except Exception as e:
                print(f"  {s['sheet_id']}: parse failed: {str(e)[:120]}")
                continue
            cache[s["sheet_id"]] = read
            with open(cache_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(read) + "\n")
        rows.append(score_sheet(s, cache[s["sheet_id"]], [t for t in tasks if t["sheet_id"] == s["sheet_id"]]))
        print(f"  {s['sheet_id']}: tags F1 {rows[-1]['tag_f1']:.2f}, edges F1 {rows[-1]['edge_f1']:.2f}")
    by_level = {}
    for lv in sorted({r["level"] for r in rows if r["level"] is not None}):
        rr = [r for r in rows if r["level"] == lv]
        iso = [i for r in rr for i in r["isolation"]]
        k = sum(i["agree"] for i in iso)
        by_level[lv] = {"sheets": len(rr), "tag_f1": round(sum(r["tag_f1"] for r in rr) / len(rr), 4),
                        "edge_f1": round(sum(r["edge_f1"] for r in rr) / len(rr), 4),
                        "isolation_n": len(iso), "isolation_agreement": round(k / len(iso), 4) if iso else None,
                        "isolation_ci": list(wilson(k, len(iso))) if iso else None}
    summary = {"model": model, "data": data_dir, "sheets": len(rows), "by_level": by_level, "rows": rows}
    with open(os.path.join(out_dir, "vision_report.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    if trust_table:
        from .trust_table import merge_cells
        merge_cells(trust_table, {f"vision|{lv}": {"n": v["isolation_n"], "accuracy": v["isolation_agreement"],
                                                    "ci": v["isolation_ci"], "source": "extract-score",
                                                    "model": model}
                                  for lv, v in by_level.items() if v["isolation_n"]})
    return summary
