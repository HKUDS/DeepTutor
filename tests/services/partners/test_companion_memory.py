"""M5 通过学伴对话、记忆整理和普通 Chat 验证隔离。"""

import json
import re

import pytest

from deeptutor.core.context import UnifiedContext
from deeptutor.multi_user import identity, paths
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.runtime.turn_engine import TurnEngine
from deeptutor.services.companion.identities import get_or_create_companion
from deeptutor.services.memory import get_memory_store, snapshot
from deeptutor.services.memory.consolidator.modes import update
from deeptutor.services.memory.settings import DedupSettings, MemorySettings, MergeSettings
from deeptutor.services.partners.interaction import actor_for_account, session_store_for
from deeptutor.services.partners.runtime import PartnerRunner, PartnerTurnOptions
from deeptutor.services.session import get_session_store
from deeptutor.tools.builtin import WriteMemoryTool

from .conftest import tool_round
from .test_companion_agreements import api as api
from .test_companion_channels import BASE, MAIN, create
from .test_companion_follow_ups import answer, tools
from .test_companion_follow_ups import scenario as scenario
from .test_companion_runtime import isolated_scheduler as isolated_scheduler
from .test_companion_runtime import timed as timed
from .test_companion_runtime import web


def message(actor, topic, text):
    return InboundMessage("web", "web", "web", text, actor=actor, session_key_override=topic)


def tool_output(client):
    return next(
        str(m["content"]) for m in reversed(client.calls[-1]["messages"]) if m["role"] == "tool"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["admin", "user"])
async def test_account_consolidation_keeps_private_turns_out_of_chat(
    partners_root, model, monkeypatch, role
):
    admin = identity.save_user("root", "dummy", "admin")
    user = admin if role == "admin" else identity.save_user("alice", "dummy", "user")
    actor = actor_for_account(user["id"])
    private, public = "学伴称呼青枫", "备考数学一"
    with paths.user_context(actor):
        companion = get_or_create_companion(actor)
        runner = PartnerRunner(companion.partner_id, companion.config, MessageBus())
        client = model(
            tool_round("partner_memorize", json.dumps({"op": "add", "text": private})),
            tool_round("partner_read"),
            answer("记住了"),
        )
        msg = web(actor, "private", private)
        msg.session_key_override = "companion:main"
        assert await runner.process_message(msg) == "记住了"
        assert private in str(session_store_for(runner.partner_id, actor).messages(msg.session_key))
        assert private in tool_output(client)
        memory = get_memory_store()
        assert private not in memory.read_l3_concat()

        chat = get_session_store()
        session = await chat.create_session(title="复习计划")
        await chat.add_message(session["id"], "user", public)
        assert public in str(snapshot.read_snapshot("chat"))
        partner_input = snapshot.read_snapshot("partner")

        # 提炼模型按收到的材料和真实来源生成事实。关掉额外的去重与合并请求。
        async def extract(*, user_prompt, **kwargs):
            refs = re.findall(r"^- ((?:chat|partner)(?::\S+)?)$", user_prompt, re.M)
            facts = [
                {"text": term, "section": "Goals", "refs": refs}
                for term in (private, public)
                if term in user_prompt
            ]
            return json.dumps({"facts": facts})

        monkeypatch.setattr(update, "call_llm", extract)
        settings = MemorySettings(
            dedup=DedupSettings(auto_after_update=False),
            merge=MergeSettings(auto_after_update=False),
        )
        monkeypatch.setattr(update, "load_memory_settings", lambda: settings)
        for surface in ("chat", "partner"):
            await update.run_update("L2", surface, language="zh")
        assert public in memory.read_raw("L2", "chat")
        await update.run_update("L3", "profile", language="zh")
        assert public in memory.read_l3_concat()

        client = model(tool_round("read_memory"), answer("好的"))
        context = UnifiedContext(user_message="还记得什么？", session_id="fresh", language="zh")
        async for _ in TurnEngine().execute(context):
            pass
        assert public in str(client.calls[-1]["messages"])
        exposed = {
            "snapshot": partner_input,
            "partner L2": memory.read_raw("L2", "partner"),
            "chat L2": memory.read_raw("L2", "chat"),
            "L3": memory.read_l3_concat(),
            "new Chat": client.calls[-1]["messages"],
        }
        assert [name for name, data in exposed.items() if private in str(data)] == []


@pytest.mark.asyncio
async def test_group_cannot_read_or_edit_private_memory(owner, runner, model):
    model(tool_round("partner_memorize", '{"op":"add","text":"称呼墨竹"}'), answer("好的"))
    await runner.process_message(message(owner, MAIN, "记住叫我墨竹"))
    client = model(tool_round("partner_read"), answer("小组讨论"))
    await runner.process_message(
        InboundMessage("web_group", "web", "group", "我们讨论什么？", actor=owner),
        options=PartnerTurnOptions(group_name="讨论", shared_context="大家好", persist=False),
    )
    assert "墨竹" not in str(client.calls[-1]["messages"])
    assert not tools(client.calls[0]) & {"partner_read", "partner_memorize", "partner_search"}


