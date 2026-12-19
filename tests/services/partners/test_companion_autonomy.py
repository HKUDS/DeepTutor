"""自主陪伴走真实的约定、频道、执行和投递路径，时钟与模型可控。"""

import pytest

from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY
from deeptutor.services.companion.management import AgreementRequest, manage_agreement
from deeptutor.services.partners.interaction import session_store_for

from .test_companion_agreements import api as api
from .test_companion_agreements import chat
from .test_companion_follow_ups import answer, tools
from .test_companion_follow_ups import scenario as scenario
from .test_companion_runtime import timed as timed
from .test_companion_turns import model as model
from .test_companion_turns import owner as owner
from .test_companion_turns import runner as runner
from .test_companion_turns import tool_round

pytestmark = pytest.mark.asyncio


async def test_conditional_delivery_survives_edit_restart_and_silence(
    scenario, owner, runner, model
):
    clock, runtime, original, restart = scenario
    request = await chat(
        model,
        "每天八点检查一下，有需要再提醒我。",
        content=original.spec.content,
        timezone="UTC",
        delivery="conditional",
    )
    saved = request.metadata["tool_metadata"]["agreement"]
    assert saved["delivery"] == "conditional" and "按需" in request.content
    assert saved["agreement_id"] != original.agreement_id
    assert (
        manage_agreement(
            AgreementRequest(action="update", agreement_id=saved["agreement_id"], at="20:01")
        )["delivery"]
        == "conditional"
    )
    runtime = restart()
    client = model(answer("按时交付"), tool_round("stay_quiet"), answer("结束"))
    clock.advance(minutes=1)
    assert (await runtime.tick())[0].status == "delivered"
    assert "stay_quiet" not in tools(client.calls[0])
    clock.advance(minutes=1)
    assert (await runtime.tick())[0].detail == "silent"
    assert "stay_quiet" in tools(client.calls[1])
    assert (
        runtime.agreements.get(owner.id, saved["agreement_id"]).next_run_at_ms == clock() + 86400000
    )
    assert [
        m["content"]
        for m in session_store_for(runner.partner_id, owner).messages(COMPANION_SESSION_KEY)
    ] == ["按时交付"]


BASE = "/partners/companion"


async def test_explicit_permission_for_only_the_confirmed_occurrence(
    scenario, owner, runner, api, model
):
    clock, runtime, original, restart = scenario
    state = api.get(BASE + "/state").json()
    [a] = state["agreements"]
    assert a["can_authorize_once"]
    payload = dict(
        topic=a["topic"],
        agreement_id=a["agreement_id"],
        next_run=a["next_run"],
        revision=a["revision"],
    )
    for wrong in (
        {"topic": "companion:other"},
        {"revision": 99},
        {"next_run": "2026-12-13T20:00:00+00:00"},
    ):
        assert api.post(BASE + "/follow-ups", json={**payload, **wrong}).status_code == 409
    res = api.post(BASE + "/follow-ups", json=payload)
    assert res.is_success, res.text
    assert api.get(BASE + "/state").json()["follow_ups"] == [res.json()]
    assert not api.get(BASE + "/state").json()["agreements"][0]["can_authorize_once"]
    from .test_companion_follow_ups import propose

    model(propose(), answer("题目"))
    clock.advance(minutes=1)
    assert (await runtime.tick())[0].status == "delivered"
    [pending] = api.get(BASE + "/state").json()["follow_ups"]
    assert pending["source"] == res.json()["source"] and pending["check_at_ms"] == clock() + 1800000
    assert api.post(
        BASE + "/follow-ups/revoke", json=dict(topic=a["topic"], source=pending["source"])
    ).is_success
    assert api.get(BASE + "/state").json()["follow_ups"] == []
    clock.advance(minutes=30)
    assert await restart().tick() == []


INTEREST = dict(
    topic=COMPANION_SESSION_KEY,
    content="这周留意开题进度，有需要时可以主动找我",
    at="20:05",
    timezone="UTC",
    until="2026-12-16T20:00",
)


