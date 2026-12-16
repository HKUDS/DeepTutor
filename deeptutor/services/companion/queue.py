"""持久化事件、按主题领取和续租。处理函数在写事务外执行。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager, nullcontext, suppress
from dataclasses import dataclass
import hashlib
import json
import sqlite3
import time
from typing import Any
import uuid

from deeptutor.services.companion.events import Event, Target, insert_event
from deeptutor.services.companion.store import CompanionStore

LEASE_MS = 60_000
MAX_ACTIVE = 8
MAX_TASKS = 6
MAX_TASKS_PER_USER = 2


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True)
class Receipt:
    event_id: str
    version: int
    created: bool


@dataclass(frozen=True)
class QueuedEvent:
    event_id: str
    companion_id: str
    user_id: str
    kind: str
    trigger_type: str
    priority: int
    prompt: str
    timer_id: str | None
    scheduled_at_ms: int
    is_late: bool
    status: str
    attempts: int
    turn_content: str | None
    turn_done: bool
    message_id: str
    timer_revision: int
    token: str
    topic: str
    lane_key: str
    version: int
    channel: str
    session_key: str
    payload: dict[str, Any]
    projection: list[dict[str, Any]]

    @property
    def target(self) -> Target:
        return Target(self.user_id, self.companion_id, self.topic)


def _row_to_event(row: sqlite3.Row) -> QueuedEvent:
    return QueuedEvent(
        event_id=row["event_id"],
        companion_id=row["companion_id"],
        user_id=row["user_id"],
        kind=row["kind"],
        trigger_type=row["trigger_type"],
        priority=row["priority"],
        prompt=row["prompt"],
        timer_id=row["timer_id"],
        scheduled_at_ms=row["scheduled_at_ms"],
        is_late=bool(row["is_late"]),
        status=row["status"],
        attempts=row["attempts"],
        turn_content=row["turn_content"],
        turn_done=row["status"] == "turn_done" or row["detail"] == "turn_done",
        message_id=row["message_id"],
        timer_revision=row["timer_revision"],
        token=row["lease_token"],
        topic=row["topic"],
        lane_key=row["lane_key"],
        version=row["input_version"],
        channel=row["channel"],
        session_key=row["session_key"],
        payload=json.loads(row["payload_json"]),
        projection=json.loads(row["projection_json"]),
    )


class EventQueue:
    def __init__(self, store: CompanionStore, *, now_ms: Callable[[], int] = _now_ms) -> None:
        self._store = store
        self._now_ms = now_ms

    def enqueue(self, target: Target, event: Event, *, submission_id: str) -> Receipt:
        """立即入队。相同来源重发时返回第一次的收件记录。"""
        if not submission_id.strip() or len(submission_id) > 256:
            raise ValueError("Invalid submission ID")
        key = json.dumps([target.user_id, target.agent_id, target.topic, event.type, submission_id])
        event_id = "event:" + hashlib.sha256(key.encode()).hexdigest()
        now = self._now_ms()
        with self._store.tx() as conn:
            created = insert_event(
                conn, target, event, event_id=event_id, scheduled_at_ms=now, now_ms=now
            )
            if not created:
                row = conn.execute(
                    "SELECT payload_json FROM events WHERE event_id=?", (event_id,)
                ).fetchone()
                if json.loads(row[0]) != event.payload:
                    raise ValueError("Submission ID already used for a different event")
        return Receipt(event_id, 0, created)

    # ── reading ─────────────────────────────────────────────────────

    @staticmethod
    def _public_row(row: dict[str, Any]) -> dict[str, Any]:
        return row

    def get(self, event_id: str) -> dict[str, Any] | None:
        rows = self._store.query("SELECT * FROM events WHERE event_id = ?", (event_id,))
        return self._public_row(dict(rows[0])) if rows else None

    def list_for_user(self, user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._store.query(
            "SELECT * FROM events WHERE user_id = ? ORDER BY scheduled_at_ms DESC,rowid DESC LIMIT ?",
            (user_id, max(1, min(limit, 500))),
        )
        internal = {"lease_token", "payload_json", "projection_json"}
        return [
            {k: v for k, v in self._public_row(dict(row)).items() if k not in internal}
            for row in rows
        ]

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

    # ── worker transitions ──────────────────────────────────────────

    def claim_next(
        self, companion_id: str | None = None, *, event_id: str | None = None
    ) -> QueuedEvent | None:
        """在同一写事务中回收过期执行、选择队首、记录执行权与输入版本。

        在线请求自行领取以保留本地输出流。后台调度器接手失联请求时仍遵守队首顺序。
        """
        with self._store.tx() as conn:
            now = self._now_ms()
            self._recover(conn, now)
            if (
                conn.execute("SELECT count(*) FROM events WHERE status='running'").fetchone()[0]
                >= MAX_ACTIVE
            ):
                return None
            row = conn.execute(
                "SELECT e.* FROM events e WHERE e.status IN ('pending','turn_done')"
                " AND e.not_before_ms<=:now AND (:companion IS NULL OR e.companion_id=:companion)"
                " AND (:event IS NULL OR e.event_id=:event)"
                " AND (e.reserved_until_ms<=:now OR e.event_id=:event)"
                # 容量检查与领取共用写事务，满额的用户不阻塞其他人。
                " AND (e.lane_key NOT GLOB 'task:*' OR ("
                " (SELECT count(*) FROM events WHERE status='running' AND lane_key GLOB 'task:*') < :tasks"
                " AND (SELECT count(*) FROM events WHERE status='running' AND lane_key GLOB 'task:*'"
                " AND user_id=e.user_id) < :per_user))"
                " AND NOT EXISTS (SELECT 1 FROM events a WHERE a.user_id=e.user_id"
                " AND a.companion_id=e.companion_id AND a.lane_key=e.lane_key"
                " AND (a.status='running' OR (a.kind='user_message' AND a.status IN ('pending','turn_done')"
                " AND (e.kind!='user_message' OR a.input_version<e.input_version))))"
                " ORDER BY e.priority, e.scheduled_at_ms, e.input_version, e.rowid LIMIT 1",
                {
                    "now": now,
                    "companion": companion_id,
                    "event": event_id,
                    "tasks": MAX_TASKS,
                    "per_user": MAX_TASKS_PER_USER,
                },
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE events SET status='running', attempts=attempts+1, started_at_ms=?,"
                " lease_token=?,lease_until_ms=?,reserved_until_ms=0,"
                " detail=CASE WHEN status='turn_done' THEN 'turn_done' ELSE '' END,"
                " input_version=CASE WHEN kind='user_message' THEN input_version ELSE COALESCE("
                " (SELECT version FROM topic_versions WHERE user_id=events.user_id"
                " AND companion_id=events.companion_id AND topic=events.topic),0) END"
                " WHERE event_id=?",
                (now, uuid.uuid4().hex, now + LEASE_MS, row["event_id"]),
            )
            return _row_to_event(
                conn.execute("SELECT * FROM events WHERE event_id=?", (row["event_id"],)).fetchone()
            )

    @staticmethod
    def _owns(event: QueuedEvent, now: int) -> tuple:
        return event.event_id, event.token, now

    @staticmethod
    def _current_event(conn: sqlite3.Connection, event_id: str) -> sqlite3.Row | None:
        """取消或改期后，已入队的旧事件随即失效。"""
        return conn.execute(
            """SELECT trigger_type, status, lease_token, lease_until_ms FROM events
               WHERE event_id=? AND (timer_id IS NULL OR EXISTS (
                   SELECT 1 FROM timers t WHERE t.timer_id=events.timer_id
                   AND t.user_id=events.user_id AND t.companion_id=events.companion_id
                   AND t.topic=events.topic AND t.event_type=events.trigger_type
                   AND t.status IN ('active','done') AND t.revision=events.timer_revision
               ))""",
            (event_id,),
        ).fetchone()

    def can_start(self, event: QueuedEvent) -> bool:
        with self._store.tx(write=False) as conn:
            return self.owns_current(conn, event, check_input=False)

    def is_current(self, event: QueuedEvent) -> bool:
        with self._store.tx(write=False) as conn:
            return self.owns_current(conn, event)

    def renew(self, event: QueuedEvent) -> bool:
        with self._store.tx() as conn:
            now = self._now_ms()
            return bool(
                conn.execute(
                    "UPDATE events SET lease_until_ms=? WHERE event_id=? AND lease_token=? AND lease_until_ms>? AND status='running'",
                    (now + LEASE_MS, *self._owns(event, now)),
                ).rowcount
            )

    @asynccontextmanager
    async def maintain(self, event: QueuedEvent):
        """续约只延长当前持有者的有效期。"""

        async def heartbeat():
            while True:
                await asyncio.sleep(LEASE_MS / 3000)
                if not self.renew(event):
                    return

        task = asyncio.create_task(heartbeat())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    def owns_current(
        self, conn: sqlite3.Connection, event: QueuedEvent, *, check_input: bool = True
    ) -> bool:
        row = self._current_event(conn, event.event_id)
        now = self._now_ms()
        if (
            row is None
            or row["status"] != "running"
            or row["lease_token"] != event.token
            or row["lease_until_ms"] <= now
        ):
            return False
        return not check_input or self._allows_commit(
            conn, event.event_id, row["trigger_type"], now
        )

    def _allows_commit(
        self, conn: sqlite3.Connection, event_id: str, trigger_type: str, now: int
    ) -> bool:
        """子类可在提交事务内核对输入版本与授权。"""
        return True

    def finish(
        self,
        event: QueuedEvent,
        status: str,
        *,
        detail: str = "",
        message_id: str = "",
        delivery_status: str = "",
        require_current: bool = False,
        conn: sqlite3.Connection | None = None,
    ) -> bool:
        with nullcontext(conn) if conn is not None else self._store.tx() as conn:
            if require_current and not self.owns_current(conn, event):
                return False
            now = self._now_ms()
            changed = conn.execute(
                "UPDATE events SET status=?,detail=?,message_id=?,delivery_status=?,finished_at_ms=?,"
                " lease_token='',lease_until_ms=0,projection_json=CASE WHEN ?='delivered' THEN '[]' ELSE projection_json END WHERE "
                "event_id=? AND lease_token=? AND lease_until_ms>? AND status='running'",
                (status, detail, message_id, delivery_status, now, status, *self._owns(event, now)),
            ).rowcount
            if changed and event.kind == "user_message":
                conn.execute(
                    "UPDATE events SET status=?,detail=?,finished_at_ms=? WHERE parent_id=? AND status='steering'",
                    (status, "steered" if status == "delivered" else detail, now, event.event_id),
                )
            return bool(changed)

    def defer(
        self,
        event: QueuedEvent,
        not_before_ms: int,
        *,
        detail: str,
        is_late: bool | None = None,
        superseded: bool = False,
    ) -> str | None:
        """返回本次写入的状态。已保存结果的事件只需继续交付。"""
        with self._store.tx() as conn:
            updated = conn.execute(
                "UPDATE events SET status=CASE WHEN detail='turn_done' THEN 'turn_done' ELSE 'pending' END,"
                " not_before_ms=?,is_late=COALESCE(?,is_late),"
                " detail=CASE WHEN detail='turn_done' THEN detail ELSE ? END,"
                " attempts=attempts-?, lease_token='',lease_until_ms=0 WHERE event_id=? AND lease_token=? AND lease_until_ms>? AND status='running'",
                (
                    not_before_ms,
                    is_late,
                    detail,
                    int(superseded),
                    *self._owns(event, self._now_ms()),
                ),
            )
            if not updated.rowcount:
                return None
            return conn.execute(
                "SELECT status FROM events WHERE event_id=?", (event.event_id,)
            ).fetchone()["status"]

    def _recover(self, conn: sqlite3.Connection, now: int) -> int:
        failed = conn.execute(
            "UPDATE events SET status='failed', detail='effects_unknown', finished_at_ms=?,"
            " lease_token='',lease_until_ms=0 WHERE status='running' AND lease_until_ms<=?"
            " AND effects_started=1 AND detail!='turn_done'",
            (now, now),
        ).rowcount
        if failed:
            conn.execute(
                "UPDATE events SET status='failed',detail='effects_unknown',finished_at_ms=?"
                " WHERE status='steering' AND parent_id IN (SELECT event_id FROM events WHERE detail='effects_unknown')",
                (now,),
            )
        conn.execute(
            "UPDATE events SET status='pending',parent_id='' WHERE status='steering'"
            " AND parent_id IN (SELECT event_id FROM events WHERE status='running' AND lease_until_ms<=?"
            " AND detail!='turn_done')",
            (now,),
        )
        return (
            failed
            + conn.execute(
                "UPDATE events SET status=CASE WHEN turn_content IS NOT NULL OR detail='turn_done'"
                " THEN 'turn_done' ELSE 'pending' END, lease_token='',lease_until_ms=0"
                " WHERE status='running' AND lease_until_ms<=?",
                (now,),
            ).rowcount
        )

    def requeue_running(self) -> int:
        with self._store.tx() as conn:
            return self._recover(conn, self._now_ms())


__all__ = ["EventQueue", "QueuedEvent", "Receipt"]
