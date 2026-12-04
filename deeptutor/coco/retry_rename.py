"""Rename that survives Windows' short-lived file locks.

Right after a folder is written, Windows Defender or the search indexer may
open its files for a moment; renaming the folder then fails with
``PermissionError`` ("Access is denied"). The lock goes away by itself, so
the rename is retried for a few seconds before giving up.
"""

from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path
import time

DELAYS_SECONDS = (0.1, 0.2, 0.5, 1.0, 1.5, 2.0, 3.0)


def replace_with_retry(
    source: Path,
    target: Path,
    *,
    delays: tuple[float, ...] = DELAYS_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    # Only Windows has these transient locks; elsewhere fail at once.
    for delay in delays if os.name == "nt" else ():
        try:
            source.replace(target)
            return
        except PermissionError:
            sleep(delay)
    source.replace(target)
