"""M4 平级频道的真实 HTTP、对话、调度与渠道接续。"""

import pytest

from .test_companion_agreements import api as api
from .test_companion_follow_ups import QUESTION, answer, grant, propose
from .test_companion_follow_ups import scenario as scenario
from .test_companion_runtime import isolated_scheduler as isolated_scheduler
from .test_companion_runtime import timed as timed
from .test_companion_turns import model as model
from .test_companion_turns import owner as owner
from .test_companion_turns import runner as runner

BASE = "/partners/companion"
MAIN = "companion:main"


def create(api, name):
    response = api.post(BASE + "/channels", json={"name": name})
    assert response.status_code == 200, response.text
    return response.json()["topic"]


def test_channels_have_stable_keys_and_are_private(owner, api):
    from deeptutor.multi_user import identity, paths
    from deeptutor.services.partners.interaction import actor_for_account

    first = api.post(BASE + "/open", json={}).json()
    assert [c["topic"] for c in first["channels"]] == [MAIN]
    math = create(api, "线代")
    thesis = create(api, "毕业设计")
    assert math != thesis
    endpoint = BASE + "/channels/" + math
    assert api.patch(endpoint, json={"name": "线性代数"}).is_success
    rows = api.get(BASE + "/state").json()["channels"]
    assert [(x["topic"], x["name"]) for x in rows[1:]] == [(math, "线性代数"), (thesis, "毕业设计")]
    other = actor_for_account(identity.save_user("bob", "dummy", "admin")["id"])
    with paths.user_context(other):
        assert len(api.post(BASE + "/open", json={}).json()["channels"]) == 1
        assert api.patch(endpoint, json={"name": "错误"}).status_code == 404


@pytest.mark.asyncio
async def test_private_web_keeps_two_channels_independent(owner, api, runner, model):
    from fastapi import HTTPException

    from deeptutor.api.routers.partners import ChatMessageRequest, partner_chat_http
    from deeptutor.services.partners import get_partner_manager
    from deeptutor.services.partners.web_continuity import set_web_continuity

    pid = runner.partner_id
    set_web_continuity(pid, owner.id, enabled=True, session_key="old-web")
    math, thesis = create(api, "线代"), create(api, "毕业设计")
    manager = get_partner_manager()
    client = model(
        *[[{"content": x, "finish_reason": "stop"}] for x in ["行变换", "第三章", "秩为二"]]
    )
    try:
        for key, question in [(math, "矩阵"), (thesis, "实验方案"), (math, "接着讲")]:
            await partner_chat_http(pid, ChatMessageRequest(content=question, session_key=key))
        assert [m["content"] for m in manager.get_history(pid, session_key=math)] == [
            "矩阵",
            "行变换",
            "接着讲",
            "秩为二",
        ]
        assert "实验方案" not in str(client.calls[2]["messages"])
        with pytest.raises(HTTPException) as err:
            await partner_chat_http(
                pid, ChatMessageRequest(content="test", session_key="companion:missing")
            )
        assert err.value.status_code == 403
    finally:
        await manager.stop_partner(pid)


@pytest.mark.asyncio
async def test_independent_leases_during_slow_response(owner, api, runner, model):
    import asyncio

    from deeptutor.partners.bus.events import InboundMessage
    from deeptutor.services.companion.module_service import get_scheduler

    from .test_companion_runtime import wait_for_inputs

    first, second = create(api, "线代"), create(api, "毕设")
    client = model(*[[{"content": x, "finish_reason": "stop"}] for x in ["快", "慢"]])
    started, release = asyncio.Event(), asyncio.Event()
    create_response = client.chat.completions.create

    async def call(**kwargs):
        if not started.is_set():
            started.set()
            await release.wait()
        return await create_response(**kwargs)

    client.chat.completions.create = call

    def send(key):
        return runner.process_message(
            InboundMessage("web", "web", "web", "继续", actor=owner, session_key_override=key)
        )

    slow = asyncio.create_task(send(first))
    await asyncio.wait_for(started.wait(), 4)
    fast = asyncio.create_task(send(second))
    try:
        await wait_for_inputs(owner, 2)
        assert {e["topic"] for e in get_scheduler().queue.list_for_user(owner.id)} == {
            first,
            second,
        }
        assert await asyncio.wait_for(fast, 3) == "快"
        assert not slow.done()
    finally:
        release.set()
        await asyncio.gather(slow, fast, return_exceptions=True)
    assert slow.result() == "慢"


