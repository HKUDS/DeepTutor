"""Persistent subagent session ids — continuity across DeepTutor turns.

The backend session/thread id from one consult is remembered (keyed by the chat
session + the connection) so the NEXT turn resumes the SAME local agent session:
the agent keeps the full context of everything DeepTutor — and the user, from
the sidebar — asked it earlier, instead of starting cold each turn. The consult
tool and the sidebar "message the agent directly" endpoint share this registry,
so both talk to one live session per (chat, connection).

Stored per-user under settings; entries for a connection are dropped when it is
disconnected.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
import json
import logging
import os
import threading
from typing import Any
import unicodedata

from deeptutor.services.path_service import get_path_service

logger = logging.getLogger(__name__)

_FILE = "subagent_sessions.json"
_SEP = "::"


@dataclass
class _LockEntry:
    lock: asyncio.Lock
    refs: int = 0


_session_locks: dict[tuple[Any, ...], _LockEntry] = {}
# Short, synchronous, process-local mutex guarding ``_connection_generations``
# and ``subagent_sessions.json`` read-modify-write operations across the event
# loop thread and worker threads (e.g. ``asyncio.to_thread`` KB deletion).
# Never held across ``await`` or backend consultations; lock order is strictly
# outer (``session_lock`` or ``KnowledgeBaseManager.catalog_transaction``) ->
# inner (``_registry_lock``).
_registry_lock = threading.Lock()
# Monotonic per-(storage_path, canonical_connection) lifecycle counters,
# incremented by ``forget_connection`` on both subagent registration and
# deletion. Never reset while older snapshots may still be in flight.
_connection_generations: dict[tuple[str, str], int] = {}
# Process-wide monotonic counter bumped on every ``forget_connection`` call so
# callers can validate ``metadata -> connection_generation`` consistency with a
# single metadata read on the uncontended fast path (seqlock pattern).
_global_lifecycle_epoch: int = 0


def _normalize_connection(connection: str) -> str:
    return unicodedata.normalize("NFC", connection) if connection else ""


def _connection_from_key(key: str) -> str:
    _, sep, conn = key.rpartition(_SEP)
    return _normalize_connection(conn) if sep else ""


def lifecycle_epoch() -> int:
    """Process-wide monotonic counter incremented on every ``forget_connection``."""
    with _registry_lock:
        return _global_lifecycle_epoch


def connection_generation(connection: str) -> int:
    """Current monotonic lifecycle generation for *connection* in the active user scope."""
    conn = _normalize_connection(connection)
    if not conn:
        return 0
    with _registry_lock:
        return _connection_generations.get((os.fspath(_path()), conn), 0)


def session_key(chat_session_id: str, connection: str) -> str:
    """The registry key for one (chat session, connection) pair."""
    return f"{chat_session_id}{_SEP}{connection}"


def _path():
    return get_path_service().get_settings_file(_FILE)


def _load() -> dict[str, Any]:
    path = _path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        logger.warning("failed to read %s; ignoring", path, exc_info=True)
        return {}


def _save(data: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_session(key: str, *, expected_connection_id: str | None = None) -> str | None:
    """The remembered backend session id for *key*, or None.

    When *expected_connection_id* is provided, an entry whose stored
    ``connection_id`` does not match (including legacy un-stamped entries when
    an explicit non-empty id is expected, or stamped entries when ``""`` is
    expected) is ignored and ``None`` is returned.
    """
    with _registry_lock:
        entry = _load().get(key)
    if not isinstance(entry, dict) or not entry.get("session_id"):
        return None
    if expected_connection_id is not None:
        stored_id = str(entry.get("connection_id") or "")
        if stored_id != expected_connection_id:
            return None
    return str(entry["session_id"])


def get_session_for_connection(key: str, connection_id: str) -> str | None:
    """Read *key* enforcing *connection_id* (including ``""`` for legacy entries).

    Falls back to a 1-arg ``get_session(key)`` call only when ``connection_id``
    is empty and a test has monkeypatched ``get_session`` with a 1-arg callable.
    """
    try:
        return get_session(key, expected_connection_id=connection_id)
    except TypeError:
        if connection_id:
            raise
        return get_session(key)


def remember_session(
    key: str,
    session_id: str,
    *,
    kind: str = "",
    cwd: str = "",
    connection: str = "",
    expected_generation: int | None = None,
    connection_id: str = "",
) -> bool:
    """Persist the backend session id so the next turn resumes the same session.

    When *expected_generation* is supplied, the write is skipped (returning
    ``False``) if the connection has been forgotten since that generation was
    captured.
    """
    if not session_id:
        return False
    with _registry_lock:
        if expected_generation is not None:
            conn = _normalize_connection(connection) or _connection_from_key(key)
            if (
                conn
                and _connection_generations.get((os.fspath(_path()), conn), 0)
                != expected_generation
            ):
                return False
        data = _load()
        entry: dict[str, Any] = {"session_id": session_id, "kind": kind, "cwd": cwd}
        if connection_id:
            entry["connection_id"] = connection_id
        data[key] = entry
        _save(data)
        return True


def forget_connection(connection: str) -> None:
    """Drop every remembered session for a connection and advance its generation."""
    global _global_lifecycle_epoch
    conn = _normalize_connection(connection)
    if not conn:
        return
    with _registry_lock:
        _global_lifecycle_epoch += 1
        gen_key = (os.fspath(_path()), conn)
        _connection_generations[gen_key] = _connection_generations.get(gen_key, 0) + 1
        data = _load()
        suffixes = (
            (f"{_SEP}{conn}",) if conn == connection else (f"{_SEP}{conn}", f"{_SEP}{connection}")
        )
        stale = [k for k in data if k.endswith(suffixes)]
        for key in stale:
            data.pop(key, None)
        if stale:
            _save(data)


@asynccontextmanager
async def session_lock(
    key: str,
    *,
    fallback_token: int | None = None,
) -> AsyncIterator[None]:
    """Serialize consultations sharing a session key within the current event loop.

    Locks are sharded by ``(event_loop, storage_path, key)`` so independent
    sessions and user scopes remain concurrent. Callers without a persisted
    ``key`` (such as sessionless turns sharing an in-memory turn state) may
    supply ``fallback_token`` to serialize within that scope instead.

    Note: ``session_lock``, ``_registry_lock``, and ``_connection_generations``
    are process-local; they do not coordinate across separate OS processes
    (e.g. ``backend_workers > 1`` or concurrent CLI/API processes).
    """
    loop_id = id(asyncio.get_running_loop())
    if key:
        lock_key: tuple[Any, ...] = (loop_id, "session", os.fspath(_path()), key)
    elif fallback_token is not None:
        lock_key = (loop_id, "turn", fallback_token)
    else:
        yield
        return

    entry = _session_locks.get(lock_key)
    if entry is None:
        entry = _LockEntry(asyncio.Lock())
        _session_locks[lock_key] = entry
    entry.refs += 1
    try:
        async with entry.lock:
            yield
    finally:
        entry.refs -= 1
        if entry.refs == 0 and _session_locks.get(lock_key) is entry:
            _session_locks.pop(lock_key, None)


__all__ = [
    "session_key",
    "session_lock",
    "lifecycle_epoch",
    "connection_generation",
    "get_session",
    "get_session_for_connection",
    "remember_session",
    "forget_connection",
]
