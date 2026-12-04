"""Topology agent tools. Deterministic NetworkX over the drawing graph: the language model
chooses which tool to call and phrases the result; it never invents a path or a valve."""
from __future__ import annotations

import networkx as nx

from pidfactory.plant import EQUIPMENT, MAJOR
from pidfactory.score import norm_tag
from pidfactory.tasks import first_major_downstream

from ..context import Ctx
from ..drawings import get_drawing, get_plant, list_drawings, node_px
from .parse_tag import parse_tag


class ToolError(Exception):
    """Raised for a request the tool cannot answer; returned to the model as {error, ...}."""

    def __init__(self, error: str, **data):
        super().__init__(error)
        self.data = {"error": error, **data}


def citation(doc: dict, tags) -> dict:
    return {"sheet_id": doc["sheet_id"], "title": doc.get("title", doc["sheet_id"]),
            "tags": [t for t in tags if t]}


def highlight(ctx: Ctx, doc: dict, plant, node_ids, edges=(), role="path", roles: dict | None = None) -> dict:
    nodes = []
    for nid in node_ids:
        n = plant.nodes[nid]
        x, y = node_px(doc, n)
        nodes.append({"id": nid, "tag": n.tag, "kind": n.kind, "x": x, "y": y, "sx": n.x, "sy": n.y,
                      "role": (roles or {}).get(nid, role)})
    hl = {"sheet_id": doc["sheet_id"], "nodes": nodes, "edges": [list(e) for e in edges], "role": role}
    ctx.event("highlight", **hl)
    return hl


def resolve(ctx: Ctx, tag: str, sheet_id: str | None = None):
    """(drawing, plant, node) for an exact tag, searching the given sheet, then the current
    one, then the whole register. Raises ToolError if absent or on several sheets."""
    want = norm_tag(tag)
    order = [s for s in (sheet_id, ctx.sheet_id) if s]
    docs = [get_drawing(s) for s in order] + list_drawings()
    seen, hits = set(), []
    for d in docs:
        if not d or d["sheet_id"] in seen:
            continue
        seen.add(d["sheet_id"])
        p = get_plant(d["sheet_id"])
        for n in p.nodes.values():
            if n.tag and norm_tag(n.tag) == want:
                hits.append((d, p, n))
        if hits and d["sheet_id"] in order:
            break
    if not hits:
        raise ToolError("tag_not_found", tag=tag, hint="call find_tag with the spoken words to get the nearest tags")
    if len(hits) > 1:
        raise ToolError("tag_on_several_sheets", tag=tag,
                        sheets=[{"sheet_id": d["sheet_id"], "title": d.get("title")} for d, _, _ in hits])
    return hits[0]


def all_tags(ctx: Ctx) -> list[tuple[str, str]]:
    out = []
    for d in list_drawings():
        for n in d["nodes"]:
            if n.get("tag") and n["kind"] not in ("offpage_in", "offpage_out"):
                out.append((n["tag"], d["sheet_id"]))
    return out


# ------------------------------------------------------------------ tools
def find_tag(ctx: Ctx, spoken: str, asr_confidence: float | None = None) -> dict:
    """Locate a tag the operator spoke. Returns where it is (sheet, position) or, when the
    match is not clear, the candidates to ask about. Never picks a near miss on its own."""
    pairs = all_tags(ctx)
    current = [t for t, s in pairs if s == ctx.sheet_id]
    # search the open sheet first; fall back to the whole register
    res = parse_tag(spoken, current, asr_confidence) if current else None
    if not res or not res["candidates"] or res["candidates"][0]["score"] < 1.0:
        res = parse_tag(spoken, [t for t, _ in pairs], asr_confidence)
    sheets_of = {}
    for t, s in pairs:
        sheets_of.setdefault(t, []).append(s)
    for c in res["candidates"]:
        c["sheets"] = sorted(set(sheets_of.get(c["tag"], [])))
    out = {"heard": res["heard"], "candidates": res["candidates"], "accepted": None,
           "needs_confirmation": res["needs_confirmation"], "spell": res["spell"]}
    if not res["candidates"]:
        out["say"] = "tag_not_found"
        return out
    if res["accept"]:
        tag = res["accept"]
        sheets = sheets_of[tag]
        if len(sheets) > 1 and ctx.sheet_id not in sheets:
            out["say"] = "tag_on_several_sheets"
            out["needs_confirmation"] = True
            return out
        d, p, n = resolve(ctx, tag, ctx.sheet_id if ctx.sheet_id in sheets else sheets[0])
        ctx.sheet_id = d["sheet_id"]
        out.update(accepted=tag, sheet_id=d["sheet_id"], kind=n.kind,
                   citation=citation(d, [tag]), highlight=highlight(ctx, d, p, [n.id], role="target"))
    return out