def authorize(api, **values):
    response = api.post(BASE + "/attention", json={**INTEREST, **values})
    assert response.is_success, response.text
    return response.json()


def change(api, item, action, **values):
    return api.patch(
        BASE + "/attention",
        json=dict({k: item[k] for k in ("topic", "id", "revision")}, action=action, **values),
    )


async def test_attention_lifecycle_is_scoped_explicit_and_versioned(
    scenario, api, owner, runner, model
):
    from .test_companion_follow_ups import main_reply

    model(answer("祝你顺利"))
    await runner.process_message(main_reply(owner, "最近要准备开题"))
    assert api.get(BASE + "/state").json()["attention"] == []
    topic, other = [
        api.post(BASE + "/channels", json={"name": "毕设"}).json()["topic"] for _ in range(2)
    ]
    first = authorize(api, topic=topic)
    assert authorize(api, topic=topic) == first
    assert change(api, first, "pause", topic=other).status_code == 409
    paused = change(api, first, "pause").json()
    assert paused["status"] == "paused" and paused["next_run_at_ms"] is None
    assert change(api, first, "resume").status_code == 409
    resumed = change(api, paused, "resume").json()
    assert resumed["status"] == "active" and resumed["revision"] > paused["revision"]
    assert api.get(BASE + "/state").json()["attention"] == [resumed]
    assert change(api, resumed, "revoke").is_success
    assert api.get(BASE + "/state").json()["attention"] == []
    assert (
        api.post(BASE + "/attention", json={**INTEREST, "until": "2026-12-12T20:04"}).status_code
        == 422
    )


async def test_heartbeat_uses_original_channel_and_only_read_tools(
    scenario, api, owner, runner, model
):
    clock, runtime, original, restart = scenario
    runtime.agreements.delete(owner.id, original.agreement_id)
    topic = api.post(BASE + "/channels", json={"name": "毕设"}).json()["topic"]
    api.patch(BASE + "/channels/" + topic, json={"notes": "进度依据是最新讲稿"})
    item = authorize(api, topic=topic)
    now = clock()
    runtime = restart()
    clock.advance(minutes=6)
    client = model(answer("要一起看看讲稿吗？"))
    [outcome] = await runtime.tick()
    assert outcome.status == "delivered"
    assert tools(client.calls[0]) == {"partner_read", "partner_search", "stay_quiet", "check_later"}
    context = str(client.calls[0]["messages"])
    assert item["content"] in context and "最新讲稿" in context
    state = api.get(BASE + "/state").json()
    assert state["unread_count"] == 1 and state["attention"][0]["next_run_at_ms"] == now + 86760000
    store = session_store_for(runner.partner_id, owner)
    assert store.messages(topic)[0]["content"] == "要一起看看讲稿吗？"
    assert not store.messages(COMPANION_SESSION_KEY)
    assert not await restart().tick()


async def test_budget_shared_across_channels_silence_and_restart_preserves_promises(
    scenario, api, owner, runner, model
):
    clock, runtime, original, restart = scenario
    for name in ("one", "two"):
        topic = api.post(BASE + "/channels", json={"name": name}).json()["topic"]
        authorize(api, topic=topic)
    runtime.attention.daily_limit = 1
    client = model(answer("约定内容"), tool_round("stay_quiet"), answer("意外的联系"))
    clock.advance(minutes=1)
    assert (await runtime.tick())[0].status == "delivered"
    clock.advance(minutes=5)
    outcomes = await runtime.tick()
    assert sorted(o.detail for o in outcomes) == ["silent", "skip_budget"]
    assert client.call_count == 2
    assert api.get(BASE + "/state").json()["unread_count"] == 1
    runtime = restart()
    runtime.attention.daily_limit = 1
    authorize(api, at="20:06")
    clock.advance(minutes=1)
    assert (await runtime.tick())[0].detail == "skip_budget"
    assert client.call_count == 2
    assert runtime.attention.usage(owner.id, runner.partner_id)["calls"] == 1
    runtime.agreements.create(
        owner.id,
        AgreementRequest(action="create", content="照常交付", frequency="once", at="+1m").spec(
            "UTC", now_ms=clock()
        ),
        companion_id=runner.partner_id,
    )
    clock.advance(minutes=1)
    assert (await runtime.tick())[0].status == "delivered"
    assert client.call_count == 3


