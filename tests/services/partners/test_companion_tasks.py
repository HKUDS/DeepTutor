"""私人频道委托。真实调度、工具与历史，模型端点由用例控制。"""

import asyncio
import json

import pytest

from deeptutor.partners.bus.events import InboundMessage
from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY as MAIN
from deeptutor.services.partners.interaction import session_store_for

from .conftest import tool_round
from .test_companion_follow_ups import answer, tools
from .test_companion_follow_ups import scenario as scenario
from .test_companion_runtime import timed as timed

pytestmark = pytest.mark.asyncio


def message(owner, text, key="start", topic=MAIN):
    return InboundMessage(
        "web",
        "web",
        "web",
        text,
        actor=owner,
        session_key_override=topic,
        metadata={"client_submission_id": key},
    )


def call(name, **kwargs):
    return tool_round(name, json.dumps(kwargs, ensure_ascii=False))


def receipt(client, at=-1):
    return json.loads(client.calls[at]["messages"][-1]["content"])


async def delegate(model, owner, runner, *, goal="合并清单", topic=MAIN, **kwargs):
    client = model(call("delegate_task", goal=goal, **kwargs), answer("已接下。"))
    msg = message(owner, "请在后台处理", topic=topic)
    assert await runner.process_message(msg) == "已接下。"
    assert "delegate_task" in tools(client.calls[0])
    return receipt(client)


async def test_user_can_delegate_and_look_up_after_restart(scenario, owner, runner, model):
    _, _, _, restart = scenario
    job = await delegate(model, owner, runner, context="只用 A 和 B")
    assert job["status"] == "queued"
    restart()
    client = model(call("list_tasks"), answer("合并清单在排队。"))
    assert await runner.process_message(message(owner, "进度怎么样", "query")) == "合并清单在排队。"
    assert receipt(client)["tasks"] == [job]


async def test_worker_executes_without_history_and_only_original_channel_delivers(
    scenario, owner, runner, model
):
    from deeptutor.services.companion.channels import Channels
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    _, runtime, _, restart = scenario
    topic = Channels(runtime.store, owner.id, runner.partner_id).create("项目")
    model(answer("好。"))
    await runner.process_message(message(owner, "无关历史 K98", "other", topic))
    job = await delegate(model, owner, runner, topic=topic, context="只用 A 和 B")
    runtime = restart()
    client = model(answer("中间产物 X34"), answer("合并结果 X34。"))
    first = runtime.queue.claim_next()
    assert first.trigger_type == "task_start"
    done = await runtime.execute(first)
    assert done.status == "completed", done
    assert "合并清单" in str(client.calls[0]["messages"])
    assert "只用 A 和 B" in str(client.calls[0]["messages"])
    assert "无关历史 K98" not in str(client.calls[0]["messages"])
    assert not (
        tools(client.calls[0])
        & {"delegate_task", "companion_agreement", "partner_search", "ask_user"}
    )
    service = get_companion_delivery_service()
    assert not service.unread_messages(runner.partner_id, actor=owner)
    assert not session_store_for(runner.partner_id, owner).messages(MAIN)
    runtime = restart()
    (out,) = await runtime.tick()
    assert out.status == "delivered", out
    assert client.call_count == 2
    assert "中间产物 X34" in str(client.calls[1]["messages"])
    assert not client.calls[1].get("tools")
    assert "outputs/" not in str(client.calls[1]["messages"])
    assert "workspace_list" not in str(client.calls[1]["messages"])
    history = session_store_for(runner.partner_id, owner).messages(topic)
    assert [m["content"] for m in history][-2:] == ["已接下。", "合并结果 X34。"]
    assert len(service.unread_messages(runner.partner_id, actor=owner)) == 1
    assert runtime._delivery().get_proactive_count_today(runner.partner_id, user_id=owner.id) == 0
    assert not await runtime.tick()
    client = model(call("list_tasks", task_id=job["task_id"]), answer("完成了。"))
    await runner.process_message(message(owner, "进度", "verify", topic))
    assert receipt(client)["tasks"][0]["status"] == "completed"


