"""从模型工具调用到本人约定的集成测试。"""

import json
import sys

import pytest

from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.runtime.turn_engine import TurnEngine
from deeptutor.services.companion.module_service import get_scheduler

from .test_companion_turns import daily as daily
from .test_companion_turns import model as model
from .test_companion_turns import owner as owner
from .test_companion_turns import runner as runner
from .test_companion_turns import tool_round, web_message

DAILY = dict(
    action="create",
    content="出一道矩阵求秩题",
    frequency="daily",
    timezone="Asia/Shanghai",
    at="20:00",
)
REQUEST = "每天晚上八点给我出一道矩阵求秩题，按北京时间。"


async def chat(model, text=REQUEST, *, history=(), **changes):
    client = model(
        tool_round("companion_agreement", json.dumps({**DAILY, **changes})),
        [{"content": "收到", "finish_reason": "stop"}],
    )
    context = UnifiedContext(
        user_message=text,
        session_id="linear",
        active_capability="chat",
        language="zh",
        conversation_history=list(history),
    )
    events = [e async for e in TurnEngine().execute(context)]
    tools = [t["function"]["name"] for t in client.calls[0]["tools"]]
    assert "companion_agreement" in tools and "cron" not in tools
    return next(e for e in events if e.type == StreamEventType.TOOL_RESULT)


@pytest.mark.asyncio
async def test_chat_creates_one_agreement_and_reports_persisted_time(owner, model):
    event = await chat(model, REQUEST + "如果没有错题，就出一道基础题。")
    receipt = event.metadata["tool_metadata"]["agreement"]
    items = get_scheduler().agreements.list_for_user(owner.id)
    assert len(items) == 1, receipt
    item = items[0]
    assert receipt["outcome"] == "created" and receipt["agreement_id"] == item.agreement_id
    assert receipt["at"] == "20:00" and receipt["timezone"] == "Asia/Shanghai"
    assert "20:00" in event.content and "Asia/Shanghai" in event.content
    assert item.spec.content == DAILY["content"]
    assert item.source == "chat" and "linear" in item.origin_ref
    assert "kind" not in receipt
    duplicate = await chat(model)
    assert duplicate.metadata["tool_metadata"]["agreement"]["outcome"] == "exists"
    assert "已有" in duplicate.content
    assert len(get_scheduler().agreements.list_for_user(owner.id)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "task",
    [
        "提醒我复习第四章",
        "按错题出一道线性代数题",
        "总结当天的复习进度",
        "总结今天的错题，再围绕最薄弱的知识点出两道题",
    ],
)
async def test_chat_finishes_with_the_saved_agreement_for_all_tasks(owner, model, task):
    payload = {**DAILY, "content": task}
    client = model(
        tool_round("companion_agreement", json.dumps(payload), content="我现在就开始做。"),
        [{"content": "这里是提前执行的结果。", "finish_reason": "stop"}],
    )
    context = UnifiedContext(
        user_message=f"每晚北京时间 20:00 {task}。",
        session_id="linear",
        active_capability="chat",
        language="zh",
    )
    events = [e async for e in TurnEngine().execute(context)]
    visible = "".join(e.content for e in events if e.type == StreamEventType.CONTENT)
    tool = next(
        t["function"]
        for t in client.calls[0]["tools"]
        if t["function"]["name"] == "companion_agreement"
    )
    assert "kind" not in tool["parameters"]["properties"]
    assert task in visible and "20:00" in visible and "Asia/Shanghai" in visible
    assert "现在就开始" not in visible and "提前执行" not in visible
    [result] = [e for e in events if e.type == StreamEventType.RESULT]
    assert result.metadata["response"] == visible
    [saved] = get_scheduler().agreements.list_for_user(owner.id)
    assert saved.spec.content == task and saved.source == "chat"
    assert client.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "time_args",
    [
        {"kind": "reminder", "at": "2026-12-12T16:03", "timezone": "UTC"},
        {"at": "+3m", "timezone": None},
        {"at": "+3m", "timezone": "Asia/Shanghai"},
    ],
)
async def test_relative_request_reaches_partner_once_with_the_original_task(
    owner, runner, model, monkeypatch, time_args
):
    from datetime import datetime, timezone

    from deeptutor.services.companion import module_service
    from deeptutor.services.companion.contracts import CompanionSettings
    from deeptutor.services.companion.mocks import MockDelivery
    from tests.services.companion.conftest import Clock

    clock = Clock(int(datetime(2026, 12, 12, 16, 0, tzinfo=timezone.utc).timestamp() * 1000))
    delivery = MockDelivery()
    scheduler = module_service.create_scheduler(now_ms=clock, delivery=lambda: delivery)
    monkeypatch.setattr(module_service, "_scheduler", scheduler)
    task = "给学习者出一道线性代数题，等他作答后再讲解。"
    scheduler.queue.save_settings(CompanionSettings(runner.partner_id, timezone="UTC"))
    receipt = await chat(
        model,
        "三分钟后给我出一道线性代数题。",
        content=task,
        frequency="once",
        **time_args,
    )
    assert task in receipt.content and "16:03" in receipt.content and "UTC" in receipt.content
    assert not scheduler.queue.list_for_user(owner.id)
    question = "已知 A 是二阶单位矩阵，求 A 的秩。"
    client = model([{"content": question, "finish_reason": "stop"}])
    clock.advance(minutes=3)
    assert scheduler.agreements.fire_due() == 1
    assert scheduler.agreements.fire_due() == 0
    [event] = scheduler.queue.list_for_user(owner.id)
    assert event["trigger_type"] == "agreement_due" and event["prompt"] == task
    assert event["status"] == "pending" and not client.calls and not delivery.calls
    await scheduler.tick()
    await scheduler.tick()
    [call] = client.calls
    prompt = str(call["messages"])
    assert task in prompt and "16:03" in prompt and "用两三句话提醒" not in prompt
    assert [m["content"] for m in delivery.delivered.values()] == [question]


