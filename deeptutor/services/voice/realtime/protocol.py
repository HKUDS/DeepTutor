"""Bidirectional protocol primitives for realtime voice & co-control stage."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
import time
from typing import Any, Literal


class SessionState(str, Enum):
    """Unified session states without split mode silos."""

    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    WAITING_HANDOFF = "WAITING_HANDOFF"


OverlayActionType = Literal["spotlight", "laser", "annotate", "clear"]
SandboxActionType = Literal["mount", "patch", "call", "operate", "handoff", "clear"]


@dataclass(slots=True)
class TurnPolicy:
    """Adaptive turn-taking policy emitted dynamically by the session/model."""

    pause_grace_ms: int = 750
    allow_proactive_hint: bool = True
    scaffolding_level: int = 1
    reason: str = "natural_conversation"

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class StageOverlayAction:
    """Top-layer SVG overlay instruction (spotlight / laser / annotate / clear)."""

    action: OverlayActionType
    target: dict[str, Any] = field(default_factory=dict)
    label: str = ""
    duration_ms: int = 1800

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class StageSandboxAction:
    """Incremental live HTML sandbox instruction (mount / patch / call / handoff)."""

    action: SandboxActionType
    scene_id: str = ""
    html: str = ""
    patch: dict[str, Any] = field(default_factory=dict)
    method: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    operation: str = ""
    target: str = ""
    value: Any = None
    prompt: str = ""
    focus_control: str = ""

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


def make_event(event_type: str, **data: Any) -> dict[str, Any]:
    """Build a JSON-serializable server event envelope."""
    return {
        "type": event_type,
        "ts": round(time.time(), 3),
        **data,
    }