@pytest.mark.asyncio
async def test_corrected_name_crosses_channels_but_does_not_change_account_or_notes(
    owner, runner, api, scenario, model
):
    clock, runtime, _, _ = scenario
    memory = get_memory_store()
    result = await WriteMemoryTool().execute(op="add", text="备考数学一")
    assert result.success, result.content
    before = memory.read_l3_concat()
    assert "备考数学一" in before
    math = create(api, "线代")
    thesis = create(api, "毕设")
    api.patch(f"{BASE}/channels/{thesis}", json={"notes": "第三章已完成"})
    model(tool_round("partner_memorize", '{"op":"add","text":"叫我小吴"}'), answer("记住了"))
    await runner.process_message(message(owner, MAIN, "记住，以后叫我小吴"))
    client = model(tool_round("partner_read"), answer("小吴"))
    await runner.process_message(message(owner, math, "你记得我叫什么吗？"))
    initial = tool_output(client)
    assert "备考数学一" in initial and "叫我小吴" in initial
    entry = re.search(r"叫我小吴[^\n]*<!--(m_\w+)-->", initial).group(1)
    correction = {"op": "edit", "target_id": entry, "text": "叫我阿吴"}
    model(tool_round("partner_memorize", json.dumps(correction)), answer("阿吴，记住了"))
    await runner.process_message(message(owner, MAIN, "改一下，以后叫我阿吴"))

    client = model(
        tool_round("write_memory", '{"op":"add","text":"今天简单点"}'),
        tool_round("partner_read"),
        answer("好的"),
    )
    await runner.process_message(message(owner, math, "今天简单点"))
    assert "叫我阿吴" in tool_output(client) and "叫我小吴" not in tool_output(client)
    assert "第三章已完成" not in str(client.calls[-1]["messages"])
    due = model(tool_round("partner_read"), answer("阿吴，来算这道题。"))
    clock.advance(minutes=1)
    (result,) = await runtime.tick()
    assert result.status == "delivered"
    assert "备考数学一" in tool_output(due) and "叫我阿吴" in tool_output(due)
    assert "叫我小吴" not in tool_output(due) and "今天简单点" not in tool_output(due)
    assert "partner_memorize" not in tools(due.calls[0])
    assert memory.read_l3_concat() == before
    notes = {row["topic"]: row["notes"] for row in api.get(BASE + "/state").json()["channels"]}
    assert notes == {MAIN: "", math: "", thesis: "第三章已完成"}


def test_history_search_starts_off_and_survives_restart_per_companion(owner, api):
    from deeptutor.services.companion.module_service import reset_scheduler

    first = api.post(BASE + "/open", json={}).json()
    assert first["settings"]["history_search"] is False
    changed = api.patch(BASE + "/settings", json={"history_search": True})
    assert changed.json()["settings"] == {**first["settings"], "history_search": True}
    reset_scheduler()
    assert api.get(BASE + "/state").json()["settings"]["history_search"] is True
    other = actor_for_account(identity.save_user("bob", "dummy", "user")["id"])
    with paths.user_context(other):
        assert api.post(BASE + "/open", json={}).json()["settings"]["history_search"] is False
    assert (
        api.patch(BASE + "/settings", json={"paused": True}).json()["settings"]["history_search"]
        is True
    )
    assert (
        api.patch(BASE + "/settings", json={"history_search": False}).json()["settings"][
            "history_search"
        ]
        is False
    )


def test_saving_contact_settings_does_not_restore_revoked_search(owner, api, monkeypatch):
    from deeptutor.services.companion.companion_inbox import CompanionInbox

    api.post(BASE + "/open", json={}).raise_for_status()
    api.patch(BASE + "/settings", json={"history_search": True}).raise_for_status()
    patch = CompanionInbox.patch_settings

    def save_while_other_tab_revokes_search(self, companion_id, **changes):
        patch(self, companion_id, history_search=False)
        return patch(self, companion_id, **changes)

    monkeypatch.setattr(CompanionInbox, "patch_settings", save_while_other_tab_revokes_search)
    saved = api.patch(BASE + "/settings", json={"paused": True})
    assert saved.json()["settings"]["paused"] is True
    assert saved.json()["settings"]["history_search"] is False


async def add_chat(title, text):
    chat = get_session_store()
    session = await chat.create_session(title=title)
    await chat.add_message(session["id"], "user", text)
    return session["id"]


