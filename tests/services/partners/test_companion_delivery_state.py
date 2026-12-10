"""Unit tests for CompanionDeliveryService unread state, daily cap, isolation & idempotency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from deeptutor.multi_user.models import CurrentUser
from deeptutor.services.partners.companion_delivery import (
    COMPANION_SESSION_KEY,
    CompanionDeliveryService,
    deliver_proactive_message,
)
from deeptutor.services.partners.companion_telemetry import read_companion_events
from deeptutor.services.partners.manager import PartnerConfig, PartnerManager


def _patch_manager(monkeypatch) -> PartnerManager:
    mgr = PartnerManager()
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: mgr)
    return mgr


@pytest.mark.asyncio
async def test_unread_increment_web_read_and_im_reply_zeroing(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    mgr.save_config("comp-1", PartnerConfig(name="Study Buddy", is_companion=True))

    svc = CompanionDeliveryService(retry_delays=())
    r1 = await svc.deliver_proactive_message("comp-1", "Time for linear algebra!", actor="user-a")
    r2 = await svc.deliver_proactive_message("comp-1", "Don't forget eigenvalues.", actor="user-a")
    assert r1.ok and r1.status == "web_only"
    assert r2.ok and r2.status == "web_only"

    state = svc.get_unread_state("comp-1", actor="user-a")
    assert state["unread_count"] == 2
    assert len(state["unread_message_ids"]) == 2
    assert state["has_delivery_failure"] is False

    # Other user is completely isolated.
    other_state = svc.get_unread_state("comp-1", actor="user-b")
    assert other_state["unread_count"] == 0

    # Web read clears unread_count and emits companion.proactive.read.
    cleared = svc.mark_companion_read("comp-1", "user-a", source="web")
    assert cleared["unread_count"] == 0
    assert cleared["cleared_count"] == 2
    assert svc.get_unread_state("comp-1", actor="user-a")["unread_count"] == 0

    # Another proactive message followed by IM reply clears unread and records replied telemetry.
    r3 = await svc.deliver_proactive_message("comp-1", "Ready for quiz?", actor="user-a")
    assert svc.get_unread_state("comp-1", actor="user-a")["unread_count"] == 1
    reply_res = svc.on_user_reply("comp-1", "user-a", source="weixin")
    assert reply_res["cleared_count"] == 1
    assert r3.message_id in reply_res["replied_message_ids"]
    assert svc.get_unread_state("comp-1", actor="user-a")["unread_count"] == 0

    read_events = read_companion_events("comp-1", event_name="companion.proactive.read")
    assert len(read_events) == 2
    assert read_events[0]["source"] == "web"
    assert read_events[1]["source"] == "weixin"


@pytest.mark.asyncio
async def test_daily_disturbance_cap_enforced_and_resets_across_timezone_day(
    partners_root, monkeypatch
):
    mgr = _patch_manager(monkeypatch)
    mgr.save_config(
        "comp-cap",
        PartnerConfig(name="Capped Buddy", is_companion=True, disturbance_cap=2),
    )

    svc = CompanionDeliveryService(retry_delays=())
    # 2026-12-07 23:30 Asia/Shanghai == 2026-12-07 15:30 UTC
    t1 = datetime(2026, 12, 7, 15, 30, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 7, 15, 45, tzinfo=timezone.utc)
    t3 = datetime(2026, 12, 7, 15, 50, tzinfo=timezone.utc)
    # 2026-12-08 00:05 Asia/Shanghai == 2026-12-07 16:05 UTC (next local day in Shanghai!)
    t_next_day = datetime(2026, 12, 7, 16, 5, tzinfo=timezone.utc)

    res1 = await svc.deliver_proactive_message(
        "comp-cap", "Msg 1", actor="u1", timezone_name="Asia/Shanghai", now=t1
    )
    res2 = await svc.deliver_proactive_message(
        "comp-cap", "Msg 2", actor="u1", timezone_name="Asia/Shanghai", now=t2
    )
    res3 = await svc.deliver_proactive_message(
        "comp-cap", "Msg 3 (blocked)", actor="u1", timezone_name="Asia/Shanghai", now=t3
    )

    assert res1.ok and res1.status == "web_only"
    assert res2.ok and res2.status == "web_only"
    assert res3.ok is False
    assert res3.status == "rate_limited"
    assert res3.error_code == "rate_limited"
    assert res3.message_id is None

    # Blocked message must NOT increase unread count or write into JSONL.
    assert svc.get_unread_state("comp-cap", actor="u1")["unread_count"] == 2
    from deeptutor.services.partners.interaction import actor_for_account

    store = mgr.session_store("comp-cap", actor=actor_for_account("u1"))
    assert len(store.messages(COMPANION_SESSION_KEY)) == 2

    # Next local calendar day resets the cap.
    res4 = await svc.deliver_proactive_message(
        "comp-cap", "Msg 4 (next day)", actor="u1", timezone_name="Asia/Shanghai", now=t_next_day
    )
    assert res4.ok and res4.status == "web_only"
    assert svc.get_unread_state("comp-cap", actor="u1")["unread_count"] == 3

    rl_events = read_companion_events("comp-cap", event_name="companion.proactive.rate_limited")
    assert len(rl_events) == 1
    assert rl_events[0]["cap"] == 2
    assert rl_events[0]["date_local"] == "2026-12-07"


@pytest.mark.asyncio
async def test_idempotent_message_id_prevents_duplicate_writes(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    mgr.save_config("comp-idem", PartnerConfig(name="Buddy", is_companion=True))

    r1 = await deliver_proactive_message(
        "comp-idem", "Hello once", actor="u1", message_id="agreement:42:1700000"
    )
    r2 = await deliver_proactive_message(
        "comp-idem", "Hello once", actor="u1", message_id="agreement:42:1700000"
    )
    assert r1 == r2
    svc = CompanionDeliveryService()
    assert svc.get_unread_state("comp-idem", actor="u1")["unread_count"] == 1


@pytest.mark.asyncio
async def test_failed_save_releases_message_id_for_retry(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    # cap 1: if the failed attempt kept its unit of the cap, the retry would be rate-limited.
    mgr.save_config("comp-retry", PartnerConfig(name="Buddy", is_companion=True, disturbance_cap=1))
    real_store = mgr.session_store
    calls = {"n": 0}

    def flaky_store(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        return real_store(*args, **kwargs)

    monkeypatch.setattr(mgr, "session_store", flaky_store)
    svc = CompanionDeliveryService(retry_delays=())
    now = datetime(2026, 12, 8, 2, 0, tzinfo=timezone.utc)

    first = await svc.deliver_proactive_message(
        "comp-retry", "Review chapter 3", actor="u1", message_id="cmp-e1", now=now
    )
    assert not first.ok and first.error_code == "unexpected_delivery_error"
    assert svc.get_unread_state("comp-retry", actor="u1")["unread_count"] == 0

    # The same id must deliver for real, not echo a record of a lost message.
    second = await svc.deliver_proactive_message(
        "comp-retry", "Review chapter 3", actor="u1", message_id="cmp-e1", now=now
    )
    assert second.ok and second.status == "web_only"
    history = mgr.get_history("comp-retry", session_key=COMPANION_SESSION_KEY)
    assert [m["content"] for m in history if m.get("role") == "assistant"] == ["Review chapter 3"]
    assert svc.get_unread_state("comp-retry", actor="u1")["unread_count"] == 1


def test_concurrent_state_updates_remain_consistent(partners_root, monkeypatch):
    mgr = _patch_manager(monkeypatch)
    mgr.save_config("comp-lock", PartnerConfig(name="Buddy", is_companion=True))
    svc = CompanionDeliveryService()

    def _toggle(i: int) -> None:
        svc.mark_companion_read("comp-lock", "u-concurrent", source=f"src-{i}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_toggle, range(16)))

    state = svc.get_unread_state("comp-lock", actor="u-concurrent")
    assert state["unread_count"] == 0
    assert state["last_read_at"] is not None
