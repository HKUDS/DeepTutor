"""Unit tests for Companion unified session routing, reply telemetry, and HTTP/SSE APIs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import partners as partners_router
from deeptutor.core.stream import StreamEventType
from deeptutor.multi_user.paths import local_admin_user
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.services.companion.identities import get_or_create_companion
from deeptutor.services.partners.companion_delivery import (
    COMPANION_SESSION_KEY,
    CompanionDeliveryService,
)
from deeptutor.services.partners.companion_telemetry import (
    read_companion_events,
    summarize_reply_metrics,
)
from deeptutor.services.partners.links import issue_link_code, redeem_link_code
from deeptutor.services.partners.manager import PartnerConfig, PartnerManager
from deeptutor.services.partners.runtime import PartnerRunner
from tests.services.partners.scripts import event


@pytest.mark.asyncio
async def test_web_weixin_and_feishu_converge_to_single_companion_session(
    partners_root, fake_orchestrator, monkeypatch
):
    mgr = PartnerManager()
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: mgr)
    owner = local_admin_user()
    companion = get_or_create_companion(owner)
    pid, cfg = companion.partner_id, companion.config
    cfg.primary_channel = "weixin"
    cfg.channel_recipients = {"weixin": "wx-u1", "feishu": "ou_1"}
    mgr.save_config(pid, cfg)
    for channel, sender_id in cfg.channel_recipients.items():
        code = issue_link_code(pid, owner.id).code
        assert redeem_link_code(pid, code, channel=channel, sender_id=sender_id) == owner.id

    fake_orchestrator.scripts = [
        [event(StreamEventType.RESULT, source="partner", metadata={"response": reply})]
        for reply in ("Reply to Weixin", "Reply to Feishu", "Reply to Web")
    ]

    bus = MessageBus()
    runner = PartnerRunner(pid, cfg, bus)

    # First deliver a proactive message so unread=1 and pending_reply=[msg_id].
    svc = CompanionDeliveryService(retry_delays=())
    t0 = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    pro = await svc.deliver_proactive_message(pid, "Time to study!", now=t0)
    assert svc.get_unread_state(pid)["unread_count"] == 1

    from unittest.mock import Mock

    from deeptutor.services.partners import companion_delivery

    sync = Mock(wraps=companion_delivery.on_user_reply)
    monkeypatch.setattr(companion_delivery, "on_user_reply", sync)

    # 1. Weixin inbound message -> converges to companion:main and clears Web unread!
    wx_msg = InboundMessage(channel="weixin", sender_id="wx-u1", chat_id="wx-u1", content="From WX")
    await runner._handle_inbound(wx_msg)
    assert wx_msg.session_key == COMPANION_SESSION_KEY
    assert svc.get_unread_state(pid)["unread_count"] == 0

    # 2. Feishu inbound message -> also converges to companion:main!
    fs_msg = InboundMessage(
        channel="feishu",
        sender_id="ou_1",
        chat_id="ou_1",
        content="From FS",
        metadata={"chat_type": "p2p"},
    )
    await runner._handle_inbound(fs_msg)
    assert fs_msg.session_key == COMPANION_SESSION_KEY

    # 3. Web message -> also converges to companion:main!
    web_msg = InboundMessage(
        channel="web", sender_id="web", chat_id="web", content="From Web", actor=owner
    )
    await runner.process_message(web_msg)
    assert web_msg.session_key == COMPANION_SESSION_KEY

    assert [call.kwargs["source"] for call in sync.call_args_list] == ["weixin", "feishu", "web"]

    # All 3 channels + initial proactive message live in the exact same session store.
    history = mgr.get_history(pid, session_key=COMPANION_SESSION_KEY)
    contents = [m["content"] for m in history]
    assert "Time to study!" in contents
    assert "From WX" in contents
    assert "Reply to Weixin" in contents
    assert "From FS" in contents
    assert "Reply to Feishu" in contents
    assert "From Web" in contents
    assert "Reply to Web" in contents

    # Replied telemetry recorded with source=weixin and within_24h=True.
    replied = read_companion_events(pid, event_name="companion.proactive.replied")
    assert len(replied) == 1
    assert replied[0]["message_id"] == pro.message_id
    assert replied[0]["source"] == "weixin"
    assert isinstance(replied[0]["latency_seconds"], (int, float))

    metrics = summarize_reply_metrics(pid)
    assert metrics["proactive_sent"] == 1
    assert metrics["replies_by_channel"]["weixin"] == 1


@pytest.mark.asyncio
async def test_reply_latency_marks_within_24h_accurately(partners_root, monkeypatch):
    mgr = PartnerManager()
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: mgr)
    mgr.save_config("comp-lat", PartnerConfig(name="Buddy", is_companion=True))

    svc = CompanionDeliveryService(retry_delays=())
    t0 = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    await svc.deliver_proactive_message("comp-lat", "Check-in 1", now=t0)
    svc.on_user_reply("comp-lat", source="feishu", replied_at=t0 + timedelta(hours=2))

    await svc.deliver_proactive_message("comp-lat", "Check-in 2", now=t0 + timedelta(days=1))
    svc.on_user_reply("comp-lat", source="web", replied_at=t0 + timedelta(days=2, hours=2))

    replied = read_companion_events("comp-lat", event_name="companion.proactive.replied")
    assert len(replied) == 2
    assert replied[0]["within_24h"] is True
    assert replied[0]["latency_seconds"] == 7200.0
    assert replied[1]["within_24h"] is False

    metrics = summarize_reply_metrics("comp-lat")
    assert metrics["proactive_sent"] == 2
    assert metrics["replied_within_24h"] == 1
    assert metrics["reply_rate_24h"] == 0.5


def test_companion_http_endpoints(partners_root, monkeypatch):
    mgr = PartnerManager()
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: mgr)
    monkeypatch.setattr(partners_router, "get_partner_manager", lambda: mgr)

    companion = get_or_create_companion(local_admin_user())
    pid, cfg = companion.partner_id, companion.config
    cfg.primary_channel = "weixin"
    cfg.channels = {
        "weixin": {"enabled": True, "token": "wx-tok"},
        "feishu": {"enabled": True, "app_id": "cli_1", "app_secret": "sec_1"},
    }
    cfg.channel_recipients = {"weixin": "wx-u1", "feishu": "ou_1"}
    cfg.disturbance_cap = 5
    mgr.save_config(pid, cfg)

    app = FastAPI()
    app.include_router(partners_router.router, prefix="/api/partners")
    client = TestClient(app)

    assert client.post(f"/api/partners/{pid}/links/code").status_code == 200

    # 1. Inspect channels
    resp = client.get(f"/api/partners/{pid}/companion/channels")
    assert resp.status_code == 200
    body = resp.json()
    assert body["primary_channel"] == "weixin"
    assert body["disturbance_cap"] == 5
    assert body["channels"]["weixin"]["bound"] is True
    assert body["channels"]["feishu"]["bound"] is True

    # 2. Switch primary channel & update cap
    resp = client.put(
        f"/api/partners/{pid}/companion/primary-channel",
        json={"primary_channel": "feishu", "disturbance_cap": 8},
    )
    assert resp.status_code == 200
    assert resp.json()["primary_channel"] == "feishu"
    assert resp.json()["disturbance_cap"] == 8

    # 3. Trigger test-delivery (channels not running -> falls back cleanly to Web unread)
    resp = client.post(
        f"/api/partners/{pid}/companion/test-delivery",
        json={"content": "Ping from test!"},
    )
    assert resp.status_code == 200
    delivery = resp.json()
    assert delivery["status"] == "failed_fallback_web"
    assert delivery["error_code"] == "channel_not_running"

    # 4. Unread endpoint returns 1 + has_delivery_failure
    resp = client.get("/api/partners/companion/unread")
    assert resp.status_code == 200
    unread = resp.json()
    assert unread["companion_id"] == pid
    assert unread["unread_count"] == 1
    assert unread["has_delivery_failure"] is True

    # 5. Delivery logs list the failed attempt
    resp = client.get(f"/api/partners/{pid}/companion/delivery-logs")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 1
    assert resp.json()["items"][0]["error_code"] == "channel_not_running"

    # 6. Mark read clears unread count
    resp = client.post(f"/api/partners/{pid}/companion/read", json={"source": "web"})
    assert resp.status_code == 200
    assert resp.json()["unread_count"] == 0
    assert resp.json()["cleared_count"] == 1

    # 7. Unbind feishu auto-falls back primary_channel to weixin
    resp = client.delete(f"/api/partners/{pid}/companion/channels/feishu")
    assert resp.status_code == 200
    assert resp.json()["primary_channel"] == "weixin"
    assert resp.json()["channels"]["feishu"]["bound"] is False


def test_admin_cannot_subscribe_to_another_owners_companion(partners_root, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    from deeptutor.api.routers import auth
    from deeptutor.multi_user import identity, paths
    from deeptutor.services.partners.interaction import actor_for_account

    monkeypatch.setattr(auth, "AUTH_ENABLED", False)
    mgr = PartnerManager()
    monkeypatch.setattr(partners_router, "get_partner_manager", lambda: mgr)
    identity.save_user("root", "dummy", "admin")
    owner = actor_for_account(identity.save_user("alice", "dummy", "user")["id"])
    with paths.user_context(owner):
        companion = get_or_create_companion(owner)
    pid, cfg = companion.partner_id, companion.config
    cfg.is_companion = False
    cfg.soul_origin = {"type": "companion", "id": "classmate"}
    mgr.save_config(pid, cfg)
    app = FastAPI()
    app.include_router(partners_router.router, prefix="/api/partners")
    app.include_router(partners_router.ws_router, prefix="/ws/partners")
    with TestClient(app) as client:
        for path in ("links/code", "chat", "chat/execute-stream", "companion/read"):
            response = client.post(f"/api/partners/{pid}/{path}", json={"content": "hello"})
            assert response.status_code == 404
        assert client.get(f"/api/partners/{pid}/history").status_code == 404
        unread = "/api/partners/companion/unread"
        assert client.get(unread).json()["companion_id"] is None
        assert client.get(unread, params={"partner_id": pid}).status_code == 404
        assert client.get(f"{unread}/stream", params={"partner_id": pid}).status_code == 404
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(f"/ws/partners/{pid}"):
                pytest.fail("a different account was admitted to a private session")
        assert exc.value.code == 4404
        assert mgr.get_partner(pid) is None


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "channels/weixin/qr"),
        ("GET", "channels/weixin/qr/session"),
        ("POST", "channel-onboarding/start"),
        ("GET", "channel-onboarding/session"),
        ("DELETE", "channel-onboarding/session"),
        ("POST", "channel-onboarding/session/apply"),
    ],
)
def test_only_owner_can_manage_companion_qr_session(partners_root, monkeypatch, method, path):
    from types import SimpleNamespace

    from deeptutor.multi_user import identity, paths
    from deeptutor.services.partners import weixin_onboarding
    from deeptutor.services.partners.interaction import actor_for_account

    async def qr_response(*args):
        return {"status": "ok"}

    monkeypatch.setattr(weixin_onboarding, "start_login", qr_response)
    monkeypatch.setattr(weixin_onboarding, "poll_login", qr_response)
    onboarding = SimpleNamespace(
        start=qr_response, status=qr_response, cancel=qr_response, apply=qr_response
    )
    monkeypatch.setattr(partners_router, "get_channel_onboarding_manager", lambda: onboarding)
    identity.save_user("root", "dummy", "admin")
    owner = actor_for_account(identity.save_user("alice", "dummy", "user")["id"])
    with paths.user_context(owner):
        pid = get_or_create_companion(owner).partner_id

    app = FastAPI()
    app.include_router(partners_router.router, prefix="/api/partners")
    url = f"/api/partners/{pid}/{path}"
    body = {"channel": "feishu"} if path == "channel-onboarding/start" else None
    with TestClient(app) as client:
        with paths.user_context(owner):
            assert client.request(method, url, json=body).status_code == 200
        with paths.user_context(paths.local_admin_user()):
            assert client.request(method, url, json=body).status_code == 404
