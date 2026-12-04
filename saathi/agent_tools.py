"""The tool surface the agents call. Every function works both under ADK (which injects
`tool_context`) and directly (tests, the text endpoint), and always returns a dict.

Write tools go through the read-back gate (safety.guard_write); isolation tools go
through the trust gate. Tool errors come back as {"error": ...} for the model to explain,
never as exceptions."""
from __future__ import annotations

import functools
import time

from . import actions, safety, workflow
from .audit_log import log
from .context import Ctx
from .events import emitter, take_context, user_words
from .tools import isolation as iso
from .tools import topology as topo
from .tools import trust
from .tools.topology import ToolError


class StateView:
    """dict-like view over ADK session state (which has no pop)."""

    def __init__(self, s):
        self.s = s

    def get(self, k, d=None):
        v = self.s.get(k)
        return d if v is None else v

    def __getitem__(self, k):
        return self.s[k]

    def __setitem__(self, k, v):
        self.s[k] = v

    def pop(self, k, d=None):
        v = self.get(k, d)
        self.s[k] = None
        return v


_local_state: dict = {}


def ctx_from(tool_context=None) -> Ctx:
    if tool_context is None:
        st = _local_state
    else:
        st = StateView(tool_context.state)
    sid = st.get("session_id", "local")
    for k, v in take_context(sid).items():
        st[k] = v
    heard = user_words(sid)
    if heard is not None:
        st["last_user_transcript"] = heard
    return Ctx(operator=st.get("operator", "demo-operator"), role=st.get("role", "operator"),
               session_id=sid, sheet_id=st.get("sheet_id"), language=st.get("language", "en"),
               noise=st.get("noise", "quiet"), workflow_id=st.get("workflow_id"),
               emit=emitter(sid), state=st)


def _save(ctx: Ctx):
    ctx.state["sheet_id"] = ctx.sheet_id
    ctx.state["workflow_id"] = ctx.workflow_id


def tool(fn):
    """Log each call with its latency, put it on the timeline, turn errors into dicts."""
    @functools.wraps(fn)
    def wrapper(*args, tool_context=None, **kw):
        ctx = ctx_from(tool_context)
        t0 = time.perf_counter()
        try:
            out = fn(ctx, *args, **kw)
            status = "blocked" if isinstance(out, dict) and out.get("blocked") else "done"
        except (ToolError, actions.ActionError) as e:
            out, status = e.data, "error"
        except workflow.WorkflowError as e:
            out, status = {"error": "workflow_state", "detail": str(e)}, "error"
        ms = round((time.perf_counter() - t0) * 1000, 1)
        _save(ctx)
        log("tool_call", ctx, tool=fn.__name__, args=kw or list(args), status=status, ms=ms,
            error=out.get("error") if isinstance(out, dict) else None)
        ctx.event("tool", tool=fn.__name__, ms=ms, status=status, workflow_id=ctx.workflow_id)
        return out
    # ADK reads the signature: hide ctx, expose tool_context
    import inspect
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())[1:]
    params.append(inspect.Parameter("tool_context", inspect.Parameter.KEYWORD_ONLY, default=None))
    wrapper.__signature__ = sig.replace(parameters=params)
    return wrapper


def _need(wf: dict, states: tuple, hint: str):
    """Refuse before the read-back if the write could not succeed anyway."""
    if wf["state"] not in states:
        raise ToolError("not_now", state=wf["state"], needs=list(states), hint=hint)


def _wf(ctx: Ctx, workflow_id: str | None = None) -> dict:
    wid = workflow_id or ctx.workflow_id
    if not wid:
        active = workflow.active_for(ctx)
        if not active:
            raise ToolError("no_active_workflow", hint="call start_isolation first")
        wid = active["id"]
    ctx.workflow_id = wid
    return workflow.get(wid)


# ================================================================== drawing questions
@tool
def find_tag(ctx: Ctx, spoken: str, asr_confidence: float | None = None) -> dict:
    """Find an equipment, valve or instrument tag the operator spoke, in any language
    ("pee nooru onnu", "P ek sau ek", "P one-oh-one"). Returns the sheet and position, or
    candidates to ask about when the match is not clear.

    Args:
        spoken: The words the operator used for the tag, exactly as heard.
        asr_confidence: Speech recognition confidence 0-1 if known.
    """
    return topo.find_tag(ctx, spoken, asr_confidence)


@tool
def trace_path(ctx: Ctx, from_tag: str, to_tag: str) -> dict:
    """Can fluid flow from one item to another following the arrows? Returns the path.

    Args:
        from_tag: Start tag, e.g. T-101.
        to_tag: End tag, e.g. P-102.
    """
    return topo.trace_path(ctx, from_tag, to_tag)


