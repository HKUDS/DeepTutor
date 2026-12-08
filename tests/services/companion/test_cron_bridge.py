from __future__ import annotations

from types import SimpleNamespace

import pytest

from deeptutor.services.companion.cron_bridge import (
    cron_schedule_to_agreement,
    migrate_cron_jobs,
    route_companion_cron_job,
)
from deeptutor.services.cron.service import CronOwner, CronSchedule

from .conftest import TZ, Harness, local_ms


def _job(job_id: str, owner: CronOwner, schedule: CronSchedule, message: str = "背单词", **kw):
    return SimpleNamespace(
        id=job_id,
        name=kw.get("name", message),
        message=message,
        owner=owner,
        schedule=schedule,
        enabled=kw.get("enabled", True),
        state=SimpleNamespace(next_run_at_ms=kw.get("next_run_at_ms")),
    )


class FakeCron:
    def __init__(self, jobs) -> None:
        self.jobs = {job.id: job for job in jobs}
        self.cancelled: list[str] = []

    def list_jobs(self):
        return list(self.jobs.values())

    def cancel_job(self, job_id: str, **_kw) -> bool:
        self.cancelled.append(job_id)
        return self.jobs.pop(job_id, None) is not None


# ── schedule mapping ────────────────────────────────────────────────


def test_at_becomes_once() -> None:
    at = local_ms(2026, 12, 8, 9)
    schedule = cron_schedule_to_agreement(CronSchedule(kind="at", at_ms=at), TZ)
    assert (schedule.kind, schedule.at_ms, schedule.tz) == ("once", at, TZ)


@pytest.mark.parametrize(
    ("expr", "kind", "local_time", "weekdays"),
    [
        ("30 20 * * *", "daily", "20:30", ()),
        ("0 9 * * 1-5", "weekly", "09:00", (0, 1, 2, 3, 4)),
        ("0 9 * * 0", "weekly", "09:00", (6,)),
        ("0 9 * * 7", "weekly", "09:00", (6,)),
        ("15 8 * * mon,wed", "weekly", "08:15", (0, 2)),
        ("0 9 * * 0-6", "daily", "09:00", ()),
    ],
)
def test_fixed_cron_times_map(expr: str, kind: str, local_time: str, weekdays) -> None:
    schedule = cron_schedule_to_agreement(CronSchedule(kind="cron", expr=expr, tz="UTC"), TZ)
    assert schedule.kind == kind
    assert schedule.local_time == local_time
    assert schedule.tz == "UTC"
    if kind == "weekly":
        assert tuple(schedule.weekdays) == weekdays


@pytest.mark.parametrize(
    "schedule",
    [
        CronSchedule(kind="cron", expr="*/5 * * * *"),
        CronSchedule(kind="cron", expr="0 9 1 * *"),
        CronSchedule(kind="every", every_seconds=3600),
        CronSchedule(kind="at"),
    ],
)
def test_unmappable_schedules_raise(schedule: CronSchedule) -> None:
    with pytest.raises(ValueError):
        cron_schedule_to_agreement(schedule, TZ)


# ── compatibility entry ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_companion_cron_job_goes_through_the_queue(harness: Harness) -> None:
    owner = CronOwner(kind="companion", partner_id="c1")
    at = harness.clock.now
    job = _job("j1", owner, CronSchedule(kind="at", at_ms=at), next_run_at_ms=at)

    assert route_companion_cron_job(job, harness.scheduler) == ("ok", None)
    # A retried cron tick for the same firing does not queue it twice.
    assert route_companion_cron_job(job, harness.scheduler) == ("ok", None)

    rows = harness.scheduler.queue.list_for_user("u1")
    assert [(r["event_id"], r["kind"], r["trigger_type"]) for r in rows] == [
        (f"cron:j1:{at}", "cron", "reminder")
    ]
    outcomes = await harness.scheduler.drain("c1")
    assert [o.status for o in outcomes] == ["delivered"]
    assert len(harness.delivery.delivered) == 1
    assert harness.brain.calls[0].trigger_type == "reminder"


def test_companion_cron_job_for_unknown_companion_is_skipped(harness: Harness) -> None:
    job = _job("j1", CronOwner(kind="companion", partner_id="nope"), CronSchedule(kind="at"))
    assert route_companion_cron_job(job, harness.scheduler)[0] == "skipped"
    assert harness.scheduler.queue.list_for_user("u1") == []


