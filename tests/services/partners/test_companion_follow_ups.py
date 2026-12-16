"""一次授权跟进走真实学伴、收件箱和主会话，仅替换模型与外部渠道。"""

import pytest

from deeptutor.services.companion import module_service
from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY, agreement_event_id
from deeptutor.services.partners.companion_delivery import get_companion_delivery_service
from deeptutor.services.partners.interaction import session_store_for

from .test_companion_runtime import timed as timed
from .test_companion_turns import model as model
from .test_companion_turns import owner as owner
from .test_companion_turns import runner as runner
from .test_companion_turns import tool_round

pytestmark = pytest.mark.asyncio
QUESTION = "二阶单位矩阵的秩是多少？"
HINT = "先看有几个主元。"


def propose():
    return tool_round("set_follow_up", '{"after":30,"reason":"看看矩阵题是否还需要提示"}')


def answer(text):
    return [{"content": text, "finish_reason": "stop"}]


def tools(call):
    return {t["function"]["name"] for t in call["tools"]}


@pytest.fixture
def scenario(timed, monkeypatch):
    clock, _, agreement, _ = timed

    def restart():
        runtime = module_service.create_scheduler(now_ms=clock)
        monkeypatch.setattr(module_service, "_scheduler", runtime)
        return runtime

    return clock, restart(), agreement, restart


def receipt(runtime, event_id):
    [row] = runtime.store.query("SELECT * FROM outbox WHERE event_id=?", (event_id,))
    return row


def grant(runtime, agreement):
    return runtime.follow_ups.authorize_once(agreement.user_id, agreement)


async def test_permission_is_for_one_occurrence_and_starts_at_publication(
    scenario, owner, runner, model
):
    clock, runtime, agreement, restart = scenario
    source = grant(runtime, agreement)
    assert source == agreement_event_id(agreement.agreement_id, agreement.next_run_at_ms)
    assert grant(runtime, agreement) == source
    clock.advance(minutes=3)
    client = model(propose(), answer(QUESTION), answer("明天的题"))
    (out,) = await runtime.tick()
    assert out.status == "delivered"
    assert tools(client.calls[0]) == {"partner_read", "partner_search", "set_follow_up"}
    assert "已提出" in str(client.calls[1]["messages"][-1]["content"])
    message = receipt(runtime, out.event_id)
    timer = restart().timers.get("follow_up:" + source)
    assert timer.origin_ref == source and timer.event.type == "follow_up_due"
    assert timer.target.topic == COMPANION_SESSION_KEY and timer.target.user_id == owner.id
    assert (
        timer.schedule.kind == "once" and timer.next_fire_at_ms == message["web_at_ms"] + 1_800_000
    )
    assert timer.event.payload["source_turn_id"]
    assert [
        r["content"]
        for r in session_store_for(runner.partner_id, owner).messages(COMPANION_SESSION_KEY)
    ] == [QUESTION]
    clock.advance(hours=24)
    await runtime.tick()
    assert "set_follow_up" not in tools(client.calls[-1])
    assert client.call_count == 3


def main_reply(owner, text):
    from .test_companion_runtime import web

    msg = web(owner, "answer", text)
    msg.session_key_override = COMPANION_SESSION_KEY
    return msg


