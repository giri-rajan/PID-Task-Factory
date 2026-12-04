"""Audit trail: every tool call, transcript turn and approval, with the operator's identity.
Written to the store's `log` collection and, on Google, to Cloud Logging."""
from __future__ import annotations

from . import config
from .store import get_store, new_id, now

_cloud = None


def _cloud_logger():
    global _cloud
    if _cloud is None and config.STORE == "google":
        from google.cloud import logging as gcl
        _cloud = gcl.Client(project=config.PROJECT or None).logger("saathi-audit")
    return _cloud


def log(kind: str, ctx=None, **data) -> dict:
    rec = {"id": new_id("LOG"), "t": now(), "kind": kind, **data}
    if ctx is not None:
        rec.update(operator=ctx.operator, role=ctx.role, session_id=ctx.session_id,
                   workflow_id=ctx.workflow_id, sheet_id=ctx.sheet_id)
    get_store().put("log", rec["id"], rec)
    cl = _cloud_logger()
    if cl is not None:
        cl.log_struct(rec, severity="NOTICE" if kind.startswith(("write", "approval")) else "INFO")
    return rec


def history(**where) -> list[dict]:
    return sorted(get_store().list("log", **where), key=lambda r: r["t"])
