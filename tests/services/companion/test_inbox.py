"""从两个工作进程观察同一份学伴收件箱。"""

import pytest

from deeptutor.services.companion.companion_inbox import CompanionInbox
from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec
from deeptutor.services.companion.store import CompanionStore

from .conftest import TZ


def receive(queue, key, text="继续", *, topic="companion:main", session="web:1"):
    return queue.enqueue_user(
        user_id="u1",
        companion_id="c1",
        topic=topic,
        session_key=session,
        channel="web",
        submission_id=key,
        content=text,
        payload={},
    )


def another_worker(harness):
    return CompanionInbox(CompanionStore(harness.scheduler.store.path), now_ms=harness.clock)


def test_submission_identity_and_version_are_durable_and_scoped(harness):
    first = harness.scheduler.queue
    event = receive(first, "1")
    second = another_worker(harness)
    again = receive(second, "1")
    assert event.created and not again.created
    assert again.event_id == event.event_id
    assert again.version == event.version == 1
    assert receive(second, "2").version == 2
    assert receive(first, "1", session="web:2").version == 3
    assert receive(second, "1", topic="other").version == 1
    with pytest.raises(ValueError):
        receive(second, "1", "不同的问题")
    assert len(first.list_for_user("u1")) == 4


def due(harness):
    spec = AgreementSpec("矩阵", AgreementSchedule("once", TZ, at_ms=harness.clock() + 1000))
    agreement = harness.scheduler.agreements.create("u1", spec).agreement
    harness.clock.advance(minutes=1)
    assert harness.scheduler.agreements.fire_due() == 1
    return agreement


def test_priority_fencing_and_recovery_on_a_second_connection(harness):
    first = harness.scheduler.queue
    second = another_worker(harness)
    due(harness)
    prompt = receive(first, "1")
    followup = receive(first, "2")
    active = first.claim_next("c1")
    assert active.event_id == prompt.event_id
    assert second.claim_next("c1") is None
    assert second.requeue_running() == 0
    elsewhere = receive(second, "1", topic="math")
    other = second.claim_next("c1")
    assert other.event_id == elsewhere.event_id
    second.finish(other, "delivered")
    harness.clock.advance(minutes=2)
    recovered = second.claim_next("c1")
    assert recovered.event_id == prompt.event_id
    assert recovered.token != active.token
    assert not first.is_current(active)
    assert not first.finish(active, "failed")
    assert second.finish(recovered, "delivered")
    assert first.claim_next("c1").event_id == followup.event_id


@pytest.mark.asyncio
async def test_user_input_supersedes_draft_and_allows_later_reassessment(harness):
    from deeptutor.services.companion.contracts import PartnerCandidate

    due(harness)
    other = another_worker(harness)
    receipt = None

    async def generate(companion_id, trigger):
        nonlocal receipt
        if receipt is None:
            receipt = other.enqueue_user(
                user_id="u1",
                companion_id="c1",
                channel="web",
                session_key="web:1",
                submission_id="1",
                content="等一下",
                payload={},
                reserved=True,
            )
            return PartnerCandidate("reply", content="旧题")
        return PartnerCandidate("reply", content="复核后的题")

    harness.brain.run_turn = generate
    (result,) = await harness.scheduler.tick()
    assert result.detail == "superseded"
    row = other.get(result.event_id)
    assert row["turn_content"] is None and row["attempts"] == 0
    assert harness.delivery.calls == 0
    active = other.claim_next("c1", event_id=receipt.event_id)
    other.finish(active, "delivered")
    await harness.scheduler.tick()
    assert [item["content"] for item in harness.delivery.delivered.values()] == ["复核后的题"]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["pause", "reschedule", "settings"])
async def test_cancel_or_edit_during_generation_cannot_commit(harness, change):
    from deeptutor.services.companion.contracts import CompanionSettings, PartnerCandidate

    agreement = due(harness)

    async def edit(companion_id, trigger):
        if change == "pause":
            harness.scheduler.agreements.pause("u1", agreement.agreement_id)
        elif change == "reschedule":
            harness.scheduler.agreements.update(
                "u1",
                agreement.agreement_id,
                AgreementSpec(
                    "矩阵",
                    AgreementSchedule("once", TZ, at_ms=harness.clock() + 10_000),
                ),
            )
        else:
            harness.scheduler.queue.save_settings(CompanionSettings("c1", paused=True))
        return PartnerCandidate("reply", content="应丢弃")

    harness.brain.run_turn = edit
    outcomes = await harness.scheduler.tick()
    assert harness.delivery.calls == 0
    assert outcomes[-1].status == "skipped"
    assert harness.scheduler.queue.get(outcomes[-1].event_id)["turn_content"] is None