@pytest.mark.asyncio
async def test_scheduled_request_can_delegate_an_open_ended_task(owner, model):
    task = "帮我检查今天的复习计划，再给两条建议"
    client = model(
        [{"content": "我现在就检查。", "finish_reason": "stop"}],
        tool_round("companion_agreement", json.dumps({**DAILY, "content": task})),
    )
    context = UnifiedContext(
        user_message=f"北京时间每天晚上八点{task}。",
        session_id="linear",
        active_capability="chat",
        language="zh",
    )
    events = [e async for e in TurnEngine().execute(context)]
    visible = "".join(e.content for e in events if e.type == StreamEventType.CONTENT)
    assert "我现在就检查" not in visible and task in visible and "20:00" in visible
    assert client.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language", "text"),
    [
        ("zh", "2099年12月12日芝加哥时间 22:59，请直接给我出一道矩阵求秩题，只出一次。"),
        ("zh", "请在2099年12月12日芝加哥时间22：59给我出道矩阵求秩题。"),
        ("en", "Send me a matrix rank problem at 22:59 Chicago time on December 12, 2099."),
    ],
)
async def test_scheduled_chat_recovers_from_an_immediate_question_before_publishing(
    owner, model, language, text
):
    once = {**DAILY, "frequency": "once", "timezone": "America/Chicago", "at": "2099-12-12T22:59"}
    model(
        [{"content": "请计算矩阵 A 的秩。", "finish_reason": "stop"}],
        tool_round("companion_agreement", json.dumps(once)),
        [{"content": "已约好。下面是题目，请计算矩阵 B 的秩。", "finish_reason": "stop"}],
    )
    context = UnifiedContext(
        user_message=text, session_id="linear", active_capability="chat", language=language
    )
    events = [event async for event in TurnEngine().execute(context)]
    visible = "".join(e.content for e in events if e.type == StreamEventType.CONTENT)
    assert "22:59" in visible and "America/Chicago" in visible
    assert "矩阵 A" not in visible and "矩阵 B" not in visible
    [result] = [e for e in events if e.type == StreamEventType.RESULT]
    assert result.metadata["response"] == visible
    [item] = get_scheduler().agreements.list_for_user(owner.id)
    assert item.source == "chat" and item.spec.schedule.kind == "once"
    assert item.spec.schedule.tz == "America/Chicago"


