"""SQLite persistence for module B (``<admin data>/companion/companion.sqlite3``).

One WAL database for every user, keyed by ``user_id`` / ``companion_id`` (the
scheduler is a single background loop, unlike the per-user content stores).
It holds agreements, the event queue (with each event's stored
:class:`~deeptutor.services.companion.contracts.TurnResult`) and per-companion
scheduling settings. Each call opens a short transaction, so API workers and
the background leader can share the file.
"""

from __future__ import annotations

from collections.abc import Iterator
import contextlib
from pathlib import Path
import sqlite3
import threading

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agreements (
    agreement_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    companion_id TEXT NOT NULL,
    content TEXT NOT NULL,
    kind TEXT NOT NULL,
    schedule_json TEXT NOT NULL,
    status TEXT NOT NULL,
    source TEXT NOT NULL,
    origin_ref TEXT NOT NULL DEFAULT '',
    next_run_at_ms INTEGER,
    last_fired_at_ms INTEGER,
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS agreements_due ON agreements (status, next_run_at_ms);
CREATE INDEX IF NOT EXISTS agreements_user ON agreements (user_id, status);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    companion_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    trigger_type TEXT NOT NULL,
    priority INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    agreement_id TEXT,
    scheduled_at_ms INTEGER NOT NULL,
    not_before_ms INTEGER NOT NULL,
    is_late INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    detail TEXT NOT NULL DEFAULT '',
    turn_content TEXT,
    learning_events_json TEXT NOT NULL DEFAULT '[]',
    message_id TEXT NOT NULL DEFAULT '',
    delivery_status TEXT NOT NULL DEFAULT '',
    created_at_ms INTEGER NOT NULL,
    started_at_ms INTEGER,
    finished_at_ms INTEGER
);
CREATE INDEX IF NOT EXISTS events_queue ON events (companion_id, status, priority, not_before_ms);
CREATE INDEX IF NOT EXISTS events_status ON events (status, not_before_ms);
CREATE TABLE IF NOT EXISTS settings (
    companion_id TEXT PRIMARY KEY,
    paused INTEGER NOT NULL DEFAULT 0,
    quiet_start TEXT NOT NULL DEFAULT '23:00',
    quiet_end TEXT NOT NULL DEFAULT '08:00',
    timezone TEXT NOT NULL DEFAULT '',
    updated_at_ms INTEGER NOT NULL
);
"""


class CompanionStore:
    """Thin transactional wrapper around ``companion.sqlite3``."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(_SCHEMA)
            finally:
                conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @contextlib.contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """One ``BEGIN IMMEDIATE`` transaction; commits on success."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    yield conn
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
            finally:
                conn.close()

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            conn = self._connect()
            try:
                return list(conn.execute(sql, params))
            finally:
                conn.close()


__all__ = ["CompanionStore"]