def test_same_agreement_separate_channels(owner, runner, api):
    from .test_companion_agreements import DAILY

    math, thesis = create(api, "线代"), create(api, "毕业设计")
    endpoint = BASE + "/agreements"

    def schedule(key):
        response = api.post(endpoint, json={**DAILY, "topic": key})
        assert response.is_success, response.text
        return response.json()["agreement_id"]

    one, two = schedule(math), schedule(thesis)
    assert one == schedule(math) and one != two
    assert {a["topic"] for a in api.get(BASE + "/state").json()["agreements"]} == {math, thesis}
    assert (
        api.post(
            endpoint, json={"action": "pause", "agreement_id": one, "topic": thesis}
        ).status_code
        == 404
    )
    assert api.post(endpoint, json={**DAILY, "topic": "companion:missing"}).status_code == 403


@pytest.mark.asyncio
async def test_scheduled_channel_and_follow_up_survive_restart(scenario, owner, runner, api, model):
    from deeptutor.partners.bus.events import InboundMessage
    from deeptutor.services.partners.interaction import session_store_for

    from .test_companion_turns import tool_round

    clock, runtime, main, restart = scenario
    runtime.agreements.pause(owner.id, main.agreement_id)
    math = create(api, "线代")
    a = runtime.agreements.create(
        owner.id, main.spec, companion_id=runner.partner_id, topic=math
    ).agreement
    grant(runtime, a)
    store = session_store_for(runner.partner_id, owner)
    store.append(MAIN, "user", "无关毕设记录")
    client = model(propose(), answer(QUESTION), answer("不错"), tool_round("stay_quiet"))
    clock.advance(minutes=1)
    (original,) = await runtime.tick()
    assert original.status == "delivered"
    assert [m["content"] for m in store.messages(math)] == [QUESTION]
    await runner.process_message(
        InboundMessage("web", "web", "web", "秩是2", actor=owner, session_key_override=math)
    )
    clock.advance(minutes=30)
    (last,) = await restart().tick()
    assert last.status == "skipped"
    history = str(client.calls[-1]["messages"])
    assert "秩是2" in history and "无关毕设记录" not in history
    assert len(store.messages(MAIN)) == 1


@pytest.mark.asyncio
async def test_read_only_marks_the_source_channel(scenario, owner, runner, api, model):
    clock, runtime, main, _ = scenario
    math = create(api, "线代")
    model(answer("主频道题目"), answer("线代题目"))
    clock.advance(minutes=1)
    (first,) = await runtime.tick()
    from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec

    spec = AgreementSpec("第二道题", AgreementSchedule("once", "UTC", at_ms=clock() + 1000))
    runtime.agreements.create(owner.id, spec, companion_id=runner.partner_id, topic=math)
    clock.advance(minutes=1)
    (second,) = await runtime.tick()
    assert first.status == second.status == "delivered"
    remaining = api.post(BASE + "/read", json={"message_id": second.message_id}).json()
    assert remaining["unread_count"] == 1 and remaining["latest_unread"] == first.message_id
    channels = api.get(BASE + "/state").json()["channels"]
    assert [x["unread_count"] for x in channels] == [1, 0]


