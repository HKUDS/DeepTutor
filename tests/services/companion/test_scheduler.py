"""从定时登记到事件处理。这里不需要学伴身份、约定、模型或投递渠道。"""

import asyncio

import pytest

from deeptutor.services.companion.events import Event, Target
from deeptutor.services.companion.schedule import Schedule
from deeptutor.services.companion.scheduler import Outcome, Scheduler
from deeptutor.services.companion.store import CompanionStore

from .conftest import TZ


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [False, True])
async def test_worker_persists_completion_before_acknowledging(tmp_path, clock, explicit):
    path = tmp_path / "runtime.sqlite3"
    scheduler = Scheduler(CompanionStore(path), now_ms=clock)
    seen = []

    async def refresh(event):
        seen.append(event.event_id)
        if explicit:
            return Outcome(event.event_id, "completed", "indexed")

    scheduler.register("index.refresh", refresh)
    receipt = scheduler.submit(
        Target("u", "a", "project"), Event("index.refresh"), submission_id="1"
    )
    [result] = await scheduler.tick()
    restarted = Scheduler(CompanionStore(path), now_ms=clock)
    restarted.register("index.refresh", refresh)
    row = restarted.queue.get(receipt.event_id)
    assert result.status == row["status"] == "completed"
    assert result.detail == row["detail"] == ("indexed" if explicit else "")
    clock.advance(minutes=61 / 60)
    assert await restarted.tick() == []
    assert seen == [receipt.event_id]


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["skipped", "failed", "wrong_id", "malformed", "lost_lease"])
async def test_worker_only_acknowledges_the_event_it_still_owns(tmp_path, clock, decision):
    path = tmp_path / "runtime.sqlite3"
    scheduler = Scheduler(CompanionStore(path), now_ms=clock)
    other = Scheduler(CompanionStore(path), now_ms=clock)

    async def refresh(event):
        if decision == "wrong_id":
            return Outcome("other", "completed")
        if decision == "malformed":
            return "completed"
        if decision == "lost_lease":
            clock.advance(minutes=61 / 60)
            replacement = other.queue.claim_next()
            assert replacement.event_id == event.event_id
            assert other.queue.finish(replacement, "completed", detail="new owner")
            return Outcome(event.event_id, "completed", "old owner")
        return Outcome(event.event_id, decision, "handler decision")

    scheduler.register("index.refresh", refresh)
    receipt = scheduler.submit(
        Target("u", "a", "project"), Event("index.refresh"), submission_id="1"
    )
    [result] = await scheduler.tick()
    assert result.event_id == receipt.event_id
    row = other.queue.get(receipt.event_id)
    if decision == "lost_lease":
        assert result.status == "lost_lease"
        assert (row["status"], row["detail"]) == ("completed", "new owner")
    elif decision in {"wrong_id", "malformed"}:
        assert result.status == row["status"] == "failed"
        assert row["detail"] == "invalid_handler_outcome"
    else:
        assert result.status == row["status"] == decision
        assert result.detail == row["detail"] == "handler decision"


@pytest.mark.asyncio
async def test_expired_claim_never_starts_an_immediate_handler(tmp_path, clock):
    path = tmp_path / "runtime.sqlite3"
    scheduler = Scheduler(CompanionStore(path), now_ms=clock)
    other = Scheduler(CompanionStore(path), now_ms=clock)
    seen = []

    async def handle(event):
        seen.append(event.event_id)

    scheduler.submit(Target("u", "a", "project"), Event("sync"), submission_id="expired")
    old = scheduler.queue.claim_next()
    clock.advance(minutes=61 / 60)
    current = other.queue.claim_next()
    assert current.event_id == old.event_id
    assert (await scheduler.execute(old, handle)).status == "lost_lease"
    assert not seen
    assert (await other.execute(current, handle)).status == "completed"
    assert seen == [current.event_id]


@pytest.mark.asyncio
async def test_timer_delivers_a_new_event_type_after_restart(tmp_path, clock):
    path = tmp_path / "runtime.sqlite3"
    target = Target("u", "agent", "project")
    seen = []

    async def handle(event):
        seen.append((event.target, event.payload, event.scheduled_at_ms))

    first = Scheduler(CompanionStore(path), now_ms=clock)
    due = clock() + 60_000
    timer = first.timers.create(
        target, Schedule("once", TZ, at_ms=due), Event("index.refresh", {"page": 7})
    )
    assert await first.tick() == []
    second = Scheduler(CompanionStore(path), now_ms=clock)
    second.register("index.refresh", handle)
    clock.advance(minutes=1)
    [outcome] = await second.tick()
    assert outcome.status == "completed"
    assert seen == [(target, {"page": 7}, due)]
    assert second.timers.get(timer.timer_id).status == "done"
    assert await second.tick() == []


