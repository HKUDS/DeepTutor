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
from deeptutor.multi_user import identity
from deeptutor.multi_user.paths import local_admin_user, user_context
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.config.paths import get_partner_user_dir
from deeptutor.services.partners.companion_delivery import (
    deliver_proactive_message,
    get_companion_delivery_service,
)
from deeptutor.services.partners.interaction import actor_for_account
from deeptutor.services.partners.manager import PartnerConfig, PartnerManager
from deeptutor.services.partners.runtime import PartnerRunner
from tests.services.partners.scripts import finish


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


def _unlinked_weixin_message(text: str) -> InboundMessage:
    return InboundMessage(channel="weixin", sender_id="wx-1", chat_id="wx-1", content=text)


@pytest.mark.asyncio
async def test_single_user_scheduled_proactive_reaches_web_unread_sse_and_read(
    partners_root, fake_orchestrator, monkeypatch
):
    mgr = _patch_manager(monkeypatch)
    admin = local_admin_user()
    cfg = PartnerConfig(
        name="Buddy",
        is_companion=True,
        owner_id=admin.id,
        channel_recipients={"weixin": "wx-1"},
    )
    mgr.save_config("comp-su", cfg)

    frames, snapshot = await _open_unread_stream("comp-su")
    try:
        assert snapshot["unread_count"] == 0

        # Scheduler-style call: no actor.
        first = await deliver_proactive_message("comp-su", "Time to review limits")
        assert first.ok
        pushed = await _next_frame(frames)
        assert pushed["companion_id"] == "comp-su"
        assert pushed["unread_count"] == 1
        assert await _web_unread("comp-su") == 1

        logs = await partners_router.get_companion_delivery_logs("comp-su", limit=50)
        assert [item["message_id"] for item in logs["items"]] == [first.message_id]

        read = await partners_router.post_companion_read(
            "comp-su", partners_router.CompanionReadBody(source="web")
        )
        assert read["cleared_count"] == 1
        assert (await _next_frame(frames))["unread_count"] == 0
        assert await _web_unread("comp-su") == 0
    finally:
        await frames.aclose()

    # Nothing is parked under the owner's personal directory.
    assert not (
        get_partner_user_dir("comp-su", admin.id) / "companion_delivery_state.json"
    ).exists()

    # Replies clear the same badge: from an unlinked IM sender and from the Web.
    fake_orchestrator.scripts = [finish("ok from im"), finish("ok from web")]
    runner = PartnerRunner("comp-su", cfg, MessageBus())

    await deliver_proactive_message("comp-su", "Quiz in 5 minutes")
    assert await _web_unread("comp-su") == 1
    await runner._handle_inbound(_unlinked_weixin_message("ready"))
    assert await _web_unread("comp-su") == 0

    await deliver_proactive_message("comp-su", "One more check-in")
    assert await _web_unread("comp-su") == 1
    await runner.process_message(
        InboundMessage(channel="web", sender_id="web", chat_id="web", content="hi", actor=admin)
    )
    assert await _web_unread("comp-su") == 0


@pytest.mark.asyncio
async def test_multi_user_admin_owner_sees_scheduled_unread(partners_root, monkeypatch):
    """An admin owner reads the shared scope on the Web, so delivery must write there."""
    mgr = _patch_manager(monkeypatch)
    root = actor_for_account(identity.save_user("root", "hash", "admin")["id"])
    assert root is not None and root.is_admin
    mgr.save_config("comp-adm", PartnerConfig(name="Buddy", is_companion=True, owner_id=root.id))

    with user_context(root):
        frames, _ = await _open_unread_stream("comp-adm")
        try:
            assert (await deliver_proactive_message("comp-adm", "Review time")).ok
            assert (await _next_frame(frames))["unread_count"] == 1
            assert await _web_unread("comp-adm") == 1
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
    cfg = PartnerConfig(
        name="Buddy",
        is_companion=True,
        owner_id=alice.id,
        channel_recipients={"weixin": "wx-1"},
    )
    mgr.save_config("comp-mu", cfg)
    svc = get_companion_delivery_service()

    with user_context(alice):
        frames, _ = await _open_unread_stream("comp-mu")
        try:
            first = await deliver_proactive_message("comp-mu", "Review time")
            assert first.ok
            assert (await _next_frame(frames))["unread_count"] == 1
            assert await _web_unread("comp-mu") == 1
            logs = await partners_router.get_companion_delivery_logs("comp-mu", limit=50)
            assert [item["message_id"] for item in logs["items"]] == [first.message_id]
        finally:
            await frames.aclose()

    # The owner's state stays personal; other users and the admin see nothing.
    assert (get_partner_user_dir("comp-mu", alice.id) / "companion_delivery_state.json").exists()
    assert svc.get_unread_state("comp-mu", actor=bob)["unread_count"] == 0
    assert svc.get_unread_state("comp-mu", actor=local_admin_user())["unread_count"] == 0

    with user_context(alice):
        read = await partners_router.post_companion_read(
            "comp-mu", partners_router.CompanionReadBody(source="web")
        )
        assert read["cleared_count"] == 1
        assert await _web_unread("comp-mu") == 0

    # Bound recipient's private DM clears owner unread and writes to owner's companion:main;
    # strangers and group chats stay isolated and do NOT clear owner unread.
    fake_orchestrator.scripts = [
        finish("stranger reply"),
        finish("group reply"),
        finish("owner ok"),
    ]
    await deliver_proactive_message("comp-mu", "Quiz time")
    assert svc.get_unread_state("comp-mu", actor=alice)["unread_count"] == 1
    runner = PartnerRunner("comp-mu", cfg, MessageBus())

    await runner._handle_inbound(
        InboundMessage(
            channel="weixin", sender_id="wx-stranger", chat_id="wx-stranger", content="hi"
        )
    )
    assert svc.get_unread_state("comp-mu", actor=alice)["unread_count"] == 1

    await runner._handle_inbound(
        InboundMessage(
            channel="weixin",
            sender_id="wx-1",
            chat_id="grp-99",
            content="group chatter",
            metadata={"chat_type": "group"},
        )
    )
    assert svc.get_unread_state("comp-mu", actor=alice)["unread_count"] == 1

    await runner._handle_inbound(_unlinked_weixin_message("ready"))
    assert svc.get_unread_state("comp-mu", actor=alice)["unread_count"] == 0
    # Owner's bound DM landed in alice's personal companion:main alongside the proactive message.
    with user_context(alice):
        alice_history = mgr.get_history("comp-mu", session_key="companion:main")
    assert any(m.get("content") == "ready" for m in alice_history)
    assert not any(m.get("content") == "hi" for m in alice_history)
    assert not any(m.get("content") == "group chatter" for m in alice_history)