@pytest.mark.asyncio
async def test_scheduled_chat_keeps_drafts_private_while_loading_tools(owner, model):
    client = model(
        tool_round("load_tools", '{"names":["companion_agreement"]}', content="先求矩阵 A 的秩。"),
        tool_round("companion_agreement", json.dumps(DAILY)),
    )
    context = UnifiedContext(
        user_message=REQUEST, session_id="linear", active_capability="chat", language="zh"
    )
    events = [event async for event in TurnEngine().execute(context)]
    visible = "".join(e.content for e in events if e.type == StreamEventType.CONTENT)
    assert "20:00" in visible and "矩阵 A" not in visible
    assert client.call_count == 2


@pytest.mark.asyncio
async def test_scheduled_chat_only_publishes_confirmation_when_tool_round_also_has_a_question(
    owner, model
):
    model(
        tool_round("companion_agreement", json.dumps(DAILY), content="先求矩阵 A 的秩。"),
        [{"content": "已约好，每晚北京时间 20:00 发题。", "finish_reason": "stop"}],
    )
    context = UnifiedContext(
        user_message=REQUEST, session_id="linear", active_capability="chat", language="zh"
    )
    events = [event async for event in TurnEngine().execute(context)]
    visible = "".join(e.content for e in events if e.type == StreamEventType.CONTENT)
    assert "20:00" in visible and "每天" in visible and "矩阵 A" not in visible
    [item] = get_scheduler().agreements.list_for_user(owner.id)
    assert item.spec.schedule.kind == "daily"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "请直接给我出一道矩阵求秩题，只出一次。",
        "我今晚八点考试，现在给我出一道题。",
        "现在是芝加哥时间 22:59，请给我出一道练习题。",
        "如果我说今晚八点给我出一道题，你会怎么做？",
        "今天 22:59 出现问题，怎么排查？",
        "把「明天八点给我出一道题」翻译成英文。",
    ],
)
async def test_chat_keeps_ordinary_replies_when_time_is_not_a_delivery_request(owner, model, text):
    model([{"content": "普通"}, {"content": "回答", "finish_reason": "stop"}])
    context = UnifiedContext(
        user_message=text, session_id="linear", active_capability="chat", language="zh"
    )
    events = [event async for event in TurnEngine().execute(context)]
    assert [e.content for e in events if e.type == StreamEventType.CONTENT] == ["普通", "回答"]
    assert not get_scheduler().agreements.list_for_user(owner.id)


@pytest.mark.asyncio
@pytest.mark.parametrize("attempt", [False, True])
async def test_scheduled_chat_can_clarify_timezone_without_reporting_success(owner, model, attempt):
    question = "你说的晚上八点是哪个时区？"
    rounds = []
    if attempt:
        rounds.append(tool_round("companion_agreement", json.dumps({**DAILY, "timezone": None})))
    model(*rounds, [{"content": question, "finish_reason": "stop"}])
    context = UnifiedContext(
        user_message="每天晚上八点给我出一道矩阵题。",
        session_id="linear",
        active_capability="chat",
        language="zh",
    )
    events = [event async for event in TurnEngine().execute(context)]
    assert "".join(e.content for e in events if e.type == StreamEventType.CONTENT) == question
    assert not get_scheduler().agreements.list_for_user(owner.id)

    reply = "Asia/Shanghai" if attempt else "北京时间"
    event = await chat(
        model,
        reply,
        history=[
            {"role": "user", "content": context.user_message},
            {"role": "assistant", "content": question},
        ],
    )
    assert "Asia/Shanghai" in event.content
    [item] = get_scheduler().agreements.list_for_user(owner.id)
    assert item.spec.schedule.tz == "Asia/Shanghai"
    assert item.spec.schedule.local_time == "20:00"


