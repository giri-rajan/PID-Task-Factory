"""Procedural process-plant generator.

The plant is built as a graph FIRST (equipment, valves, instruments and the pipes and
signals between them) and laid out on a sheet; the image is rendered from it afterwards.
Because the graph is the source of truth, every answer about the drawing is computed,
never hand-labelled.

Design follows common P&ID practice so the topology is realistic, not random:
  * each process line runs left -> right between off-page connectors
  * pumps have suction and discharge isolation (gate) valves, often a check valve
  * control valves sit in a control station: tee - gate - CV - gate - tee, with a
    bypass line carrying a hand valve
  * control loops follow ISA-5.1 tagging: transmitter -> controller -> control valve
    share one loop number (LT-203 / LIC-203 / LV-203)
  * transfer lines connect two process lines through a tagged hand valve and cross any
    lines in between (these crossings are NOT connections)
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

import networkx as nx

from .dials import Dials

EQUIPMENT = {"tank", "vessel", "exchanger"}
MAJOR = EQUIPMENT | {"pump"}
VALVES = {"gate_valve", "control_valve", "check_valve", "drain_valve"}
INSTRUMENTS = {"transmitter", "controller", "gauge"}

# Horizontal slot width reserved for each kind on a process line.
SLOT_W = {
    "offpage_in": 110, "offpage_out": 110, "gate_valve": 64, "check_valve": 64,
    "control_valve": 70, "pump": 90, "tee": 24, "tank": 140, "vessel": 90, "exchanger": 90,
}
# Half-width of the drawn symbol along the pipe (where pipes attach).
PORT_HALF = {
    "offpage_in": 48, "offpage_out": 48, "gate_valve": 16, "check_valve": 16,
    "control_valve": 16, "pump": 26, "tee": 0, "tank": 58, "vessel": 28, "exchanger": 28,
}
GAP = 46          # free pipe between neighbouring slots
ROW_H = 300       # vertical spacing between process lines
TOP = 200         # y of the first process line
LEFT = 50
BUBBLE_DY = 115   # instrument bubbles sit this far above their line
BYPASS_DY = 50    # bypass line sits this far above the main line


@dataclass
class Node:
    id: str
    kind: str
    tag: str | None
    x: float = 0.0
    y: float = 0.0
    row: int = -1
    orient: str = "h"          # 'h' or 'v' (valves on vertical transfer lines)
    meta: dict = field(default_factory=dict)

    @property
    def is_process(self) -> bool:
        return self.kind not in INSTRUMENTS


@dataclass
class Edge:
    src: str
    dst: str
    kind: str                  # 'process' or 'signal'
    pts: list = field(default_factory=list)   # polyline in sheet coordinates
    role: str = ""             # for signals: 'measure' | 'transmit' | 'actuate'
    id: str = ""


@dataclass
class Plant:
    seed: int
    dials: Dials
    nodes: dict = field(default_factory=dict)
    edges: list = field(default_factory=list)
    width: int = 0
    height: int = 0
    crossings: list = field(default_factory=list)   # (x, y, edge_id_a, edge_id_b)
    row_y: list = field(default_factory=list)
    row_connectors: list = field(default_factory=list)  # (in_tag, out_tag) per row
    used_numbers: dict = field(default_factory=dict)

    # ---------------------------------------------------------------- graphs
    def process_graph(self) -> nx.DiGraph:
        g = nx.DiGraph()
        for n in self.nodes.values():
            if n.is_process:
                g.add_node(n.id, kind=n.kind, tag=n.tag)
        for e in self.edges:
            if e.kind == "process":
                g.add_edge(e.src, e.dst, id=e.id)
        return g

    def signal_graph(self) -> nx.DiGraph:
        g = nx.DiGraph()
        for e in self.edges:
            if e.kind == "signal":
                g.add_edge(e.src, e.dst, role=e.role)
        return g

    def by_tag(self, tag: str) -> Node | None:
        for n in self.nodes.values():
            if n.tag == tag:
                return n
        return None

    def tagged(self, kinds: set | None = None) -> list[Node]:
        return [n for n in self.nodes.values() if n.tag and (kinds is None or n.kind in kinds)]

    @classmethod
    def from_record(cls, rec: dict) -> "Plant":
        """Rebuild a plant from a stored sheet record (sheets.jsonl) or from a graph that the
        vision agent read off a scanned drawing (same schema). Geometry is kept for nodes
        only; edge polylines are not stored, so crossings are taken from the record.

        Instrument metadata that tools rely on (loop numbers, which equipment a controller's
        transmitter measures) is re-derived from the signal edges."""
        d = rec.get("dials") or {}
        dials = Dials(**d) if d else Dials()
        p = cls(seed=rec.get("seed", 0), dials=dials,
                width=rec.get("width", 0), height=rec.get("height", 0))
        for n in rec["nodes"]:
            p.nodes[n["id"]] = Node(id=n["id"], kind=n["kind"], tag=n.get("tag"),
                                    x=n.get("x", 0.0), y=n.get("y", 0.0), row=n.get("row", -1),
                                    meta=dict(n.get("meta") or {}))
        for i, e in enumerate(rec["edges"]):
            p.edges.append(Edge(e["src"], e["dst"], e["kind"], role=e.get("role", ""),
                                id=e.get("id") or f"e{i + 1}"))
        p.crossings = [tuple(c) for c in rec.get("crossings", [])]
        p.row_connectors = [tuple(c) for c in rec.get("connectors", [])]
        rows = sorted({n.row for n in p.nodes.values() if n.row >= 0})
        p.row_y = [min((n.y for n in p.nodes.values() if n.row == r and n.kind == "offpage_in"),
                       default=0.0) for r in rows]
        # loop numbers and the measured item, from tags and signal edges
        for n in p.nodes.values():
            if n.kind in ("transmitter", "controller") and n.tag and "-" in n.tag:
                num = n.tag.split("-", 1)[1]
                n.meta.setdefault("loop", int(num) if num.isdigit() else num)
        for e in p.edges:
            if e.kind == "signal" and e.role == "measure" and e.dst in p.nodes:
                tx = p.nodes[e.dst]
                if tx.kind == "transmitter" and e.src in p.nodes:
                    for c in p.nodes.values():
                        if c.kind == "controller" and c.meta.get("loop") == tx.meta.get("loop"):
                            c.meta.setdefault("measures", e.src)
                elif tx.kind == "gauge" and e.src in p.nodes:
                    tx.meta.setdefault("on", e.src)
        for n in p.nodes.values():
            if n.kind == "controller":
                n.meta.setdefault("measures", None)
        used: dict[str, list[int]] = {}
        for n in p.nodes.values():
            if n.tag and "-" in n.tag and n.kind not in ("offpage_in", "offpage_out"):
                pre, num = n.tag.split("-", 1)
                if num.isdigit():
                    used.setdefault(pre, []).append(int(num))
        p.used_numbers = used
        return p

    def structure_hash(self) -> str:
        """Weisfeiler-Lehman hash of the labelled topology, used to drop duplicate sheets."""
        g = self.process_graph().to_undirected()
        for nid in g.nodes:
            g.nodes[nid]["k"] = self.nodes[nid].kind
        return nx.weisfeiler_lehman_graph_hash(g, node_attr="k")


# ====================================================================== tags
class Tagger:
    """Allocates ISA-style tags with random gaps so absent ('phantom') tags look plausible."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.next = {}
        self.used: dict[str, list[int]] = {}

    def take(self, prefix: str, start: int) -> int:
        n = self.next.get(prefix, start + self.rng.randint(0, 2))
        self.next[prefix] = n + self.rng.choice([1, 1, 2, 3])
        self.used.setdefault(prefix, []).append(n)
        return n


