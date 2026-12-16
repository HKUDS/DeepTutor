"""真实私人学伴执行路径，模型和外部发送使用隔离测试替身。"""

import asyncio

import pytest

from deeptutor.partners.bus.events import InboundMessage
from deeptutor.services.companion.module_service import get_scheduler, reset_scheduler
from deeptutor.services.partners.interaction import session_store_for

from .test_companion_turns import model as model
from .test_companion_turns import owner as owner
from .test_companion_turns import runner as runner
from .test_companion_turns import tool_round


@pytest.fixture(autouse=True)
def isolated_scheduler(partners_root):
    reset_scheduler()
    yield
    reset_scheduler()


def web(actor, key, text):
    return InboundMessage(
        "web", "web", "main", text, actor=actor, metadata={"client_submission_id": key}
    )


@pytest.mark.asyncio
async def test_repeat_submission_reuses_final_without_a_second_answer(owner, runner, model):
    client = model([{"content": "初等行变换。", "finish_reason": "stop"}])
    for _ in range(2):
        assert await runner.process_message(web(owner, "1", "怎么求秩")) == "初等行变换。"
    assert client.call_count == 1
    rows = get_scheduler().queue.list_for_user(owner.id)
    assert len(rows) == 1 and rows[0]["status"] == "delivered"
    history = session_store_for(runner.partner_id, owner).messages("companion:main")
    assert [row["content"] for row in history] == ["怎么求秩", "初等行变换。"]


async def wait_for_inputs(owner, count):
    async def wait():
        while (
            len(
                [
                    r
                    for r in get_scheduler().queue.list_for_user(owner.id)
                    if r["kind"] == "user_message"
                ]
            )
            < count
        ):
            await asyncio.sleep(0.01)

    await asyncio.wait_for(wait(), 5)


def pause_first_request(client):
    started = asyncio.Event()
    resume = asyncio.Event()
    create = client.chat.completions.create

    async def call(**kwargs):
        started.set()
        await resume.wait()
        return await create(**kwargs)

    client.chat.completions.create = call
    return started, resume


@pytest.mark.asyncio
@pytest.mark.parametrize("next_step", [True, False])
async def test_steer_at_step_or_run_the_unread_message_next(owner, runner, model, next_step):
    first = (
        tool_round("partner_read")
        if next_step
        else [{"content": "第一次回答", "finish_reason": "stop"}]
    )
    client = model(first, [{"content": "用几何解释。", "finish_reason": "stop"}])
    started, resume = pause_first_request(client)
    main = asyncio.create_task(runner.process_message(web(owner, "1", "讲一下矩阵的秩")))
    await asyncio.wait_for(started.wait(), 5)
    follow = asyncio.create_task(runner.process_message(web(owner, "2", "补个几何例子")))
    await wait_for_inputs(owner, 2)
    resume.set()
    answers = await asyncio.wait_for(asyncio.gather(main, follow), 5)
    assert client.call_count == 2
    assert str(client.calls[1]["messages"]).count("补个几何例子") == 1
    history = session_store_for(runner.partner_id, owner).messages("companion:main")
    replay = session_store_for(runner.partner_id, owner).model_history("companion:main")
    assert str(replay).count("讲一下矩阵的秩") == 1
    assert str(replay).count("补个几何例子") == 1
    if next_step:
        assert answers == ["用几何解释。", ""]
        assert [r["content"] for r in history] == ["讲一下矩阵的秩", "补个几何例子", "用几何解释。"]
    else:
        assert answers == ["第一次回答", "用几何解释。"]
        assert [r["content"] for r in history] == [
            "讲一下矩阵的秩",
            "第一次回答",
            "补个几何例子",
            "用几何解释。",
        ]