async def control(model, owner, runner, job, tool, key, **kwargs):
    client = model(call(tool, task_id=job["task_id"], **kwargs), answer("收到。"))
    assert await asyncio.wait_for(runner.process_message(message(owner, key, key)), 5) == "收到。"
    assert tool in tools(client.calls[0])
    return receipt(client)["tasks"] if tool == "list_tasks" else receipt(client)


@pytest.mark.parametrize("stop", [True, False])
async def test_chat_and_control_while_the_worker_is_busy(scenario, owner, runner, model, stop):
    from .test_companion_runtime import pause_first_request

    _, runtime, _, restart = scenario
    job = await delegate(model, owner, runner)
    client = model(answer("版本一的草稿"))
    entered, resume = pause_first_request(client)
    work = asyncio.create_task(runtime.execute(runtime.queue.claim_next()))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        model(answer("这句直接回答。"))
        assert (
            await asyncio.wait_for(runner.process_message(message(owner, "无关的问题", "side")), 5)
            == "这句直接回答。"
        )
        update = await control(
            model, owner, runner, job, "update_task", "补充", instruction="标明来源"
        )
        assert (update["revision"], update["applied_revision"]) == (2, 1)
        assert not runtime.queue.claim_next()
        if stop:
            cancel = await control(model, owner, runner, job, "cancel_task", "停止")
            assert cancel["status"] == "cancelling"
        assert not work.done()
    finally:
        resume.set()
        result = await asyncio.wait_for(work, 5)
    runtime = restart()
    if stop:
        assert result.detail == "cancelled"
        assert not await runtime.tick()
        state = await control(model, owner, runner, job, "list_tasks", "状态")
        assert state[0]["status"] == "cancelled"
    else:
        client = model(answer("成果和来源"), answer("这是带来源的版本。"))
        assert [x.status for x in await runtime.tick()] == ["completed", "delivered"]
        assert "标明来源" in str(client.calls[0]["messages"])
        assert "无关的问题" not in str(client.calls[0]["messages"])
        state = await control(model, owner, runner, job, "list_tasks", "状态")
        assert state[0]["applied_revision"] == 2
    assert "版本一的草稿" not in str(session_store_for(runner.partner_id, owner).messages(MAIN))
    assert not runtime.store.query("SELECT 1 FROM events WHERE status='input'")


async def test_update_after_result_supersedes_unpublished_reply(scenario, owner, runner, model):
    _, r, _, _ = scenario
    job = await delegate(model, owner, runner)
    model(answer("旧成果"))
    assert (await r.execute(r.queue.claim_next())).status == "completed"
    updated = await control(
        model, owner, runner, job, "update_task", "改动", instruction="只要两条"
    )
    assert updated["revision"] == 2
    client = model(answer("新成果"), answer("新版本已完成。"))
    outcomes = await r.tick()
    assert sum(o.status == "delivered" for o in outcomes) == 1
    assert client.call_count == 2
    assert "旧成果" in str(client.calls[0]["messages"])
    assert "只要两条" in str(client.calls[0]["messages"])
    history = session_store_for(runner.partner_id, owner).messages(MAIN)
    assert history[-1]["content"] == "新版本已完成。"
    assert "旧成果" not in str(history)


async def test_explicit_handoff_keeps_only_completed_work_and_current_inputs(
    scenario, owner, runner, model
):
    _, r, _, _ = scenario
    model(answer("早先的回复 Q73"))
    await runner.process_message(message(owner, "以前的消息", "old"))
    foreground = model(
        call("list_tasks"),
        call("delegate_task", goal="整理交接结果", include_progress=True),
        answer("已接下。"),
    )
    assert await runner.process_message(message(owner, "已有进度 Z62")) == "已接下。"
    assert receipt(foreground, 1) == {
        "tasks": [],
        "current_turn_progress": {"completed_tools": ["list_tasks"], "can_handoff": True},
    }
    assert receipt(foreground)["status"] == "queued"
    worker = model(answer("完成"))
    assert (await r.execute(r.queue.claim_next())).status == "completed"
    data = str(worker.calls[0]["messages"])
    assert "Z62" in data and "list_tasks" in data
    assert "Q73" not in data and "call-delegate_task" not in data
    assert "reasoning_content" not in data
    delivery = model(answer("查询结果已汇总。"))
    assert (await r.execute(r.queue.claim_next())).status == "delivered"
    evidence = json.loads(delivery.calls[0]["messages"][-1]["content"])
    assert evidence["handoff_tools"] == ["list_tasks"]
    assert evidence["status"] == "completed"
    assert "Z62" not in str(evidence)


