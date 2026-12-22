from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import sqlite3
from unittest.mock import AsyncMock

import pytest

from deeptutor.services.companion import cron_bridge as bridge
from deeptutor.services.companion.contracts import AgreementSpec, CompanionSettings
from deeptutor.services.companion.schedule import Schedule
from deeptutor.services.cron import executor
from deeptutor.services.cron.repository import SQLiteCronRepository
from deeptutor.services.cron.service import CronJob, CronOwner, CronSchedule, CronService

from .conftest import TZ, local_ms


@pytest.fixture
def cron(tmp_path, harness, monkeypatch):
    monkeypatch.setattr("deeptutor.services.cron.service._now_ms", harness.clock)
    return CronService(tmp_path / "cron.sqlite3")


def job(harness, cron, *, kind="companion", schedule=None, user_id="u1", **kwargs):
    return cron.add_job(
        name="Read",
        message="Read a book",
        schedule=schedule or CronSchedule("cron", expr="30 10 * * *", tz=TZ),
        owner=CronOwner(kind=kind, user_id=user_id, partner_id="c1"),
        **kwargs,
    )


@pytest.mark.parametrize(
    ("expr", "kind", "days"),
    [
        ("30 10 * * *", "daily", ()),
        ("30 10 * * 0", "weekly", (6,)),
        ("30 10 * * 7", "weekly", (6,)),
        ("30 10 * * MON-FRI", "weekly", (0, 1, 2, 3, 4)),
        ("30 10 * * 5-7", "weekly", (4, 5, 6)),
        ("30 10 * * sun,tue,thu", "weekly", (1, 3, 6)),
        ("30 10 * * 0-7", "daily", ()),
    ],
)
def test_schedule_conversion(expr, kind, days):
    result = bridge.cron_schedule_to_agreement(CronSchedule("cron", expr=expr, tz=TZ))
    assert result == Schedule(kind, TZ, local_time="10:30", weekdays=days)


@pytest.mark.parametrize(
    "expr",
    [
        "*/5 10 * * *",
        "0 10 1 * *",
        "0 10 * 1 *",
        "60 10 * * *",
        "0 24 * * *",
        "0 10 * * 8",
        "0 10 * * 5-1",
        "0 10 * * mon/2",
        "0 10 * * 1,,2",
        "0 10 * *",
        "0 10 * * * *",
    ],
)
def test_unsupported_schedule_is_manual(expr):
    with pytest.raises(ValueError):
        bridge.cron_schedule_to_agreement(CronSchedule("cron", expr=expr, tz=TZ))


def test_absolute_and_interval_schedules(harness):
    due = harness.clock.now + 60_000
    assert bridge.cron_schedule_to_agreement(CronSchedule("at", at_ms=due, tz=TZ)) == Schedule(
        "once",
        TZ,
        at_ms=due,
    )
    with pytest.raises(ValueError, match="interval"):
        bridge.cron_schedule_to_agreement(CronSchedule("every", every_seconds=60, tz=TZ))
    with pytest.raises(ValueError):
        bridge.cron_schedule_to_agreement(CronSchedule("at", tz=TZ))


def test_explicit_timezone_and_ambiguous_host(monkeypatch):
    class LocalDatetime(datetime):
        def astimezone(self, tz=None):
            return self.replace(tzinfo=timezone(timedelta(hours=8)))

    monkeypatch.setattr(bridge, "datetime", LocalDatetime)
    monkeypatch.setattr(bridge, "server_timezone", lambda: "UTC")
    schedule = CronSchedule("cron", expr="0 10 * * *")
    with pytest.raises(ValueError, match="ambiguous"):
        bridge.cron_schedule_to_agreement(schedule)
    assert bridge.cron_schedule_to_agreement(schedule, timezone=TZ).tz == TZ
    assert bridge.cron_schedule_to_agreement(replace(schedule, tz="UTC"), timezone=TZ).tz == "UTC"
    with pytest.raises(ValueError):
        bridge.cron_schedule_to_agreement(schedule, timezone="invalid/zone")