@pytest.mark.asyncio
async def test_companion_accepts_timezone_for_the_previous_request(owner, runner, model):
    question = "请问按哪个时区安排？"
    model(
        [{"content": question, "finish_reason": "stop"}],
        tool_round("companion_agreement", json.dumps(DAILY)),
    )
    first = web_message(owner)
    first.content = "每天晚上八点给我出一道矩阵求秩题。"
    assert await runner.process_message(first) == question
    second = web_message(owner)
    second.content = "北京时间"
    assert "Asia/Shanghai" in await runner.process_message(second)
    [item] = get_scheduler().agreements.list_for_user(owner.id)
    assert item.spec.content == DAILY["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prior", "question", "reply"),
    [
        ("", "", "北京时间"),
        ("现在几点？", "按哪个时区？", "Asia/Shanghai"),
        ("把「明天八点给我出一道题」翻译成英文。", "按哪个时区？", "北京时间"),
        ("我每天晚上八点看书。", "按哪个时区？", "北京时间"),
        (REQUEST, "你想复习哪个章节？", "北京时间"),
        (REQUEST, "按哪个时区？", "算了"),
        (REQUEST, "按哪个时区？", "America/Chicago"),
    ],
)
async def test_timezone_alone_cannot_authorize_a_different_request(
    owner, model, prior, question, reply
):
    history = [{"role": "user", "content": prior}, {"role": "assistant", "content": question}]
    result = await chat(model, reply, history=history if prior else [])
    assert "needs_confirmation" in result.content
    assert not get_scheduler().agreements.list_for_user(owner.id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "text"),
    [
        ("list", "列出我的约定"),
        ("update", "把这个约定改到晚上九点"),
        ("pause", "暂停这个约定"),
        ("resume", "恢复这个约定"),
        ("cancel", "取消这个约定"),
        ("create", REQUEST),
    ],
)
async def test_management_and_paused_duplicate_return_to_the_conversation(
    owner, model, action, text
):
    from deeptutor.services.companion.management import AgreementRequest, manage_agreement

    item = manage_agreement(AgreementRequest(**DAILY))
    aid = item["agreement_id"]
    if action in {"resume", "create"}:
        manage_agreement(AgreementRequest(action="pause", agreement_id=aid))
    args = {"action": action, "agreement_id": aid}
    if action == "update":
        args["at"] = "21:00"
    if action == "create":
        args = DAILY
    model(
        tool_round("companion_agreement", json.dumps(args)),
        [{"content": "这是当前的约定状态。", "finish_reason": "stop"}],
    )
    context = UnifiedContext(
        user_message=text, session_id="linear", active_capability="chat", language="zh"
    )
    events = [e async for e in TurnEngine().execute(context)]
    assert (
        "".join(e.content for e in events if e.type == StreamEventType.CONTENT)
        == "这是当前的约定状态。"
    )
    if action == "create":
        assert get_scheduler().agreements.get(owner.id, aid).status == "paused"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "text", "expected"),
    [
        ("cancel", "取消每天晚上8点的提醒，不要再发了", "deleted"),
        ("cancel", "我不想每天8点做题了，帮我取消", "deleted"),
        ("cancel", "Don't remind me every evening at 8 anymore, cancel it", "deleted"),
        ("pause", "以后不用每天8点提醒了，暂停吧", "paused"),
        ("pause", "Pause the reminder, don't send it tomorrow", "paused"),
        ("update", "把时间改到九点，题目不要太难", "active"),
        ("cancel", "别取消今晚的提醒", None),
        ("cancel", "我不想再取消这个约定", None),
        ("cancel", "Don't cancel my reminder", None),
        ("pause", "不要帮我暂停每天的提醒", None),
        ("pause", "Please do not pause it", None),
        ("update", "别把约定改到九点", None),
        ("resume", "不用恢复了", None),
    ],
)
async def test_negation_applies_to_the_requested_action(owner, model, action, text, expected):
    from deeptutor.services.companion.management import AgreementRequest, manage_agreement

    original = manage_agreement(AgreementRequest(**DAILY))
    aid = original["agreement_id"]
    result = await chat(model, text, action=action, agreement_id=aid, at="21:00")
    if expected is None:
        assert "needs_confirmation" in result.content
        assert get_scheduler().agreements.get(owner.id, aid).status == "active"
        assert get_scheduler().agreements.get(owner.id, aid).spec.schedule.local_time == "20:00"
    else:
        receipt = result.metadata["tool_metadata"]["agreement"]
        assert receipt["agreement_id"] == aid and receipt["status"] == expected
        if action == "update":
            assert receipt["at"] == "21:00"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "allowed"),
    [
        ("每天晚上8点给我出一道线代题，不要太难", True),
        ("Send me a question every day at 20:00, don't make it too hard", True),
        ("每天晚上8点不要提醒我做题", False),
        ("每天晚上八点不要出一道题了", False),
        ("每天八点不再提醒我", False),
        ("不要每天晚上8点给我出题", False),
        ("每天八点别再发题了", False),
        ("Don't remind me every day at 8", False),
        ("Do not schedule a daily quiz", False),
    ],
)
async def test_negated_task_detail_does_not_negate_scheduling(owner, model, text, allowed):
    task = "给我出一道线代题，不要太难"
    result = await chat(model, text, content=task)
    items = get_scheduler().agreements.list_for_user(owner.id)
    if allowed:
        assert [item.spec.content for item in items] == [task]
    else:
        assert "needs_confirmation" in result.content
        assert not items


