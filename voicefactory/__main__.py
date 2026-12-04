"""Voice Task Factory.

  python -m voicefactory build  --data data/demo --run runs/voice/v1 [--families isolation,flow_path]
                                [--per-family 10] [--paraphrase]       spoken items (text), 5 variants
  python -m voicefactory synth  --run runs/voice/v1 [--noise quiet,low,medium,high,extreme]
                                                                       Gemini-TTS audio + noise mixes
  python -m voicefactory real   --run runs/voice/real --manifest recordings/manifest.csv
                                                                       real recordings (scored apart)
  python -m voicefactory run    --run runs/voice/v1 --gateway http://127.0.0.1:8765 [--concurrency 2]
  python -m voicefactory score  --run runs/voice/v1 [--trust-table PATH] [--bq] [--no-model]

Run the gateway with its own store for evaluation (SAATHI_LOCAL_DIR=.saathi-eval) so test
workflows never mix with real ones."""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
from collections import defaultdict

from . import disfluency, noise, templates


def _jsonl(path, rows=None):
    if rows is None:
        with open(path, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return rows


def build(data: str, families: list[str], per_family: int, variants: list[str], paraphrase: bool, seed: str) -> list[dict]:
    rng = random.Random(seed)
    tasks = [t for t in _jsonl(os.path.join(data, "tasks.jsonl")) if t["family"] in families
             and not t["sheet_id"].endswith("-twin")]
    sheets = {json.loads(l)["sheet_id"]: json.loads(l) for l in open(os.path.join(data, "sheets.jsonl"))}
    by_fam = defaultdict(list)
    for t in tasks:
        by_fam[t["family"]].append(t)
    items = []
    for fam, ts in sorted(by_fam.items()):
        rng.shuffle(ts)
        for t in ts[:per_family]:
            near = [n["tag"] for n in sheets[t["sheet_id"]]["nodes"] if n.get("tag")]
            for it in templates.spoken_items(t, rng, variants):
                base = [it] + (templates.paraphrase_with_flash(it) if paraphrase and it["variant"] != "en" else [])
                for b in base:
                    items += disfluency.variants(b, rng, near)
    for i, it in enumerate(items):
        it["item_id"] = f"{it['task_id']}-{it['variant']}-{it['disfluency']}-{i:05d}"
        it["data_dir"] = data
    return items


def real_items(manifest: str, data: str) -> list[dict]:
    """CSV: file,task_id,variant,noise,speaker_id,consent. Rows without consent=yes are skipped."""
    tasks = {t["id"]: t for t in _jsonl(os.path.join(data, "tasks.jsonl"))}
    out, base = [], os.path.dirname(os.path.abspath(manifest))
    with open(manifest, newline="", encoding="utf-8") as f:
        for i, row in enumerate(csv.DictReader(f)):
            if row.get("consent", "").strip().lower() != "yes":
                continue
            t = tasks[row["task_id"]]
            a, b = templates.task_tags(t)
            out.append({"item_id": f"real-{i:04d}", "task_id": t["id"], "family": t["family"], "level": t.get("level"),
                        "sheet_id": t["sheet_id"], "variant": row["variant"], "language": templates.TTS_LANG[row["variant"]],
                        "tags": [x for x in (a, b) if x], "audio": os.path.join(base, row["file"]),
                        "noise": row.get("noise") or "quiet", "audio_source": "real", "source": "recording",
                        "speaker_id": row.get("speaker_id"), "disfluency": row.get("disfluency") or "none",
                        "data_dir": data})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m voicefactory", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data", default="data/demo")
    b.add_argument("--run", required=True)
    b.add_argument("--families", default="isolation,flow_path,next_equipment,loop_measured,absent")
    b.add_argument("--variants", default=",".join(templates.VARIANTS))
    b.add_argument("--per-family", type=int, default=10)
    b.add_argument("--paraphrase", action="store_true", help="add Gemini Flash code-mixed paraphrases (marked for review)")
    b.add_argument("--seed", default="vf")
    s = sub.add_parser("synth")
    s.add_argument("--run", required=True)
    s.add_argument("--noise", default=",".join(noise.LEVELS))
    s.add_argument("--limit", type=int)
    r = sub.add_parser("real")
    r.add_argument("--run", required=True)
    r.add_argument("--manifest", required=True)
    r.add_argument("--data", default="data/demo")
    r = sub.add_parser("run")
    r.add_argument("--run", required=True)
    r.add_argument("--gateway", default="http://127.0.0.1:8765")
    r.add_argument("--concurrency", type=int, default=2)
    r.add_argument("--fast", action="store_true", help="send audio faster than real time")
    sc = sub.add_parser("score")
    sc.add_argument("--run", required=True)
    sc.add_argument("--trust-table", default=None, help="merge cells here (default: SAATHI_TRUST_TABLE)")
    sc.add_argument("--bq", action="store_true", help="also append rows to BigQuery")
    sc.add_argument("--no-model", action="store_true", help="rule-based answer extraction only")
    a = ap.parse_args(argv)

    if a.cmd == "build":
        items = build(a.data, a.families.split(","), a.per_family, a.variants.split(","), a.paraphrase, a.seed)
        _jsonl(os.path.join(a.run, "items.jsonl"), items)
        by = defaultdict(int)
        for it in items:
            by[(it["family"], it["variant"])] += 1
        print(f"{len(items)} spoken items (text) in {a.run}/items.jsonl")
        for k, v in sorted(by.items()):
            print(f"  {k[0]:15} {k[1]:6} {v}")
        print("Non-English items are marked review=pending until a bilingual reviewer checks a sample.")
    elif a.cmd == "synth":
        from .synth import synth_item, with_noise
        items = _jsonl(os.path.join(a.run, "items.jsonl"))[: a.limit]
        rng, out = random.Random("synth"), []
        audio_dir = os.path.join(a.run, "audio")
        for i, it in enumerate(items):
            out += with_noise(synth_item(it, audio_dir, rng), audio_dir, tuple(a.noise.split(",")), seed=i)
            if i % 20 == 0:
                print(f"  {i + 1}/{len(items)}", file=sys.stderr)
        for x in out:
            x["item_id"] = f"{x['item_id']}-{x['noise']}"
        _jsonl(os.path.join(a.run, "audio_items.jsonl"), out)
        print(f"{len(out)} audio items ({len(items)} utterances x {len(a.noise.split(','))} noise levels), "
              f"synthetic speech; noise beds: {sorted({x.get('noise_source') or 'none' for x in out})}")
    elif a.cmd == "real":
        items = real_items(a.manifest, a.data)
        _jsonl(os.path.join(a.run, "audio_items.jsonl"), items)
        print(f"{len(items)} consented real recordings in {a.run}/audio_items.jsonl")
    elif a.cmd == "run":
        from .runner import run_all
        items = _jsonl(os.path.join(a.run, "audio_items.jsonl"))
        n = run_all(a.gateway, items, os.path.join(a.run, "results.jsonl"), a.concurrency, realtime=not a.fast)
        print(f"ran {n} items -> {a.run}/results.jsonl")
    elif a.cmd == "score":
        from saathi import config
        from saathi.trust_table import merge_cells
        from .score import load, score_records, summarize, trust_cells
        recs = load(os.path.join(a.run, "results.jsonl"))
        data = recs[0]["item"].get("data_dir", "data/demo") if recs else "data/demo"
        tasks = {t["id"]: t for t in _jsonl(os.path.join(data, "tasks.jsonl"))}
        rows = score_records(recs, tasks, use_model=not a.no_model)
        source = "real" if rows and all(r.get("audio_source") == "real" for r in rows) else "tts"
        summ = summarize(rows)
        summ.update(source=source, synthetic=source != "real", run=a.run)
        _jsonl(os.path.join(a.run, "scored.jsonl"), rows)
        with open(os.path.join(a.run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summ, f, indent=1, ensure_ascii=False)
        path = a.trust_table or config.TRUST_TABLE
        merge_cells(path, trust_cells(summ, source))
        print(json.dumps({k: summ[k] for k in ("items", "errors", "unsafe_completions", "tag_heard_rate",
                                                 "correction_handled", "latency_ms", "barge_in_stop_ms", "by_variant")},
                         indent=1, ensure_ascii=False))
        print(f"{len(summ['cells'])} cells -> {path} (labelled {'real recordings' if source == 'real' else 'synthetic speech'})")
        if a.bq:
            from pidfactory.bq import write
            print("bigquery", write("voice_items", [dict(r, run=a.run) for r in rows]))
            print("bigquery", write("voice_cells", [dict(c, key=k, run=a.run, source=source)
                                                    for k, c in summ["cells"].items()]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