@pytest.mark.asyncio
async def test_direct_events_and_timers_share_the_same_worker(harness):
    runtime = harness.scheduler
    seen = []
    target = Target("u1", "c1", "companion:main")

    async def handle(event):
        seen.append(event.payload["v"])

    runtime.register("build.ready", handle)
    due = harness.clock()
    receipt = runtime.queue.enqueue(target, Event("build.ready", {"v": 1}), submission_id="build-1")
    again = runtime.queue.enqueue(target, Event("build.ready", {"v": 1}), submission_id="build-1")
    assert again.event_id == receipt.event_id and not again.created
    runtime.timers.create(
        target, Schedule("once", TZ, at_ms=due + 1000), Event("build.ready", {"v": 2})
    )
    harness.clock.advance(minutes=1)
    assert [r.status for r in await runtime.tick()] == ["completed", "completed"]
    assert seen == [1, 2]
    assert runtime.agreements.list_for_user("u1", include_done=True) == []
    assert harness.candidate.calls == [] and harness.delivery.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_before_start", [True, False])
async def test_cancelled_timer_cannot_start_or_commit_an_old_event(
    tmp_path, clock, cancel_before_start
):
    scheduler = Scheduler(CompanionStore(tmp_path / "runtime.sqlite3"), now_ms=clock)
    seen = []

    async def handle(event):
        seen.append(event.event_id)
        scheduler.timers.cancel(event.timer_id)

    scheduler.register("index.refresh", handle)
    timer = scheduler.timers.create(
        Target("u", "agent", "project"),
        Schedule("once", TZ, at_ms=clock() + 1000),
        Event("index.refresh"),
    )
    clock.advance(minutes=1)
    assert scheduler.timers.fire_due() == 1
    if cancel_before_start:
        assert scheduler.timers.cancel(timer.timer_id)
    [outcome] = await scheduler.tick()
    assert seen == ([] if cancel_before_start else [outcome.event_id])
    assert outcome.status == "skipped"
    assert scheduler.queue.get(outcome.event_id)["status"] == "skipped"


@pytest.mark.asyncio
async def test_scanner_records_due_work_without_a_worker(tmp_path, clock):
    path = tmp_path / "runtime.sqlite3"
    scheduler = Scheduler(CompanionStore(path), now_ms=clock)
    due = clock() + 60_000
    timer = scheduler.timers.create(
        Target("u", "a", "project"), Schedule("once", TZ, at_ms=due), Event("index.refresh")
    )
    event_id = timer.occurrence_id(due)
    clock.advance(minutes=1)
    scanner = asyncio.create_task(scheduler.run_scanner(interval_s=120))
    try:
        async with asyncio.timeout(3):
            while scheduler.queue.get(event_id) is None:
                await asyncio.sleep(0.01)
        assert scheduler.queue.get(event_id)["status"] == "pending"
    finally:
        scheduler.stop()
        await asyncio.wait_for(scanner, 3)

    restarted = Scheduler(CompanionStore(path), now_ms=clock)
    seen = []

    async def handle(event):
        seen.append(event.event_id)

    restarted.register("index.refresh", handle)
    await restarted.tick()
    await restarted.tick()
    assert seen == [event_id]
    assert restarted.queue.get(event_id)["status"] == "completed"


@pytest.mark.asyncio
async def test_worker_polls_inbox_and_runs_maintenance_without_scanning(tmp_path, clock):
    path = tmp_path / "runtime.sqlite3"
    scheduler = Scheduler(CompanionStore(path), now_ms=clock)
    other = Scheduler(CompanionStore(path), now_ms=clock)
    target = Target("u", "a", "project")
    due = clock() + 60_000
    timer = scheduler.timers.create(target, Schedule("once", TZ, at_ms=due), Event("index.refresh"))
    clock.advance(minutes=1)
    maintained = asyncio.Event()
    seen = []

    async def maintain():
        maintained.set()

    async def handle(event):
        seen.append(event.event_id)

    scheduler.on_tick = maintain
    scheduler.register("index.refresh", handle)
    first = scheduler.submit(target, Event("index.refresh"), submission_id="local")
    worker = asyncio.create_task(scheduler.run_worker(interval_s=0.02))
    try:
        async with asyncio.timeout(3):
            await maintained.wait()
            while scheduler.queue.get(first.event_id)["status"] != "completed":
                await asyncio.sleep(0.01)
            # 另一实例只唤醒自己的消费端，当前 Worker 要靠查库发现它。
            second = other.submit(target, Event("index.refresh"), submission_id="remote")
            while scheduler.queue.get(second.event_id)["status"] != "completed":
                await asyncio.sleep(0.01)
        assert seen == [first.event_id, second.event_id]
        assert scheduler.queue.get(timer.occurrence_id(due)) is None
        assert scheduler.timers.get(timer.timer_id).next_fire_at_ms == due
    finally:
        scheduler.stop()
        await asyncio.wait_for(worker, 3)


