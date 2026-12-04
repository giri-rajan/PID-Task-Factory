"""Knowledge agent tools: SOP steps and permit rules, cited to the passage.

Production uses Vertex AI Search (a datastore indexed by `python -m saathi index-sops`).
Offline, the same SOP files are searched by keyword so the demo and tests run without
Google Cloud."""
from __future__ import annotations

import glob
import os
import re

from .. import config
from ..context import Ctx

SOP_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sops")


def _local_search(query: str, k: int = 3) -> list[dict]:
    stop = {"the", "what", "which", "how", "when", "where", "and", "for", "does", "this", "that", "with", "is", "if"}
    words = {w[:4] for w in re.findall(r"[a-z]{3,}", query.lower()) if w not in stop}
    hits = []
    for path in sorted(glob.glob(os.path.join(SOP_DIR, "*.md"))):
        text = open(path, encoding="utf-8").read()
        title = text.splitlines()[0].lstrip("# ")
        for para in re.split(r"\n(?=\d+\. )", text):
            if not re.match(r"\d+\. ", para.strip()):
                para = para.split("\n")[0]   # title line only
            stems = {w[:4] for w in re.findall(r"[a-z]{3,}", para.lower())}
            score = len(words & stems)
            if score:
                hits.append({"score": score, "source": title, "passage": para.strip()[:400],
                             "uri": os.path.relpath(path)})
    hits.sort(key=lambda h: -h["score"])
    return hits[:k]


def _vertex_search(query: str, k: int = 3) -> list[dict]:
    from google.cloud import discoveryengine_v1 as de
    client = de.SearchServiceClient()
    serving = (f"projects/{config.PROJECT}/locations/global/collections/default_collection/"
               f"dataStores/{config.SEARCH_DATASTORE}/servingConfigs/default_config")
    req = de.SearchRequest(serving_config=serving, query=query, page_size=k,
                           content_search_spec=de.SearchRequest.ContentSearchSpec(
                               snippet_spec=de.SearchRequest.ContentSearchSpec.SnippetSpec(return_snippet=True)))
    out = []
    for r in client.search(req).results:
        d = r.document.derived_struct_data or {}
        snip = (d.get("snippets") or [{}])[0].get("snippet", "")
        out.append({"source": d.get("title", r.document.id), "passage": snip, "uri": d.get("link", "")})
    return out


def search_sop(ctx: Ctx, query: str) -> dict:
    if config.STORE == "google" and config.SEARCH_DATASTORE:
        hits, backend = _vertex_search(query), "vertex_ai_search"
    else:
        hits, backend = _local_search(query), "local_sop_files"
    return {"query": query, "passages": hits, "backend": backend,
            "say": "quote the step and name the SOP; if nothing matches, say so"}


def permit_rules(ctx: Ctx, equipment_kind: str) -> dict:
    q = {"pump": "pump isolation discharge suction drain vent zero", "control_valve": "control valve bypass manual",
         "tank": "vessel tank drain vent level", "vessel": "vessel tank drain vent level"}.get(equipment_kind, equipment_kind)
    return search_sop(ctx, q)
