"""Google Chat: approval cards for the permit issuer and posts to the shift space.

Saathi is a Chat app. Card clicks arrive at the gateway's /chat/events endpoint
(handle_event); proactive messages use the Chat API with the app's service account
(scope chat.bot). Without a configured space (local demo) messages go to the store's
`chat_outbox` collection so the app can show them."""
from __future__ import annotations

from . import config
from .store import get_store, new_id, now


def _send(space: str, message: dict) -> dict:
    if config.STORE != "google" or not space:
        mid = new_id("MSG")
        get_store().put("chat_outbox", mid, {"id": mid, "space": space or "local", "message": message, "t": now()})
        return {"queued_locally": mid}
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/chat.bot"])
    r = AuthorizedSession(creds).post(f"https://chat.googleapis.com/v1/{space}/messages", json=message, timeout=20)
    r.raise_for_status()
    return r.json()


def permit_card(pm: dict) -> dict:
    steps = "<br>".join(f"{s['step']}. Close and lock <b>{s['tag']}</b> ({s['side']})" for s in pm["isolation"])
    extra = "<br>".join([f"Open <b>{t}</b> to drain" for t in pm.get("open_to_drain", [])]
                        + [f"Open <b>{t}</b> to vent" for t in pm.get("open_to_vent", [])])
    v = pm.get("verify_zero")
    rules = pm.get("rules") or {}
    checks = "No active permit · equipment stopped · boundary closed · no passing valves" if rules.get("ok") else "see app"
    btn = lambda text, fn: {"text": text, "onClick": {"action": {"function": fn, "parameters": [
        {"key": "permit_id", "value": pm["id"]}]}}}
    return {"cardsV2": [{"cardId": pm["id"], "card": {
        "header": {"title": f"LOTO permit {pm['id']}: {pm['equipment']}",
                   "subtitle": f"{pm['work_type']} · {pm['sheet_title']} · requested by {pm['requester']}"},
        "sections": [
            {"header": "Isolation", "widgets": [{"textParagraph": {"text": steps + ("<br>" + extra if extra else "")}}]},
            {"widgets": [{"decoratedText": {"topLabel": "Zero-energy check",
                                            "text": f"{v['tag']} reads {v['expect']}" if v else "portable gauge"}},
                         {"decoratedText": {"topLabel": "Rule checks", "text": checks}},
                         {"decoratedText": {"topLabel": "Operator read-back", "text": pm.get("read_back") or ""}}]},
            {"widgets": [{"buttonList": {"buttons": [btn("Approve", "approve_permit"), btn("Reject", "reject_permit")]}}]},
        ]}}]}


def notify_issuer(pm: dict) -> dict:
    return _send(config.CHAT_SPACE, {"text": f"Permit {pm['id']} for {pm['equipment']} waits for approval.",
                                     **permit_card(pm)})


def post_message(text: str, space: str | None = None) -> dict:
    return _send(space or config.CHAT_SPACE, {"text": text})


def handle_event(event: dict) -> dict:
    """Chat app interaction (card click). The clicking user must hold the issuer role in
    the store's `users` collection; Chat already authenticated them."""
    from .actions import ActionError, decide_permit
    common = event.get("commonEventObject") or {}
    fn = common.get("invokedFunction") or (event.get("action") or {}).get("actionMethodName")
    params = common.get("parameters") or {p["key"]: p["value"] for p in (event.get("action") or {}).get("parameters", [])}
    user = (event.get("user") or {}).get("email") or (event.get("user") or {}).get("name", "unknown")
    if fn not in ("approve_permit", "reject_permit"):
        return {"text": "Saathi: I only handle permit approvals here."}
    role = (get_store().get("users", user) or {}).get("role", "operator")
    try:
        r = decide_permit(params["permit_id"], "approve" if fn == "approve_permit" else "reject", user, role,
                          channel="google_chat")
    except ActionError as e:
        return {"actionResponse": {"type": "UPDATE_MESSAGE"}, "text": f"Not done: {e.data['error']}"}
    return {"actionResponse": {"type": "UPDATE_MESSAGE"},
            "text": f"Permit {r['permit_id']} {r['status']} by {user}."}