def search(**target):
    return tool_round("partner_search", json.dumps({"query": "代号", **target}))


@pytest.mark.asyncio
async def test_search_only_returns_accessible_sources_and_keeps_current_context(
    owner, runner, api, model
):
    math, thesis = create(api, "线代"), create(api, "毕设")
    chat_id = await add_chat("选题讨论", "代号青松815")
    deleted = await add_chat("删除的讨论", "代号红叶404")
    await get_session_store().soft_delete_session(deleted)
    history = session_store_for(runner.partner_id, owner)
    history.append(thesis, "user", "代号白鹭203")
    history.append(math, "user", "代号苍山191")
    api.patch(f"{BASE}/channels/{thesis}", json={"notes": "已到第三章"})

    async def lookup(**target):
        client = model(search(**target), answer("查过了"))
        await runner.process_message(message(owner, math, "查一下代号"))
        return tool_output(client)

    assert "off" in await lookup(source="chat")
    assert "已到第三章" not in await lookup(channel=thesis)
    assert api.patch(BASE + "/settings", json={"history_search": True}).is_success
    text = await lookup(source="chat")
    assert "青松815" in text and "选题讨论" in text and "Chat" in text and chat_id in text
    assert "红叶404" not in text and "苍山191" not in text
    text = await lookup(channel="毕设")
    assert "白鹭203" in text and "毕设" in text
    assert api.patch(BASE + "/settings", json={"history_search": False}).is_success
    assert "青松815" not in await lookup(source="chat")
    text = await lookup(channel=thesis)
    assert "白鹭203" not in text and "已到第三章" not in text
    assert "苍山191" in await lookup()
    assert api.patch(BASE + "/settings", json={"history_search": True}).is_success
    assert api.patch(f"{BASE}/channels/{thesis}", json={"archived": True}).is_success
    assert "白鹭203" not in await lookup(channel=thesis)


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_due_search_uses_original_channel_and_current_permission(
    owner, runner, api, scenario, model, enabled
):
    clock, runtime, main, restart = scenario
    runtime.agreements.pause(owner.id, main.agreement_id)
    math, thesis = create(api, "线代"), create(api, "毕设")
    runtime.agreements.create(owner.id, main.spec, companion_id=runner.partner_id, topic=math)
    api.patch(f"{BASE}/channels/{math}", json={"notes": "已学到行变换"}).raise_for_status()
    api.patch(f"{BASE}/channels/{thesis}", json={"notes": "论文摘要待改"}).raise_for_status()
    history = session_store_for(runner.partner_id, owner)
    history.append(math, "user", "代号同题427", metadata={"web_at_ms": clock()})
    history.append(thesis, "user", "代号毕设123")
    await add_chat("选题讨论", "代号原题928")
    assert api.patch(BASE + "/settings", json={"history_search": enabled}).is_success
    client = model(search(), search(channel="毕设"), search(source="chat"), answer("试算矩阵的秩"))
    clock.advance(minutes=1)
    (delivery,) = await restart().tick()
    assert delivery.status == "delivered"
    seed = str(client.calls[0]["messages"])
    assert seed.count("已学到行变换") == 1 and "论文摘要待改" not in seed
    assert tools(client.calls[0]) == {"partner_read", "partner_search"}
    schema = next(
        t["function"] for t in client.calls[0]["tools"] if t["function"]["name"] == "partner_search"
    )
    assert "chat" in schema["parameters"]["properties"]["source"]["enum"]
    local, other, chat = [
        str(m["content"]) for m in client.calls[-1]["messages"] if m["role"] == "tool"
    ]
    assert "同题427" in local and "毕设123" not in local
    assert "2026-12-12T19:59:00+00:00" in local and "2026-12-12T19:59:00+00:00" in seed
    assert ("毕设123" in other) == enabled
    assert ("原题928" in chat) == enabled
    if enabled:
        assert "毕设" in other and "选题讨论" in chat
    else:
        assert "off" in other and "off" in chat
    assert history.messages(math)[-1]["content"] == "试算矩阵的秩"


