"""在隔离测试里记录候选生成和消息投递。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import inspect

from deeptutor.services.companion.contracts import (
    DeliveryResult,
    PartnerCandidate,
    Trigger,
)
from deeptutor.services.companion.queue import QueuedEvent


@dataclass
class MockCandidate:
    """用固定内容或给定的回调模拟一次主动 Turn。"""

    reply: Callable[[Trigger], str | None | Awaitable[str | None]] | None = None
    calls: list[Trigger] = field(default_factory=list)

    async def __call__(self, trigger: Trigger, is_current: Callable[[], bool]) -> PartnerCandidate:
        self.calls.append(trigger)
        if not is_current():
            return PartnerCandidate("superseded")
        content = (
            self.reply(trigger) if self.reply else f"[{trigger.trigger_type}] {trigger.prompt}"
        )
        if inspect.isawaitable(content):
            content = await content
        return (
            PartnerCandidate("reply", content)
            if content is not None
            else PartnerCandidate("silent")
        )


@dataclass
class MockDelivery:
    """Module C stand-in. Idempotent by ``message_id`` and counts per day
    the way C does: every accepted message charges one unit of the cap."""

    cap: int = 5
    count_known: bool = True
    status: str = "web_only"
    delivered: dict[str, dict] = field(default_factory=dict)
    count_today: int = 0
    calls: int = 0

    async def deliver(
        self,
        companion_id: str,
        content: str,
        *,
        message_id: str,
        user_id: str,
        trigger_type: str,
        timezone_name: str | None = None,  # noqa: ARG002
        event: QueuedEvent | None = None,
    ) -> DeliveryResult:
        self.calls += 1
        if message_id in self.delivered:
            return self.delivered[message_id]["result"]
        if self.count_today >= self.cap:
            return DeliveryResult(ok=False, status="rate_limited", error_code="rate_limited")
        self.count_today += 1
        result = DeliveryResult(
            ok=True,
            status=self.status,  # type: ignore[arg-type]
            message_id=message_id,
            channel="web" if self.status == "web_only" else "feishu",
            im_delivered=self.status == "delivered",
        )
        self.delivered[message_id] = {
            "companion_id": companion_id,
            "content": content,
            "user_id": user_id,
            "trigger_type": trigger_type,
            "event": event,
            "result": result,
        }
        return result

    def get_proactive_count_today(
        self,
        companion_id: str,  # noqa: ARG002
        *,
        user_id: str,  # noqa: ARG002
        timezone_name: str | None = None,  # noqa: ARG002
    ) -> int | None:
        return self.count_today if self.count_known else None


__all__ = ["MockCandidate", "MockDelivery"]