async def test_references_bound_to_the_channel_and_persisted_without_paths(
    scenario, owner, runner, model, tmp_path, monkeypatch
):
    from unittest.mock import AsyncMock

    from deeptutor.capabilities.explore_context.explorer import ContextExplorer
    from deeptutor.services.companion.channels import Channels

    # 附件预读单独调用模型。留空简报，确保后台任务从保存的附件中读到原文。
    monkeypatch.setattr(ContextExplorer, "investigate", AsyncMock(return_value=""))

    _, r, _, restart = scenario
    other = Channels(r.store, owner.id, runner.partner_id).create("其他")
    store = session_store_for(runner.partner_id, owner)
    model(answer("好。"), answer("好的。"))
    await runner.process_message(message(owner, "其他频道 K100", "other", other))
    hidden = store.messages(other)[0]["metadata"]["inbox_message_id"]
    path = tmp_path / "material.txt"
    path.write_text("SAMPLE-R54 交接内容")
    msg = message(owner, "资料说明 G85", "this")
    msg.media = [str(path)]
    await runner.process_message(msg)
    item = store.messages(MAIN)[0]
    mid = item["metadata"]["inbox_message_id"]
    file_id = "at-" + item["attachments"][0]["id"]
    client = model(
        call("delegate_task", goal="错误引用", message_ids=[hidden]),
        answer("请提供材料。"),
        call("delegate_task", goal="错误路径", file_ids=[str(path)]),
        answer("请提供编号。"),
    )
    await runner.process_message(message(owner, "查一下", "bad"))
    await runner.process_message(message(owner, "再试", "badfile"))
    assert client.call_count == 4
    assert not r.queue.claim_next()
    await delegate(model, owner, runner, message_ids=[mid], file_ids=[file_id])
    path.unlink()
    r = restart()
    worker = model(answer("已整理"))
    assert (await r.execute(r.queue.claim_next())).status == "completed"
    prompt = str(worker.calls[0]["messages"])
    assert "G85" in prompt and "SAMPLE-R54" in prompt
    assert "K100" not in prompt and str(path) not in prompt


@pytest.mark.parametrize("withdraw", [False, True])
async def test_im_retries_only_the_saved_reply_and_rechecks_the_task(
    scenario, owner, runner, model, monkeypatch, withdraw
):
    from types import SimpleNamespace

    from deeptutor.services.partners.manager import get_partner_manager
    from tests.services.companion.test_with_module_c import bind_feishu

    clock, r, old, restart = scenario
    # The fixture delivers at 20:00 UTC, which can be quiet hours on the host.
    r.queue.patch_settings(runner.partner_id, timezone="UTC")
    r.agreements.delete(owner.id, old.agreement_id)
    attempts = bind_feishu(
        SimpleNamespace(manager=get_partner_manager(), pid=runner.partner_id, owner=owner),
        monkeypatch,
        [None, "om_task"],
    )
    job = await delegate(model, owner, runner)
    client = model(answer("任务结果"), answer("给用户的结果"))
    assert [x.status for x in await r.tick()] == ["completed", "delivered"]
    assert len(attempts) == 1
    if withdraw:
        receipt_after_delivery = await control(model, owner, runner, job, "cancel_task", "停止")
        assert receipt_after_delivery["status"] == "completed"
        assert receipt_after_delivery["result_ref"]
    clock.advance(minutes=5)
    assert not await restart().tick()
    assert client.call_count == 2
    assert len(attempts) == (1 if withdraw else 2)
    assert attempts[0] == attempts[-1]
    (row,) = r.store.query("SELECT * FROM outbox")
    assert row["im_status"] == ("cancelled" if withdraw else "delivered")
    [part] = r.store.query(
        "SELECT im_receipt FROM outbox_parts WHERE message_id=?", (row["message_id"],)
    )
    assert part["im_receipt"] == ("" if withdraw else "om_task")
    assert [x["content"] for x in session_store_for(runner.partner_id, owner).messages(MAIN)].count(
        "给用户的结果"
    ) == 1


