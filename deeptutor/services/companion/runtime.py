"""学伴外层循环。前台请求与后台工作进程共享 SQLite 收件箱和主题执行权。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3

from deeptutor.services.companion import providers
from deeptutor.services.companion.agreements import AgreementService, agreement_id_for
from deeptutor.services.companion.companion_inbox import CompanionInbox
from deeptutor.services.companion.companions import (
    CompanionDirectory,
    CompanionInfo,
    server_timezone,
)
from deeptutor.services.companion.contracts import (
    CompanionDelivery,
    CompanionSettings,
    GateDecision,
    PartnerCandidate,
    Trigger,
    delivery_message_id,
)
from deeptutor.services.companion.queue import QueuedEvent
from deeptutor.services.companion.schedule import in_quiet_hours, quiet_hours_end_ms, zone
from deeptutor.services.companion.scheduler import MAX_ATTEMPTS, Outcome, Scheduler, _now_ms
from deeptutor.services.companion.store import CompanionStore

logger = logging.getLogger(__name__)

TURN_TIMEOUT_S = 60.0
# 投递层已确认学伴不存在。
_PERMANENT_DELIVERY_ERRORS = {"partner_not_found"}


class CompanionRuntime(Scheduler):
    """把学伴的两类事件接入通用调度器。"""

    queue: CompanionInbox

    def __init__(
        self,
        store: CompanionStore,
        directory: CompanionDirectory,
        *,
        delivery: Callable[[], CompanionDelivery] | None = None,
        now_ms: Callable[[], int] = _now_ms,
        default_timezone: Callable[[], str] = server_timezone,
        turn_timeout_s: float = TURN_TIMEOUT_S,
        recover_user: Callable[[CompanionInbox, QueuedEvent], Awaitable[None]] | None = None,
        candidate: Callable[[Trigger, Callable[[], bool]], Awaitable[PartnerCandidate]],
    ) -> None:
        super().__init__(store, now_ms=now_ms, queue=CompanionInbox(store, now_ms=now_ms))
        self.directory = directory
        self.agreements = AgreementService(store, directory, now_ms=now_ms, timers=self.timers)
        self.register("user_message", self._recover_message)
        self.register("agreement_due", self._run_agreement)
        if delivery is None:
            adapter = providers.PartnerDeliveryAdapter(store, self.queue, now_ms)
            self.queue.reconcile = adapter.reconcile
        self._delivery = delivery or (lambda: adapter)
        self._default_timezone = default_timezone
        self._turn_timeout_s = turn_timeout_s
        self._candidate = candidate
        self._recover_user = recover_user

    async def _recover_message(self, event: QueuedEvent) -> Outcome:
        if not self._recover_user:
            return self._finish(event, "failed", "missing_user_handler")
        try:
            await self._recover_user(self.queue, event)
            return Outcome(event.event_id, "delivered", "history")
        except Exception as exc:
            logger.exception("companion event %s crashed", event.event_id)
            self.queue.finish(event, "failed", detail=type(exc).__name__)
            row = self.queue.get(event.event_id)
            return Outcome(event.event_id, row["status"], row["detail"])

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
        if event is not None and (aid := agreement_id_for(event.timer_id)):
            agreement = self.agreements.get_any(aid)
            if agreement is not None and agreement.spec.schedule.tz:
                return agreement.spec.schedule.tz
        return self._default_timezone() or "UTC"

    # ── gate (rule 3: before any LLM call) ──────────────────────────

    def gate(
        self, event: QueuedEvent, info: CompanionInfo, settings: CompanionSettings
    ) -> GateDecision:
        if not (aid := agreement_id_for(event.timer_id)):
            return "skip_inactive"
        agreement = self.agreements.get_any(aid)
        if (
            agreement is None
            or agreement.status in ("deleted", "paused")
            or agreement.revision != event.timer_revision
            or agreement.user_id != event.user_id
            or agreement.companion_id != event.companion_id
        ):
            return "skip_inactive"
        if settings.paused:
            return "skip_paused"
        tz = self.timezone_for(settings, event)
        if in_quiet_hours(self.now_ms(), tz, settings.quiet_start, settings.quiet_end):
            return "skip_quiet"
        if not event.turn_done:
            count = self._delivery().get_proactive_count_today(
                event.companion_id, user_id=event.user_id, timezone_name=tz
            )
            if count is None:
                return "defer_count"
            if count >= info.daily_cap:
                return "skip_cap"
        return "allow"

    def can_notify(self, conn: sqlite3.Connection, event_id: str) -> tuple[str, int]:
        """按原约定和发布日判断这次通知是否仍有意义。只读调用方的事务。"""
        row = conn.execute(
            """SELECT o.web_at_ms,o.timezone,s.paused,s.quiet_start,s.quiet_end,
                      EXISTS(SELECT 1 FROM events u WHERE u.user_id=e.user_id
                          AND u.companion_id=e.companion_id AND u.topic=e.topic
                          AND u.kind='user_message'
                          AND u.status IN ('pending','steering','running','turn_done')) busy
               FROM events e JOIN outbox o USING(event_id)
               JOIN timers t ON t.timer_id=e.timer_id AND t.revision=e.timer_revision
                   AND t.user_id=e.user_id AND t.companion_id=e.companion_id
                   AND t.topic=e.topic AND t.event_type=e.trigger_type AND t.status IN ('active','done')
               LEFT JOIN settings s ON s.companion_id=e.companion_id
               WHERE e.event_id=? AND e.status='delivered' AND e.detail!='user_skip' AND o.web_at_ms IS NOT NULL""",
            (event_id,),
        ).fetchone()
        if not row or row["paused"]:
            return "cancel", 0
        now = self.now_ms()
        tz = row["timezone"]
        if (
            datetime.fromtimestamp(now / 1000, zone(tz)).date()
            != datetime.fromtimestamp(row["web_at_ms"] / 1000, zone(tz)).date()
        ):
            return "cancel", 0
        start, end = row["quiet_start"] or "23:00", row["quiet_end"] or "08:00"
        if in_quiet_hours(now, tz, start, end):
            return "defer", quiet_hours_end_ms(now, tz, end)
        if row["busy"]:
            return "defer", now + 5_000
        return "allow", 0

    def _superseded(self, event: QueuedEvent) -> Outcome:
        if not self.queue.defer(event, self.now_ms(), detail="superseded", superseded=True):
            return Outcome(event.event_id, "lost_lease")
        return Outcome(event.event_id, "pending", "superseded")

    def _blocked(self, event: QueuedEvent) -> Outcome | None:
        info = self.directory.get(event.companion_id)
        if info is None or info.user_id != event.user_id:
            return self._finish(event, "failed", "companion_not_found")
        settings = self.queue.get_settings(event.companion_id)
        tz = self.timezone_for(settings, event)

        decision = self.gate(event, info, settings)
        if decision == "defer_count":
            return self._retry_or_fail(event, "daily count unavailable")
        if decision == "skip_quiet":
            resume_at = quiet_hours_end_ms(self.now_ms(), tz, settings.quiet_end)
            if not self.queue.defer(event, resume_at, detail="deferred: quiet hours", is_late=True):
                return Outcome(event.event_id, "lost_lease")
            return Outcome(event.event_id, "pending", "skip_quiet")
        if decision != "allow":
            return self._finish(event, "skipped", decision)

        return None

    async def _run_agreement(self, event: QueuedEvent) -> Outcome:
        if blocked := self._blocked(event):
            return blocked
        content = event.turn_content
        if not event.turn_done:
            trigger = self._trigger(event)
            try:
                result = await asyncio.wait_for(
                    self._candidate(trigger, lambda: self.queue.is_current(event)),
                    timeout=self._turn_timeout_s,
                )
            except Exception as exc:  # noqa: BLE001
                if not self.queue.is_current(event):
                    return self._superseded(event)
                if getattr(exc, "retryable", None) is False:
                    return self._finish(event, "failed", str(exc)[:500])
                return self._retry_or_fail(event, f"turn: {type(exc).__name__}: {exc}")
            if blocked := self._blocked(event):
                return blocked
            if result.outcome == "superseded" or not self.queue.is_current(event):
                return self._superseded(event)
            content = (result.content or "").strip() or None
            if result.outcome == "silent" or content is None:
                if not self.queue.finish(event, "skipped", detail="silent", require_current=True):
                    return self._superseded(event)
                return Outcome(event.event_id, "skipped", "silent")
            if not self.queue.record_turn(event, content, list(result.learning_events)):
                return self._superseded(event)

        assert content is not None
        tz = self.timezone_for(self.queue.get_settings(event.companion_id), event)
        message_id = delivery_message_id(event.event_id)
        adapter = self._delivery()
        if not self.queue.is_current(event):
            return self._superseded(event)
        delivery = await adapter.deliver(
            event.companion_id,
            content,
            message_id=message_id,
            user_id=event.user_id,
            trigger_type=event.trigger_type,
            timezone_name=tz,
            event=event,
        )
        if delivery.error_code == "superseded":
            return self._superseded(event)
        if delivery.status == "rate_limited":
            return self._finish_delivery(
                event, "skipped", "skip_cap", delivery_status=delivery.status
            )
        if not delivery.ok:
            error = f"delivery: {delivery.error_code or delivery.status}: {delivery.error_message or ''}"
            if delivery.error_code in _PERMANENT_DELIVERY_ERRORS:
                return self._finish_delivery(
                    event, "failed", error[:500], delivery_status=delivery.status
                )
            return self._retry_or_fail(event, error)
        return self._finish_delivery(
            event,
            "delivered",
            delivery.error_code or "",
            message_id=delivery.message_id or message_id,
            delivery_status=delivery.status,
        )

    def _finish_delivery(
        self,
        event: QueuedEvent,
        status: str,
        detail: str,
        *,
        message_id: str = "",
        delivery_status: str = "",
    ) -> Outcome:
        if not self.queue.finish(
            event, status, detail=detail, message_id=message_id, delivery_status=delivery_status
        ):
            return Outcome(event.event_id, "lost_lease")
        return Outcome(event.event_id, status, delivery_status if status == "delivered" else detail)

    def _trigger(self, event: QueuedEvent) -> Trigger:
        now = self.now_ms()
        return Trigger(
            event_id=event.event_id,
            trigger_type=event.trigger_type,  # type: ignore[arg-type]
            companion_id=event.companion_id,
            user_id=event.user_id,
            agreement_id=agreement_id_for(event.timer_id),
            prompt=event.payload["content"],
            scheduled_at=datetime.fromtimestamp(event.scheduled_at_ms / 1000, tz=timezone.utc),
            fired_at=datetime.fromtimestamp(now / 1000, tz=timezone.utc),
            is_late=event.is_late,
        )


# 旧入口保留给已有集成。
CompanionScheduler = CompanionRuntime


def companion_db_path() -> Path:
    from deeptutor.multi_user.paths import get_admin_path_service

    return get_admin_path_service().user_data_dir / "companion" / "companion.sqlite3"


__all__ = ["CompanionRuntime", "CompanionScheduler", "Outcome", "MAX_ATTEMPTS", "companion_db_path"]
