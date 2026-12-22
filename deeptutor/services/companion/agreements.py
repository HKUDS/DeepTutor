"""将用户约定映射成定时事件。只管理本账号的 agreement_due 定时器。"""

from __future__ import annotations

from collections.abc import Callable
import sqlite3
import time
import uuid

from deeptutor.services.companion.companions import CompanionDirectory
from deeptutor.services.companion.contracts import (
    COMPANION_SESSION_KEY,
    Agreement,
    AgreementSource,
    AgreementSpec,
    CreateAgreementResult,
)
from deeptutor.services.companion.events import Event, Target, insert_event
from deeptutor.services.companion.schedule import Schedule, parse_hhmm, validate_schedule
from deeptutor.services.companion.store import CompanionStore
from deeptutor.services.companion.timers import (
    DEFAULT_GRACE_MS,
    DEFAULT_LATE_AFTER_MS,
    Timer,
    TimerService,
)

MAX_CONTENT_CHARS = 500
_LIVE = ("active", "paused")
_SELECT = "SELECT * FROM timers WHERE event_type='agreement_due' AND timer_id GLOB 'agreement:*' "


def _now_ms() -> int:
    return int(time.time() * 1000)


class AgreementNotFound(LookupError):
    pass


def normalize_content(text: str) -> str:
    return "".join(text.split()).rstrip("。.!！~～").lower()


def same_agreement(a_content: str, a: Schedule, b_content: str, b: Schedule) -> bool:
    """Same thing at the same time: the de-duplication rule for agreements."""
    if normalize_content(a_content) != normalize_content(b_content) or a.kind != b.kind:
        return False
    if a.kind == "once":
        return a.at_ms == b.at_ms
    return (
        a.tz == b.tz
        and parse_hhmm(a.local_time) == parse_hhmm(b.local_time)
        and set(a.weekdays) == set(b.weekdays)
    )


def agreement_id_for(timer_id: str | None) -> str | None:
    if timer_id and timer_id.startswith("agreement:"):
        return timer_id.removeprefix("agreement:")
    return None


def _as_agreement(timer: Timer) -> Agreement:
    aid = agreement_id_for(timer.timer_id)
    if not aid or timer.event.type != "agreement_due":
        raise AgreementNotFound(timer.timer_id)
    return Agreement(
        agreement_id=aid,
        user_id=timer.target.user_id,
        companion_id=timer.target.agent_id,
        spec=AgreementSpec(timer.event.payload["content"], timer.schedule),
        status=timer.status,
        source=timer.event.payload["source"],
        origin_ref=timer.origin_ref,
        next_run_at_ms=timer.next_fire_at_ms,
        last_fired_at_ms=timer.last_fired_at_ms,
        created_at_ms=timer.created_at_ms,
        revision=timer.revision,
    )


def _row_to_agreement(row: sqlite3.Row) -> Agreement:
    return _as_agreement(Timer.from_row(row))


