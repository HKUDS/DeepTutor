"""In-memory stand-ins for modules A and C, for tests and parallel work.

Each mock records what it was called with so a test can assert on it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from deeptutor.services.companion.contracts import (
    DeliveryResult,
    PartnerCandidate,
    Trigger,
)


@dataclass
class MockBrain:
    """Module A stand-in: answers with a fixed template, or whatever
    ``reply`` returns. ``reply`` may raise to simulate a failed turn."""

    reply: Callable[[Trigger], str | None] | None = None
    calls: list[Trigger] = field(default_factory=list)

    async def __call__(self, trigger: Trigger, current: Callable[[], bool]) -> PartnerCandidate:
        if not current():
            return PartnerCandidate("superseded")
        return await self.run_turn(trigger.companion_id, trigger)

    async def run_turn(self, companion_id: str, trigger: Trigger) -> PartnerCandidate:  # noqa: ARG002
        self.calls.append(trigger)
        if self.reply is not None:
            text = self.reply(trigger)
            return PartnerCandidate("reply" if text else "silent", text)
        return PartnerCandidate("reply", content=f"[{trigger.trigger_type}] {trigger.prompt}")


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
        event=None,  # noqa: ARG002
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


__all__ = ["MockBrain", "MockDelivery"]