def trace_path(ctx: Ctx, from_tag: str, to_tag: str) -> dict:
    """Follow the flow arrows from one item to another. Crossings without a junction are
    not connections. Returns the tags along the path, or says there is no flow path."""
    d, p, a = resolve(ctx, from_tag)
    _, _, b = resolve(ctx, to_tag, d["sheet_id"])
    g = p.process_graph()
    if nx.has_path(g, a.id, b.id):
        path = nx.shortest_path(g, a.id, b.id)
        tags = [p.nodes[n].tag for n in path if p.nodes[n].tag]
        hl = highlight(ctx, d, p, path, list(zip(path, path[1:])))
        return {"flows": True, "path_tags": tags, "citation": citation(d, tags), "highlight": hl}
    back = nx.has_path(g, b.id, a.id)
    linked = nx.has_path(g.to_undirected(), a.id, b.id)
    return {"flows": False, "reverse_flow": back, "connected_by_pipe": linked,
            "citation": citation(d, [a.tag, b.tag]),
            "highlight": highlight(ctx, d, p, [a.id, b.id], role="target")}


def neighbors(ctx: Ctx, tag: str, direction: str = "both") -> dict:
    """What is directly upstream and downstream of an item, and the first pump or equipment
    reached each way ('what feeds E-103?', 'where does P-101 discharge?')."""
    d, p, n = resolve(ctx, tag)
    g = p.process_graph()
    if n.id not in g:
        raise ToolError("not_on_a_process_line", tag=tag, kind=n.kind)

    def first_major(start, step):
        found, seen, stack, via = [], {start}, [start], {}
        while stack:
            u = stack.pop()
            for v in step(u):
                if v in seen:
                    continue
                seen.add(v)
                via[v] = u
                if p.nodes[v].kind in MAJOR or p.nodes[v].kind.startswith("offpage"):
                    found.append(v)
                else:
                    stack.append(v)
        return found, via

    out = {"tag": n.tag, "kind": n.kind}
    path_nodes, edges = {n.id}, []
    for name, step in (("upstream", g.predecessors), ("downstream", g.successors)):
        if direction not in (name, "both"):
            continue
        found, via = first_major(n.id, step)
        out[name] = [{"tag": p.nodes[v].tag, "kind": p.nodes[v].kind} for v in found]
        out[f"{name}_adjacent"] = [p.nodes[v].tag or p.nodes[v].kind for v in step(n.id)]
        for v in found:
            u = v
            while u in via:
                path_nodes.add(u)
                edges.append((via[u], u) if name == "downstream" else (u, via[u]))
                u = via[u]
    tags = [n.tag] + [x["tag"] for k in ("upstream", "downstream") for x in out.get(k, [])]
    out["citation"] = citation(d, tags)
    out["highlight"] = highlight(ctx, d, p, sorted(path_nodes), edges)
    return out


