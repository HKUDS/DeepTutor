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
from deeptutor.services.companion.mocks import MockBrain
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
    brain = MockBrain()
    scheduler = module_service.create_scheduler(now_ms=clock, candidate=brain)
    monkeypatch.setattr(module_service, "_scheduler", scheduler)
    return SimpleNamespace(
        manager=manager,
        scheduler=scheduler,
        clock=clock,
        brain=brain,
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
            success=lambda: bool(receipt), data=SimpleNamespace(message_id=receipt)
        )

    channel = FeishuChannel({"enabled": True, "allow_from": ["ou_owner"]}, MessageBus())
    channel._client = SimpleNamespace(
        im=SimpleNamespace(v1=SimpleNamespace(message=SimpleNamespace(create=create)))
    )
    instance = PartnerInstance(
        partner_id=pid,
        config=companion.manager.load_config(pid),
        channel_manager=SimpleNamespace(
            get_channel=lambda name: channel if name == "feishu" else None
        ),
    )
    monkeypatch.setitem(companion.manager._partners, pid, instance)
    get_companion_delivery_service().set_delivery_target(pid, "feishu:ou_owner")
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
    receipt = get_companion_delivery_service().receipt(pid, delivery_message_id(result.event_id))
    assert receipt["im_status"] == ("unknown" if unknown else "retry")
    assert not receipt["im_receipt"]
    assert len(calls) == 1 and calls[0][0] == "ou_owner"
    companion.clock.advance(minutes=10)
    restarted = module_service.create_scheduler(now_ms=companion.clock)
    monkeypatch.setattr(module_service, "_scheduler", restarted)
    await restarted.tick()
    receipt = get_companion_delivery_service().receipt(pid, delivery_message_id(result.event_id))
    if unknown:
        assert len(calls) == 1 and receipt["im_status"] == "unknown"
    else:
        assert calls == [calls[0], calls[0]]
        assert receipt["im_status"] == "delivered" and receipt["im_receipt"] == "om_final"
    assert len(companion.brain.calls) == 1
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
    seen = service.get_unread_state(pid)["latest_unread"]
    assert len(calls) == 1
    runner = PartnerRunner(pid, companion.manager.load_config(pid), MessageBus())
    client = model([{"content": "没错，秩是 1。", "finish_reason": "stop"}])
    with user_context(local_admin_user()):
        assert service.get_unread_state(pid)["unread_count"] == 0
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
    _once(companion, companion.clock() + 1000, "复习")
    companion.clock.advance(minutes=1)
    await companion.scheduler.tick()
    assert service.mark_read(pid, seen)["unread_count"] == 1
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
@pytest.mark.parametrize("change", ["unlink", "pause", "cancel", "quiet"])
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
    assert len(companion.brain.calls) == 1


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
    assert len(calls) == len(companion.brain.calls) == 1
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
    assert not companion.brain.calls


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
    assert result.status == "pending" and not companion.brain.calls
    assert path.read_text(encoding="utf-8") == "{"
