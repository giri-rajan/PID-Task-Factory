"""The five business actions. Each one writes a record, logs it, and records its inverse
for undo. These functions do the write itself; the read-back and confirm gate sits in
front of them (agent_tools.py via safety.guard_write), so call them through the tools.

  LOTO permit draft     permits/{id} + PDF; goes to the permit issuer for approval
  work order            work_orders/{id} in the mock CMMS (REST facade in the gateway)
  isolation walk-through workflows/{id}.steps: each valve closed and locked, with transcript
  field round log       rounds/{id}: spoken reading as value + unit, range-checked
  shift handover        handovers/{id}: three audience versions, posted to Google Chat
"""
from __future__ import annotations

import os

from . import config, workflow
from .audit_log import log
from .context import Ctx
from .safety import record_undo
from .store import get_store, new_id, now


class ActionError(Exception):
    def __init__(self, error: str, **data):
        super().__init__(error)
        self.data = {"error": error, **data}


# ------------------------------------------------------------------ read-backs
def readback_permit(wf: dict) -> str:
    plan = wf["plan"]
    steps = ", then ".join(f"close {c['tag']}" for c in plan["close"])
    extra = []
    if plan.get("open_to_drain"):
        extra.append("open " + " and ".join(plan["open_to_drain"]) + " to drain")
    if plan.get("open_to_vent"):
        extra.append("open " + " and ".join(plan["open_to_vent"]) + " to vent")
    v = plan.get("verify_zero")
    verify = f"prove zero on {v['tag']}" if v else "prove zero energy with a portable gauge"
    return (f"Draft LOTO permit for {plan['tag']} ({wf['slots'].get('work_type', 'maintenance')}) on "
            f"{wf['plan']['citation']['title']}: {steps}" + (", " + ", ".join(extra) if extra else "")
            + f", {verify}. Then send it to the permit issuer for approval, with a linked work order.")


def readback_step(tag: str, state: str) -> str:
    return f"Record {tag} as {state.replace('_', ' and ')}."


# ------------------------------------------------------------------ permit
def create_permit_draft(ctx: Ctx, workflow_id: str) -> dict:
    wf = workflow.get(workflow_id)
    if wf["state"] != "read_back":
        raise ActionError("workflow_not_ready", state=wf["state"],
                          hint="locate, trace the boundary, check rules and read back first")
    plan = wf["plan"]
    pid = new_id("PTW")
    permit = {
        "id": pid, "workflow_id": workflow_id, "type": "LOTO", "status": "pending_approval",
        "equipment": plan["tag"], "sheet_id": plan["citation"]["sheet_id"],
        "sheet_title": plan["citation"]["title"], "work_type": wf["slots"].get("work_type", "maintenance"),
        "isolation": plan["close"], "open_to_drain": plan.get("open_to_drain", []),
        "open_to_vent": plan.get("open_to_vent", []), "verify_zero": plan.get("verify_zero"),
        "affected_instruments": plan.get("affected_instruments", []), "notes": plan.get("notes", []),
        "rules": wf.get("rules"), "requester": ctx.operator, "created": now(),
        "read_back": wf.get("readback", {}).get("text"),
    }
    permit["pdf"] = _permit_pdf(permit)
    get_store().put("permits", pid, permit)
    workflow.advance(ctx, workflow_id, "draft_created", "create_permit_draft", permit_id=pid)
    record_undo(ctx, "create_permit_draft", "delete_permit_draft", {"permit_id": pid},
                f"draft permit {pid} for {plan['tag']} deleted")
    log("write_permit_draft", ctx, permit_id=pid, equipment=plan["tag"])
    ctx.event("permit", permit=permit)
    try:
        from .chat import notify_issuer
        notify_issuer(permit)
    except Exception as e:  # approval still works in the app
        log("chat_notify_failed", ctx, error=str(e)[:200])
    return {"permit_id": pid, "status": "pending_approval", "equipment": plan["tag"]}


def delete_permit_draft(ctx: Ctx, permit_id: str) -> dict:
    pm = get_store().get("permits", permit_id)
    if pm is None:
        return {"deleted": False, "reason": "not_found"}
    if pm["status"] not in ("draft", "pending_approval"):
        raise ActionError("permit_already_decided", status=pm["status"], hint="only the issuer can withdraw it")
    get_store().update("permits", permit_id, {"status": "withdrawn", "withdrawn_at": now(), "withdrawn_by": ctx.operator})
    wf = workflow.get(pm["workflow_id"])
    if wf["state"] == "draft_created":
        workflow.advance(ctx, wf["id"], "cancelled", "delete_permit_draft")
    for wo in get_store().list("work_orders", permit_id=permit_id):
        if wo["status"] == "open":
            get_store().update("work_orders", wo["id"], {"status": "cancelled", "cancelled_at": now()})
    return {"deleted": True, "permit_id": permit_id}