@pytest.mark.asyncio
@pytest.mark.parametrize("segment", [0, 1])
async def test_quoted_feishu_uses_original_channel_and_requires_known_receipt(
    scenario, owner, runner, api, model, monkeypatch, segment
):
    from types import SimpleNamespace

    from deeptutor.partners.bus.events import InboundMessage
    from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec
    from deeptutor.services.partners.interaction import session_store_for
    from deeptutor.services.partners.links import remove_link
    from deeptutor.services.partners.manager import get_partner_manager
    from tests.services.companion.test_with_module_c import bind_feishu

    clock, runtime, main, _ = scenario
    pid = runner.partner_id
    from deeptutor.partners.channels.feishu import FeishuChannel
    from deeptutor.services.partners.links import issue_link_code, redeem_link_code

    monkeypatch.setattr(FeishuChannel, "_detect_msg_format", lambda *_: "card")
    monkeypatch.setattr(FeishuChannel, "_split_elements_by_table_limit", lambda *_: [["A"], ["B"]])
    calls = bind_feishu(
        SimpleNamespace(manager=get_partner_manager(), pid=pid, owner=owner),
        monkeypatch,
        ["om_math0", "om_math1", "om_main0", "om_main1"],
    )
    math = create(api, "线代")
    spec = AgreementSpec("线代题", AgreementSchedule("once", "UTC", at_ms=clock() + 1000))
    runtime.agreements.create(owner.id, spec, companion_id=pid, topic=math)
    client = model(answer(QUESTION), answer("另一题"), answer("答对了"))
    clock.advance(minutes=0.5)
    await runtime.tick()
    clock.advance(minutes=0.5)
    await runtime.tick()
    assert len(calls) == 4

    def reply(parent, mid):
        return InboundMessage(
            "feishu",
            "ou_owner",
            "ou_owner",
            "秩是2",
            metadata={"chat_type": "p2p", "message_id": mid, "parent_id": parent},
        )

    await runner._handle_inbound(reply(f"om_math{segment}", "m1"))
    await runner._handle_inbound(reply(f"om_math{segment}", "m1"))
    store = session_store_for(pid, owner)
    assert [m["content"] for m in store.messages(math)] == [QUESTION, "秩是2", "答对了"]
    assert "另一题" not in str(client.calls[-1]["messages"])
    # Skip transient IM progress frames when checking the actual destination.
    frames = [runner.bus.try_consume_outbound() for _ in range(runner.bus.outbound_size)]
    assert [
        (f.channel, f.chat_id, f.metadata["message_id"]) for f in frames if f.content == "答对了"
    ] == [("feishu", "ou_owner", "m1")]
    await runner._handle_inbound(reply("om_missing", "m2"))
    clarification = runner.bus.try_consume_outbound()
    assert clarification and clarification.chat_id == "ou_owner"
    assert QUESTION not in clarification.content
    channels = api.get(BASE + "/state").json()["channels"]
    assert [c["unread_count"] for c in channels] == [1, 0]
    await runner._handle_inbound(reply("om_main0", "m1"))
    assert remove_link(pid, owner.id, "feishu:ou_owner")
    await runner._handle_inbound(reply("om_math0", "m3"))
    assert runner.bus.outbound_size == 0
    code = issue_link_code(pid, owner.id)
    assert redeem_link_code(pid, code.code, channel="feishu", sender_id="ou_owner") == owner.id
    await runner._handle_inbound(reply("om_math1", "m4"))
    clarification = runner.bus.try_consume_outbound()
    assert clarification and QUESTION not in clarification.content
    assert client.call_count == 3
    assert [m["content"] for m in store.messages(MAIN)] == ["另一题"]
    assert (
        len([r for r in runtime.queue.list_for_user(owner.id) if r["kind"] == "user_message"]) == 1
    )


def test_channel_notes_archive_and_restore(owner, runner, api):
    from .test_companion_agreements import DAILY

    math = create(api, "线代")
    path = BASE + "/channels/" + math
    assert api.patch(path, json={"notes": "已掌握行变换"}).is_success
    assert api.patch(BASE + "/channels/" + MAIN, json={"notes": "周日复盘"}).is_success
    current = api.get(BASE + "/state").json()["channels"]
    assert [x["notes"] for x in current] == ["周日复盘", "已掌握行变换"]
    aid = api.post(BASE + "/agreements", json={**DAILY, "topic": math}).json()["agreement_id"]
    assert api.patch(path, json={"archived": True}).status_code == 409
    assert api.post(
        BASE + "/agreements", json={"action": "pause", "agreement_id": aid, "topic": math}
    ).is_success
    assert api.patch(path, json={"archived": True}).is_success
    assert api.patch(path, json={"notes": "覆盖"}).status_code == 409
    assert api.patch(BASE + "/channels/" + MAIN, json={"archived": True}).status_code == 409
    assert api.patch(path, json={"archived": False}).is_success
    restored = api.get(BASE + "/state").json()["channels"][1]
    assert restored["notes"] == "已掌握行变换" and not restored["archived"]


