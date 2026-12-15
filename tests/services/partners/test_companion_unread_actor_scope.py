"""Proactive unread state must be written and read under the same actor key.

A scheduled proactive message carries no actor, so the delivery service falls
back to the companion's owner. The Web endpoints (unread snapshot, SSE stream,
mark-read, delivery logs) resolve the logged-in user instead. Both sides have to
land on the same state file and the same unread-hub key — in single-user mode
(owner ``local-admin``, which the Web maps to the shared partner scope) and in
multi-user mode (a regular owner keeps a personal scope).
"""

from __future__ import annotations

import asyncio
import json

import pytest

from deeptutor.api.routers import partners as partners_router
from deeptutor.core.stream import StreamEventType
from deeptutor.multi_user import identity
from deeptutor.multi_user.paths import local_admin_user, user_context
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.config.paths import get_partner_user_dir
from deeptutor.services.companion.identities import get_or_create_companion
from deeptutor.services.partners.companion_delivery import (
    deliver_proactive_message,
    get_companion_delivery_service,
)
from deeptutor.services.partners.interaction import actor_for_account
from deeptutor.services.partners.links import issue_link_code, redeem_link_code
from deeptutor.services.partners.manager import PartnerManager
from deeptutor.services.partners.runtime import PartnerRunner
from tests.services.partners.scripts import event


def _patch_manager(monkeypatch) -> PartnerManager:
    mgr = PartnerManager()
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: mgr)
    monkeypatch.setattr(partners_router, "get_partner_manager", lambda: mgr)
    return mgr


def _frame(raw: str) -> dict:
    data = next(line for line in raw.splitlines() if line.startswith("data: "))
    return json.loads(data[len("data: ") :])


async def _open_unread_stream(partner_id: str):
    """Open the SSE route the sidebar uses; return (iterator, initial snapshot)."""
    response = await partners_router.stream_companion_unread(partner_id=partner_id)
    frames = response.body_iterator
    return frames, _frame(await frames.__anext__())


async def _next_frame(frames) -> dict:
    return _frame(await asyncio.wait_for(frames.__anext__(), timeout=2.0))


async def _web_unread(partner_id: str) -> int:
    return (await partners_router.get_companion_unread(partner_id=partner_id))["unread_count"]


def _link_weixin(pid: str, owner_id: str) -> None:
    code = issue_link_code(pid, owner_id).code
    assert redeem_link_code(pid, code, channel="weixin", sender_id="wx-1") == owner_id


def _weixin_message(text: str) -> InboundMessage:
    return InboundMessage(channel="weixin", sender_id="wx-1", chat_id="wx-1", content=text)


@pytest.mark.asyncio
async def test_single_user_scheduled_proactive_reaches_web_unread_sse_and_read(
    partners_root, fake_orchestrator, monkeypatch
):
    mgr = _patch_manager(monkeypatch)
    admin = local_admin_user()
    companion = get_or_create_companion(admin)
    pid, cfg = companion.partner_id, companion.config
    cfg.channel_recipients = {"weixin": "wx-1"}
    mgr.save_config(pid, cfg)

    frames, snapshot = await _open_unread_stream(pid)
    try:
        assert snapshot["unread_count"] == 0

        # Scheduler-style call: no actor.
        first = await deliver_proactive_message(pid, "Time to review limits")
        assert first.ok
        pushed = await _next_frame(frames)
        assert pushed["companion_id"] == pid
        assert pushed["unread_count"] == 1
        assert await _web_unread(pid) == 1

        logs = await partners_router.get_companion_delivery_logs(pid, limit=50)
        assert [item["message_id"] for item in logs["items"]] == [first.message_id]

        read = await partners_router.post_companion_read(
            pid, partners_router.CompanionReadBody(source="web")
        )
        assert read["cleared_count"] == 1
        assert (await _next_frame(frames))["unread_count"] == 0
        assert await _web_unread(pid) == 0
    finally:
        await frames.aclose()

    # Nothing is parked under the owner's personal directory.
    assert not (get_partner_user_dir(pid, admin.id) / "companion_delivery_state.json").exists()

    # 仅设置接收人时，私聊不会清除学伴未读。完成账号绑定后，私聊与 Web 共用未读状态。
    fake_orchestrator.scripts = [
        [event(StreamEventType.RESULT, source="partner", metadata={"response": reply})]
        for reply in ("ok from im", "ok from web")
    ]
    runner = PartnerRunner(pid, cfg, MessageBus())

    await deliver_proactive_message(pid, "Quiz in 5 minutes")
    assert await _web_unread(pid) == 1
    await runner._handle_inbound(_weixin_message("unverified"))
    assert await _web_unread(pid) == 1
    assert not fake_orchestrator.seen_contexts
    _link_weixin(pid, admin.id)
    await runner._handle_inbound(_weixin_message("ready"))
    assert await _web_unread(pid) == 0

    await deliver_proactive_message(pid, "One more check-in")
    assert await _web_unread(pid) == 1
    await runner.process_message(
        InboundMessage(channel="web", sender_id="web", chat_id="web", content="hi", actor=admin)
    )
    assert await _web_unread(pid) == 0


