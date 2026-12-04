"""Vision agent: Gemini Pro reads a scanned P&ID into the same graph schema the generator
writes, so every Topology and Isolation tool works on real drawings.

Two stages, both with structured output:
  1. symbols   the whole sheet and four overlapping zoomed quarters (harness.make_tiles);
               each returns items with a tag, a kind and a box_2d ([ymin, xmin, ymax, xmax]
               on a 0-1000 grid). Items are mapped to sheet pixels and merged by tag, or by
               position for untagged items (tees, check valves).
  2. lines     the whole sheet plus quarters again, given the merged item list with ids;
               returns process and signal connections with flow direction.
A parsed sheet is stored as status 'pending_review' until an admin accepts it."""
from __future__ import annotations

import io
import math

from PIL import Image

from pidfactory.harness import make_tiles

from .. import config, gemini

KINDS = ["pump", "tank", "vessel", "exchanger", "gate_valve", "control_valve", "check_valve", "drain_valve",
         "vent_valve", "transmitter", "controller", "gauge", "tee", "offpage_in", "offpage_out"]

SYMBOL_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "tag": {"type": "string", "description": "tag exactly as printed, or empty if none"},
            "kind": {"type": "string", "enum": KINDS},
            "box_2d": {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4},
            "confidence": {"type": "number"},
        },
        "required": ["tag", "kind", "box_2d"]}}},
    "required": ["items"],
}
EDGE_SCHEMA = {
    "type": "object",
    "properties": {"edges": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "src": {"type": "string"}, "dst": {"type": "string"},
            "kind": {"type": "string", "enum": ["process", "signal"]},
            "role": {"type": "string", "enum": ["", "measure", "transmit", "actuate"]},
            "confidence": {"type": "number"},
        },
        "required": ["src", "dst", "kind"]}}},
    "required": ["edges"],
}

SYMBOL_PROMPT = (
    "You are reading a Piping and Instrumentation Diagram. List every symbol: pumps, tanks, vessels, heat "
    "exchangers, hand (gate) valves, control valves (actuator on top), check valves, drain and vent valves, "
    "instrument bubbles (transmitters such as LT/PT/FT/TT, controllers such as LIC/PIC/FIC/TIC, local "
    "gauges PI), pipe junction dots (kind tee) and off-page connectors (FROM ... = offpage_in, TO ... = "
    "offpage_out; their tag is the full label). Give the tag exactly as printed; never invent a tag you "
    "cannot read (leave it empty). box_2d is [ymin, xmin, ymax, xmax] on a 0-1000 grid of THIS image.")
EDGE_PROMPT = (
    "These items were found on the P&ID (id, kind, tag, centre in pixels of the full sheet):\n{items}\n"
    "List every connection between them. kind=process for pipes, in the direction of the flow arrows; "
    "kind=signal for dashed instrument lines (role measure: equipment/line to transmitter, transmit: "
    "transmitter to controller, actuate: controller to control valve). Pipes that cross WITHOUT a junction "
    "dot, or with a jump-over arc, are NOT connected. Use the ids above only.")


def _tile_boxes(w: int, h: int, overlap: float = 0.08):
    """Pixel boxes of the quarters, in make_tiles order (must match it)."""
    out = []
    for fy in (0, 1):
        for fx in (0, 1):
            out.append((max(0, int(w * (fx * 0.5 - overlap))), max(0, int(h * (fy * 0.5 - overlap))),
                        min(w, int(w * (fx * 0.5 + 0.5 + overlap))), min(h, int(h * (fy * 0.5 + 0.5 + overlap)))))
    return out


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _image_parts(image_path: str):
    from google.genai import types
    im = Image.open(image_path).convert("RGB")
    whole = types.Part.from_bytes(data=_png(im), mime_type="image/png")
    tiles = [types.Part.from_bytes(data=t, mime_type="image/png") for t in make_tiles(image_path)]
    return im.size, whole, tiles


def merge_items(found: list[tuple[dict, tuple]], radius: float = 18.0) -> list[dict]:
    """found: (item, (x0, y0, x1, y1) of the image it came from, in sheet px). Returns
    unique items with sheet-pixel centres; same tag = same item; untagged items of one kind
    closer than `radius` are one item."""
    merged: list[dict] = []
    for it, (x0, y0, x1, y1) in found:
        b = it.get("box_2d") or [0, 0, 0, 0]
        cx = x0 + (b[1] + b[3]) / 2 / 1000 * (x1 - x0)
        cy = y0 + (b[0] + b[2]) / 2 / 1000 * (y1 - y0)
        tag = (it.get("tag") or "").strip() or None
        hit = None
        for m in merged:
            if tag and m["tag"] == tag:
                hit = m
                break
            if not tag and not m["tag"] and m["kind"] == it["kind"] and math.dist((cx, cy), (m["x"], m["y"])) < radius:
                hit = m
                break
        if hit:
            hit["votes"] += 1
            hit["x"] = (hit["x"] * (hit["votes"] - 1) + cx) / hit["votes"]
            hit["y"] = (hit["y"] * (hit["votes"] - 1) + cy) / hit["votes"]
        else:
            merged.append({"tag": tag, "kind": it["kind"], "x": cx, "y": cy, "votes": 1,
                           "confidence": it.get("confidence")})
    for i, m in enumerate(merged, 1):
        m["id"] = f"v{i}"
        m["x"], m["y"] = round(m["x"], 1), round(m["y"], 1)
    return merged


