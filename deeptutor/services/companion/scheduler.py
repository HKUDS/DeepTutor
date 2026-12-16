"""扫描和消费独立运行。定时器到期后写入收件箱，Worker 按事件类型调用处理函数。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
import time

from deeptutor.services.companion.events import Event, Target
from deeptutor.services.companion.queue import EventQueue, QueuedEvent, Receipt
from deeptutor.services.companion.store import CompanionStore
from deeptutor.services.companion.timers import TimerService

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
RETRY_DELAYS_MS = (60_000, 5 * 60_000)
TICK_INTERVAL_S = 5.0


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True)
class Outcome:
    event_id: str
    status: str
    detail: str = ""
    message_id: str = ""
    delivery_status: str = ""
    require_current: bool = False


@dataclass(frozen=True)
class Defer:
    not_before_ms: int
    detail: str
    is_late: bool | None = None
    superseded: bool = False


Handler = Callable[[QueuedEvent], Awaitable[Outcome | Defer | None]]


class Scheduler:
    def __init__(
        self,
        store: CompanionStore,
        *,
        now_ms: Callable[[], int] = _now_ms,
        queue: EventQueue | None = None,
    ) -> None:
        self.store = store
        self.now_ms = now_ms
        self.timers = TimerService(store, now_ms=now_ms)
        self.queue = queue if queue is not None else EventQueue(store, now_ms=now_ms)
        self._handlers: dict[str, Handler] = {}
        self.on_tick: Callable[[], Awaitable[None]] | None = None
        self._stopping = asyncio.Event()
        self._scan_wake = asyncio.Event()
        self._worker_wake = asyncio.Event()

    def register(self, event_type: str, handler: Handler) -> None:
        if event_type in self._handlers:
            raise ValueError(f"Duplicate event handler: {event_type}")
        self._handlers[event_type] = handler

    def submit(self, target: Target, event: Event, *, submission_id: str) -> Receipt:
        receipt = self.queue.enqueue(target, event, submission_id=submission_id)
        self.wake_worker()
        return receipt

    async def drain(self, companion_id: str) -> list[Outcome]:
        outcomes: list[Outcome] = []
        while (event := self.queue.claim_next(companion_id)) is not None:
            outcomes.append(await self.execute(event))
        return outcomes

    async def execute(self, event: QueuedEvent, handler: Handler | None = None) -> Outcome:
        """前台可传入绑定实时连接的处理函数。两种入口共用续租和结果确认。"""
        foreground = handler is not None
        async with self.queue.maintain(event):
            if not self.queue.can_start(event):
                if not event.timer_id:
                    return Outcome(event.event_id, "lost_lease")
                return self._commit(event, Outcome(event.event_id, "skipped", "skip_inactive"))
            if handler is None:
                handler = self._handlers.get(event.trigger_type)
            if handler is None:
                return self._commit(event, Outcome(event.event_id, "failed", "unknown_event_type"))
            try:
                result = await handler(event)
            except (asyncio.CancelledError, Exception) as exc:
                outcome = self._commit(event, self._on_error(event, exc))
                if foreground or isinstance(exc, asyncio.CancelledError):
                    raise
                logger.exception("event %s failed", event.event_id)
                return outcome
            return self._commit(event, result)

    def _commit(self, event: QueuedEvent, result: Outcome | Defer | None) -> Outcome:
        if isinstance(result, Defer):
            status = self.queue.defer(
                event,
                result.not_before_ms,
                detail=result.detail,
                is_late=result.is_late,
                superseded=result.superseded,
            )
            return Outcome(event.event_id, status or "lost_lease", result.detail if status else "")
        if result is None:
            result = Outcome(event.event_id, "completed")
        if (
            not isinstance(result, Outcome)
            or result.event_id != event.event_id
            or result.status not in ("completed", "delivered", "skipped", "failed")
        ):
            result = Outcome(event.event_id, "failed", "invalid_handler_outcome")
        if self.queue.finish(
            event,
            result.status,
            detail=result.detail,
            message_id=result.message_id,
            delivery_status=result.delivery_status,
            require_current=result.status == "completed" or result.require_current,
        ):
            return result
        if result.status == "completed":
            return self._commit(event, Outcome(event.event_id, "skipped", "skip_inactive"))
        if result.require_current:
            return self._commit(event, Defer(self.now_ms(), "superseded", superseded=True))
        return Outcome(event.event_id, "lost_lease")

    def _on_error(self, event: QueuedEvent, exc: BaseException) -> Outcome | Defer:
        if isinstance(exc, asyncio.CancelledError):
            return Defer(self.now_ms(), "interrupted")
        if getattr(exc, "retryable", None) is False:
            return Outcome(event.event_id, "failed", str(exc)[:500])
        return self._retry_or_fail(event, f"{type(exc).__name__}: {exc}")

    def _retry_or_fail(self, event: QueuedEvent, error: str) -> Outcome | Defer:
        attempts = max(event.attempts, 1)
        if attempts >= MAX_ATTEMPTS:
            return Outcome(event.event_id, "failed", error[:500])
        delay = RETRY_DELAYS_MS[min(attempts - 1, len(RETRY_DELAYS_MS) - 1)]
        return Defer(self.now_ms() + delay, f"retry: {error[:400]}")

    # ── loop ────────────────────────────────────────────────────────

    def _dispatch(self, running: set[asyncio.Task[Outcome]]) -> None:
        while (event := self.queue.claim_next()) is not None:
            task = asyncio.create_task(self.execute(event))
            running.add(task)
            task.add_done_callback(lambda _: self.wake_worker())

    async def tick(self) -> list[Outcome]:
        self.timers.fire_due()
        outcomes: list[Outcome] = []
        running: set[asyncio.Task[Outcome]] = set()
        try:
            while True:
                self._dispatch(running)
                if not running:
                    if self.on_tick:
                        await self.on_tick()
                    return outcomes
                done, running = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                outcomes.extend(task.result() for task in done)
        finally:
            await self._cancel(running)

    @staticmethod
    async def _cancel(running: set[asyncio.Task[Outcome]]) -> None:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)

    def wake(self) -> None:
        """立即检查定时器和收件箱。"""
        self._scan_wake.set()
        self.wake_worker()

    def wake_worker(self) -> None:
        self._worker_wake.set()

    async def run_scanner(self, *, interval_s: float = TICK_INTERVAL_S) -> None:
        """扫描只负责入队。事务提交后通知本进程的消费端。"""
        while not self._stopping.is_set():
            self._scan_wake.clear()
            try:
                if self.timers.fire_due():
                    self.wake_worker()
            except Exception:
                logger.exception("timer scan failed")
            try:
                await asyncio.wait_for(self._scan_wake.wait(), timeout=interval_s)
            except asyncio.TimeoutError:
                pass

    async def run_worker(self, *, interval_s: float = TICK_INTERVAL_S) -> None:
        """有通知就领取，跨进程写入和遗漏的通知靠定期查库发现。"""
        maintenance: asyncio.Future[None] | None = None
        running: set[asyncio.Task[Outcome]] = set()
        try:
            while not self._stopping.is_set():
                self._worker_wake.clear()
                try:
                    for task in list(running):
                        if task.done():
                            running.remove(task)
                            if not task.cancelled():
                                task.result()
                    self._dispatch(running)
                    if maintenance and maintenance.done():
                        finished, maintenance = maintenance, None
                        if not finished.cancelled():
                            finished.result()
                    if self.on_tick and maintenance is None:
                        maintenance = asyncio.ensure_future(self.on_tick())
                except Exception:
                    logger.exception("event dispatch failed")
                try:
                    await asyncio.wait_for(self._worker_wake.wait(), timeout=interval_s)
                except asyncio.TimeoutError:
                    pass
        finally:
            if maintenance:
                maintenance.cancel()
                await asyncio.gather(maintenance, return_exceptions=True)
            await self._cancel(running)

    async def run_forever(self, *, interval_s: float = TICK_INTERVAL_S) -> None:
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(self.run_scanner(interval_s=interval_s), name="timer-scanner")
                tasks.create_task(self.run_worker(interval_s=interval_s), name="inbox-worker")
        finally:
            # stop 可能在任务首次获得执行机会前就到达。
            self._stopping.clear()

    def stop(self) -> None:
        self._stopping.set()
        self.wake()
