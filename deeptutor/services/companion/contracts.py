"""Cross-module contracts for the 学伴 (companion) MVP — 接口对齐决议 v0.2.

Module B (约定与调度) owns this file. Modules talk to each other only through
the shapes and protocols defined here:

* A — brain: :class:`CompanionBrain.run_turn` thinks once it is woken.
* B — agreements and scheduling: decides *when*; owns the agreement table,
  the event queue, the gate and :func:`get_learning_snapshot`.
* C — delivery: :class:`CompanionDelivery` decides *where* a finished message
  goes (``deeptutor/services/partners/companion_delivery.py``).

Rules every implementation keeps:

1. Timers only enqueue. A due agreement becomes one queued event.
2. One turn at a time per companion; only B's drain calls ``run_turn``.
3. The gate (pause / quiet hours / daily cap) runs before any LLM call.
   B only *reads* C's daily count; C is the single place that counts.
4. Proactive messages land only in :data:`COMPANION_SESSION_KEY`.
5. "Do not send" is a normal result: a gate skip, a silent turn and a
   ``rate_limited`` delivery are recorded, never raised.
6. Idempotency lives with the stateful modules: B stores each event's
   :class:`TurnResult` by ``event_id`` and never re-runs A for an event that
   already has one; C de-duplicates by ``message_id``, which B derives from
   ``event_id`` (:func:`delivery_message_id`). A promises nothing about
   re-running the same trigger.

Nothing here touches storage or the network.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol, runtime_checkable

# Same value as ``companion_delivery.COMPANION_SESSION_KEY`` (module C).
COMPANION_SESSION_KEY = "companion:main"

# ``CronOwner.kind`` of legacy cron jobs that are routed to B's scheduler.
COMPANION_CRON_OWNER_KIND = "companion"

# 决议 D9: the trigger vocabulary shared by A's prompt templates, C's
# telemetry and B's events.
TriggerType = Literal["reminder", "daily_question", "weekly_summary", "custom"]
TRIGGER_TYPES: tuple[str, ...] = ("reminder", "daily_question", "weekly_summary", "custom")

# Where an event came from. Orthogonal to ``TriggerType``.
EventKind = Literal["agreement", "daily_question", "user_message", "cron"]
AgreementKind = Literal["reminder", "daily_question", "summary"]
ScheduleKind = Literal["once", "daily", "weekly"]
AgreementStatus = Literal["active", "paused", "done", "deleted"]
AgreementSource = Literal["companion", "chat", "list", "migrated"]

# pending → running → turn_done → delivered; or → skipped / failed.
EventStatus = Literal["pending", "running", "turn_done", "delivered", "skipped", "failed"]
GateDecision = Literal["allow", "skip_cap", "skip_paused", "skip_quiet", "skip_inactive"]

PRIORITY_USER_MESSAGE = 0
PRIORITY_PROACTIVE = 10

_KIND_TO_TRIGGER: dict[str, str] = {
    "reminder": "reminder",
    "daily_question": "daily_question",
    "summary": "weekly_summary",
}


def trigger_type_for(agreement_kind: str) -> str:
    """Map an agreement kind to the D9 trigger vocabulary."""
    return _KIND_TO_TRIGGER.get(agreement_kind, "custom")


def agreement_event_id(agreement_id: str, scheduled_at_ms: int) -> str:
    """Deterministic id of one firing of one agreement (the queue key)."""
    if not agreement_id or ":" in agreement_id:
        raise ValueError("agreement_id must be non-empty and contain no ':'")
    if scheduled_at_ms <= 0:
        raise ValueError("scheduled_at_ms must be a positive epoch-ms value")
    return f"agreement:{agreement_id}:{scheduled_at_ms}"


def delivery_message_id(event_id: str) -> str:
    """The ``message_id`` B hands to C for an event (决议 D7 v0.2).

    Deterministic, so a retried event can never be delivered twice.
    """
    if not event_id:
        raise ValueError("event_id is required")
    return "cmp-" + event_id.replace(":", "-")


# ── Data shapes ─────────────────────────────────────────────────────


@dataclass(frozen=True)
class Trigger:
    """What B hands to A for one proactive turn (决议 D7)."""

    event_id: str
    trigger_type: TriggerType
    companion_id: str
    user_id: str
    agreement_id: str | None
    prompt: str  # what was agreed, e.g. "提醒我背单词"
    scheduled_at: datetime  # timezone-aware
    fired_at: datetime  # timezone-aware
    is_late: bool = False  # catch-up after a restart; A may say "晚了一点"


@dataclass(frozen=True)
class TurnResult:
    """What A hands back. ``content is None`` means silent — a normal result."""

    content: str | None
    learning_events: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class DeliveryResult:
    """Mirror of C's ``ProactiveDeliveryResult`` (决议 D7)."""

    ok: bool
    status: Literal["delivered", "web_only", "failed_fallback_web", "rate_limited"]
    message_id: str | None = None
    channel: str = "web"
    im_delivered: bool = False
    error_code: str | None = None
    error_message: str | None = None
    retry_count: int = 0