def test_global_tasks_use_existing_owner_and_channel(owner, runner, api, tmp_path, monkeypatch):
    from deeptutor.services.cron import service
    from deeptutor.services.cron.service import CronOwner, CronSchedule, CronService

    cron = CronService(tmp_path / "tasks.sqlite")
    monkeypatch.setattr(service, "get_cron_service", lambda: cron)
    math = create(api, "线代")
    for pid, topic, name in [
        (runner.partner_id, math, "整理错题"),
        (runner.partner_id, "web:legacy", "旧任务"),
        ("other", math, "其他人"),
    ]:
        cron.add_job(
            name=name,
            message=name,
            owner=CronOwner(kind="partner", partner_id=pid, channel="web", session_key=topic),
            schedule=CronSchedule("cron", expr="0 11 * * *", tz="UTC"),
        )
    tasks = api.get(BASE + "/state").json()["tasks"]
    assert [(task["topic"], task["name"]) for task in tasks] == [(math, "整理错题")]
    assert api.patch(BASE + "/channels/" + math, json={"archived": True}).status_code == 409


@pytest.mark.asyncio
async def test_read_notes_only_for_requested_channel(owner, runner, api, model):
    from deeptutor.partners.bus.events import InboundMessage

    from .test_companion_turns import tool_round

    math, thesis = create(api, "线代"), create(api, "毕设")
    api.patch(BASE + "/channels/" + math, json={"notes": "矩阵进度已到第二章"})
    api.patch(BASE + "/channels/" + thesis, json={"notes": "第三组实验"})
    client = model(
        tool_round("partner_search", '{"query":"进度","channel":"线代"}'), answer("第二章")
    )
    assert (
        await runner.process_message(
            InboundMessage(
                "web", "web", "web", "线代学到哪了", actor=owner, session_key_override=thesis
            )
        )
        == "第二章"
    )
    assert "第三组实验" in str(client.calls[0]["messages"])
    assert "矩阵进度已到第二章" not in str(client.calls[0]["messages"])
    assert "矩阵进度已到第二章" in str(client.calls[1]["messages"])


@pytest.mark.asyncio
async def test_channel_is_not_an_extra_branchable_session(owner, runner, api, model):
    from deeptutor.partners.bus.events import InboundMessage

    pid = runner.partner_id
    math = create(api, "线代")
    model(answer("做行变换"))
    await runner.process_message(
        InboundMessage("web", "web", "web", "开始", actor=owner, session_key_override=math)
    )
    nav = api.get("/partners/navigation").json()
    assert all(s["owner_id"] != pid for s in nav["sessions"])
    assert not api.get(f"/partners/{pid}/history").json()
    assert (
        api.get(
            f"/partners/{pid}/history/page", params={"session_key": "companion:fake"}
        ).status_code
        == 404
    )
    # The old filename alias is readable. Other spellings must not select the same file.
    legacy = math.replace(":", "_")
    assert len(api.get(f"/partners/{pid}/history", params={"session_key": legacy}).json()) == 2
    alias = math.replace(":", "/")
    assert api.get(f"/partners/{pid}/history", params={"session_key": alias}).status_code == 404
    with pytest.raises(PermissionError):
        runner._verified_scope(owner, alias)
    for action in ("archive", "delete"):
        assert (
            api.post(f"/partners/{pid}/sessions/{action}", json={"session_key": math}).status_code
            == 409
        )
    assert len(api.get(f"/partners/{pid}/history", params={"session_key": math}).json()) == 2


@pytest.mark.asyncio
async def test_skip_in_one_channel_preserves_both_tomorrows(scenario, owner, runner, api, model):
    from deeptutor.services.partners.interaction import session_store_for

    clock, runtime, main, restart = scenario
    math = create(api, "线代")
    pid = runner.partner_id
    a = runtime.agreements.create(owner.id, main.spec, companion_id=pid, topic=math).agreement
    endpoint = BASE + "/agreements"
    [listed] = api.post(endpoint, json={"action": "list", "topic": math}).json()["agreements"]
    assert listed["agreement_id"] == a.agreement_id
    skip = dict(
        action="skip_once",
        topic=math,
        agreement_id=a.agreement_id,
        scheduled_at=listed["scheduled_at"],
        revision=listed["revision"],
    )
    assert api.post(endpoint, json=skip).json()["outcome"] == "skipped"
    model(answer("今晚主频道"), answer("次日第一题"), answer("次日第二题"))
    clock.advance(minutes=1)
    await restart().tick()
    store = session_store_for(pid, owner)
    assert len(store.messages(MAIN)) == 1 and not store.messages(math)
    clock.advance(hours=24)
    await restart().tick()
    assert len(store.messages(MAIN)) == 2 and len(store.messages(math)) == 1


