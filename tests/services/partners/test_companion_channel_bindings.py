"""Unit tests for Companion PartnerConfig fields, recipient capture, onboarding & unbinding."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels.feishu import FeishuChannel, FeishuConfig
from deeptutor.partners.channels.weixin import WeixinChannel, WeixinConfig
from deeptutor.partners.channels.weixin_qr import QrOutcome
from deeptutor.services.partners import weixin_onboarding
from deeptutor.services.partners.channel_onboarding import (
    ChannelOnboardingManager,
    OnboardingSession,
)
from deeptutor.services.partners.companion_delivery import CompanionDeliveryService
from deeptutor.services.partners.companion_telemetry import read_companion_events
from deeptutor.services.partners.manager import PartnerConfig, PartnerInstance, PartnerManager


def _patch_manager(monkeypatch) -> PartnerManager:
    mgr = PartnerManager()
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: mgr)
    return mgr


def test_partner_config_companion_fields_and_recipient_compat_round_trip(partners_root):
    mgr = PartnerManager()
    cfg = PartnerConfig(
        name="My Companion",
        is_companion=True,
        primary_channel="weixin",
        channel_recipients={"weixin": "ilink-u1", "feishu": "ou_feishu1"},
        disturbance_cap=7,
    )
    assert cfg.recipient_id == "ilink-u1"

    # Switching primary_channel changes compatibility recipient_id without losing weixin recipient.
    cfg.primary_channel = "feishu"
    assert cfg.recipient_id == "ou_feishu1"
    cfg.recipient_id = "ou_feishu2"
    assert cfg.channel_recipients == {"weixin": "ilink-u1", "feishu": "ou_feishu2"}

    mgr.save_config("comp-cfg", cfg)
    loaded = mgr.load_config("comp-cfg")
    assert loaded is not None
    assert loaded.is_companion is True
    assert loaded.primary_channel == "feishu"
    assert loaded.channel_recipients == {"weixin": "ilink-u1", "feishu": "ou_feishu2"}
    assert loaded.disturbance_cap == 7
    assert loaded.recipient_id == "ou_feishu2"

    merged = mgr.merge_config("comp-cfg", {"primary_channel": "weixin", "disturbance_cap": 3})
    assert merged.primary_channel == "weixin"
    assert merged.disturbance_cap == 3
    assert merged.recipient_id == "ilink-u1"


@pytest.mark.asyncio
async def test_weixin_onboarding_persists_user_id_and_auto_sets_primary(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    mgr.save_config("comp-wx", PartnerConfig(name="Buddy", is_companion=True))

    await weixin_onboarding._persist_token(
        "comp-wx",
        QrOutcome(
            status="confirmed",
            token="wx-bot-token",
            base_url="https://ilinkai.weixin.qq.com",
            user_id="ilink-user-888",
            bot_id="bot-1",
        ),
    )

    loaded = mgr.load_config("comp-wx")
    assert loaded is not None
    assert loaded.primary_channel == "weixin"
    assert loaded.channel_recipients["weixin"] == "ilink-user-888"
    assert "recipient_id" not in loaded.channels["weixin"]
    assert loaded.recipient_id == "ilink-user-888"

    events = read_companion_events("comp-wx", event_name="companion.im.bound")
    assert len(events) == 1
    assert events[0]["channel"] == "weixin"
    assert events[0]["auto_set_primary"] is True


@pytest.mark.asyncio
async def test_feishu_onboarding_apply_captures_open_id_and_unbind_falls_back(
    partners_root, monkeypatch
):
    mgr = _patch_manager(monkeypatch)
    mgr.save_config(
        "comp-dual",
        PartnerConfig(
            name="Buddy",
            is_companion=True,
            primary_channel="weixin",
            channels={"weixin": {"enabled": True, "token": "wx-tok"}},
            channel_recipients={"weixin": "wx-u1"},
        ),
    )

    onboarding = ChannelOnboardingManager()
    session = OnboardingSession(
        session_id="sess-feishu-1",
        partner_id="comp-dual",
        channel="feishu",
        feishu_domain="feishu",
        status="ready",
        qr_payload="https://open.feishu.cn/qr",
        fallback_url="https://open.feishu.cn/app",
        poll_interval_seconds=2.0,
        deadline_monotonic=999999.0,
        expires_at=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
        credentials={
            "app_id": "cli_abc",
            "app_secret": "sec_abc",
            "open_id": "ou_scanner_123",
        },
    )
    onboarding._sessions[session.session_id] = session

    await onboarding.apply("comp-dual", session.session_id, mgr)
    loaded = mgr.load_config("comp-dual")
    assert loaded is not None
    # Primary was already weixin, so adding feishu must keep weixin as primary.
    assert loaded.primary_channel == "weixin"
    assert loaded.channel_recipients == {"weixin": "wx-u1", "feishu": "ou_scanner_123"}

    # Unbinding weixin automatically falls back primary_channel to feishu.
    svc = CompanionDeliveryService()
    res = await svc.unbind_channel("comp-dual", "weixin")
    assert res["ok"] is True
    assert res["primary_channel"] == "feishu"
    assert res["channels"]["weixin"]["bound"] is False
    assert res["channels"]["feishu"]["bound"] is True

    # Unbinding feishu clears primary_channel to "" (web-only).
    res2 = await svc.unbind_channel("comp-dual", "feishu")
    assert res2["primary_channel"] == ""

    unbound_events = read_companion_events("comp-dual", event_name="companion.im.unbound")
    assert len(unbound_events) == 2
    assert unbound_events[0]["next_primary_channel"] == "feishu"
    assert unbound_events[1]["next_primary_channel"] == ""


@pytest.mark.asyncio
async def test_feishu_p2p_inbound_backfills_missing_recipient(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    mgr.save_config(
        "comp-fs",
        PartnerConfig(
            name="Buddy",
            is_companion=True,
            channels={"feishu": {"enabled": True, "app_id": "cli_1", "app_secret": "sec_1"}},
        ),
    )
    bus = MessageBus()
    channel = FeishuChannel(
        FeishuConfig(enabled=True, app_id="cli_1", app_secret="sec_1", allow_from=["*"]),
        bus,
    )
    channel.partner_id = "comp-fs"
    channel._add_reaction = lambda *a, **kw: _noop()

    event_data = SimpleNamespace(
        event=SimpleNamespace(
            message=SimpleNamespace(
                message_id="om_1",
                chat_id="oc_p2p",
                chat_type="p2p",
                message_type="text",
                content='{"text": "hi companion"}',
                mentions=[],
            ),
            sender=SimpleNamespace(
                sender_type="user",
                sender_id=SimpleNamespace(open_id="ou_captured_777"),
            ),
        )
    )
    await channel._on_message(event_data)

    loaded = mgr.load_config("comp-fs")
    assert loaded is not None
    assert loaded.channel_recipients.get("feishu") == "ou_captured_777"


async def _noop() -> None:
    return None


def test_channel_binding_summary_reports_weixin_proactive_readiness(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    cfg = PartnerConfig(
        name="Buddy",
        is_companion=True,
        primary_channel="weixin",
        channels={"weixin": {"enabled": True, "token": "tok-1"}},
        channel_recipients={"weixin": "wx-u1"},
    )
    mgr.save_config("comp-ready", cfg)
    wx = WeixinChannel(WeixinConfig(enabled=True, token="tok-1"), MessageBus())
    wx._running = True
    inst = PartnerInstance(
        partner_id="comp-ready",
        config=cfg,
        channel_manager=SimpleNamespace(channels={"weixin": wx}),
    )
    mgr._partners["comp-ready"] = inst

    svc = CompanionDeliveryService()
    summary_before = svc.get_channel_binding_summary("comp-ready")
    assert summary_before["channels"]["weixin"]["bound"] is True
    assert summary_before["channels"]["weixin"]["proactive_ready"] is False
    assert summary_before["channels"]["weixin"]["needs_activation_message"] is True

    wx._context_tokens["wx-u1"] = "ctx-token-abc"
    summary_after = svc.get_channel_binding_summary("comp-ready")
    assert summary_after["channels"]["weixin"]["proactive_ready"] is True
    assert summary_after["channels"]["weixin"]["needs_activation_message"] is False


@pytest.mark.asyncio
async def test_feishu_onboarding_apply_survives_telemetry_failure(partners_root, monkeypatch):
    """A failing companion.im.bound event must not abort apply after the config is saved."""
    mgr = _patch_manager(monkeypatch)
    cfg = PartnerConfig(name="Buddy", is_companion=True)
    mgr.save_config("comp-tele", cfg)
    monkeypatch.setattr(mgr, "get_partner", lambda pid: SimpleNamespace(config=cfg))
    reloaded: list[str] = []

    async def _reload(pid: str) -> None:
        reloaded.append(pid)

    monkeypatch.setattr(mgr, "reload_channels", _reload)

    def _boom(*args, **kwargs):
        raise RuntimeError("telemetry disk full")

    monkeypatch.setattr(
        "deeptutor.services.partners.companion_telemetry.record_companion_event", _boom
    )

    onboarding = ChannelOnboardingManager()
    session = OnboardingSession(
        session_id="sess-feishu-tele",
        partner_id="comp-tele",
        channel="feishu",
        feishu_domain="feishu",
        status="ready",
        qr_payload="https://open.feishu.cn/qr",
        fallback_url="https://open.feishu.cn/app",
        poll_interval_seconds=2.0,
        deadline_monotonic=999999.0,
        expires_at=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
        credentials={"app_id": "cli_t", "app_secret": "sec_t", "open_id": "ou_t"},
    )
    onboarding._sessions[session.session_id] = session

    result = await onboarding.apply("comp-tele", session.session_id, mgr)

    assert result["session"]["status"] == "applied"
    assert session.status == "applied"
    assert reloaded == ["comp-tele"]
    loaded = mgr.load_config("comp-tele")
    assert loaded is not None
    assert loaded.channels["feishu"]["app_id"] == "cli_t"


def test_identity_card_exposes_is_companion_and_feishu_error_state(partners_root, monkeypatch):
    from deeptutor.multi_user.partner_access import identity_card

    card = identity_card(
        {
            "partner_id": "comp-1",
            "name": "Buddy",
            "is_companion": True,
            "channels": {"weixin": {"token": "secret"}},
        }
    )
    assert card["is_companion"] is True
    assert "channels" not in card

    mgr = _patch_manager(monkeypatch)
    cfg = PartnerConfig(
        name="Buddy",
        is_companion=True,
        primary_channel="feishu",
        channels={"feishu": {"enabled": True, "app_id": "bad_id", "app_secret": "sec"}},
        channel_recipients={"feishu": "ou_1"},
    )
    mgr.save_config("comp-err", cfg)
    broken_ch = SimpleNamespace(
        is_running=True,
        setup_state={"status": "error", "message": "app_id is invalid"},
    )
    fake_cm = SimpleNamespace(
        channels={"feishu": broken_ch},
        get_status=lambda: {
            "feishu": {"enabled": True, "running": False, "setup": broken_ch.setup_state}
        },
    )
    monkeypatch.setattr(
        mgr,
        "get_partner",
        lambda pid: (
            SimpleNamespace(config=cfg, channel_manager=fake_cm) if pid == "comp-err" else None
        ),
    )
    svc = CompanionDeliveryService()
    summary = svc.get_channel_binding_summary("comp-err")
    assert summary["channels"]["feishu"]["connection_status"] == "error"
    assert summary["channels"]["feishu"]["error_message"] == "app_id is invalid"
    assert summary["channels"]["feishu"]["running"] is False
    assert summary["channels"]["feishu"]["proactive_ready"] is False
    assert summary["channels"]["feishu"]["needs_activation_message"] is False


def test_patch_validation_rejects_invalid_primary_channel_and_non_companion_qr(
    partners_root, monkeypatch
):
    from fastapi import HTTPException

    from deeptutor.api.routers.partners import UpdatePartnerRequest, _apply_update

    cfg = PartnerConfig(name="Buddy", is_companion=True)
    with pytest.raises(HTTPException) as exc_info:
        _apply_update(cfg, UpdatePartnerRequest(primary_channel="telegram"))
    assert exc_info.value.status_code == 422

    with pytest.raises(HTTPException) as exc_info2:
        _apply_update(cfg, UpdatePartnerRequest(channel_recipients={"feishu": "*"}))
    assert exc_info2.value.status_code == 422