EQUIP_PREFIX = {"pump": "P", "tank": "T", "vessel": "V", "exchanger": "E"}
LOOP_LETTERS = {"L": ("LT", "LIC", "LV"), "P": ("PT", "PIC", "PV"),
                "T": ("TT", "TIC", "TV"), "F": ("FT", "FIC", "FV")}


# ================================================================= generator
def generate(seed: int, dials: Dials) -> Plant:
    rng = random.Random(seed)
    tg = Tagger(rng)
    plant = Plant(seed=seed, dials=dials)
    counter = {"n": 0}

    def new(kind, tag=None, **kw) -> Node:
        counter["n"] += 1
        node = Node(id=f"n{counter['n']}", kind=kind, tag=tag, **kw)
        plant.nodes[node.id] = node
        return node

    def eq_tag(kind):
        p = EQUIP_PREFIX[kind]
        return f"{p}-{tg.take(p, 101)}"

    def hv_tag():
        return f"HV-{tg.take('HV', 401)}"

    used_conn = set()

    def conn_tag(direction):
        while True:
            t = f"{direction} {rng.choice('ABCDEFGH')}-{rng.randint(10, 99)}"
            if t not in used_conn:
                used_conn.add(t)
                return t

    loops = []   # (letter, loop_no, cv_node, measured_node or None, row)
    rows_nodes: list[list[Node]] = []

    # ---- 1. build each process line as an ordered list of nodes
    for r in range(dials.rows):
        y = TOP + r * ROW_H
        plant.row_y.append(y)
        seq: list[Node] = []
        cin = new("offpage_in", conn_tag("FROM"), row=r)
        seq.append(cin)
        if rng.random() < 0.75:
            seq.append(new("gate_valve", hv_tag(), row=r))
            pump = new("pump", eq_tag("pump"), row=r)
            seq.append(pump)
            if rng.random() < 0.6:
                seq.append(new("check_valve", None, row=r))
            seq.append(new("gate_valve", hv_tag(), row=r))
            if rng.random() < dials.gauge_prob:
                pump.meta["gauge"] = True
        else:
            seq.append(new("gate_valve", hv_tag(), row=r))
        n_eq = rng.randint(1, dials.max_equipment_per_row)
        for _ in range(n_eq):
            kind = rng.choice(["tank", "vessel", "exchanger"])
            station = rng.random() < dials.control_station_prob
            eq = new(kind, eq_tag(kind), row=r)
            if station:
                t1 = new("tee", None, row=r)
                g1 = new("gate_valve", hv_tag(), row=r)
                letter = {"tank": "L", "vessel": rng.choice("LP"), "exchanger": "T"}[kind]
                loop_no = tg.take("LOOP", 201)
                cv = new("control_valve", f"{LOOP_LETTERS[letter][2]}-{loop_no}", row=r)
                g2 = new("gate_valve", hv_tag(), row=r)
                t2 = new("tee", None, row=r)
                bp = new("gate_valve", hv_tag(), row=r)
                bp.meta["bypass"] = True
                t1.meta["bypass_of"] = (bp.id, t2.id)
                seq += [t1, g1, cv, g2, t2]
                loops.append((letter, loop_no, cv, eq, r))
            seq.append(eq)
            if rng.random() < 0.7:
                seq.append(new("gate_valve", hv_tag(), row=r))
        # occasionally a flow loop on the line itself
        if rng.random() < 0.3 * dials.control_station_prob:
            t1 = new("tee", None, row=r)
            g1 = new("gate_valve", hv_tag(), row=r)
            loop_no = tg.take("LOOP", 201)
            cv = new("control_valve", f"FV-{loop_no}", row=r)
            g2 = new("gate_valve", hv_tag(), row=r)
            t2 = new("tee", None, row=r)
            bp = new("gate_valve", hv_tag(), row=r)
            bp.meta["bypass"] = True
            t1.meta["bypass_of"] = (bp.id, t2.id)
            seq += [t1, g1, cv, g2, t2]
            loops.append(("F", loop_no, cv, None, r))
        cout = new("offpage_out", conn_tag("TO"), row=r)
        seq.append(cout)
        plant.row_connectors.append((cin.tag, cout.tag))
        rows_nodes.append(seq)

        # ---- 2. place the line left -> right
        x = LEFT
        for nd in seq:
            w = SLOT_W[nd.kind]
            nd.x, nd.y = x + w / 2, y
            x += w + GAP

    # ---- 3. process edges along each line (+ bypass loops)
    eid = {"n": 0}

    def add_edge(a: Node, b: Node, kind="process", pts=None, role=""):
        eid["n"] += 1
        e = Edge(a.id, b.id, kind, pts or [], role, id=f"e{eid['n']}")
        plant.edges.append(e)
        return e

    def hport(nd: Node, side: int):
        return (nd.x + side * PORT_HALF[nd.kind], nd.y)

    for seq in rows_nodes:
        for a, b in zip(seq, seq[1:]):
            add_edge(a, b, pts=[hport(a, +1), hport(b, -1)])
        for t1 in [n for n in seq if "bypass_of" in n.meta]:
            bp = plant.nodes[t1.meta["bypass_of"][0]]
            t2 = plant.nodes[t1.meta["bypass_of"][1]]
            yb = t1.y - BYPASS_DY
            cv = next(n for n in seq if n.kind == 'control_valve' and t1.x < n.x < t2.x)
            bp.x, bp.y, bp.row = (t1.x + cv.x) / 2, yb, t1.row
            add_edge(t1, bp, pts=[(t1.x, t1.y), (t1.x, yb), (bp.x - PORT_HALF["gate_valve"], yb)])
            add_edge(bp, t2, pts=[(bp.x + PORT_HALF["gate_valve"], yb), (t2.x, yb), (t2.x, t2.y)])

    # ---- 4. instruments and control loops (signals)
    def bubble(kind, tag, x, y, row):
        return new(kind, tag, x=x, y=y, row=row)

    for letter, loop_no, cv, meas, r in loops:
        tt, cc, _ = LOOP_LETTERS[letter]
        yb = plant.row_y[r] - BUBBLE_DY
        ctrl = bubble("controller", f"{cc}-{loop_no}", cv.x, yb, r)
        if meas is not None:
            tx = bubble("transmitter", f"{tt}-{loop_no}", meas.x, yb, r)
            top = meas.y - {"tank": 48, "vessel": 58, "exchanger": 28}[meas.kind]
            add_edge(meas, tx, "signal", [(meas.x, top), (tx.x, yb + 22)], "measure")
        else:
            # flow element on the pipe just upstream of the control station
            seq = rows_nodes[r]
            i = seq.index(cv)
            t1 = seq[i - 2]
            prev = seq[i - 3]
            fx = (prev.x + PORT_HALF[prev.kind] + t1.x) / 2
            tx = bubble("transmitter", f"{tt}-{loop_no}", fx, yb, r)
            tx.meta["on_line"] = (prev.id, t1.id)
            add_edge(tx, tx, "signal", [(fx, plant.row_y[r] - 4), (fx, yb + 22)], "measure")
            plant.edges[-1].src = "line"
        tx.meta["loop"] = loop_no
        ctrl.meta["loop"] = loop_no
        ctrl.meta["measures"] = meas.id if meas else None
        add_edge(tx, ctrl, "signal", [(tx.x + (22 if tx.x < ctrl.x else -22), yb),
                                      (ctrl.x + (-22 if tx.x < ctrl.x else 22), yb)], "transmit")
        add_edge(ctrl, cv, "signal", [(ctrl.x, yb + 22), (cv.x, cv.y - 34)], "actuate")

    for n in list(plant.nodes.values()):
        if n.meta.get("gauge"):
            g = bubble("gauge", f"PI-{tg.take('PI', 501)}", n.x, plant.row_y[n.row] - BUBBLE_DY, n.row)
            add_edge(n, g, "signal", [(n.x, n.y - 26), (g.x, g.y + 22)], "measure")
            g.meta["on"] = n.id

    # ---- 5. transfer lines between rows (these create pipe crossings)
    _add_transfers(plant, rows_nodes, rng, hv_tag, new, add_edge)

    # ---- 5b. pump casing drains (own random stream: sheets without drains are unchanged)
    if dials.drain_prob > 0:
        drng = random.Random(f"{seed}-drain")
        dtg = Tagger(drng)
        for pmp in [n for n in plant.nodes.values() if n.kind == "pump"]:
            if drng.random() < dials.drain_prob:
                dv = new("drain_valve", f"DV-{dtg.take('DV', 601)}", x=pmp.x - 46, y=pmp.y + 66, row=pmp.row, orient="v")
                add_edge(pmp, dv, pts=[(pmp.x - 22, pmp.y + 14), (pmp.x - 46, pmp.y + 14),
                                       (pmp.x - 46, dv.y - PORT_HALF["gate_valve"])])
                tg.used.setdefault("DV", []).extend(dtg.used.get("DV", [])[-1:])

    # ---- 6. sheet size and crossings
    xs = [n.x for n in plant.nodes.values()]
    plant.width = int(max(xs) + 120)
    plant.height = int(plant.row_y[-1] + 160)
    plant.crossings = find_crossings(plant)
    plant.used_numbers = tg.used
    return plant