@dataclass(frozen=True)
class LearningSnapshot:
    """Read-only view of what the user has been learning (决议 D6).

    B builds it from the existing learning journal, memory and practice
    notebook; B stores none of it. Empty data is valid and never raises.
    """

    user_id: str
    generated_at: datetime
    memory_summary: str = ""
    mistakes: list[dict[str, Any]] = field(default_factory=list)  # {topic, question, wrong_at}
    mastery: dict[str, float] = field(default_factory=dict)  # topic -> 0.0..1.0
    recent_activity: list[dict[str, Any]] = field(default_factory=list)  # {at, kind, summary}
    due_reviews: int = 0
    journal_markdown: str = ""

    @property
    def is_empty(self) -> bool:
        return not (
            self.memory_summary.strip()
            or self.mistakes
            or self.mastery
            or self.recent_activity
            or self.due_reviews
            or self.journal_markdown.strip()
        )

    def to_prompt(self, max_chars: int = 1500) -> str:
        """A compact block for the turn context; ``""`` when empty."""
        if self.is_empty:
            return ""
        parts: list[str] = []
        if self.journal_markdown.strip():
            parts.append(self.journal_markdown.strip())
        if self.recent_activity:
            lines = [f"- {item.get('summary', '')}" for item in self.recent_activity[:5]]
            parts.append("Recent learning:\n" + "\n".join(lines))
        if self.mistakes:
            lines = [
                f"- {item.get('topic') or ''} {item.get('question', '')}".strip()
                for item in self.mistakes[:5]
            ]
            parts.append("Recent mistakes:\n" + "\n".join(lines))
        if self.due_reviews:
            parts.append(f"Questions due for review: {self.due_reviews}")
        if self.mastery:
            ranked = sorted(self.mastery.items(), key=lambda kv: kv[1])[:5]
            parts.append(
                "Weakest topics: " + ", ".join(f"{topic} ({score:.0%})" for topic, score in ranked)
            )
        if self.memory_summary.strip():
            parts.append("About the user:\n" + self.memory_summary.strip())
        text = "\n\n".join(parts)
        if len(text) <= max_chars:
            return text
        return text[: max(0, max_chars - 1)].rstrip() + "…"


@dataclass(frozen=True)
class AgreementSchedule:
    kind: ScheduleKind
    tz: str  # IANA zone, required
    at_ms: int | None = None  # once: the instant
    local_time: str | None = None  # daily / weekly: "HH:MM" in ``tz``
    weekdays: tuple[int, ...] = ()  # weekly: 0=Monday … 6=Sunday


@dataclass(frozen=True)
class AgreementSpec:
    content: str  # e.g. "复习线代第三章"
    schedule: AgreementSchedule
    kind: AgreementKind = "reminder"


@dataclass(frozen=True)
class Agreement:
    agreement_id: str
    user_id: str
    companion_id: str
    spec: AgreementSpec
    status: AgreementStatus
    source: AgreementSource
    next_run_at_ms: int | None = None
    last_fired_at_ms: int | None = None
    created_at_ms: int = 0


@dataclass(frozen=True)
class CreateAgreementResult:
    """``exists``: the same content at the same time is already active or
    paused; ``agreement`` is that row. ``rejected``: ``error`` says why."""

    status: Literal["created", "exists", "rejected"]
    agreement: Agreement | None = None
    error: str = ""


@dataclass(frozen=True)
class CompanionSettings:
    """Per-companion scheduling settings owned by B.

    The daily cap is *not* here: it is ``PartnerConfig.disturbance_cap`` (C).
    """

    companion_id: str
    paused: bool = False
    quiet_start: str = "23:00"  # local "HH:MM"; equal start/end disables quiet hours
    quiet_end: str = "08:00"
    timezone: str = ""  # IANA; "" = the agreement's zone, else the server's


# ── Provider interfaces ─────────────────────────────────────────────


@runtime_checkable
class CompanionBrain(Protocol):
    """Module A."""

    async def run_turn(self, companion_id: str, trigger: Trigger) -> TurnResult:
        """Run one proactive turn and return its text.

        Raises on failure (B records ``failed`` and retries). Must not call C.
        """
        ...


@runtime_checkable
class CompanionDelivery(Protocol):
    """Module C."""

    async def deliver(
        self,
        companion_id: str,
        content: str,
        *,
        message_id: str,
        user_id: str,
        trigger_type: str,
        timezone_name: str | None = None,
    ) -> DeliveryResult:
        """Land the message in the companion conversation and push it to the
        primary channel. Never raises; idempotent per ``message_id``."""
        ...

    def get_proactive_count_today(
        self, companion_id: str, *, user_id: str, timezone_name: str | None = None
    ) -> int | None:
        """Read-only count C has charged today; ``None`` when C cannot say."""
        ...


@runtime_checkable
class LearningSnapshotProvider(Protocol):
    """Module B, called by A."""

    def __call__(self, user_id: str) -> LearningSnapshot: ...


__all__ = [
    "COMPANION_CRON_OWNER_KIND",
    "COMPANION_SESSION_KEY",
    "PRIORITY_PROACTIVE",
    "PRIORITY_USER_MESSAGE",
    "TRIGGER_TYPES",
    "Agreement",
    "AgreementKind",
    "AgreementSchedule",
    "AgreementSource",
    "AgreementSpec",
    "AgreementStatus",
    "CompanionBrain",
    "CompanionDelivery",
    "CompanionSettings",
    "CreateAgreementResult",
    "DeliveryResult",
    "EventKind",
    "EventStatus",
    "GateDecision",
    "LearningSnapshot",
    "LearningSnapshotProvider",
    "ScheduleKind",
    "Trigger",
    "TriggerType",
    "TurnResult",
    "agreement_event_id",
    "delivery_message_id",
    "trigger_type_for",
]