class AgreementService:
    def __init__(
        self,
        store: CompanionStore,
        directory: CompanionDirectory,
        *,
        now_ms: Callable[[], int] = _now_ms,
        grace_ms: int = DEFAULT_GRACE_MS,
        late_after_ms: int = DEFAULT_LATE_AFTER_MS,
        timers: TimerService | None = None,
    ) -> None:
        self._store = store
        self._directory = directory
        self._now_ms = now_ms
        self.timers = timers or TimerService(
            store, now_ms=now_ms, grace_ms=grace_ms, late_after_ms=late_after_ms
        )

    def fire_due(self) -> int:
        """兼容原入口，实际扫描只有 TimerService 一处。"""
        return self.timers.fire_due()

    def create(
        self,
        user_id: str,
        spec: AgreementSpec,
        source: AgreementSource = "companion",
        *,
        companion_id: str | None = None,
        origin_ref: str = "",
        created_at_ms: int | None = None,
    ) -> CreateAgreementResult:
        """Create an agreement, retaining the original time for migrated timers."""
        if created_at_ms is not None and source != "migrated":
            return CreateAgreementResult(status="rejected", error="only migrations may backdate")
        content = " ".join(spec.content.split())
        if not content:
            return CreateAgreementResult(status="rejected", error="content is required")
        if len(content) > MAX_CONTENT_CHARS:
            return CreateAgreementResult(status="rejected", error="content is too long")
        try:
            validate_schedule(spec.schedule)
        except ValueError as exc:
            return CreateAgreementResult(status="rejected", error=str(exc))
        if companion_id is None:
            info = self._directory.for_user(user_id)
            if info is None:
                return CreateAgreementResult(status="rejected", error="user has no companion")
            companion_id = info.companion_id

        with self._store.tx() as conn:
            if origin_ref:
                previous = conn.execute(
                    _SELECT + "AND user_id=? AND origin_ref=?", (user_id, origin_ref)
                ).fetchone()
                if previous:
                    return CreateAgreementResult(
                        status="exists", agreement=_row_to_agreement(previous)
                    )
            # Imported jobs retain independent origin identities. Merging one
            # into an editable agreement would lose retry deduplication after
            # a crash between the agreement and cron database commits.
            for row in (
                ()
                if source == "migrated" and origin_ref
                else conn.execute(
                    _SELECT + "AND user_id=? AND status IN ('active','paused')", (user_id,)
                )
            ):
                existing = _row_to_agreement(row)
                if same_agreement(
                    existing.spec.content, existing.spec.schedule, content, spec.schedule
                ):
                    return CreateAgreementResult(status="exists", agreement=existing)
            try:
                timer = self.timers.insert(
                    conn,
                    Target(user_id, companion_id, COMPANION_SESSION_KEY),
                    spec.schedule,
                    Event("agreement_due", {"content": content, "source": source}),
                    timer_id=f"agreement:{uuid.uuid4().hex[:12]}",
                    origin_ref=origin_ref,
                    created_at_ms=created_at_ms,
                )
            except ValueError as exc:
                return CreateAgreementResult(status="rejected", error=str(exc))
        return CreateAgreementResult(status="created", agreement=_as_agreement(timer))

    def get(self, user_id: str, agreement_id: str) -> Agreement:
        item = self.get_any(agreement_id)
        if not item or item.user_id != user_id or item.status == "deleted":
            raise AgreementNotFound(agreement_id)
        return item

    def get_any(self, agreement_id: str) -> Agreement | None:
        timer = self.timers.get(f"agreement:{agreement_id}")
        return _as_agreement(timer) if timer and timer.event.type == "agreement_due" else None

    def list_for_user(self, user_id: str, *, include_done: bool = False) -> list[Agreement]:
        statuses = ("active", "paused", "done") if include_done else _LIVE
        marks = ",".join("?" for _ in statuses)
        rows = self._store.query(
            _SELECT + f"AND user_id=? AND status IN ({marks})"  # nosec B608
            " ORDER BY COALESCE(next_fire_at_ms, 9e18), created_at_ms",
            (user_id, *statuses),
        )
        return [_row_to_agreement(row) for row in rows]

    def update(self, user_id: str, agreement_id: str, spec: AgreementSpec) -> Agreement:
        current = self.get(user_id, agreement_id)
        content = " ".join(spec.content.split())
        if not content or len(content) > MAX_CONTENT_CHARS:
            raise ValueError("content is required and must be at most 500 characters")
        with self._store.tx() as conn:
            for row in conn.execute(
                _SELECT + "AND user_id=? AND timer_id<>? AND status IN ('active','paused')",
                (user_id, f"agreement:{agreement_id}"),
            ):
                other = _row_to_agreement(row)
                if same_agreement(other.spec.content, other.spec.schedule, content, spec.schedule):
                    raise ValueError("This agreement already exists.")
            try:
                self.timers.update(
                    f"agreement:{agreement_id}",
                    spec.schedule,
                    Event("agreement_due", {"content": content, "source": current.source}),
                    conn=conn,
                )
            except LookupError as exc:
                raise AgreementNotFound(agreement_id) from exc
        return self.get(user_id, agreement_id)

    def skip_once(
        self,
        conn: sqlite3.Connection,
        agreement: Agreement,
        scheduled_at_ms: int,
    ) -> str:
        """在已验证执行权的事务中关闭指定的一次，保留日程和已送达记录。"""
        row = conn.execute(
            _SELECT + "AND timer_id=? AND user_id=? AND companion_id=? AND revision=?"
            " AND status IN ('active','done')",
            (
                f"agreement:{agreement.agreement_id}",
                agreement.user_id,
                agreement.companion_id,
                agreement.revision,
            ),
        ).fetchone()
        if not row:
            raise AgreementNotFound(agreement.agreement_id)
        timer = Timer.from_row(row)
        event_id = timer.occurrence_id(scheduled_at_ms)
        now = self._now_ms()
        if scheduled_at_ms == timer.next_fire_at_ms:
            insert_event(
                conn,
                timer.target,
                timer.event,
                event_id=event_id,
                timer_id=timer.timer_id,
                timer_revision=timer.revision,
                scheduled_at_ms=scheduled_at_ms,
                now_ms=now,
                skipped="user_skip",
            )
        saved = conn.execute(
            "SELECT e.status,e.detail,o.web_at_ms FROM events e LEFT JOIN outbox o USING(event_id)"
            " WHERE e.event_id=? AND e.timer_revision=?",
            (event_id, timer.revision),
        ).fetchone()
        if not saved:
            raise ValueError("The scheduled occurrence has changed.")
        # Web 写入和事件收尾之间也可能收到普通 Chat 发来的操作。
        if saved["status"] == "delivered" or saved["web_at_ms"] is not None:
            conn.execute("UPDATE events SET detail='user_skip' WHERE event_id=?", (event_id,))
            conn.execute(
                "UPDATE outbox SET next_try_ms=0,error_code='user_skip' WHERE event_id=?"
                " AND im_status IN ('pending','retry')",
                (event_id,),
            )
            return "delivered"
        if saved["detail"] == "user_skip":
            return "skipped"
        if saved["status"] not in ("pending", "running", "turn_done"):
            return "closed"
        conn.execute(
            "UPDATE events SET status='skipped', detail='user_skip',finished_at_ms=?,"
            " lease_token='',lease_until_ms=0 WHERE event_id=?",
            (now, event_id),
        )
        return "skipped"

    def pause(self, user_id: str, agreement_id: str) -> Agreement:
        self.get(user_id, agreement_id)
        self.timers.pause(f"agreement:{agreement_id}")
        return self.get(user_id, agreement_id)

    def resume(self, user_id: str, agreement_id: str) -> Agreement:
        self.get(user_id, agreement_id)
        self.timers.resume(f"agreement:{agreement_id}")
        return self.get(user_id, agreement_id)

    def delete(self, user_id: str, agreement_id: str) -> bool:
        item = self.get_any(agreement_id)
        if not item or item.user_id != user_id:
            return False
        return self.timers.cancel(f"agreement:{agreement_id}")

    def find_by_origin(
        self, user_id: str, origin_ref: str, *, include_deleted: bool = False
    ) -> Agreement | None:
        rows = self._store.query(
            _SELECT
            + "AND user_id=? AND origin_ref=?"
            + ("" if include_deleted else " AND status!='deleted'"),
            (user_id, origin_ref),
        )
        return _row_to_agreement(rows[0]) if rows else None
