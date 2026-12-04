"""The plant's drawing register: which sheets Saathi knows, their graphs and images.

A drawing is a sheet record (pidfactory schema: nodes, edges, crossings, connectors, plus
image path, scale and a human title). Generated sheets come from pidfactory suites; scanned
sheets come from the Vision agent via ingest and are used only after an admin accepts them."""
from __future__ import annotations

import json
import os
from functools import lru_cache

from pidfactory.plant import Plant

from . import config
from .store import get_store


def _data_sheets(data_dir: str) -> dict[str, dict]:
    path = os.path.join(data_dir, "sheets.jsonl")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        recs = [json.loads(l) for l in f if l.strip()]
    return {r["sheet_id"]: r for r in recs}


def register(sheet_id: str, data_dir: str | None = None, title: str | None = None,
             unit: str | None = None, status: str = "accepted") -> dict:
    """Add a generated sheet to the register under a plant-style drawing number."""
    data_dir = data_dir or config.DRAWINGS_DATA
    rec = _data_sheets(data_dir).get(sheet_id)
    if rec is None:
        raise KeyError(f"{sheet_id} not in {data_dir}")
    doc = dict(rec, source="generated", data_dir=data_dir, status=status,
               title=title or sheet_id, unit=unit or "", image_path=os.path.join(data_dir, rec["image"]))
    get_store().put("drawings", doc.get("drawing_no", sheet_id), doc)
    get_plant.cache_clear()
    return doc


def put_drawing(doc: dict) -> dict:
    get_store().put("drawings", doc["sheet_id"], doc)
    get_plant.cache_clear()
    return doc


def list_drawings(include_pending: bool = False) -> list[dict]:
    docs = get_store().list("drawings")
    return [d for d in docs if include_pending or d.get("status") == "accepted"]


def get_drawing(sheet_id: str) -> dict | None:
    return get_store().get("drawings", sheet_id)


@lru_cache(maxsize=64)
def get_plant(sheet_id: str) -> Plant:
    d = get_drawing(sheet_id)
    if d is None:
        raise KeyError(f"drawing {sheet_id} is not in the register")
    return Plant.from_record(d)


def node_px(doc: dict, node: dict | object) -> tuple[float, float]:
    """Pixel position of a node on the drawing image (sheet units times scale).
    Vision-read drawings store pixel positions directly (scale 1)."""
    x = node["x"] if isinstance(node, dict) else node.x
    y = node["y"] if isinstance(node, dict) else node.y
    k = doc.get("scale", 1.0)
    return round(x * k, 1), round(y * k, 1)