@pytest.mark.asyncio
async def test_route_is_idempotent_and_uses_original_occurrence(harness, cron):
    item = job(harness, cron)
    due = item.state.next_run_at_ms
    harness.clock.now = due
    for _ in range(2):
        assert await bridge.route_companion_cron_job(item, scheduler=harness.scheduler) == (
            "ok",
            None,
        )
        await harness.scheduler.tick()
    assert len(harness.candidate.calls) == 1
    assert harness.delivery.calls == 1
    agreements = harness.scheduler.agreements.list_for_user("u1", include_done=True)
    assert len(agreements) == 1
    assert agreements[0].origin_ref == f"cron-fire:{item.id}:{due}"
    assert agreements[0].last_fired_at_ms == due
    assert harness.candidate.calls[0].prompt == item.message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("gate", "detail"),
    [
        ("paused", "skip_paused"),
        ("cap", "skip_cap"),
        ("quiet", "skip_quiet"),
    ],
)
async def test_route_uses_runtime_gates(harness, cron, gate, detail):
    if gate == "paused":
        harness.scheduler.queue.save_settings(CompanionSettings(companion_id="c1", paused=True))
    elif gate == "cap":
        harness.delivery.count_today = 5
    if gate == "quiet":
        item = job(harness, cron, schedule=CronSchedule("cron", expr="30 23 * * *", tz=TZ))
    else:
        item = job(harness, cron)
    harness.clock.now = item.state.next_run_at_ms
    assert await bridge.route_companion_cron_job(item, scheduler=harness.scheduler) == ("ok", None)
    await harness.scheduler.tick()
    assert harness.candidate.calls == []
    (event,) = harness.scheduler.queue.list_for_user("u1")
    assert event["detail"] == detail


@pytest.mark.asyncio
async def test_route_rejects_future_disabled_and_wrong_owner(harness, cron):
    item = job(harness, cron)
    assert (await bridge.route_companion_cron_job(item, scheduler=harness.scheduler))[0] == "error"
    harness.clock.now = item.state.next_run_at_ms
    item.owner.user_id = "another-user"
    assert (await bridge.route_companion_cron_job(item, scheduler=harness.scheduler))[0] == "error"
    item.enabled = False
    assert (await bridge.route_companion_cron_job(item, scheduler=harness.scheduler))[
        0
    ] == "skipped"
    assert harness.scheduler.agreements.list_for_user("u1") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["companion", "partner", "chat"])
async def test_executor_dispatch_preserves_other_paths(harness, cron, monkeypatch, kind):
    item = job(harness, cron, kind=kind)
    route = AsyncMock(return_value=("ok", None))
    partner = AsyncMock(return_value=("ok", None))
    chat = AsyncMock(return_value=("ok", None))
    monkeypatch.setattr("deeptutor.modules.catalog.require_module", lambda _: None)
    monkeypatch.setattr(bridge, "route_companion_cron_job", route)
    monkeypatch.setattr(executor, "_execute_partner_job", partner)
    monkeypatch.setattr(executor, "_execute_chat_job", chat)
    assert await executor.execute_job(item) == ("ok", None)
    assert [route.await_count, partner.await_count, chat.await_count] == [
        int(kind == "companion"),
        int(kind == "partner"),
        int(kind == "chat"),
    ]


@pytest.mark.parametrize("kind", ["companion", "partner", "chat"])
def test_preview_apply_and_repeat(harness, cron, kind):
    item = job(harness, cron, kind=kind)
    preview = bridge.migrate_legacy_cron_jobs(cron, harness.scheduler)
    assert preview.migrated == [item.id] and not preview.applied
    assert cron.get_job(item.id) is not None
    assert harness.scheduler.agreements.list_for_user("u1") == []
    applied = bridge.migrate_legacy_cron_jobs(cron, harness.scheduler, apply=True)
    assert applied.migrated == [item.id] and applied.applied
    assert cron.get_job(item.id) is None
    assert bridge.migrate_legacy_cron_jobs(cron, harness.scheduler, apply=True).migrated == []
    (agreement,) = harness.scheduler.agreements.list_for_user("u1")
    assert agreement.origin_ref == f"cron:{item.id}"
    assert agreement.source == "migrated"
    assert agreement.next_run_at_ms == item.state.next_run_at_ms


