"""Unit tests for Companion proactive IM delivery, primary-channel routing, retries & fallback."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from deeptutor.multi_user import identity
from deeptutor.multi_user.paths import local_admin_user
from deeptutor.partners.bus.events import OutboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels.base import ChannelDeliveryError
from deeptutor.partners.channels.feishu import FeishuChannel, FeishuConfig
from deeptutor.partners.channels.weixin import WeixinChannel, WeixinConfig
from deeptutor.services.companion.identities import get_or_create_companion
from deeptutor.services.partners.companion_delivery import (
    COMPANION_SESSION_KEY,
    CompanionDeliveryService,
    send_via_primary_channel,
)
from deeptutor.services.partners.companion_telemetry import read_companion_events
from deeptutor.services.partners.links import (
    issue_link_code,
    link_key,
    redeem_link_code,
    remove_link,
)
from deeptutor.services.partners.manager import PartnerInstance, PartnerManager


class _FakeChannel:
    def __init__(self, name: str, *, outcomes: list[Exception | None] | None = None) -> None:
        self.name = name
        self.is_running = True
        self.sent: list[OutboundMessage] = []
        self._outcomes = list(outcomes or [])

    async def send(self, msg: OutboundMessage) -> None:
        self.sent.append(msg)
        if self._outcomes:
            outcome = self._outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome


def _setup_companion(
    monkeypatch,
    *,
    primary_channel: str = "",
    channels: dict | None = None,
    channel_recipients: dict[str, str] | None = None,
    live_channels: dict[str, object] | None = None,
    link_recipients: bool = True,
) -> tuple[PartnerManager, PartnerInstance]:
    mgr = PartnerManager()
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: mgr)
    companion = get_or_create_companion(local_admin_user())
    partner_id, cfg = companion.partner_id, companion.config
    cfg.primary_channel = primary_channel
    cfg.channels = channels or {}
    cfg.channel_recipients = channel_recipients or {}
    mgr.save_config(partner_id, cfg)
    if link_recipients:
        for channel, recipient in cfg.channel_recipients.items():
            code = issue_link_code(partner_id, cfg.owner_id).code
            linked = redeem_link_code(partner_id, code, channel=channel, sender_id=recipient)
            assert linked == cfg.owner_id
    inst = PartnerInstance(
        partner_id=partner_id,
        config=cfg,
        channel_manager=SimpleNamespace(channels=live_channels or {}),
    )
    mgr._partners[partner_id] = inst
    return mgr, inst


@pytest.mark.asyncio
async def test_web_only_when_no_im_bound(partners_root, monkeypatch):
    mgr, inst = _setup_companion(monkeypatch, primary_channel="")
    queue = inst.activity_feed.subscribe(None)

    svc = CompanionDeliveryService(retry_delays=())
    res = await svc.deliver_proactive_message(inst.partner_id, "Web only hello")
    assert res.ok is True
    assert res.status == "web_only"
    assert res.channel == "web"
    assert res.im_delivered is False

    frame = queue.get_nowait()
    assert frame["type"] == "proactive"
    assert frame["content"] == "Web only hello"
    assert svc.get_unread_state(inst.partner_id)["unread_count"] == 1


@pytest.mark.asyncio
async def test_dual_bound_sends_only_to_primary_and_switches_cleanly(partners_root, monkeypatch):
    wx = _FakeChannel("weixin")
    fs = _FakeChannel("feishu")
    mgr, inst = _setup_companion(
        monkeypatch,
        primary_channel="weixin",
        channels={
            "weixin": {"enabled": True, "token": "wx-tok"},
            "feishu": {"enabled": True, "app_id": "cli_x", "app_secret": "sec_x"},
        },
        channel_recipients={"weixin": "ilink-u1", "feishu": "ou_123456"},
        live_channels={"weixin": wx, "feishu": fs},
    )

    svc = CompanionDeliveryService(retry_delays=())
    res1 = await svc.deliver_proactive_message(inst.partner_id, "Evening review at 8pm!")
    assert res1.ok is True
    assert res1.status == "delivered"
    assert res1.channel == "weixin"
    assert res1.im_delivered is True
    assert len(wx.sent) == 1
    assert wx.sent[0].chat_id == "ilink-u1"
    assert wx.sent[0].metadata["_strict_delivery"] is True
    assert len(fs.sent) == 0

    # History merges final delivery status onto metadata.delivery without rewriting JSONL.
    history = mgr.get_history(inst.partner_id, session_key=COMPANION_SESSION_KEY)
    assert len(history) == 1
    assert history[0]["metadata"]["delivery"]["status"] == "delivered"
    assert history[0]["metadata"]["delivery"]["target_channel"] == "weixin"

    # Switch primary channel to feishu; next proactive message goes ONLY to feishu.
    svc.update_primary_channel_and_cap(inst.partner_id, primary_channel="feishu")
    res2 = await svc.deliver_proactive_message(inst.partner_id, "Morning check-in!")
    assert res2.status == "delivered"
    assert res2.channel == "feishu"
    assert len(wx.sent) == 1
    assert len(fs.sent) == 1
    assert fs.sent[0].chat_id == "ou_123456"


@pytest.mark.asyncio
@pytest.mark.parametrize("binding", ["unlinked", "another_user"])
async def test_im_requires_a_link_to_the_active_owner(partners_root, monkeypatch, binding):
    wx = _FakeChannel("weixin")
    mgr, inst = _setup_companion(
        monkeypatch,
        primary_channel="weixin",
        channels={"weixin": {"enabled": True, "token": "tok"}},
        channel_recipients={"weixin": "wx-1"},
        live_channels={"weixin": wx},
        link_recipients=False,
    )
    if binding != "unlinked":
        linked_id = identity.save_user("alice", "dummy", "user")["id"]
        code = issue_link_code(inst.partner_id, linked_id).code
        assert (
            redeem_link_code(inst.partner_id, code, channel="weixin", sender_id="wx-1") == linked_id
        )

    svc = CompanionDeliveryService(retry_delays=(0.0,))
    result = await svc.deliver_proactive_message(inst.partner_id, "Private reminder")
    assert result.ok and result.status == "failed_fallback_web"
    assert not result.im_delivered and not wx.sent
    assert result.retry_count == 0
    assert result.error_code == "recipient_not_linked"
    assert "/link" in (result.error_message or "")
    assert svc.get_unread_state(inst.partner_id)["unread_count"] == 1
    history = mgr.get_history(inst.partner_id, session_key=COMPANION_SESSION_KEY)
    assert [item["content"] for item in history] == ["Private reminder"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("unlink", "recipient_not_linked"),
        ("workspace", "owner_unavailable"),
        ("recipient", "channel_not_configured"),
    ],
)
async def test_im_retry_rechecks_owner_and_destination(partners_root, monkeypatch, change, error):
    class ChangeAfterFirstSend(_FakeChannel):
        async def send(self, msg: OutboundMessage) -> None:
            await super().send(msg)
            if len(self.sent) == 1:
                if change == "unlink":
                    assert remove_link(
                        inst.partner_id, local_admin_user().id, link_key("feishu", msg.chat_id)
                    )
                elif change == "workspace":
                    inst.config.workspace_id = "other"
                else:
                    inst.config.channel_recipients["feishu"] = "ou_2"
                raise httpx.ConnectTimeout("retryable timeout")

    fs = ChangeAfterFirstSend("feishu")
    _, inst = _setup_companion(
        monkeypatch,
        primary_channel="feishu",
        channels={"feishu": {"enabled": True, "app_id": "cli_1", "app_secret": "sec"}},
        channel_recipients={"feishu": "ou_1"},
        live_channels={"feishu": fs},
    )
    svc = CompanionDeliveryService(retry_delays=(0.0, 0.0))
    result = await svc.deliver_proactive_message(inst.partner_id, "Private reminder")
    assert result.status == "failed_fallback_web"
    assert result.error_code == error
    assert result.retry_count == 0
    assert len(fs.sent) == 1
    assert svc.get_unread_state(inst.partner_id)["unread_count"] == 1


@pytest.mark.asyncio
async def test_feishu_strict_delivery_failure_falls_back_to_web(partners_root, monkeypatch):
    bus = MessageBus()
    feishu = FeishuChannel(
        FeishuConfig(enabled=True, app_id="cli_1", app_secret="sec_1", allow_from=["ou_999"]),
        bus,
    )

    class _RejectedResponse:
        code = 230002
        msg = "bot not in chat"

        def success(self) -> bool:
            return False

        def get_log_id(self) -> str:
            return "log-1"

    feishu._client = SimpleNamespace(
        im=SimpleNamespace(
            v1=SimpleNamespace(message=SimpleNamespace(create=lambda req: _RejectedResponse()))
        )
    )

    mgr, inst = _setup_companion(
        monkeypatch,
        primary_channel="feishu",
        channels={"feishu": {"enabled": True, "app_id": "cli_1", "app_secret": "sec_1"}},
        channel_recipients={"feishu": "ou_999"},
        live_channels={"feishu": feishu},
    )

    svc = CompanionDeliveryService(retry_delays=(0.0, 0.0, 0.0))
    res = await svc.deliver_proactive_message(inst.partner_id, "Feishu test")
    assert res.ok is True
    assert res.status == "failed_fallback_web"
    assert res.im_delivered is False
    assert res.error_code == "feishu_api_rejected"
    assert res.retry_count == 0  # Non-retryable fast fail

    # Web retains message, unread count, and merged failed delivery status.
    unread = svc.get_unread_state(inst.partner_id)
    assert unread["unread_count"] == 1
    assert unread["has_delivery_failure"] is True

    history = mgr.get_history(inst.partner_id, session_key=COMPANION_SESSION_KEY)
    assert len(history) == 1
    assert history[0]["metadata"]["delivery"]["status"] == "failed"
    assert history[0]["metadata"]["delivery"]["error_code"] == "feishu_api_rejected"

    failed_events = read_companion_events(
        inst.partner_id, event_name="companion.proactive.delivery_failed"
    )
    assert len(failed_events) == 1
    assert failed_events[0]["error_code"] == "feishu_api_rejected"


@pytest.mark.asyncio
async def test_weixin_missing_context_token_fast_fails_without_retries(partners_root, monkeypatch):
    bus = MessageBus()
    weixin = WeixinChannel(WeixinConfig(enabled=True, token="tok-1", allow_from=["*"]), bus)
    weixin._client = object()  # initialized, but no context_token for recipient
    weixin._token = "tok-1"

    _, inst = _setup_companion(
        monkeypatch,
        primary_channel="weixin",
        channels={"weixin": {"enabled": True, "token": "tok-1"}},
        channel_recipients={"weixin": "wx-u1"},
        live_channels={"weixin": weixin},
    )

    svc = CompanionDeliveryService(retry_delays=(0.0, 0.0, 0.0))
    res = await svc.deliver_proactive_message(inst.partner_id, "Weixin push before greeting")
    assert res.ok is True
    assert res.status == "failed_fallback_web"
    assert res.error_code == "weixin_context_token_missing"
    assert res.retry_count == 0
    assert weixin.has_active_context_token("wx-u1") is False


@pytest.mark.asyncio
async def test_transient_network_timeout_retries_three_times_and_can_recover(
    partners_root, monkeypatch
):
    # Case 1: Feishu retries 3x on network_timeout (safe with dedup uuid) -> fallback to web
    flaky_fail = _FakeChannel(
        "feishu",
        outcomes=[
            httpx.ConnectTimeout("timeout-1"),
            httpx.ConnectTimeout("timeout-2"),
            httpx.ConnectTimeout("timeout-3"),
            httpx.ConnectTimeout("timeout-4"),
        ],
    )
    _, inst = _setup_companion(
        monkeypatch,
        primary_channel="feishu",
        channels={"feishu": {"enabled": True, "app_id": "cli_1", "app_secret": "sec"}},
        channel_recipients={"feishu": "ou_1"},
        live_channels={"feishu": flaky_fail},
    )
    svc = CompanionDeliveryService(retry_delays=(0.0, 0.0, 0.0))
    res_fail = await svc.deliver_proactive_message(inst.partner_id, "Will timeout")
    assert res_fail.status == "failed_fallback_web"
    assert res_fail.error_code == "network_timeout"
    assert res_fail.retry_count == 3
    assert len(flaky_fail.sent) == 4

    # Case 2: WeChat does NOT blindly retry ambiguous network_timeout (no server dedup id)
    wx_timeout = _FakeChannel("weixin", outcomes=[httpx.ConnectTimeout("wx-timeout")])
    _, inst = _setup_companion(
        monkeypatch,
        primary_channel="weixin",
        channels={"weixin": {"enabled": True, "token": "tok"}},
        channel_recipients={"weixin": "wx-u1"},
        live_channels={"weixin": wx_timeout},
    )
    res_wx = await svc.deliver_proactive_message(inst.partner_id, "No duplicate on timeout")
    assert res_wx.status == "failed_fallback_web"
    assert res_wx.error_code == "network_timeout"
    assert res_wx.retry_count == 0
    assert len(wx_timeout.sent) == 1

    # Case 3: WeChat DOES retry explicit 5xx and succeeds on retry #1
    flaky_ok = _FakeChannel(
        "weixin",
        outcomes=[
            ChannelDeliveryError(
                "provider_5xx", "503 unavailable", retryable=True, channel="weixin"
            ),
            None,
        ],
    )
    _, inst = _setup_companion(
        monkeypatch,
        primary_channel="weixin",
        channels={"weixin": {"enabled": True, "token": "tok"}},
        channel_recipients={"weixin": "wx-u1"},
        live_channels={"weixin": flaky_ok},
    )
    res_ok = await svc.deliver_proactive_message(inst.partner_id, "Recovers on retry")
    assert res_ok.status == "delivered"
    assert res_ok.im_delivered is True
    assert res_ok.retry_count == 1
    assert len(flaky_ok.sent) == 2


@pytest.mark.asyncio
async def test_idempotency_rolls_back_on_store_failure_and_tracks_in_progress(
    partners_root, monkeypatch
):
    mgr, inst = _setup_companion(monkeypatch, primary_channel="")
    svc = CompanionDeliveryService(retry_delays=(0.0,))

    # Simulate store.append crashing on the first attempt.
    real_store = mgr.session_store(inst.partner_id)
    original_append = real_store.append
    calls = {"n": 0}

    def _flaky_append(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        return original_append(*args, **kwargs)

    monkeypatch.setattr(real_store, "append", _flaky_append)

    r1 = await svc.deliver_proactive_message(inst.partner_id, "Hello", message_id="msg-retry-1")
    assert r1.ok is False
    assert r1.error_code == "unexpected_delivery_error"
    # Reservation was rolled back: unread is 0 and history is empty.
    assert svc.get_unread_state(inst.partner_id)["unread_count"] == 0

    # Retrying with the same message_id now succeeds and persists.
    r2 = await svc.deliver_proactive_message(inst.partner_id, "Hello", message_id="msg-retry-1")
    assert r2.ok is True
    assert r2.status == "web_only"
    assert svc.get_unread_state(inst.partner_id)["unread_count"] == 1
    history = mgr.get_history(inst.partner_id, session_key="companion:main")
    assert len(history) == 1


@pytest.mark.asyncio
async def test_unread_hub_isolates_subscribers_without_global_broadcast():
    from deeptutor.services.partners.companion_delivery import CompanionUnreadHub

    hub = CompanionUnreadHub()
    q_alice = hub.subscribe("alice", partner_id="comp-a")
    q_shared_a = hub.subscribe(None, partner_id="comp-a")
    q_shared_b = hub.subscribe(None, partner_id="comp-b")

    hub.publish(None, {"companion_id": "comp-a", "unread_count": 3}, partner_id="comp-a")

    assert q_shared_a.get_nowait()["unread_count"] == 3
    assert q_alice.empty()
    assert q_shared_b.empty()


@pytest.mark.asyncio
async def test_send_via_primary_channel_compat_avoids_duplicate_persistence(
    partners_root, monkeypatch
):
    wx = _FakeChannel("weixin")
    mgr, inst = _setup_companion(
        monkeypatch,
        primary_channel="weixin",
        channels={"weixin": {"enabled": True, "token": "tok"}},
        channel_recipients={"weixin": "wx-u1"},
        live_channels={"weixin": wx},
    )
    res = await send_via_primary_channel(
        inst.partner_id, "Already persisted text", already_persisted=True
    )
    assert res.status == "delivered"
    assert res.im_delivered is True
    assert len(wx.sent) == 1
    # Because already_persisted=True, CompanionDeliveryService did NOT append a second JSONL record.
    assert mgr.get_history(inst.partner_id, session_key=COMPANION_SESSION_KEY) == []


@pytest.mark.asyncio
async def test_recent_failures_auto_clear_on_recovery_and_support_dismiss(
    partners_root, monkeypatch
):
    wx = _FakeChannel(
        "weixin",
        outcomes=[
            ChannelDeliveryError(
                "weixin_context_token_missing", "missing token", retryable=False, channel="weixin"
            ),
            ChannelDeliveryError(
                "weixin_context_token_missing", "missing token", retryable=False, channel="weixin"
            ),
            None,
        ],
    )
    _, inst = _setup_companion(
        monkeypatch,
        primary_channel="weixin",
        channels={"weixin": {"enabled": True, "token": "tok"}},
        channel_recipients={"weixin": "wx-u1"},
        live_channels={"weixin": wx},
    )
    svc = CompanionDeliveryService(retry_delays=())

    # Two failures in a row -> deduplicated to 1 active alert for weixin.
    await svc.deliver_proactive_message(inst.partner_id, "Fail 1")
    await svc.deliver_proactive_message(inst.partner_id, "Fail 2")
    summary_failed = svc.get_channel_binding_summary(inst.partner_id)
    assert len(summary_failed["recent_failures"]) == 1
    assert len(summary_failed["recent_logs"]) == 2

    # Dismissing hides the active alert while preserving recent_logs.
    svc.dismiss_delivery_failures(inst.partner_id)
    summary_dismissed = svc.get_channel_binding_summary(inst.partner_id)
    assert summary_dismissed["recent_failures"] == []
    assert len(summary_dismissed["recent_logs"]) == 2

    # Subsequent successful delivery keeps recent_failures empty (channel recovered).
    await svc.deliver_proactive_message(inst.partner_id, "Recovered!")
    summary_recovered = svc.get_channel_binding_summary(inst.partner_id)
    assert summary_recovered["recent_failures"] == []
    assert summary_recovered["recent_logs"][0]["status"] == "delivered"


class _ProcessExit(BaseException):
    """Stands in for the process dying mid-delivery: not caught as ``Exception``."""


_T0 = datetime(2026, 12, 15, 4, 0, tzinfo=timezone.utc)


def _daily_counts(partner_id: str) -> dict[str, int]:
    from deeptutor.services.partners.companion_delivery import (
        _read_state,
        _state_path,
        resolve_companion_actor_id,
    )

    path = _state_path(partner_id, resolve_companion_actor_id(partner_id))
    return dict(_read_state(path)["daily_proactive_counts"])


@pytest.mark.asyncio
async def test_stale_retry_after_web_save_reuses_the_saved_message(partners_root, monkeypatch):
    mgr, inst = _setup_companion(monkeypatch, primary_channel="")
    svc = CompanionDeliveryService(retry_delays=())

    def die(*args, **kwargs):
        raise _ProcessExit()

    with monkeypatch.context() as patch:
        patch.setattr(svc, "_update_delivery_record", die)
        with pytest.raises(_ProcessExit):
            await svc.deliver_proactive_message(inst.partner_id, "Hello", message_id="m1", now=_T0)
    assert len(mgr.get_history(inst.partner_id, session_key=COMPANION_SESSION_KEY)) == 1

    retry = await svc.deliver_proactive_message(
        inst.partner_id, "Hello", message_id="m1", now=_T0 + timedelta(minutes=3)
    )

    assert retry.ok is True
    assert retry.status == "web_only"
    assert len(mgr.get_history(inst.partner_id, session_key=COMPANION_SESSION_KEY)) == 1
    assert svc.get_unread_state(inst.partner_id)["unread_count"] == 1
    assert sum(_daily_counts(inst.partner_id).values()) == 1


@pytest.mark.asyncio
async def test_stale_retry_before_web_save_releases_the_old_cap_slot(partners_root, monkeypatch):
    mgr, inst = _setup_companion(monkeypatch, primary_channel="")
    inst.config.disturbance_cap = 1
    svc = CompanionDeliveryService(retry_delays=())
    store = mgr.session_store(inst.partner_id)

    def die(*args, **kwargs):
        raise _ProcessExit()

    with monkeypatch.context() as patch:
        patch.setattr(store, "append", die)
        with pytest.raises(_ProcessExit):
            await svc.deliver_proactive_message(inst.partner_id, "Hello", message_id="m1", now=_T0)

    retry = await svc.deliver_proactive_message(
        inst.partner_id, "Hello", message_id="m1", now=_T0 + timedelta(minutes=3)
    )

    assert retry.ok is True
    assert retry.status == "web_only"
    assert len(mgr.get_history(inst.partner_id, session_key=COMPANION_SESSION_KEY)) == 1
    assert svc.get_unread_state(inst.partner_id)["unread_count"] == 1
    assert sum(_daily_counts(inst.partner_id).values()) == 1


@pytest.mark.asyncio
async def test_im_failure_after_reading_does_not_restore_the_unread_badge(
    partners_root, monkeypatch
):
    from deeptutor.services.partners.companion_delivery import (
        get_companion_unread_hub,
        resolve_companion_actor_id,
    )

    _, inst = _setup_companion(
        monkeypatch,
        primary_channel="weixin",
        channels={"weixin": {"enabled": True, "token": "wx-tok"}},
        channel_recipients={"weixin": "ilink-u1"},
        live_channels={"weixin": _FakeChannel("weixin")},
    )
    svc = CompanionDeliveryService(retry_delays=())
    hub = get_companion_unread_hub()
    actor_id = resolve_companion_actor_id(inst.partner_id)
    frames = hub.subscribe(actor_id, partner_id=inst.partner_id)

    async def read_while_sending(**kwargs):
        svc.mark_companion_read(inst.partner_id)
        return {
            "ok": False,
            "error_code": "network_timeout",
            "error_message": "timed out",
            "retry_count": 0,
        }

    monkeypatch.setattr(svc, "_send_strict_to_primary", read_while_sending)
    try:
        result = await svc.deliver_proactive_message(inst.partner_id, "Quiz time", message_id="m1")
        published = []
        while not frames.empty():
            published.append(frames.get_nowait())
    finally:
        hub.unsubscribe(actor_id, frames, partner_id=inst.partner_id)

    assert result.status == "failed_fallback_web"
    assert svc.get_unread_state(inst.partner_id)["unread_count"] == 0
    assert published[-1]["unread_count"] == 0