def later(minutes=30):
    import json

    return tool_round(
        "check_later", json.dumps(dict(after=minutes, reason="等会议结束后看看最新消息"))
    )


@pytest.mark.parametrize("end", ["done", "help", "revoke"])
async def test_silent_revisit_reads_new_input_once_and_has_no_publication_dependency(
    scenario, api, owner, runner, model, end
):
    from .test_companion_follow_ups import main_reply

    clock, runtime, original, restart = scenario
    runtime.agreements.delete(owner.id, original.agreement_id)
    item = authorize(api)
    clock.advance(minutes=6)
    client = model(
        later(),
        answer("知道了"),
        tool_round("stay_quiet") if end == "done" else answer("一起看看？"),
    )
    [out] = await runtime.tick()
    assert out.detail == "revisit"
    assert api.get(BASE + "/state").json()["unread_count"] == 0
    history = session_store_for(runner.partner_id, owner)
    assert not history.messages(item["topic"])
    runtime = restart()
    [active] = api.get(BASE + "/state").json()["attention"]
    assert active["revisit_at_ms"] == clock() + 1800000
    if end == "revoke":
        assert change(api, item, "revoke").is_success
    else:
        progress = "已经提交" if end == "done" else "我还需要帮助"
        await runner.process_message(main_reply(owner, progress))
    clock.advance(minutes=30)
    outcomes = await restart().tick()
    if end == "revoke":
        assert not outcomes and client.call_count == 1
        return
    assert len(outcomes) == 1
    assert progress in str(client.calls[-1]["messages"])
    assert "等会议结束" in str(client.calls[-1]["messages"]) and item["content"] in str(
        client.calls[-1]["messages"]
    )
    assert "2026-12-12T19:59" in str(client.calls[0]["messages"])
    assert "2026-12-12T20:05" in str(client.calls[-1]["messages"])
    assert "check_later" not in tools(client.calls[-1])
    state = api.get(BASE + "/state").json()
    assert (
        not state["attention"][0]["revisit_at_ms"]
        and state["attention"][0]["next_run_at_ms"] > clock()
    )
    assert state["unread_count"] == int(end == "help")
    assert outcomes[0].status == ("delivered" if end == "help" else "skipped")
    assert not await restart().tick()


async def test_quiet_window_merges_revisit_with_next_period(scenario, api, owner, runner, model):
    clock, runtime, original, restart = scenario
    runtime.agreements.delete(owner.id, original.agreement_id)
    authorize(api)
    client = model(later(23 * 60), tool_round("stay_quiet"), answer("多余的消息"))
    clock.advance(minutes=6)
    assert (await runtime.tick())[0].detail == "revisit"
    runtime.queue.patch_settings(
        runner.partner_id, timezone="UTC", quiet_start="19:00", quiet_end="20:05"
    )
    clock.advance(hours=23)
    assert (await runtime.tick())[0].detail == "skip_quiet"
    assert client.call_count == 1
    clock.advance(hours=1)
    outcomes = await restart().tick()
    assert sorted(o.detail for o in outcomes) == ["merged", "silent"]
    assert client.call_count == 2
    assert api.get(BASE + "/state").json()["unread_count"] == 0


async def test_only_a_linked_delivery_suppresses_a_check(scenario, api, owner, runner, model):
    clock, runtime, original, _ = scenario
    runtime.agreements.delete(owner.id, original.agreement_id)
    grant = authorize(api)
    spec = AgreementRequest(
        action="create", content="约好今天按时发送", frequency="daily", timezone="UTC", at="20:05"
    ).spec("UTC", now_ms=clock())
    runtime.agreements.create(
        owner.id, spec, companion_id=runner.partner_id, origin_ref=grant["id"]
    )
    client = model(answer("已按约定交付"), answer("重复"))
    clock.advance(minutes=6)
    assert sorted(out.status for out in await runtime.tick()) == ["delivered", "skipped"]
    assert client.call_count == 1 and "stay_quiet" not in tools(client.calls[0])
    assert api.get(BASE + "/state").json()["unread_count"] == 1


