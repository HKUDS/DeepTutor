"""在持久化边界退出真实子进程，用原目录验证接管、去重与未知回执。"""

import asyncio
from datetime import datetime, timezone
import multiprocessing
import os
from types import SimpleNamespace

import pytest

from deeptutor.services.companion import module_service
from deeptutor.services.companion.contracts import (
    COMPANION_SESSION_KEY,
    AgreementSchedule,
    delivery_message_id,
)
from deeptutor.services.companion.mocks import MockCandidate
from deeptutor.services.companion.providers import PartnerDeliveryAdapter
from deeptutor.services.partners.companion_delivery import get_companion_delivery_service
from deeptutor.services.partners.interaction import session_sessions_dir
from deeptutor.services.partners.sessions import PartnerSessionStore
from tests.services.partners.conftest import partners_root as partners_root
from tests.services.partners.test_companion_turns import owner as owner

from .conftest import TZ
from .test_with_module_c import _once, bind_feishu
from .test_with_module_c import companion as companion

EXIT_AT_CHECKPOINT = 71


def _exit_during_delivery(db, now, stage):
    """模拟 OS 强制结束执行者。故障点之后的清理代码不会运行。"""
    runtime = module_service.create_scheduler(now_ms=lambda: now, candidate=MockCandidate())
    assert runtime.store.path.resolve() == db.resolve()
    inbox = runtime.queue
    event = inbox.claim_next()
    assert event is not None
    if stage == "effects":
        assert inbox.begin_tool(event, "partner_memorize")
    if stage in {"saved", "projected"}:
        assert inbox.record_turn(event, "保存时的原题", [])
    if stage == "projected":

        def exit_after_append(*args):
            os._exit(EXIT_AT_CHECKPOINT)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(PartnerDeliveryAdapter, "_save", exit_after_append)
            asyncio.run(
                runtime._delivery().deliver(
                    event.companion_id,
                    "保存时的原题",
                    message_id=delivery_message_id(event.event_id),
                    event=event,
                    user_id=event.user_id,
                    trigger_type="agreement_due",
                    timezone_name=TZ,
                )
            )
        raise AssertionError("未到达历史已写入、SQLite 尚未提交的中断点")
    os._exit(EXIT_AT_CHECKPOINT)


def _run_to_exit(target, *args):
    child = multiprocessing.get_context("spawn").Process(target=target, args=args)
    child.start()
    try:
        child.join(timeout=30)
        assert child.exitcode == EXIT_AT_CHECKPOINT
    finally:
        if child.is_alive():
            child.kill()
            child.join(timeout=5)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["claimed", "effects", "saved", "projected"])