def test_unknown_tool_effects_must_not_be_replayed_after_owner_loss(harness):
    first = harness.scheduler.queue
    other = another_worker(harness)
    request = receive(first, "q")
    active = first.claim_next("c1")
    assert first.begin_tool(active, "partner_memorize")
    harness.clock.advance(minutes=2)
    assert other.claim_next("c1") is None
    row = other.get(request.event_id)
    assert (row["status"], row["detail"]) == ("failed", "effects_unknown")
    assert not first.begin_tool(active, "partner_memorize")


def _claim_in_process(path, now, barrier, results):
    queue = CompanionInbox(CompanionStore(path), now_ms=lambda: now)
    barrier.wait(timeout=15)
    receipt = receive(queue, "same")
    claim = queue.claim_next("c1")
    results.put((receipt.created, claim.event_id if claim else None))


def test_two_processes_race_for_one_submission_and_recover_after_worker_exit(harness):
    import multiprocessing

    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    results = ctx.Queue()
    workers = [
        ctx.Process(
            target=_claim_in_process,
            args=(harness.scheduler.store.path, harness.clock(), barrier, results),
        )
        for _ in range(2)
    ]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=25)
            assert worker.exitcode == 0
        receipts = [results.get(timeout=5) for _ in workers]
        assert sum(created for created, _ in receipts) == 1
        claimed = [ident for _, ident in receipts if ident]
        assert len(claimed) == 1
        queue = harness.scheduler.queue
        assert queue.claim_next() is None
        harness.clock.advance(minutes=2)
        recovered = queue.claim_next()
        assert recovered.event_id == claimed[0] and recovered.attempts == 2
        assert queue.finish(recovered, "delivered")
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join()
        results.close()


@pytest.mark.asyncio
async def test_expired_worker_cannot_report_delivery_success(harness):
    from deeptutor.services.companion.contracts import DeliveryResult

    due(harness)
    other = another_worker(harness)

    async def slow_delivery(*args, **kwargs):
        harness.clock.advance(minutes=2)
        assert other.claim_next("c1").turn_done
        return DeliveryResult(ok=True, status="web_only")

    harness.delivery.deliver = slow_delivery
    (result,) = await harness.scheduler.tick()
    assert result.status != "delivered"
    assert harness.scheduler.queue.get(result.event_id)["status"] == "running"


@pytest.mark.asyncio
async def test_scheduler_can_start_other_ready_work_while_one_model_is_busy(harness):
    import asyncio

    from deeptutor.services.companion.companions import CompanionInfo, StaticCompanionDirectory
    from deeptutor.services.companion.contracts import PartnerCandidate
    from deeptutor.services.companion.runtime import CompanionScheduler

    started = asyncio.Event()
    release = asyncio.Event()
    completed = asyncio.Event()

    async def serve(companion_id, trigger):
        if companion_id == "c1":
            started.set()
            await release.wait()
        else:
            completed.set()
        return PartnerCandidate("reply", content="答复")

    harness.brain.run_turn = serve
    scheduler = CompanionScheduler(
        harness.scheduler.store,
        StaticCompanionDirectory([CompanionInfo("c1", "u1"), CompanionInfo("c2", "u2")]),
        candidate=harness.brain,
        delivery=lambda: harness.delivery,
        now_ms=harness.clock,
    )
    due(harness)
    worker = asyncio.create_task(scheduler.run_forever(interval_s=120))
    try:
        await asyncio.wait_for(started.wait(), 5)
        scheduler.agreements.create(
            "u2",
            AgreementSpec("词汇", AgreementSchedule("once", TZ, at_ms=harness.clock() + 10_000)),
        )
        harness.clock.advance(minutes=1)
        scheduler.wake()
        await asyncio.wait_for(completed.wait(), 5)
        assert not release.is_set()
        release.set()

        async def drain():
            while len(harness.delivery.delivered) < 2:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(drain(), 5)
    finally:
        release.set()
        scheduler.stop()
        await asyncio.wait_for(worker, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("crash", [False, True])
async def test_user_interrupts_saved_draft_before_publish(harness, crash):
    due(harness)
    queue = harness.scheduler.queue
    worker = another_worker(harness)
    old = queue.claim_next("c1")
    assert queue.record_turn(old, "旧稿", [])
    receipt = receive(worker, "new", "换成概率题")
    assert not queue.is_current(old)
    if crash:
        harness.clock.advance(minutes=2)
    else:
        assert queue.defer(old, harness.clock(), detail="superseded", superseded=True)
    user = worker.claim_next("c1")
    assert user.event_id == receipt.event_id
    assert worker.finish(user, "delivered")
    harness.brain.reply = lambda _: "概率题"
    await harness.scheduler.tick()
    assert len(harness.brain.calls) == 1
    assert queue.submission_state(old.event_id)["turn_content"] == "概率题"