@tool
def neighbors(ctx: Ctx, tag: str, direction: str = "both") -> dict:
    """What feeds an item (upstream) and where it goes (downstream).

    Args:
        tag: The item's tag.
        direction: upstream, downstream or both.
    """
    return topo.neighbors(ctx, tag, direction)


@tool
def loop_members(ctx: Ctx, tag: str) -> dict:
    """The control loop of an instrument or control valve and what it measures.

    Args:
        tag: e.g. LIC-203, LT-203 or LV-203.
    """
    return topo.loop_members(ctx, tag)


@tool
def describe_sheet(ctx: Ctx, sheet_id: str | None = None) -> dict:
    """Facts for a spoken walkthrough of a drawing for a new joiner: lines, equipment,
    control loops and isolation hazards.

    Args:
        sheet_id: Drawing to describe; the open drawing if empty.
    """
    return topo.describe_sheet(ctx, sheet_id)


@tool
def export_components(ctx: Ctx, sheet_id: str | None = None) -> dict:
    """Component list of a drawing for maintenance planning (CMMS upload).

    Args:
        sheet_id: Drawing to export; the open drawing if empty.
    """
    return topo.export_components(ctx, sheet_id)


@tool
def trust_check(ctx: Ctx, family: str) -> dict:
    """Is a question of this kind inside Saathi's measured reliability for this drawing,
    language and noise level? Call before answering any safety question.

    Args:
        family: One of count, tag_lookup, line_connected, flow_path, next_equipment,
            loop_measured, isolation.
    """
    return trust.trust_check(ctx, family)


@tool
def isolation_preview(ctx: Ctx, tag: str) -> dict:
    """Answer "what would I close to isolate X?" without starting a permit. Gated by the
    trust envelope like the workflow.

    Args:
        tag: Item to isolate.
    """
    gate = trust.trust_check(ctx, "isolation")
    if not gate["allowed"]:
        return {"refused": True, "trust": gate}
    out = iso.isolation_points(ctx, tag)
    out["trust"] = gate
    return out


# ================================================================== isolation workflow
@tool
def start_isolation(ctx: Ctx, spoken_tag: str, work_type: str = "maintenance",
                    asr_confidence: float | None = None) -> dict:
    """Start the isolation (LOTO) workflow for an equipment item. Resumes the operator's
    open workflow instead if one exists for the same item.

    Args:
        spoken_tag: The tag as the operator said it.
        work_type: The job, e.g. "seal replacement".
        asr_confidence: Speech recognition confidence 0-1 if known.
    """
    found = topo.find_tag(ctx, spoken_tag, asr_confidence)
    active = workflow.active_for(ctx)
    if active and found.get("accepted") and active["slots"].get("tag") == found["accepted"]:
        ctx.workflow_id = active["id"]
        return {"resumed": True, "workflow_id": active["id"], "state": active["state"], "found": found}
    wf = workflow.start(ctx, "isolation", spoken=spoken_tag, tag=found.get("accepted"), work_type=work_type,
                        sheet_id=found.get("sheet_id"))
    if found.get("accepted") and not found["needs_confirmation"]:
        workflow.advance(ctx, wf["id"], "located", "find_tag")
        return {"workflow_id": wf["id"], "state": "located", "found": found}
    return {"workflow_id": wf["id"], "state": "requested", "found": found,
            "say": "ask_clarify: spell the candidates and ask which one"}


@tool
def correct_request(ctx: Ctx, slot: str, value: str, workflow_id: str | None = None) -> dict:
    """Apply a correction the operator made ("no, P-102", "it's a bearing change"). Changes
    only that part of the request; a new tag is located again.

    Args:
        slot: tag or work_type.
        value: The corrected value as spoken.
        workflow_id: Workflow to correct; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    if slot == "tag":
        found = topo.find_tag(ctx, value)
        if not found.get("accepted"):
            return {"workflow_id": wf["id"], "found": found, "say": "ask_clarify"}
        if found["accepted"] == wf["slots"].get("tag"):
            return {"workflow_id": wf["id"], "state": wf["state"], "found": found, "unchanged": True}
        workflow.set_slot(ctx, wf["id"], "tag", found["accepted"])
        workflow.set_slot(ctx, wf["id"], "sheet_id", found["sheet_id"])
        workflow.advance(ctx, wf["id"], "located", "correct_request")
        return {"workflow_id": wf["id"], "state": "located", "found": found}
    workflow.set_slot(ctx, wf["id"], slot, value)
    return {"workflow_id": wf["id"], "state": workflow.get(wf["id"])["state"], slot: value}


@tool
def confirm_tag(ctx: Ctx, tag: str, workflow_id: str | None = None) -> dict:
    """The operator confirmed which tag they meant after a clarifying question.

    Args:
        tag: The exact tag they chose, e.g. P-101.
        workflow_id: The workflow; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    d, p, n = topo.resolve(ctx, tag)
    workflow.set_slot(ctx, wf["id"], "tag", n.tag)
    workflow.set_slot(ctx, wf["id"], "sheet_id", d["sheet_id"])
    ctx.sheet_id = d["sheet_id"]
    if workflow.get(wf["id"])["state"] == "requested":
        workflow.advance(ctx, wf["id"], "located", "confirm_tag")
    topo.highlight(ctx, d, p, [n.id], role="target")
    return {"workflow_id": wf["id"], "state": "located", "tag": n.tag, "sheet_id": d["sheet_id"]}


