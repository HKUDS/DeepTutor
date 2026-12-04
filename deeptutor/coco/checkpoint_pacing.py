"""When a knowledge-base rebuild should write its resume checkpoint.

Each checkpoint rewrites the whole candidate index, so writing one per source
file makes a rebuild quadratic in the number of files. Writing at most every
``CHECKPOINT_INTERVAL_SECONDS`` (and always after the last file) keeps the
resume point recent while the cost stays linear.
"""

from __future__ import annotations

from collections.abc import Callable
import time

CHECKPOINT_INTERVAL_SECONDS = 30.0


class CheckpointPacer:
    def __init__(
        self,
        interval: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval = CHECKPOINT_INTERVAL_SECONDS if interval is None else interval
        self._clock = clock
        self._last = clock()

    def due(self, *, last: bool) -> bool:
        return last or self._clock() - self._last >= self._interval

    def saved(self) -> None:
        self._last = self._clock()