@pytest.fixture
def timed(monkeypatch, owner, runner):
    from datetime import datetime, timezone
    import json

    from deeptutor.services.companion import module_service
    from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec
    from deeptutor.services.companion.mocks import MockDelivery
    from tests.services.companion.conftest import Clock

    clock = Clock(int(datetime(2026, 12, 12, 19, 59, tzinfo=timezone.utc).timestamp() * 1000))
    delivery = MockDelivery()
    scheduler = module_service.create_scheduler(now_ms=clock, delivery=lambda: delivery)
    monkeypatch.setattr(module_service, "_scheduler", scheduler)
    spec = AgreementSpec("一道矩阵题", AgreementSchedule("daily", "UTC", local_time="20:00"))
    agreement = scheduler.agreements.create(
        owner.id, spec, companion_id=runner.partner_id
    ).agreement
    return clock, scheduler, agreement, delivery


@pytest.mark.asyncio
async def test_due_scan_uses_private_model_in_an_owner_context(timed, owner, runner, model):
    from deeptutor.multi_user.paths import local_admin_user, user_context

    clock, scheduler, agreement, delivery = timed
    client = model([{"content": "求单位矩阵的秩。", "finish_reason": "stop"}])
    clock.advance(minutes=1)
    with user_context(local_admin_user()):
        results = await scheduler.tick()
    assert len(results) == 1
    assert client.call_count == 1
    assert [msg["content"] for msg in delivery.delivered.values()] == ["求单位矩阵的秩。"]
    assert not session_store_for(runner.partner_id, owner).list_sessions()


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before", "generating", "saved", "delivered"])
async def test_skip_only_tonight_across_commit_boundary(timed, runner, owner, model, when):
    from deeptutor.services.companion.contracts import agreement_event_id

    clock, scheduler, agreement, delivery = timed
    today = agreement_event_id(agreement.agreement_id, agreement.next_run_at_ms)
    tomorrow = agreement.next_run_at_ms + 86400_000
    now = [{"content": "今天的题", "finish_reason": "stop"}]
    next_day = [{"content": "明天的题", "finish_reason": "stop"}]
    client = model(*([now] if when in {"generating", "delivered"} else []), next_day)
    if when != "before":
        clock.advance(minutes=1)
    if when == "generating":
        started, resume = pause_first_request(client)
        active = asyncio.create_task(scheduler.tick())
        await asyncio.wait_for(started.wait(), 5)
    elif when == "saved":
        scheduler.agreements.fire_due()
        event = scheduler.queue.claim_next(runner.partner_id)
        scheduler.queue.record_turn(event, "今天的题", [])
        scheduler.queue.defer(event, clock(), detail="retry")
    elif when == "delivered":
        await scheduler.tick()

    request = asyncio.create_task(runner.process_message(web(owner, "skip", "今晚不做了")))
    if when == "generating":
        await wait_for_inputs(owner, 1)
        resume.set()
        await asyncio.wait_for(active, 5)
    answer = await asyncio.wait_for(request, 5)
    if when == "before":
        clock.advance(minutes=1)
    await scheduler.tick()
    if when == "delivered":
        assert "已经" in answer and delivery.calls == 1
        assert scheduler.queue.get(today)["status"] == "delivered"
    else:
        assert "跳过" in answer and delivery.calls == 0
        assert scheduler.queue.get(today)["status"] == "skipped"
    assert scheduler.agreements.get(owner.id, agreement.agreement_id).next_run_at_ms == tomorrow
    assert [
        m["content"] for m in session_store_for(runner.partner_id, owner).messages("companion:main")
    ] == ["今晚不做了", answer]
    clock.advance(hours=24)
    await scheduler.tick()
    assert list(delivery.delivered.values())[-1]["content"] == "明天的题"


@pytest.mark.asyncio
async def test_recovery_resumes_orphaned_web_input_instead_of_sending_it_as_a_reminder(
    timed, owner, runner, model
):
    clock, scheduler, agreement, delivery = timed
    client = model([{"content": "重新接上了。", "finish_reason": "stop"}])
    receipt = scheduler.queue.enqueue_user(
        user_id=owner.id,
        companion_id=runner.partner_id,
        channel="web",
        session_key="web:main",
        submission_id="1",
        content="恢复一下",
        payload={"workspace_id": runner.config.workspace_id, "sender_id": "web", "chat_id": "main"},
    )
    dead = scheduler.queue.claim_next(runner.partner_id)
    assert dead.event_id == receipt.event_id
    clock.advance(minutes=1)
    scheduler.agreements.pause(owner.id, agreement.agreement_id)
    await scheduler.tick()
    assert scheduler.queue.get(receipt.event_id)["status"] == "delivered"
    assert client.call_count == 1 and delivery.calls == 0
    assert [
        r["content"] for r in session_store_for(runner.partner_id, owner).messages("web:main")
    ] == ["恢复一下", "重新接上了。"]


