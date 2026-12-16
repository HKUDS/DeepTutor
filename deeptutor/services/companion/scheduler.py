"""调度器将到期事件写入队列，再按事件类型调用已注册的处理函数。"""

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


Handler = Callable[[QueuedEvent], Awaitable[Outcome | None]]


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
        self._wake = asyncio.Event()

    def register(self, event_type: str, handler: Handler) -> None:
        if event_type in self._handlers:
            raise ValueError(f"Duplicate event handler: {event_type}")
        self._handlers[event_type] = handler

    def submit(self, target: Target, event: Event, *, submission_id: str) -> Receipt:
        receipt = self.queue.enqueue(target, event, submission_id=submission_id)
        self.wake()
        return receipt

    async def drain(self, companion_id: str) -> list[Outcome]:
        outcomes: list[Outcome] = []
        while (event := self.queue.claim_next(companion_id)) is not None:
            outcomes.append(await self._execute(event))
        return outcomes

    async def _execute(self, event: QueuedEvent) -> Outcome:
        async with self.queue.maintain(event):
            if event.timer_id and not self.queue.can_start(event):
                return self._finish(event, "skipped", "skip_inactive")
            handler = self._handlers.get(event.trigger_type)
            if handler is None:
                return self._finish(event, "failed", "unknown_event_type")
            try:
                result = await handler(event)
                if result is not None:
                    return result
                if self.queue.finish(event, "completed", require_current=True):
                    return Outcome(event.event_id, "completed")
                return self._finish(event, "skipped", "skip_inactive")
            except asyncio.CancelledError:
                self.queue.defer(event, self.now_ms(), detail="interrupted")
                raise
            except Exception as exc:
                logger.exception("event %s failed", event.event_id)
                if getattr(exc, "retryable", None) is False:
                    return self._finish(event, "failed", str(exc)[:500])
                return self._retry_or_fail(event, f"{type(exc).__name__}: {exc}")

    def _finish(self, event: QueuedEvent, status: str, detail: str) -> Outcome:
        if not self.queue.finish(event, status, detail=detail):
            return Outcome(event.event_id, "lost_lease")
        return Outcome(event.event_id, status, detail)

    def _retry_or_fail(self, event: QueuedEvent, error: str) -> Outcome:
        attempts = max(event.attempts, 1)
        if attempts >= MAX_ATTEMPTS:
            return self._finish(event, "failed", error[:500])
        delay = RETRY_DELAYS_MS[min(attempts - 1, len(RETRY_DELAYS_MS) - 1)]
        if not self.queue.defer(event, self.now_ms() + delay, detail=f"retry: {error[:400]}"):
            return Outcome(event.event_id, "lost_lease")
        return Outcome(event.event_id, "pending", f"retry: {error}")

    # ── loop ────────────────────────────────────────────────────────

    def _dispatch(self, running: set[asyncio.Task[Outcome]]) -> None:
        while (event := self.queue.claim_next()) is not None:
            task = asyncio.create_task(self._execute(event))
            running.add(task)
            task.add_done_callback(lambda _: self.wake())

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
        self._wake.set()

    async def run_forever(self, *, interval_s: float = TICK_INTERVAL_S) -> None:
        self._stopping.clear()
        maintenance: asyncio.Future[None] | None = None
        running: set[asyncio.Task[Outcome]] = set()
        try:
            while not self._stopping.is_set():
                self._wake.clear()
                try:
                    for task in list(running):
                        if task.done():
                            running.remove(task)
                            task.result()
                    self.timers.fire_due()
                    self._dispatch(running)
                    if maintenance and maintenance.done():
                        finished, maintenance = maintenance, None
                        finished.result()
                    if self.on_tick and maintenance is None:
                        maintenance = asyncio.ensure_future(self.on_tick())
                except Exception:
                    logger.exception("event dispatch failed")
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=interval_s)
                except asyncio.TimeoutError:
                    pass
        finally:
            if maintenance:
                maintenance.cancel()
                await asyncio.gather(maintenance, return_exceptions=True)
            await self._cancel(running)

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()