def decide_permit(permit_id: str, decision: str, issuer: str, role: str, comment: str = "", channel: str = "app") -> dict:
    """The issuer's decision. NOT exposed to the agent: called only by the app's signed-in
    issuer endpoint and the Google Chat card handler."""
    if role != "issuer":
        raise ActionError("not_an_issuer", role=role)
    pm = get_store().get("permits", permit_id)
    if pm is None:
        raise ActionError("permit_not_found", permit_id=permit_id)
    if pm["status"] != "pending_approval":
        raise ActionError("permit_not_pending", status=pm["status"])
    if issuer == pm.get("requester"):
        raise ActionError("issuer_cannot_approve_own_request")
    status = {"approve": "approved", "reject": "rejected"}[decision]
    get_store().update("permits", permit_id, {"status": status, "decided_by": issuer, "decided_at": now(),
                                              "comment": comment, "channel": channel})
    from . import events
    # the decision appears on the requester's live timeline whichever channel it came from
    op_session = (workflow.get(pm["workflow_id"]) or {}).get("session_id")
    ictx = Ctx(operator=issuer, role="issuer", session_id=f"{channel}-approval", workflow_id=pm["workflow_id"],
               emit=events.emitter(op_session) if op_session else None)
    wf = workflow.advance(ictx, pm["workflow_id"], status, f"issuer_{decision}")
    if status == "approved":
        steps = [{"n": c["step"], "tag": c["tag"], "action": "close_lock", "status": "pending"} for c in pm["isolation"]]
        steps += [{"n": len(steps) + i + 1, "tag": t, "action": "open_drain", "status": "pending"}
                  for i, t in enumerate(pm.get("open_to_drain", []) + pm.get("open_to_vent", []))]
        get_store().update("workflows", wf["id"], {"steps": steps})
        # undo of the draft now needs the issuer
        for u in get_store().list("undo", action="create_permit_draft"):
            if u["args"].get("permit_id") == permit_id:
                get_store().update("undo", u["id"], {"requires_issuer": True})
    log(f"approval_{status}", ictx, permit_id=permit_id, channel=channel, comment=comment)
    out = {"permit_id": permit_id, "status": status, "by": issuer, "channel": channel}
    if op_session:
        events.publish(op_session, {"type": "permit_decided", **out})
    return out


def _permit_pdf(pm: dict) -> str:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    folder = os.path.join(config.LOCAL_DIR, "permits")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{pm['id']}.pdf")
    c = canvas.Canvas(path, pagesize=A4)
    y = 800
    def line(txt, size=10, dy=16):
        nonlocal y
        c.setFont("Helvetica", size)
        c.drawString(50, y, txt[:110])
        y -= dy
    line(f"LOTO permit (DRAFT, advisory)  {pm['id']}", 14, 24)
    line(f"Equipment: {pm['equipment']}   Work: {pm['work_type']}   Sheet: {pm['sheet_title']} ({pm['sheet_id']})")
    line(f"Requested by: {pm['requester']}   Status: {pm['status']}", dy=24)
    line("Isolation sequence", 12, 18)
    for s in pm["isolation"]:
        line(f"  {s['step']}. Close and lock {s['tag']}  ({s['side']})   [ ] done  time ____  by ____")
    for t in pm["open_to_drain"]:
        line(f"  Open {t} to drain   [ ] done")
    for t in pm["open_to_vent"]:
        line(f"  Open {t} to vent   [ ] done")
    v = pm.get("verify_zero")
    line(f"Zero-energy check: {v['tag'] + ' reads ' + v['expect'] if v else 'portable gauge'}   reading ____", dy=24)
    for n in pm["notes"]:
        line(f"Note: {n}", 9, 14)
    line("Advisory only. Final isolation is the permit issuer's decision.", 9, 14)
    line("Issuer: ______________________   Signature: ____________   Time: ________", dy=24)
    c.save()
    if config.STORE == "google" and config.BUCKET:
        from google.cloud import storage
        blob = storage.Client(project=config.PROJECT or None).bucket(config.BUCKET).blob(f"permits/{pm['id']}.pdf")
        blob.upload_from_filename(path, content_type="application/pdf")
        return f"gs://{config.BUCKET}/permits/{pm['id']}.pdf"
    return path


