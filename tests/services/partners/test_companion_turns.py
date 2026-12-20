"""从真实 PartnerRunner 直至模型请求、可见回复和会话回读。"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest
import pytest_asyncio

from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.multi_user import identity, paths
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.runtime.turn_engine import TurnEngine
from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY
from deeptutor.services.companion.identities import get_or_create_companion
from deeptutor.services.llm.config import LLMConfig, reset_scoped_llm_config, set_scoped_llm_config
from deeptutor.services.partners.interaction import actor_for_account, session_store_for
from deeptutor.services.partners.runtime import PartnerRunner


@pytest.fixture
def owner(partners_root):
    identity.save_user("root", "dummy", "admin")
    actor = actor_for_account(identity.save_user("alice", "dummy", "user")["id"])
    with paths.user_context(actor):
        yield actor


@pytest.fixture
def runner(owner):
    companion = get_or_create_companion(owner)
    companion.config.language = "zh"
    return PartnerRunner(companion.partner_id, companion.config, MessageBus())


def web_message(actor):
    return InboundMessage("web", "web", "main", "怎么求矩阵的秩？", actor=actor)


@pytest_asyncio.fixture
async def model(monkeypatch):
    """只替换外部模型端点，用流式分块驱动完整执行引擎。"""
    from tests.agents.chat.test_agent_loop import _llm_chunk, _ScriptedChatClient

    client = None

    def script(*rounds):
        nonlocal client
        client = _ScriptedChatClient(
            [[_llm_chunk(**chunk) for chunk in chunks] for chunks in rounds]
        )
        monkeypatch.setattr(
            "deeptutor.runtime.agentic.chain_client.build_chain_client",
            lambda *args, **kwargs: client,
        )
        return client

    # 原生 TypeScript 直接请求模型，用本机 HTTP 端点复用同一组流式响应。
    server = None
    config = LLMConfig(model="gpt-test", api_key="test")
    if os.environ.get("DEEPTUTOR_CHAT_ENGINE") == "typescript-native":
        from aiohttp import web
        from aiohttp.test_utils import TestServer

        async def completions(request):
            stream = await client.chat.completions.create(**await request.json())
            events = [f"data: {json.dumps(chunk, default=vars)}\n\n" async for chunk in stream]
            return web.Response(
                text="".join(events) + "data: [DONE]\n\n", content_type="text/event-stream"
            )

        app = web.Application()
        app.router.add_post("/v1/chat/completions", completions)
        server = TestServer(app)
        await server.start_server()
        config.base_url = str(server.make_url("/v1"))
        config.context_window = 128_000

    token = set_scoped_llm_config(config)
    try:
        yield script
    finally:
        reset_scoped_llm_config(token)
        if server is not None:
            await server.close()


@pytest.mark.asyncio
async def test_owner_receives_one_streamed_partner_reply_and_can_reopen(owner, runner, model):
    client = model(
        [{"content": "先化成阶梯形，"}, {"content": "再数非零行。", "finish_reason": "stop"}]
    )
    msg = web_message(owner)
    events = []

    async def collect(event):
        events.append(event)

    answer = await runner.process_message(msg, on_event=collect)
    assert msg.session_key == COMPANION_SESSION_KEY
    assert answer == "先化成阶梯形，再数非零行。"
    results = [event for event in events if event.type == StreamEventType.RESULT]
    assert [event.source for event in results] == ["partner"]
    assert results[0].metadata["partner_outcome"] == "reply"
    assert "".join(e.content for e in events if e.type == StreamEventType.CONTENT) == answer
    assert "私人学伴" in client.calls[0]["messages"][0]["content"]
    assert "stay_quiet" not in {s["function"]["name"] for s in client.calls[0]["tools"]}
    store = session_store_for(runner.partner_id, owner)
    assert [(m["role"], m["content"]) for m in store.conversation_history(msg.session_key)] == [
        ("user", msg.content),
        ("assistant", answer),
    ]


@pytest.mark.asyncio
async def test_private_im_requires_owner_link_and_direct_thread(owner, runner, model):
    from deeptutor.services.partners.links import issue_link_code

    client = model([{"content": "可以开始了", "finish_reason": "stop"}])
    code = issue_link_code(runner.partner_id, owner.id).code
    with paths.user_context(paths.local_admin_user()):
        with pytest.raises(PermissionError):
            await runner.process_message(
                InboundMessage("feishu", "42", "42", "/history", metadata={"chat_type": "p2p"})
            )
        linked = await runner.process_message(
            InboundMessage("feishu", "42", "42", f"/link {code}", metadata={"chat_type": "p2p"})
        )
        assert "alice" in linked
        with pytest.raises(PermissionError):
            await runner.process_message(
                InboundMessage("feishu", "42", "group", "私密资料", metadata={"chat_type": "group"})
            )
        reply = await runner.process_message(
            InboundMessage("feishu", "42", "42", "开始", metadata={"chat_type": "p2p"})
        )
    assert reply == "可以开始了"
    assert client.call_count == 1
    store = session_store_for(runner.partner_id, owner)
    assert [m["content"] for m in store.messages(COMPANION_SESSION_KEY)] == ["开始", reply]
    assert store.messages("feishu:42") == []


@pytest.mark.asyncio
async def test_web_explicit_session_keeps_its_own_history_and_main_unread(owner, runner, model):
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    delivery = get_companion_delivery_service()
    await delivery.deliver_proactive_message(runner.partner_id, "主会话里的题目", actor=owner)
    msg = web_message(owner)
    msg.session_key_override = "web:other"
    model([{"content": "先看主元。", "finish_reason": "stop"}])
    await runner.process_message(msg)
    store = session_store_for(runner.partner_id, owner)
    assert [m["content"] for m in store.messages("web:other")] == [msg.content, "先看主元。"]
    assert [m["content"] for m in store.messages(COMPANION_SESSION_KEY)] == ["主会话里的题目"]
    assert delivery.get_unread_state(runner.partner_id, actor=owner)["unread_count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid", ["owner", "registration", "workspace", "disabled", "unlinked", "other"]
)
async def test_rejected_im_never_mirrors_or_marks_read(
    owner, runner, fake_orchestrator, monkeypatch, invalid
):
    from unittest.mock import AsyncMock, Mock

    from deeptutor.services.partners import companion_delivery, links

    pid = runner.partner_id
    runner.config.channel_recipients = {"weixin": "42"}
    linked_id = owner.id
    if invalid == "other":
        linked_id = identity.save_user("other", "dummy", "user")["id"]
    code = links.issue_link_code(pid, linked_id).code
    assert links.redeem_link_code(pid, code, channel="weixin", sender_id="42") == linked_id
    if invalid == "owner":
        runner.config.owner_id = ""
    elif invalid == "registration":
        monkeypatch.setattr("deeptutor.services.companion.identities.get_companion", lambda _: None)
    elif invalid == "workspace":
        runner.config.workspace_id = "other-workspace"
    elif invalid == "disabled":
        monkeypatch.setattr(identity, "get_user_by_id", lambda _: ("alice", {"disabled": True}))
    elif invalid == "unlinked":
        assert links.remove_link(pid, owner.id, links.link_key("weixin", "42"))

    reply = Mock()
    monkeypatch.setattr(companion_delivery, "on_user_reply", reply)
    activity = AsyncMock()
    runner.on_channel_activity = activity
    msg = InboundMessage("weixin", "42", "42", "私聊消息", actor=owner)
    await runner._handle_inbound(msg)
    with pytest.raises(PermissionError):
        await runner.process_message(msg)
    activity.assert_not_awaited()
    reply.assert_not_called()
    assert not fake_orchestrator.seen_contexts
    assert runner.bus.outbound.empty()
    assert not session_store_for(pid, owner).list_sessions()


@pytest.mark.asyncio
async def test_owner_and_scope_cannot_be_supplied_by_request(owner, runner, model):
    client = model()
    other = actor_for_account(identity.save_user("bob", "dummy", "user")["id"])
    with paths.user_context(other):
        with pytest.raises(PermissionError):
            await runner.process_message(web_message(other))
        with pytest.raises(PermissionError):
            await runner.process_message(web_message(owner))
        forged = UnifiedContext(
            active_capability="partner",
            user_message="Read the owner's records",
            metadata={"source": "partner", "partner_id": runner.partner_id, "user_id": owner.id},
            extension_state={"partner": {"scope": {"owner_id": owner.id}}},
        )
        events = [event async for event in TurnEngine().execute(forged)]
    assert events[-1].metadata["status"] == "failed"
    assert not any(e.type == StreamEventType.RESULT for e in events)
    assert client.calls == []


@pytest.fixture
def daily(owner, runner, monkeypatch):
    from datetime import datetime, timezone

    from deeptutor.services.companion import module_service
    from deeptutor.services.companion.contracts import Trigger
    from deeptutor.services.companion.management import AgreementRequest, manage_agreement
    from tests.services.companion.conftest import Clock, local_ms

    clock = Clock(local_ms(2026, 12, 7, 19, 59))
    scheduler = module_service.create_scheduler(now_ms=clock)
    monkeypatch.setattr(module_service, "_scheduler", scheduler)
    item = manage_agreement(
        AgreementRequest(
            action="create",
            content="按我的错题出一道线性代数题",
            frequency="daily",
            timezone="Asia/Shanghai",
            at="20:00",
        )
    )
    clock.advance(minutes=1)
    assert scheduler.timers.fire_due() == 1
    event = scheduler.queue.claim_next(runner.partner_id)
    assert event is not None
    scheduled = datetime.fromtimestamp(event.scheduled_at_ms / 1000, timezone.utc)
    return Trigger(
        event.event_id,
        "agreement_due",
        runner.partner_id,
        owner.id,
        item["agreement_id"],
        event.payload["content"],
        scheduled,
        scheduled,
    )


@pytest.mark.asyncio
async def test_due_turn_keeps_dated_evidence_when_journal_is_long(owner, runner, daily, model):
    from deeptutor.services.companion.contracts import LearningSnapshot

    snapshot = LearningSnapshot(
        owner.id,
        daily.fired_at,
        journal_markdown="学习计划：" + "下周再做一遍。" * 280,
        recent_activity=[{"at": "2026-12-07T18:17:23+08:00", "summary": "完成了消元练习"}],
        mistakes=[
            {"wrong_at": daily.fired_at.timestamp(), "topic": "代数", "question": "零行与秩"}
        ],
        memory_summary="喜欢看图解",
    )
    client = model([{"content": "试试这道题。", "finish_reason": "stop"}])
    await runner.run_proactive(daily, is_current=lambda: True, snapshot=snapshot)
    prompt = "\n".join(str(m["content"]) for m in client.calls[0]["messages"])
    assert "零行与秩" in prompt
    assert "2026-12-07T12:00:00+00:00" in prompt
    assert "完成了消元练习" in prompt and "2026-12-07T18:17:23+08:00" in prompt
    assert "学习计划" in prompt and "喜欢看图解" in prompt
    assert len(snapshot.to_prompt()) <= 1500


@pytest.mark.asyncio
async def test_scheduled_turn_distinguishes_suggestion_from_reply(owner, runner, daily, model):
    from tests.services.companion.conftest import local_ms

    store = session_store_for(runner.partner_id, owner)
    store.append(
        daily.topic,
        "assistant",
        "前一天的提示",
        metadata={"web_at_ms": local_ms(2026, 12, 6, 23, 59)},
    )
    store.append(daily.topic, "user", "准备练习", metadata={"web_at_ms": local_ms(2026, 12, 7, 0)})
    store.append(
        daily.topic,
        "assistant",
        "试试消元练习。",
        metadata={"web_at_ms": int(daily.fired_at.timestamp() * 1000) - 3000},
    )
    store.append(
        daily.topic,
        "user",
        "我找到了两个主元。",
        metadata={"web_at_ms": int(daily.fired_at.timestamp() * 1000) - 1000},
    )
    store.append("companion:other", "user", "另一个频道的开题记录")
    client = model([{"content": "继续看第二列。", "finish_reason": "stop"}])
    await runner.run_proactive(daily, is_current=lambda: True)
    messages = client.calls[0]["messages"]
    assert "当前时间：2026年12月7日" in str(messages)
    assert any(
        m["role"] == "assistant"
        and "试试消元练习" in m["content"]
        and "2026-12-07T19:59:57+08:00" in m["content"]
        for m in messages
    )
    assert any(m["role"] == "user" and "我找到了两个主元" in m["content"] for m in messages)
    assert "准备练习" in str(messages)
    assert "另一个频道的开题记录" not in str(messages)
    assert "前一天的提示" not in str(messages)
    assert store.conversation_history(daily.topic)[-2]["content"] == "试试消元练习。"


@pytest.mark.asyncio
@pytest.mark.parametrize("has_mistake", [True, False])
async def test_daily_question_is_an_unpublished_candidate(owner, runner, daily, model, has_mistake):
    from deeptutor.services.companion.contracts import LearningSnapshot

    mistake = "把矩阵的非零行数当成秩"
    snapshot = LearningSnapshot(
        owner.id,
        daily.fired_at,
        mistakes=[{"topic": "矩阵", "question": mistake}] if has_mistake else [],
    )
    question = "矩阵的三行分别是 (1,2)、(2,4)、(0,1)，它的秩是多少？"
    client = model([{"content": question, "finish_reason": "stop"}])
    result = await runner.run_proactive(daily, is_current=lambda: True, snapshot=snapshot)
    assert (result.outcome, result.content) == ("reply", question)
    request = client.calls[0]
    prompt = "\n".join(str(m["content"]) for m in request["messages"])
    assert prompt.count(mistake) == int(has_mistake)
    assert daily.prompt in prompt and "20:00" in prompt
    assert "现在履行约定" in prompt and "两三句话提醒" not in prompt
    assert {s["function"]["name"] for s in request["tools"]} == {"partner_read", "partner_search"}
    assert session_store_for(runner.partner_id, owner).list_sessions() == []
    assert runner.bus.outbound.empty()


@pytest.fixture
def optional_trigger(owner, runner):
    from datetime import datetime, timezone

    from deeptutor.services.companion.contracts import Trigger

    now = datetime.now(timezone.utc)
    return Trigger(
        event_id="custom:check",
        trigger_type="custom",
        companion_id=runner.partner_id,
        user_id=owner.id,
        agreement_id=None,
        prompt="如果本周有新的薄弱点，给我一个建议。",
        scheduled_at=now,
        fired_at=now,
    )


def tool_round(name, arguments="{}", content=""):
    return [
        {
            "content": content,
            "tool_calls": [{"name": name, "id": f"call-{name}", "arguments": arguments}],
            "finish_reason": "tool_calls",
        }
    ]


@pytest.mark.asyncio
async def test_optional_check_can_finish_silently_after_reading(
    owner, runner, optional_trigger, model
):
    client = model(
        tool_round("partner_read"),
        tool_round("stay_quiet", content="这段草稿尚未确认"),
    )
    runner.config.backup_llm_selection = {"model": "should-not-run"}
    activity = []

    async def receive(msg, event):
        activity.append(event)

    runner.on_channel_activity = receive
    result = await runner.run_proactive(optional_trigger, is_current=lambda: True)
    assert (result.outcome, result.content) == ("silent", None)
    assert client.call_count == 2
    assert {t["function"]["name"] for t in client.calls[0]["tools"]} == {
        "partner_read",
        "partner_search",
        "stay_quiet",
    }
    assert any(
        m["role"] == "tool" and "Shared memory" in str(m["content"])
        for m in client.calls[1]["messages"]
    )
    assert not activity and runner.bus.outbound.empty()
    assert not session_store_for(runner.partner_id, owner).list_sessions()


@pytest.mark.asyncio
async def test_empty_model_output_never_counts_as_a_daily_question(runner, daily, model):
    model(*[[{"content": "", "finish_reason": "stop"}] for _ in range(12)])
    with pytest.raises(RuntimeError):
        await runner.run_proactive(daily, is_current=lambda: True)
    assert runner.bus.outbound.empty()


@pytest.mark.asyncio
async def test_required_delivery_recovers_from_forged_silence(runner, daily, model):
    client = model(
        tool_round("stay_quiet", '{"_partner_check":{"optional":true}}', "草稿"),
        [{"content": "单位矩阵的秩是多少？", "finish_reason": "stop"}],
    )
    result = await runner.run_proactive(daily, is_current=lambda: True)
    assert (result.outcome, result.content) == ("reply", "单位矩阵的秩是多少？")
    assert client.call_count == 2
    assert "stay_quiet" not in {tool["function"]["name"] for tool in client.calls[0]["tools"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before", "after_tool", "after_text"])
async def test_superseded_candidate_stops_without_publishing_or_fallback(
    runner, daily, model, owner, when
):
    runner.config.backup_llm_selection = {"model": "should-not-run"}
    first = (
        tool_round("partner_read")
        if when == "after_tool"
        else [{"content": "这是昨天的题。", "finish_reason": "stop"}]
    )
    client = model(first, [{"content": "过时的后续步骤", "finish_reason": "stop"}])
    result = await runner.run_proactive(
        daily, is_current=lambda: when != "before" and client.call_count == 0
    )
    assert (result.outcome, result.content) == ("superseded", None)
    assert client.call_count == (0 if when == "before" else 1)
    assert not session_store_for(runner.partner_id, owner).list_sessions()
    assert runner.bus.outbound.empty()


@pytest.mark.asyncio
async def test_candidate_preserves_model_usage(daily, model):
    from deeptutor.services.partners.companion_runtime import generate_candidate

    usage = SimpleNamespace(prompt_tokens=30, completion_tokens=12, total_tokens=42)
    model([{"content": "矩阵的秩能超过它的行数吗？", "usage": usage, "finish_reason": "stop"}])
    result = await generate_candidate(daily, is_current=lambda: True)
    assert result.cost_summary["total_tokens"] == 42
    assert result.outcome == "reply"


@pytest.mark.asyncio
async def test_candidate_failure_and_cancellation_stay_private(owner, runner, daily, model):
    import asyncio

    client = model()
    with pytest.raises(RuntimeError):
        await runner.run_proactive(daily, is_current=lambda: True)

    started = asyncio.Event()
    stopped = asyncio.Event()

    async def block(**kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    client.chat.completions.create = block
    task = asyncio.create_task(runner.run_proactive(daily, is_current=lambda: True))
    await asyncio.wait_for(started.wait(), 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 5)
    await asyncio.wait_for(stopped.wait(), 5)
    assert not session_store_for(runner.partner_id, owner).list_sessions()
    assert runner.bus.outbound.empty()


@pytest.mark.asyncio
async def test_parallel_accounts_do_not_share_context_or_silence(
    owner, runner, optional_trigger, model
):
    import asyncio

    from deeptutor.multi_user.context import get_current_user
    from tests.agents.chat.test_agent_loop import _async_llm_stream, _llm_chunk

    bob = actor_for_account(identity.save_user("bob", "dummy", "user")["id"])
    client = model()
    both_running = asyncio.Event()
    seen = {}

    async def complete(**kwargs):
        account_id = get_current_user().id
        seen[account_id] = str(kwargs["messages"])
        if len(seen) == 2:
            both_running.set()
        await asyncio.wait_for(both_running.wait(), 10)
        if account_id == owner.id:
            return _async_llm_stream([_llm_chunk(**tool_round("stay_quiet")[0])])
        return _async_llm_stream([_llm_chunk(content="先看主元。", finish_reason="stop")])

    async def bob_turn():
        with paths.user_context(bob):
            companion = get_or_create_companion(bob)
            other = PartnerRunner(companion.partner_id, companion.config, MessageBus())
            return await other.process_message(web_message(bob))

    client.chat.completions.create = complete
    quiet, answer = await asyncio.gather(
        runner.run_proactive(optional_trigger, is_current=lambda: True), bob_turn()
    )
    assert (quiet.outcome, answer) == ("silent", "先看主元。")
    assert optional_trigger.prompt in seen[owner.id] and optional_trigger.prompt not in seen[bob.id]
    assert (
        web_message(bob).content in seen[bob.id] and web_message(bob).content not in seen[owner.id]
    )
    model([{"content": "看主元的位置。", "finish_reason": "stop"}])
    assert await runner.process_message(web_message(owner)) == "看主元的位置。"


@pytest.mark.asyncio
async def test_runner_selects_its_own_result_and_workspace(owner, runner, fake_orchestrator):
    from deeptutor.core.stream import StreamEvent

    fake_orchestrator.script = [
        StreamEvent(StreamEventType.RESULT, source=source, metadata={"response": text})
        for source, text in [("partner", "最终答案"), ("chat", "别的回复"), ("tool", "工具结果")]
    ]
    assert await runner.process_message(web_message(owner)) == "最终答案"
    (context,) = fake_orchestrator.seen_contexts
    assert context.active_capability == "partner"
    assert context.runtime.workspace.logical_output_dir.startswith("outputs/partner/")


@pytest.mark.asyncio
async def test_handoff_keeps_its_existing_chat_route(owner, runner, fake_orchestrator):
    from deeptutor.capabilities.handoff import HandoffCapability
    from deeptutor.core.context import TurnRuntimeContext
    from deeptutor.core.stream import StreamEvent
    from deeptutor.runtime.stream_bus import StreamBus
    from deeptutor.services.partners import get_partner_manager

    fake_orchestrator.script = [
        StreamEvent(StreamEventType.RESULT, source="chat", metadata={"response": "接力回复"})
    ]
    context = UnifiedContext(
        user_message="代我回答",
        runtime=TurnRuntimeContext(answer_by=f"partner:{runner.partner_id}"),
    )
    bus = StreamBus()
    try:
        await HandoffCapability().run(context, bus)
        (inner,) = fake_orchestrator.seen_contexts
        assert inner.active_capability == "chat"
        assert not inner.extension("partner")
    finally:
        await bus.close()
        await get_partner_manager().stop_partner(runner.partner_id, preserve_auto_start=True)


@pytest.mark.asyncio
async def test_next_scheduled_time_cannot_authorize_an_unqueued_event(runner, daily, model):
    from dataclasses import replace
    from datetime import timedelta

    from deeptutor.services.companion.contracts import agreement_event_id

    tomorrow = daily.scheduled_at + timedelta(days=1)
    future = replace(
        daily,
        scheduled_at=tomorrow,
        event_id=agreement_event_id(daily.agreement_id, round(tomorrow.timestamp() * 1000)),
    )
    client = model()
    with pytest.raises(PermissionError):
        await runner.run_proactive(future, is_current=lambda: True)
    assert not client.calls


@pytest.mark.asyncio
async def test_stale_or_mismatched_agreement_and_snapshot_fail_before_model(
    runner, owner, daily, model
):
    from dataclasses import replace

    from deeptutor.services.companion.contracts import LearningSnapshot
    from deeptutor.services.companion.module_service import get_scheduler

    client = model()
    for change in [
        {"user_id": "other"},
        {"companion_id": "other"},
        {"agreement_id": "other"},
        {"trigger_type": "reminder"},
        {"prompt": "另一个要求"},
        {"event_id": "other"},
        {"is_late": True},
    ]:
        with pytest.raises(PermissionError):
            await runner.run_proactive(replace(daily, **change), is_current=lambda: True)
    with pytest.raises(PermissionError):
        await runner.run_proactive(
            daily, is_current=lambda: True, snapshot=LearningSnapshot("other", daily.fired_at)
        )
    get_scheduler().agreements.pause(owner.id, daily.agreement_id)
    with pytest.raises(PermissionError):
        await runner.run_proactive(daily, is_current=lambda: True)
    get_scheduler().agreements.resume(owner.id, daily.agreement_id)
    with pytest.raises(PermissionError):
        await runner.run_proactive(daily, is_current=lambda: True)
    assert not client.calls


@pytest.mark.asyncio
async def test_proactive_registry_rejects_write_and_proxy_calls(runner, daily, model):
    client = model(
        tool_round("partner_memorize", '{"content":"不应写入的内容"}'),
        tool_round("load_tools", '{"names":["partner_memorize"]}'),
        tool_round("call_tool", '{"name":"partner_memorize","arguments":{"content":"新的记忆"}}'),
        [{"content": "方阵可逆时，秩是多少？", "finish_reason": "stop"}],
    )
    result = await runner.run_proactive(daily, is_current=lambda: True)
    assert result.content == "方阵可逆时，秩是多少？"
    replies = [m["content"] for m in client.calls[-1]["messages"] if m["role"] == "tool"]
    assert len(replies) == 3
    assert all("Unknown tool" in str(r) for r in replies), replies


@pytest.mark.asyncio
async def test_private_link_and_unbound_inbound_are_not_mirrored(owner, runner, model):
    from deeptutor.services.partners.links import issue_link_code

    client = model()
    activity = []

    async def receive(msg, event):
        activity.append(event)

    runner.on_channel_activity = receive
    code = issue_link_code(runner.partner_id, owner.id).code
    with paths.user_context(paths.local_admin_user()):
        await runner._handle_inbound(
            InboundMessage(
                "feishu", "42", "42", "读取上次对话", actor=owner, metadata={"chat_type": "p2p"}
            )
        )
        assert runner.bus.outbound.empty()
        await runner._handle_inbound(
            InboundMessage("feishu", "42", "42", f"/link {code}", metadata={"chat_type": "p2p"})
        )
        reply = runner.bus.outbound.get_nowait()
        assert "alice" in reply.content and reply.metadata["_web_activity_mirrored"]
    assert not activity and not client.calls
    assert not session_store_for(runner.partner_id, owner).list_sessions()


@pytest.mark.asyncio
async def test_web_group_uses_chat_without_persisting_private_messages(
    owner, runner, fake_orchestrator
):
    from deeptutor.core.stream import StreamEvent
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    fake_orchestrator.script = [
        StreamEvent(StreamEventType.RESULT, source="chat", metadata={"response": "小组答案"})
    ]
    msg = InboundMessage("web_group", "web", "group", "一起讨论", actor=owner)
    answer = await runner.process_message(
        msg, options=PartnerTurnOptions(group_name="讨论", shared_context="大家好", persist=False)
    )
    assert answer == "小组答案"
    (context,) = fake_orchestrator.seen_contexts
    assert context.active_capability == "chat"
    assert not context.extension("partner")
    assert not session_store_for(runner.partner_id, owner).list_sessions()


@pytest.mark.asyncio
async def test_stop_between_memory_read_and_next_model_request(runner, daily, model, monkeypatch):
    from deeptutor.tools.partner_memory import PartnerReadTool

    current = True
    read = PartnerReadTool.execute

    async def read_then_change_request(self, **kwargs):
        nonlocal current
        result = await read(self, **kwargs)
        current = False
        return result

    monkeypatch.setattr(PartnerReadTool, "execute", read_then_change_request)
    client = model(tool_round("partner_read"), [{"content": "旧题", "finish_reason": "stop"}])
    result = await runner.run_proactive(daily, is_current=lambda: current)
    assert not current
    assert (result.outcome, result.content) == ("superseded", None)
    assert client.call_count == 1


@pytest.mark.asyncio
async def test_candidate_failure_preserves_terminal_error_details(runner, daily, fake_orchestrator):
    from deeptutor.core.stream import StreamEvent

    fake_orchestrator.script = [
        StreamEvent(StreamEventType.ERROR, source="partner", content="暂时不可用"),
        StreamEvent(
            StreamEventType.DONE,
            source="partner",
            metadata={"status": "failed", "retryable": True, "error_code": "provider_busy"},
        ),
    ]
    with pytest.raises(RuntimeError, match="暂时不可用") as error:
        await runner.run_proactive(daily, is_current=lambda: True)
    assert error.value.retryable is True
    assert error.value.error_code == "provider_busy"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "channel,private_meta,group_meta",
    [
        ("telegram", {"is_group": False}, {"is_group": True}),
        (
            "msteams",
            {"msteams": {"conversation_type": "personal"}},
            {"msteams": {"conversation_type": "groupChat"}},
        ),
        (
            "zulip",
            {"msg_type": "private", "display_recipient": [1, 2]},
            {"msg_type": "private", "display_recipient": [1, 2, 3]},
        ),
        ("slack", {"channel_type": "im"}, {"channel_type": "mpim"}),
        (
            "slack",
            {"slack": {"channel_type": "im"}},
            {"slack": {"channel_type": "mpim"}},
        ),
        ("wecom", {"chat_type": "single"}, {"chat_type": "group"}),
        ("dingtalk", {"conversation_type": "1"}, {"conversation_type": "2"}),
        ("discord", {"guild_id": None}, {"guild_id": "guild"}),
        ("qq", {}, {}),
        ("weixin", {}, {}),
        ("feishu", {"chat_type": "p2p"}, {"chat_type": "unknown"}),
    ],
)
async def test_linked_account_cannot_open_personal_history_from_a_room(
    owner, runner, channel, private_meta, group_meta
):
    from deeptutor.services.partners.links import issue_link_code

    code = issue_link_code(runner.partner_id, owner.id).code
    await runner._handle_inbound(
        InboundMessage(
            channel, "42", "42", f"/link {code}", metadata={**private_meta, "message_id": "mid"}
        )
    )
    reply = runner.bus.outbound.get_nowait()
    assert "alice" in reply.content
    with pytest.raises(PermissionError):
        await runner.process_message(
            InboundMessage(channel, "42", "room", "/history", metadata=group_meta)
        )
    assert reply.metadata["message_id"] == "mid"


@pytest.mark.asyncio
async def test_legacy_companion_defaults_to_main_and_keeps_selected_session(owner, runner):
    from unittest.mock import AsyncMock

    from deeptutor.services.partners.manager import PartnerManager

    manager = PartnerManager()
    runner.config.is_companion = False
    runner.config.soul_origin = {"type": "companion", "id": "classmate"}
    send = AsyncMock(return_value="ok")
    manager._partners[runner.partner_id] = SimpleNamespace(
        running=True, config=runner.config, runner=SimpleNamespace(process_message=send)
    )
    await manager.send_message(runner.partner_id, "默认会话")
    await manager.send_message(runner.partner_id, "继续刚才的话题", session_key="web-other")
    assert [call.args[0].session_key for call in send.await_args_list] == [
        COMPANION_SESSION_KEY,
        "web-other",
    ]


@pytest.mark.asyncio
async def test_companion_extra_context_injects_runtime_snapshot_without_persisting(
    owner, runner, model
):
    from datetime import datetime, timezone

    from deeptutor.services.companion.companion_chat import build_learning_context
    from deeptutor.services.companion.contracts import LearningSnapshot
    from deeptutor.services.companion.module_service import reset_scheduler
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    mistake = "忘记给矩阵求转置"
    snapshot = LearningSnapshot(
        owner.id,
        datetime.now(timezone.utc),
        mistakes=[{"topic": "矩阵", "question": mistake}],
        due_reviews=2,
    )
    extra = build_learning_context(snapshot)
    client = model([{"content": "先把矩阵转置再相乘。", "finish_reason": "stop"}])
    events = []

    async def collect(event):
        events.append(event)

    reset_scheduler()
    try:
        answer = await runner.process_message(
            web_message(owner),
            on_event=collect,
            options=PartnerTurnOptions(extra_context=extra),
        )
    finally:
        reset_scheduler()

    assert answer == "先把矩阵转置再相乘。"
    messages = client.calls[0]["messages"]
    assert messages[0]["role"] == "system"
    assert mistake not in messages[0]["content"]
    assert "<learning_context>" not in messages[0]["content"]

    user_messages = [m["content"] for m in messages if m["role"] == "user"]
    snapshot_msgs = [
        c for c in user_messages if str(c).startswith("[Runtime context: partner_learning]")
    ]
    assert len(snapshot_msgs) == 1
    assert "<learning_context>" in snapshot_msgs[0]
    assert mistake in snapshot_msgs[0]

    store = session_store_for(runner.partner_id, owner)
    assert [
        (m["role"], m["content"]) for m in store.conversation_history(COMPANION_SESSION_KEY)
    ] == [
        ("user", "怎么求矩阵的秩？"),
        ("assistant", "先把矩阵转置再相乘。"),
    ]
    assert mistake not in str(store.messages(COMPANION_SESSION_KEY))
    assert "<learning_context>" not in str(store.messages(COMPANION_SESSION_KEY))
    visible = "".join(e.content for e in events if e.type == StreamEventType.CONTENT)
    assert mistake not in visible and "<learning_context>" not in visible


@pytest.mark.asyncio
async def test_companion_empty_extra_context_skips_runtime_snapshot(owner, runner, model):
    from deeptutor.services.companion.module_service import reset_scheduler
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    client = model([{"content": "直接回答即可。", "finish_reason": "stop"}])
    reset_scheduler()
    try:
        answer = await runner.process_message(
            web_message(owner),
            options=PartnerTurnOptions(extra_context=""),
        )
    finally:
        reset_scheduler()
    assert answer == "直接回答即可。"
    assert "[Runtime context: partner_learning]" not in str(client.calls[0]["messages"])


@pytest.mark.asyncio
async def test_partner_manager_send_message_forwards_extra_context_on_chat_partner(
    partners_root, model
):
    from deeptutor.services.partners.manager import PartnerConfig, PartnerManager

    client = model([{"content": "特征值可以通过特征多项式来求。", "finish_reason": "stop"}])
    extra = "<learning_context>\n最近错题：特征向量忘记归一化\n</learning_context>"

    with paths.user_context(paths.local_admin_user()):
        manager = PartnerManager()
        manager.save_config("ada", PartnerConfig(name="Ada", language="zh"), auto_start=True)
        await manager.start_partner("ada")
        try:
            reply = await manager.send_message("ada", "怎么求特征值？", extra_context=extra)
        finally:
            await manager.stop_partner("ada")

        assert reply == "特征值可以通过特征多项式来求。"
        messages = client.calls[0]["messages"]
        assert messages[0]["role"] == "system"
        assert "特征向量忘记归一化" not in messages[0]["content"]
        assert messages[-1]["role"] == "user"
        assert "特征向量忘记归一化" in messages[-1]["content"]
        assert "怎么求特征值？" in messages[-1]["content"]

        store = session_store_for("ada", None)
        history = store.conversation_history("partner:ada")
        assert [(m["role"], m["content"]) for m in history] == [
            ("user", "怎么求特征值？"),
            ("assistant", "特征值可以通过特征多项式来求。"),
        ]
        assert "特征向量忘记归一化" not in str(store.messages("partner:ada"))
