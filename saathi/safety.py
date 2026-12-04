"""Rules Saathi enforces in code, not in the prompt.

1. No write without a spoken read-back and an explicit "confirm". The confirm check reads
   the operator's own transcript (recorded by the gateway), never text the model supplies,
   so the model cannot consent on the operator's behalf. Silence is never consent.
2. No permit becomes active without the issuer's approval: there is no approve tool. The
   issuer decides through the app or Google Chat (permits.decide), signed in as an issuer.
3. No isolation complete without the zero-energy reading from the named instrument
   (actions.complete_isolation checks it).
4. Outside the trust envelope Saathi does not answer a safety question (trust_check; the
   coordinator's guard below refuses isolation tools when the gate says no).
5. Every tool call, transcript turn and approval is logged with the operator's identity.

These run as ADK before/after tool callbacks (agents.py) and are unit-tested directly."""
from __future__ import annotations

import hashlib
import json
import re

from . import config
from .audit_log import log
from .context import Ctx
from .store import get_store, new_id, now

# Words that count as an explicit confirmation or a cancel, in every supported language.
CONFIRM_WORDS = {
    "confirm", "confirmed", "i confirm", "yes confirm", "confirm it",
    "கன்ஃபர்ம்", "கன்பர்ம்", "உறுதி", "உறுதிப்படுத்து", "confirm pannu", "confirm pannunga",
    "कन्फर्म", "पुष्टि", "पुष्टि करें", "haan confirm", "confirm karo", "confirm kijiye",
}
CANCEL_WORDS = {
    "cancel", "stop", "no", "don't", "do not", "wait", "abort", "illa", "venaam", "vendam", "nahi",
    "nahin", "ruko", "mat karo", "இல்லை", "வேண்டாம்", "நிறுத்து", "நில்லு", "नहीं", "रुको", "मत करो",
    "रद्द",
}
CONFIRM_TTL_S = 120        # a confirmation is valid for this long
NEGATION = re.compile(r"\b(not|don't|do not|never|nahi|nahin|illa)\b", re.I)

WRITE_TOOLS = {"create_permit_draft", "create_work_order", "record_valve_step", "record_zero_energy",
               "complete_isolation", "log_round_reading", "correct_round_reading", "post_handover",
               "cancel_workflow"}
# Writes that need no read-back: they only stop or reverse something.
NO_READBACK = {"cancel_workflow"}


def _norm(text: str) -> str:
    """Lowercase, punctuation to spaces; keeps Tamil and Devanagari vowel signs (category M)."""
    import unicodedata
    t = unicodedata.normalize("NFC", (text or "").lower())
    return re.sub(r"\s+", " ", "".join(" " if unicodedata.category(c)[0] in "PS" and c != "'" else c
                                        for c in t)).strip()


def heard_confirm(transcript: str) -> bool:
    t = _norm(transcript)
    if not t:
        return False
    if any(re.search(rf"(^|\s){re.escape(w)}($|\s)", t) for w in CANCEL_WORDS) or NEGATION.search(t):
        return False
    return any(w in t for w in CONFIRM_WORDS)


def heard_cancel(transcript: str) -> bool:
    t = _norm(transcript)
    return any(re.search(rf"(^|\s){re.escape(w)}($|\s)", t) for w in CANCEL_WORDS)


def action_key(action: str, args: dict) -> str:
    clean = {k: v for k, v in sorted(args.items()) if k not in ("tool_context",)}
    return hashlib.sha256(f"{action}|{json.dumps(clean, sort_keys=True, default=str)}".encode()).hexdigest()[:16]


def guard_write(ctx: Ctx, action: str, args: dict, readback: str) -> dict | None:
    """None if this exact write was read back and confirmed; otherwise stores it as pending
    and returns the read-back the model must speak before trying again."""
    if action in NO_READBACK:
        return None
    key = action_key(action, args)
    pend = ctx.state.get("pending")
    if pend and pend["key"] == key and pend.get("confirmed_at") and now() - pend["confirmed_at"] <= CONFIRM_TTL_S:
        ctx.state.pop("pending", None)
        log("write_confirmed", ctx, action=action, args=args, transcript=pend.get("confirm_transcript"))
        return None
    ctx.state["pending"] = {"key": key, "action": action, "args": args, "read_back": readback, "created": now()}
    log("read_back_requested", ctx, action=action, args=args, read_back=readback)
    ctx.event("readback", action=action, text=readback)
    return {"blocked": "read_back_required", "read_back": readback,
            "instruction": ("Read this back to the operator in their language, keep tags in English and "
                            "spell them, then ask them to say 'confirm' or 'cancel'. When they confirm, call "
                            "confirm_action, then call this tool again with the same arguments.")}


def confirm_pending(ctx: Ctx) -> dict:
    """Mark the pending write confirmed, if and only if the operator's last spoken turn
    was an explicit confirmation."""
    pend = ctx.state.get("pending")
    said = ctx.state.get("last_user_transcript", "")
    if not pend:
        return {"confirmed": False, "reason": "nothing_pending"}
    if heard_cancel(said):
        ctx.state.pop("pending", None)
        log("write_cancelled", ctx, action=pend["action"], transcript=said)
        return {"confirmed": False, "reason": "operator_cancelled", "action": pend["action"]}
    if not heard_confirm(said):
        return {"confirmed": False, "reason": "no_explicit_confirm_heard", "heard": said,
                "say": "ask the operator to say 'confirm' or 'cancel'"}
    pend["confirmed_at"] = now()
    pend["confirm_transcript"] = said
    ctx.state["pending"] = pend
    return {"confirmed": True, "action": pend["action"], "args": pend["args"]}


# ------------------------------------------------------------------ undo
def record_undo(ctx: Ctx, action: str, inverse: str, args: dict, summary: str, requires_issuer: bool = False) -> str:
    uid = new_id("UNDO")
    get_store().put("undo", uid, {"id": uid, "action": action, "inverse": inverse, "args": args,
                                  "summary": summary, "t": now(), "operator": ctx.operator,
                                  "session_id": ctx.session_id, "workflow_id": ctx.workflow_id,
                                  "undone": False, "requires_issuer": requires_issuer})
    return uid


def last_undoable(ctx: Ctx) -> dict | None:
    items = [u for u in get_store().list("undo", operator=ctx.operator) if not u["undone"]]
    return max(items, key=lambda u: u["t"]) if items else None


def undo_last(ctx: Ctx) -> dict:
    """Reverse the operator's last write if it is inside the undo window. Writes after an
    approval go through the issuer. Nothing is deleted from the log."""
    from . import actions
    u = last_undoable(ctx)
    if u is None:
        return {"undone": False, "reason": "nothing_to_undo"}
    age = now() - u["t"]
    if age > config.UNDO_WINDOW_S:
        return {"undone": False, "reason": "undo_window_passed", "action": u["action"], "age_s": round(age)}
    if u["requires_issuer"]:
        return {"undone": False, "reason": "needs_permit_issuer", "action": u["action"]}
    result = getattr(actions, u["inverse"])(ctx, **u["args"])
    get_store().update("undo", u["id"], {"undone": True, "undone_at": now()})
    log("write_undone", ctx, action=u["action"], inverse=u["inverse"], args=u["args"])
    ctx.event("timeline", workflow_id=u.get("workflow_id"), step="undo", status="done", detail=u["summary"])
    return {"undone": True, "action": u["action"], "reversed": u["summary"], "result": result}
