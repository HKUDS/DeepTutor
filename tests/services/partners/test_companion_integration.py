"""同一时段的原题、约定、主动检查和任务回信，经过真实频道、执行器和投递层。"""

import asyncio
from types import SimpleNamespace

import pytest

from deeptutor.partners.bus.events import InboundMessage
from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec
from deeptutor.services.companion.providers import PartnerDeliveryAdapter
from deeptutor.services.partners.manager import get_partner_manager
from tests.services.companion.test_with_module_c import bind_feishu

from .test_companion_agreements import api as api
from .test_companion_autonomy import authorize
from .test_companion_channels import create
from .test_companion_follow_ups import QUESTION, answer
from .test_companion_follow_ups import scenario as scenario
from .test_companion_runtime import timed as timed
from .test_companion_tasks import call, delegate, message, receipt
from .test_companion_turns import model as model
from .test_companion_turns import owner as owner
from .test_companion_turns import runner as runner


@pytest.mark.asyncio
async def test_quote_and_chat_while_two_timers_and_a_task_finish(
    scenario, api, owner, runner, model, monkeypatch
):
    clock, runtime, original, restart = scenario
    pid = runner.partner_id
    runtime.agreements.delete(owner.id, original.agreement_id)
    math, thesis = create(api, "线代"), create(api, "毕设")
    calls = bind_feishu(
        SimpleNamespace(manager=get_partner_manager(), pid=pid, owner=owner),
        monkeypatch,
        ["om_first", "om_second", "om_third"],
    )
    first = AgreementSpec("秩", AgreementSchedule("once", "UTC", at_ms=clock() + 1000))
    runtime.agreements.create(owner.id, first, companion_id=pid, topic=math)
    runtime.agreements.create(owner.id, original.spec, companion_id=pid, topic=math)
    authorize(api, topic=thesis, at="20:00")
    clock.advance(minutes=0.5)
    model(answer(QUESTION))
    await runtime.tick()
    assert len(calls) == 1

    task = await delegate(model, owner, runner, topic=thesis, goal="列出对照表")
    client = model(
        call("update_task", task_id=task["task_id"], instruction="标明来源"),
        answer("已收到。"),
    )
    await runner.process_message(message(owner, "表里加上来源", "add", thesis))
    assert receipt(client)["revision"] == 2
    work = runtime.queue.claim_next()
    assert work.trigger_type == "task_start"
    clock.advance(minutes=0.5)
    assert runtime.timers.fire_due() == 2
    client = model(answer("表格来自材料 A。"))
    assert (await runtime.execute(work)).status == "completed"
    assert "标明来源" in str(client.calls[0]["messages"])

    # 重新启动时两条频道都在等处理。此时两个端各来一条消息。
    runtime = restart()
    model(answer("今晚整理表格。"))
    await runner.process_message(message(owner, "今晚有什么安排？", "chat", thesis))
    client = model(answer("对，两个主元。"))
    quoted = InboundMessage(
        "feishu",
        "ou_owner",
        "ou_owner",
        "秩是 2",
        metadata={"chat_type": "p2p", "message_id": "om_reply", "parent_id": "om_first"},
    )
    consumer = asyncio.create_task(runner.run())
    try:
        await runner.bus.publish_inbound(quoted)
        async with asyncio.timeout(5):
            while True:
                reply = await runner.bus.consume_outbound()
                if not (reply.metadata.get("_thinking_notice") or reply.metadata.get("_progress")):
                    break
        assert reply.content == "对，两个主元。"
        context = str(client.calls[0]["messages"])
        assert QUESTION in context and "表格" not in context
    finally:
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)

    # 就绪事件之间允许不同的执行顺序，按本次领到的信提供模型响应。
    remaining = {
        "agreement_due": answer("新题：零矩阵的秩是多少？"),
        "heartbeat_due": call("stay_quiet"),
        "task_completed": answer("表格完成，来源为材料 A。"),
    }
    for _ in range(3):
        event = runtime.queue.claim_next()
        client = model(remaining.pop(event.trigger_type))
        outcome = await runtime.execute(event)
        if event.trigger_type == "heartbeat_due":
            assert outcome.detail == "silent"
        else:
            assert outcome.status == "delivered"
    assert not await restart().tick()
    assert len(calls) == 3

    def history(topic):
        rows = api.get(f"/partners/{pid}/history", params={"session_key": topic}).json()
        return [row["content"] for row in rows]

    assert history(math) == [QUESTION, "秩是 2", "对，两个主元。", "新题：零矩阵的秩是多少？"]
    assert history(thesis)[-3:] == [
        "今晚有什么安排？",
        "今晚整理表格。",
        "表格完成，来源为材料 A。",
    ]
    assert not history("companion:main")
    client = model(call("list_tasks"), answer("已完成。"))
    await runner.process_message(message(owner, "查一下任务", "status", thesis))
    [saved] = receipt(client)["tasks"]
    assert saved["task_id"] == task["task_id"] and saved["status"] == "completed"
    assert saved["revision"] == saved["applied_revision"] == 2


