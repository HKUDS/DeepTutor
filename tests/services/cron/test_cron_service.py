"""CronService: scheduling math, persistence, scheduler loop, owner scoping."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
import sys
import time
from types import SimpleNamespace

import pytest

from deeptutor.services.cron import repository as cron_repository
from deeptutor.services.cron.service import (
    CronOwner,
    CronSchedule,
    CronService,
    compute_next_run,
    validate_schedule,
)
from deeptutor.tools.cron_tool import _render_job


def _now_ms() -> int:
    return int(time.time() * 1000)


def _chat_owner(user_id: str = "local-admin") -> CronOwner:
    return CronOwner(kind="chat", user_id=user_id, session_id="s1")


def test_cron_repository_does_not_bind_fcntl_at_import() -> None:
    assert "fcntl" not in cron_repository.__dict__


def test_cron_repository_uses_msvcrt_locking_on_windows(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[int, int]] = []
    fake_msvcrt = SimpleNamespace(
        LK_LOCK=1,
        LK_UNLCK=2,
        locking=lambda _fileno, mode, length: calls.append((mode, length)),
    )
    monkeypatch.setattr(cron_repository, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)

    repository = cron_repository.SQLiteCronRepository(tmp_path / "jobs.sqlite3")

    assert repository.revision() == 0
    assert calls == [
        (fake_msvcrt.LK_LOCK, 1),
        (fake_msvcrt.LK_UNLCK, 1),
        (fake_msvcrt.LK_LOCK, 1),
        (fake_msvcrt.LK_UNLCK, 1),
    ]
    assert repository._migration_lock_path.read_bytes() == b"\0"


class TestComputeNextRun:
    def test_at_future_and_expired(self):
        now = _now_ms()
        assert compute_next_run(CronSchedule(kind="at", at_ms=now + 5000), now) == now + 5000
        assert compute_next_run(CronSchedule(kind="at", at_ms=now - 5000), now) is None

    def test_every(self):
        now = _now_ms()
        assert compute_next_run(CronSchedule(kind="every", every_seconds=60), now) == now + 60_000
        assert compute_next_run(CronSchedule(kind="every", every_seconds=0), now) is None

    def test_cron_expression(self):
        pytest.importorskip("croniter")
        now = _now_ms()
        result = compute_next_run(CronSchedule(kind="cron", expr="0 9 * * *"), now)
        assert result is not None and result > now

    @pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset (POSIX)")
    @pytest.mark.parametrize(
        ("now", "expected"),
        [
            # US DST starts Sun 2026-03-08 and ends Sun 2026-11-01.
            ((2026, 3, 7, 10, 0), (2026, 3, 8, 9, 0)),
            ((2026, 10, 31, 10, 0), (2026, 11, 1, 9, 0)),
        ],
    )
    def test_cron_without_tz_keeps_local_wall_clock_across_dst(
        self, monkeypatch: pytest.MonkeyPatch, now, expected
    ):
        pytest.importorskip("croniter")
        monkeypatch.setenv("TZ", "EST5EDT,M3.2.0,M11.1.0")
        time.tzset()
        try:
            now_ms = int(datetime(*now).timestamp() * 1000)
            result = compute_next_run(CronSchedule(kind="cron", expr="0 9 * * *"), now_ms)
            assert result is not None
            assert datetime.fromtimestamp(result / 1000) == datetime(*expected)
        finally:
            monkeypatch.undo()
            time.tzset()

    def test_bad_cron_expression_raises(self):
        pytest.importorskip("croniter")
        with pytest.raises(ValueError):
            compute_next_run(CronSchedule(kind="cron", expr="not a cron"), _now_ms())


class TestValidateSchedule:
    def test_rejects_past_at(self):
        with pytest.raises(ValueError):
            validate_schedule(CronSchedule(kind="at", at_ms=_now_ms() - 1000))

    def test_rejects_tiny_interval(self):
        with pytest.raises(ValueError):
            validate_schedule(CronSchedule(kind="every", every_seconds=5))

    def test_rejects_unknown_tz(self):
        pytest.importorskip("croniter")
        with pytest.raises(ValueError):
            validate_schedule(CronSchedule(kind="cron", expr="0 9 * * *", tz="Mars/Olympus"))


class TestJobManagement:
    def test_add_list_cancel_persist(self, tmp_path):
        store = tmp_path / "jobs.json"
        service = CronService(store_path=store)
        job = service.add_job(
            name="reminder",
            message="say hi",
            schedule=CronSchedule(kind="every", every_seconds=60),
            owner=_chat_owner(),
        )
        assert store.exists()

        # A fresh instance sees the persisted job.
        service2 = CronService(store_path=store)
        jobs = service2.list_jobs(owner_key="chat:local-admin")
        assert [j.id for j in jobs] == [job.id]
        assert jobs[0].state.next_run_at_ms is not None

        assert service2.cancel_job(job.id, owner_key="chat:local-admin") is True
        assert CronService(store_path=store).list_jobs() == []

    def test_owner_scoping(self, tmp_path):
        service = CronService(store_path=tmp_path / "jobs.json")
        chat_job = service.add_job(
            name="a",
            message="x",
            schedule=CronSchedule(kind="every", every_seconds=60),
            owner=_chat_owner(),
        )
        partner_job = service.add_job(
            name="b",
            message="y",
            schedule=CronSchedule(kind="every", every_seconds=60),
            owner=CronOwner(kind="partner", partner_id="ada", channel="telegram", chat_id="1"),
        )
        assert [j.id for j in service.list_jobs(owner_key="partner:ada")] == [partner_job.id]
        # Cancelling with the wrong owner is refused.
        assert service.cancel_job(chat_job.id, owner_key="partner:ada") is False
        assert service.remove_owner_jobs("partner:ada") == 1
        assert [j.id for j in service.list_jobs()] == [chat_job.id]

    def test_one_shot_defaults_to_delete_after_run(self, tmp_path):
        service = CronService(store_path=tmp_path / "jobs.json")
        job = service.add_job(
            name="once",
            message="x",
            schedule=CronSchedule(kind="at", at_ms=_now_ms() + 60_000),
            owner=_chat_owner(),
        )
        assert job.delete_after_run is True

    def test_corrupt_store_is_preserved_not_wiped(self, tmp_path):
        store = tmp_path / "jobs.json"
        store.write_text("{not json", encoding="utf-8")
        service = CronService(store_path=store)
        assert service.list_jobs() == []
        # The corrupt original was moved aside, not overwritten.
        assert any(p.name.startswith("jobs") and "corrupt" in p.name for p in tmp_path.iterdir())

    def test_two_service_instances_observe_each_others_changes(self, tmp_path):
        store = tmp_path / "jobs.sqlite3"
        first = CronService(store_path=store)
        second = CronService(store_path=store)
        one = first.add_job(
            name="one",
            message="first",
            schedule=CronSchedule(kind="every", every_seconds=60),
            owner=_chat_owner(),
        )
        two = second.add_job(
            name="two",
            message="second",
            schedule=CronSchedule(kind="every", every_seconds=60),
            owner=_chat_owner(),
        )

        assert {job.id for job in first.list_jobs()} == {one.id, two.id}
        assert first.cancel_job(two.id) is True
        assert [job.id for job in second.list_jobs()] == [one.id]
        assert store.read_bytes().startswith(b"SQLite format 3\x00")

    def test_legacy_json_is_migrated_once_and_archived(self, tmp_path):
        legacy = tmp_path / "jobs.json"
        database = tmp_path / "jobs.sqlite3"
        future = _now_ms() + 60_000
        legacy.write_text(
            json.dumps(
                {
                    "version": 1,
                    "jobs": [
                        {
                            "id": "legacy-job",
                            "name": "legacy",
                            "message": "remember",
                            "schedule": {"kind": "at", "at_ms": future},
                            "owner": {
                                "kind": "chat",
                                "user_id": "local-admin",
                                "session_id": "s1",
                            },
                            "enabled": True,
                            "delete_after_run": True,
                            "created_at_ms": _now_ms(),
                            "state": {"next_run_at_ms": future, "run_history": []},
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        service = CronService(store_path=database, legacy_store_path=legacy)
        assert [job.id for job in service.list_jobs()] == ["legacy-job"]
        assert not legacy.exists()
        assert len(list(tmp_path.glob("jobs.legacy-*.json"))) == 1
        assert [job.id for job in CronService(store_path=database).list_jobs()] == ["legacy-job"]


class TestSchedulerLoop:
    @pytest.mark.asyncio
    async def test_due_job_fires_and_one_shot_is_removed(self, tmp_path):
        fired: list[str] = []

        async def on_job(job):
            fired.append(job.id)
            return "ok", None

        service = CronService(store_path=tmp_path / "jobs.json", on_job=on_job)
        job = service.add_job(
            name="soon",
            message="x",
            schedule=CronSchedule(kind="at", at_ms=_now_ms() + 150),
            owner=_chat_owner(),
        )
        await service.start()
        try:
            for _ in range(40):
                if fired:
                    break
                await asyncio.sleep(0.05)
        finally:
            await service.stop()
        assert fired == [job.id]
        assert service.get_job(job.id) is None  # one-shot removed after run

    @pytest.mark.asyncio
    async def test_failed_run_records_error(self, tmp_path, monkeypatch):
        async def on_job(job):
            raise RuntimeError("boom")

        service = CronService(store_path=tmp_path / "jobs.json", on_job=on_job)
        job = service.add_job(
            name="failing",
            message="x",
            schedule=CronSchedule(kind="every", every_seconds=3600),
            owner=_chat_owner(),
        )
        monkeypatch.setattr(
            "deeptutor.services.cron.service._now_ms", lambda: job.state.next_run_at_ms
        )
        await service._tick()
        refreshed = service.get_job(job.id)
        assert refreshed is not None  # repeating job survives a failure
        assert refreshed.state.last_status == "error"
        assert "boom" in (refreshed.state.last_error or "")
        assert refreshed.state.next_run_at_ms is not None


@pytest.mark.asyncio
async def test_edit_during_partner_run_survives_completion(tmp_path):
    store = tmp_path / "jobs.sqlite3"
    owner = CronOwner(kind="partner", partner_id="ada", channel="web", session_key="web-current")
    editor = CronService(store_path=store)

    async def edit_while_running(job):
        editor.edit_job(
            job.id,
            owner_key=owner.key,
            session_key=owner.session_key,
            name="Updated",
            message="New prompt",
            schedule=CronSchedule(kind="every", every_seconds=90),
        )
        return "ok", None

    leader = CronService(store_path=store, on_job=edit_while_running)
    job = leader.add_job(
        name="Original",
        message="Old prompt",
        schedule=CronSchedule(kind="at", at_ms=_now_ms() + 60_000),
        owner=owner,
    )
    await leader._run_job(job)
    saved = editor.get_job(job.id)
    assert saved.message == "New prompt"
    assert saved.state.last_status == "ok"
    assert saved.schedule.every_seconds == 90
    assert not saved.delete_after_run


def _force_due(service: CronService, *job_ids: str) -> None:
    """Make stored jobs due in the given order, in the store as well as in memory."""
    next_run_at_ms = _now_ms() - len(job_ids)

    def due(raw):
        raw["state"]["next_run_at_ms"] = next_run_at_ms
        return raw

    for job_id in job_ids:
        service.repository.change(job_id, due)
        next_run_at_ms += 1
    service.reload()


@pytest.mark.asyncio
async def test_due_jobs_with_the_same_deadline_run_in_creation_order(tmp_path, monkeypatch):
    from deeptutor.services.cron import service as cron_service

    ids = iter(("z", "m", "a"))
    monkeypatch.setattr(
        cron_service, "uuid", SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=next(ids)))
    )
    store = tmp_path / "jobs.sqlite3"
    fired: list[str] = []

    async def on_job(job):
        fired.append(job.name)
        return "ok", None

    service = CronService(store_path=store, on_job=on_job)
    job_ids = [
        service.add_job(
            name=name,
            message=name,
            schedule=CronSchedule(kind="every", every_seconds=3600),
            owner=_chat_owner(),
        ).id
        for name in ("first", "second", "third")
    ]

    deadline = _now_ms() - 10

    def due(raw):
        raw["state"]["next_run_at_ms"] = deadline
        return raw

    for job_id in job_ids:
        service.repository.change(job_id, due)
    service.reload()

    await service._tick()

    # All three share one deadline; the repository's rowid tie-break must
    # keep the order they were created in, not the random UUID order.
    assert fired == ["first", "second", "third"]


def test_local_write_does_not_hide_a_concurrent_worker_update(tmp_path, monkeypatch):
    store = tmp_path / "jobs.sqlite3"
    leader = CronService(store_path=store)
    worker = CronService(store_path=store)
    schedule = CronSchedule(kind="every", every_seconds=3600)
    upsert = leader.repository.upsert

    def interleaved_write(payload):
        upsert(payload)
        worker.add_job(name="other", message="other", schedule=schedule, owner=_chat_owner())

    monkeypatch.setattr(leader.repository, "upsert", interleaved_write)
    leader.add_job(name="local", message="local", schedule=schedule, owner=_chat_owner())
    assert {job.name for job in leader.list_jobs()} == {"local", "other"}


@pytest.mark.asyncio
async def test_job_cancelled_while_an_earlier_due_job_runs_does_not_fire(tmp_path):
    store = tmp_path / "jobs.sqlite3"
    api_worker = CronService(store_path=store)
    fired: list[str] = []
    jobs: dict[str, str] = {}

    async def on_job(job):
        fired.append(job.name)
        if job.name == "first":
            # The learner cancels the second reminder while the first turn runs.
            assert api_worker.cancel_job(jobs["second"])
        return "ok", None

    leader = CronService(store_path=store, on_job=on_job)
    for name in ("first", "second"):
        jobs[name] = leader.add_job(
            name=name,
            message=name,
            schedule=CronSchedule(kind="every", every_seconds=3600),
            owner=_chat_owner(),
        ).id
    _force_due(leader, jobs["first"], jobs["second"])

    await leader._tick()

    assert fired == ["first"]
    assert leader.get_job(jobs["second"]) is None


@pytest.mark.asyncio
async def test_job_edited_while_an_earlier_due_job_runs_uses_the_edit(tmp_path):
    store = tmp_path / "jobs.sqlite3"
    owner = CronOwner(kind="partner", partner_id="ada", channel="web", session_key="web-current")
    api_worker = CronService(store_path=store)
    delivered: list[tuple[str, str]] = []
    jobs: dict[str, str] = {}

    async def on_job(job):
        delivered.append((job.name, job.message))
        if job.name == "first":
            # The learner moves the second task to a later time and rewords it.
            api_worker.edit_job(
                jobs["second"],
                owner_key=owner.key,
                session_key=owner.session_key,
                name="second",
                message="reworded",
                schedule=CronSchedule(kind="every", every_seconds=7200),
            )
        return "ok", None

    leader = CronService(store_path=store, on_job=on_job)
    for name in ("first", "second"):
        jobs[name] = leader.add_job(
            name=name,
            message="original",
            schedule=CronSchedule(kind="every", every_seconds=3600),
            owner=owner,
        ).id
    _force_due(leader, jobs["first"], jobs["second"])

    await leader._tick()

    # The edit pushed the second task an interval into the future, so it is no
    # longer due in this tick and must not fire with the old wording.
    assert delivered == [("first", "original")]
    second = leader.get_job(jobs["second"])
    assert second is not None and second.message == "reworded"
    assert second.state.last_run_at_ms is None


@pytest.mark.asyncio
async def test_future_jobs_do_not_trigger_individual_store_reads(tmp_path, monkeypatch):
    service = CronService(store_path=tmp_path / "jobs.sqlite3")
    for name in ("first", "second", "third"):
        service.add_job(
            name=name,
            message=name,
            schedule=CronSchedule(kind="every", every_seconds=3600),
            owner=_chat_owner(),
        )
    from unittest.mock import Mock

    load = Mock(wraps=service._load)
    monkeypatch.setattr(service, "_load", load)
    await service._tick()
    load.assert_called_once_with()


@pytest.mark.asyncio
async def test_startup_keeps_a_one_shot_rescheduled_after_loading(tmp_path, monkeypatch):
    from deeptutor.services.cron import service as cron_service

    now = 100_000
    monkeypatch.setattr(cron_service, "_now_ms", lambda: now)
    store = tmp_path / "jobs.sqlite3"
    editor = CronService(store_path=store)
    owner = CronOwner(kind="partner", partner_id="ada", channel="web", session_key="web-current")
    schedule = CronSchedule(kind="at", at_ms=now + 1_000)
    moved, expired, cancelled = [
        editor.add_job(name=name, message="Study", schedule=schedule, owner=owner)
        for name in ("Moved", "Expired", "Cancelled")
    ]
    now += 2_000
    leader = CronService(store_path=store)
    load = leader.repository.list_payloads

    def load_then_edit():
        snapshot = load()
        monkeypatch.setattr(leader.repository, "list_payloads", load)
        assert editor.cancel_job(cancelled.id)
        editor.edit_job(
            moved.id,
            owner_key=owner.key,
            session_key=owner.session_key,
            name="Later",
            message="Study",
            schedule=CronSchedule(kind="at", at_ms=now + 120_000),
        )
        return snapshot

    monkeypatch.setattr(leader.repository, "list_payloads", load_then_edit)
    await leader.start()
    try:
        assert leader.get_job(expired.id).state.next_run_at_ms == now + 60_000
        assert leader.get_job(cancelled.id) is None
        kept = leader.get_job(moved.id)
        assert kept is not None
        assert kept.state.next_run_at_ms == now + 120_000
    finally:
        await leader.stop()


class _Clock:
    """A settable ``_now_ms`` for the scheduler, so retries need no waiting."""

    def __init__(self, monkeypatch, now: int = 1_000_000) -> None:
        from deeptutor.services.cron import service as cron_service

        self.now = now
        monkeypatch.setattr(cron_service, "_now_ms", lambda: self.now)


def _one_shot(service: CronService, at_ms: int):
    return service.add_job(
        name="Call",
        message="Call the dentist",
        schedule=CronSchedule(kind="at", at_ms=at_ms),
        owner=CronOwner(kind="partner", partner_id="ada", channel="web", session_key="web-1"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", [("undelivered", "model unavailable"), ("skipped", "partner not running")]
)
async def test_one_shot_that_reached_nobody_is_retried_until_it_does(
    tmp_path, monkeypatch, failure
):
    clock = _Clock(monkeypatch)
    outcomes = [failure, ("ok", None)]

    async def on_job(_job):
        return outcomes.pop(0)

    service = CronService(store_path=tmp_path / "jobs.sqlite3", on_job=on_job)
    job = _one_shot(service, clock.now + 1_000)

    clock.now += 1_000
    await service._tick()
    waiting = service.get_job(job.id)
    assert waiting is not None
    assert (waiting.state.last_status, waiting.state.last_error) == failure
    assert waiting.state.next_run_at_ms == clock.now + 60_000

    clock.now += 59_999
    await service._tick()
    assert len(outcomes) == 1  # not due yet

    clock.now += 1
    await service._tick()
    assert outcomes == []
    assert service.get_job(job.id) is None


@pytest.mark.asyncio
async def test_one_shot_is_dropped_after_its_last_retry(tmp_path, monkeypatch, caplog):
    clock = _Clock(monkeypatch)
    runs: list[int] = []

    async def on_job(_job):
        runs.append(clock.now)
        return "undelivered", "model unavailable"

    service = CronService(store_path=tmp_path / "jobs.sqlite3", on_job=on_job)
    due = clock.now + 1_000
    job = _one_shot(service, due)
    clock.now = due
    for _ in range(10):
        await service._tick()
        waiting = service.get_job(job.id)
        if waiting is None:
            break
        clock.now = waiting.state.next_run_at_ms

    assert [at - due for at in runs] == [0, 60_000, 360_000, 1_260_000]
    assert service.get_job(job.id) is None
    assert "model unavailable" in caplog.text


@pytest.mark.asyncio
async def test_a_rescheduled_one_shot_gets_all_its_retries_again(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)

    async def on_job(_job):
        return "undelivered", "model unavailable"

    service = CronService(store_path=tmp_path / "jobs.sqlite3", on_job=on_job)
    job = _one_shot(service, clock.now + 1_000)
    clock.now += 1_000
    await service._tick()
    clock.now += 60_000
    await service._tick()
    assert service.get_job(job.id).state.next_run_at_ms == clock.now + 300_000

    later = clock.now + 10_000
    service.edit_job(
        job.id,
        name=job.name,
        message=job.message,
        schedule=CronSchedule(kind="at", at_ms=later),
        owner_key=job.owner.key,
        session_key=job.owner.session_key,
    )
    clock.now = later
    await service._tick()
    assert service.get_job(job.id).state.next_run_at_ms == later + 60_000


@pytest.mark.asyncio
async def test_startup_keeps_a_one_shot_waiting_for_its_retry(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)

    async def on_job(_job):
        return "undelivered", "model unavailable"

    store = tmp_path / "jobs.sqlite3"
    before = CronService(store_path=store, on_job=on_job)
    job = _one_shot(before, clock.now + 1_000)
    clock.now += 1_000
    await before._tick()

    clock.now += 5_000
    after = CronService(store_path=store, on_job=on_job)
    await after.start()
    try:
        assert after.get_job(job.id) is not None
    finally:
        await after.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("schedule", "status"),
    [
        # Part of the reply may be out already, so a second run could repeat it.
        ({"kind": "at", "at_ms": 1_001_000}, "error"),
        # A repeating job keeps its own cadence, even one set to run once.
        ({"kind": "every", "every_seconds": 60}, "skipped"),
    ],
)
async def test_other_failed_jobs_that_run_once_are_not_retried(
    tmp_path, monkeypatch, schedule, status
):
    clock = _Clock(monkeypatch)

    async def on_job(_job):
        return status, "failed"

    service = CronService(store_path=tmp_path / "jobs.sqlite3", on_job=on_job)
    job = service.add_job(
        name="Once",
        message="x",
        schedule=CronSchedule(**schedule),
        owner=_chat_owner(),
        delete_after_run=True,
    )
    clock.now = job.state.next_run_at_ms
    await service._tick()
    assert service.get_job(job.id) is None


@pytest.mark.asyncio
async def test_the_message_of_a_one_shot_waiting_for_its_retry_can_be_edited(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)

    async def on_job(_job):
        return "undelivered", "model unavailable"

    service = CronService(store_path=tmp_path / "jobs.sqlite3", on_job=on_job)
    job = _one_shot(service, clock.now + 1_000)
    clock.now += 1_000
    await service._tick()
    retry_at = service.get_job(job.id).state.next_run_at_ms

    def edit(schedule: CronSchedule) -> None:
        service.edit_job(
            job.id,
            name=job.name,
            message="Call the dentist, ask for Friday",
            schedule=schedule,
            owner_key=job.owner.key,
            session_key=job.owner.session_key,
        )

    edit(job.schedule)
    edited = service.get_job(job.id)
    assert edited.message == "Call the dentist, ask for Friday"
    assert edited.state.next_run_at_ms == retry_at
    with pytest.raises(ValueError, match="past"):
        edit(CronSchedule(kind="at", at_ms=clock.now - 500))


async def _restart(store, on_job) -> CronService:
    """A new process on the same store; the test drives its ticks itself."""
    service = CronService(store_path=store, on_job=on_job)
    await service.start()
    await service.stop()
    return service


def _recorder(runs: list[str], status: str = "ok"):
    async def on_job(job):
        runs.append(job.message)
        return status, None

    return on_job


@pytest.mark.asyncio
@pytest.mark.parametrize("down_ms", [1_000, 90 * 24 * 3_600_000])
async def test_a_one_shot_missed_while_down_runs_once_shortly_after_start(
    tmp_path, monkeypatch, down_ms
):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"
    runs: list[str] = []
    job = _one_shot(CronService(store_path=store), clock.now + 1_000)

    clock.now += 1_000 + down_ms
    service = await _restart(store, _recorder(runs))
    waiting = service.get_job(job.id)
    assert waiting is not None
    assert waiting.schedule.at_ms == job.schedule.at_ms  # still says when it was due
    await service._tick()
    assert runs == []  # channels get time to connect

    clock.now += 60_000
    await service._tick()
    await service._tick()
    assert runs == ["Call the dentist"]
    assert service.get_job(job.id) is None


@pytest.mark.asyncio
async def test_missed_one_shots_run_one_at_a_time(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"
    editor = CronService(store_path=store)
    for offset in (1_000, 2_000, 3_000):
        _one_shot(editor, clock.now + offset)
    running: list[int] = []
    peak: list[int] = []

    async def on_job(_job):
        running.append(1)
        peak.append(len(running))
        await asyncio.sleep(0)
        running.pop()
        return "ok", None

    clock.now += 10_000
    service = await _restart(store, on_job)
    clock.now += 60_000
    await service._tick()
    assert peak == [1, 1, 1]
    assert service.list_jobs() == []


@pytest.mark.asyncio
async def test_two_processes_run_a_missed_one_shot_once(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"
    _one_shot(CronService(store_path=store), clock.now + 1_000)
    runs: list[str] = []
    others: list[CronService] = []

    async def on_job(job):
        runs.append(job.message)
        # While this run is in progress, another process starts and ticks.
        if not others:
            others.append(await _restart(store, on_job))
            clock.now += 120_000
            await others[0]._tick()
        return "ok", None

    clock.now += 10_000
    first = await _restart(store, on_job)
    second = await _restart(store, on_job)
    clock.now += 60_000
    await first._tick()
    await second._tick()

    assert runs == ["Call the dentist"]
    assert first.list_jobs() == []


@pytest.mark.asyncio
async def test_a_one_shot_stopped_during_its_run_is_kept_but_not_run_again(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"

    async def dies(_job):
        raise asyncio.CancelledError  # the process stops in the middle of the turn

    before = CronService(store_path=store, on_job=dies)
    job = _one_shot(before, clock.now + 1_000)
    clock.now += 1_000
    with pytest.raises(asyncio.CancelledError):
        await before._tick()

    runs: list[str] = []
    for _ in range(2):
        clock.now += 3_600_000
        after = await _restart(store, _recorder(runs))
        clock.now += 60_000
        await after._tick()
        kept = after.get_job(job.id)
        assert kept is not None
        assert kept.state.last_status == "interrupted"
        assert kept.state.next_run_at_ms is None
    assert runs == []
    assert "next run —; last: interrupted" in _render_job(after.get_job(job.id))
    assert after.cancel_job(job.id)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["cancel", "pause", "postpone", "reword"])
async def test_a_one_shot_changed_just_before_its_run_is_read_again(tmp_path, monkeypatch, change):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"
    editor = CronService(store_path=store)
    job = _one_shot(editor, clock.now + 1_000)
    runs: list[str] = []
    service = CronService(store_path=store, on_job=_recorder(runs))
    write = service.repository.change

    def change_first(job_id, transform):
        monkeypatch.setattr(service.repository, "change", write)
        if change == "cancel":
            editor.cancel_job(job_id)
        else:
            later = CronSchedule(kind="at", at_ms=clock.now + 60_000)
            editor.edit_job(
                job_id,
                name=job.name,
                message="reworded",
                schedule=later if change == "postpone" else job.schedule,
                owner_key=job.owner.key,
                session_key=job.owner.session_key,
                enabled=change != "pause",
            )
        write(job_id, transform)

    monkeypatch.setattr(service.repository, "change", change_first)
    clock.now += 1_000
    await service._tick()

    assert runs == (["reworded"] if change == "reword" else [])
    assert (service.get_job(job.id) is None) == (change in ("cancel", "reword"))


@pytest.mark.asyncio
async def test_a_clock_set_back_leaves_a_one_shot_waiting_for_its_time(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"
    job = _one_shot(CronService(store_path=store), clock.now + 1_000)

    clock.now -= 3_600_000
    service = await _restart(store, _recorder([]))
    assert service.get_job(job.id).state.next_run_at_ms == job.schedule.at_ms


@pytest.mark.asyncio
async def test_a_missed_one_shot_follows_the_retry_rules(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"
    job = _one_shot(CronService(store_path=store), clock.now + 1_000)

    clock.now += 10_000
    service = await _restart(store, _recorder([], "skipped"))  # partner not up yet
    clock.now += 60_000
    await service._tick()
    assert service.get_job(job.id).state.next_run_at_ms == clock.now + 60_000

    # The retry comes due while the server is down again. Nobody has been
    # reminded yet, so it runs as well.
    clock.now += 120_000
    ran: list[str] = []
    service = await _restart(store, _recorder(ran))
    clock.now += 60_000
    await service._tick()
    assert ran == [job.message]
    assert service.get_job(job.id) is None


def _run_now(service: CronService, job) -> None:
    service.trigger_web_job(job.id, owner_key=job.owner.key, session_key=job.owner.session_key)


@pytest.mark.asyncio
async def test_a_missed_one_shot_keeps_the_time_it_was_due_as_its_occurrence(tmp_path, monkeypatch):
    """The chat recognises a reminder that it already holds by that time."""
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"
    job = _one_shot(CronService(store_path=store), clock.now + 1_000)
    occurrences: list[int | None] = []

    async def on_job(running):
        occurrences.append(running.state.pending_occurrence_at_ms)
        return "undelivered", "model unavailable"

    clock.now += 10_000
    service = await _restart(store, on_job)
    for _ in range(3):
        clock.now = service.get_job(job.id).state.next_run_at_ms
        await service._tick()
    assert occurrences == [job.schedule.at_ms] * 3


@pytest.mark.asyncio
async def test_run_now_during_a_one_shot_run_does_not_start_a_second_one(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"
    web = CronService(store_path=store)
    job = _one_shot(web, clock.now + 1_000)
    runs: list[str] = []

    async def on_job(running):
        runs.append(running.message)
        _run_now(web, running)
        return "ok", None

    service = CronService(store_path=store, on_job=on_job)
    clock.now += 1_000
    await service._tick()
    clock.now += 1_000
    await service._tick()
    assert runs == ["Call the dentist"]
    assert service.get_job(job.id) is None


@pytest.mark.asyncio
async def test_an_interrupted_one_shot_runs_again_when_asked_to(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"

    async def dies(_job):
        raise asyncio.CancelledError

    before = CronService(store_path=store, on_job=dies)
    job = _one_shot(before, clock.now + 1_000)
    clock.now += 1_000
    with pytest.raises(asyncio.CancelledError):
        await before._tick()

    runs: list[str] = []
    after = await _restart(store, _recorder(runs))
    await after._tick()
    assert runs == []
    _run_now(after, job)
    await after._tick()
    assert runs == ["Call the dentist"]
    assert after.get_job(job.id) is None


@pytest.mark.asyncio
async def test_a_paused_one_shot_missed_while_down_waits_until_it_is_resumed(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    store = tmp_path / "jobs.sqlite3"
    job = _one_shot(CronService(store_path=store), clock.now + 1_000)
    runs: list[str] = []

    def set_enabled(service: CronService, enabled: bool) -> None:
        service.edit_job(
            job.id,
            name=job.name,
            message=job.message,
            schedule=job.schedule,
            owner_key=job.owner.key,
            session_key=job.owner.session_key,
            enabled=enabled,
        )

    set_enabled(CronService(store_path=store), False)
    clock.now += 10_000
    service = await _restart(store, _recorder(runs))
    clock.now += 60_000
    await service._tick()
    assert runs == []

    set_enabled(service, True)
    await service._tick()
    assert runs == ["Call the dentist"]
