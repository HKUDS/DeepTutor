"""Unit tests for Companion PartnerConfig fields, recipient capture, onboarding & unbinding."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from deeptutor.core.stream import StreamEventType
from deeptutor.multi_user import identity, paths
from deeptutor.multi_user.paths import local_admin_user
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels.feishu import FeishuChannel, FeishuConfig
from deeptutor.partners.channels.weixin import WeixinChannel, WeixinConfig
from deeptutor.partners.channels.weixin_qr import QrOutcome
from deeptutor.services.companion.identities import get_or_create_companion
from deeptutor.services.partners import weixin_onboarding
from deeptutor.services.partners.channel_onboarding import (
    ChannelOnboardingError,
    ChannelOnboardingManager,
)
from deeptutor.services.partners.companion_delivery import CompanionDeliveryService
from deeptutor.services.partners.companion_telemetry import read_companion_events
from deeptutor.services.partners.interaction import actor_for_account
from deeptutor.services.partners.links import issue_link_code, linked_user_id, redeem_link_code
from deeptutor.services.partners.manager import PartnerConfig, PartnerInstance, PartnerManager
from deeptutor.services.partners.runtime import PartnerRunner
from tests.services.partners.scripts import event
from tests.services.partners.test_weixin_onboarding import _stub_exchange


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


async def _scan_weixin(monkeypatch, pid, sender):
    outcome = QrOutcome(status="confirmed", token="wx-token", user_id=sender, bot_id="bot-1")
    _stub_exchange(monkeypatch, outcomes=[outcome])
    started = await weixin_onboarding.start_login(pid)
    return await weixin_onboarding.poll_login(pid, started["session_id"])


@pytest.mark.asyncio
async def test_weixin_scan_enables_private_chat_and_delivery_without_link(
    partners_root, monkeypatch, fake_orchestrator
):
    mgr = _patch_manager(monkeypatch)
    pid = get_or_create_companion(local_admin_user()).partner_id
    sender = "wx-scanner"
    assert (await _scan_weixin(monkeypatch, pid, sender))["status"] == "confirmed"
    cfg = mgr.load_config(pid)
    bus = MessageBus()
    wx = WeixinChannel(cfg.channels["weixin"], bus)
    wx.partner_id = pid
    wx._client = object()
    wx._token = wx.config.token
    wx._state_dir = partners_root
    wx._get_typing_ticket = AsyncMock(return_value="")
    wx._send_text = AsyncMock()
    await wx._process_message(
        {
            "message_id": "wx-first",
            "from_user_id": sender,
            "context_token": "wx-ctx",
            "item_list": [{"type": 1, "text_item": {"text": "你好"}}],
        }
    )
    await _assert_private_exchange(mgr, pid, cfg, bus, wx, sender, fake_orchestrator)
    wx._send_text.assert_awaited_once_with(sender, "复习提醒", "wx-ctx")


async def _assert_private_exchange(mgr, pid, cfg, bus, channel, sender, fake_orchestrator):
    fake_orchestrator.script = [
        event(StreamEventType.RESULT, source="partner", metadata={"response": "你好呀"})
    ]
    mgr._partners[pid] = PartnerInstance(
        partner_id=pid,
        config=cfg,
        channel_manager=SimpleNamespace(channels={channel.name: channel}),
    )
    runner = PartnerRunner(pid, cfg, bus)
    await runner._handle_inbound(bus.inbound.get_nowait())
    replies = [bus.outbound.get_nowait() for _ in range(bus.outbound_size)]
    final = [m for m in replies if not m.metadata.get("_thinking_notice") and m.content]
    assert [(m.chat_id, m.content) for m in final] == [(sender, "你好呀")]
    assert linked_user_id(pid, channel.name, sender) == cfg.owner_id
    result = await CompanionDeliveryService(retry_delays=()).deliver_proactive_message(
        pid, "复习提醒"
    )
    assert result.im_delivered and result.channel == channel.name


@pytest.mark.asyncio
async def test_weixin_onboarding_persists_user_id_and_auto_sets_primary(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    pid = get_or_create_companion(local_admin_user()).partner_id

    await weixin_onboarding._persist_token(
        pid,
        QrOutcome(
            status="confirmed",
            token="wx-bot-token",
            base_url="https://ilinkai.weixin.qq.com",
            user_id="ilink-user-888",
            bot_id="bot-1",
        ),
    )

    loaded = mgr.load_config(pid)
    assert loaded is not None
    assert loaded.primary_channel == "weixin"
    assert loaded.channel_recipients["weixin"] == "ilink-user-888"
    assert "recipient_id" not in loaded.channels["weixin"]
    assert loaded.recipient_id == "ilink-user-888"

    events = read_companion_events(pid, event_name="companion.im.bound")
    assert len(events) == 1
    assert events[0]["channel"] == "weixin"
    assert events[0]["auto_set_primary"] is True


async def _ready_feishu(pid, sender, **kwargs):
    responses = iter(
        [
            {"supported_auth_methods": ["client_secret"]},
            {"device_code": "code", "verification_uri_complete": "https://example.org/qr"},
            {"client_id": "cli_t", "client_secret": "sec_t", "user_info": {"open_id": sender}},
        ]
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=next(responses)))
    onboarding = ChannelOnboardingManager(
        client_factory=lambda: httpx.AsyncClient(transport=transport), **kwargs
    )
    started = await onboarding.start(pid, "feishu")
    session_id = started["session_id"]
    assert (await onboarding.status(pid, session_id))["status"] == "ready"
    return onboarding, session_id


async def _scan_feishu(mgr, pid, sender):
    onboarding, session_id = await _ready_feishu(pid, sender)
    return await onboarding.apply(pid, session_id, mgr)


@pytest.mark.asyncio
async def test_expired_scan_cannot_grant_access_on_apply(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    pid = get_or_create_companion(local_admin_user()).partner_id
    now = 0
    onboarding, session_id = await _ready_feishu(pid, "ou_late", now=lambda: now)
    now += 3600
    with pytest.raises(ChannelOnboardingError) as exc:
        await onboarding.apply(pid, session_id, mgr)
    assert exc.value.status_code == 409
    assert linked_user_id(pid, "feishu", "ou_late") is None
    assert mgr.load_config(pid).channels == {}


@pytest.mark.asyncio
async def test_feishu_scan_enables_private_chat_and_delivery_without_link(
    partners_root, monkeypatch, fake_orchestrator
):
    mgr = _patch_manager(monkeypatch)
    pid = get_or_create_companion(local_admin_user()).partner_id
    sender = "ou_scanner_123"
    result = await _scan_feishu(mgr, pid, sender)
    assert result["session"]["status"] == "applied"
    cfg = mgr.load_config(pid)
    bus = MessageBus()
    channel = FeishuChannel(FeishuConfig(**cfg.channels["feishu"]), bus)
    channel.partner_id = pid
    channel._client = object()
    channel._add_reaction = AsyncMock()
    channel._send_message_sync = Mock(return_value=True)
    await channel._on_message(_feishu_message(sender))
    await _assert_private_exchange(mgr, pid, cfg, bus, channel, sender, fake_orchestrator)
    assert channel._send_message_sync.call_args.args[:2] == ("open_id", sender)


@pytest.mark.asyncio
async def test_feishu_onboarding_apply_captures_open_id_and_unbind_falls_back(
    partners_root, monkeypatch
):
    mgr = _patch_manager(monkeypatch)
    pid = get_or_create_companion(local_admin_user()).partner_id
    assert (await _scan_weixin(monkeypatch, pid, "wx-u1"))["status"] == "confirmed"
    await _scan_feishu(mgr, pid, "ou_scanner_123")
    loaded = mgr.load_config(pid)
    assert loaded is not None
    # Primary was already weixin, so adding feishu must keep weixin as primary.
    assert loaded.primary_channel == "weixin"
    assert loaded.channel_recipients == {"weixin": "wx-u1", "feishu": "ou_scanner_123"}

    # Unbinding weixin automatically falls back primary_channel to feishu.
    svc = CompanionDeliveryService()
    res = await svc.unbind_channel(pid, "weixin")
    assert res["ok"] is True
    assert res["primary_channel"] == "feishu"
    assert res["channels"]["weixin"]["bound"] is False
    assert res["channels"]["feishu"]["bound"] is True
    assert linked_user_id(pid, "weixin", "wx-u1") is None
    assert linked_user_id(pid, "feishu", "ou_scanner_123") == loaded.owner_id

    # Unbinding feishu clears primary_channel to "" (web-only).
    res2 = await svc.unbind_channel(pid, "feishu")
    assert res2["primary_channel"] == ""
    assert linked_user_id(pid, "feishu", "ou_scanner_123") is None

    unbound_events = read_companion_events(pid, event_name="companion.im.unbound")
    assert len(unbound_events) == 2
    assert unbound_events[0]["next_primary_channel"] == "feishu"
    assert unbound_events[1]["next_primary_channel"] == ""


@pytest.mark.asyncio
async def test_rescan_replaces_only_the_scanned_account(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    owner = local_admin_user()
    pid = get_or_create_companion(owner).partner_id
    code = issue_link_code(pid, owner.id).code
    assert redeem_link_code(pid, code, channel="weixin", sender_id="manual") == owner.id
    assert (await _scan_weixin(monkeypatch, pid, "old"))["status"] == "confirmed"
    cfg = mgr.load_config(pid)
    cfg.channels["weixin"]["allow_from"] = ["old", "manual"]
    mgr.save_config(pid, cfg)

    assert (await _scan_weixin(monkeypatch, pid, "new"))["status"] == "confirmed"
    assert "new" in mgr.load_config(pid).channels["weixin"]["allow_from"]
    assert linked_user_id(pid, "weixin", "old") is None
    assert linked_user_id(pid, "weixin", "new") == owner.id
    assert linked_user_id(pid, "weixin", "manual") == owner.id
    await CompanionDeliveryService().unbind_channel(pid, "weixin")
    assert linked_user_id(pid, "weixin", "new") is None
    assert linked_user_id(pid, "weixin", "manual") == owner.id


@pytest.mark.asyncio
async def test_scan_requires_owner_and_provider_identity(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    identity.save_user("root", "dummy", "admin")
    alice = actor_for_account(identity.save_user("alice", "dummy", "user")["id"])
    with paths.user_context(alice):
        pid = get_or_create_companion(alice).partner_id
        assert (await _scan_weixin(monkeypatch, pid, ""))["status"] == "error"
        assert mgr.load_config(pid).channels == {}
        await _scan_feishu(mgr, pid, "ou_alice")
        assert linked_user_id(pid, "feishu", "ou_alice") == alice.id
    with pytest.raises(ChannelOnboardingError) as exc:
        await _scan_feishu(mgr, pid, "ou_other")
    assert exc.value.status_code == 403
    assert mgr.load_config(pid).channel_recipients == {"feishu": "ou_alice"}
    assert linked_user_id(pid, "feishu", "ou_other") is None


@pytest.mark.asyncio
async def test_failed_link_write_keeps_previous_channel(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    pid = get_or_create_companion(local_admin_user()).partner_id
    await _scan_feishu(mgr, pid, "ou_first")
    cfg = mgr.load_config(pid)
    monkeypatch.setattr(mgr, "get_partner", lambda _: SimpleNamespace(config=cfg))

    def fail_write(*args):
        raise OSError("disk full")

    monkeypatch.setattr("deeptutor.services.partners.links.atomic_write_json", fail_write)
    with pytest.raises(ChannelOnboardingError):
        await _scan_feishu(mgr, pid, "ou_next")
    assert (
        cfg.channel_recipients == mgr.load_config(pid).channel_recipients == {"feishu": "ou_first"}
    )
    assert linked_user_id(pid, "feishu", "ou_first") == cfg.owner_id
    assert linked_user_id(pid, "feishu", "ou_next") is None
    assert len(read_companion_events(pid, event_name="companion.im.bound")) == 1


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

    await channel._on_message(_feishu_message("ou_captured_777"))

    loaded = mgr.load_config("comp-fs")
    assert loaded is not None
    assert loaded.channel_recipients.get("feishu") == "ou_captured_777"
    assert linked_user_id("comp-fs", "feishu", "ou_captured_777") is None


def _feishu_message(sender):
    return SimpleNamespace(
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
                sender_id=SimpleNamespace(open_id=sender),
            ),
        )
    )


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
    companion = get_or_create_companion(local_admin_user())
    pid, cfg = companion.partner_id, companion.config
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

    result = await _scan_feishu(mgr, pid, "ou_t")
    assert result["session"]["status"] == "applied"
    assert reloaded == [pid]
    loaded = mgr.load_config(pid)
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
