"""Per-turn context handed to every tool: who is speaking, on which sheet, in which
language and noise, and where to send live events (timeline, highlights)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass
class Ctx:
    operator: str = "demo-operator"
    role: str = "operator"            # operator | engineer | issuer | admin
    session_id: str = "local"
    sheet_id: str | None = None
    language: str = "en"              # first-reply language: en | ta | hi
    noise: str = "quiet"              # quiet | low | medium | high | extreme (from the client meter)
    workflow_id: str | None = None
    emit: Callable[[dict], None] | None = None
    state: dict = field(default_factory=dict)   # ADK session state when running under ADK

    def event(self, kind: str, **data):
        if self.emit:
            self.emit({"type": kind, **data})
