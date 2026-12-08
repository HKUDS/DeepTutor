"""Module B's runtime: due scan → queue → gate → A.run_turn → C.deliver.

:class:`CompanionScheduler` owns the only call site of ``run_turn`` (rule 2).
Each companion has one asyncio lock, so a companion never runs two turns at
once, while different companions drain concurrently and a slow model call
cannot hold up anyone else's reminder.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from pathlib import Path
import time

from deeptutor.services.companion import providers
from deeptutor.services.companion.agreements import AgreementService
from deeptutor.services.companion.companions import (
    CompanionDirectory,
    CompanionInfo,
    server_timezone,
)
from deeptutor.services.companion.contracts import (
    CompanionBrain,
    CompanionDelivery,
    CompanionSettings,
    GateDecision,
    Trigger,
    delivery_message_id,
)
from deeptutor.services.companion.queue import EventQueue, QueuedEvent
from deeptutor.services.companion.schedule import in_quiet_hours, quiet_hours_end_ms
from deeptutor.services.companion.store import CompanionStore

logger = logging.getLogger(__name__)

TURN_TIMEOUT_S = 60.0
MAX_ATTEMPTS = 3
RETRY_DELAYS_MS = (60_000, 5 * 60_000)
TICK_INTERVAL_S = 5.0
# C answered but will never accept this companion: retrying cannot help.
_PERMANENT_DELIVERY_ERRORS = {"partner_not_found"}


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True)
class Outcome:
    event_id: str
    status: str  # delivered / skipped / failed / pending (retry or deferred)
    detail: str = ""


class CompanionScheduler:
    def __init__(
        self,
        store: CompanionStore,
        directory: CompanionDirectory,
        *,
        brain: Callable[[], CompanionBrain] = providers.get_brain,
        delivery: Callable[[], CompanionDelivery] = providers.get_delivery,
        now_ms: Callable[[], int] = _now_ms,
        default_timezone: Callable[[], str] = server_timezone,
        turn_timeout_s: float = TURN_TIMEOUT_S,
    ) -> None:
        self.store = store
        self.directory = directory
        self.agreements = AgreementService(store, directory, now_ms=now_ms)
        self.queue = EventQueue(store, now_ms=now_ms)
        self._brain = brain
        self._delivery = delivery
        self._now_ms = now_ms
        self._default_timezone = default_timezone
        self._turn_timeout_s = turn_timeout_s
        self._locks: dict[str, asyncio.Lock] = {}
        self._stopping = asyncio.Event()
        self._wake = asyncio.Event()

    # ── settings ────────────────────────────────────────────────────

    def timezone_for(self, settings: CompanionSettings, event: QueuedEvent | None = None) -> str:
        """The user's zone for quiet hours and the daily cap.

        The companion setting wins; otherwise an agreement's own zone (an IANA
        name, required and validated on create). The server's zone is only the
        last resort: in a container it is usually UTC, which would put a
        Shanghai user's 10:30 reminder inside 23:00–08:00 quiet hours.
        """
        if settings.timezone:
            return settings.timezone
        if event is not None and event.agreement_id:
            agreement = self.agreements.get_any(event.agreement_id)
            if agreement is not None and agreement.spec.schedule.tz:
                return agreement.spec.schedule.tz
        return self._default_timezone() or "UTC"

    # ── gate (rule 3: before any LLM call) ──────────────────────────

    def gate(
        self, event: QueuedEvent, info: CompanionInfo, settings: CompanionSettings
    ) -> GateDecision:
        if event.agreement_id:
            agreement = self.agreements.get_any(event.agreement_id)
            if agreement is None or agreement.status in ("deleted", "paused"):
                return "skip_inactive"
        if settings.paused:
            return "skip_paused"
        tz = self.timezone_for(settings, event)
        if in_quiet_hours(self._now_ms(), tz, settings.quiet_start, settings.quiet_end):
            return "skip_quiet"
        if not event.turn_done:
            count = self._delivery().get_proactive_count_today(
                event.companion_id, user_id=event.user_id, timezone_name=tz
            )
            if count is not None and count >= info.daily_cap:
                return "skip_cap"
        return "allow"

    # ── worker ──────────────────────────────────────────────────────

    async def drain(self, companion_id: str) -> list[Outcome]:
        lock = self._locks.setdefault(companion_id, asyncio.Lock())
        outcomes: list[Outcome] = []
        async with lock:
            while (event := self.queue.claim_next(companion_id)) is not None:
                try:
                    outcomes.append(await self._process(event))
                except Exception as exc:  # noqa: BLE001 - one bad event must not stop the queue
                    logger.exception("companion event %s crashed", event.event_id)
                    outcomes.append(self._retry_or_fail(event, f"{type(exc).__name__}: {exc}"))
        return outcomes

    def _retry_or_fail(self, event: QueuedEvent, error: str) -> Outcome:
        attempts = max(event.attempts, 1)
        if attempts >= MAX_ATTEMPTS:
            self.queue.finish(event.event_id, "failed", detail=error[:500])
            return Outcome(event.event_id, "failed", error)
        delay = RETRY_DELAYS_MS[min(attempts - 1, len(RETRY_DELAYS_MS) - 1)]
        self.queue.defer(event.event_id, self._now_ms() + delay, detail=f"retry: {error[:400]}")
        return Outcome(event.event_id, "pending", f"retry: {error}")

    async def _process(self, event: QueuedEvent) -> Outcome:
        info = self.directory.get(event.companion_id)
        if info is None:
            self.queue.finish(event.event_id, "failed", detail="companion_not_found")
            return Outcome(event.event_id, "failed", "companion_not_found")
        settings = self.queue.get_settings(event.companion_id)
        tz = self.timezone_for(settings, event)

        decision = self.gate(event, info, settings)
        if decision == "skip_quiet":
            resume_at = quiet_hours_end_ms(self._now_ms(), tz, settings.quiet_end)
            self.queue.defer(
                event.event_id, resume_at, detail="deferred: quiet hours", is_late=True
            )
            return Outcome(event.event_id, "pending", "skip_quiet")
        if decision != "allow":
            self.queue.finish(event.event_id, "skipped", detail=decision)
            return Outcome(event.event_id, "skipped", decision)

        content = event.turn_content
        if not event.turn_done:
            trigger = self._trigger(event)
            try:
                result = await asyncio.wait_for(
                    self._brain().run_turn(event.companion_id, trigger),
                    timeout=self._turn_timeout_s,
                )
            except Exception as exc:  # noqa: BLE001
                return self._retry_or_fail(event, f"turn: {type(exc).__name__}: {exc}")
            content = (result.content or "").strip() or None
            if content is None:
                self.queue.finish(event.event_id, "skipped", detail="silent")
                return Outcome(event.event_id, "skipped", "silent")
            self.queue.record_turn(event.event_id, content, list(result.learning_events))

        assert content is not None
        message_id = delivery_message_id(event.event_id)
        delivery = await self._delivery().deliver(
            event.companion_id,
            content,
            message_id=message_id,
            user_id=event.user_id,
            trigger_type=event.trigger_type,
            timezone_name=tz,
        )
        if delivery.status == "rate_limited":
            self.queue.finish(
                event.event_id, "skipped", detail="skip_cap", delivery_status="rate_limited"
            )
            return Outcome(event.event_id, "skipped", "skip_cap")
        if not delivery.ok:
            # ok=False means nothing landed, not even on Web: never record it
            # as delivered. The stored turn is kept, so a retry re-sends it
            # without calling the model again.
            error = f"delivery: {delivery.error_code or delivery.status}: {delivery.error_message or ''}"
            if delivery.error_code in _PERMANENT_DELIVERY_ERRORS:
                self.queue.finish(
                    event.event_id,
                    "failed",
                    detail=error[:500],
                    delivery_status=delivery.status,
                )
                return Outcome(event.event_id, "failed", error)
            return self._retry_or_fail(event, error)
        self.queue.finish(
            event.event_id,
            "delivered",
            detail=delivery.error_code or "",
            message_id=delivery.message_id or message_id,
            delivery_status=delivery.status,
        )
        return Outcome(event.event_id, "delivered", delivery.status)

    def _trigger(self, event: QueuedEvent) -> Trigger:
        now = self._now_ms()
        return Trigger(
            event_id=event.event_id,
            trigger_type=event.trigger_type,  # type: ignore[arg-type]
            companion_id=event.companion_id,
            user_id=event.user_id,
            agreement_id=event.agreement_id,
            prompt=event.prompt,
            scheduled_at=datetime.fromtimestamp(event.scheduled_at_ms / 1000, tz=timezone.utc),
            fired_at=datetime.fromtimestamp(now / 1000, tz=timezone.utc),
            is_late=event.is_late,
        )

    # ── loop ────────────────────────────────────────────────────────

    async def tick(self) -> list[Outcome]:
        """Enqueue due agreements, then drain every companion with work."""
        self.agreements.fire_due()
        companions = [
            companion_id
            for companion_id in self.queue.companions_with_work()
            if not self._locks.get(companion_id, asyncio.Lock()).locked()
        ]
        results = await asyncio.gather(*(self.drain(cid) for cid in companions))
        return [outcome for batch in results for outcome in batch]

    def wake(self) -> None:
        """Re-check now (an agreement was created or edited)."""
        self._wake.set()

    async def run_forever(self, *, interval_s: float = TICK_INTERVAL_S) -> None:
        self._stopping.clear()
        recovered = self.queue.requeue_running()
        if recovered:
            logger.info("companion: resumed %d interrupted events", recovered)
        while not self._stopping.is_set():
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                logger.exception("companion tick failed")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=interval_s)
            except asyncio.TimeoutError:
                pass

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()


def companion_db_path() -> Path:
    from deeptutor.multi_user.paths import get_admin_path_service

    return get_admin_path_service().user_data_dir / "companion" / "companion.sqlite3"


__all__ = ["CompanionScheduler", "Outcome", "companion_db_path"]
