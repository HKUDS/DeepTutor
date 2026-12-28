"""Serialize read-modify-write updates of a knowledge base's ``metadata.json``.

Each write is atomic, but updates run both on the event loop and in worker
threads. Without a shared lock, two overlapping updates keep only the later one.
The lock covers one process and must only be held for a short, synchronous update.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import threading

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


@contextmanager
def metadata_update(kb_dir: Path) -> Iterator[None]:
    """Hold from reading ``kb_dir``'s metadata until it has been written back."""
    with _locks_guard:
        lock = _locks.setdefault(os.path.realpath(kb_dir), threading.RLock())
    with lock:
        yield