async def test_partner_sees_authorized_scope_and_current_arrangements(scenario, api, model):
    clock, runtime, original, _ = scenario
    authorize(api, content="如果已经有安排就不用联系")
    client = model(answer("原定内容"), tool_round("stay_quiet"))
    clock.advance(minutes=1)
    await runtime.tick()
    clock.advance(minutes=5)
    assert (await runtime.tick())[0].detail == "silent"
    visible = str(client.calls[1]["messages"])
    assert original.spec.content in visible and "原定内容" in visible and "2026-12-13" in visible


@pytest.mark.parametrize("change_during", ["revoke", "pause", "message", "expire"])
async def test_recheck_authority_and_input_before_commit(
    scenario, api, owner, runner, model, change_during
):
    import asyncio

    from .test_companion_runtime import pause_first_request

    clock, runtime, original, restart = scenario
    runtime.agreements.delete(owner.id, original.agreement_id)
    item = authorize(api, until="2026-12-12T20:06")
    clock.advance(minutes=6)
    client = model(answer("过时的消息"), answer("收到"), tool_round("stay_quiet"))
    entered, resume = pause_first_request(client)
    tasks = [asyncio.create_task(runtime.tick())]
    try:
        await asyncio.wait_for(entered.wait(), 5)
        if change_during in {"revoke", "pause"}:
            assert change(api, item, change_during).is_success
        elif change_during == "message":
            from .test_companion_follow_ups import main_reply
            from .test_companion_runtime import wait_for_inputs

            tasks.append(asyncio.create_task(runner.process_message(main_reply(owner, "已经完成"))))
            await wait_for_inputs(owner, 1)
        else:
            clock.advance(minutes=1)
    finally:
        resume.set()
        await asyncio.wait_for(asyncio.gather(*tasks), 8)
    runtime = restart()
    await runtime.tick()
    state = api.get(BASE + "/state").json()
    assert not state["last_delivery"] and state["unread_count"] == 0
    assert not any(
        "过时" in m["content"]
        for m in session_store_for(runner.partner_id, owner).messages(item["topic"])
    )
    if change_during == "message":
        assert "已经完成" in str(client.calls[-1]["messages"])
    if change_during in {"expire", "revoke"}:
        assert not state["attention"]


async def test_nested_read_stops_at_budget_instead_of_sending_fallback(
    scenario, api, owner, runner, model
):
    clock, runtime, original, _ = scenario
    runtime.agreements.delete(owner.id, original.agreement_id)
    runtime.attention.daily_limit = 1
    authorize(api)
    client = model(tool_round("partner_read"), answer("超出预算"))
    clock.advance(minutes=6)
    [out] = await runtime.tick()
    assert out.detail == "skip_budget" and client.call_count == 1
    assert not api.get(BASE + "/state").json()["last_delivery"]


@pytest.mark.parametrize("unknown", [False, True])
@pytest.mark.parametrize("change_before_retry", ["revoke", "expire", "keep"])
async def test_im_retry_keeps_one_web_message_and_rechecks_permission(
    scenario, api, owner, runner, model, monkeypatch, change_before_retry, unknown
):
    from types import SimpleNamespace

    from deeptutor.services.partners.manager import get_partner_manager
    from tests.services.companion.test_with_module_c import bind_feishu

    clock, runtime, original, restart = scenario
    runtime.agreements.delete(owner.id, original.agreement_id)
    item = (
        authorize(api, until="2026-12-12T20:07")
        if change_before_retry == "expire"
        else authorize(api)
    )
    attempts = bind_feishu(
        SimpleNamespace(manager=get_partner_manager(), pid=runner.partner_id, owner=owner),
        monkeypatch,
        [TimeoutError() if unknown else None, "om_answer"],
    )
    client = model(answer("试试这个思路"))
    clock.advance(minutes=6)
    assert (await runtime.tick())[0].status == "delivered"
    assert api.get(BASE + "/state").json()["last_delivery"]["im_status"] == (
        "unknown" if unknown else "retry"
    )
    if change_before_retry == "revoke":
        assert change(api, item, "revoke").is_success
    clock.advance(minutes=5)
    assert await restart().tick() == []
    state = api.get(BASE + "/state").json()
    withdraw = change_before_retry != "keep"
    assert state["last_delivery"]["im_status"] == ("cancelled" if withdraw else "delivered")
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    [record] = get_companion_delivery_service().get_delivery_logs(runner.partner_id)
    assert record["status"] == state["last_delivery"]["im_status"]
    assert len(attempts) == (1 if withdraw else 2) and client.call_count == 1
    assert state["unread_count"] == 1


