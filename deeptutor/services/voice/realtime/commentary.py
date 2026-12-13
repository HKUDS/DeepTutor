"""Coalescing, speaker-idle-gated commentary queue for realtime voice adapters."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
import time


@dataclass(slots=True)
class CommentaryItem:
    """Single queued narration / feedback prompt waiting for a natural speaking gap."""

    key: str
    text: str
    priority: int = 0
    created_ts: float = field(default_factory=time.monotonic)
    grace_s: float = 0.25
    require_silence_since: float | None = None
    consume_budget: bool = True


class CommentaryQueue:
    """Coalesces background updates and delivers them only when the speaker is idle.

    Inspired by OpenAI's ``session.commentary.append``:
    - Rapid updates with the same ``key`` (e.g. slider drags) overwrite earlier stale values.
    - Waits for ``grace_s`` + ``not is_busy()`` before triggering a spoken turn.
    - Items with ``require_silence_since`` are silently dropped if the model already spoke.
    - If the learner starts speaking before delivery, pending items downgrade to silent
      context (``deliver_silent``) so the AI never talks over the learner.
    """

    def __init__(
        self,
        *,
        is_busy: Callable[[], bool],
        deliver_spoken: Callable[[str], Awaitable[None]],
        deliver_silent: Callable[[str], Awaitable[None]] | None = None,
        max_wait_s: float = 12.0,
        max_auto_flushes_per_user_turn: int = 2,
    ) -> None:
        self._is_busy = is_busy
        self._deliver_spoken = deliver_spoken
        self._deliver_silent = deliver_silent
        self.max_wait_s = max_wait_s
        self.max_auto_flushes_per_user_turn = max_auto_flushes_per_user_turn

        self._items: OrderedDict[str, CommentaryItem] = OrderedDict()
        self._drain_task: asyncio.Task[None] | None = None
        self._closed = False
        self.last_model_output_ts: float = 0.0
        self.last_user_speech_ts: float = 0.0
        self._auto_flushes_since_user: int = 0

    @property
    def pending_count(self) -> int:
        return len(self._items)

    def mark_model_output(self) -> None:
        self.last_model_output_ts = time.monotonic()

    def mark_user_speech(self) -> list[CommentaryItem]:
        """Record learner speech, cancel pending spoken flush, and return drained items."""
        self.last_user_speech_ts = time.monotonic()
        self._auto_flushes_since_user = 0
        self._cancel_drain()
        if not self._items:
            return []
        drained = list(self._items.values())
        self._items.clear()
        return drained

    async def on_user_speech(self) -> None:
        """Downgrade any queued commentary to silent context when learner speaks first."""
        drained = self.mark_user_speech()
        if not drained or self._deliver_silent is None or self._closed:
            return
        # Only forward items that aren't pure "you forgot to speak" nudges
        contextual = [it.text for it in drained if it.require_silence_since is None]
        if contextual:
            with suppress(Exception):
                await self._deliver_silent("\n".join(contextual[:2]))

    def reset_user_turn(self) -> None:
        """Reset auto-flush budget on explicit user text/barge-in."""
        self.last_user_speech_ts = time.monotonic()
        self._auto_flushes_since_user = 0
        self._cancel_drain()
        self._items.clear()

    def enqueue(
        self,
        key: str,
        text: str,
        *,
        priority: int = 0,
        grace_s: float = 0.25,
        require_silence_since: float | None = None,
        consume_budget: bool = True,
    ) -> None:
        if self._closed or not text.strip():
            return
        clean_key = str(key or "default").strip() or "default"
        # Move to end on update so most recent coalesced value is preserved
        if clean_key in self._items:
            del self._items[clean_key]
        self._items[clean_key] = CommentaryItem(
            key=clean_key,
            text=text.strip(),
            priority=priority,
            grace_s=max(0.02, float(grace_s)),
            require_silence_since=require_silence_since,
            consume_budget=consume_budget,
        )
        self._ensure_drain()

    def _cancel_drain(self) -> None:
        if self._drain_task is not None and not self._drain_task.done():
            self._drain_task.cancel()
        self._drain_task = None

    def _ensure_drain(self) -> None:
        if self._drain_task is not None and not self._drain_task.done():
            return
        self._drain_task = asyncio.create_task(self._drain_loop())

    async def _drain_loop(self) -> None:
        try:
            while not self._closed and self._items:
                # Wait for the earliest item's grace window to elapse
                now = time.monotonic()
                soonest_ready = min(it.created_ts + it.grace_s for it in self._items.values())
                wait_s = soonest_ready - now
                if wait_s > 0:
                    await asyncio.sleep(wait_s)

                if self._closed or not self._items:
                    return

                # Prune items superseded by learner speech or natural model narration
                to_drop: list[str] = []
                for k, it in self._items.items():
                    if self.last_user_speech_ts > it.created_ts:
                        to_drop.append(k)
                        continue
                    if (
                        it.require_silence_since is not None
                        and self.last_model_output_ts > it.require_silence_since
                    ):
                        to_drop.append(k)
                for k in to_drop:
                    self._items.pop(k, None)
                if not self._items:
                    return

                # Wait while speaker is busy (up to max_wait_s from oldest item)
                oldest_ts = min(it.created_ts for it in self._items.values())
                if self._is_busy():
                    if time.monotonic() - oldest_ts > self.max_wait_s:
                        self._items.clear()
                        return
                    await asyncio.sleep(0.2)
                    continue

                # Re-check silence condition after waiting for speaker idle
                now = time.monotonic()
                ready_items: list[CommentaryItem] = []
                for k in list(self._items.keys()):
                    it = self._items[k]
                    if self.last_user_speech_ts > it.created_ts:
                        self._items.pop(k, None)
                        continue
                    if (
                        it.require_silence_since is not None
                        and self.last_model_output_ts > it.require_silence_since
                    ):
                        self._items.pop(k, None)
                        continue
                    if now >= it.created_ts + it.grace_s:
                        ready_items.append(self._items.pop(k))

                if not ready_items:
                    await asyncio.sleep(0.05)
                    continue

                needs_budget = any(it.consume_budget for it in ready_items)
                if (
                    needs_budget
                    and self._auto_flushes_since_user >= self.max_auto_flushes_per_user_turn
                ):
                    return

                ready_items.sort(key=lambda x: (-x.priority, x.created_ts))
                combined = "\n".join(it.text for it in ready_items[:2])
                if needs_budget:
                    self._auto_flushes_since_user += 1
                await self._deliver_spoken(combined)
                return
        except asyncio.CancelledError:
            return

    async def close(self) -> None:
        self._closed = True
        self._items.clear()
        task = self._drain_task
        self._drain_task = None
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task


__all__ = ["CommentaryItem", "CommentaryQueue"]
