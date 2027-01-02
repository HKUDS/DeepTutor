"""Built-in cron service — scheduled tasks for chat and partners.

A trimmed-down take on nanobot's CronService (docs/ref/nanobot): same job
semantics (``at`` / ``every`` / ``cron`` schedules) with a WAL SQLite
repository shared by every backend worker. Only the elected background leader
runs the scheduler; any worker may safely create, inspect, or cancel jobs.

Jobs carry an *owner*: a chat session (the reply is appended to that
session) or a partner conversation (the prompt is injected into the
partner's message bus and the reply rides the original IM channel). The
executor lives in :mod:`deeptutor.services.cron.executor`.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime
import logging
from pathlib import Path
import time
from typing import Any, Awaitable, Callable
import uuid

from deeptutor.services.cron.repository import CronRepository, SQLiteCronRepository

logger = logging.getLogger(__name__)

# Re-check the schedule at least this often even when nothing is due —
# cheap, and it picks up externally-edited stores within a minute.
_MAX_SLEEP_SECONDS = 60.0
_MAX_RUN_HISTORY = 10
# A one-shot job has no next occurrence to fall back on, so one that reached
# nobody (model down, partner stopped) is tried again after these.
_RETRY_DELAYS_MS = (60_000, 300_000, 900_000)
_CHAT_BUSY_RETRY_MS = 30_000
CHAT_TURN_BUSY = "chat turn in progress"
# A one-shot job that came due while the scheduler was down waits this long
# after start, so partners and their channels can connect first.
_CATCH_UP_DELAY_MS = 60_000


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class CronSchedule:
    """When a job runs: one-shot, fixed interval, or cron expression."""

    kind: str  # "at" | "every" | "cron"
    at_ms: int | None = None  # "at": epoch ms
    every_seconds: int | None = None  # "every": interval
    expr: str | None = None  # "cron": e.g. "0 9 * * *"
    tz: str | None = None  # "cron": IANA timezone


@dataclass
class CronOwner:
    """Who scheduled the job and where its output goes."""

    kind: str  # "chat" | "partner"
    user_id: str = ""  # chat: owning user
    is_admin: bool = True  # chat: scope restore
    session_id: str = ""  # chat: reply lands in this session
    workspace_id: str = ""  # chat: the content workspace that stores the session
    language: str = "en"
    partner_id: str = ""  # partner: owning partner
    channel: str = ""  # partner: originating channel
    chat_id: str = ""  # partner: originating chat
    session_key: str = ""  # partner: conversation key
    channel_meta: dict[str, Any] = field(default_factory=dict)  # partner: thread/reply metadata

    @property
    def key(self) -> str:
        if self.kind == "partner":
            return f"partner:{self.partner_id}"
        return f"chat:{self.user_id or 'local-admin'}"


@dataclass
class CronRunRecord:
    run_at_ms: int
    status: str  # "ok" | "error" | "skipped" | "undelivered", see execute_job
    duration_ms: int = 0
    error: str | None = None


@dataclass
class CronJobState:
    next_run_at_ms: int | None = None
    last_run_at_ms: int | None = None
    # A run status, or for a one-shot "running" / "interrupted".
    last_status: str | None = None
    last_error: str | None = None
    run_history: list[CronRunRecord] = field(default_factory=list)
    # A retry changes the wake-up time without changing the delivery identity.
    pending_occurrence_at_ms: int | None = None


@dataclass
class CronJob:
    id: str
    name: str
    message: str
    schedule: CronSchedule
    owner: CronOwner
    enabled: bool = True
    delete_after_run: bool = False
    created_at_ms: int = 0
    state: CronJobState = field(default_factory=CronJobState)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CronJob":
        state = dict(data.get("state") or {})
        state["run_history"] = [CronRunRecord(**record) for record in state.get("run_history", [])]
        return cls(
            id=str(data["id"]),
            name=str(data.get("name") or ""),
            message=str(data.get("message") or ""),
            schedule=CronSchedule(**(data.get("schedule") or {"kind": "every"})),
            owner=CronOwner(**(data.get("owner") or {"kind": "chat"})),
            enabled=bool(data.get("enabled", True)),
            delete_after_run=bool(data.get("delete_after_run", False)),
            created_at_ms=int(data.get("created_at_ms", 0)),
            state=CronJobState(**state),
        )


def compute_next_run(schedule: CronSchedule, now_ms: int) -> int | None:
    """Next due time in epoch ms, or ``None`` for never/expired."""
    if schedule.kind == "at":
        if schedule.at_ms and schedule.at_ms > now_ms:
            return schedule.at_ms
        return None

    if schedule.kind == "every":
        if not schedule.every_seconds or schedule.every_seconds <= 0:
            return None
        return now_ms + schedule.every_seconds * 1000

    if schedule.kind == "cron" and schedule.expr:
        try:
            from zoneinfo import ZoneInfo

            from croniter import croniter

            # Without a tz, use naive server-local times. A fixed offset taken
            # from "now" would put the first run after a DST change an hour off.
            tz = ZoneInfo(schedule.tz) if schedule.tz else None
            base = datetime.fromtimestamp(now_ms / 1000, tz=tz)
            next_dt = croniter(schedule.expr, base).get_next(datetime)
            return int(next_dt.timestamp() * 1000)
        except ImportError:
            raise ValueError(
                "cron expressions need the 'croniter' package — "
                "use an 'every' or 'at' schedule instead"
            ) from None
        except Exception as exc:
            raise ValueError(f"invalid cron expression {schedule.expr!r}: {exc}") from None

    return None


def validate_schedule(schedule: CronSchedule) -> None:
    """Reject schedules that could never run (raises ValueError)."""
    if schedule.kind == "at":
        if not schedule.at_ms:
            raise ValueError("'at' schedules need a time")
        if schedule.at_ms <= _now_ms():
            raise ValueError("'at' time is in the past")
        return
    if schedule.kind == "every":
        if not schedule.every_seconds or schedule.every_seconds < 30:
            raise ValueError("'every' interval must be at least 30 seconds")
        return
    if schedule.kind == "cron":
        if schedule.tz:
            try:
                from zoneinfo import ZoneInfo

                ZoneInfo(schedule.tz)
            except Exception:
                raise ValueError(f"unknown timezone {schedule.tz!r}") from None
        # Raises ValueError on bad/unsupported expressions.
        if compute_next_run(schedule, _now_ms()) is None:
            raise ValueError(f"cron expression {schedule.expr!r} never fires")
        return
    raise ValueError(f"unknown schedule kind {schedule.kind!r}")


class CronService:
    """Shared job store plus the leader-owned in-process scheduler."""

    def __init__(
        self,
        store_path: Path | None = None,
        on_job: Callable[[CronJob], Awaitable[tuple[str, str | None]]] | None = None,
        *,
        repository: CronRepository | None = None,
        legacy_store_path: Path | None = None,
        change_notifier: Callable[[], None] | None = None,
    ) -> None:
        """``on_job`` returns ``(status, error)`` with status ok/error/skipped."""
        if repository is None:
            if store_path is None:
                raise ValueError("store_path or repository is required")
            repository = SQLiteCronRepository(store_path, legacy_path=legacy_store_path)
        self.store_path = Path(store_path) if store_path is not None else None
        self.repository = repository
        self.on_job = on_job
        self.change_notifier = change_notifier
        self._jobs: dict[str, CronJob] = {}
        self._loaded = False
        self._loaded_revision = -1
        self._timer_task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._running = False

    # ── persistence ───────────────────────────────────────────────

    def _load(self, *, force: bool = False) -> None:
        revision = self.repository.revision()
        if self._loaded and not force and revision == self._loaded_revision:
            return
        self._loaded = True
        self._jobs = {
            job.id: job
            for job in (CronJob.from_dict(raw) for raw in self.repository.list_payloads())
        }
        self._loaded_revision = revision

    def reload(self) -> None:
        """Refresh the leader's snapshot after another worker changes jobs."""
        self._load(force=True)
        self._wake.set()

    def _changed(self) -> None:
        # Only _load can advance _loaded_revision. A write increments the
        # stored revision, possibly alongside another worker's unseen change.
        self._wake.set()
        if self.change_notifier is not None:
            self.change_notifier()

    # ── job management ────────────────────────────────────────────

    def add_job(
        self,
        *,
        name: str,
        message: str,
        schedule: CronSchedule,
        owner: CronOwner,
        delete_after_run: bool | None = None,
        enabled: bool = True,
    ) -> CronJob:
        self._load()
        validate_schedule(schedule)
        if not message.strip():
            raise ValueError("message is required")
        job = CronJob(
            id=uuid.uuid4().hex[:10],
            name=name.strip() or message.strip()[:48],
            message=message.strip(),
            schedule=schedule,
            owner=owner,
            enabled=enabled,
            # One-shot jobs clean up after themselves unless told otherwise.
            delete_after_run=(
                delete_after_run if delete_after_run is not None else schedule.kind == "at"
            ),
            created_at_ms=_now_ms(),
        )
        job.state.next_run_at_ms = compute_next_run(schedule, _now_ms())
        self._jobs[job.id] = job
        self.repository.upsert(asdict(job))
        self._changed()
        return job

    def _change_web_job(
        self,
        job_id: str,
        owner_key: str,
        session_key: str,
        change: Callable[[CronJob], None] | None,
    ) -> None:
        # Check the session on the same revision that will be changed or removed.
        def apply(raw):
            job = CronJob.from_dict(raw)
            if (
                job.owner.key != owner_key
                or job.owner.session_key != session_key
                or job.owner.channel != "web"
            ):
                raise KeyError(job_id)
            if change is None:
                return None
            change(job)
            return asdict(job)

        self.repository.change(job_id, apply)
        self.reload()
        self._changed()

    def edit_job(
        self,
        job_id: str,
        *,
        name: str,
        message: str,
        schedule: CronSchedule,
        owner_key: str,
        session_key: str,
        enabled: bool | None = None,
    ) -> None:
        if not name.strip() or not message.strip():
            raise ValueError("Task name and description are required.")

        def edit(job: CronJob) -> None:
            job.name, job.message = name.strip(), message.strip()
            if enabled is not None:
                job.enabled = enabled
            # An unchanged time may be past already: the job awaits a retry.
            if job.schedule != schedule:
                validate_schedule(schedule)
                job.schedule = schedule
                job.delete_after_run = schedule.kind == "at"
                job.state.next_run_at_ms = compute_next_run(schedule, _now_ms())
                job.state.pending_occurrence_at_ms = None

        self._change_web_job(job_id, owner_key, session_key, edit)

    def remove_web_job(self, job_id: str, *, owner_key: str, session_key: str) -> None:
        self._change_web_job(job_id, owner_key, session_key, None)

    def trigger_web_job(self, job_id: str, *, owner_key: str, session_key: str) -> None:
        """Bring the next occurrence forward. Only the leader executes it."""

        def trigger(job: CronJob) -> None:
            if not job.enabled:
                raise ValueError("Resume the scheduled task before triggering it.")
            if job.state.next_run_at_ms is None and job.state.last_status == "running":
                return  # A one-shot whose turn is under way.
            now = _now_ms()
            if not job.state.next_run_at_ms or job.state.next_run_at_ms > now:
                job.state.next_run_at_ms = now

        self._change_web_job(job_id, owner_key, session_key, trigger)

    def list_jobs(self, owner_key: str | None = None) -> list[CronJob]:
        self._load()
        jobs = list(self._jobs.values())
        if owner_key is not None:
            jobs = [job for job in jobs if job.owner.key == owner_key]
        return sorted(jobs, key=lambda job: job.state.next_run_at_ms or 0)

    def get_job(self, job_id: str) -> CronJob | None:
        self._load()
        return self._jobs.get(job_id)

    def cancel_job(self, job_id: str, *, owner_key: str | None = None) -> bool:
        """Remove a job; ``owner_key`` scopes the cancel to its owner."""
        self._load()
        job = self._jobs.get(job_id)
        if job is None:
            return False
        if owner_key is not None and job.owner.key != owner_key:
            return False
        removed = self.repository.delete(job_id, owner_key=owner_key)
        if removed:
            self._jobs.pop(job_id, None)
            self._changed()
        return removed

    def remove_owner_jobs(self, owner_key: str) -> int:
        """Drop every job belonging to *owner_key* (e.g. a destroyed partner)."""
        self._load()
        doomed = [job_id for job_id, job in self._jobs.items() if job.owner.key == owner_key]
        removed = self.repository.delete_owner(owner_key)
        for job_id in doomed:
            del self._jobs[job_id]
        if removed:
            self._changed()
        return removed

    # ── scheduler ─────────────────────────────────────────────────

    async def start(self) -> None:
        if self._running:
            return
        self._load()
        # Jobs whose due time passed while the server was down run late. For
        # interval/cron jobs, and for a one-shot waiting for a retry, next_run
        # in the past already means "due".
        now = _now_ms()

        def missed(job: CronJob) -> bool:
            if job.schedule.kind != "at":
                return False
            due = job.state.next_run_at_ms
            if due is None:
                return job.state.last_status != "interrupted"
            return job.state.pending_occurrence_at_ms is None and due <= now

        def recover(raw):
            # A worker may have rescheduled the job since _load(). Check
            # the current row inside the repository's write transaction.
            job = CronJob.from_dict(raw)
            if not missed(job):
                return raw
            if job.state.next_run_at_ms is None and job.state.last_status == "running":
                # Its turn may already have used tools or sent something, so
                # keep it for the user to see but never run it by itself.
                job.state.last_status = "interrupted"
                job.state.last_error = "stopped during the run; not run again"
                logger.warning("One-shot cron job %s (%s) was interrupted", job.id, job.name)
            else:
                job.state.pending_occurrence_at_ms = (
                    job.state.pending_occurrence_at_ms
                    or job.state.next_run_at_ms
                    or job.schedule.at_ms
                )
                job.state.next_run_at_ms = now + _CATCH_UP_DELAY_MS
            return asdict(job)

        missed_ids = [job.id for job in self._jobs.values() if missed(job)]
        for job_id in missed_ids:
            try:
                self.repository.change(job_id, recover)
            except KeyError as exc:
                if exc.args != (job_id,):  # Only ignore a concurrently cancelled job.
                    raise
        if missed_ids:
            self.reload()
            self._changed()
        self._running = True
        self._timer_task = asyncio.create_task(self._loop(), name="cron:scheduler")
        logger.info("Cron service started (%d jobs)", len(self._jobs))

    async def stop(self) -> None:
        self._running = False
        if self._timer_task:
            self._timer_task.cancel()
            try:
                await self._timer_task
            except asyncio.CancelledError:
                pass
            self._timer_task = None

    async def _loop(self) -> None:
        while self._running:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Cron tick failed")
            sleep_s = self._seconds_until_next_due()
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=sleep_s)
            except asyncio.TimeoutError:
                pass

    def _seconds_until_next_due(self) -> float:
        due_times = [
            job.state.next_run_at_ms
            for job in self._jobs.values()
            if job.enabled and job.state.next_run_at_ms
        ]
        if not due_times:
            return _MAX_SLEEP_SECONDS
        delta_s = (min(due_times) - _now_ms()) / 1000
        return max(0.05, min(delta_s, _MAX_SLEEP_SECONDS))

    async def _tick(self) -> None:
        now = _now_ms()
        # list_jobs is a stable sort, so equal deadlines keep repository order.
        due_ids = [
            job.id
            for job in self.list_jobs()
            if job.enabled and job.state.next_run_at_ms and job.state.next_run_at_ms <= now
        ]
        for job_id in due_ids:
            # Each run awaits a whole model turn, and any worker may cancel or
            # edit a job meanwhile. Re-read the store before every run so a job
            # that was cancelled, disabled or rescheduled since the tick began
            # is judged by its current state, not by the tick's first snapshot.
            self._load()
            job = self._jobs.get(job_id)
            if job is None or not job.enabled or not job.state.next_run_at_ms:
                continue
            if job.state.next_run_at_ms > now:
                continue
            if job.schedule.kind == "at":
                job = self._claim(job_id, now)
                if job is None:
                    continue
            await self._run_job(job)

    def _claim(self, job_id: str, now: int) -> CronJob | None:
        """Mark a due one-shot as running, so that it is only ever started once."""
        claimed: CronJob | None = None

        def claim(raw):
            nonlocal claimed
            job = CronJob.from_dict(raw)
            due = job.state.next_run_at_ms
            if job.schedule.kind != "at" or not job.enabled or not due or due > now:
                return raw
            job.state.pending_occurrence_at_ms = job.state.pending_occurrence_at_ms or due
            job.state.next_run_at_ms = None
            job.state.last_status = "running"
            claimed = job
            return asdict(job)

        try:
            self.repository.change(job_id, claim)
        except KeyError:
            return None  # Cancelled since it was read.
        self._load()
        return claimed

    async def _run_job(self, job: CronJob) -> None:
        started = _now_ms()
        status, error = "skipped", None
        if self.on_job is not None:
            try:
                status, error = await self.on_job(job)
            except Exception as exc:  # noqa: BLE001
                status, error = "error", f"{type(exc).__name__}: {exc}"
                logger.exception("Cron job %s (%s) crashed", job.id, job.name)

        def finish(raw):
            latest = CronJob.from_dict(raw)
            if latest.schedule == job.schedule and (
                latest.state.next_run_at_ms != job.state.next_run_at_ms
                or latest.state.pending_occurrence_at_ms != job.state.pending_occurrence_at_ms
            ):
                return raw
            latest.state.last_run_at_ms = started
            latest.state.last_status = status
            latest.state.last_error = error
            latest.state.run_history.append(
                CronRunRecord(
                    run_at_ms=started, status=status, duration_ms=_now_ms() - started, error=error
                )
            )
            latest.state.run_history = latest.state.run_history[-_MAX_RUN_HISTORY:]
            if latest.schedule != job.schedule:
                return asdict(latest)
            occurrence = job.state.pending_occurrence_at_ms or job.state.next_run_at_ms
            if latest.owner.kind == "chat" and status == "undelivered" and error == CHAT_TURN_BUSY:
                latest.state.pending_occurrence_at_ms = occurrence
                latest.state.next_run_at_ms = _now_ms() + _CHAT_BUSY_RETRY_MS
                return asdict(latest)
            if latest.schedule.kind == "at" and status != "ok":
                # Earlier runs are all failures, or the job would be gone.
                # Runs from before a reschedule do not count against it.
                retries = sum(
                    run.run_at_ms >= latest.schedule.at_ms and run.error != CHAT_TURN_BUSY
                    for run in latest.state.run_history[:-1]
                )
                if status in ("skipped", "undelivered") and retries < len(_RETRY_DELAYS_MS):
                    latest.state.pending_occurrence_at_ms = occurrence
                    latest.state.next_run_at_ms = _now_ms() + _RETRY_DELAYS_MS[retries]
                    return asdict(latest)
                logger.warning(
                    "Dropping one-shot cron job %s (%s) after %d retries: %s",
                    job.id,
                    job.name,
                    retries,
                    error,
                )
            if latest.delete_after_run or latest.schedule.kind == "at":
                return None
            now = _now_ms()
            # Work deferred by a busy chat resumes on its original cadence,
            # including any next occurrence that became due in the meantime.
            anchor = job.state.pending_occurrence_at_ms
            next_due = compute_next_run(latest.schedule, anchor if anchor is not None else now)
            if next_due is None:
                return None
            latest.state.next_run_at_ms = next_due
            latest.state.pending_occurrence_at_ms = (
                next_due if anchor is not None and next_due <= now else None
            )
            return asdict(latest)

        try:
            self.repository.change(job.id, finish)
        except KeyError:
            pass  # The job was cancelled while running.
        self.reload()
        self._changed()


_service: CronService | None = None


def get_cron_service() -> CronService:
    """Process-wide cron service, anchored at the admin workspace."""
    global _service
    if _service is None:
        from deeptutor.multi_user.paths import get_admin_path_service
        from deeptutor.services.cron.executor import execute_job

        root = get_admin_path_service().workspace_root / "cron"
        _service = CronService(
            store_path=root / "jobs.sqlite3",
            legacy_store_path=root / "jobs.json",
            on_job=execute_job,
        )
    return _service


__all__ = [
    "CronJob",
    "CronOwner",
    "CronSchedule",
    "CronService",
    "compute_next_run",
    "get_cron_service",
    "validate_schedule",
]