@pytest.mark.asyncio
async def test_scanner_can_restart_while_worker_keeps_serving_immediate_events(tmp_path, clock):
    scheduler = Scheduler(CompanionStore(tmp_path / "runtime.sqlite3"), now_ms=clock)
    target = Target("u", "a", "project")
    timer = scheduler.timers.create(
        target, Schedule("daily", TZ, local_time="10:01"), Event("index.refresh")
    )
    seen = asyncio.Queue()

    async def handle(event):
        seen.put_nowait(event.event_id)

    scheduler.register("index.refresh", handle)
    worker = asyncio.create_task(scheduler.run_worker(interval_s=120))
    try:
        await asyncio.sleep(0)
        clock.advance(minutes=1)
        scanner = asyncio.create_task(scheduler.run_scanner(interval_s=120))
        assert await asyncio.wait_for(seen.get(), 3) == timer.occurrence_id(clock())
        scanner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await scanner

        clock.advance(hours=24)
        receipt = scheduler.submit(target, Event("index.refresh"), submission_id="edit")
        assert await asyncio.wait_for(seen.get(), 3) == receipt.event_id
        assert scheduler.queue.get(timer.occurrence_id(clock())) is None
        scanner = asyncio.create_task(scheduler.run_scanner(interval_s=120))
        assert await asyncio.wait_for(seen.get(), 3) == timer.occurrence_id(clock())
    finally:
        scheduler.stop()
        await asyncio.wait_for(asyncio.gather(scanner, worker, return_exceptions=True), 3)


@pytest.mark.asyncio
async def test_cancelled_handler_does_not_stop_the_worker(tmp_path, clock):
    scheduler = Scheduler(CompanionStore(tmp_path / "runtime.sqlite3"), now_ms=clock)
    retried = asyncio.Event()

    async def handle(event):
        if event.attempts == 1:
            raise asyncio.CancelledError
        retried.set()

    scheduler.register("sync", handle)
    receipt = scheduler.submit(Target("u", "a", "project"), Event("sync"), submission_id="s1")
    worker = asyncio.create_task(scheduler.run_worker(interval_s=120))
    try:
        await asyncio.wait_for(retried.wait(), 2)
    finally:
        scheduler.stop()
        await asyncio.wait_for(worker, 3)
    assert scheduler.queue.get(receipt.event_id)["status"] == "completed"


@pytest.mark.asyncio
async def test_stop_during_startup_and_restart_does_not_lose_work(tmp_path, clock):
    scheduler = Scheduler(CompanionStore(tmp_path / "runtime.sqlite3"), now_ms=clock)
    received = asyncio.Event()

    async def handle(event):
        received.set()

    scheduler.register("sync", handle)
    first = asyncio.create_task(scheduler.run_forever(interval_s=120))
    scheduler.stop()
    await asyncio.wait_for(first, 1)
    scheduler.submit(Target("u", "a", "project"), Event("sync"), submission_id="after-stop")
    second = asyncio.create_task(scheduler.run_forever(interval_s=120))
    try:
        await asyncio.wait_for(received.wait(), 3)
    finally:
        scheduler.stop()
        await asyncio.wait_for(second, 3)


@pytest.mark.asyncio
async def test_submit_wakes_a_sleeping_worker(tmp_path, clock):
    scheduler = Scheduler(CompanionStore(tmp_path / "runtime.sqlite3"), now_ms=clock)
    received = asyncio.Queue()

    async def handle(event):
        received.put_nowait(event.event_id)

    scheduler.register("sync", handle)
    worker = asyncio.create_task(scheduler.run_forever(interval_s=120))
    try:
        await asyncio.sleep(0)
        receipt = scheduler.submit(Target("u", "a", "topic"), Event("sync"), submission_id="s1")
        assert await asyncio.wait_for(received.get(), 3) == receipt.event_id
    finally:
        scheduler.stop()
        await asyncio.wait_for(worker, 3)


