"""Durable record of the Matrix threads a Partner takes part in.

Kept outside ``deeptutor.partners.channels`` because every module in that
package is discovered as a channel, and free of ``nio`` so it stays importable
without the Matrix extra.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
from pathlib import Path

from loguru import logger

from deeptutor.services.file_io import atomic_write_json, read_text

#: Oldest threads are dropped past this point; a dropped thread needs a new
#: mention before the Partner answers in it again.
MAX_JOINED_THREADS = 2000


def thread_session_key(room_id: str, root_event_id: str) -> str:
    """Session key shared by everyone in one thread of one room.

    The root is hashed because the session store folds ``/`` and ``:`` to
    ``_`` in file names, and event ids may hold up to 255 bytes, including
    ``/`` in old room versions.
    """
    digest = hashlib.sha256(f"{room_id}\n{root_event_id}".encode()).hexdigest()[:32]
    return f"matrix:thread:{digest}"


class JoinedThreads:
    """Bounded, least-recently-used set of ``(room, thread root)`` pairs."""

    def __init__(self, path: Path, *, limit: int = MAX_JOINED_THREADS) -> None:
        self._path = path
        self._limit = limit
        self._threads: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._load()

    def __contains__(self, thread: tuple[str, str]) -> bool:
        return thread in self._threads

    def join(self, room_id: str, root_event_id: str) -> None:
        """Remember a thread, or mark a remembered one as recently used."""
        thread = (room_id, root_event_id)
        known = thread in self._threads
        self._threads[thread] = None
        self._threads.move_to_end(thread)
        if known:
            # Recency alone is not worth a disk write per message; it is saved
            # together with the next change.
            return
        while len(self._threads) > self._limit:
            self._threads.popitem(last=False)
        self._save()

    def forget(self, room_id: str, root_event_id: str) -> None:
        thread = (room_id, root_event_id)
        if thread in self._threads:
            del self._threads[thread]
            self._save()

    def _load(self) -> None:
        try:
            payload = json.loads(read_text(self._path))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            logger.warning("Matrix thread state could not be read: {}", exc)
            return
        entries = payload.get("threads") if isinstance(payload, dict) else None
        if not isinstance(entries, list):
            logger.warning("Matrix thread state has an unexpected format; ignoring it")
            return
        for entry in entries[-self._limit :]:
            if (
                isinstance(entry, list)
                and len(entry) == 2
                and all(isinstance(value, str) and value for value in entry)
            ):
                self._threads[(entry[0], entry[1])] = None

    def _save(self) -> None:
        try:
            atomic_write_json(self._path, {"threads": [list(thread) for thread in self._threads]})
        except OSError as exc:
            # The thread keeps working until the next restart.
            logger.warning("Matrix thread state could not be saved: {}", exc)


__all__ = ["MAX_JOINED_THREADS", "JoinedThreads", "thread_session_key"]