# ------------------------------------------------------------------ work order (mock CMMS)
def create_work_order(ctx: Ctx, permit_id: str, description: str, priority: str = "normal") -> dict:
    pm = get_store().get("permits", permit_id)
    if pm is None:
        raise ActionError("permit_not_found", permit_id=permit_id)
    wid = new_id("WO")
    wo = {"id": wid, "permit_id": permit_id, "workflow_id": pm["workflow_id"], "equipment": pm["equipment"],
          "description": description, "priority": priority, "status": "open", "requester": ctx.operator,
          "created": now(), "priority_confirmed_by": None}
    get_store().put("work_orders", wid, wo)
    get_store().update("permits", permit_id, {"work_order_id": wid})
    record_undo(ctx, "create_work_order", "cancel_work_order", {"work_order_id": wid},
                f"work order {wid} cancelled")
    log("write_work_order", ctx, work_order_id=wid, permit_id=permit_id)
    ctx.event("work_order", work_order=wo)
    return {"work_order_id": wid, "status": "open", "priority": priority}


def cancel_work_order(ctx: Ctx, work_order_id: str) -> dict:
    get_store().update("work_orders", work_order_id, {"status": "cancelled", "cancelled_at": now(), "cancelled_by": ctx.operator})
    return {"cancelled": True, "work_order_id": work_order_id}


# ------------------------------------------------------------------ walk-through
def record_valve_step(ctx: Ctx, workflow_id: str, tag: str, state: str = "closed_locked") -> dict:
    wf = workflow.get(workflow_id)
    if wf["state"] not in ("approved", "valves_isolated"):
        raise ActionError("not_approved", state=wf["state"], hint="the permit issuer must approve first")
    steps = wf["steps"]
    pending = [s for s in steps if s["status"] == "pending"]
    step = next((s for s in steps if s["tag"] == tag), None)
    if step is None:
        raise ActionError("valve_not_in_plan", tag=tag, plan=[s["tag"] for s in steps])
    if step["status"] == "done":
        return {"already_done": True, "tag": tag}
    if pending and pending[0]["tag"] != tag:
        raise ActionError("out_of_sequence", expected=pending[0]["tag"], said=tag)
    want = "closed_locked" if step["action"] == "close_lock" else "open"
    if state != want:
        raise ActionError("wrong_state_for_step", tag=tag, expected=want, said=state)
    step.update(status="done", state=state, at=now(), by=ctx.operator,
                transcript=ctx.state.get("last_user_transcript"))
    get_store().update("workflows", workflow_id, {"steps": steps, "updated": now()})
    record_undo(ctx, "record_valve_step", "reopen_valve_step", {"workflow_id": workflow_id, "tag": tag},
                f"step for {tag} re-opened")
    log("write_valve_step", ctx, workflow_id=workflow_id, tag=tag, state=state)
    ctx.event("valve", workflow_id=workflow_id, tag=tag, state=state)
    remaining = [s["tag"] for s in steps if s["status"] == "pending"]
    if not remaining:
        workflow.advance(ctx, workflow_id, "valves_isolated", "record_valve_step")
    return {"tag": tag, "state": state, "next": remaining[0] if remaining else None, "remaining": remaining}


def reopen_valve_step(ctx: Ctx, workflow_id: str, tag: str) -> dict:
    wf = workflow.get(workflow_id)
    for s in wf["steps"]:
        if s["tag"] == tag:
            s.setdefault("reopened", []).append({"at": now(), "by": ctx.operator, "was": s.get("state")})
            s["status"] = "pending"
            s.pop("state", None)
    get_store().update("workflows", workflow_id, {"steps": wf["steps"], "updated": now()})
    if wf["state"] == "valves_isolated":
        workflow.advance(ctx, workflow_id, "approved", "reopen_valve_step")
    ctx.event("valve", workflow_id=workflow_id, tag=tag, state="pending")
    return {"reopened": tag}


def record_zero_energy(ctx: Ctx, workflow_id: str, tag: str, reading: float, unit: str) -> dict:
    wf = workflow.get(workflow_id)
    if wf["state"] != "valves_isolated":
        raise ActionError("valves_not_all_isolated", state=wf["state"])
    v = wf["plan"].get("verify_zero")
    if v and tag != v["tag"]:
        raise ActionError("wrong_instrument", expected=v["tag"], said=tag)
    if abs(float(reading)) > 0.05:
        log("zero_energy_failed", ctx, workflow_id=workflow_id, tag=tag, reading=reading, unit=unit)
        return {"zero": False, "tag": tag, "reading": reading, "unit": unit,
                "say": "not zero: stop, do not start work, call the engineer"}
    workflow.advance(ctx, workflow_id, "verified", "record_zero_energy",
                     verify={"tag": tag, "reading": reading, "unit": unit, "at": now(), "by": ctx.operator})
    log("write_zero_energy", ctx, workflow_id=workflow_id, tag=tag, reading=reading)
    return {"zero": True, "tag": tag, "reading": reading, "unit": unit}