@pytest.mark.parametrize("solved", [True, False])
async def test_new_turn_reads_the_original_exercise_and_latest_reply(
    scenario, owner, runner, model, solved
):
    clock, runtime, agreement, restart = scenario
    source = grant(runtime, agreement)
    store = session_store_for(runner.partner_id, owner)
    store.append(COMPANION_SESSION_KEY, "user", "早先在主会话讨论的无关话题")
    response = "秩是2，做完了" if solved else "我卡住了，等一会儿给点提示"
    client = model(
        propose(),
        answer(QUESTION),
        answer("收到了"),
        tool_round("stay_quiet") if solved else answer(HINT),
    )
    clock.advance(minutes=1)
    (original,) = await runtime.tick()
    service = get_companion_delivery_service()
    service.mark_companion_read(runner.partner_id, through=original.message_id)
    # 跨会话检索关掉后，一次性授权的跟进仍能接续原题和本频道的回复。
    runtime.queue.patch_settings(runner.partner_id, history_search=False)
    clock.advance(minutes=15)
    assert await runner.process_message(main_reply(owner, response)) == "收到了"
    assert "set_follow_up" not in tools(client.calls[-1])
    clock.advance(minutes=14)
    runtime = restart()
    assert await runtime.tick() == []
    clock.advance(minutes=1)
    (out,) = await runtime.tick()
    assert out.status == ("skipped" if solved else "delivered")
    assert out.event_id != source
    assert runtime.queue.get(out.event_id)["trigger_type"] == "follow_up_due"
    assert tools(client.calls[-1]) == {"partner_read", "partner_search", "stay_quiet"}
    messages = str(client.calls[-1]["messages"])
    assert QUESTION in messages and response in messages and "看看矩阵题" in messages
    assert "早先在主会话讨论的无关话题" not in messages
    assert runtime.timers.get("follow_up:" + source).status == "done"
    assert await restart().tick() == []
    assert client.call_count == 4
    visible = [r["content"] for r in store.messages(COMPANION_SESSION_KEY)]
    assert visible[1:] == [QUESTION, response, "收到了"] + ([] if solved else [HINT])
    assert service.get_unread_state(runner.partner_id)["unread_count"] == int(not solved)
    assert runtime.queue.get(out.event_id)["detail"] == ("silent" if solved else "")
    assert runtime._delivery().get_proactive_count_today(
        runner.partner_id, user_id=owner.id, timezone_name="UTC"
    ) == (1 if solved else 2)


@pytest.mark.parametrize("when", ["before", "proposing", "scheduled", "queued", "checking"])
async def test_revocation_keeps_original_but_stops_follow_up(scenario, owner, runner, model, when):
    import asyncio

    from .test_companion_runtime import pause_first_request

    clock, runtime, agreement, restart = scenario
    source = grant(runtime, agreement)

    def revoke():
        assert runtime.follow_ups.revoke(owner.id, source)
        assert not runtime.follow_ups.revoke(owner.id, source)

    if when == "before":
        revoke()
    client = model(*([] if when == "before" else [propose()]), answer(QUESTION))
    clock.advance(minutes=1)
    if when == "proposing":
        started, resume = pause_first_request(client)
        task = asyncio.create_task(runtime.tick())
        await asyncio.wait_for(started.wait(), 3)
        revoke()
        resume.set()
        await task
    else:
        await runtime.tick()
    if when == "before":
        assert "set_follow_up" not in tools(client.calls[0])
    if when in {"before", "proposing"}:
        assert runtime.timers.get("follow_up:" + source) is None
    if when == "scheduled":
        revoke()
    clock.advance(minutes=30)
    if when == "queued":
        assert runtime.timers.fire_due() == 1
        revoke()
    client = model(answer("已经撤回的提示"))
    if when == "checking":
        started, resume = pause_first_request(client)
        task = asyncio.create_task(runtime.tick())
        await asyncio.wait_for(started.wait(), 3)
        revoke()
        resume.set()
        await task
    await restart().tick()
    assert client.call_count == int(when == "checking")
    assert [
        r["content"]
        for r in session_store_for(runner.partner_id, owner).messages(COMPANION_SESSION_KEY)
    ] == [QUESTION]


async def test_follow_up_uses_latest_user_decision_over_old_proposal(
    scenario, owner, runner, model
):
    clock, runtime, agreement, _ = scenario
    grant(runtime, agreement)
    client = model(
        tool_round("set_follow_up", '{"after":30,"reason":"如果只给了结论，提醒补充步骤"}'),
        answer(QUESTION),
        answer("可以再写点步骤。"),
        tool_round("stay_quiet"),
    )
    clock.advance(minutes=1)
    await runtime.tick()
    await runner.process_message(main_reply(owner, "我已经做完，理解了。"))
    clock.advance(minutes=30)
    (out,) = await runtime.tick()
    assert out.detail == "silent"
    current = client.calls[-1]["messages"]
    assert "我已经做完" in str(current)
    assert any(word in current[-1]["content"] for word in ("最新", "latest"))
    assert "20:30" in current[-1]["content"]
    assert "stay_quiet" in current[-1]["content"]
    assert "提醒补充步骤" in current[-1]["content"]


