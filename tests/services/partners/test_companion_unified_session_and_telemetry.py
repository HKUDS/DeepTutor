"""Unit tests for Companion unified session routing, reply telemetry, and HTTP/SSE APIs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import partners as partners_router
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.partners.bus.queue import MessageBus
from tests.services.partners.scripts import finish
from deeptutor.services.partners.companion_delivery import (
    COMPANION_SESSION_KEY,
    CompanionDeliveryService,
)
from deeptutor.services.partners.companion_telemetry import (
    read_companion_events,
    summarize_reply_metrics,
)
from deeptutor.services.partners.manager import PartnerConfig, PartnerManager
from deeptutor.services.partners.runtime import PartnerRunner


@pytest.mark.asyncio
async def test_web_weixin_and_feishu_converge_to_single_companion_session(
    partners_root, fake_orchestrator, monkeypatch
):
    mgr = PartnerManager()
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: mgr)
    cfg = PartnerConfig(
        name="Study Buddy",
        is_companion=True,
        primary_channel="weixin",
        channel_recipients={"weixin": "wx-u1", "feishu": "ou_1"},
    )
    mgr.save_config("comp-uni", cfg)

    fake_orchestrator.scripts = [
        finish("Reply to Weixin"),
        finish("Reply to Feishu"),
        finish("Reply to Web"),
    ]

    bus = MessageBus()
    runner = PartnerRunner("comp-uni", cfg, bus)

    # First deliver a proactive message so unread=1 and pending_reply=[msg_id].
    svc = CompanionDeliveryService(retry_delays=())
    t0 = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    pro = await svc.deliver_proactive_message("comp-uni", "Time to study!", now=t0)
    assert svc.get_unread_state("comp-uni")["unread_count"] == 1

    # 1. Weixin inbound message -> converges to companion:main and clears Web unread!
    wx_msg = InboundMessage(channel="weixin", sender_id="wx-u1", chat_id="wx-u1", content="From WX")
    await runner._handle_inbound(wx_msg)
    assert wx_msg.session_key == COMPANION_SESSION_KEY
    assert svc.get_unread_state("comp-uni")["unread_count"] == 0

    # 2. Feishu inbound message -> also converges to companion:main!
    fs_msg = InboundMessage(channel="feishu", sender_id="ou_1", chat_id="ou_1", content="From FS")
    await runner._handle_inbound(fs_msg)
    assert fs_msg.session_key == COMPANION_SESSION_KEY

    # 3. Web message -> also converges to companion:main!
    web_msg = InboundMessage(channel="web", sender_id="web", chat_id="web", content="From Web")
    await runner.process_message(web_msg)
    assert web_msg.session_key == COMPANION_SESSION_KEY

    # All 3 channels + initial proactive message live in the exact same session store.
    history = mgr.get_history("comp-uni", session_key=COMPANION_SESSION_KEY)
    contents = [m["content"] for m in history]
    assert "Time to study!" in contents
    assert "From WX" in contents
    assert "Reply to Weixin" in contents
    assert "From FS" in contents
    assert "Reply to Feishu" in contents
    assert "From Web" in contents
    assert "Reply to Web" in contents

    # Replied telemetry recorded with source=weixin and within_24h=True.
    replied = read_companion_events("comp-uni", event_name="companion.proactive.replied")
    assert len(replied) == 1
    assert replied[0]["message_id"] == pro.message_id
    assert replied[0]["source"] == "weixin"
    assert isinstance(replied[0]["latency_seconds"], (int, float))

    metrics = summarize_reply_metrics("comp-uni")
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

    cfg = PartnerConfig(
        name="My Companion",
        is_companion=True,
        primary_channel="weixin",
        channels={
            "weixin": {"enabled": True, "token": "wx-tok"},
            "feishu": {"enabled": True, "app_id": "cli_1", "app_secret": "sec_1"},
        },
        channel_recipients={"weixin": "wx-u1", "feishu": "ou_1"},
        disturbance_cap=5,
    )
    mgr.save_config("my-companion", cfg)

    app = FastAPI()
    app.include_router(partners_router.router, prefix="/api/partners")
    client = TestClient(app)

    # 1. Inspect channels
    resp = client.get("/api/partners/my-companion/companion/channels")
    assert resp.status_code == 200
    body = resp.json()
    assert body["primary_channel"] == "weixin"
    assert body["disturbance_cap"] == 5
    assert body["channels"]["weixin"]["bound"] is True
    assert body["channels"]["feishu"]["bound"] is True

    # 2. Switch primary channel & update cap
    resp = client.put(
        "/api/partners/my-companion/companion/primary-channel",
        json={"primary_channel": "feishu", "disturbance_cap": 8},
    )
    assert resp.status_code == 200
    assert resp.json()["primary_channel"] == "feishu"
    assert resp.json()["disturbance_cap"] == 8

    # 3. Trigger test-delivery (channels not running -> falls back cleanly to Web unread)
    resp = client.post(
        "/api/partners/my-companion/companion/test-delivery",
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
    assert unread["companion_id"] == "my-companion"
    assert unread["unread_count"] == 1
    assert unread["has_delivery_failure"] is True

    # 5. Delivery logs list the failed attempt
    resp = client.get("/api/partners/my-companion/companion/delivery-logs")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 1
    assert resp.json()["items"][0]["error_code"] == "channel_not_running"

    # 6. Mark read clears unread count
    resp = client.post("/api/partners/my-companion/companion/read", json={"source": "web"})
    assert resp.status_code == 200
    assert resp.json()["unread_count"] == 0
    assert resp.json()["cleared_count"] == 1

    # 7. Unbind feishu auto-falls back primary_channel to weixin
    resp = client.delete("/api/partners/my-companion/companion/channels/feishu")
    assert resp.status_code == 200
    assert resp.json()["primary_channel"] == "weixin"
    assert resp.json()["channels"]["feishu"]["bound"] is False
