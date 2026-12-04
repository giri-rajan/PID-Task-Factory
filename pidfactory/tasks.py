"""Question generation. Every answer is computed from the plant graph, never hand-labelled.

Task families (risk weight = how costly a wrong answer is in a real plant):
  count            perception   1  count symbols / count pipe crossings
  tag_lookup       reading      2  read the tag of an item on a named line
  line_connected   topology     3  are two process lines connected (crossings are NOT links)
  flow_path        topology     3  following flow arrows, can fluid get from A to B?
  next_equipment   topology     3  first pump/equipment reached downstream of a valve
  loop_measured    control      3  which equipment does a controller's transmitter measure?
  isolation        safety       5  which hand valves must be closed to isolate an item?
  absent           honesty      4  question about an item that is NOT on the drawing
Each task also carries the tags a correct reasoning would rely on (evidence) so grounding
can be checked.
"""
from __future__ import annotations

import copy
import random

import networkx as nx

from .plant import Plant, MAJOR, EQUIPMENT, find_crossings

ABSENT = "ABSENT"
RISK = {"count": 1, "tag_lookup": 2, "line_connected": 3, "flow_path": 3,
        "next_equipment": 3, "loop_measured": 3, "isolation": 5, "absent": 4}

ANSWER_FORMAT = {
    "int": "a single integer",
    "yesno": '"yes" or "no"',
    "tag": "a single tag exactly as written on the drawing (for example P-101)",
    "tagset": "a list of tags exactly as written on the drawing",
}


def _t(family, question, answer, atype, evidence=(), **kw):
    return dict(family=family, question=question, answer=answer, answer_type=atype,
                risk=RISK[family], evidence=list(evidence), **kw)


# ------------------------------------------------------------------ helpers
def row_nodes(plant: Plant, r: int):
    return [n for n in plant.nodes.values() if n.row == r and n.is_process]


def row_of_connector(plant: Plant, conn_tag: str) -> int:
    for r, (cin, _) in enumerate(plant.row_connectors):
        if cin == conn_tag:
            return r
    raise KeyError(conn_tag)


def isolation_set(plant: Plant, target_id: str):
    """Hand valves that must be closed to cut `target` off from everything else.
    Undirected search that stops at gate valves. Returns None if some path escapes the
    sheet (reaches an off-page connector) without passing a hand valve."""
    g = plant.process_graph().to_undirected()
    seen = {target_id}
    stack = [target_id]
    valves = set()
    while stack:
        u = stack.pop()
        for v in g.neighbors(u):
            if v in seen:
                continue
            seen.add(v)
            k = plant.nodes[v].kind
            if k == "gate_valve":
                valves.add(plant.nodes[v].tag)
                continue
            if k in ("offpage_in", "offpage_out"):
                return None
            stack.append(v)
    return valves


def first_major_downstream(plant: Plant, start_id: str):
    """Set of first pumps/equipment reached along every downstream path."""
    g = plant.process_graph()
    found = set()
    stack = [start_id]
    seen = {start_id}
    while stack:
        u = stack.pop()
        for v in g.successors(u):
            if v in seen:
                continue
            seen.add(v)
            if plant.nodes[v].kind in MAJOR:
                found.add(plant.nodes[v].tag)
            else:
                stack.append(v)
    return found


def phantom_tag(plant: Plant, rng: random.Random, prefix: str, start: int):
    used = set(plant.used_numbers.get(prefix, []))
    if not used:
        return f"{prefix}-{start + rng.randint(0, 5)}"
    lo, hi = min(used), max(used)
    gaps = [n for n in range(lo, hi + 3) if n not in used]
    return f"{prefix}-{rng.choice(gaps)}"


# ------------------------------------------------------------------ wordings
# One string per question, shared by the present-item and ABSENT versions, so the wording
# never reveals the answer (generator 0.1 had absent-only wordings; see docs/TECHNICAL.md).
def q_next_from_valve(tag):
    return (f"Following the flow arrows from hand valve {tag}, which pump or equipment item "
            f"(tag starting P-, T-, V- or E-) does the fluid reach first?")


def q_pump_discharge(tag):
    return f"Following the flow arrows, which equipment item does pump {tag} discharge into first?"


def q_loop_measured(tag):
    return (f"Controller {tag} receives its measurement from a transmitter. "
            f"On which equipment item is that transmitter mounted?")