def test_migration_preserves_due_occurrence(harness, cron):
    item = job(harness, cron)
    harness.clock.now = item.state.next_run_at_ms + 60_000
    assert bridge.migrate_legacy_cron_jobs(cron, harness.scheduler, apply=True).migrated == [
        item.id
    ]
    (agreement,) = harness.scheduler.agreements.list_for_user("u1")
    assert agreement.next_run_at_ms == item.state.next_run_at_ms


@pytest.mark.parametrize(
    "case", ["wrong_owner", "unowned_admin", "interval", "delete_recurring", "expired"]
)
def test_manual_cases_preserve_original(harness, cron, case):
    item = job(harness, cron, user_id="another-user" if case == "wrong_owner" else "u1")
    if case == "unowned_admin":
        item.owner = CronOwner(kind="chat", user_id="")
    elif case == "interval":
        item.schedule = CronSchedule("every", every_seconds=60, tz=TZ)
    elif case == "delete_recurring":
        item.delete_after_run = True
    elif case == "expired":
        item.schedule = CronSchedule("at", at_ms=harness.clock.now - 1, tz=TZ)
    cron.repository.upsert(asdict(item))
    report = bridge.migrate_legacy_cron_jobs(cron, harness.scheduler, apply=True)
    assert item.id in report.manual
    assert cron.get_job(item.id) is not None
    assert harness.scheduler.agreements.list_for_user("u1") == []


def test_failed_destination_keeps_job(harness, cron, monkeypatch):
    from deeptutor.services.companion.contracts import CreateAgreementResult

    item = job(harness, cron)
    monkeypatch.setattr(
        harness.scheduler.agreements,
        "create",
        lambda *a, **k: CreateAgreementResult(
            status="rejected",
            error="storage unavailable",
        ),
    )
    report = bridge.migrate_legacy_cron_jobs(cron, harness.scheduler, apply=True)
    assert report.manual == {item.id: "storage unavailable"}
    assert cron.get_job(item.id) is not None


def test_retry_after_agreement_commit_and_user_edit(harness, cron, monkeypatch):
    item = job(harness, cron)
    # Separate legacy jobs must each retain an origin even with identical content.
    preexisting = harness.scheduler.agreements.create(
        "u1",
        AgreementSpec(
            item.message,
            Schedule("daily", TZ, local_time="10:30"),
        ),
    ).agreement
    change = cron.repository.change

    def crash(job_id, transform):
        def fail_after_accept(payload):
            transform(payload)
            raise RuntimeError("simulated failure before cron commit")

        change(job_id, fail_after_accept)

    monkeypatch.setattr(cron.repository, "change", crash)
    with pytest.raises(RuntimeError, match="simulated"):
        bridge.migrate_legacy_cron_jobs(cron, harness.scheduler, apply=True)
    imported = harness.scheduler.agreements.find_by_origin("u1", f"cron:{item.id}")
    assert imported is not None and imported.agreement_id != preexisting.agreement_id
    assert cron.get_job(item.id) is not None
    harness.scheduler.agreements.update(
        "u1",
        imported.agreement_id,
        AgreementSpec(
            "User edited this",
            imported.spec.schedule,
        ),
    )
    monkeypatch.setattr(cron.repository, "change", change)
    assert bridge.migrate_legacy_cron_jobs(cron, harness.scheduler, apply=True).already == [item.id]
    assert cron.get_job(item.id) is None
    agreements = harness.scheduler.agreements.list_for_user("u1")
    assert len(agreements) == 2
    assert (
        harness.scheduler.agreements.get("u1", imported.agreement_id).spec.content
        == "User edited this"
    )


