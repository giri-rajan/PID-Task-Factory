"""Isolation workflow as a state machine in the store (Firestore in production).

requested -> located -> boundary_traced -> rules_checked -> read_back -> draft_created
          -> approved -> valves_isolated -> verified -> complete
plus the side exits: blocked (a rule stopped it), escalated (outside the trust envelope
or an open boundary), rejected (issuer said no), cancelled (operator said stop).

Each transition is one logged tool call. State lives in the store, so a dropped Live
connection, a new session or the next shift resumes at the same step."""
from __future__ import annotations

import time

from .audit_log import log
from .context import Ctx
from .store import get_store, new_id, now

STATES = ["requested", "located", "boundary_traced", "rules_checked", "read_back", "draft_created",
          "approved", "valves_isolated", "verified", "complete"]
EXITS = {"blocked", "escalated", "rejected", "cancelled"}
NEXT = {s: {STATES[i + 1]} for i, s in enumerate(STATES[:-1])}
for s in STATES[:6]:
    NEXT[s] = NEXT[s] | {"blocked", "escalated", "cancelled"}
NEXT["draft_created"] |= {"rejected"}
NEXT["blocked"] = {"rules_checked", "cancelled"}          # rule cleared, re-check
NEXT["escalated"] = {"boundary_traced", "cancelled"}      # engineer resolved it
NEXT["valves_isolated"] |= {"approved"}                    # a step re-opened (undo)
NEXT["approved"] |= {"draft_created"}                      # issuer withdrew approval


class WorkflowError(Exception):
    pass


def start(ctx: Ctx, kind: str = "isolation", **slots) -> dict:
    wf = {"id": new_id("WF"), "type": kind, "state": "requested", "slots": slots,
          "operator": ctx.operator, "session_id": ctx.session_id, "language": ctx.language,
          "created": now(), "updated": now(), "history": [], "steps": []}
    get_store().put("workflows", wf["id"], wf)
    ctx.workflow_id = wf["id"]
    log("workflow_started", ctx, slots=slots)
    ctx.event("timeline", workflow_id=wf["id"], step="requested", status="done", detail=slots)
    return wf


def get(wid: str) -> dict:
    wf = get_store().get("workflows", wid)
    if wf is None:
        raise WorkflowError(f"no workflow {wid}")
    return wf


def active_for(ctx: Ctx) -> dict | None:
    """The operator's open workflow, to resume after a reconnect or on the next shift."""
    open_ = [w for w in get_store().list("workflows", operator=ctx.operator)
             if w["state"] not in ("complete", "cancelled", "rejected")]
    return max(open_, key=lambda w: w["updated"]) if open_ else None


def advance(ctx: Ctx, wid: str, to: str, tool: str, ms: float | None = None, **fields) -> dict:
    wf = get(wid)
    frm = wf["state"]
    if to != frm and to not in NEXT.get(frm, set()):
        raise WorkflowError(f"cannot go from {frm} to {to}")
    wf.update(fields)
    wf["state"] = to
    wf["updated"] = now()
    wf["history"].append({"t": now(), "from": frm, "to": to, "tool": tool, "by": ctx.operator, "ms": ms})
    get_store().put("workflows", wid, wf)
    log("transition", ctx, workflow_id=wid, frm=frm, to=to, tool=tool, ms=ms)
    status = {"blocked": "blocked", "escalated": "refused", "draft_created": "waiting",
              "rejected": "refused", "cancelled": "cancelled"}.get(to, "done")
    ctx.event("timeline", workflow_id=wid, step=to, tool=tool, ms=ms, status=status)
    return wf


def set_slot(ctx: Ctx, wid: str, name: str, value) -> dict:
    """Correction mid-request ('no, P-102'): change one slot; keep the rest. If the tag
    changes after it was located, everything computed from it is cleared and the workflow
    goes back to 'requested' so it is traced again."""
    wf = get(wid)
    old = wf["slots"].get(name)
    if old == value:
        return wf
    if wf["state"] in ("draft_created", "approved", "valves_isolated", "verified", "complete"):
        raise WorkflowError("permit already drafted: cancel or undo it before changing the request")
    wf["slots"][name] = value
    if name in ("tag", "sheet_id") and wf["state"] != "requested":
        frm = wf["state"]
        for k in ("plan", "rules", "readback"):
            wf.pop(k, None)
        wf["state"] = "requested"
        wf["history"].append({"t": now(), "from": frm, "to": "requested", "tool": "set_slot", "by": ctx.operator})
    wf["updated"] = now()
    get_store().put("workflows", wid, wf)
    log("slot_corrected", ctx, workflow_id=wid, slot=name, old=old, new=value)
    ctx.event("timeline", workflow_id=wid, step="corrected", status="done", detail={name: [old, value]})
    return wf


class Timer:
    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *a):
        self.ms = round((time.perf_counter() - self.t0) * 1000, 1)