def test_companion_owner_key() -> None:
    assert CronOwner(kind="companion", partner_id="c1").key == "companion:c1"
    from deeptutor.services.cron.repository import SQLiteCronRepository

    payload = {"owner": {"kind": "companion", "partner_id": "c1"}}
    assert SQLiteCronRepository._owner_key(payload) == "companion:c1"


@pytest.mark.asyncio
async def test_executor_routes_companion_jobs(monkeypatch, harness: Harness) -> None:
    from deeptutor.services.companion import module_service
    from deeptutor.services.cron.executor import execute_job

    monkeypatch.setattr(module_service, "get_scheduler", lambda: harness.scheduler)
    at = harness.clock.now
    job = _job("j9", CronOwner(kind="companion", partner_id="c1"), CronSchedule(kind="at"))
    job.state.next_run_at_ms = at
    assert await execute_job(job) == ("ok", None)
    assert harness.scheduler.queue.get(f"cron:j9:{at}") is not None


# ── migration ───────────────────────────────────────────────────────


def _legacy_jobs():
    future = local_ms(2026, 12, 8, 9)
    chat = CronOwner(kind="chat", user_id="u1", is_admin=False)
    return [
        _job("daily", chat, CronSchedule(kind="cron", expr="30 20 * * *", tz=TZ), "复习错题"),
        _job("once", chat, CronSchedule(kind="at", at_ms=future), "交作业"),
        _job("every", chat, CronSchedule(kind="every", every_seconds=600), "喝水"),
        _job(
            "other",
            CronOwner(kind="chat", user_id="u2", is_admin=False),
            CronSchedule(kind="at", at_ms=future),
        ),
        _job("off", chat, CronSchedule(kind="at", at_ms=future), enabled=False),
        _job(
            "partner",
            CronOwner(kind="partner", partner_id="c1"),
            CronSchedule(kind="cron", expr="0 9 * * 1-5"),
            "晨读",
        ),
    ]


def test_migration_dry_run_writes_nothing(harness: Harness) -> None:
    cron = FakeCron(_legacy_jobs())
    report = migrate_cron_jobs(scheduler=harness.scheduler, cron_service=cron)

    assert not report.applied
    assert sorted(r["job_id"] for r in report.migrated) == ["daily", "once", "partner"]
    assert [r["job_id"] for r in report.manual] == ["every"]
    assert cron.cancelled == []
    assert harness.scheduler.agreements.list_for_user("u1") == []


def test_migration_apply_moves_jobs_once(harness: Harness) -> None:
    cron = FakeCron(_legacy_jobs())
    report = migrate_cron_jobs(apply=True, scheduler=harness.scheduler, cron_service=cron)

    assert sorted(r["job_id"] for r in report.migrated) == ["daily", "once", "partner"]
    assert sorted(cron.cancelled) == ["daily", "once", "partner"]
    agreements = harness.scheduler.agreements.list_for_user("u1")
    assert sorted(a.source for a in agreements) == ["migrated"] * 3
    by_content = {a.spec.content: a for a in agreements}
    assert by_content["复习错题"].spec.schedule.local_time == "20:30"
    assert by_content["晨读"].spec.schedule.kind == "weekly"
    # Untouched: another user's job, a disabled job, and one needing manual review.
    assert set(cron.jobs) == {"every", "other", "off"}

    again = migrate_cron_jobs(apply=True, scheduler=harness.scheduler, cron_service=cron)
    assert again.migrated == []
    assert len(harness.scheduler.agreements.list_for_user("u1")) == 3


def test_migration_finishes_a_half_done_run(harness: Harness) -> None:
    """An agreement already exists for the job but the job was not cancelled."""
    jobs = _legacy_jobs()[:1]
    migrate_cron_jobs(apply=True, scheduler=harness.scheduler, cron_service=FakeCron(jobs))
    cron = FakeCron(jobs)
    report = migrate_cron_jobs(apply=True, scheduler=harness.scheduler, cron_service=cron)
    assert [r["job_id"] for r in report.already] == ["daily"]
    assert cron.cancelled == ["daily"]