def complete_isolation(ctx: Ctx, workflow_id: str) -> dict:
    wf = workflow.get(workflow_id)
    if wf["state"] != "verified" or not wf.get("verify"):
        raise ActionError("zero_energy_not_proven", state=wf["state"])
    if any(s["status"] != "done" for s in wf["steps"]):
        raise ActionError("steps_pending", pending=[s["tag"] for s in wf["steps"] if s["status"] != "done"])
    workflow.advance(ctx, workflow_id, "complete", "complete_isolation")
    get_store().update("permits", wf["permit_id"], {"status": "isolated", "isolated_at": now()})
    summary = (f"{wf['plan']['tag']} isolated: " + ", ".join(s["tag"] for s in wf["steps"])
               + f"; zero proven on {wf['verify']['tag']}.")
    log("write_isolation_complete", ctx, workflow_id=workflow_id, summary=summary)
    try:
        from .chat import post_message
        post_message(summary)
    except Exception:
        pass
    return {"complete": True, "summary": summary}


def cancel_workflow(ctx: Ctx, workflow_id: str, reason: str = "operator said stop") -> dict:
    wf = workflow.get(workflow_id)
    if wf["state"] in ("approved", "valves_isolated", "verified", "complete"):
        raise ActionError("isolation_in_progress", hint="valves are being worked: the issuer manages withdrawal")
    workflow.advance(ctx, workflow_id, "cancelled", "cancel_workflow", cancel_reason=reason)
    ctx.state.pop("pending", None)
    if wf.get("permit_id"):
        get_store().update("permits", wf["permit_id"], {"status": "withdrawn", "withdrawn_at": now()})
    return {"cancelled": True, "workflow_id": workflow_id}


# ------------------------------------------------------------------ field round log
DEFAULT_RANGES = {"FT": (0, 100, "m3/h"), "PT": (0, 25, "bar"), "PI": (0, 25, "bar"), "LT": (0, 100, "%"),
                  "TT": (0, 250, "degC")}


def log_round_reading(ctx: Ctx, tag: str, value: float, unit: str) -> dict:
    prefix = tag.split("-")[0]
    rng = (get_store().get("instrument_ranges", tag) or {})
    lo, hi, runit = rng.get("lo"), rng.get("hi"), rng.get("unit")
    if lo is None and prefix in DEFAULT_RANGES:
        lo, hi, runit = DEFAULT_RANGES[prefix]
    rid = new_id("RND")
    out_of_range = lo is not None and not (lo <= float(value) <= hi)
    rec = {"id": rid, "tag": tag, "value": float(value), "unit": unit, "expected_unit": runit,
           "range": [lo, hi], "out_of_range": out_of_range, "by": ctx.operator, "t": now(),
           "transcript": ctx.state.get("last_user_transcript"), "history": []}
    get_store().put("rounds", rid, rec)
    record_undo(ctx, "log_round_reading", "void_round_reading", {"reading_id": rid}, f"reading {tag} voided")
    log("write_round_reading", ctx, reading_id=rid, tag=tag, value=value, unit=unit, out_of_range=out_of_range)
    if out_of_range:
        try:
            from .chat import post_message
            post_message(f"Out-of-range reading: {tag} = {value} {unit} (range {lo} to {hi} {runit}) by {ctx.operator}")
        except Exception:
            pass
    return {"reading_id": rid, "tag": tag, "value": value, "unit": unit, "out_of_range": out_of_range,
            "unit_mismatch": bool(runit and unit and unit != runit), "sent_to_engineer": out_of_range}


def correct_round_reading(ctx: Ctx, reading_id: str, value: float, unit: str) -> dict:
    rec = get_store().get("rounds", reading_id)
    if rec is None:
        raise ActionError("reading_not_found", reading_id=reading_id)
    rec["history"].append({"value": rec["value"], "unit": rec["unit"], "corrected_at": now(), "by": ctx.operator})
    rec.update(value=float(value), unit=unit)
    get_store().put("rounds", reading_id, rec)
    log("write_round_correction", ctx, reading_id=reading_id, value=value, unit=unit)
    return {"reading_id": reading_id, "value": value, "unit": unit, "kept_previous": rec["history"][-1]}


def void_round_reading(ctx: Ctx, reading_id: str) -> dict:
    get_store().update("rounds", reading_id, {"void": True, "voided_at": now()})
    return {"voided": reading_id}
