"""从定时登记到事件处理。这里不需要学伴身份、约定、模型或投递渠道。"""

import asyncio

import pytest

from deeptutor.services.companion.events import Event, Target
from deeptutor.services.companion.schedule import Schedule
from deeptutor.services.companion.scheduler import Scheduler
from deeptutor.services.companion.store import CompanionStore

from .conftest import TZ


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
    assert harness.brain.calls == [] and harness.delivery.calls == 0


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
    assert harness.brain.calls == [] and harness.delivery.calls == 0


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