@pytest.mark.asyncio
async def test_new_input_before_publication_replaces_draft_and_its_follow_up(
    scenario, api, owner, runner, model, monkeypatch
):
    from deeptutor.services.companion.contracts import DeliveryResult

    from .test_companion_follow_ups import grant, propose

    clock, runtime, agreement, restart = scenario
    grant(runtime, agreement)
    client = model(propose(), answer("旧题"), answer("了解。"), answer("新题"))

    async def offline(*args, **kwargs):
        return DeliveryResult(False, "failed_fallback_web", error_code="delivery_unavailable")

    clock.advance(minutes=1)
    with monkeypatch.context() as patch:
        patch.setattr(PartnerDeliveryAdapter, "deliver", offline)
        (waiting,) = await runtime.tick()
        assert waiting.status == "turn_done"

    await runner.process_message(message(owner, "我刚练过求秩，换个主题吧。"))
    clock.advance(minutes=2)
    runtime = restart()
    (end,) = await runtime.tick()
    assert end.status == "delivered" and end.event_id == waiting.event_id
    rows = api.get(
        f"/partners/{runner.partner_id}/history", params={"session_key": agreement.topic}
    ).json()
    assert [row["content"] for row in rows] == ["我刚练过求秩，换个主题吧。", "了解。", "新题"]
    assert client.call_count == 4
    clock.advance(minutes=31)
    assert not await runtime.tick()


@pytest.mark.asyncio
async def test_model_timeout_retries_one_occurrence_without_moving_tomorrow(scenario):
    from deeptutor.services.companion import module_service
    from deeptutor.services.companion.mocks import MockCandidate

    clock, _, agreement, restart = scenario
    cancelled = asyncio.Event()

    async def stall(trigger):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    candidate = MockCandidate(reply=stall)
    runtime = module_service.create_scheduler(
        now_ms=clock, candidate=candidate, turn_timeout_s=0.05
    )
    clock.advance(minutes=1)
    (failed,) = await runtime.tick()
    assert cancelled.is_set() and failed.status == "pending"
    clock.advance(minutes=2)
    candidate.reply = lambda trigger: "按时复习"
    runtime = module_service.create_scheduler(now_ms=clock, candidate=candidate)
    (done,) = await runtime.tick()
    assert done.status == "delivered" and done.event_id == failed.event_id
    assert [trigger.event_id for trigger in candidate.calls] == [done.event_id, done.event_id]
    tomorrow = restart().agreements.get(agreement.user_id, agreement.agreement_id)
    assert tomorrow.next_run_at_ms == agreement.next_run_at_ms + 86_400_000


@pytest.mark.asyncio
async def test_reply_after_history_write_keeps_web_and_im_identical(
    scenario, owner, runner, model, monkeypatch
):
    from deeptutor.services.companion.contracts import delivery_message_id
    from deeptutor.services.partners.interaction import session_store_for

    clock, runtime, agreement, restart = scenario
    calls = bind_feishu(
        SimpleNamespace(manager=get_partner_manager(), pid=runner.partner_id, owner=owner),
        monkeypatch,
        ["om_saved"],
    )
    clock.advance(minutes=1)
    assert runtime.timers.fire_due() == 1
    event = runtime.queue.claim_next()
    assert runtime.queue.record_turn(event, QUESTION, [])
    message_id = delivery_message_id(event.event_id)
    history = session_store_for(runner.partner_id, owner)

    class Crash(BaseException):
        pass

    def crash_before_commit(*args):
        raise Crash

    with monkeypatch.context() as patch:
        patch.setattr(PartnerDeliveryAdapter, "_save", crash_before_commit)
        with pytest.raises(Crash):
            await runtime._delivery().deliver(
                runner.partner_id,
                QUESTION,
                message_id=message_id,
                event=event,
                user_id=owner.id,
                trigger_type="agreement_due",
                timezone_name="UTC",
            )
    # 进程在写入会话后退出，SQLite 尚未提交，下一位执行者先接到用户的回答。
    clock.advance(minutes=2)
    runtime = restart()
    client = model(answer("对了。"), answer("这是另一道题。"))
    await runner.process_message(message(owner, "秩是 2"))
    await runtime.tick()
    assert [r["content"] for r in history.messages(agreement.topic)] == [
        QUESTION,
        "秩是 2",
        "对了。",
    ]
    assert len(calls) == 1 and QUESTION in calls[0][2]
    assert client.call_count == 1