async def test_web_disconnect_keeps_task_and_channel_order(
    scenario, owner, runner, model, monkeypatch
):
    from fastapi import WebSocketDisconnect

    from deeptutor.api.routers import auth
    from deeptutor.api.routers.partners import partner_chat_ws
    from deeptutor.services.partners import get_partner_manager

    from .test_companion_runtime import pause_first_request

    _, r, _, restart = scenario
    manager = get_partner_manager()
    pid = runner.partner_id
    frames = []
    accepted = asyncio.Event()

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
                    {
                        "session_key": MAIN,
                        "content": "后台整理清单",
                        "client_submission_id": "offline",
                    }
                )
            await accepted.wait()
            raise WebSocketDisconnect()

        async def send_json(self, frame):
            frames.append(frame)
            if frame["type"] == "accepted":
                accepted.set()

    manager.save_config(pid, runner.config, auto_start=False)
    monkeypatch.setattr(auth, "ws_require_auth", authenticate)
    client = model(call("delegate_task", goal="整理清单"), answer("已接下。"))
    entered, resume = pause_first_request(client)
    try:
        await asyncio.wait_for(partner_chat_ws(Socket(), pid), 5)
        assert [f["type"] for f in frames[:2]] == ["ready", "accepted"]
        await asyncio.wait_for(entered.wait(), 5)
        live = manager.subscribe_web_turn(pid, MAIN)
        assert live
        resume.set()
        await asyncio.wait_for(live.task, 5)
        r = restart()
        work = model(answer("清单"))
        worker_entered, worker_resume = pause_first_request(work)
        task = asyncio.create_task(r.execute(r.queue.claim_next()))
        await asyncio.wait_for(worker_entered.wait(), 5)
        direct = model(answer("当前回答"))
        next_entered, next_resume = pause_first_request(direct)
        turn = manager.start_web_turn(
            pid, MAIN, "另一个问题", account_id=owner.id, client_submission_id="next"
        )
        await asyncio.wait_for(next_entered.wait(), 5)
        worker_resume.set()
        assert (await asyncio.wait_for(task, 5)).status == "completed"
        assert not r.queue.claim_next()
        next_resume.set()
        await asyncio.wait_for(turn.task, 5)
        model(answer("这是清单"))
        assert [x.status for x in await restart().tick()] == ["delivered"]
        records = session_store_for(pid, owner).messages(MAIN)
        assert [x["content"] for x in records if x["role"] == "assistant"] == [
            "已接下。",
            "当前回答",
            "这是清单",
        ]
    finally:
        resume.set()
        await manager.stop_partner(pid, preserve_auto_start=True)


@pytest.mark.parametrize("change", ["update", "cancel", "revoke"])
async def test_bound_subagent_step_respects_live_inputs_and_access(
    scenario, owner, runner, model, monkeypatch, tmp_path, change
):
    import deeptutor.multi_user.knowledge_access as access
    import deeptutor.services.subagent as subagent
    from deeptutor.services.subagent.types import ConsultResult

    _, r, _, _ = scenario
    entered = asyncio.Event()
    resume = asyncio.Event()
    seen = []

    class Backend:
        kind = "codex"

        async def consult(self, question, *, cwd, session_id, **kwargs):
            seen.append((question, cwd, session_id))
            entered.set()
            await resume.wait()
            return ConsultResult(final_text="实测记录 R49")

    links = {
        "conn-A": {"type": "subagent", "agent_kind": "codex", "name": "A", "cwd": str(tmp_path)}
    }
    monkeypatch.setattr(access, "resolve_kb_metadata", links.get)
    monkeypatch.setattr(subagent, "get_backend", lambda kind: Backend())
    job = await delegate(model, owner, runner, subagent_id="conn-A")
    worker = model(call("consult_subagent", question="核对材料"), answer("已按要求汇总"))
    event = r.queue.claim_next()
    if change == "revoke":
        links.clear()
        assert (await r.execute(event)).status == "failed"
        assert not seen and worker.call_count == 0
        return
    task = asyncio.create_task(r.execute(event))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        if change == "update":
            await control(model, owner, runner, job, "update_task", "改", instruction="加入第三列")
        else:
            await control(model, owner, runner, job, "cancel_task", "停")
    finally:
        resume.set()
        result = await asyncio.wait_for(task, 5)
    assert seen == [("核对材料", str(tmp_path), None)]
    if change == "cancel":
        assert worker.call_count == 1
        assert result.detail == "cancelled"
        assert not r.queue.claim_next()
    else:
        assert result.status == "completed"
        assert "加入第三列" in str(worker.calls[-1]["messages"])
        assert "实测记录 R49" in str(worker.calls[-1]["messages"])
        state = await control(model, owner, runner, job, "list_tasks", "追踪")
        assert state[0]["steps"] == 1
        assert state[0]["applied_revision"] == 2


