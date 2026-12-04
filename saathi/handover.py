"""Shift handover: the shift's actions and spoken notes, rewritten for three readers
(incoming operator, shift engineer, plant manager) in their languages. Gemini Flash
writes the versions from facts gathered here; Gemini-TTS reads them out; the outgoing
operator listens, confirms, and it is posted to the shift's Google Chat space."""
from __future__ import annotations

import os

from . import config, gemini
from .audit_log import log
from .context import Ctx
from .store import get_store, new_id, now

AUDIENCES = {
    "operator": "the incoming field operator: what is isolated, what is pending, what to watch, in plain words",
    "engineer": "the shift engineer: open permits, rule stops, out-of-range readings, decisions needed",
    "manager": "the plant manager: three lines on safety status, work done, anything blocking production",
}
SHIFT_S = 12 * 3600


def facts(ctx: Ctx) -> dict:
    st = get_store()
    since = now() - SHIFT_S
    wfs = [w for w in st.list("workflows") if w["updated"] >= since]
    permits = [p for p in st.list("permits") if p["created"] >= since]
    rounds = [r for r in st.list("rounds") if r["t"] >= since and not r.get("void")]
    return {
        "workflows": [{"id": w["id"], "tag": w["slots"].get("tag"), "state": w["state"],
                       "pending_steps": [s["tag"] for s in w.get("steps", []) if s["status"] == "pending"]} for w in wfs],
        "permits": [{"id": p["id"], "equipment": p["equipment"], "status": p["status"]} for p in permits],
        "readings": [{"tag": r["tag"], "value": r["value"], "unit": r["unit"], "out_of_range": r["out_of_range"]}
                     for r in rounds],
    }


def _languages(ctx: Ctx) -> dict:
    users = {u.get("audience"): u.get("language") for u in get_store().list("users") if u.get("audience")}
    return {"operator": users.get("operator") or ctx.language, "engineer": users.get("engineer") or "en",
            "manager": users.get("manager") or "en"}


def prepare(ctx: Ctx, notes: str = "") -> dict:
    f = facts(ctx)
    langs = _languages(ctx)
    hid = new_id("HO")
    if gemini.available():
        schema = {"type": "object", "properties": {a: {"type": "string"} for a in AUDIENCES}, "required": list(AUDIENCES)}
        prompt = ("Write a shift handover from these facts and notes. Facts are authoritative; do not add any "
                  "equipment, tag or number that is not in them. Keep tags and units in English.\n"
                  + "\n".join(f"- {a} version, in {config.LANGUAGES.get(langs[a], langs[a])}: for {d}"
                              for a, d in AUDIENCES.items())
                  + f"\nFACTS: {f}\nOUTGOING OPERATOR NOTES: {notes or '(none)'}")
        versions = gemini.generate_json(prompt, schema)
        source = config.FLASH_MODEL
    else:  # offline demo: plain template, marked as such
        open_wf = [w for w in f["workflows"] if w["state"] not in ("complete", "cancelled")]
        base = (f"{len(f['permits'])} permits this shift; open workflows: "
                + (", ".join(f"{w['tag']} ({w['state']})" for w in open_wf) or "none")
                + f"; {sum(r['out_of_range'] for r in f['readings'])} out-of-range readings. Notes: {notes or 'none'}.")
        versions = {a: base for a in AUDIENCES}
        source = "template (no model configured)"
    audio = {}
    if gemini.available():
        for a, text in versions.items():
            path = os.path.join(config.LOCAL_DIR, "handover", f"{hid}-{a}.mp3")
            try:
                gemini.tts(text, langs[a], style="clear and calm, like a shift supervisor", out_path=path)
                audio[a] = path
            except Exception as e:
                log("tts_failed", ctx, error=str(e)[:200])
    doc = {"id": hid, "by": ctx.operator, "t": now(), "facts": f, "notes": notes, "languages": langs,
           "versions": versions, "audio": audio, "source": source, "status": "draft"}
    get_store().put("handovers", hid, doc)
    log("handover_prepared", ctx, handover_id=hid)
    ctx.event("handover", handover=doc)
    return {"handover_id": hid, "versions": versions, "languages": langs, "audio": audio,
            "say": "play the operator version and ask the outgoing operator to confirm before posting"}


def post(ctx: Ctx, handover_id: str) -> dict:
    from .chat import post_message
    doc = get_store().get("handovers", handover_id)
    text = "\n\n".join(f"*{a.title()}* ({doc['languages'][a]}): {v}" for a, v in doc["versions"].items())
    r = post_message(f"Shift handover from {doc['by']}\n\n{text}")
    get_store().update("handovers", handover_id, {"status": "posted", "posted_at": now()})
    log("write_handover_posted", ctx, handover_id=handover_id)
    return {"posted": True, "handover_id": handover_id, "chat": r}
