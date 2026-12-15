"""Agreement store (F3 create, F7 manage) and the due scan that feeds the queue.

:meth:`AgreementService.fire_due` is the only place a timer touches the
queue, and it only inserts events (rule 1). Catch-up after downtime:

* a firing late by at most ``grace_ms`` (default 2 h) is enqueued with
  ``is_late`` when it is more than ``late_after_ms`` behind;
* an older one-shot firing is recorded as ``skipped: missed`` and the
  agreement is closed;
* a periodic agreement catches up only its most recent missed firing, then
  jumps to its next future time — never a burst of old reminders.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
import json
import sqlite3
import time
import uuid

from deeptutor.services.companion.companions import CompanionDirectory
from deeptutor.services.companion.contracts import (
    PRIORITY_PROACTIVE,
    Agreement,
    AgreementSchedule,
    AgreementSource,
    AgreementSpec,
    CreateAgreementResult,
    agreement_event_id,
    trigger_type_for,
)
from deeptutor.services.companion.schedule import (
    latest_run_at_or_before,
    next_run_at_ms,
    same_agreement,
    validate_schedule,
)
from deeptutor.services.companion.store import CompanionStore

DEFAULT_GRACE_MS = 2 * 60 * 60 * 1000
DEFAULT_LATE_AFTER_MS = 5 * 60 * 1000
MAX_CONTENT_CHARS = 500
_LIVE = ("active", "paused")


def _now_ms() -> int:
    return int(time.time() * 1000)


class AgreementNotFound(LookupError):
    pass


def _schedule_to_json(schedule: AgreementSchedule) -> str:
    data = asdict(schedule)
    data["weekdays"] = sorted(set(data["weekdays"]))
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def _schedule_from_json(raw: str) -> AgreementSchedule:
    data = json.loads(raw)
    data["weekdays"] = tuple(data.get("weekdays") or ())
    return AgreementSchedule(**data)


def _row_to_agreement(row: sqlite3.Row) -> Agreement:
    return Agreement(
        agreement_id=row["agreement_id"],
        user_id=row["user_id"],
        companion_id=row["companion_id"],
        spec=AgreementSpec(
            content=row["content"],
            schedule=_schedule_from_json(row["schedule_json"]),
            kind=row["kind"],
        ),
        status=row["status"],
        source=row["source"],
        next_run_at_ms=row["next_run_at_ms"],
        last_fired_at_ms=row["last_fired_at_ms"],
        created_at_ms=row["created_at_ms"],
    )


def insert_event(
    conn: sqlite3.Connection,
    *,
    agreement: Agreement,
    scheduled_at_ms: int,
    now_ms: int,
    is_late: bool = False,
    status: str = "pending",
    detail: str = "",
) -> bool:
    """Insert one firing inside an open transaction; ``False`` if it exists."""
    kind = "daily_question" if agreement.spec.kind == "daily_question" else "agreement"
    cursor = conn.execute(
        "INSERT OR IGNORE INTO events (event_id, companion_id, user_id, kind, trigger_type,"
        " priority, prompt, agreement_id, scheduled_at_ms, not_before_ms, is_late, status,"
        " detail, created_at_ms, finished_at_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
        " ?, ?)",
        (
            agreement_event_id(agreement.agreement_id, scheduled_at_ms),
            agreement.companion_id,
            agreement.user_id,
            kind,
            trigger_type_for(agreement.spec.kind),
            PRIORITY_PROACTIVE,
            agreement.spec.content,
            agreement.agreement_id,
            scheduled_at_ms,
            max(scheduled_at_ms, now_ms if status == "pending" else scheduled_at_ms),
            1 if is_late else 0,
            status,
            detail,
            now_ms,
            now_ms if status != "pending" else None,
        ),
    )
    return cursor.rowcount == 1


class AgreementService:
    def __init__(
        self,
        store: CompanionStore,
        directory: CompanionDirectory,
        *,
        now_ms: Callable[[], int] = _now_ms,
        grace_ms: int = DEFAULT_GRACE_MS,
        late_after_ms: int = DEFAULT_LATE_AFTER_MS,
    ) -> None:
        self._store = store
        self._directory = directory
        self._now_ms = now_ms
        self.grace_ms = grace_ms
        self.late_after_ms = late_after_ms

    # ── F3 create ───────────────────────────────────────────────────

    def create(
        self,
        user_id: str,
        spec: AgreementSpec,
        source: AgreementSource = "companion",
        *,
        companion_id: str | None = None,
        origin_ref: str = "",
    ) -> CreateAgreementResult:
        content = " ".join(spec.content.split())
        if not content:
            return CreateAgreementResult(status="rejected", error="content is required")
        if len(content) > MAX_CONTENT_CHARS:
            return CreateAgreementResult(status="rejected", error="content is too long")
        if spec.kind not in ("reminder", "daily_question", "summary"):
            return CreateAgreementResult(status="rejected", error=f"unknown kind {spec.kind!r}")
        try:
            validate_schedule(spec.schedule)
        except ValueError as exc:
            return CreateAgreementResult(status="rejected", error=str(exc))
        if companion_id is None:
            info = self._directory.for_user(user_id)
            if info is None:
                return CreateAgreementResult(status="rejected", error="user has no companion")
            companion_id = info.companion_id
        now = self._now_ms()
        next_run = next_run_at_ms(spec.schedule, now)
        if next_run is None:
            return CreateAgreementResult(status="rejected", error="the time has already passed")
        spec = AgreementSpec(content=content, schedule=spec.schedule, kind=spec.kind)

        with self._store.tx() as conn:
            rows = conn.execute(
                "SELECT * FROM agreements WHERE user_id = ? AND status IN ('active', 'paused')",
                (user_id,),
            ).fetchall()
            for row in rows:
                existing = _row_to_agreement(row)
                if existing.spec.kind == spec.kind and same_agreement(
                    existing.spec.content, existing.spec.schedule, content, spec.schedule
                ):
                    return CreateAgreementResult(status="exists", agreement=existing)
            agreement_id = uuid.uuid4().hex[:12]
            conn.execute(
                "INSERT INTO agreements (agreement_id, user_id, companion_id, content, kind,"
                " schedule_json, status, source, origin_ref, next_run_at_ms, created_at_ms,"
                " updated_at_ms) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)",
                (
                    agreement_id,
                    user_id,
                    companion_id,
                    content,
                    spec.kind,
                    _schedule_to_json(spec.schedule),
                    source,
                    origin_ref,
                    next_run,
                    now,
                    now,
                ),
            )
        return CreateAgreementResult(status="created", agreement=self.get(user_id, agreement_id))

    # ── F7 manage ───────────────────────────────────────────────────

    def get(self, user_id: str, agreement_id: str) -> Agreement:
        rows = self._store.query(
            "SELECT * FROM agreements WHERE agreement_id = ? AND user_id = ? AND status != 'deleted'",
            (agreement_id, user_id),
        )
        if not rows:
            raise AgreementNotFound(agreement_id)
        return _row_to_agreement(rows[0])

    def get_any(self, agreement_id: str) -> Agreement | None:
        rows = self._store.query("SELECT * FROM agreements WHERE agreement_id = ?", (agreement_id,))
        return _row_to_agreement(rows[0]) if rows else None

    def list_for_user(self, user_id: str, *, include_done: bool = False) -> list[Agreement]:
        statuses = ("active", "paused", "done") if include_done else _LIVE
        marks = ",".join("?" for _ in statuses)
        rows = self._store.query(
            f"SELECT * FROM agreements WHERE user_id = ? AND status IN ({marks})"  # nosec B608
            " ORDER BY COALESCE(next_run_at_ms, 9e18), created_at_ms",
            (user_id, *statuses),
        )
        return [_row_to_agreement(row) for row in rows]

    def update(self, user_id: str, agreement_id: str, spec: AgreementSpec) -> Agreement:
        self.get(user_id, agreement_id)
        content = " ".join(spec.content.split())
        if not content or len(content) > MAX_CONTENT_CHARS:
            raise ValueError("content is required and must be at most 500 characters")
        if spec.kind not in ("reminder", "daily_question", "summary"):
            raise ValueError(f"unknown kind {spec.kind!r}")
        validate_schedule(spec.schedule)
        now = self._now_ms()
        next_run = next_run_at_ms(spec.schedule, now)
        if next_run is None:
            raise ValueError("the time has already passed")
        with self._store.tx() as conn:
            conn.execute(
                "UPDATE agreements SET content = ?, kind = ?, schedule_json = ?,"
                " next_run_at_ms = ?, status = CASE WHEN status = 'done' THEN 'active'"
                " ELSE status END, updated_at_ms = ? WHERE agreement_id = ?",
                (
                    content,
                    spec.kind,
                    _schedule_to_json(spec.schedule),
                    next_run,
                    now,
                    agreement_id,
                ),
            )
        return self.get(user_id, agreement_id)

    def pause(self, user_id: str, agreement_id: str) -> Agreement:
        self.get(user_id, agreement_id)
        with self._store.tx() as conn:
            conn.execute(
                "UPDATE agreements SET status = 'paused', updated_at_ms = ?"
                " WHERE agreement_id = ? AND status = 'active'",
                (self._now_ms(), agreement_id),
            )
        return self.get(user_id, agreement_id)

    def resume(self, user_id: str, agreement_id: str) -> Agreement:
        current = self.get(user_id, agreement_id)
        now = self._now_ms()
        next_run = next_run_at_ms(current.spec.schedule, now)
        with self._store.tx() as conn:
            conn.execute(
                "UPDATE agreements SET status = ?, next_run_at_ms = ?, updated_at_ms = ?"
                " WHERE agreement_id = ? AND status = 'paused'",
                ("active" if next_run is not None else "done", next_run, now, agreement_id),
            )
        return self.get(user_id, agreement_id)

    def delete(self, user_id: str, agreement_id: str) -> bool:
        """Soft delete. Queued firings are dropped by the gate."""
        with self._store.tx() as conn:
            cursor = conn.execute(
                "UPDATE agreements SET status = 'deleted', next_run_at_ms = NULL,"
                " updated_at_ms = ? WHERE agreement_id = ? AND user_id = ? AND status != 'deleted'",
                (self._now_ms(), agreement_id, user_id),
            )
            return cursor.rowcount == 1

    def find_by_origin(self, origin_ref: str) -> Agreement | None:
        rows = self._store.query(
            "SELECT * FROM agreements WHERE origin_ref = ? AND status != 'deleted'",
            (origin_ref,),
        )
        return _row_to_agreement(rows[0]) if rows else None

    # ── F4 due scan ─────────────────────────────────────────────────

    def fire_due(self) -> int:
        """Turn every due agreement into queued events. Returns events queued."""
        now = self._now_ms()
        queued = 0
        with self._store.tx() as conn:
            rows = conn.execute(
                "SELECT * FROM agreements WHERE status = 'active' AND next_run_at_ms IS NOT NULL"
                " AND next_run_at_ms <= ?",
                (now,),
            ).fetchall()
            for row in rows:
                agreement = _row_to_agreement(row)
                queued += self._fire_one(conn, agreement, now)
        return queued

    def _fire_one(self, conn: sqlite3.Connection, agreement: Agreement, now: int) -> int:
        schedule = agreement.spec.schedule
        due = agreement.next_run_at_ms or now
        if schedule.kind != "once":
            # Only the most recent missed firing counts; older ones are dropped.
            due = latest_run_at_or_before(schedule, now) or due
        lateness = now - due
        queued = 0
        if lateness <= self.grace_ms:
            queued += insert_event(
                conn,
                agreement=agreement,
                scheduled_at_ms=due,
                now_ms=now,
                is_late=lateness > self.late_after_ms,
            )
        else:
            insert_event(
                conn,
                agreement=agreement,
                scheduled_at_ms=due,
                now_ms=now,
                is_late=True,
                status="skipped",
                detail="missed",
            )
        if schedule.kind == "once":
            conn.execute(
                "UPDATE agreements SET status = 'done', next_run_at_ms = NULL,"
                " last_fired_at_ms = ?, updated_at_ms = ? WHERE agreement_id = ?",
                (due, now, agreement.agreement_id),
            )
        else:
            conn.execute(
                "UPDATE agreements SET next_run_at_ms = ?, last_fired_at_ms = ?,"
                " updated_at_ms = ? WHERE agreement_id = ?",
                (next_run_at_ms(schedule, now), due, now, agreement.agreement_id),
            )
        return queued


__all__ = [
    "DEFAULT_GRACE_MS",
    "AgreementNotFound",
    "AgreementService",
    "insert_event",
]