@pytest.mark.asyncio
@pytest.mark.parametrize("partial", [False, True])
async def test_history_repair_only_fills_missing_record(owner, runner, model, monkeypatch, partial):
    store = session_store_for(runner.partner_id, owner)
    actual_append = store.append
    client = model([{"content": "已生成的答案", "finish_reason": "stop"}])

    def interrupt(session_key, role, content, **kwargs):
        if role == "assistant":
            if partial:
                with store._path(session_key).open("ab") as stream:
                    stream.write('{"role":"assistant","content":"答案'.encode()[:-1])
            raise OSError("disk unavailable")
        actual_append(session_key, role, content, **kwargs)

    with monkeypatch.context() as mock:
        mock.setattr(store, "append", interrupt)
        with pytest.raises(OSError):
            await runner.process_message(web(owner, "q", "我的问题"))
    await get_scheduler().tick()
    assert client.call_count == 1
    assert [row["content"] for row in store.messages("companion:main")] == [
        "我的问题",
        "已生成的答案",
    ]


@pytest.mark.asyncio
async def test_retried_im_frame_is_answered_and_mirrored_only_once(owner, runner, model):
    from deeptutor.services.partners.links import issue_link_code

    code = issue_link_code(runner.partner_id, owner.id).code

    def feishu(text):
        return InboundMessage(
            "feishu", "42", "inbox", text, metadata={"chat_type": "p2p", "message_id": "m1"}
        )

    await runner.process_message(feishu(f"/link {code}"))
    activity = []

    async def mirror(msg, frame):
        activity.append(frame["type"])

    runner.on_channel_activity = mirror
    client = model([{"content": "开始吧", "finish_reason": "stop"}])
    for _ in range(2):
        await runner._handle_inbound(feishu("开始"))
    assert activity.count("user_echo") == activity.count("content") == 1
    assert client.call_count == 1
    finals = []
    while not runner.bus.outbound.empty():
        message = runner.bus.outbound.get_nowait()
        if message.content == "开始吧":
            finals.append(message)
    assert len(finals) == 1


@pytest.mark.asyncio
async def test_live_web_steering_preserves_stream_and_submission_ids(owner, runner, model):
    from deeptutor.services.partners import get_partner_manager

    manager = get_partner_manager()
    pid = runner.partner_id
    client = model(tool_round("partner_read"), [{"content": "几何解释", "finish_reason": "stop"}])
    started, resume = pause_first_request(client)
    await manager.start_partner(pid)
    try:
        live = manager.start_web_turn(
            pid, "web-main", "矩阵的秩", account_id=owner.id, client_submission_id="first"
        )
        assert len(get_scheduler().queue.list_for_user(owner.id)) == 1
        frames = live.subscribe()
        await asyncio.wait_for(started.wait(), 5)
        for _ in range(2):
            assert (
                manager.start_web_turn(
                    pid,
                    "web-main",
                    "举个几何例子",
                    account_id=owner.id,
                    client_submission_id="next",
                )
                is live
            )
        resume.set()
        await asyncio.wait_for(live.task, 5)
        received = []
        while not frames.empty():
            received.append(frames.get_nowait())
        assert [f["content"] for f in received if f["type"] == "content"] == ["几何解释"]
        assert received[-1]["type"] == "done"
        assert client.call_count == 2
        assert str(client.calls[-1]["messages"]).count("举个几何例子") == 1
        assert [r["content"] for r in session_store_for(pid, owner).messages("web-main")] == [
            "矩阵的秩",
            "举个几何例子",
            "几何解释",
        ]
    finally:
        resume.set()
        await manager.stop_partner(pid, preserve_auto_start=True)


