"""Per-session event bus: tools publish timeline, highlight, read-back and UI events; the
gateway forwards them to the browser over the session's WebSocket."""
from __future__ import annotations

import threading
from typing import Callable

_subs: dict[str, list[Callable[[dict], None]]] = {}
_lock = threading.Lock()


def subscribe(session_id: str, fn: Callable[[dict], None]):
    with _lock:
        _subs.setdefault(session_id, []).append(fn)


def unsubscribe(session_id: str, fn: Callable[[dict], None]):
    with _lock:
        if fn in _subs.get(session_id, []):
            _subs[session_id].remove(fn)


def publish(session_id: str, event: dict):
    with _lock:
        fns = list(_subs.get(session_id, []))
    for fn in fns:
        try:
            fn(event)
        except Exception:
            pass


def emitter(session_id: str) -> Callable[[dict], None]:
    return lambda ev: publish(session_id, ev)


# The operator's own words for the current turn, per session. Written only by the gateway
# (input transcription) or the text endpoint; read by confirm_action. The model cannot set it.
_last_user: dict[str, str] = {}


def set_user_words(session_id: str, text: str):
    _last_user[session_id] = text


def user_words(session_id: str) -> str | None:
    return _last_user.get(session_id)


# Client-side context changes (open sheet, screen, noise meter, language toggle) waiting to
# be applied to the session state at the next tool call.
_pending_ctx: dict[str, dict] = {}


def set_context(session_id: str, **kv):
    _pending_ctx.setdefault(session_id, {}).update(kv)


def take_context(session_id: str) -> dict:
    return _pending_ctx.pop(session_id, {})