@pytest.mark.parametrize("deleted", [False, True])
def test_one_shot_retry_after_due_time(harness, cron, deleted):
    due = harness.clock.now + 60_000
    item = job(harness, cron, schedule=CronSchedule("at", at_ms=due, tz=TZ))
    imported = harness.scheduler.agreements.create(
        "u1",
        AgreementSpec(item.message, Schedule("once", TZ, at_ms=due)),
        "migrated",
        origin_ref=f"cron:{item.id}",
    ).agreement
    if deleted:
        harness.scheduler.agreements.delete("u1", imported.agreement_id)
    harness.clock.advance(minutes=2)
    preview = bridge.migrate_legacy_cron_jobs(cron, harness.scheduler)
    assert preview.already == [item.id] and not preview.manual
    assert cron.get_job(item.id) is not None
    report = bridge.migrate_legacy_cron_jobs(cron, harness.scheduler, apply=True)
    assert report.already == [item.id] and not report.manual
    assert cron.get_job(item.id) is None
    saved = harness.scheduler.agreements.get_any(imported.agreement_id)
    assert saved.status == ("deleted" if deleted else "active")


def test_deleted_origin_is_not_resurrected(harness, cron):
    item = job(harness, cron)
    imported = harness.scheduler.agreements.create(
        "u1",
        AgreementSpec(item.message, Schedule("daily", TZ, local_time="10:30")),
        "migrated",
        origin_ref=f"cron:{item.id}",
    ).agreement
    harness.scheduler.agreements.delete("u1", imported.agreement_id)
    assert bridge.migrate_legacy_cron_jobs(cron, harness.scheduler).already == [item.id]
    report = bridge.migrate_legacy_cron_jobs(cron, harness.scheduler, apply=True)
    assert report.already == [item.id]
    assert cron.get_job(item.id) is None
    assert harness.scheduler.agreements.list_for_user("u1", include_done=True) == []


@pytest.mark.parametrize("mutation", ["edit", "delete"])
def test_handoff_rejects_changed_snapshot(harness, cron, mutation):
    item = job(harness, cron)
    if mutation == "edit":
        payload = asdict(item)
        payload["message"] = "Changed in another worker"
        cron.repository.upsert(payload)
    else:
        cron.repository.delete(item.id)
    accepted = []
    with pytest.raises((ValueError, KeyError)):
        cron.handoff_job(item, accepted.append)
    assert accepted == []
    if mutation == "edit":
        assert cron.get_job(item.id).message == "Changed in another worker"


def test_backdate_only_allowed_for_migrations(harness):
    result = harness.scheduler.agreements.create(
        "u1",
        AgreementSpec(
            "Past",
            Schedule("once", TZ, at_ms=harness.clock.now - 1),
        ),
        created_at_ms=harness.clock.now - 2,
    )
    assert result.status == "rejected" and "only migrations" in result.error


def test_old_owner_index_is_repaired_and_isolated(harness, cron):
    item = job(harness, cron)
    other = job(harness, cron, kind="chat", user_id="local-admin")
    path = cron.repository.path
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE cron_jobs SET owner_key='chat:local-admin' WHERE id=?", (item.id,))
    before = cron.repository.revision()
    repo = SQLiteCronRepository(path)
    assert repo.revision() == before + 1
    assert SQLiteCronRepository(path).revision() == repo.revision()
    assert repo.delete_owner("chat:local-admin") == 1
    assert [CronJob.from_dict(row).id for row in repo.list_payloads()] == [item.id]
    assert repo.delete(item.id, owner_key="partner:c1") is False
    assert repo.delete(item.id, owner_key="companion:c1") is True
    assert item.owner.key == "companion:c1" and other.owner.key == "chat:local-admin"