@pytest.mark.asyncio
async def test_http_accepts_followup_and_replays_by_submission_id(owner, runner, model):
    from deeptutor.api.routers.partners import ChatMessageRequest, partner_chat_http
    from deeptutor.services.partners import get_partner_manager

    pid = runner.partner_id
    client = model(tool_round("partner_read"), [{"content": "一个平面", "finish_reason": "stop"}])
    started, resume = pause_first_request(client)

    def send(key, text):
        return partner_chat_http(
            pid, ChatMessageRequest(session_key="web-main", client_submission_id=key, content=text)
        )

    first = asyncio.create_task(send("q", "秩等于二"))
    try:
        await asyncio.wait_for(started.wait(), 5)
        second = asyncio.create_task(send("r", "举个几何例子"))
        await asyncio.sleep(0)
        if second.done():
            await second
        await wait_for_inputs(owner, 2)
        resume.set()
        a, b = await asyncio.wait_for(asyncio.gather(first, second), 5)
        assert a["content"] == "一个平面" and b["content"] == ""
        assert (await send("q", "秩等于二"))["content"] == "一个平面"
        assert client.call_count == 2
        assert str(client.calls[-1]["messages"]).count("举个几何例子") == 1
    finally:
        resume.set()
        await first
        await get_partner_manager().stop_partner(pid, preserve_auto_start=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("started", [False, True])
async def test_explicit_web_stop_cancels_admitted_inputs_before_recovery(
    timed, owner, runner, model, started
):
    from deeptutor.services.partners import get_partner_manager

    clock, scheduler, agreement, delivery = timed
    manager = get_partner_manager()
    pid = runner.partner_id
    client = model([{"content": "不应重新生成", "finish_reason": "stop"}])
    entered, resume = pause_first_request(client)
    await manager.start_partner(pid)
    try:
        turn = manager.start_web_turn(pid, "web-main", "开始", account_id=owner.id)
        if started:
            await asyncio.wait_for(entered.wait(), 5)
        manager.start_web_turn(pid, "web-main", "补充", account_id=owner.id)
        assert manager.stop_web_turn(pid, "web-main")
        await asyncio.gather(turn.task, return_exceptions=True)
        resume.set()
        scheduler.agreements.pause(owner.id, agreement.agreement_id)
        clock.advance(minutes=2)
        await scheduler.tick()
        assert client.call_count == 0
        assert not scheduler.queue.session_busy(owner.id, pid, "web-main")
        assert not session_store_for(pid, owner).messages("web-main")
    finally:
        resume.set()
        await manager.stop_partner(pid, preserve_auto_start=True)


@pytest.mark.asyncio
async def test_waiting_message_rechecks_account_before_generating(owner, runner, model):
    from deeptutor.multi_user import identity

    queue = get_scheduler().queue
    prior = queue.enqueue_user(
        user_id=owner.id,
        companion_id=runner.partner_id,
        channel="web",
        session_key="web:elsewhere",
        submission_id="active",
        content="上一轮",
        payload={},
    )
    active = queue.claim_next(event_id=prior.event_id)
    client = model([{"content": "访问过期", "finish_reason": "stop"}])
    task = asyncio.create_task(runner.process_message(web(owner, "new", "我要查询")))
    await wait_for_inputs(owner, 2)
    assert identity.delete_user("alice")
    queue.finish(active, "delivered")
    with pytest.raises(PermissionError):
        await asyncio.wait_for(task, 5)
    assert client.call_count == 0


@pytest.mark.asyncio
async def test_duplicate_request_recovers_an_expired_turn_without_leader(
    timed, owner, runner, model
):
    from deeptutor.services.partners.companion_runtime import admit

    clock, scheduler, _, _ = timed
    request = web(owner, "retry", "继续")
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    first = admit(request, runner._prepare_turn(request, PartnerTurnOptions()).companion)
    original = scheduler.queue.claim_next(event_id=first.event_id)
    clock.advance(minutes=2)
    client = model([{"content": "接着说。", "finish_reason": "stop"}])
    assert (
        await asyncio.wait_for(runner.process_message(web(owner, "retry", "继续")), 2) == "接着说。"
    )
    assert not scheduler.queue.finish(original, "failed")
    assert client.call_count == 1


@pytest.mark.asyncio
async def test_memory_write_and_lost_worker_are_not_replayed(timed, owner, runner, model):
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    clock, scheduler, agreement, _ = timed
    scheduler.agreements.pause(owner.id, agreement.agreement_id)
    runner.config.backup_llm_selection = {"model": "backup"}
    client = model(
        tool_round("partner_memorize", '{"op":"add","text":"讲解时先举例"}'),
        [{"content": "记住了", "finish_reason": "stop"}],
    )
    create = client.chat.completions.create

    async def expire(**kwargs):
        if client.call_count == 1:
            clock.advance(minutes=2)
            await scheduler.tick()
        return await create(**kwargs)

    client.chat.completions.create = expire
    with pytest.raises(RuntimeError):
        await runner.process_message(
            web(owner, "remember", "以后讲解时先举例"),
            options=PartnerTurnOptions(capture_events=False),
        )
    (row,) = scheduler.queue.list_for_user(owner.id)
    assert (row["status"], row["detail"]) == ("failed", "effects_unknown")
    assert client.call_count == 2
    with pytest.raises(RuntimeError, match="effects_unknown"):
        await runner.process_message(web(owner, "remember", "以后讲解时先举例"))
    assert client.call_count == 2


@pytest.mark.asyncio
async def test_fast_answer_survives_websocket_ack_delay(timed, owner, runner, monkeypatch):
    import json

    from fastapi import WebSocketDisconnect

    from deeptutor.api.routers import auth
    from deeptutor.api.routers.partners import partner_chat_ws
    from deeptutor.services.partners import get_partner_manager

    frames = []
    done = asyncio.Event()
    pid = runner.partner_id
    manager = get_partner_manager()

    async def authenticate(socket):
        return None

    class Socket:
        sent = False

        async def accept(self):
            pass

        async def receive_text(self):
            if not self.sent:
                self.sent = True
                return json.dumps(
                    {"session_key": "web-main", "content": "今晚算了", "client_submission_id": "q"}
                )
            await done.wait()
            raise WebSocketDisconnect()

        async def send_json(self, frame):
            frames.append(frame)
            if frame["type"] == "accepted":
                live = manager.subscribe_web_turn(pid, "web-main")
                if live:
                    await live.task
            if frame["type"] == "done":
                done.set()

    manager.save_config(pid, runner.config, auto_start=False)
    monkeypatch.setattr(auth, "ws_require_auth", authenticate)
    try:
        await asyncio.wait_for(partner_chat_ws(Socket(), pid), 5)
        assert frames[0]["supports_steering"]
        assert [frame["type"] for frame in frames] == ["ready", "accepted", "content", "done"]
        assert "跳过" in frames[2]["content"]
    finally:
        await manager.stop_partner(pid, preserve_auto_start=True)


@pytest.mark.asyncio
async def test_stored_question_is_not_delivered_after_account_deletion(timed, owner, runner):
    from deeptutor.multi_user import identity

    clock, scheduler, _, delivery = timed
    clock.advance(minutes=1)
    scheduler.agreements.fire_due()
    event = scheduler.queue.claim_next(runner.partner_id)
    assert scheduler.queue.record_turn(event, "待投递的题目", [])
    scheduler.queue.defer(event, clock(), detail="retry")
    assert identity.delete_user("alice")
    await scheduler.tick()
    assert delivery.calls == 0


@pytest.mark.asyncio
async def test_cross_channel_skip_interrupts_question_and_stays_in_linked_history(
    timed, owner, runner, model
):
    from deeptutor.services.partners.links import issue_link_code

    clock, scheduler, _, delivery = timed
    code = issue_link_code(runner.partner_id, owner.id).code

    def incoming(text):
        return InboundMessage(
            "feishu", "42", "direct", text, metadata={"chat_type": "p2p", "message_id": "skip"}
        )

    await runner.process_message(incoming(f"/link {code}"))
    client = model([{"content": "过时的题目", "finish_reason": "stop"}])
    started, resume = pause_first_request(client)
    clock.advance(minutes=1)
    tick = asyncio.create_task(scheduler.tick())
    await asyncio.wait_for(started.wait(), 5)
    inbound = asyncio.create_task(runner._handle_inbound(incoming("今晚算了")))
    try:
        await wait_for_inputs(owner, 1)
    finally:
        resume.set()
    await asyncio.wait_for(asyncio.gather(tick, inbound), 5)
    await scheduler.tick()
    assert delivery.calls == 0
    store = session_store_for(runner.partner_id, owner)
    assert not store.messages("web:main")
    assert "跳过" in store.messages("companion:main")[-1]["content"]
    assert client.call_count == 1


@pytest.mark.asyncio
async def test_skip_does_not_guess_between_two_agreements(timed, runner, owner):
    from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec

    _, scheduler, _, _ = timed
    second = AgreementSpec(
        "回顾今天的学习进度", AgreementSchedule("daily", "UTC", local_time="21:00")
    )
    scheduler.agreements.create(owner.id, second, companion_id=runner.partner_id)
    answer = await runner.process_message(web(owner, "q", "今晚算了"))
    assert "哪一项" in answer
    assert all(r["kind"] == "user_message" for r in scheduler.queue.list_for_user(owner.id))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unrelated", ["提醒我上传报告", "回顾昨天的问题", "整理专题笔记", "确认研究课题"]
)
async def test_skipping_a_question_leaves_an_unrelated_agreement_alone(
    timed, runner, owner, unrelated
):
    from deeptutor.services.companion.contracts import AgreementSpec

    _, scheduler, first, _ = timed
    scheduler.agreements.update(
        owner.id, first.agreement_id, AgreementSpec(unrelated, first.spec.schedule)
    )
    answer = await runner.process_message(web(owner, "q", "今晚不用出题了"))
    assert "没查到" in answer
    assert all(r["kind"] == "user_message" for r in scheduler.queue.list_for_user(owner.id))