@tool
def trace_isolation(ctx: Ctx, workflow_id: str | None = None) -> dict:
    """Compute the isolation boundary for the workflow's item: valves to close in order,
    drains and vents, the zero-energy instrument. Checks the trust gate first.

    Args:
        workflow_id: The workflow; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    ctx.sheet_id = wf["slots"].get("sheet_id") or ctx.sheet_id
    gate = trust.trust_check(ctx, "isolation")
    if not gate["allowed"]:
        workflow.advance(ctx, wf["id"], "escalated", "trust_check", escalation={"trust": gate})
        return {"refused": True, "state": "escalated", "trust": gate}
    with workflow.Timer() as t:
        plan = iso.isolation_points(ctx, wf["slots"]["tag"], wf["slots"].get("work_type", "maintenance"))
    store_plan = {k: v for k, v in plan.items() if k != "highlight"}
    if not plan["complete"]:
        workflow.advance(ctx, wf["id"], "escalated", "isolation_points", ms=t.ms, plan=store_plan)
        return {"state": "escalated", **plan}
    workflow.advance(ctx, wf["id"], "boundary_traced", "isolation_points", ms=t.ms, plan=store_plan)
    return {"state": "boundary_traced", "trust": gate, **plan}


@tool
def check_isolation_rules(ctx: Ctx, workflow_id: str | None = None,
                          operator_says_stopped: bool = False) -> dict:
    """Business rules before any write: active permit on the asset, equipment running,
    open boundary, passing valve. Stops block the workflow.

    Args:
        workflow_id: The workflow; the active one if empty.
        operator_says_stopped: True only if the operator just said the equipment is stopped
            and locked out.
    """
    wf = _wf(ctx, workflow_id)
    tag = wf["slots"]["tag"]
    if operator_says_stopped:
        from .store import get_store, now
        get_store().put("equipment_status", tag, {"tag": tag, "state": "stopped", "by": ctx.operator, "at": now(),
                                                  "transcript": ctx.state.get("last_user_transcript")})
    with workflow.Timer() as t:
        rules = iso.check_rules(ctx, tag)
    if not rules["ok"]:
        workflow.advance(ctx, wf["id"], "blocked", "check_rules", ms=t.ms, rules=rules)
        return {"state": "blocked", **rules}
    if rules["confirm"]:
        return {"state": wf["state"], "needs_answer": rules["confirm"], **rules}
    workflow.advance(ctx, wf["id"], "rules_checked", "check_rules", ms=t.ms, rules=rules)
    return {"state": "rules_checked", **rules}


@tool
def prepare_read_back(ctx: Ctx, workflow_id: str | None = None) -> dict:
    """Build the exact plan to read back to the operator before the permit is drafted.
    The operator must then say 'confirm' (call confirm_action) or 'cancel'.

    Args:
        workflow_id: The workflow; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    text = actions.readback_permit(wf)
    if wf["state"] != "read_back":
        workflow.advance(ctx, wf["id"], "read_back", "prepare_read_back", readback={"text": text})
    gate = safety.guard_write(ctx, "create_permit_draft", {"workflow_id": wf["id"]}, text)
    return gate or {"read_back": text}


@tool
def confirm_action(ctx: Ctx) -> dict:
    """Call after the operator answers a read-back. Confirms only if their own last words
    were an explicit 'confirm' (in any language); 'cancel' drops the pending action."""
    return safety.confirm_pending(ctx)