@pytest.mark.asyncio
async def test_same_channel_name_and_other_partner_cannot_cross_private_boundaries(
    owner, runner, api, model
):
    from deeptutor.services.partners.manager import PartnerConfig

    topic = create(api, "线代")
    session_store_for(runner.partner_id, owner).append(topic, "user", "代号甲的线代题")
    api.patch(f"{BASE}/channels/{topic}", json={"notes": "甲的笔记"})
    await add_chat("甲的普通对话", "代号甲的聊天")
    model(tool_round("partner_memorize", '{"op":"add","text":"甲的称呼"}'), answer("好的"))
    await runner.process_message(message(owner, MAIN, "记住甲的称呼"))
    bob = actor_for_account(identity.save_user("bob", "dummy", "user")["id"])
    with paths.user_context(bob):
        other = get_or_create_companion(bob)
        second = PartnerRunner(other.partner_id, other.config, MessageBus())
        other_topic = create(api, "线代")
        api.patch(BASE + "/settings", json={"history_search": True}).raise_for_status()
        session_store_for(other.partner_id, bob).append(other_topic, "user", "代号乙的线代题")
        await add_chat("乙的普通对话", "代号乙的聊天")
        client = model(
            tool_round("partner_read"),
            search(channel="线代"),
            search(source="chat"),
            answer("收到"),
        )
        await second.process_message(message(bob, MAIN, "查一下"))
        seen = str(client.calls[-1]["messages"])
        assert "甲的" not in seen
        assert "乙的线代题" in seen and "乙的聊天" in seen
        client = model(search(channel=topic), answer("收到"))
        await second.process_message(message(bob, MAIN, "查另一个频道"))
        assert "甲的" not in tool_output(client)

    regular = PartnerRunner("tutor", PartnerConfig(name="助教"), MessageBus())
    session_store_for("tutor", owner).append("own", "user", "代号助教题")
    client = model(tool_round("partner_read"), search(source="chat"), search(), answer("收到"))
    await regular.process_message(web(owner, "ordinary", "查一下"))
    seen = str(client.calls[-1]["messages"])
    assert "助教题" in seen and "甲的" not in seen and "乙的" not in seen


@pytest.mark.asyncio
async def test_search_tracks_available_chat_workspaces(owner, runner, api, model):
    from deeptutor.services.workspace import get_content_workspace_service
    from deeptutor.services.workspace.context import workspace_context

    api.patch(BASE + "/settings", json={"history_search": True}).raise_for_status()
    service = get_content_workspace_service()
    custom = service.create_workspace("课外阅读")["workspace_id"]
    with workspace_context(custom):
        await add_chat("读书会", "代号春山713")
    client = model(search(source="chat"), answer("找到"))
    await runner.process_message(message(owner, MAIN, "查一下"))
    assert "春山713" in tool_output(client) and "课外阅读" in tool_output(client)
    service.update_workspace(custom, archived=True)
    client = model(search(source="chat"), answer("好的"))
    await runner.process_message(message(owner, MAIN, "再查一次"))
    assert "春山713" not in tool_output(client)


@pytest.mark.asyncio
@pytest.mark.parametrize("revoke", ["switch", "workspace"])
async def test_revoke_access_while_chat_store_is_returning(
    owner, runner, api, model, monkeypatch, revoke
):
    from deeptutor.services.workspace import get_content_workspace_service
    from deeptutor.services.workspace.context import workspace_context

    api.patch(BASE + "/settings", json={"history_search": True}).raise_for_status()
    service = get_content_workspace_service()
    workspace = service.create_workspace("期末复习")["workspace_id"]
    with workspace_context(workspace):
        await add_chat("原始对话", "代号桔梗062")
        store = get_session_store()
    search_sessions = store.search_sessions

    async def close_during_read(*args, **kwargs):
        matches = await search_sessions(*args, **kwargs)
        assert "桔梗062" in str(matches)
        if revoke == "switch":
            assert api.patch(BASE + "/settings", json={"history_search": False}).is_success
        else:
            service.update_workspace(workspace, archived=True)
        return matches

    monkeypatch.setattr(store, "search_sessions", close_during_read)
    client = model(search(source="chat"), answer("好的"))
    await runner.process_message(message(owner, MAIN, "查一下代号"))
    assert "桔梗062" not in str(client.calls[-1]["messages"])
    assert ("off" if revoke == "switch" else "No past messages") in tool_output(client)


def test_old_settings_preserve_quiet_hours_without_enabling_history_search(tmp_path):
    from dataclasses import replace
    import sqlite3

    from deeptutor.services.companion.companion_inbox import CompanionInbox
    from deeptutor.services.companion.store import CompanionStore

    path = tmp_path / "companion.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE settings (companion_id TEXT PRIMARY KEY, paused INTEGER, "
            "quiet_start TEXT, quiet_end TEXT, timezone TEXT, updated_at_ms INTEGER)"
        )
        conn.execute("INSERT INTO settings VALUES ('old', 1, '22:00', '07:00', 'UTC', 42)")
    queue = CompanionInbox(CompanionStore(path))
    settings = queue.get_settings("old")
    assert not settings.history_search and settings.paused
    assert (settings.quiet_start, settings.quiet_end, settings.timezone) == (
        "22:00",
        "07:00",
        "UTC",
    )
    queue.save_settings(replace(settings, history_search=True))
    assert CompanionInbox(CompanionStore(path)).get_settings("old").history_search