@pytest.mark.asyncio
async def test_companion_once(owner, runner, model):
    payload = {**DAILY, "frequency": "once", "at": "2099-12-08T20:00"}
    client = model(
        tool_round("companion_agreement", json.dumps(payload)),
        [{"content": "收到", "finish_reason": "stop"}],
    )
    msg = web_message(owner)
    msg.content = "2099年12月8日北京时间晚上八点给我出一道矩阵求秩题"
    answer = await runner.process_message(msg)
    [item] = get_scheduler().agreements.list_for_user(owner.id)
    assert item.source == "companion" and item.spec.schedule.kind == "once"
    assert "2099-12-08 20:00" in answer and "Asia/Shanghai" in answer
    assert client.call_count == 1


@pytest.mark.asyncio
async def test_no_write_from_hypothetical_or_forged_identity(owner, model):
    result = await chat(model, "举个例子，假如我说每天出一道题，你会怎么做？")
    assert "needs_confirmation" in result.content
    assert not get_scheduler().agreements.list_for_user(owner.id)


@pytest.fixture
def api():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers.partners import router

    app = FastAPI()
    app.include_router(router, prefix="/partners")
    with TestClient(app) as client:
        yield client


def test_web_lifecycle_and_cross_account_access(owner, api):
    from deeptutor.multi_user import identity, paths
    from deeptutor.services.partners.interaction import actor_for_account

    assert api.get("/partners/companion/state").json()["companion_id"] is None
    first = api.post("/partners/companion/open", json={"timezone": "Asia/Shanghai"}).json()
    pid = first["companion_id"]
    assert api.get(f"/partners/{pid}").json()["is_companion"] is True
    assert any(row.get("is_companion") for row in api.get("/partners").json())
    assert first["settings"]["timezone"] == "Asia/Shanghai"
    assert (
        api.post("/partners/companion/open", json={"timezone": "UTC"}).json()["companion_id"] == pid
    )
    endpoint = "/partners/companion/agreements"
    created = api.post(endpoint, json=DAILY).json()
    aid = created["agreement_id"]
    assert api.post(endpoint, json=DAILY).json()["outcome"] == "exists"

    def change(action, **args):
        return api.post(endpoint, json=dict(action=action, agreement_id=aid, **args))

    assert change("pause").json()["next_run"] is None
    assert change("update", at="19:30").json()["status"] == "paused"
    assert "19:30" in change("resume").json()["next_run"]
    state = api.get("/partners/companion/state").json()
    assert len(state["agreements"]) == 1
    assert state["main_session_key"] == "companion:main"
    assert (
        api.patch(
            "/partners/companion/settings", json={"delivery_key": "forged-link", "paused": True}
        ).status_code
        == 422
    )
    assert not api.get("/partners/companion/state").json()["settings"]["paused"]
    assert (
        api.patch(
            "/partners/companion/settings",
            json={"quiet_start": "18:30", "paused": True, "daily_cap": 2},
        ).json()["settings"]["daily_cap"]
        == 2
    )
    assert api.get("/partners/companion/state").json()["settings"]["paused"]
    other = actor_for_account(identity.save_user("bob", "dummy", "admin")["id"])
    with paths.user_context(other):
        assert change("cancel").status_code == 404
        assert api.get("/partners/companion/state").json()["agreements"] == []
        assert api.get(f"/partners/{pid}/history").status_code == 404
    assert change("cancel").json()["status"] == "deleted"
    assert api.get("/partners/companion/state").json()["agreements"] == []