@pytest.mark.asyncio
async def test_restart_reclaims_only_the_original_channel(scenario, owner, runner, api, model):
    from deeptutor.services.companion.companion_inbox import CompanionInbox
    from deeptutor.services.companion.store import CompanionStore
    from deeptutor.services.partners.interaction import session_store_for

    clock, runtime, main, restart = scenario
    runtime.agreements.pause(owner.id, main.agreement_id)
    topic = create(api, "线代")
    pid = runner.partner_id
    receipt = runtime.queue.enqueue_user(
        user_id=owner.id,
        companion_id=pid,
        channel="web",
        session_key=topic,
        topic=topic,
        submission_id="restart",
        content="继续",
        payload={"workspace_id": runner.config.workspace_id, "sender_id": "web", "chat_id": "web"},
    )
    old = runtime.queue.claim_next(pid, event_id=receipt.event_id)
    clock.advance(minutes=2)
    client = model(answer("恢复成功"))
    recovered = restart()
    await recovered.tick()
    assert recovered.queue.get(receipt.event_id)["status"] == "delivered"
    assert not runtime.queue.finish(old, "failed")
    assert not await restart().tick()
    store = session_store_for(pid, owner)
    assert client.call_count == 1 and not store.messages(MAIN)
    assert [m["content"] for m in store.messages(topic)] == ["继续", "恢复成功"]


@pytest.mark.asyncio
async def test_feishu_sdk_callback_to_web_and_quoted_reply(
    scenario, owner, runner, api, model, monkeypatch
):
    import asyncio
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    lark = pytest.importorskip("lark_oapi")
    import lark_oapi.ws.client as ws

    from deeptutor.partners.channels.base import deliver_outbound
    from deeptutor.partners.channels.feishu import FeishuChannel, _card_aware_ws_client
    from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec
    from deeptutor.services.partners.manager import get_partner_manager
    from tests.services.companion.test_with_module_c import bind_feishu

    clock, runtime, main, _ = scenario
    pid = runner.partner_id
    calls = bind_feishu(
        SimpleNamespace(manager=get_partner_manager(), pid=pid, owner=owner),
        monkeypatch,
        ["om_question", "om_later"],
    )
    runtime.agreements.pause(owner.id, main.agreement_id)
    topic = create(api, "线代")
    runtime.agreements.create(owner.id, main.spec, companion_id=pid, topic=topic)
    other = create(api, "毕设")
    later = AgreementSpec("对照实验", AgreementSchedule("once", "UTC", at_ms=clock() + 120_000))
    runtime.agreements.create(owner.id, later, companion_id=pid, topic=other)
    model(answer(QUESTION), answer("为什么要控制变量？"), answer("答对了"))
    clock.advance(minutes=1)
    (first,) = await runtime.tick()
    clock.advance(minutes=1)
    (second,) = await runtime.tick()
    assert len(calls) == 2
    bus = runner.bus
    inbound = AsyncMock(wraps=bus.publish_inbound)
    monkeypatch.setattr(bus, "publish_inbound", inbound)
    channel = FeishuChannel({"enabled": True, "allow_from": ["ou_owner"]}, bus)
    channel.send_progress = False
    channel._loop = asyncio.get_running_loop()
    dispatcher = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(channel._on_message_sync)
        .build()
    )
    client = _card_aware_ws_client(lark.ws.Client, ws)("app-test", "test", event_handler=dispatcher)
    client._write_message = AsyncMock()
    payload = json.dumps(
        {
            "schema": "2.0",
            "header": {"event_type": "im.message.receive_v1", "token": ""},
            "event": {
                "sender": {"sender_type": "user", "sender_id": {"open_id": "ou_owner"}},
                "message": {
                    "chat_id": "oc_chat",
                    "chat_type": "p2p",
                    "message_type": "text",
                    "content": json.dumps({"text": "秩是二"}),
                    "message_id": "om_reply",
                    "parent_id": "om_question",
                },
            },
        }
    ).encode()
    # 两个传输帧携带同一条引用回复。逐帧确认，学伴只接收一次。
    for seq in (1, 2):
        frame = ws.Frame(SeqID=seq, LogID=seq, service=1, method=1, payload=payload)
        for key, value in (
            (ws.HEADER_TYPE, ws.MessageType.EVENT.value),
            (ws.HEADER_MESSAGE_ID, f"receive-{seq}"),
            (ws.HEADER_TRACE_ID, "test"),
            (ws.HEADER_SUM, "1"),
            (ws.HEADER_SEQ, "0"),
        ):
            frame.headers.add(key=key, value=value)
        await client._handle_data_frame(frame)
        ack = ws.Frame.FromString(client._write_message.await_args.args[0])
        assert ack.SeqID == seq and json.loads(ack.payload)["code"] == 200
    assert client._write_message.await_count == 2
    consumer = asyncio.create_task(runner.run())
    try:

        async def final_reply():
            while True:
                msg = await bus.consume_outbound()
                if not (msg.metadata.get("_thinking_notice") or msg.metadata.get("_progress")):
                    return msg

        reply = await asyncio.wait_for(final_reply(), 5)
        inbound.assert_awaited_once()
        assert reply.chat_id == "ou_owner" and reply.content == "答对了"
        send = Mock(return_value=SimpleNamespace(success=lambda: True))
        channel._client = SimpleNamespace(
            im=SimpleNamespace(v1=SimpleNamespace(message=SimpleNamespace(reply=send)))
        )
        await deliver_outbound(channel, reply)
        send.assert_called_once()
        assert send.call_args.args[0].message_id == "om_reply"
        assert bus.outbound_size == 0
    finally:
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)
    history = api.get(f"/partners/{pid}/history", params={"session_key": topic}).json()
    assert [m["content"] for m in history] == [QUESTION, "秩是二", "答对了"]
    other_history = api.get(f"/partners/{pid}/history", params={"session_key": other}).json()
    assert [m["content"] for m in other_history] == ["为什么要控制变量？"]
    assert not api.get(f"/partners/{pid}/history").json()
    remaining = api.post(BASE + "/read", json={"message_id": first.message_id}).json()
    assert remaining["unread_count"] == 1 and remaining["latest_unread"] == second.message_id