def assign_rows(items: list[dict], tol: float = 40.0) -> list[tuple[str, str]]:
    """Process lines: each off-page inlet starts a row; items take the row of the nearest
    inlet in y. Returns connector pairs per row."""
    inlets = sorted((m for m in items if m["kind"] == "offpage_in"), key=lambda m: m["y"])
    outs = [m for m in items if m["kind"] == "offpage_out"]
    for m in items:
        m["row"] = min(range(len(inlets)), key=lambda r: abs(inlets[r]["y"] - m["y"])) if inlets else 0
    conns = []
    for r, cin in enumerate(inlets):
        cout = min(outs, key=lambda o: abs(o["y"] - cin["y"]), default=None)
        conns.append((cin["tag"], cout["tag"] if cout and abs(cout["y"] - cin["y"]) < tol * 3 else None))
    return conns


def parse_sheet(image_path: str, sheet_id: str, title: str = "", level: int | None = None,
                model: str | None = None) -> dict:
    """Read a drawing image into a sheet record (pending admin review)."""
    from google.genai import types  # noqa: F401  (fail early if the SDK is missing)
    (w, h), whole, tiles = _image_parts(image_path)
    model = model or config.PRO_MODEL
    found = []
    regions = [(0, 0, w, h)] + _tile_boxes(w, h)
    for part, box in zip([whole] + tiles, regions):
        res = gemini.generate_json(SYMBOL_PROMPT, SYMBOL_SCHEMA, model=model, parts=[part], temperature=0)
        found += [(it, box) for it in res.get("items", []) if it.get("kind") in KINDS]
    items = merge_items(found)
    conns = assign_rows(items)
    listing = "\n".join(f"{m['id']}, {m['kind']}, {m['tag'] or '-'}, ({m['x']:.0f}, {m['y']:.0f})" for m in items)
    res = gemini.generate_json(EDGE_PROMPT.format(items=listing), EDGE_SCHEMA, model=model,
                               parts=[whole] + tiles, temperature=0)
    ids = {m["id"] for m in items}
    edges, seen = [], set()
    for e in res.get("edges", []):
        key = (e["src"], e["dst"], e["kind"])
        if e["src"] in ids and e["dst"] in ids and key not in seen and e["src"] != e["dst"]:
            seen.add(key)
            edges.append({"src": e["src"], "dst": e["dst"], "kind": e["kind"], "role": e.get("role", ""),
                          "confidence": e.get("confidence")})
    return {
        "sheet_id": sheet_id, "title": title or sheet_id, "source": "scanned", "status": "pending_review",
        "level": level, "width": w, "height": h, "scale": 1.0, "image_size": [w, h],
        "nodes": [{"id": m["id"], "kind": m["kind"], "tag": m["tag"], "x": m["x"], "y": m["y"], "row": m["row"],
                   "votes": m["votes"], "confidence": m.get("confidence")} for m in items],
        "edges": edges, "crossings": [], "connectors": conns, "parsed_by": model,
    }


def locate_tag(image_path: str, tag: str, model: str | None = None) -> dict:
    """Where a tag is printed on a drawing image (box_2d on the 0-1000 grid and pixels)."""
    im = Image.open(image_path)
    w, h = im.size
    from google.genai import types
    schema = {"type": "object", "properties": {"found": {"type": "boolean"},
                                               "box_2d": {"type": "array", "items": {"type": "integer"}}},
              "required": ["found"]}
    part = types.Part.from_bytes(data=open(image_path, "rb").read(), mime_type="image/png")
    r = gemini.generate_json(f"Find the tag '{tag}' on this P&ID. Return found=false if it is not printed. "
                             "box_2d is [ymin, xmin, ymax, xmax] on a 0-1000 grid.", schema,
                             model=model or config.PRO_MODEL, parts=[part], temperature=0)
    if r.get("found") and r.get("box_2d"):
        y0, x0, y1, x1 = r["box_2d"]
        r["px"] = [x0 * w / 1000, y0 * h / 1000, x1 * w / 1000, y1 * h / 1000]
    return r


def crop_region(image_path: str, box_px: list[float], pad: int = 40) -> bytes:
    """PNG crop around a region (for re-reading a disputed area or an approval card)."""
    im = Image.open(image_path).convert("RGB")
    x0, y0, x1, y1 = box_px
    return _png(im.crop((max(0, x0 - pad), max(0, y0 - pad), min(im.width, x1 + pad), min(im.height, y1 + pad))))
