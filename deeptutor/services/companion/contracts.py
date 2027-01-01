"""学伴的事件、约定、候选消息与投递协议。

到期扫描只负责入队。前台和后台按账户、学伴、主题领取执行权。
用户消息优先，主动联系还要检查约定、免打扰时间和每日额度。
学伴按事件保存结果，投递适配器用稳定的消息标识识别重试。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from deeptutor.services.companion.schedule import Schedule as AgreementSchedule
from deeptutor.services.companion.schedule import ScheduleKind

if TYPE_CHECKING:
    from deeptutor.services.companion.queue import QueuedEvent

# Same value as ``companion_delivery.COMPANION_SESSION_KEY`` (module C).
COMPANION_SESSION_KEY = "companion:main"

# ``CronOwner.kind`` of legacy cron jobs that are routed to B's scheduler.
COMPANION_CRON_OWNER_KIND = "companion"

TriggerType = Literal["agreement_due", "follow_up_due", "heartbeat_due", "custom"]
TRIGGER_TYPES: tuple[str, ...] = ("agreement_due", "follow_up_due", "heartbeat_due", "custom")

# Where an event came from. Orthogonal to ``TriggerType``.
EventKind = Literal["timer", "event", "user_message"]
AgreementStatus = Literal["active", "paused", "done", "deleted"]
AgreementSource = Literal["companion", "chat", "list", "migrated"]

# pending → running → turn_done → delivered; or → skipped / failed.
EventStatus = Literal[
    "pending", "steering", "running", "turn_done", "delivered", "skipped", "failed", "completed"
]
GateDecision = Literal[
    "allow", "defer_count", "skip_cap", "skip_paused", "skip_quiet", "skip_inactive"
]

PRIORITY_USER_MESSAGE = 0
PRIORITY_PROACTIVE = 10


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
    topic: str = COMPANION_SESSION_KEY
    conditional: bool = False
    lease_token: str = field(default="", repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class FollowUp:
    """本轮提出的检查时间和目的，原消息可见时才登记定时器。"""

    after_minutes: int
    reason: str
    source_turn_id: str


@dataclass(frozen=True, slots=True)
class Revisit:
    """持续关注下的一次静默复查，时间从本轮结束起算。"""

    after_minutes: int
    reason: str


@dataclass(frozen=True, slots=True)
class PartnerCandidate:
    """一次主动 Turn 交回的候选结果。执行失败通过异常传递。"""

    outcome: Literal["reply", "silent", "superseded", "budget_exhausted"]
    content: str | None = None
    cost_summary: dict[str, Any] | None = None
    learning_events: list[dict[str, Any]] = field(default_factory=list)
    follow_up: FollowUp | None = None
    revisit: Revisit | None = None


@dataclass(frozen=True, slots=True)
class CompanionMessage:
    """一条已生成正文的学伴消息，以及它保存的结构化记录和投递状态。"""

    event_id: str
    message_id: str
    user_id: str
    companion_id: str
    channel: str
    content: str
    learning_events: list[dict[str, Any]]
    delivery_status: str
    web_at_ms: int | None

    @property
    def web_delivered(self) -> bool:
        return self.web_at_ms is not None


@dataclass(frozen=True)
class DeliveryResult:
    """Mirror of C's ``ProactiveDeliveryResult`` (决议 D7)."""

    ok: bool
    status: Literal["delivered", "pending", "web_only", "failed_fallback_web", "rate_limited"]
    message_id: str | None = None
    channel: str = "web"
    im_delivered: bool = False
    error_code: str | None = None
    error_message: str | None = None
    retry_count: int = 0


def _dated_line(text: str, at: Any) -> str:
    """日志自带时间字符串，练习记录用 Unix 秒。缺少时间时只呈现原文。"""
    if isinstance(at, (int, float)):
        try:
            at = datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds")
        except (ValueError, OverflowError, OSError):
            at = None
    return f"- [{at}] {text}" if at else f"- {text}"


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
    unavailable: tuple[str, ...] = ()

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
        if max_chars <= 0 or (self.is_empty and not self.unavailable):
            return ""
        parts: list[str] = []
        if self.unavailable:
            parts.append("Sources unavailable: " + ", ".join(self.unavailable))
        if self.journal_markdown.strip():
            parts.append(self.journal_markdown.strip())
        if self.recent_activity:
            lines = [
                _dated_line(item.get("summary", ""), item.get("at"))
                for item in self.recent_activity[:5]
            ]
            parts.append("Recent learning:\n" + "\n".join(lines))
        if self.mistakes:
            lines = [
                _dated_line(
                    f"{item.get('topic') or ''} {item.get('question', '')}".strip(),
                    item.get("wrong_at"),
                )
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
        # 先满足短段，长段平分剩余空间。展示顺序保持不变。
        remaining = max_chars - 2 * (len(parts) - 1)
        for i, index in enumerate(sorted(range(len(parts)), key=lambda k: len(parts[k]))):
            share = remaining // (len(parts) - i)
            if share <= 0:
                return "\n\n".join(parts)[:max_chars]
            if len(parts[index]) > share:
                parts[index] = parts[index][: share - 1].rstrip() + "…"
            remaining -= len(parts[index])
        return "\n\n".join(parts)


@dataclass(frozen=True)
class AgreementSpec:
    content: str  # e.g. "复习线代第三章"
    schedule: AgreementSchedule
    delivery: Literal["required", "conditional"] = "required"


@dataclass(frozen=True)
class Agreement:
    agreement_id: str
    user_id: str
    companion_id: str
    spec: AgreementSpec
    status: AgreementStatus
    source: AgreementSource
    origin_ref: str = ""
    next_run_at_ms: int | None = None
    last_fired_at_ms: int | None = None
    created_at_ms: int = 0
    revision: int = 0
    topic: str = COMPANION_SESSION_KEY


@dataclass(frozen=True)
class CreateAgreementResult:
    """``exists``: the same content at the same time is already active or
    paused; ``agreement`` is that row. ``rejected``: ``error`` says why."""

    status: Literal["created", "exists", "rejected"]
    agreement: Agreement | None = None
    error: str = ""


@dataclass(frozen=True)
class CompanionSettings:
    """每位学伴的联系与历史检索设置。每日上限沿用 PartnerConfig。"""

    companion_id: str
    paused: bool = False
    quiet_start: str = "23:00"  # local "HH:MM"; equal start/end disables quiet hours
    quiet_end: str = "08:00"
    timezone: str = ""  # IANA; "" = the agreement's zone, else the server's
    history_search: bool = False


# ── Provider interfaces ─────────────────────────────────────────────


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
        event: QueuedEvent | None = None,
    ) -> DeliveryResult:
        """按消息 ID 幂等发布到主会话，IM 通知由 Outbox 接手。"""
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
    "AgreementSchedule",
    "AgreementSource",
    "AgreementSpec",
    "AgreementStatus",
    "CompanionDelivery",
    "CompanionMessage",
    "CompanionSettings",
    "CreateAgreementResult",
    "DeliveryResult",
    "EventKind",
    "EventStatus",
    "GateDecision",
    "LearningSnapshot",
    "LearningSnapshotProvider",
    "PartnerCandidate",
    "ScheduleKind",
    "Trigger",
    "TriggerType",
    "agreement_event_id",
    "delivery_message_id",
]