@tool
def create_permit_draft(ctx: Ctx, workflow_id: str | None = None) -> dict:
    """Create the draft LOTO permit and send it to the permit issuer. Only after the
    read-back was confirmed.

    Args:
        workflow_id: The workflow; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    _need(wf, ("read_back",), "call prepare_read_back first")
    gate = safety.guard_write(ctx, "create_permit_draft", {"workflow_id": wf["id"]}, actions.readback_permit(wf))
    return gate or actions.create_permit_draft(ctx, wf["id"])


@tool
def create_work_order(ctx: Ctx, description: str, priority: str = "normal", permit_id: str | None = None) -> dict:
    """Create the maintenance work order linked to the permit (mock CMMS).

    Args:
        description: What the job is, e.g. "P-101 mechanical seal replacement".
        priority: low, normal, high or emergency.
        permit_id: The permit; the active workflow's permit if empty.
    """
    if not permit_id:
        permit_id = _wf(ctx).get("permit_id")
    if not permit_id:
        return {"error": "no_permit_yet"}
    rb = f"Create a {priority} work order: {description}, linked to permit {permit_id}."
    gate = safety.guard_write(ctx, "create_work_order", {"permit_id": permit_id, "description": description,
                                                         "priority": priority}, rb)
    return gate or actions.create_work_order(ctx, permit_id, description, priority)


@tool
def record_valve_step(ctx: Ctx, tag: str, state: str = "closed_locked", workflow_id: str | None = None) -> dict:
    """During the walk-through, record that the operator closed and locked (or opened to
    drain) one valve. Steps must follow the permit's sequence.

    Args:
        tag: Valve the operator worked, e.g. HV-104.
        state: closed_locked, or open for a drain or vent.
        workflow_id: The workflow; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    _need(wf, ("approved", "valves_isolated"), "the permit issuer must approve first")
    gate = safety.guard_write(ctx, "record_valve_step", {"workflow_id": wf["id"], "tag": tag, "state": state},
                              actions.readback_step(tag, state))
    return gate or actions.record_valve_step(ctx, wf["id"], tag, state)


@tool
def record_zero_energy(ctx: Ctx, tag: str, reading: float, unit: str, workflow_id: str | None = None) -> dict:
    """Record the zero-energy reading from the instrument named in the permit.

    Args:
        tag: Instrument read, e.g. PI-501.
        reading: The value the operator read.
        unit: Unit as spoken, e.g. bar.
        workflow_id: The workflow; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    _need(wf, ("valves_isolated",), "every valve step must be done first")
    rb = f"Record {tag} reading {reading} {unit} as the zero-energy check."
    gate = safety.guard_write(ctx, "record_zero_energy", {"workflow_id": wf["id"], "tag": tag,
                                                          "reading": reading, "unit": unit}, rb)
    return gate or actions.record_zero_energy(ctx, wf["id"], tag, reading, unit)


@tool
def complete_isolation(ctx: Ctx, workflow_id: str | None = None) -> dict:
    """Mark isolation complete. Refused unless every valve step is done and zero energy
    was proven on the named instrument.

    Args:
        workflow_id: The workflow; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    _need(wf, ("verified",), "zero energy must be proven on the named instrument first")
    gate = safety.guard_write(ctx, "complete_isolation", {"workflow_id": wf["id"]},
                              f"Mark isolation of {wf['slots']['tag']} complete and post the summary.")
    return gate or actions.complete_isolation(ctx, wf["id"])


@tool
def cancel_workflow(ctx: Ctx, reason: str = "operator said stop", workflow_id: str | None = None) -> dict:
    """Stop the workflow now. Nothing pending is written.

    Args:
        reason: Why, in a few words.
        workflow_id: The workflow; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    return actions.cancel_workflow(ctx, wf["id"], reason)


@tool
def undo(ctx: Ctx) -> dict:
    """Reverse the operator's last write within 10 minutes and say what was reversed."""
    return safety.undo_last(ctx)


@tool
def get_state(ctx: Ctx, workflow_id: str | None = None) -> dict:
    """Where the workflow is: state, plan, pending valve steps. Use after a reconnect.

    Args:
        workflow_id: The workflow; the active one if empty.
    """
    wf = _wf(ctx, workflow_id)
    nxt = next((s for s in wf.get("steps", []) if s["status"] == "pending"), None)
    return {"workflow_id": wf["id"], "state": wf["state"], "slots": wf["slots"],
            "plan": wf.get("plan"), "permit_id": wf.get("permit_id"), "next_step": nxt,
            "steps": wf.get("steps", []), "pending_read_back": (ctx.state.get("pending") or {}).get("read_back")}


@tool
def ask_clarify(ctx: Ctx, question: str, options: list[str] | None = None) -> dict:
    """Record that Saathi is asking a clarifying question instead of guessing.

    Args:
        question: What Saathi will ask.
        options: The choices offered, e.g. ["P-101", "P-110"].
    """
    ctx.event("clarify", question=question, options=options or [])
    return {"asked": True}