def test_timer_and_occurrence_commit_together(tmp_path, clock):
    import sqlite3

    path = tmp_path / "runtime.sqlite3"
    scheduler = Scheduler(CompanionStore(path), now_ms=clock)
    timer = scheduler.timers.create(
        Target("u", "agent", "project"), Schedule("daily", TZ, local_time="10:01"), Event("sync")
    )
    clock.advance(minutes=1)
    with scheduler.store.tx() as conn:
        conn.execute(
            "CREATE TRIGGER interrupt BEFORE UPDATE ON timers"
            " BEGIN SELECT RAISE(ABORT,'interrupted'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
        scheduler.timers.fire_due()
    restarted = Scheduler(CompanionStore(path), now_ms=clock)
    assert restarted.queue.list_for_user("u") == []
    assert restarted.timers.get(timer.timer_id).next_fire_at_ms == clock()
    with restarted.store.tx() as conn:
        conn.execute("DROP TRIGGER interrupt")
    assert restarted.timers.fire_due() == 1
    assert scheduler.timers.fire_due() == 0
    [event] = scheduler.queue.list_for_user("u")
    assert event["event_id"] == timer.occurrence_id(clock())
    assert scheduler.timers.get(timer.timer_id).next_fire_at_ms > clock()


@pytest.mark.asyncio
async def test_retry_keeps_one_occurrence_and_does_not_change_the_next_firing(tmp_path, clock):
    scheduler = Scheduler(CompanionStore(tmp_path / "runtime.sqlite3"), now_ms=clock)
    seen = []

    async def handle(event):
        seen.append(event.event_id)
        if len(seen) == 1:
            raise TimeoutError

    scheduler.register("sync", handle)
    timer = scheduler.timers.create(
        Target("u", "a", "topic"), Schedule("daily", TZ, local_time="10:01"), Event("sync")
    )
    clock.advance(minutes=1)
    [retry] = await scheduler.tick()
    assert retry.status == "pending"
    next_fire = scheduler.timers.get(timer.timer_id).next_fire_at_ms
    assert await scheduler.tick() == []
    clock.advance(minutes=1)
    [done] = await scheduler.tick()
    assert seen == [retry.event_id, retry.event_id]
    assert done.status == "completed"
    assert scheduler.timers.get(timer.timer_id).next_fire_at_ms == next_fire


@pytest.mark.asyncio
async def test_unknown_event_cannot_fall_through_to_a_companion_turn(harness):
    runtime = harness.scheduler
    target = Target("u1", "c1", "companion:main")
    runtime.submit(target, Event("unregistered"), submission_id="new")
    [outcome] = await runtime.tick()
    assert (outcome.status, outcome.detail) == ("failed", "unknown_event_type")
    assert harness.candidate.calls == [] and harness.delivery.calls == 0


def test_two_workers_share_capacity_and_serialize_each_target(tmp_path, clock):
    path = tmp_path / "runtime.sqlite3"
    first = Scheduler(CompanionStore(path), now_ms=clock)
    other = Scheduler(CompanionStore(path), now_ms=clock)
    target = Target("u", "agent", "project")
    first.submit(target, Event("sync"), submission_id="one")
    second = first.submit(target, Event("sync"), submission_id="two")
    for index in range(8):
        first.submit(Target("u", "agent", str(index)), Event("sync"), submission_id="one")
    active = [first.queue.claim_next() for _ in range(8)]
    assert len({event.target for event in active}) == 8
    assert other.queue.claim_next() is None
    assert first.queue.finish(active[0], "completed")
    assert other.queue.claim_next().event_id == second.event_id


@pytest.mark.asyncio
async def test_edit_replaces_a_pending_occurrence_with_a_new_schedule(tmp_path, clock):
    scheduler = Scheduler(CompanionStore(tmp_path / "runtime.sqlite3"), now_ms=clock)
    seen = []

    async def handle(event):
        seen.append(event.payload["page"])

    scheduler.register("index.refresh", handle)
    timer = scheduler.timers.create(
        Target("u", "a", "project"),
        Schedule("once", TZ, at_ms=clock() + 60_000),
        Event("index.refresh", {"page": 1}),
    )
    clock.advance(minutes=1)
    assert scheduler.timers.fire_due() == 1
    scheduler.timers.update(
        timer.timer_id,
        Schedule("once", TZ, at_ms=clock() + 60_000),
        Event("index.refresh", {"page": 2}),
    )
    [old] = await scheduler.tick()
    assert old.status == "skipped" and not seen
    clock.advance(minutes=1)
    [new] = await scheduler.tick()
    assert new.status == "completed" and seen == [2]
    assert scheduler.timers.get(timer.timer_id).revision == timer.revision + 1


@pytest.mark.asyncio
async def test_worker_tracks_an_existing_maintenance_future(tmp_path, clock):
    scheduler = Scheduler(CompanionStore(tmp_path / "runtime.sqlite3"), now_ms=clock)
    pending = asyncio.get_running_loop().create_future()

    def on_tick():
        scheduler.stop()
        return pending

    scheduler.on_tick = on_tick
    await asyncio.wait_for(scheduler.run_forever(), timeout=2)
    assert pending.cancelled()