def _gaps(seq: list[Node]):
    """Free pipe intervals on a line where a vertical transfer can tee in."""
    out = []
    in_station = False
    for a, b in zip(seq, seq[1:]):
        if a.kind == "tee" and "bypass_of" in a.meta:
            in_station = True
        if not in_station and a.kind != "offpage_in" and b.kind != "offpage_out":
            lo = a.x + SLOT_W[a.kind] / 2 + 12
            hi = b.x - SLOT_W[b.kind] / 2 - 12
            if hi - lo >= 0:
                out.append((lo, hi, a, b))
        if b.kind == "tee" and in_station and "bypass_of" not in b.meta:
            in_station = False
    return out


def _add_transfers(plant, rows_nodes, rng, hv_tag, new, add_edge):
    d = plant.dials
    if d.rows < 2 or d.transfer_lines <= 0:
        return
    used_x: list[float] = []
    bubbles = [n for n in plant.nodes.values() if n.kind in INSTRUMENTS]
    attempts = 0
    made = 0
    while made < d.transfer_lines and attempts < 200:
        attempts += 1
        i, j = sorted(rng.sample(range(d.rows), 2))
        if made < d.transfer_lines // 2 + 1 and j - i < 2 and d.rows >= 3 and rng.random() < 0.6:
            continue  # favour lines that skip a row so real crossings appear
        cand = []
        for lo, hi, a, b in _gaps(rows_nodes[i]):
            for lo2, hi2, a2, b2 in _gaps(rows_nodes[j]):
                L, H = max(lo, lo2), min(hi, hi2)
                if H >= L:
                    cand.append(((L + H) / 2, (a, b), (a2, b2)))
        rng.shuffle(cand)
        for x, (a, b), (a2, b2) in cand:
            if any(abs(x - u) < 50 for u in used_x):
                continue
            # keep clear of symbols on the rows in between and of bubbles we pass
            blocked = False
            for k in range(i + 1, j):
                for nd in rows_nodes[k]:
                    if abs(nd.x - x) < SLOT_W[nd.kind] / 2 + 14:
                        blocked = True
            for bb in bubbles:
                if i < bb.row <= j and abs(bb.x - x) < 40:
                    blocked = True
            if blocked:
                continue
            yi, yj = plant.row_y[i], plant.row_y[j]
            ti = new("tee", None, x=x, y=yi, row=i)
            tj = new("tee", None, x=x, y=yj, row=j)
            vy = yi + ROW_H * 0.42
            hv = new("gate_valve", hv_tag(), x=x, y=vy, row=i, orient="v")
            hv.meta["transfer"] = True
            _split(plant, rows_nodes[i], a, b, ti)
            _split(plant, rows_nodes[j], a2, b2, tj)
            down = rng.random() < 0.65
            src, dst = (ti, tj) if down else (tj, ti)
            if down:
                add_edge(ti, hv, pts=[(x, yi), (x, vy - 16)])
                add_edge(hv, tj, pts=[(x, vy + 16), (x, yj)])
            else:
                add_edge(tj, hv, pts=[(x, yj), (x, vy + 16)])
                add_edge(hv, ti, pts=[(x, vy - 16), (x, yi)])
            hv.meta["flow_down"] = down
            used_x.append(x)
            made += 1
            break