@pytest.mark.asyncio
async def test_model_can_only_append_notes_to_current_channel(owner, runner, api, model):
    from deeptutor.partners.bus.events import InboundMessage

    from .test_companion_turns import tool_round

    math = create(api, "线代")
    api.patch(BASE + "/channels/" + MAIN, json={"notes": "周五总结"})
    api.patch(BASE + "/channels/" + math, json={"notes": "第一题已完成"})
    model(
        tool_round("partner_memorize", '{"op":"channel","text":"第二题已完成"}'), answer("已记录")
    )
    await runner.process_message(
        InboundMessage(
            "web",
            "web",
            "web",
            "记在本频道笔记里，第二题已完成",
            actor=owner,
            session_key_override=math,
        )
    )
    assert [x["notes"] for x in api.get(BASE + "/state").json()["channels"]] == [
        "周五总结",
        "第一题已完成\n第二题已完成",
    ]


@pytest.mark.asyncio
async def test_shared_daily_cap_allows_only_one_publication(scenario, owner, runner, api, model):
    from deeptutor.services.partners.interaction import session_store_for

    clock, runtime, main, _ = scenario
    pid = runner.partner_id
    math = create(api, "线代")
    assert api.patch(BASE + "/settings", json={"daily_cap": 1}).is_success
    runtime.agreements.create(owner.id, main.spec, companion_id=pid, topic=math)
    model(answer("第一题"), answer("第二题"))
    clock.advance(minutes=1)
    outcomes = await runtime.tick()
    assert sum(o.status == "delivered" for o in outcomes) == 1
    store = session_store_for(pid, owner)
    assert len(store.messages(MAIN)) + len(store.messages(math)) == 1
    assert api.get(BASE + "/state").json()["unread_count"] == 1


def test_distinct_quotes_in_one_channel_start_separate_turns(owner, runner, api):
    from deeptutor.services.companion.module_service import get_scheduler

    queue = get_scheduler().queue
    topic = create(api, "线代")

    def answer_to(mid, original):
        return queue.enqueue_user(
            user_id=owner.id,
            companion_id=runner.partner_id,
            channel="feishu",
            topic=topic,
            session_key=topic,
            submission_id=mid,
            content="秩是二",
            payload={
                "workspace_id": runner.config.workspace_id,
                "metadata": {"message_id": mid, "parent_id": original},
            },
        )

    one = answer_to("a1", "q1")
    turn = queue.claim_next(runner.partner_id, event_id=one.event_id)
    assert turn
    two = answer_to("a2", "q2")
    assert not queue.read_inputs(turn)
    assert queue.submission_state(two.event_id)["status"] == "pending"