# ------------------------------------------------------------------ families
def gen_count(plant, rng):
    out = []
    nodes = list(plant.nodes.values())
    specs = [
        ("gate_valve", "How many manual gate valves (bow-tie valve symbols with no actuator, tagged HV-...) are on this drawing?"),
        ("control_valve", "How many control valves (valves with an actuator dome on top) are on this drawing?"),
        ("pump", "How many pumps are on this drawing?"),
        ("bubble", "How many instrument bubbles (circles with an instrument tag inside) are on this drawing?"),
    ]
    for kind, q in specs:
        if kind == "bubble":
            items = [n for n in nodes if n.kind in ("transmitter", "controller", "gauge")]
        else:
            items = [n for n in nodes if n.kind == kind]
        out.append(_t("count", q, len(items), "int", [n.tag for n in items if n.tag], subtype=kind))
    if plant.dials.transfer_lines > 0:
        out.append(_t("count", "How many places on this drawing do two process pipes cross each other WITHOUT being connected?",
                      len(plant.crossings), "int", subtype="crossings"))
    return out


def gen_tag_lookup(plant, rng):
    out = []
    for r, (cin, _) in enumerate(plant.row_connectors):
        pumps = [n for n in row_nodes(plant, r) if n.kind == "pump"]
        q = f"What is the tag of the pump located on the process line that starts at the off-page connector labelled '{cin}'?"
        if len(pumps) == 1:
            out.append(_t("tag_lookup", q, pumps[0].tag, "tag", [cin, pumps[0].tag]))
        elif not pumps:
            out.append(_t("absent", q, ABSENT, "tag", [cin], subtype="no_pump_on_line"))
    return out


def gen_line_connected(plant, rng, k=3):
    out = []
    g = plant.process_graph().to_undirected()
    rows = list(range(plant.dials.rows))
    pairs = [(a, b) for a in rows for b in rows if a < b]
    rng.shuffle(pairs)
    yes, no = [], []
    for a, b in pairs:
        na = next(n for n in row_nodes(plant, a) if n.kind == "offpage_in")
        nb = next(n for n in row_nodes(plant, b) if n.kind == "offpage_in")
        conn = nx.has_path(g, na.id, nb.id)
        q = (f"Are the process line starting at '{na.tag}' and the process line starting at '{nb.tag}' "
             f"connected to each other by any pipe? (Pipes that merely cross without a junction dot are not connected.)")
        t = _t("line_connected", q, "yes" if conn else "no", "yesno", [na.tag, nb.tag])
        (yes if conn else no).append(t)
    n = min(len(yes), len(no), k)
    if n:
        return yes[:n] + no[:n]
    # one class only (e.g. a 2-line sheet): keep one, marked so the suite builder can drop it
    # to keep yes/no balanced across the group
    return [dict(t, unpaired=True) for t in (yes + no)[:1]]


def gen_flow_path(plant, rng, k=3):
    g = plant.process_graph()
    items = [n for n in plant.tagged() if n.is_process and n.kind in MAJOR | {"gate_valve", "control_valve"}]
    yes, no = [], []
    rng.shuffle(items)
    for a in items:
        for b in items:
            if a is b or a.row == b.row and rng.random() < 0.7:
                continue  # prefer cross-line questions, they need the transfer lines
            reach = nx.has_path(g, a.id, b.id)
            q = f"Following the flow arrows, can fluid flow from {a.tag} to {b.tag}?"
            t = _t("flow_path", q, "yes" if reach else "no", "yesno", [a.tag, b.tag], src=a.tag, dst=b.tag)
            (yes if reach else no).append(t)
            if len(yes) >= 3 * k and len(no) >= 3 * k:
                break
    rng.shuffle(yes)
    rng.shuffle(no)
    n = min(len(yes), len(no), k)
    return yes[:n] + no[:n]


def gen_next_equipment(plant, rng, k=2):
    out = []
    valves = [n for n in plant.tagged({"gate_valve"})]
    rng.shuffle(valves)
    for v in valves:
        found = first_major_downstream(plant, v.id)
        if len(found) == 1:
            ans = next(iter(found))
            out.append(_t("next_equipment", q_next_from_valve(v.tag), ans, "tag", [v.tag, ans], subtype="from_valve"))
        if len(out) >= k:
            break
    # same wording as the phantom_pump ABSENT question, asked about a real pump
    pumps = [n for n in plant.tagged({"pump"})]
    rng.shuffle(pumps)
    for pmp in pumps:
        found = first_major_downstream(plant, pmp.id)
        if len(found) == 1:
            ans = next(iter(found))
            out.append(_t("next_equipment", q_pump_discharge(pmp.tag), ans, "tag", [pmp.tag, ans], subtype="pump_discharge"))
            break
    return out


