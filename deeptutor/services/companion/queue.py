"""The event queue and per-companion settings (F4 scheduling side).

Event lifecycle::

    pending ─claim→ running ─A ok→ turn_done ─C→ delivered
                       │                 └────→ skipped (rate_limited)
                       ├─gate→ skipped / pending (quiet hours: deferred)
                       └─error→ pending (retry) / failed

The stored ``turn_content`` makes the turn idempotent: an event found in
``turn_done`` (or ``running`` with content, after a crash) goes straight to
delivery and A is never asked again.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
import json
import sqlite3
import time
from typing import Any

from deeptutor.services.companion.contracts import CompanionSettings
from deeptutor.services.companion.schedule import parse_hhmm, zone
from deeptutor.services.companion.store import CompanionStore


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True)
class QueuedEvent:
    event_id: str
    companion_id: str
    user_id: str
    kind: str
    trigger_type: str
    priority: int
    prompt: str
    agreement_id: str | None
    scheduled_at_ms: int
    is_late: bool
    status: str
    attempts: int
    turn_content: str | None
    turn_done: bool
    learning_events: list[dict[str, Any]]
    message_id: str


def _row_to_event(row: sqlite3.Row) -> QueuedEvent:
    return QueuedEvent(
        event_id=row["event_id"],
        companion_id=row["companion_id"],
        user_id=row["user_id"],
        kind=row["kind"],
        trigger_type=row["trigger_type"],
        priority=row["priority"],
        prompt=row["prompt"],
        agreement_id=row["agreement_id"],
        scheduled_at_ms=row["scheduled_at_ms"],
        is_late=bool(row["is_late"]),
        status=row["status"],
        attempts=row["attempts"],
        turn_content=row["turn_content"],
        turn_done=row["status"] == "turn_done" or row["detail"] == "turn_done",
        learning_events=json.loads(row["learning_events_json"] or "[]"),
        message_id=row["message_id"],
    )


class EventQueue:
    def __init__(self, store: CompanionStore, *, now_ms: Callable[[], int] = _now_ms) -> None:
        self._store = store
        self._now_ms = now_ms

    # ── reading ─────────────────────────────────────────────────────

    def get(self, event_id: str) -> dict[str, Any] | None:
        rows = self._store.query("SELECT * FROM events WHERE event_id = ?", (event_id,))
        return dict(rows[0]) if rows else None

    def list_for_user(self, user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._store.query(
            "SELECT * FROM events WHERE user_id = ? ORDER BY scheduled_at_ms DESC LIMIT ?",
            (user_id, max(1, min(limit, 500))),
        )
        return [dict(row) for row in rows]

    def companions_with_work(self) -> list[str]:
        rows = self._store.query(
            "SELECT DISTINCT companion_id FROM events WHERE status IN ('pending', 'turn_done')"
            " AND not_before_ms <= ?",
            (self._now_ms(),),
        )
        return [row["companion_id"] for row in rows]

    def next_due_ms(self) -> int | None:
        rows = self._store.query(
            "SELECT MIN(not_before_ms) AS t FROM events WHERE status IN ('pending', 'turn_done')"
        )
        value = rows[0]["t"] if rows else None
        return int(value) if value is not None else None

    def enqueue(
        self,
        *,
        event_id: str,
        companion_id: str,
        user_id: str,
        prompt: str,
        trigger_type: str = "custom",
        scheduled_at_ms: int | None = None,
        priority: int = 10,
        kind: str = "cron",
    ) -> bool:
        """Queue a firing that does not come from an agreement (legacy cron
        jobs, manual tests). ``False`` when ``event_id`` already exists."""
        now = self._now_ms()
        scheduled = scheduled_at_ms or now
        with self._store.tx() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO events (event_id, companion_id, user_id, kind,"
                " trigger_type, priority, prompt, agreement_id, scheduled_at_ms, not_before_ms,"
                " created_at_ms) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
                (
                    event_id,
                    companion_id,
                    user_id,
                    kind,
                    trigger_type,
                    priority,
                    prompt,
                    scheduled,
                    max(now, scheduled),
                    now,
                ),
            )
            return cursor.rowcount == 1

    # ── worker transitions ──────────────────────────────────────────

    def claim_next(self, companion_id: str) -> QueuedEvent | None:
        """Mark the most urgent ready event ``running`` and return it."""
        now = self._now_ms()
        with self._store.tx() as conn:
            row = conn.execute(
                "SELECT * FROM events WHERE companion_id = ? AND status IN ('pending', 'turn_done')"
                " AND not_before_ms <= ? ORDER BY priority, scheduled_at_ms, event_id LIMIT 1",
                (companion_id, now),
            ).fetchone()
            if row is None:
                return None
            turn_done = row["status"] == "turn_done"
            conn.execute(
                "UPDATE events SET status = 'running', attempts = attempts + 1, detail = ?,"
                " started_at_ms = ? WHERE event_id = ?",
                ("turn_done" if turn_done else "", now, row["event_id"]),
            )
            event = _row_to_event(row)
        return QueuedEvent(
            **{
                **event.__dict__,
                "turn_done": turn_done,
                "status": "running",
                "attempts": event.attempts + 1,
            }
        )

    def record_turn(
        self, event_id: str, content: str | None, learning_events: list[dict[str, Any]]
    ) -> None:
        with self._store.tx() as conn:
            conn.execute(
                "UPDATE events SET status = 'turn_done', detail = 'turn_done', turn_content = ?,"
                " learning_events_json = ? WHERE event_id = ?",
                (content, json.dumps(learning_events, ensure_ascii=False), event_id),
            )

    def finish(
        self,
        event_id: str,
        status: str,
        *,
        detail: str = "",
        message_id: str = "",
        delivery_status: str = "",
    ) -> None:
        with self._store.tx() as conn:
            conn.execute(
                "UPDATE events SET status = ?, detail = ?, message_id = ?, delivery_status = ?,"
                " finished_at_ms = ? WHERE event_id = ?",
                (status, detail, message_id, delivery_status, self._now_ms(), event_id),
            )

    def defer(
        self, event_id: str, not_before_ms: int, *, detail: str, is_late: bool | None = None
    ) -> None:
        """Back to ``pending`` (or ``turn_done`` when a turn is stored) later."""
        with self._store.tx() as conn:
            conn.execute(
                "UPDATE events SET status = CASE WHEN detail = 'turn_done' OR turn_content"
                " IS NOT NULL THEN 'turn_done' ELSE 'pending' END, not_before_ms = ?,"
                " is_late = COALESCE(?, is_late), detail = CASE WHEN turn_content IS NOT NULL"
                " THEN 'turn_done' ELSE ? END WHERE event_id = ?",
                (
                    not_before_ms,
                    None if is_late is None else int(is_late),
                    detail,
                    event_id,
                ),
            )

    def requeue_running(self) -> int:
        """Start-up recovery: a crash left these ``running``. Events with a
        stored turn resume at delivery; the rest run again."""
        with self._store.tx() as conn:
            cursor = conn.execute(
                "UPDATE events SET status = CASE WHEN turn_content IS NOT NULL OR detail ="
                " 'turn_done' THEN 'turn_done' ELSE 'pending' END WHERE status = 'running'"
            )
            return cursor.rowcount

    # ── settings ────────────────────────────────────────────────────

    def get_settings(self, companion_id: str) -> CompanionSettings:
        rows = self._store.query("SELECT * FROM settings WHERE companion_id = ?", (companion_id,))
        if not rows:
            return CompanionSettings(companion_id=companion_id)
        row = rows[0]
        return CompanionSettings(
            companion_id=companion_id,
            paused=bool(row["paused"]),
            quiet_start=row["quiet_start"],
            quiet_end=row["quiet_end"],
            timezone=row["timezone"],
        )

    def save_settings(self, settings: CompanionSettings) -> CompanionSettings:
        start_h, start_m = parse_hhmm(settings.quiet_start)
        end_h, end_m = parse_hhmm(settings.quiet_end)
        settings = replace(
            settings,
            quiet_start=f"{start_h:02d}:{start_m:02d}",
            quiet_end=f"{end_h:02d}:{end_m:02d}",
        )
        if settings.timezone:
            zone(settings.timezone)
        with self._store.tx() as conn:
            conn.execute(
                "INSERT INTO settings (companion_id, paused, quiet_start, quiet_end, timezone,"
                " updated_at_ms) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(companion_id) DO UPDATE"
                " SET paused = excluded.paused, quiet_start = excluded.quiet_start,"
                " quiet_end = excluded.quiet_end, timezone = excluded.timezone,"
                " updated_at_ms = excluded.updated_at_ms",
                (
                    settings.companion_id,
                    int(settings.paused),
                    settings.quiet_start,
                    settings.quiet_end,
                    settings.timezone,
                    self._now_ms(),
                ),
            )
        return self.get_settings(settings.companion_id)


__all__ = ["EventQueue", "QueuedEvent"]
