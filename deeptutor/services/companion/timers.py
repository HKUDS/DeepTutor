"""Timer 只把事件按时间规则写入收件箱。推进日程和记录本次触发共用事务。"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import asdict, dataclass
import json
import sqlite3
from typing import Literal
import uuid

from deeptutor.services.companion.events import Event, Target, insert_event
from deeptutor.services.companion.schedule import Schedule, latest_run_at_or_before, next_run_at_ms
from deeptutor.services.companion.store import CompanionStore

DEFAULT_GRACE_MS = 2 * 60 * 60 * 1000
DEFAULT_LATE_AFTER_MS = 5 * 60 * 1000


def encode_schedule(schedule: Schedule) -> str:
    data = asdict(schedule)
    data["weekdays"] = sorted(set(schedule.weekdays))
    return json.dumps(data, sort_keys=True)


@dataclass(frozen=True)
class Timer:
    timer_id: str
    target: Target
    schedule: Schedule
    event: Event
    next_fire_at_ms: int | None
    last_fired_at_ms: int | None
    status: Literal["active", "paused", "done", "deleted"]
    revision: int
    created_at_ms: int
    origin_ref: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Timer:
        data = json.loads(row["schedule_json"])
        data["weekdays"] = tuple(data.get("weekdays") or ())
        return cls(
            timer_id=row["timer_id"],
            target=Target(row["user_id"], row["companion_id"], row["topic"]),
            schedule=Schedule(**data),
            event=Event(row["event_type"], json.loads(row["payload_json"])),
            next_fire_at_ms=row["next_fire_at_ms"],
            last_fired_at_ms=row["last_fired_at_ms"],
            status=row["status"],
            revision=row["revision"],
            created_at_ms=row["created_at_ms"],
            origin_ref=row["origin_ref"],
        )

    def occurrence_id(self, scheduled_at_ms: int) -> str:
        return f"{self.timer_id}:{scheduled_at_ms}"


class TimerService:
    def __init__(
        self,
        store: CompanionStore,
        *,
        now_ms: Callable[[], int],
        grace_ms: int = DEFAULT_GRACE_MS,
        late_after_ms: int = DEFAULT_LATE_AFTER_MS,
    ):
        self.store = store
        self.now_ms = now_ms
        self.grace_ms = grace_ms
        self.late_after_ms = late_after_ms

    def create(self, target: Target, schedule: Schedule, event: Event) -> Timer:
        with self.store.tx() as conn:
            return self.insert(conn, target, schedule, event, timer_id=f"timer:{uuid.uuid4().hex}")

    def insert(
        self,
        conn: sqlite3.Connection,
        target: Target,
        schedule: Schedule,
        event: Event,
        *,
        timer_id: str,
        origin_ref: str = "",
        created_at_ms: int | None = None,
    ) -> Timer:
        """补录时从原始创建时间推算首个时刻，错过的触发仍由扫描器统一处理。"""
        now = self.now_ms()
        created = now if created_at_ms is None else created_at_ms
        due = next_run_at_ms(schedule, created)
        if due is None:
            raise ValueError("the time has already passed")
        conn.execute(
            "INSERT INTO timers(timer_id,user_id,companion_id,topic,event_type,payload_json,"
            " schedule_json,status,next_fire_at_ms,origin_ref,created_at_ms,updated_at_ms)"
            " VALUES (?,?,?,?,?,?,?,'active',?,?,?,?)",
            (
                timer_id,
                target.user_id,
                target.agent_id,
                target.topic,
                event.type,
                json.dumps(event.payload, ensure_ascii=False),
                encode_schedule(schedule),
                due,
                origin_ref,
                created,
                now,
            ),
        )
        return Timer.from_row(
            conn.execute("SELECT * FROM timers WHERE timer_id=?", (timer_id,)).fetchone()
        )

    def get(self, timer_id: str) -> Timer | None:
        rows = self.store.query("SELECT * FROM timers WHERE timer_id=?", (timer_id,))
        return Timer.from_row(rows[0]) if rows else None

    def update(
        self,
        timer_id: str,
        schedule: Schedule,
        event: Event,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        """改期与变更载荷同时使旧版本的事件失效。"""
        with nullcontext(conn) if conn is not None else self.store.tx() as db:
            now = self.now_ms()
            due = next_run_at_ms(schedule, now)
            if due is None:
                raise ValueError("the time has already passed")
            changed = db.execute(
                "UPDATE timers SET revision=revision+1,payload_json=?,schedule_json=?,next_fire_at_ms=?,"
                " status=CASE WHEN status='done' THEN 'active' ELSE status END,updated_at_ms=?"
                " WHERE timer_id=? AND event_type=? AND status!='deleted'",
                (
                    json.dumps(event.payload, ensure_ascii=False),
                    encode_schedule(schedule),
                    due,
                    now,
                    timer_id,
                    event.type,
                ),
            )
            if not changed.rowcount:
                raise LookupError(timer_id)

    def pause(self, timer_id: str) -> None:
        with self.store.tx() as conn:
            conn.execute(
                "UPDATE timers SET revision=revision+1,status='paused',updated_at_ms=?"
                " WHERE timer_id=? AND (status='active' OR (status='done' AND EXISTS ("
                " SELECT 1 FROM events e WHERE e.timer_id=timers.timer_id"
                " AND e.status IN ('pending','running','turn_done'))))",
                (self.now_ms(), timer_id),
            )

    def resume(self, timer_id: str, *, conn: sqlite3.Connection | None = None) -> None:
        with nullcontext(conn) if conn is not None else self.store.tx() as conn:
            row = conn.execute(
                "SELECT * FROM timers WHERE timer_id=? AND status='paused'", (timer_id,)
            ).fetchone()
            if row:
                now = self.now_ms()
                due = next_run_at_ms(Timer.from_row(row).schedule, now)
                conn.execute(
                    "UPDATE timers SET status=?,next_fire_at_ms=?,updated_at_ms=? WHERE timer_id=?",
                    ("active" if due is not None else "done", due, now, timer_id),
                )

    def cancel(self, timer_id: str) -> bool:
        with self.store.tx() as conn:
            return bool(
                conn.execute(
                    "UPDATE timers SET status='deleted',revision=revision+1,next_fire_at_ms=NULL,updated_at_ms=?"
                    " WHERE timer_id=? AND status!='deleted'",
                    (self.now_ms(), timer_id),
                ).rowcount
            )

    def fire_due(self) -> int:
        queued = 0
        with self.store.tx() as conn:
            now = self.now_ms()
            rows = conn.execute(
                "SELECT * FROM timers WHERE status='active' AND next_fire_at_ms<=?"
                " ORDER BY next_fire_at_ms, rowid",
                (now,),
            ).fetchall()
            for row in rows:
                timer = Timer.from_row(row)
                due = latest_run_at_or_before(timer.schedule, now)
                if due is None:
                    raise ValueError(f"Invalid due time for {timer.timer_id}")
                late = now - due
                missed = late > self.grace_ms
                inserted = insert_event(
                    conn,
                    timer.target,
                    timer.event,
                    event_id=timer.occurrence_id(due),
                    scheduled_at_ms=due,
                    now_ms=now,
                    timer_id=timer.timer_id,
                    timer_revision=timer.revision,
                    is_late=missed or late > self.late_after_ms,
                    skipped="missed" if missed else "",
                )
                queued += int(inserted and not missed)
                following = next_run_at_ms(timer.schedule, now)
                conn.execute(
                    "UPDATE timers SET last_fired_at_ms=?, next_fire_at_ms=?, status=?, updated_at_ms=?"
                    " WHERE timer_id=?",
                    (
                        due,
                        following,
                        "active" if following is not None else "done",
                        now,
                        timer.timer_id,
                    ),
                )
        return queued