# ================================================================== rounds and handover
@tool
def log_round_reading(ctx: Ctx, tag: str, value: float, unit: str) -> dict:
    """Log a spoken field-round reading ("FT-102 reads 4.2 cubic metres per hour").

    Args:
        tag: Instrument tag.
        value: Number read.
        unit: Unit as spoken, normalised (m3/h, bar, %, degC).
    """
    gate = safety.guard_write(ctx, "log_round_reading", {"tag": tag, "value": value, "unit": unit},
                              f"Log {tag} = {value} {unit}.")
    return gate or actions.log_round_reading(ctx, tag, value, unit)


@tool
def correct_round_reading(ctx: Ctx, reading_id: str, value: float, unit: str) -> dict:
    """Correct a logged reading by voice; the earlier value is kept.

    Args:
        reading_id: The reading to correct.
        value: Corrected number.
        unit: Unit.
    """
    gate = safety.guard_write(ctx, "correct_round_reading", {"reading_id": reading_id, "value": value, "unit": unit},
                              f"Correct reading {reading_id} to {value} {unit}; the old value is kept.")
    return gate or actions.correct_round_reading(ctx, reading_id, value, unit)


@tool
def prepare_handover(ctx: Ctx, notes: str = "") -> dict:
    """Draft the shift handover from this shift's actions and the outgoing operator's spoken
    notes, in three versions: incoming operator, engineer, plant manager.

    Args:
        notes: Anything the outgoing operator wants to add.
    """
    from .handover import prepare
    return prepare(ctx, notes)


@tool
def post_handover(ctx: Ctx, handover_id: str) -> dict:
    """Post a handover the outgoing operator listened to and confirmed, to the shift's Google Chat space.

    Args:
        handover_id: The handover to post.
    """
    from .handover import post
    gate = safety.guard_write(ctx, "post_handover", {"handover_id": handover_id},
                              f"Post handover {handover_id} to the shift space.")
    return gate or post(ctx, handover_id)


# ================================================================== UI tools (workspace screens)
@tool
def ui_action(ctx: Ctx, action: str, target: str = "", value: str = "") -> dict:
    """Drive the workspace screen the user is on: anything a click could do, nothing more.

    Args:
        action: One of open_view, open_sheet, zoom_to, highlight_tag, set_dial, generate_sheet,
            start_run, show_answer_key, play_twins, read_task, answer_audit.
        target: The view, sheet id, tag, dial name or run spec.
        value: The value for set_dial, or the audit answer.
    """
    allowed = {"open_view", "open_sheet", "zoom_to", "highlight_tag", "set_dial", "generate_sheet", "start_run",
               "show_answer_key", "play_twins", "read_task", "answer_audit"}
    if action not in allowed:
        return {"error": "unknown_ui_action", "allowed": sorted(allowed)}
    if action in ("start_run", "generate_sheet"):   # costs money or replaces the screen: read back first
        what = f"Start a benchmark run: {target}." if action == "start_run" else f"Generate a sheet with these settings: {target or 'current dials'}."
        gate = safety.guard_write(ctx, f"ui_{action}", {"target": target, "value": value}, what)
        if gate:
            return gate
    ctx.event("ui", action=action, target=target, value=value)
    return {"sent": action, "target": target, "value": value}


@tool
def query_results(ctx: Ctx, question: str = "", family: str = "", level: int | None = None,
                  model: str = "") -> dict:
    """Benchmark results for the trust board: accuracy with 95% intervals by model,
    question family and level, and where each model breaks.

    Args:
        question: The user's question, for the log.
        family: Optional question family filter.
        level: Optional level 1-5.
        model: Optional model run key or part of it, e.g. flash.
    """
    from .results import query
    return query(family=family or None, level=level, model=model or None)


WORKFLOW_TOOLS = [start_isolation, correct_request, confirm_tag, trace_isolation, check_isolation_rules,
                  prepare_read_back, confirm_action, create_permit_draft, create_work_order, record_valve_step,
                  record_zero_energy, complete_isolation, cancel_workflow, undo, get_state, ask_clarify]
DRAWING_TOOLS = [find_tag, trace_path, neighbors, loop_members, describe_sheet, export_components,
                 isolation_preview, trust_check]
ROUND_TOOLS = [log_round_reading, correct_round_reading, prepare_handover, post_handover]
UI_TOOLS = [ui_action, query_results]
ALL_TOOLS = WORKFLOW_TOOLS + DRAWING_TOOLS + ROUND_TOOLS + UI_TOOLS