async def test_revisit_and_receipt_roll_back_together_on_storage_failure(
    scenario, api, owner, model
):
    import sqlite3

    clock, runtime, original, restart = scenario
    runtime.agreements.delete(owner.id, original.agreement_id)
    authorize(api)
    clock.advance(minutes=6)
    client = model(later(), later(), tool_round("stay_quiet"))
    # 模拟定时器插入后，事件确认写盘失败。通过页面和重启后的下一次唤醒验证。
    with runtime.store.tx() as conn:
        conn.execute("""CREATE TRIGGER interrupted BEFORE UPDATE OF status ON events
              WHEN NEW.detail='revisit' BEGIN SELECT RAISE(ABORT,'storage offline'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="storage offline"):
        await runtime.tick()
    assert not api.get(BASE + "/state").json()["attention"][0]["revisit_at_ms"]
    with runtime.store.tx() as conn:
        conn.execute("DROP TRIGGER interrupted")
    clock.advance(minutes=2)
    [out] = await restart().tick()
    assert out.detail == "revisit"
    clock.advance(minutes=30)
    [out] = await restart().tick()
    assert out.detail == "silent" and client.call_count == 3
    assert not await restart().tick()
    assert not api.get(BASE + "/state").json()["last_delivery"]


async def test_missing_and_expired_permissions_are_skipped_before_model(
    scenario, api, owner, runner, model
):
    from deeptutor.services.companion.events import Event, Target

    clock, runtime, original, restart = scenario
    runtime.agreements.delete(owner.id, original.agreement_id)
    client = model(answer("没有授权"))
    item = authorize(api, until="2026-12-12T20:10")
    runtime.submit(
        Target(owner.id, runner.partner_id, item["topic"]),
        Event("heartbeat_due", {"content": item["content"]}),
        submission_id="forged",
    )
    assert (await runtime.tick())[0].detail == "skip_inactive"
    clock.advance(minutes=6)
    assert runtime.timers.fire_due() == 1
    clock.advance(minutes=5)
    assert (await restart().tick())[0].detail == "skip_inactive"
    assert not api.get(BASE + "/state").json()["attention"]
    clock.advance(hours=24)
    assert await restart().tick() == [] and client.call_count == 0


async def test_other_account_cannot_read_or_revoke_permissions(scenario, api, owner, runner):
    from deeptutor.multi_user import identity, paths
    from deeptutor.services.partners.interaction import actor_for_account

    item = authorize(api)
    [a] = api.get(BASE + "/state").json()["agreements"]
    once = api.post(
        BASE + "/follow-ups",
        json={k: a[k] for k in ("topic", "agreement_id", "next_run", "revision")},
    ).json()
    other = actor_for_account(identity.save_user("second", "dummy", "user")["id"])
    with paths.user_context(other):
        data = api.post(BASE + "/open", json={"timezone": "UTC"}).json()
        assert (
            data["companion_id"] != runner.partner_id
            and data["attention"] == data["follow_ups"] == []
        )
        assert change(api, item, "revoke").status_code == 409
        assert (
            api.post(
                BASE + "/follow-ups/revoke", json={"topic": once["topic"], "source": once["source"]}
            ).status_code
            == 409
        )
    state = api.get(BASE + "/state").json()
    assert state["attention"] == [item] and state["follow_ups"] == [once]