@pytest.mark.asyncio
@pytest.mark.parametrize("identifier", [{"client_msg_id": "client"}, {"ts": "123.456"}])
async def test_slack_replay_and_private_recovery(timed, owner, runner, model, identifier):
    from deeptutor.services.partners.companion_runtime import admit
    from deeptutor.services.partners.links import issue_link_code
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    clock, scheduler, agreement, _ = timed
    scheduler.agreements.pause(owner.id, agreement.agreement_id)

    def message(text):
        return InboundMessage(
            "slack",
            "alice",
            "D1",
            text,
            metadata={"slack": {"channel_type": "im", "event": {**identifier, "text": text}}},
        )

    code = issue_link_code(runner.partner_id, owner.id).code
    await runner.process_message(message(f"/link {code}"))
    client = model([{"content": "收到", "finish_reason": "stop"}])
    msg = message("请继续")
    receipt = admit(msg, runner._prepare_turn(msg, PartnerTurnOptions()).companion)
    await runner._handle_inbound(message("请继续"))
    assert len(scheduler.queue.list_for_user(owner.id)) == 1
    clock.advance(minutes=2)
    await scheduler.tick()
    assert scheduler.queue.get(receipt.event_id)["status"] == "delivered"
    await runner._handle_inbound(message("请继续"))
    assert client.call_count == 1
    assert [
        m["content"] for m in session_store_for(runner.partner_id, owner).messages("companion:main")
    ] == ["请继续", "收到"]


