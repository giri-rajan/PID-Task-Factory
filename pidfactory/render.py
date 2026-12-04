"""Render a Plant to a P&ID-style image and record where every label and symbol landed.

Symbols follow common ISA-5.1 / ISO 10628 conventions (bow-tie valves, actuator dome on
control valves, instrument bubbles, pentagon off-page connectors, jump-over hops where
pipes cross without connecting, dots where they do connect).
"""
from __future__ import annotations

import io
import math
import os
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .plant import Plant, Node, PORT_HALF, segments

S = 2                     # supersampling factor
ASSETS = os.path.join(os.path.dirname(__file__), "assets")
INK = (20, 20, 20)
PAPER = (255, 255, 255)


def _font(px: int, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(os.path.join(ASSETS, name), max(6, int(px * S)))


class Canvas:
    def __init__(self, w, h, font_px):
        self.img = Image.new("RGB", (w * S, h * S), PAPER)
        self.d = ImageDraw.Draw(self.img)
        self.font = _font(font_px)
        self.small = _font(max(7, font_px - 2))
        self.texts = []      # (text, bbox in sheet coords, node_id)
        self.symbols = {}    # node_id -> bbox in sheet coords

    def P(self, x, y):
        return (x * S, y * S)

    def line(self, pts, w=2.0, dash=None):
        pts = [self.P(*p) for p in pts]
        if not dash:
            self.d.line(pts, fill=INK, width=int(w * S), joint="curve")
            return
        on, off = dash[0] * S, dash[1] * S
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            L = math.hypot(x1 - x0, y1 - y0)
            t = 0.0
            while t < L:
                t2 = min(t + on, L)
                a = (x0 + (x1 - x0) * t / L, y0 + (y1 - y0) * t / L)
                b = (x0 + (x1 - x0) * t2 / L, y0 + (y1 - y0) * t2 / L)
                self.d.line([a, b], fill=INK, width=int(w * S))
                t += on + off

    def poly(self, pts, fill=PAPER, w=2.0):
        self.d.polygon([self.P(*p) for p in pts], fill=fill, outline=INK, width=int(w * S))

    def circle(self, x, y, r, fill=PAPER, w=2.0):
        self.d.ellipse([self.P(x - r, y - r), self.P(x + r, y + r)], fill=fill, outline=INK, width=int(w * S))

    def text(self, s, x, y, nid=None, font=None, anchor="mm"):
        f = font or self.font
        self.d.text(self.P(x, y), s, fill=INK, font=f, anchor=anchor)
        l, t, r, b = self.d.textbbox(self.P(x, y), s, font=f, anchor=anchor)
        self.texts.append((s, (l / S, t / S, r / S, b / S), nid))

    def sym(self, nid, box):
        self.symbols[nid] = box


# ------------------------------------------------------------------ symbols
def draw_valve(c: Canvas, n: Node, kind: str):
    h = PORT_HALF["gate_valve"]
    k = 11
    if n.orient == "h":
        L = [(n.x - h, n.y - k), (n.x - h, n.y + k), (n.x, n.y)]
        R = [(n.x + h, n.y - k), (n.x + h, n.y + k), (n.x, n.y)]
    else:
        L = [(n.x - k, n.y - h), (n.x + k, n.y - h), (n.x, n.y)]
        R = [(n.x - k, n.y + h), (n.x + k, n.y + h), (n.x, n.y)]
    c.poly(L)
    c.poly(R, fill=INK if kind == "check_valve" else PAPER)
    box = [n.x - h, n.y - k, n.x + h, n.y + k] if n.orient == "h" else [n.x - k, n.y - h, n.x + k, n.y + h]
    if kind == "control_valve":
        c.line([(n.x, n.y), (n.x, n.y - 22)], 2)
        c.d.pieslice([c.P(n.x - 14, n.y - 36), c.P(n.x + 14, n.y - 8)], 180, 360, fill=PAPER, outline=INK, width=2 * S)
        c.line([(n.x - 14, n.y - 22), (n.x + 14, n.y - 22)], 2)
        box[1] = n.y - 36
    c.sym(n.id, tuple(box))


def draw_pump(c, n):
    r = PORT_HALF["pump"]
    c.circle(n.x, n.y, r)
    c.line([(n.x, n.y - r), (n.x + r, n.y - r)], 2)
    c.line([(n.x + r, n.y - r), (n.x + r, n.y)], 2)
    c.poly([(n.x - r * 0.75, n.y + r * 0.65), (n.x + r * 0.75, n.y + r * 0.65), (n.x, n.y + r + 10)])
    c.sym(n.id, (n.x - r, n.y - r, n.x + r, n.y + r + 10))


def draw_tank(c, n):
    w, h = PORT_HALF["tank"], 40
    c.d.rectangle([c.P(n.x - w, n.y - h), c.P(n.x + w, n.y + h)], fill=PAPER, outline=INK, width=2 * S)
    c.d.arc([c.P(n.x - w, n.y - h - 16), c.P(n.x + w, n.y - h + 16)], 180, 360, fill=INK, width=2 * S)
    c.sym(n.id, (n.x - w, n.y - h - 8, n.x + w, n.y + h))


def draw_vessel(c, n):
    w, h = PORT_HALF["vessel"], 58
    c.d.rounded_rectangle([c.P(n.x - w, n.y - h), c.P(n.x + w, n.y + h)], radius=w * S, fill=PAPER, outline=INK, width=2 * S)
    c.sym(n.id, (n.x - w, n.y - h, n.x + w, n.y + h))


def draw_exchanger(c, n):
    r = PORT_HALF["exchanger"]
    c.circle(n.x, n.y, r)
    zz = [(n.x - r, n.y), (n.x - r / 2, n.y - r / 2), (n.x, n.y + r / 2), (n.x + r / 2, n.y - r / 2), (n.x + r, n.y)]
    c.line(zz, 2)
    c.sym(n.id, (n.x - r, n.y - r, n.x + r, n.y + r))


def draw_offpage(c, n):
    w, h = PORT_HALF["offpage_in"], 15
    pts = [(n.x - w, n.y - h), (n.x + w - 14, n.y - h), (n.x + w, n.y), (n.x + w - 14, n.y + h), (n.x - w, n.y + h)]
    c.poly(pts)
    c.text(n.tag, n.x - 5, n.y, n.id, font=c.small)
    c.sym(n.id, (n.x - w, n.y - h, n.x + w, n.y + h))


def draw_bubble(c, n):
    r = 22
    c.circle(n.x, n.y, r)
    if n.kind == "controller":
        c.line([(n.x - r, n.y), (n.x + r, n.y)], 1.5)
    letters, num = n.tag.split("-")
    f = _font(max(7, min(13, c.font.size / S - 2)))
    c.text(letters, n.x, n.y - 8, n.id, font=f)
    c.text(num, n.x, n.y + 9, n.id, font=f)
    c.sym(n.id, (n.x - r, n.y - r, n.x + r, n.y + r))


ARROW_HALF = 9          # half-length of an arrowhead along the pipe
ARROW_CLEAR = 24       # an arrow must be at least this far from any crossing or junction dot
TEE_CLEAR = 16         # fallback clearance from a junction dot (never from a crossing)
ARROW_FRACTIONS = (0.5, 0.3, 0.7, 0.2, 0.8)


def draw_arrow(c, p, q, at):
    """Filled flow arrow centred on point `at` of segment p->q, pointing from p to q."""
    L = math.hypot(q[0] - p[0], q[1] - p[1])
    ux, uy = (q[0] - p[0]) / L, (q[1] - p[1]) / L
    mx, my = at
    a = ARROW_HALF
    tip = (mx + ux * a, my + uy * a)
    b1 = (mx - ux * a - uy * a * 0.7, my - uy * a + ux * a * 0.7)
    b2 = (mx - ux * a + uy * a * 0.7, my - uy * a - ux * a * 0.7)
    c.poly([tip, b1, b2], fill=INK, w=1)


def place_arrow(segs, crossings, tees, clear=ARROW_CLEAR, tee_clear=TEE_CLEAR, legacy=False):
    """Where to put an edge's flow arrow: (p, q, point) or None.

    Segments are tried longest first and, on each, 50%, 30%, 70%, 20%, 80% along it; the first
    point at least `clear` units from every pipe crossing and junction dot wins. Without this a
    centred arrow lands exactly on transfer-line crossings (row gaps line up) and, on sheets drawn
    without hops, looks like the junction dot that line_connected and flow_path ask about.
    Short stubs between a junction dot and a valve have no such point; for those a second pass
    keeps the full clearance from crossings but allows `tee_clear` from a junction dot (arrowhead
    plus dot radius plus a visible gap), so the stub keeps its arrow.
    `legacy=True` reproduces the old rule (midpoint of the longest segment) for before/after checks."""
    by_len = sorted(segs, key=lambda s: -math.hypot(s[1][0] - s[0][0], s[1][1] - s[0][1]))
    if legacy:
        p, q = by_len[0]
        if math.hypot(q[0] - p[0], q[1] - p[1]) < 34:
            return None
        return p, q, ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
    far = lambda pt, pts, d: all(math.hypot(pt[0] - x, pt[1] - y) >= d for x, y in pts)
    for dot_clear in (clear, tee_clear):
        for p, q in by_len:
            L = math.hypot(q[0] - p[0], q[1] - p[1])
            if L < 34:
                continue
            for t in ARROW_FRACTIONS:
                if t * L < ARROW_HALF + 4 or (1 - t) * L < ARROW_HALF + 4:
                    continue
                pt = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
                if far(pt, crossings, clear) and far(pt, tees, dot_clear):
                    return p, q, pt
    return None


# ------------------------------------------------------------------ main
def render(plant: Plant, legacy_arrows: bool = False) -> tuple[Image.Image, dict]:
    d = plant.dials
    c = Canvas(plant.width, plant.height, d.tag_font_px)
    hop_r = 8
    cross_pts = {(round(x), round(y)) for x, y, *_ in plant.crossings}
    crossings = [(x, y) for x, y, *_ in plant.crossings]
    tees = [(n.x, n.y) for n in plant.nodes.values() if n.kind == "tee"]
    arrows, no_arrow = [], []

    # pipes: process (solid) under symbols, with hops at crossings on the horizontal run
    for e in plant.edges:
        if e.kind != "process":
            continue
        for p, q in segments(e):
            if p[1] == q[1] and d.crossing_style == "hop":
                hops = sorted(x for (x, y) in cross_pts if y == round(p[1]) and min(p[0], q[0]) < x < max(p[0], q[0]))
                xs = [min(p[0], q[0])]
                for hx in hops:
                    xs += [hx - hop_r, hx + hop_r]
                xs.append(max(p[0], q[0]))
                for a, b in zip(xs[0::2], xs[1::2]):
                    c.line([(a, p[1]), (b, p[1])], 3)
                for hx in hops:
                    c.d.arc([c.P(hx - hop_r, p[1] - hop_r), c.P(hx + hop_r, p[1] + hop_r)], 180, 360, fill=INK, width=3 * S)
            else:
                c.line([p, q], 3)
        # flow arrow, kept clear of crossings and junction dots
        spot = place_arrow(segments(e), crossings, tees, legacy=legacy_arrows)
        if spot:
            draw_arrow(c, *spot)
            arrows.append((round(spot[2][0], 1), round(spot[2][1], 1), e.id))
        else:
            no_arrow.append(e.id)

    # signal lines (dashed)
    for e in plant.edges:
        if e.kind == "signal":
            c.line(e.pts, 1.5, dash=(7, 5))

    # junction dots where pipes really connect
    for n in plant.nodes.values():
        if n.kind == "tee":
            c.circle(n.x, n.y, 5, fill=INK, w=1)
            c.sym(n.id, (n.x - 5, n.y - 5, n.x + 5, n.y + 5))

    # symbols and tags
    for n in plant.nodes.values():
        k = n.kind
        if k == "drain_valve":
            draw_valve(c, n, "gate_valve")
            fy = n.y + PORT_HALF["gate_valve"]
            c.line([(n.x, fy), (n.x, fy + 10)], 3)
            c.poly([(n.x - 9, fy + 10), (n.x + 9, fy + 10), (n.x, fy + 20)])   # open drain funnel
            c.text(n.tag, n.x - 16, n.y, n.id, anchor="rm")
        elif k in ("gate_valve", "check_valve", "control_valve"):
            draw_valve(c, n, k)
            if n.tag:
                if n.orient == "v":
                    c.text(n.tag, n.x + 18, n.y, n.id, anchor="lm")
                elif n.meta.get("bypass"):
                    c.text(n.tag, n.x, n.y - 22, n.id)
                else:
                    c.text(n.tag, n.x, n.y + 26, n.id)
        elif k == "pump":
            draw_pump(c, n)
            c.text(n.tag, n.x, n.y + 52, n.id)
        elif k == "tank":
            draw_tank(c, n)
            c.text(n.tag, n.x, n.y + 58, n.id)
        elif k == "vessel":
            draw_vessel(c, n)
            c.text(n.tag, n.x, n.y + 76, n.id)
        elif k == "exchanger":
            draw_exchanger(c, n)
            c.text(n.tag, n.x, n.y + 46, n.id)
        elif k in ("offpage_in", "offpage_out"):
            draw_offpage(c, n)
        elif k in ("transmitter", "controller", "gauge"):
            draw_bubble(c, n)

    img = c.img
    meta = {"texts": c.texts, "symbols": c.symbols, "scale": 1.0, "arrows": arrows, "edges_without_arrow": no_arrow}

    # ---- scan degradations
    rng = random.Random(plant.seed * 7 + 1)
    if d.rotation_deg:
        ang = d.rotation_deg * rng.choice([-1, 1])
        img = img.rotate(ang, resample=Image.BICUBIC, expand=False, fillcolor=PAPER)
        meta["rotation"] = ang
    out_w = int(plant.width * d.resolution)
    out_h = int(plant.height * d.resolution)
    img = img.resize((out_w, out_h), Image.LANCZOS)
    meta["scale"] = d.resolution
    if d.noise > 0:
        img = _scan_noise(img, d.noise, rng)
    return img, meta


def _scan_noise(img: Image.Image, level: float, rng: random.Random) -> Image.Image:
    nrng = np.random.default_rng(rng.randint(0, 2**31))
    img = img.filter(ImageFilter.GaussianBlur(radius=0.4 + 0.9 * level))
    a = np.asarray(img.convert("L")).astype(np.float32)
    # uneven exposure, grain and salt-and-pepper specks
    h, w = a.shape
    grad = np.linspace(0, 1, w)[None, :] * (25 * level)
    a = a - grad + nrng.normal(0, 14 * level, a.shape)
    specks = nrng.random(a.shape) < 0.0015 * level
    a[specks] = 30
    a = np.clip(a, 0, 255).astype(np.uint8)
    img = Image.fromarray(a).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=int(85 - 50 * level))
    buf.seek(0)
    return Image.open(buf).convert("RGB")