def loop_members(ctx: Ctx, tag: str) -> dict:
    """The control loop an instrument or control valve belongs to: transmitter, controller,
    valve, and the equipment or line the transmitter measures."""
    d, p, n = resolve(ctx, tag)
    loop = n.meta.get("loop")
    if loop is None and "-" in (n.tag or ""):
        num = n.tag.split("-", 1)[1]
        loop = int(num) if num.isdigit() else num
    members = [m for m in p.nodes.values() if m.tag and m.kind in ("transmitter", "controller", "control_valve")
               and m.tag.split("-", 1)[1] == str(loop)]
    if not members:
        raise ToolError("not_in_a_control_loop", tag=tag, kind=n.kind)
    ctrl = next((m for m in members if m.kind == "controller"), None)
    measured = None
    if ctrl and ctrl.meta.get("measures"):
        measured = p.nodes[ctrl.meta["measures"]].tag
    elif any(m.kind == "transmitter" and m.meta.get("on_line") for m in members):
        measured = "the process line (flow element)"
    sg = p.signal_graph()
    edges = [(u, v) for u, v in sg.edges if u in {m.id for m in members} or v in {m.id for m in members}]
    out = {"loop": loop, "members": [{"tag": m.tag, "kind": m.kind} for m in members], "measures": measured}
    ids = [m.id for m in members] + ([ctrl.meta["measures"]] if ctrl and ctrl.meta.get("measures") else [])
    out["citation"] = citation(d, [m.tag for m in members] + ([measured] if measured and "-" in measured else []))
    out["highlight"] = highlight(ctx, d, p, ids, [e for e in edges if e[0] in p.nodes and e[1] in p.nodes])
    return out


def describe_sheet(ctx: Ctx, sheet_id: str | None = None) -> dict:
    """Onboarding summary facts for a sheet: lines, equipment, loops, isolation hazards.
    Flash turns these into the spoken walkthrough; the facts themselves are computed."""
    from pidfactory.tasks import isolation_set
    sid = sheet_id or ctx.sheet_id
    d = get_drawing(sid)
    if d is None:
        raise ToolError("sheet_not_found", sheet_id=sid)
    p = get_plant(sid)
    lines = []
    for r, (cin, cout) in enumerate(p.row_connectors):
        items = sorted((n for n in p.nodes.values() if n.row == r and n.kind in MAJOR), key=lambda n: n.x)
        lines.append({"from": cin, "to": cout, "items": [n.tag for n in items]})
    loops = sorted({n.tag for n in p.nodes.values() if n.kind == "controller"})
    hazards = []
    for n in p.nodes.values():
        if n.kind in MAJOR and n.tag and isolation_set(p, n.id) is None:
            hazards.append(f"{n.tag} has a route off the sheet with no hand valve: isolation needs another drawing")
    transfers = [n.tag for n in p.nodes.values() if n.meta.get("transfer")]
    return {"sheet_id": sid, "title": d.get("title"), "unit": d.get("unit"), "lines": lines,
            "equipment": sorted(n.tag for n in p.nodes.values() if n.kind in EQUIPMENT),
            "pumps": sorted(n.tag for n in p.nodes.values() if n.kind == "pump"),
            "control_loops": loops, "transfer_valves": transfers, "hazards": hazards,
            "citation": citation(d, [])}


def export_components(ctx: Ctx, sheet_id: str | None = None) -> dict:
    """Component list for CMMS upload: tag, kind, line, and what it connects to."""
    sid = sheet_id or ctx.sheet_id
    d = get_drawing(sid)
    p = get_plant(sid)
    g = p.process_graph()
    rows = []
    for n in sorted(p.nodes.values(), key=lambda n: (n.row, n.x)):
        if not n.tag or n.kind.startswith("offpage"):
            continue
        rows.append({"tag": n.tag, "kind": n.kind, "line": n.row + 1, "sheet": sid,
                     "upstream": [p.nodes[u].tag for u in g.predecessors(n.id) if p.nodes[u].tag] if n.id in g else [],
                     "downstream": [p.nodes[v].tag for v in g.successors(n.id) if p.nodes[v].tag] if n.id in g else []})
    return {"sheet_id": sid, "title": d.get("title"), "components": rows}
