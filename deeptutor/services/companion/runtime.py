"""学伴外层循环。前台请求与后台工作进程共享 SQLite 收件箱和主题执行权。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from deeptutor.services.companion import providers
from deeptutor.services.companion.agreements import AgreementService, agreement_id_for
from deeptutor.services.companion.attention import AttentionService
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
    Revisit,
    Trigger,
    delivery_message_id,
)
from deeptutor.services.companion.follow_ups import FollowUpService
from deeptutor.services.companion.queue import QueuedEvent
from deeptutor.services.companion.schedule import in_quiet_hours, quiet_hours_end_ms, zone
from deeptutor.services.companion.scheduler import MAX_ATTEMPTS, Defer, Outcome, Scheduler, _now_ms
from deeptutor.services.companion.store import CompanionStore
from deeptutor.services.companion.tasks import TaskResult, TaskRun, TaskService

TURN_TIMEOUT_S = 60.0
# 投递层已确认学伴不存在。
_PERMANENT_DELIVERY_ERRORS = {"partner_not_found"}


@dataclass(frozen=True, kw_only=True)
class _RevisitOutcome(Outcome):
    proposal: Revisit


class CompanionRuntime(Scheduler):
    """把用户消息、约定和获准的跟进接入通用调度器。"""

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
        task_runner: Callable[[TaskRun], Awaitable[str]] | None = None,
        recover_user: Callable[[CompanionInbox, QueuedEvent], Awaitable[Outcome]] | None = None,
        candidate: Callable[[Trigger, Callable[[], bool]], Awaitable[PartnerCandidate]],
    ) -> None:
        super().__init__(store, now_ms=now_ms, queue=CompanionInbox(store, now_ms=now_ms))
        self.directory = directory
        self.agreements = AgreementService(store, directory, now_ms=now_ms, timers=self.timers)
        self.follow_ups = FollowUpService(self.timers)
        self.attention = AttentionService(self.timers)
        self.tasks = TaskService(self)
        self.register("user_message", self._recover_message)
        self.register("agreement_due", self._run_proactive)
        self.register("follow_up_due", self._run_proactive)
        self.register("heartbeat_due", self._run_proactive)
        self.register("task_start", self._run_task)
        self.register("task_completed", self._report_task)
        self._task_runner = task_runner
        if delivery is None:
            adapter = providers.PartnerDeliveryAdapter(store, self.queue, now_ms, self.follow_ups)
            self.queue.reconcile = adapter.reconcile
        self._delivery = delivery or (lambda: adapter)
        self._default_timezone = default_timezone
        self._turn_timeout_s = turn_timeout_s
        self._candidate = candidate
        self._recover_user = recover_user

    async def _recover_message(self, event: QueuedEvent) -> Outcome:
        if not self._recover_user:
            return Outcome(event.event_id, "failed", "missing_user_handler")
        return await self._recover_user(self.queue, event)

    def _commit(self, event: QueuedEvent, result: Outcome | Defer | None) -> Outcome:
        if event.trigger_type == "task_start" and result is not None:
            result = self.tasks.commit(event, result)
            if isinstance(result, Outcome):
                return result
        if not isinstance(result, _RevisitOutcome):
            return super()._commit(event, result)
        # 一次写事务覆盖租约核验、复查登记和事件结束。旧执行者不能留下定时器。
        with self.store.tx() as conn:
            if self.queue.owns_current(conn, event):
                scheduled = self.attention.schedule_revisit(conn, event, result.proposal)
                detail = "revisit" if scheduled else "silent"
                if not self.queue.finish(
                    event, "skipped", detail=detail, require_current=True, conn=conn
                ):
                    raise RuntimeError("Observation lease expired during commit.")
                return Outcome(event.event_id, "skipped", detail)
        return super()._commit(event, self._superseded())

    def _on_error(self, event: QueuedEvent, exc: BaseException) -> Outcome | Defer:
        if event.trigger_type in {"task_start", "task_completed"} and isinstance(
            exc, PermissionError
        ):
            return Outcome(event.event_id, "failed", "permission_changed")
        if event.kind != "user_message":
            return super()._on_error(event, exc)
        # 前台和失联接手都只重试已保存结果的历史补写。
        row = self.queue.get(event.event_id)
        if row and row["detail"] == "turn_done" and event.attempts < MAX_ATTEMPTS:
            return Defer(self.now_ms(), "projection_pending")
        return Outcome(event.event_id, "failed", type(exc).__name__)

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
        if event and event.trigger_type in {"follow_up_due", "heartbeat_due"} and event.timer_id:
            if timer := self.timers.get(event.timer_id):
                return timer.schedule.tz
        if event is not None and (aid := agreement_id_for(event.timer_id)):
            agreement = self.agreements.get_any(aid)
            if agreement is not None and agreement.spec.schedule.tz:
                return agreement.spec.schedule.tz
        return self._default_timezone() or "UTC"

    # ── gate (rule 3: before any LLM call) ──────────────────────────

    def gate(
        self, event: QueuedEvent, info: CompanionInfo, settings: CompanionSettings
    ) -> GateDecision:
        if event.trigger_type == "heartbeat_due":
            if not self.attention.source(event.event_id, event.token):
                return "skip_inactive"
        elif event.trigger_type == "follow_up_due":
            if not self.follow_ups.source(event.event_id):
                return "skip_inactive"
        elif not (aid := agreement_id_for(event.timer_id)):
            return "skip_inactive"
        elif (
            (agreement := self.agreements.get_any(aid)) is None
            or agreement.status in ("deleted", "paused")
            or agreement.revision != event.timer_revision
            or agreement.user_id != event.user_id
            or agreement.companion_id != event.companion_id
            or agreement.topic != event.topic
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
            """SELECT e.trigger_type,o.web_at_ms,o.timezone,s.paused,s.quiet_start,s.quiet_end,
                      EXISTS(SELECT 1 FROM events u WHERE u.user_id=e.user_id
                          AND u.companion_id=e.companion_id AND u.topic=e.topic
                          AND u.kind='user_message'
                          AND u.status IN ('pending','steering','running','turn_done')) busy
               FROM events e JOIN outbox o USING(event_id)
               LEFT JOIN settings s ON s.companion_id=e.companion_id
               WHERE e.event_id=? AND e.status='delivered' AND e.detail!='user_skip' AND o.error_code NOT IN ('user_skip','task_cancelled') AND o.web_at_ms IS NOT NULL""",
            (event_id,),
        ).fetchone()
        if (
            not row
            or row["paused"]
            or not self.queue.can_notify(conn, event_id, row["trigger_type"])
        ):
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

    def _superseded(self) -> Defer:
        return Defer(self.now_ms(), "superseded", superseded=True)

    def _blocked(self, event: QueuedEvent) -> Outcome | Defer | None:
        info = self.directory.get(event.companion_id)
        if info is None or info.user_id != event.user_id:
            return Outcome(event.event_id, "failed", "companion_not_found")
        settings = self.queue.get_settings(event.companion_id)
        tz = self.timezone_for(settings, event)

        decision = self.gate(event, info, settings)
        if decision == "defer_count":
            return self._retry_or_fail(event, "daily count unavailable")
        if decision == "skip_quiet":
            resume_at = quiet_hours_end_ms(self.now_ms(), tz, settings.quiet_end)
            return Defer(resume_at, "skip_quiet", is_late=True)
        if decision != "allow":
            return Outcome(event.event_id, "skipped", decision)

        return None

    async def _run_task(self, event: QueuedEvent) -> Outcome:
        job = self.tasks.open(event)
        if not job:
            return Outcome(event.event_id, "skipped", "inactive")
        if not self._task_runner:
            return Outcome(event.event_id, "failed", "missing_task_handler")
        text = await self._task_runner(job)
        if not text.strip():
            return Outcome(event.event_id, "failed", "empty_result")
        return TaskResult(event.event_id, "completed", text=text)

    async def _report_task(self, event: QueuedEvent) -> Outcome | Defer:
        job = self.tasks.open(event)
        stale = Outcome(event.event_id, "skipped", "superseded")
        if not job:
            return stale
        content = event.turn_content
        if not event.turn_done:
            if not self._task_runner:
                return Outcome(event.event_id, "failed", "missing_task_handler")
            content = await self._task_runner(job)
            if not content.strip():
                return Outcome(event.event_id, "failed", "empty_reply")
            if not self.queue.record_turn(event, content, []):
                return stale
        assert content is not None
        return await self._deliver_saved(event, content)

    async def _run_proactive(self, event: QueuedEvent) -> Outcome | Defer:
        if blocked := self._blocked(event):
            return blocked
        content = event.turn_content
        if not event.turn_done:
            trigger = self._trigger(event)
            if trigger.trigger_type == "heartbeat_due":
                if self.attention.covered(event):
                    return Outcome(event.event_id, "skipped", "merged")
                usage = self.attention.usage(event.user_id, event.companion_id)
                if usage["calls"] >= usage["limit"]:
                    return Outcome(event.event_id, "skipped", "skip_budget")
            try:
                result = await asyncio.wait_for(
                    self._candidate(trigger, lambda: self.queue.is_current(event)),
                    timeout=self._turn_timeout_s,
                )
            except Exception:
                if not self.queue.is_current(event):
                    return self._superseded()
                raise
            if trigger.trigger_type == "heartbeat_due" and result.cost_summary:
                self.attention.record_usage(trigger, result.cost_summary)
            if blocked := self._blocked(event):
                return blocked
            if result.outcome == "superseded" or not self.queue.is_current(event):
                return self._superseded()
            if result.outcome == "budget_exhausted":
                return Outcome(event.event_id, "skipped", "skip_budget")
            if result.outcome == "silent" and (trigger.conditional or not trigger.agreement_id):
                if result.revisit and trigger.trigger_type == "heartbeat_due":
                    return _RevisitOutcome(event.event_id, "skipped", proposal=result.revisit)
                return Outcome(event.event_id, "skipped", "silent", require_current=True)
            content = (result.content or "").strip()
            if result.outcome != "reply" or not content:
                return Outcome(event.event_id, "failed", "invalid_candidate")
            if not self.queue.record_turn(
                event, content, list(result.learning_events), follow_up=result.follow_up
            ):
                return self._superseded()

        assert content is not None
        return await self._deliver_saved(event, content)

    async def _deliver_saved(self, event: QueuedEvent, content: str) -> Outcome | Defer:
        tz = self.timezone_for(self.queue.get_settings(event.companion_id), event)
        message_id = delivery_message_id(event.event_id)
        adapter = self._delivery()
        stale = (
            Outcome(event.event_id, "skipped", "superseded")
            if event.trigger_type == "task_completed"
            else self._superseded()
        )
        if not self.queue.is_current(event):
            return stale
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
            return stale
        if delivery.error_code == "source_unavailable":
            return Outcome(event.event_id, "skipped", "source_unavailable")
        if delivery.status == "rate_limited":
            return Outcome(event.event_id, "skipped", "skip_cap", delivery_status=delivery.status)
        if not delivery.ok:
            error = f"delivery: {delivery.error_code or delivery.status}: {delivery.error_message or ''}"
            if delivery.error_code in _PERMANENT_DELIVERY_ERRORS:
                return Outcome(
                    event.event_id, "failed", error[:500], delivery_status=delivery.status
                )
            return self._retry_or_fail(event, error)
        return Outcome(
            event.event_id,
            "delivered",
            delivery.error_code or "",
            message_id=delivery.message_id or message_id,
            delivery_status=delivery.status,
        )

    def _trigger(self, event: QueuedEvent) -> Trigger:
        now = self.now_ms()
        return Trigger(
            event_id=event.event_id,
            trigger_type=event.trigger_type,  # type: ignore[arg-type]
            companion_id=event.companion_id,
            user_id=event.user_id,
            agreement_id=agreement_id_for(event.timer_id),
            prompt=event.payload["content"],
            lease_token=event.token,
            conditional=event.trigger_type == "agreement_due"
            and event.payload.get("delivery") == "conditional",
            scheduled_at=datetime.fromtimestamp(event.scheduled_at_ms / 1000, tz=timezone.utc),
            fired_at=datetime.fromtimestamp(now / 1000, tz=timezone.utc),
            is_late=event.is_late,
            topic=event.topic,
        )


# 旧入口保留给已有集成。
CompanionScheduler = CompanionRuntime


def companion_db_path() -> Path:
    from deeptutor.multi_user.paths import get_admin_path_service

    return get_admin_path_service().user_data_dir / "companion" / "companion.sqlite3"


__all__ = ["CompanionRuntime", "CompanionScheduler", "Outcome", "MAX_ATTEMPTS", "companion_db_path"]