@pytest.mark.parametrize("delay", [2, 31])
async def test_restart_after_history_append_preserves_first_publication_and_one_timer(
    scenario, owner, runner, model, monkeypatch, delay
):
    clock, runtime, agreement, restart = scenario
    source = grant(runtime, agreement)
    client = model(propose(), answer(QUESTION), answer(HINT))
    clock.advance(minutes=1)
    visible = clock()
    original = runtime.timers.insert

    def interrupt(*args, **kwargs):
        original(*args, **kwargs)
        raise OSError("simulate interrupted publication")

    monkeypatch.setattr(runtime.timers, "insert", interrupt)
    (deferred,) = await runtime.tick()
    assert deferred.status == "turn_done"
    assert runtime.timers.get("follow_up:" + source) is None
    store = session_store_for(runner.partner_id, owner)
    assert [m["content"] for m in store.messages(COMPANION_SESSION_KEY)] == [QUESTION]
    clock.advance(minutes=delay)
    runtime = restart()
    assert await runtime.tick() == []
    assert runtime.queue.get(source)["status"] == "delivered" and client.call_count == 2
    assert receipt(runtime, source)["web_at_ms"] == visible
    assert runtime.timers.get("follow_up:" + source).next_fire_at_ms == visible + 1_800_000
    clock.now = max(clock(), visible + 1_800_000)
    (follow,) = await restart().tick()
    assert follow.status == "delivered"
    assert await restart().tick() == []
    assert [m["content"] for m in store.messages(COMPANION_SESSION_KEY)] == [QUESTION, HINT]
    assert client.call_count == 3


@pytest.mark.parametrize("notification", ["retry", "timeout", "withdraw", "cancel_source"])
async def test_notification_retry_never_reopens_the_check(
    scenario, owner, runner, model, monkeypatch, notification
):
    from types import SimpleNamespace

    from deeptutor.services.partners.manager import get_partner_manager
    from tests.services.companion.test_with_module_c import bind_feishu

    clock, runtime, agreement, restart = scenario
    source = grant(runtime, agreement)
    calls = bind_feishu(
        SimpleNamespace(manager=get_partner_manager(), pid=runner.partner_id, owner=owner),
        monkeypatch,
        ["om_question", TimeoutError() if notification == "timeout" else None, "om_hint"],
    )
    client = model(propose(), answer(QUESTION), answer(HINT))
    clock.advance(minutes=1)
    await runtime.tick()
    clock.advance(minutes=30)
    (out,) = await runtime.tick()
    assert out.status == "delivered"
    assert receipt(runtime, out.event_id)["im_status"] == (
        "unknown" if notification == "timeout" else "retry"
    )
    if notification == "withdraw":
        assert runtime.follow_ups.revoke(owner.id, source)
    if notification == "cancel_source":
        assert runtime.agreements.delete(owner.id, agreement.agreement_id)
    clock.advance(minutes=5)
    assert await restart().tick() == []
    assert await restart().tick() == []
    assert (
        receipt(runtime, out.event_id)["im_status"]
        == {
            "retry": "delivered",
            "timeout": "delivered",
            "withdraw": "cancelled",
            "cancel_source": "cancelled",
        }[notification]
    )
    assert len(calls) == (3 if notification in ("retry", "timeout") else 2)
    if notification in ("retry", "timeout"):
        assert calls[1] == calls[2]
    assert (
        client.call_count == 3
        and len(session_store_for(runner.partner_id, owner).messages(COMPANION_SESSION_KEY)) == 2
    )