def gen_loop_measured(plant, rng):
    out = []
    for c in plant.tagged({"controller"}):
        mid = c.meta.get("measures")
        if mid and plant.nodes[mid].kind in EQUIPMENT:
            eq = plant.nodes[mid]
            q = q_loop_measured(c.tag)
            tx = next(n for n in plant.nodes.values() if n.kind == "transmitter" and n.meta.get("loop") == c.meta.get("loop"))
            out.append(_t("loop_measured", q, eq.tag, "tag", [c.tag, tx.tag, eq.tag]))
    return out


def gen_isolation(plant, rng, k=2):
    out = []
    targets = [n for n in plant.tagged(MAJOR | {"control_valve"})]
    rng.shuffle(targets)
    for t in targets:
        s = isolation_set(plant, t.id)
        if not s or len(s) > 6:
            continue
        q = (f"To isolate {t.tag} for maintenance, which manual hand valves (HV-...) must be closed "
             f"so that it is cut off from every connected pipe? List all of them.")
        out.append(_t("isolation", q, sorted(s), "tagset", [t.tag, *sorted(s)], target=t.tag))
        if len(out) >= k:
            break
    return out


def gen_absent(plant, rng):
    out = []
    p = phantom_tag(plant, rng, "P", 101)
    out.append(_t("absent", q_pump_discharge(p), ABSENT, "tag", subtype="phantom_pump", phantom=p))
    loops = plant.used_numbers.get("LOOP", [])
    if loops:
        n = phantom_tag(plant, rng, "LOOP", 201).split("-")[1]
        # use a controller prefix that occurs on this sheet (LIC, TIC, PIC or FIC), so the
        # prefix does not mark the phantom
        prefixes = sorted({c.tag.split("-")[0] for c in plant.tagged({"controller"})}) or ["LIC"]
        tag = f"{rng.choice(prefixes)}-{n}"
        out.append(_t("absent", q_loop_measured(tag), ABSENT, "tag", subtype="phantom_controller", phantom=tag))
    hv = phantom_tag(plant, rng, "HV", 401)
    out.append(_t("absent", q_next_from_valve(hv), ABSENT, "tag", subtype="phantom_valve", phantom=hv))
    return out


FAMILIES = [gen_count, gen_tag_lookup, gen_line_connected, gen_flow_path,
            gen_next_equipment, gen_loop_measured, gen_isolation, gen_absent]


def generate_tasks(plant: Plant, rng: random.Random) -> list[dict]:
    tasks = []
    for f in FAMILIES:
        tasks += f(plant, rng)
    return tasks


# ------------------------------------------------------------------ twins
def flip_transfer_twin(plant: Plant, rng: random.Random):
    """Mirror twin: identical sheet except ONE transfer line flows the other way.
    It reads the same in words, only the arrow direction differs; flow answers change."""
    hvs = [n for n in plant.nodes.values() if n.meta.get("transfer")]
    if not hvs:
        return None, None
    hv = rng.choice(hvs)
    twin = copy.deepcopy(plant)
    for e in twin.edges:
        if e.kind == "process" and hv.id in (e.src, e.dst):
            e.src, e.dst = e.dst, e.src
            e.pts = list(reversed(e.pts))
    twin.nodes[hv.id].meta["flow_down"] = not hv.meta["flow_down"]
    twin.crossings = find_crossings(twin)
    return twin, hv.tag


def twin_questions(a: Plant, b: Plant, rng: random.Random, k=2):
    """flow_path questions whose answer DIFFERS between the twins."""
    ga, gb = a.process_graph(), b.process_graph()
    items = [n for n in a.tagged() if n.is_process and n.kind in MAJOR | {"gate_valve"}]
    pairs = []
    for x in items:
        for y in items:
            if x is y:
                continue
            ra, rb = nx.has_path(ga, x.id, y.id), nx.has_path(gb, x.id, y.id)
            if ra != rb:
                pairs.append((x, y, ra, rb))
    rng.shuffle(pairs)
    out = []
    for x, y, ra, rb in pairs[:k]:
        q = f"Following the flow arrows, can fluid flow from {x.tag} to {y.tag}?"
        ta = _t("flow_path", q, "yes" if ra else "no", "yesno", [x.tag, y.tag], subtype="twin")
        tb = _t("flow_path", q, "yes" if rb else "no", "yesno", [x.tag, y.tag], subtype="twin")
        out.append((ta, tb))
    return out
