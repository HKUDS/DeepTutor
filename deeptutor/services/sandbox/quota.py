"""
Per-user execution quotas.

Cheap in-process guards against a runaway or abusive session:

* a per-user concurrency cap — no more than N executions in flight at once;
* an optional process-wide concurrency cap — no more than K executions in
  flight across all users in this process;
* a sliding 60-second rate cap — no more than M executions started per
  minute per user.

In-process is sufficient for the single-container deployment; a multi-replica
deployment would move these to a shared store. Quotas are keyed by user id so
one user cannot starve another.
"""

from __future__ import annotations

from collections import OrderedDict, deque
import time

_WINDOW_SECONDS = 60.0


class QuotaExceeded(Exception):
    """Raised when a user is over their concurrency or rate quota."""


class UserExecQuota:
    def __init__(
        self,
        *,
        max_concurrent: int,
        max_per_minute: int,
        max_total_concurrent: int | None = None,
    ) -> None:
        self._max_concurrent = max(1, max_concurrent)
        self._max_per_minute = max(1, max_per_minute)
        self._max_total_concurrent = (
            None if max_total_concurrent is None else max(1, max_total_concurrent)
        )
        self._active_by_user: dict[str, int] = {}
        self._active_total: int = 0
        self._recent: OrderedDict[str, deque[float]] = OrderedDict()
        self._saw_explicit_now: bool = False

    def _evict_expired_recent(self, now: float) -> None:
        cutoff = now - _WINDOW_SECONDS
        while self._recent:
            _, oldest_window = next(iter(self._recent.items()))
            if oldest_window and oldest_window[-1] >= cutoff:
                break
            self._recent.popitem(last=False)

    def _prune_user_window(self, user_id: str, now: float) -> deque[float] | None:
        window = self._recent.get(user_id)
        if window is None:
            return None
        cutoff = now - _WINDOW_SECONDS
        while window and window[0] < cutoff:
            window.popleft()
        if not window:
            self._recent.pop(user_id, None)
            return None
        return window

    def _release(self, user_id: str, *, uses_monotonic: bool) -> None:
        remaining = self._active_by_user.get(user_id, 0) - 1
        if remaining <= 0:
            self._active_by_user.pop(user_id, None)
        else:
            self._active_by_user[user_id] = remaining
        self._active_total = max(0, self._active_total - 1)
        if uses_monotonic and not self._saw_explicit_now:
            self._evict_expired_recent(time.monotonic())

    class _Lease:
        __slots__ = ("_quota", "_user_id", "_uses_monotonic", "_released")

        def __init__(
            self,
            quota: "UserExecQuota",
            user_id: str,
            *,
            uses_monotonic: bool,
        ) -> None:
            self._quota = quota
            self._user_id = user_id
            self._uses_monotonic = uses_monotonic
            self._released = False

        def release(self) -> None:
            if self._released:
                return
            self._released = True
            self._quota._release(self._user_id, uses_monotonic=self._uses_monotonic)

        async def __aenter__(self) -> "UserExecQuota._Lease":
            if self._released:
                raise RuntimeError("quota lease already released")
            return self

        async def __aexit__(self, *exc: object) -> None:
            self.release()

    async def acquire(self, user_id: str, *, now: float | None = None) -> "_Lease":
        """Reserve a slot for *user_id*; raise :class:`QuotaExceeded` if over.

        Use as an async context manager so the concurrency slot is always
        released::

            async with await quota.acquire(uid):
                ...

        When supplied explicitly (e.g. in deterministic tests), *now* must be
        monotonically non-decreasing on a single clock domain so idle rate
        windows are evicted accurately.
        """
        if now is None:
            uses_monotonic = True
            now = time.monotonic()
        else:
            uses_monotonic = False
            self._saw_explicit_now = True

        self._evict_expired_recent(now)

        user_active = self._active_by_user.get(user_id, 0)
        if user_active >= self._max_concurrent:
            raise QuotaExceeded(f"too many concurrent executions (max {self._max_concurrent})")

        if (
            self._max_total_concurrent is not None
            and self._active_total >= self._max_total_concurrent
        ):
            raise QuotaExceeded(
                f"too many concurrent sandbox executions globally "
                f"(max {self._max_total_concurrent})"
            )

        window = self._prune_user_window(user_id, now)
        if window is not None and len(window) >= self._max_per_minute:
            raise QuotaExceeded(f"execution rate limit reached ({self._max_per_minute}/min)")

        if window is None:
            window = deque()
            self._recent[user_id] = window
        window.append(now)
        self._recent.move_to_end(user_id)

        self._active_by_user[user_id] = user_active + 1
        self._active_total += 1
        return UserExecQuota._Lease(self, user_id, uses_monotonic=uses_monotonic)


__all__ = ["QuotaExceeded", "UserExecQuota"]