@pytest.mark.asyncio
async def test_only_new_persisted_input_acknowledges_unread(owner, runner, model, monkeypatch):
    from unittest.mock import Mock

    from deeptutor.services.partners import companion_delivery
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    sync = Mock()
    monkeypatch.setattr(companion_delivery, "on_user_reply", sync)
    model([{"content": "好的", "finish_reason": "stop"}])
    await runner.process_message(
        web(owner, "gen", "生成"), options=PartnerTurnOptions(persist=False)
    )
    sync.assert_not_called()
    model([{"content": "收到", "finish_reason": "stop"}])
    for _ in range(2):
        await runner.process_message(web(owner, "same", "继续"))
    sync.assert_called_once_with(runner.partner_id, owner, source="web")


@pytest.mark.asyncio
async def test_regenerated_candidate_sees_this_interruption_only(timed, runner, owner, model):
    clock, scheduler, _, delivery = timed
    client = model(
        [{"content": "之前的回复", "finish_reason": "stop"}],
        [{"content": "好，今天换成概率题。", "finish_reason": "stop"}],
        [{"content": "一枚均匀硬币掷两次，恰好一次正面的概率是多少？", "finish_reason": "stop"}],
        [{"content": "第二天的矩阵题", "finish_reason": "stop"}],
    )
    await runner.process_message(web(owner, "before", "之前的不相关内容"))
    clock.advance(minutes=1)
    scheduler.timers.fire_due()
    event = scheduler.queue.claim_next(runner.partner_id)
    assert scheduler.queue.record_turn(event, "旧稿", [])
    scheduler.queue.defer(event, clock(), detail="retry")
    await runner.process_message(web(owner, "interrupt", "今天换成概率题"))
    await scheduler.tick()
    request = client.calls[-1]
    assert "今天换成概率题" in str(request["messages"])
    assert "之前的不相关内容" not in str(request["messages"])
    assert "旧稿" not in str(request["messages"])
    assert {s["function"]["name"] for s in request["tools"]} == {"partner_read"}
    assert len(delivery.delivered) == 1
    clock.advance(hours=24)
    await scheduler.tick()
    assert "今天换成概率题" not in str(client.calls[-1]["messages"])
    assert len(delivery.delivered) == 2