async def test_process_exit_before_channel_commit(companion, stage, monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    runtime, clock = companion.scheduler, companion.clock
    _once(companion, clock() + 1000, "练习")
    clock.advance(minutes=1)
    assert runtime.timers.fire_due() == 1
    sessions = session_sessions_dir(companion.pid, companion.owner)
    published = clock()
    _run_to_exit(_exit_during_delivery, runtime.store.path, published, stage)
    assert not await runtime.tick()  # 租约有效时，重启也不能提前接管。
    clock.advance(minutes=2)
    restarted = module_service.create_scheduler(now_ms=clock, candidate=companion.candidate)
    await asyncio.gather(runtime.tick(), restarted.tick())
    assert not await restarted.tick()
    history = PartnerSessionStore(sessions).messages(COMPANION_SESSION_KEY)
    assert len(companion.candidate.calls) == int(stage == "claimed")
    if stage == "effects":
        assert not history
        [event] = restarted.queue.list_for_user(companion.owner.id)
        assert (event["status"], event["detail"]) == ("failed", "effects_unknown")
        return
    assert len(history) == 1
    if stage != "claimed":
        assert history[0]["content"] == "保存时的原题"
    delivery = get_companion_delivery_service()
    [msg] = delivery.unread_messages(companion.pid, actor=companion.owner)
    [receipt] = restarted.store.query("SELECT * FROM outbox")
    assert receipt["message_id"] == msg["message_id"] == history[0]["metadata"]["message_id"]
    assert receipt["web_at_ms"] == history[0]["metadata"]["web_at_ms"]
    assert (
        delivery.get_proactive_count_today(
            companion.pid,
            companion.owner.id,
            TZ,
            datetime.fromtimestamp(clock() / 1000, timezone.utc),
        )
        == 1
    )
    assert receipt["web_at_ms"] == (published if stage == "projected" else clock())


def _send_without_receipt(db, pid, uid, now):
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.partners.interaction import actor_for_account
    from deeptutor.services.partners.manager import get_partner_manager

    class LostReceipt:
        def pop(self, _):
            # SDK 测试端已经接到发送请求，回执还没有返回给服务。
            os._exit(EXIT_AT_CHECKPOINT)

    runtime = module_service.create_scheduler(now_ms=lambda: now, candidate=MockCandidate())
    assert runtime.store.path.resolve() == db.resolve()
    actor = actor_for_account(uid)
    with user_context(actor), pytest.MonkeyPatch.context() as patch:
        patch.setattr(module_service, "_scheduler", runtime)
        account = SimpleNamespace(manager=get_partner_manager(), pid=pid, owner=actor)
        bind_feishu(account, patch, LostReceipt())
        asyncio.run(runtime.tick())


@pytest.mark.asyncio
async def test_outstanding_send_after_process_exit_needs_reconciliation(
    companion, monkeypatch, tmp_path
):
    pytest.importorskip("lark_oapi")
    clock, pid = companion.clock, companion.pid
    _once(companion, clock() + 1000, "只发送一次")
    clock.advance(minutes=1)
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    _run_to_exit(
        _send_without_receipt, companion.scheduler.store.path, pid, companion.owner.id, clock()
    )
    service = get_companion_delivery_service()
    [msg] = service.unread_messages(pid, actor=companion.owner)
    store = companion.scheduler.store
    [pending] = store.query("SELECT * FROM outbox")
    assert pending["message_id"] == msg["message_id"] and pending["im_status"] == "sending"
    clock.advance(minutes=10)
    await companion.scheduler.tick()
    await companion.scheduler.tick()
    [receipt] = store.query("SELECT * FROM outbox")
    assert receipt["im_status"] == "unknown"
    assert receipt["im_attempts"] == 1
    [part] = store.query("SELECT * FROM outbox_parts")
    assert part["message_id"] == msg["message_id"] and not part["im_receipt"]
    assert not companion.candidate.calls
    assert len(companion.manager.get_history(pid, session_key=COMPANION_SESSION_KEY)) == 1


def _scan_and_claim(path, clock, barrier, result):
    from deeptutor.services.companion.companion_inbox import CompanionInbox
    from deeptutor.services.companion.store import CompanionStore
    from deeptutor.services.companion.timers import TimerService

    store = CompanionStore(path)
    inbox = CompanionInbox(store, now_ms=clock)
    barrier.wait(timeout=20)
    inserted = TimerService(store, now_ms=clock).fire_due()
    first = inbox.claim_next()
    barrier.wait(timeout=20)
    claims = [first]
    while event := inbox.claim_next():
        claims.append(event)
    result.put((inserted, claims))


def test_two_processes_share_timer_occurrences_and_task_capacity(harness):
    from collections import Counter

    from deeptutor.services.companion.events import Event, Target

    from .test_background_tasks import user

    runtime, clock = harness.scheduler, harness.clock
    for i in range(4):
        request = user(runtime, uid=f"u{i}", pid=f"p{i}")
        for j in range(3):
            runtime.tasks.delegate(request, str(j), f"整理材料 {j}")
        assert runtime.queue.finish(request, "delivered")
    for i in range(3):
        runtime.timers.create(
            Target("u1", "c1", f"topic-{i}"),
            AgreementSchedule("once", "UTC", at_ms=clock() + 1000),
            Event("refresh"),
        )
    clock.advance(minutes=1)
    ctx = multiprocessing.get_context("spawn")
    output, barrier = ctx.Queue(), ctx.Barrier(2)
    workers = [
        ctx.Process(target=_scan_and_claim, args=(runtime.store.path, clock, barrier, output))
        for _ in range(2)
    ]
    try:
        for worker in workers:
            worker.start()
        results = [output.get(timeout=30) for _ in workers]
        for worker in workers:
            worker.join(timeout=10)
            assert worker.exitcode == 0
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.kill()
                worker.join(timeout=5)

    assert sorted(n for n, _ in results) == [0, 3]
    running = [event for _, claims in results for event in claims]
    assert len(running) == len({event.event_id for event in running}) == 8
    tasks = [event for event in running if event.trigger_type == "task_start"]
    assert len(tasks) == 6
    assert max(Counter(event.user_id for event in tasks).values()) == 2
    assert runtime.queue.claim_next() is None
    clock.advance(minutes=2)
    resumed = runtime.queue.claim_next(event_id=tasks[0].event_id)
    assert resumed and resumed.attempts == 2
    assert not runtime.queue.finish(tasks[0], "completed")
    assert runtime.queue.is_current(resumed)
