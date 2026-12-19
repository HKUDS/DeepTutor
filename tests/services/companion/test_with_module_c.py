"""通过真实主会话和未读接口验证调度、限额、恢复与投递。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from deeptutor.services.companion import module_service
from deeptutor.services.companion.contracts import (
    AgreementSchedule,
    AgreementSpec,
    delivery_message_id,
)
from deeptutor.services.companion.mocks import MockCandidate
from deeptutor.services.companion.providers import PartnerDeliveryAdapter
from tests.services.partners.conftest import partners_root as partners_root
from tests.services.partners.test_companion_turns import model as model
from tests.services.partners.test_companion_turns import owner as owner

from .conftest import TZ, Clock, local_ms


@pytest.fixture
def companion(owner, monkeypatch):
    from deeptutor.services.companion.identities import get_or_create_companion
    from deeptutor.services.partners import get_partner_manager

    manager = get_partner_manager()
    identity = get_or_create_companion(owner)
    identity.config.disturbance_cap = 2
    manager.save_config(identity.partner_id, identity.config, auto_start=False)
    clock = Clock(local_ms(2026, 12, 7, 10))
    candidate = MockCandidate()
    scheduler = module_service.create_scheduler(now_ms=clock, candidate=candidate)
    monkeypatch.setattr(module_service, "_scheduler", scheduler)
    return SimpleNamespace(
        manager=manager,
        scheduler=scheduler,
        clock=clock,
        candidate=candidate,
        pid=identity.partner_id,
        owner=owner,
    )


def _once(companion, at_ms: int, content: str):
    return companion.scheduler.agreements.create(
        companion.owner.id,
        AgreementSpec(content=content, schedule=AgreementSchedule(kind="once", tz=TZ, at_ms=at_ms)),
        companion_id=companion.pid,
    ).agreement


@pytest.mark.asyncio
async def test_delivery_is_visible_once_and_counts_toward_owner_cap(companion) -> None:
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    scheduler = companion.scheduler
    for minute, text in ((30, "背单词"), (31, "复习线代"), (32, "做一题")):
        _once(companion, local_ms(2026, 12, 7, 10, minute), text)
    companion.clock.now = local_ms(2026, 12, 7, 10, 40)
    outcomes = await scheduler.tick()

    assert [o.status for o in outcomes] == ["delivered", "delivered", "skipped"]
    assert outcomes[2].detail == "skip_cap"
    first = scheduler.queue.get(outcomes[0].event_id)
    assert first["message_id"] == delivery_message_id(first["event_id"])
    assert first["delivery_status"] == "web_only"

    service = get_companion_delivery_service()
    assert service.get_unread_state(companion.pid)["unread_count"] == 2
    messages = companion.manager.get_history(companion.pid, session_key="companion:main")
    assert [m.get("content") for m in messages if m.get("role") == "assistant"] == [
        "[agreement_due] 背单词",
        "[agreement_due] 复习线代",
    ]

    # Re-delivering the same event is a no-op on C's side.
    again = await service.deliver_proactive_message(
        companion.pid,
        "[agreement_due] 背单词",
        message_id=first["message_id"],
        trigger_type="agreement_due",
    )
    assert again.ok
    assert service.get_unread_state(companion.pid)["unread_count"] == 2


def bind_channel(companion, monkeypatch, channel, name, recipient, settings):
    from deeptutor.services.partners.manager import PartnerInstance

    pid = companion.pid
    config = companion.manager.load_config(pid)
    config.primary_channel = name
    config.channel_recipients = {name: recipient}
    config.channels[name] = {"enabled": True, **settings}
    companion.manager.save_config(pid, config, auto_start=False)
    instance = PartnerInstance(
        partner_id=pid,
        config=config,
        channel_manager=SimpleNamespace(channels={name: channel}),
    )
    monkeypatch.setitem(companion.manager._partners, pid, instance)


def receipt_for(companion, event_id):
    [row] = companion.scheduler.store.query("SELECT * FROM outbox WHERE event_id=?", (event_id,))
    return dict(row)


def bind_feishu(companion, monkeypatch, receipts):
    pytest.importorskip("lark_oapi")
    from deeptutor.partners.bus.queue import MessageBus
    from deeptutor.partners.channels.feishu import FeishuChannel
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service
    from deeptutor.services.partners.links import issue_link_code, redeem_link_code
    from deeptutor.services.partners.manager import PartnerInstance

    pid = companion.pid
    code = issue_link_code(pid, companion.owner.id)
    assert (
        redeem_link_code(pid, code.code, channel="feishu", sender_id="ou_owner")
        == companion.owner.id
    )
    calls = []

    def create(req):
        body = req.request_body
        calls.append((body.receive_id, body.uuid, body.content))
        receipt = receipts.pop(0)
        if isinstance(receipt, Exception):
            raise receipt
        return SimpleNamespace(
            success=lambda: bool(receipt),
            code=503,
            msg="temp",
            get_log_id=lambda: "test",
            data=SimpleNamespace(message_id=receipt),
        )

    channel = FeishuChannel({"enabled": True, "allow_from": ["ou_owner"]}, MessageBus())
    channel._client = SimpleNamespace(
        im=SimpleNamespace(v1=SimpleNamespace(message=SimpleNamespace(create=create)))
    )
    bind_channel(
        companion,
        monkeypatch,
        channel,
        "feishu",
        "ou_owner",
        {"app_id": "test", "app_secret": "test"},
    )
    return calls


@pytest.mark.asyncio
@pytest.mark.parametrize("unknown", [False, True])
async def test_retry_only_confirmed_failure_and_preserve_web_after_restart(
    companion, monkeypatch, unknown
):
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    calls = bind_feishu(companion, monkeypatch, [TimeoutError() if unknown else None, "om_final"])
    pid = companion.pid
    _once(companion, companion.clock() + 1000, "背单词")
    companion.clock.advance(minutes=1)
    (result,) = await companion.scheduler.tick()
    receipt = receipt_for(companion, result.event_id)
    assert receipt["im_status"] == ("unknown" if unknown else "retry")
    assert not companion.scheduler.store.query("SELECT * FROM outbox_parts WHERE im_receipt!=''")
    assert len(calls) == 1 and calls[0][0] == "ou_owner"
    companion.clock.advance(minutes=10)
    restarted = module_service.create_scheduler(now_ms=companion.clock)
    monkeypatch.setattr(module_service, "_scheduler", restarted)
    await restarted.tick()
    receipt = receipt_for(companion, result.event_id)
    assert calls == [calls[0], calls[0]]
    assert receipt["im_status"] == "delivered"
    [part] = restarted.store.query("SELECT * FROM outbox_parts")
    assert part["im_receipt"] == "om_final"
    assert len(companion.candidate.calls) == 1
    assert len(companion.manager.get_history(pid, session_key="companion:main")) == 1
    assert get_companion_delivery_service().get_unread_state(pid)["unread_count"] == 1


@pytest.mark.asyncio
async def test_selected_private_reply_uses_main_and_unread_is_scoped(companion, monkeypatch, model):
    from deeptutor.multi_user.paths import local_admin_user, user_context
    from deeptutor.partners.bus.events import InboundMessage
    from deeptutor.partners.bus.queue import MessageBus
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service
    from deeptutor.services.partners.runtime import PartnerRunner

    pid = companion.pid
    calls = bind_feishu(companion, monkeypatch, ["om_first", "om_second"])
    _once(companion, companion.clock() + 1000, "矩阵的秩是多少")
    companion.clock.advance(minutes=1)
    await companion.scheduler.tick()
    service = get_companion_delivery_service()
    assert service.get_unread_state(pid, actor=companion.owner)["unread_count"] == 1
    assert len(calls) == 1
    runner = PartnerRunner(pid, companion.manager.load_config(pid), MessageBus())
    client = model([{"content": "没错，秩是 1。", "finish_reason": "stop"}])
    with user_context(local_admin_user()):
        assert service.get_unread_state(pid, actor=local_admin_user())["unread_count"] == 0
        await runner._handle_inbound(
            InboundMessage(
                "feishu",
                "ou_owner",
                "ou_owner",
                "答案是 1",
                metadata={"chat_type": "p2p", "message_id": "om_a"},
            )
        )
    assert "矩阵的秩是多少" in str(client.calls[0]["messages"])
    assert [
        m["content"] for m in companion.manager.get_history(pid, session_key="companion:main")
    ] == ["[agreement_due] 矩阵的秩是多少", "答案是 1", "没错，秩是 1。"]
    assert service.get_unread_state(pid, actor=companion.owner)["unread_count"] == 0
    _once(companion, companion.clock() + 1000, "复习")
    companion.clock.advance(minutes=1)
    await companion.scheduler.tick()
    assert service.get_unread_state(pid, actor=companion.owner)["unread_count"] == 1
    assert service.mark_companion_read(pid, companion.owner)["unread_count"] == 0
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_worker_keeps_its_own_clock_after_another_scheduler_starts(companion, monkeypatch):
    second = module_service.create_scheduler(now_ms=lambda: companion.clock() + 1500)
    monkeypatch.setattr(module_service, "_scheduler", second)
    _once(companion, companion.clock() + 1000, "写入时钟")
    companion.clock.advance(minutes=1)
    await companion.scheduler.tick()
    [row] = second.store.query("SELECT web_at_ms FROM outbox")
    assert row["web_at_ms"] == companion.clock()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["unlink", "pause", "cancel", "skip_once", "quiet"])
async def test_before_retry_recheck_consent_and_quiet_time(companion, monkeypatch, change):
    from dataclasses import replace

    from deeptutor.services.partners.links import issue_link_code, redeem_link_code, remove_link

    calls = bind_feishu(companion, monkeypatch, [None, "om_final"])
    pid = companion.pid
    scheduler = companion.scheduler
    settings = scheduler.queue.get_settings(pid)
    item = _once(companion, companion.clock() + 1000, "测试提醒")
    companion.clock.advance(minutes=1)
    await scheduler.tick()
    if change == "unlink":
        assert remove_link(pid, companion.owner.id, "feishu:ou_owner")
        code = issue_link_code(pid, companion.owner.id)
        redeem_link_code(pid, code.code, channel="feishu", sender_id="ou_owner")
    elif change == "pause":
        scheduler.queue.save_settings(replace(settings, paused=True))
    elif change == "cancel":
        scheduler.agreements.delete(companion.owner.id, item.agreement_id)
    elif change == "skip_once":
        from deeptutor.services.companion.management import AgreementRequest, manage_agreement

        [listed] = manage_agreement(AgreementRequest(action="list"))["agreements"]
        assert listed["scheduled_at"] == "2026-12-07T10:00:01+08:00"
        skip = AgreementRequest(
            action="skip_once",
            agreement_id=item.agreement_id,
            scheduled_at=listed["scheduled_at"],
            revision=listed["revision"],
        )
        assert manage_agreement(skip)["outcome"] == "delivered"
        assert len(companion.manager.get_history(pid, session_key="companion:main")) == 1
    else:
        scheduler.queue.save_settings(replace(settings, quiet_start="09:00", quiet_end="11:00"))
    companion.clock.advance(minutes=2)
    await scheduler.tick()
    [row] = scheduler.store.query("SELECT im_status FROM outbox")
    assert row["im_status"] == ("retry" if change == "quiet" else "cancelled")
    assert len(calls) == 1
    companion.clock.advance(minutes=60)
    await scheduler.tick()
    assert len(calls) == (2 if change == "quiet" else 1)
    assert len(companion.candidate.calls) == 1


@pytest.mark.asyncio
async def test_crash_after_web_append_recovers_only_one_im_delivery(companion, monkeypatch):
    import asyncio

    calls = bind_feishu(companion, monkeypatch, ["om_saved"])
    scheduler = companion.scheduler
    _once(companion, companion.clock() + 1000, "进程切换")
    companion.clock.advance(minutes=1)
    monkeypatch.setattr(scheduler.queue, "finish", lambda *a, **kw: False)
    await scheduler.tick()
    assert not calls
    companion.clock.advance(minutes=5)
    restarted = module_service.create_scheduler(now_ms=companion.clock)
    await asyncio.gather(restarted.tick(), scheduler.tick())
    assert len(calls) == len(companion.candidate.calls) == 1
    assert len(companion.manager.get_history(companion.pid, session_key="companion:main")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("visible", [False, True])
async def test_recover_after_state_or_history_before_sqlite_commit(companion, monkeypatch, visible):
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service
    from deeptutor.services.partners.sessions import PartnerSessionStore

    class Crash(BaseException):
        pass

    scheduler = companion.scheduler
    pid = companion.pid
    _once(companion, companion.clock() + 1000, "测试发布")
    companion.clock.advance(minutes=1)
    scheduler.timers.fire_due()
    event = scheduler.queue.claim_next(pid)
    assert scheduler.queue.record_turn(event, "原文", [])
    original = PartnerSessionStore.project_turn

    def interrupt(self, *args, **kwargs):
        if visible:
            original(self, *args, **kwargs)
        raise Crash

    with monkeypatch.context() as patch:
        patch.setattr(PartnerSessionStore, "project_turn", interrupt)
        with pytest.raises(Crash):
            await scheduler._delivery().deliver(
                pid,
                "原文",
                message_id=delivery_message_id(event.event_id),
                event=event,
                user_id=companion.owner.id,
                trigger_type="agreement_due",
                timezone_name=TZ,
            )
    service = get_companion_delivery_service()
    initial_time = companion.clock()
    if visible:
        service.mark_companion_read(pid, companion.owner)
    companion.clock.advance(minutes=3)
    restart = module_service.create_scheduler(now_ms=companion.clock)
    await restart.tick()
    [row] = scheduler.store.query("SELECT web_at_ms FROM outbox")
    assert row["web_at_ms"] == (initial_time if visible else companion.clock())
    assert scheduler.queue.get(event.event_id)["status"] == "delivered"
    assert (
        restart._delivery().get_proactive_count_today(
            pid, user_id=companion.owner.id, timezone_name=TZ
        )
        == 1
    )
    assert service.get_unread_state(pid)["unread_count"] == (0 if visible else 1)
    [message] = companion.manager.get_history(pid, session_key="companion:main")
    assert message["content"] == "原文"
    assert not companion.candidate.calls


@pytest.mark.asyncio
async def test_corrupt_quota_never_bypasses_the_cap(companion):
    from deeptutor.services.partners.companion_delivery import (
        _state_path,
        resolve_companion_actor_id,
    )

    path = _state_path(companion.pid, resolve_companion_actor_id(companion.pid, companion.owner))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{", encoding="utf-8")
    _once(companion, companion.clock() + 1000, "未读")
    companion.clock.advance(minutes=1)
    [result] = await companion.scheduler.tick()
    assert result.status == "pending" and not companion.candidate.calls
    assert path.read_text(encoding="utf-8") == "{"


@pytest.mark.asyncio
@pytest.mark.parametrize("ambiguous", [False, True])
async def test_feishu_retries_only_missing_segments(companion, monkeypatch, ambiguous):
    from deeptutor.partners.channels.feishu import FeishuChannel

    calls = bind_feishu(
        companion, monkeypatch, ["om_a", TimeoutError() if ambiguous else None, "om_b"]
    )
    monkeypatch.setattr(FeishuChannel, "_detect_msg_format", lambda *_: "card")
    monkeypatch.setattr(FeishuChannel, "_split_elements_by_table_limit", lambda *_: [["A"], ["B"]])
    _once(companion, companion.clock() + 1000, "两段")
    companion.clock.advance(minutes=1)
    scheduler = companion.scheduler
    [event] = await scheduler.tick()
    assert len(calls) == 2 and calls[0][1] != calls[1][1]
    companion.clock.advance(minutes=1)
    await scheduler.tick()
    assert len(calls) == 3 and calls[1] == calls[2]
    rows = scheduler.store.query("SELECT * FROM outbox_parts ORDER BY part_index")
    assert [r["im_receipt"] for r in rows] == ["om_a", "om_b"]
    assert {r["message_id"] for r in rows} == {delivery_message_id(event.event_id)}
    assert len(companion.candidate.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["elapsed", "content", "midnight", "no_proof"])
async def test_ambiguous_feishu_requires_proof_and_original_day(companion, monkeypatch, change):
    calls = bind_feishu(companion, monkeypatch, [TimeoutError(), "should_not_send"])
    _once(companion, companion.clock() + 1000, "题目")
    companion.clock.advance(minutes=1)
    scheduler = companion.scheduler
    [event] = await scheduler.tick()
    original = receipt_for(companion, event.event_id)
    assert original["im_status"] == "unknown"
    assert original["first_attempt_at_ms"] == original["web_at_ms"] == companion.clock()
    if change == "content":
        with scheduler.store.tx() as conn:
            conn.execute("UPDATE events SET turn_content='changed'")
    if change == "no_proof":
        with scheduler.store.tx() as conn:
            conn.execute("DELETE FROM outbox_parts")
    companion.clock.advance(minutes={"elapsed": 60, "midnight": 900}.get(change, 1))
    await scheduler.tick()
    row = receipt_for(companion, event.event_id)
    assert row["im_status"] == ("cancelled" if change == "midnight" else "unknown")
    assert not row["next_try_ms"] and len(calls) == 1


@pytest.mark.asyncio
async def test_three_attempt_limit_and_failed_log(companion, monkeypatch):
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    calls = bind_feishu(companion, monkeypatch, [None, None, None])
    _once(companion, companion.clock() + 1000, "题目")
    companion.clock.advance(minutes=1)
    scheduler = companion.scheduler
    [event] = await scheduler.tick()
    for delay in (1, 5):
        assert (
            receipt_for(companion, event.event_id)["next_try_ms"]
            == companion.clock() + delay * 60000
        )
        companion.clock.advance(minutes=delay)
        await scheduler.tick()
    companion.clock.advance(minutes=60)
    await scheduler.tick()
    row = receipt_for(companion, event.event_id)
    assert len(calls) == row["im_attempts"] == 3 and row["im_status"] == "failed"
    service = get_companion_delivery_service()
    [record] = service.get_delivery_logs(companion.pid)
    assert record["status"] == "failed" and record["error_code"] == "provider_5xx"
    assert record["retry_count"] == 2 and "_outbox" not in record
    assert service.get_unread_state(companion.pid)["unread_count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [None, TimeoutError(), ValueError("invalid request")])
async def test_weixin_single_delivery_or_unknown_never_replays(companion, monkeypatch, error):
    import time
    from unittest.mock import AsyncMock

    from deeptutor.partners.bus.queue import MessageBus
    from deeptutor.partners.channels.weixin import WeixinChannel, WeixinConfig
    from deeptutor.services.partners.links import issue_link_code, redeem_link_code

    pid = companion.pid
    code = issue_link_code(pid, companion.owner.id)
    redeem_link_code(pid, code.code, channel="weixin", sender_id="wx-owner")
    channel = WeixinChannel(
        WeixinConfig.model_validate({"enabled": True, "token": "test"}), MessageBus()
    )
    channel._client = object()
    channel._token = "test"
    channel._context_tokens["wx-owner"] = "test"
    channel._context_token_at["wx-owner"] = time.time()
    channel._get_typing_ticket = AsyncMock(return_value="")
    channel._api_post = AsyncMock(return_value={"ret": 0}, side_effect=error)
    bind_channel(companion, monkeypatch, channel, "weixin", "wx-owner", {"token": "test"})
    _once(companion, companion.clock() + 1000, "题目")
    companion.clock.advance(minutes=1)
    [event] = await companion.scheduler.tick()
    companion.clock.advance(minutes=20)
    await companion.scheduler.tick()
    row = receipt_for(companion, event.event_id)
    assert row["im_status"] == (
        "delivered" if error is None else "unknown" if isinstance(error, TimeoutError) else "failed"
    )
    channel._api_post.assert_awaited_once()
    assert channel._api_post.await_args.args[1]["msg"]["client_id"]
    assert not row["next_try_ms"]


@pytest.mark.asyncio
async def test_slow_send_does_not_own_chat_or_allow_legacy_resend(companion, monkeypatch):
    import asyncio
    from datetime import datetime, timezone

    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    bind_feishu(companion, monkeypatch, ["om_sent"])
    scheduler = companion.scheduler
    service = get_companion_delivery_service()
    started, release = asyncio.Event(), asyncio.Event()
    original = service.send_once

    async def slow_send(*args):
        started.set()
        await release.wait()
        return await original(*args)

    monkeypatch.setattr(service, "send_once", slow_send)
    _once(companion, companion.clock() + 1000, "题目")
    companion.clock.advance(minutes=1)
    task = asyncio.create_task(scheduler.tick())
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        [row] = scheduler.store.query("SELECT * FROM outbox")
        assert row["im_status"] == "sending"
        pid = companion.pid
        receipt = scheduler.queue.enqueue_user(
            user_id=companion.owner.id,
            companion_id=pid,
            session_key="companion:main",
            channel="web",
            submission_id="during",
            content="继续",
            payload={},
            reserved=True,
        )
        event = scheduler.queue.claim_next(pid, event_id=receipt.event_id)
        assert event and scheduler.queue.finish(event, "delivered")
        again = await service.deliver_proactive_message(
            pid,
            "相同消息",
            message_id=row["message_id"],
            now=datetime.fromtimestamp(companion.clock() / 1000 + 120, timezone.utc),
        )
        assert again.status == "in_progress"
    finally:
        release.set()
        await task


@pytest.mark.asyncio
async def test_expired_attempt_cannot_overwrite_new_receipt(companion, monkeypatch):
    from deeptutor.services.partners.companion_outbox import CompanionOutbox, FeishuParts

    calls = bind_feishu(companion, monkeypatch, ["om_new"])
    scheduler = companion.scheduler
    scheduler.on_tick = None
    _once(companion, companion.clock() + 1000, "测试")
    companion.clock.advance(minutes=1)
    [event] = await scheduler.tick()
    row = receipt_for(companion, event.event_id)
    worker = CompanionOutbox(scheduler.store, companion.clock, scheduler.can_notify)
    old = worker._claim(row["message_id"])
    assert worker._claim(row["message_id"]) is None
    import json

    content = scheduler.queue.submission_state(event.event_id)["turn_content"]
    FeishuParts(scheduler.store, companion.clock, old).begin(
        1, "text", json.dumps({"text": content}, ensure_ascii=False)
    )
    companion.clock.advance(minutes=2)
    await worker.flush()
    assert receipt_for(companion, event.event_id)["im_status"] == "unknown" and not calls
    companion.clock.advance(minutes=1)
    await worker.flush()
    assert receipt_for(companion, event.event_id)["im_status"] == "delivered" and len(calls) == 1
    with scheduler.store.tx() as conn:
        assert worker._complete(conn, old, {"ok": False, "error_code": "late"}) is None
    [part] = scheduler.store.query("SELECT im_receipt FROM outbox_parts")
    assert part["im_receipt"] == "om_new"


@pytest.mark.asyncio
async def test_reply_before_im_defers_then_cancels_this_occurrence(companion, monkeypatch):
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    calls = bind_feishu(companion, monkeypatch, ["must_not_send"])
    pid, scheduler = companion.pid, companion.scheduler
    flush = scheduler.on_tick
    scheduler.on_tick = None
    agreement = _once(companion, companion.clock() + 1000, "一道题")
    companion.clock.advance(minutes=1)
    [event] = await scheduler.tick()
    receipt = scheduler.queue.enqueue_user(
        user_id=companion.owner.id,
        companion_id=pid,
        session_key="companion:main",
        channel="web",
        submission_id="skip",
        content="今晚算了",
        payload={"skip_once": "once"},
        reserved=True,
    )
    await flush()
    assert receipt_for(companion, event.event_id)["next_try_ms"] > companion.clock()
    active = scheduler.queue.claim_next(pid, event_id=receipt.event_id)
    with scheduler.store.tx() as conn:
        assert scheduler.queue.owns_current(conn, active)
        assert (
            scheduler.agreements.skip_once(conn, agreement, agreement.next_run_at_ms) == "delivered"
        )
    scheduler.queue.finish(active, "delivered")
    await flush()
    row = receipt_for(companion, event.event_id)
    assert not calls and row["im_status"] == "cancelled" and not row["im_attempts"]
    [record] = get_companion_delivery_service().get_delivery_logs(pid)
    assert record["status"] == "cancelled"
    assert len(companion.manager.get_history(pid, session_key="companion:main")) == 1


@pytest.mark.asyncio
async def test_non_leader_timeout_returns_original_id_without_second_delivery(
    companion, monkeypatch
):
    from unittest.mock import AsyncMock, Mock

    from deeptutor.api.routers import partners as api

    submit = AsyncMock()
    coordinator = SimpleNamespace(
        leader_id=AsyncMock(return_value="leader"), submit_background_command=submit
    )
    container = SimpleNamespace(
        settings=SimpleNamespace(backend_workers=2), worker_id="other", coordinator=coordinator
    )
    monkeypatch.setattr(api, "get_application_container", lambda: container)
    loop = SimpleNamespace(time=Mock(side_effect=[0, 21]))
    monkeypatch.setattr(api, "asyncio", SimpleNamespace(get_running_loop=lambda: loop))
    local = AsyncMock()
    monkeypatch.setattr(api, "deliver_proactive_message", local)
    result = await api.post_companion_test_delivery(companion.pid)
    assert result["status"] == "in_progress"
    submit.assert_awaited_once()
    assert result["message_id"] == submit.await_args.args[1]["message_id"]
    local.assert_not_awaited()