@pytest.mark.asyncio
async def test_recover_user_preserves_extra_context_without_persisting(timed, owner, runner, model):
    from datetime import datetime, timezone
    import json

    from deeptutor.services.companion.companion_chat import build_learning_context
    from deeptutor.services.companion.contracts import LearningSnapshot
    from deeptutor.services.partners.companion_runtime import admit
    from deeptutor.services.partners.runtime import PartnerTurnOptions

    clock, scheduler, agreement, _ = timed
    scheduler.agreements.pause(owner.id, agreement.agreement_id)
    mistake = "条件概率与全概率公式混淆"
    extra = build_learning_context(
        LearningSnapshot(
            owner.id,
            datetime.fromtimestamp(clock() / 1000, timezone.utc),
            mistakes=[{"topic": "概率论", "question": mistake}],
        )
    )
    msg = web(owner, "recover-extra-ctx", "帮我捋一下贝叶斯公式")
    receipt = admit(
        msg, runner._prepare_turn(msg, PartnerTurnOptions()).companion, extra_context=extra
    )
    assert (
        json.loads(scheduler.queue.get(receipt.event_id)["payload_json"])["extra_context"] == extra
    )

    client = model([{"content": "先画出条件概率的样本空间划分。", "finish_reason": "stop"}])
    clock.advance(minutes=2)
    await scheduler.tick()

    assert scheduler.queue.get(receipt.event_id)["status"] == "delivered"
    assert client.call_count == 1
    messages = client.calls[0]["messages"]
    assert messages[0]["role"] == "system"
    assert mistake not in messages[0]["content"]
    assert "[Runtime context: partner_learning]" in str(messages)
    assert mistake in str([m for m in messages if m["role"] == "user"])

    store = session_store_for(runner.partner_id, owner)
    assert [m["content"] for m in store.messages("companion:main")] == [
        "帮我捋一下贝叶斯公式",
        "先画出条件概率的样本空间划分。",
    ]
    assert mistake not in str(store.messages("companion:main"))