@pytest.mark.parametrize(
    ("expr", "plan"),
    [
        ("0 20 * * *", DAILY),
        ("00 20 * * mon-fri", {**DAILY, "frequency": "weekly", "weekdays": [0, 1, 2, 3, 4]}),
    ],
)
def test_legacy_schedule_requires_verified_switch_and_keeps_owner(
    owner, api, monkeypatch, tmp_path, expr, plan
):
    from deeptutor.services.cron import service
    from deeptutor.services.cron.service import CronOwner, CronSchedule, CronService

    cron = CronService(tmp_path / "cron.sqlite")
    monkeypatch.setattr(service, "get_cron_service", lambda: cron)
    job = cron.add_job(
        name="旧题目",
        message=DAILY["content"],
        owner=CronOwner(kind="chat", user_id=owner.id, session_id="linear"),
        schedule=CronSchedule("cron", expr=expr, tz=DAILY["timezone"]),
    )
    endpoint = "/partners/companion/agreements"
    with monkeypatch.context() as missing:
        missing.setitem(sys.modules, "croniter", None)
        response = api.post(endpoint, json=plan)
        assert response.status_code == 422
        assert "croniter" in response.json()["detail"]
        assert not get_scheduler().agreements.list_for_user(owner.id)
    assert api.post(endpoint, json=plan).status_code == 409
    assert not get_scheduler().agreements.list_for_user(owner.id)
    assert cron.get_job(job.id).enabled
    assert cron.cancel_job(job.id, owner_key=job.owner.key)
    assert api.post(endpoint, json=plan).json()["outcome"] == "created"


@pytest.mark.asyncio
async def test_web_default_is_proactive_main(owner, runner, model):
    from deeptutor.api.routers.partners import ChatMessageRequest, partner_chat_http
    from deeptutor.services.partners import get_partner_manager
    from deeptutor.services.partners.web_continuity import set_web_continuity

    set_web_continuity(runner.partner_id, owner.id, enabled=True, session_key="web-old")
    model([{"content": "一起解题。", "finish_reason": "stop"}])
    manager = get_partner_manager()
    try:
        await partner_chat_http(runner.partner_id, ChatMessageRequest(content="来做题"))
        assert [
            m["content"]
            for m in manager.get_history(runner.partner_id, session_key="companion:main")
        ] == ["来做题", "一起解题。"]
    finally:
        await manager.stop_partner(runner.partner_id)


@pytest.mark.asyncio
async def test_daily_question_starts_from_current_evidence_without_carrying_over_yesterdays_hint(
    owner, runner, daily, model
):
    from deeptutor.services.companion.contracts import LearningSnapshot
    from deeptutor.services.partners.interaction import session_store_for

    store = session_store_for(runner.partner_id, owner)
    yesterday = "昨天的练习是特征值题，先看行和。"
    published = int(daily.fired_at.timestamp() * 1000) - 86_400_000
    store.project_turn(
        "companion:main",
        "yesterdays-test",
        [
            {
                "role": "assistant",
                "content": yesterday,
                "metadata": {"proactive": True, "web_at_ms": published},
            }
        ],
    )
    client = model([{"content": "矩阵 A 只有一个元素 1，秩是多少？", "finish_reason": "stop"}])
    await runner.run_proactive(
        daily, is_current=lambda: True, snapshot=LearningSnapshot(owner.id, daily.fired_at)
    )
    assert yesterday not in str(client.calls[0]["messages"])
    assert store.messages("companion:main")[0]["content"] == yesterday


@pytest.mark.asyncio
async def test_model_cannot_select_another_owner_or_create_from_a_scheduled_run(owner, model):
    result = await chat(model, user_id="someone-else")
    assert "needs_confirmation" in result.content
    assert not get_scheduler().agreements.list_for_user(owner.id)
    from deeptutor.capabilities.partner.agreements import AgreementTool

    context = UnifiedContext(
        user_message=REQUEST,
        session_id="linear",
        active_capability="chat",
        metadata={"source": "cron"},
    )
    denied = await AgreementTool().execute(_agreement_context=context, **DAILY)
    assert not denied.success
    assert not get_scheduler().agreements.list_for_user(owner.id)


def test_missing_time_and_nonexistent_local_time_are_not_created(owner, api):
    for fields in [
        {"at": None},
        {"timezone": "America/Chicago", "frequency": "once", "at": "2030-03-10T02:30"},
    ]:
        assert (
            api.post("/partners/companion/agreements", json={**DAILY, **fields}).status_code == 422
        )
    assert api.get("/partners/companion/state").json()["agreements"] == []