@pytest.mark.asyncio
async def test_multi_user_admin_owner_sees_scheduled_unread(partners_root, monkeypatch):
    """An admin owner reads the shared scope on the Web, so delivery must write there."""
    _patch_manager(monkeypatch)
    root = actor_for_account(identity.save_user("root", "hash", "admin")["id"])
    assert root is not None and root.is_admin

    with user_context(root):
        pid = get_or_create_companion(root).partner_id
        frames, _ = await _open_unread_stream(pid)
        try:
            assert (await deliver_proactive_message(pid, "Review time")).ok
            assert (await _next_frame(frames))["unread_count"] == 1
            assert await _web_unread(pid) == 1
        finally:
            await frames.aclose()


@pytest.mark.asyncio
async def test_multi_user_regular_owner_keeps_personal_unread_scope(
    partners_root, fake_orchestrator, monkeypatch
):
    mgr = _patch_manager(monkeypatch)
    identity.save_user("root", "hash", "admin")
    alice = actor_for_account(identity.save_user("alice", "hash", "user")["id"])
    bob = actor_for_account(identity.save_user("bob", "hash", "user")["id"])
    assert alice is not None and bob is not None and not alice.is_admin
    with user_context(alice):
        companion = get_or_create_companion(alice)
        pid, cfg = companion.partner_id, companion.config
        cfg.channel_recipients = {"weixin": "wx-1"}
        mgr.save_config(pid, cfg)
        _link_weixin(pid, alice.id)
    svc = get_companion_delivery_service()

    with user_context(alice):
        frames, _ = await _open_unread_stream(pid)
        try:
            first = await deliver_proactive_message(pid, "Review time")
            assert first.ok
            assert (await _next_frame(frames))["unread_count"] == 1
            assert await _web_unread(pid) == 1
            logs = await partners_router.get_companion_delivery_logs(pid, limit=50)
            assert [item["message_id"] for item in logs["items"]] == [first.message_id]
        finally:
            await frames.aclose()

    # The owner's state stays personal; other users and the admin see nothing.
    assert (get_partner_user_dir(pid, alice.id) / "companion_delivery_state.json").exists()
    assert svc.get_unread_state(pid, actor=bob)["unread_count"] == 0
    assert svc.get_unread_state(pid, actor=local_admin_user())["unread_count"] == 0

    with user_context(alice):
        read = await partners_router.post_companion_read(
            pid, partners_router.CompanionReadBody(source="web")
        )
        assert read["cleared_count"] == 1
        assert await _web_unread(pid) == 0

    # Bound recipient's private DM clears owner unread and writes to owner's companion:main;
    # strangers and group chats stay isolated and do NOT clear owner unread.
    fake_orchestrator.script = [
        event(StreamEventType.RESULT, source="partner", metadata={"response": "owner ok"})
    ]
    await deliver_proactive_message(pid, "Quiz time")
    assert svc.get_unread_state(pid, actor=alice)["unread_count"] == 1
    runner = PartnerRunner(pid, cfg, MessageBus())

    await runner._handle_inbound(
        InboundMessage(
            channel="weixin", sender_id="wx-stranger", chat_id="wx-stranger", content="hi"
        )
    )
    assert svc.get_unread_state(pid, actor=alice)["unread_count"] == 1

    await runner._handle_inbound(
        InboundMessage(
            channel="weixin",
            sender_id="wx-1",
            chat_id="grp-99",
            content="group chatter",
            metadata={"chat_type": "group"},
        )
    )
    assert svc.get_unread_state(pid, actor=alice)["unread_count"] == 1

    assert not fake_orchestrator.seen_contexts
    await runner._handle_inbound(_weixin_message("ready"))
    assert svc.get_unread_state(pid, actor=alice)["unread_count"] == 0
    # Owner's bound DM landed in alice's personal companion:main alongside the proactive message.
    with user_context(alice):
        alice_history = mgr.get_history(pid, session_key="companion:main")
    assert any(m.get("content") == "ready" for m in alice_history)
    assert not any(m.get("content") == "hi" for m in alice_history)
    assert not any(m.get("content") == "group chatter" for m in alice_history)