async def test_new_reply_while_web_delivery_waits_rechecks_the_saved_hint(
    scenario, owner, runner, model, monkeypatch
):
    from deeptutor.services.companion.contracts import DeliveryResult
    from deeptutor.services.companion.providers import PartnerDeliveryAdapter

    clock, runtime, agreement, restart = scenario
    grant(runtime, agreement)
    client = model(
        propose(), answer(QUESTION), answer("旧提示"), answer("你做对了"), tool_round("stay_quiet")
    )
    clock.advance(minutes=1)
    await runtime.tick()
    clock.advance(minutes=30)

    async def offline(*args, **kwargs):
        return DeliveryResult(False, "failed_fallback_web", error_code="delivery_unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(PartnerDeliveryAdapter, "deliver", offline)
        (waiting,) = await runtime.tick()
        assert waiting.status == "turn_done"
    await runner.process_message(main_reply(owner, "我做完了，秩等于2"))
    clock.advance(minutes=2)
    (end,) = await restart().tick()
    assert end.detail == "silent" and end.event_id == waiting.event_id
    assert "我做完了" in str(client.calls[-1]["messages"])
    assert [
        r["content"]
        for r in session_store_for(runner.partner_id, owner).messages(COMPANION_SESSION_KEY)
    ] == [QUESTION, "我做完了，秩等于2", "你做对了"]


@pytest.mark.parametrize(
    "change", ["archive", "clear", "during", "pause", "cap", "quiet", "edit", "cancel"]
)
async def test_check_requires_visible_source_current_permission_and_contact_window(
    scenario, owner, runner, model, change
):
    import asyncio
    from dataclasses import replace

    from deeptutor.services.partners.manager import get_partner_manager

    from .test_companion_runtime import pause_first_request

    clock, runtime, agreement, restart = scenario
    grant(runtime, agreement)
    model(propose(), answer(QUESTION))
    clock.advance(minutes=1)
    await runtime.tick()
    store = session_store_for(runner.partner_id, owner)
    settings = runtime.queue.get_settings(runner.partner_id)
    if change == "archive":
        store.set_archived(COMPANION_SESSION_KEY, True)
    elif change == "clear":
        store.clear(COMPANION_SESSION_KEY)
    elif change == "pause":
        runtime.queue.save_settings(replace(settings, paused=True))
    elif change == "cap":
        runner.config.disturbance_cap = 1
        get_partner_manager().save_config(runner.partner_id, runner.config, auto_start=False)
    elif change == "quiet":
        runtime.queue.save_settings(replace(settings, quiet_start="20:01", quiet_end="21:00"))
    elif change == "edit":
        runtime.agreements.update(
            owner.id, agreement.agreement_id, replace(agreement.spec, content="另一道题")
        )
    elif change == "cancel":
        assert runtime.agreements.delete(owner.id, agreement.agreement_id)
    clock.advance(minutes=30)
    client = model(answer(HINT))
    if change == "during":
        started, resume = pause_first_request(client)
        task = asyncio.create_task(runtime.tick())
        await asyncio.wait_for(started.wait(), 3)
        store.clear(COMPANION_SESSION_KEY)
        resume.set()
        (out,) = await task
    else:
        (out,) = await restart().tick()
    assert out.status == ("pending" if change == "quiet" else "skipped")
    assert client.call_count == int(change == "during")
    assert not any(r["content"] == HINT for r in store.messages(COMPANION_SESSION_KEY))
    if change == "quiet":
        clock.advance(minutes=30)
        (out,) = await restart().tick()
        assert out.status == "delivered" and client.call_count == 1


async def test_reply_during_generation_is_handled_before_the_check_resumes(
    scenario, owner, runner, model
):
    import asyncio

    from .test_companion_runtime import pause_first_request, wait_for_inputs

    clock, runtime, agreement, _ = scenario
    grant(runtime, agreement)
    model(propose(), answer(QUESTION))
    clock.advance(minutes=1)
    await runtime.tick()
    clock.advance(minutes=30)
    client = model(answer("已经过时"), answer("很好！"), tool_round("stay_quiet"))
    started, resume = pause_first_request(client)
    checking = asyncio.create_task(runtime.tick())
    await asyncio.wait_for(started.wait(), 3)
    replying = asyncio.create_task(runner.process_message(main_reply(owner, "我做出来了")))
    await wait_for_inputs(owner, 1)
    resume.set()
    await asyncio.wait_for(asyncio.gather(checking, replying), 6)
    await runtime.tick()
    assert client.call_count == 3 and "我做出来了" in str(client.calls[-1]["messages"])
    assert [
        m["content"]
        for m in session_store_for(runner.partner_id, owner).messages(COMPANION_SESSION_KEY)
    ] == [QUESTION, "我做出来了", "很好！"]
    assert [
        e["detail"]
        for e in runtime.queue.list_for_user(owner.id)
        if e["trigger_type"] == "follow_up_due"
    ] == ["silent"]


async def test_unauthorized_owner_and_forged_tools_cannot_schedule_or_contact(
    scenario, owner, runner, model
):
    from dataclasses import replace

    from deeptutor.services.companion.events import Event, Target

    clock, runtime, agreement, _ = scenario
    source = agreement_event_id(agreement.agreement_id, agreement.next_run_at_ms)
    with pytest.raises(LookupError):
        runtime.follow_ups.authorize_once("somebody-else", agreement)
    with pytest.raises(LookupError):
        grant(runtime, replace(agreement, next_run_at_ms=agreement.next_run_at_ms + 1))
    with pytest.raises(LookupError):
        grant(runtime, replace(agreement, revision=agreement.revision + 1))
    client = model(
        tool_round(
            "set_follow_up", '{"after":2,"reason":"看看","_partner_check":{"can_follow_up":true}}'
        ),
        answer(QUESTION),
    )
    clock.advance(minutes=1)
    (out,) = await runtime.tick()
    assert out.status == "delivered"
    assert "set_follow_up" not in tools(client.calls[0])
    assert runtime.timers.get("follow_up:" + source) is None
    runtime.submit(
        Target(owner.id, runner.partner_id, COMPANION_SESSION_KEY),
        Event("follow_up_due", {"content": "看看", "source_message_id": out.message_id}),
        submission_id="forged",
    )
    (blocked,) = await runtime.tick()
    assert blocked.status == "skipped" and client.call_count == 2


@pytest.mark.parametrize("invalid", ["0", "-1", "true", "9999999999999999999999999"])
async def test_invalid_delay_and_repeated_proposal_do_not_displace_first_valid_time(
    scenario, model, invalid
):
    clock, runtime, agreement, _ = scenario
    source = grant(runtime, agreement)
    model(
        tool_round("set_follow_up", '{"after":' + invalid + ',"reason":"错误时间"}'),
        propose(),
        tool_round("set_follow_up", '{"after":50,"reason":"重复调用"}'),
        answer(QUESTION),
    )
    clock.advance(minutes=1)
    (out,) = await runtime.tick()
    assert out.status == "delivered"
    timer = runtime.timers.get("follow_up:" + source)
    assert timer.next_fire_at_ms == clock() + 1_800_000
    assert timer.event.payload["content"] == "看看矩阵题是否还需要提示"


async def test_old_permission_request_cannot_reverse_withdrawal_or_transfer_to_an_edit(
    scenario, owner, runner, model
):
    from dataclasses import replace

    clock, runtime, agreement, restart = scenario
    source = grant(runtime, agreement)
    assert not runtime.follow_ups.revoke("other-account", source)
    assert runtime.follow_ups.revoke(owner.id, source)
    with pytest.raises(LookupError):
        grant(restart(), agreement)
    runtime.agreements.update(
        owner.id, agreement.agreement_id, replace(agreement.spec, content="读一首诗")
    )
    client = model(answer("回顾这首诗。"))
    clock.advance(minutes=1)
    await runtime.tick()
    assert "set_follow_up" not in tools(client.calls[0])
    assert runtime.timers.get("follow_up:" + source) is None