async def test_workspace_result_survives_restart_and_saved_reply_retry(
    scenario, owner, runner, model, monkeypatch
):
    from deeptutor.services.partners.companion_delivery import CompanionDeliveryService
    from deeptutor.services.workspace import get_content_workspace_service

    clock, r, old, restart = scenario
    r.agreements.delete(owner.id, old.agreement_id)
    root = get_content_workspace_service().binding_by_id(runner.config.workspace_id).root
    file = root / "report.txt"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("结果附件 P987")
    await delegate(model, owner, runner)
    client = model(
        call("workspace_present", items=[{"path": "report.txt"}]),
        answer("请看附件。"),
        answer("结果在附件里。"),
    )
    assert (await r.execute(r.queue.claim_next())).status == "completed"
    assert "workspace_present" in tools(client.calls[0])
    assert "workspace_export" not in tools(client.calls[0])
    r = restart()
    with monkeypatch.context() as patch:

        def failed(*args, **kwargs):
            raise OSError("delivery interrupted")

        patch.setattr(CompanionDeliveryService, "publish", failed)
        assert (await r.execute(r.queue.claim_next())).status == "turn_done"
    clock.advance(minutes=2)
    assert [x.status for x in await restart().tick()] == ["delivered"]
    assert client.call_count == 3
    last = session_store_for(runner.partner_id, owner).messages(MAIN)[-1]
    assert last["content"] == "结果在附件里。"
    (item,) = last["attachments"]
    assert item["filename"] == "report.txt" and item["url"]


async def test_cancel_prevents_delivery_of_a_saved_but_unpublished_reply(
    scenario, owner, runner, model
):
    _, runtime, _, restart = scenario
    job = await delegate(model, owner, runner)
    model(answer("原始结果"))
    await runtime.execute(runtime.queue.claim_next())
    report = runtime.queue.claim_next()
    assert runtime.queue.record_turn(report, "待发送的成果", [])
    runtime.queue.defer(report, runtime.now_ms(), detail="retry")
    state = await control(model, owner, runner, job, "cancel_task", "停止投递")
    assert state["status"] == "cancelled"
    assert [x.status for x in await restart().tick()] == ["skipped"]
    (row,) = runtime.store.query("SELECT * FROM outbox")
    assert row["web_at_ms"] is None
    assert "待发送的成果" not in str(session_store_for(runner.partner_id, owner).messages(MAIN))


async def test_terminal_failure_leaves_private_diagnostics_and_one_channel_notice(
    scenario, owner, runner, model
):
    _, r, _, restart = scenario
    await delegate(model, owner, runner)

    class Denied(RuntimeError):
        retryable = False

    async def fail(job):
        raise Denied("private-provider-detail")

    r._task_runner = fail
    assert (await r.execute(r.queue.claim_next())).status == "failed"
    client = model(answer("这次没能完成。"))
    assert [out.status for out in await restart().tick()] == ["delivered"]
    assert "private-provider-detail" not in str(client.calls)
    assert "execution_failed" in str(client.calls)
    assert (
        session_store_for(runner.partner_id, owner).messages(MAIN)[-1]["content"]
        == "这次没能完成。"
    )