def _split(plant: Plant, seq: list[Node], a: Node, b: Node, tee: Node):
    """Insert `tee` into the process edge a->b."""
    for e in plant.edges:
        if e.kind == "process" and e.src == a.id and e.dst == b.id:
            plant.edges.remove(e)
            p0, p1 = e.pts[0], e.pts[-1]
            plant.edges.append(Edge(a.id, tee.id, "process", [p0, (tee.x, tee.y)], id=e.id + "a"))
            plant.edges.append(Edge(tee.id, b.id, "process", [(tee.x, tee.y), p1], id=e.id + "b"))
            seq.insert(seq.index(b), tee)
            return
    # edge may already have been split by an earlier transfer: find the piece covering tee.x
    for e in plant.edges:
        if e.kind != "process" or len(e.pts) != 2:
            continue
        (x0, y0), (x1, y1) = e.pts
        if y0 == y1 == tee.y and min(x0, x1) < tee.x < max(x0, x1):
            plant.edges.remove(e)
            plant.edges.append(Edge(e.src, tee.id, "process", [(x0, y0), (tee.x, tee.y)], id=e.id + "a"))
            plant.edges.append(Edge(tee.id, e.dst, "process", [(tee.x, tee.y), (x1, y1)], id=e.id + "b"))
            return
    raise RuntimeError("could not split edge for transfer tee")


def segments(e: Edge):
    return list(zip(e.pts, e.pts[1:]))


def find_crossings(plant: Plant):
    """Points where two process pipes cross WITHOUT being connected (no shared node)."""
    out = []
    pe = [e for e in plant.edges if e.kind == "process"]
    for ia in range(len(pe)):
        for ib in range(ia + 1, len(pe)):
            a, b = pe[ia], pe[ib]
            if {a.src, a.dst} & {b.src, b.dst}:
                continue
            for (p, q) in segments(a):
                for (r, s) in segments(b):
                    pt = _cross(p, q, r, s)
                    if pt:
                        out.append((pt[0], pt[1], a.id, b.id))
    return out


def _cross(p, q, r, s):
    """Interior intersection of two axis-aligned segments, else None."""
    h1 = p[1] == q[1]
    h2 = r[1] == s[1]
    if h1 == h2:
        return None
    hp, hq, vr, vs = (p, q, r, s) if h1 else (r, s, p, q)
    y = hp[1]
    x = vr[0]
    if min(hp[0], hq[0]) + 1 < x < max(hp[0], hq[0]) - 1 and min(vr[1], vs[1]) + 1 < y < max(vr[1], vs[1]) - 1:
        return (x, y)
    return None
