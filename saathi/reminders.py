"""Approver timeout. A permit waiting longer than APPROVAL_REMINDER_S (15 minutes) is
re-sent to the backup issuer and the requester is told. Cloud Scheduler calls the
gateway's /tasks/approval-sweep every 5 minutes; locally `python -m saathi sweep`."""
from __future__ import annotations

from . import config
from .audit_log import log
from .context import Ctx
from .store import get_store, now


def backup_issuers() -> list[dict]:
    return [u for u in get_store().list("users") if u.get("role") == "issuer" and u.get("backup")]


def sweep(at: float | None = None) -> dict:
    from .chat import _send, permit_card
    st, t = get_store(), at or now()
    sent = []
    for pm in st.list("permits", status="pending_approval"):
        if pm.get("reminded_at") or t - pm["created"] < config.APPROVAL_REMINDER_S:
            continue
        backups = backup_issuers()
        names = ", ".join(u["id"] for u in backups) or "no backup issuer on the roster"
        mins = round((t - pm["created"]) / 60)
        for u in backups or [{}]:
            _send(u.get("chat_space") or config.CHAT_SPACE,
                  {"text": f"Reminder: permit {pm['id']} for {pm['equipment']} has waited {mins} min. "
                           f"Backup issuer: {names}.", **permit_card(pm)})
        st.update("permits", pm["id"], {"reminded_at": t, "escalated_to": [u["id"] for u in backups]})
        # tell the requester's open session (the field view shows it on the timeline)
        from . import events, workflow
        session = (workflow.get(pm["workflow_id"]) or {}).get("session_id")
        events.publish(session, {"type": "timeline", "workflow_id": pm.get("workflow_id"),
                                               "step": "approval_reminder", "status": "waiting",
                                               "detail": f"no decision after {mins} min; sent to {names}"})
        log("approval_reminder", Ctx(operator="scheduler", role="system", workflow_id=pm.get("workflow_id")),
            permit_id=pm["id"], waited_s=round(t - pm["created"]), backup=[u["id"] for u in backups])
        sent.append(pm["id"])
    return {"reminded": sent}
