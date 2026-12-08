"""B against module C's real ``companion_delivery`` (skipped until C is merged).

Covers the seams the interface resolution cares about: B passes a
deterministic ``message_id``, C stores the message in ``companion:main`` and
de-duplicates it, and C's ``rate_limited`` becomes B's ``skip_cap``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("deeptutor.services.partners.companion_delivery")

from deeptutor.services.companion.companions import PartnerCompanionDirectory  # noqa: E402
from deeptutor.services.companion.contracts import (  # noqa: E402
    AgreementSchedule,
    AgreementSpec,
    delivery_message_id,
)
from deeptutor.services.companion.mocks import MockBrain  # noqa: E402
from deeptutor.services.companion.providers import PartnerDeliveryAdapter  # noqa: E402
from deeptutor.services.companion.runtime import CompanionScheduler  # noqa: E402
from deeptutor.services.companion.store import CompanionStore  # noqa: E402

from .conftest import TZ, Clock, local_ms  # noqa: E402


@pytest.fixture
def partners_root(tmp_path, monkeypatch):
    from deeptutor.multi_user import identity, paths

    admin_root = (tmp_path / "data").resolve()
    monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(paths, "ADMIN_WORKSPACE_ROOT", admin_root)
    monkeypatch.setattr(paths, "USERS_ROOT", admin_root / "users")
    monkeypatch.setattr(paths, "SYSTEM_ROOT", admin_root / "system")
    monkeypatch.setattr(paths, "_path_services", {})
    auth_dir = admin_root / "system" / "auth"
    monkeypatch.setattr(identity, "AUTH_DIR", auth_dir)
    monkeypatch.setattr(identity, "USERS_FILE", auth_dir / "users.json")
    monkeypatch.setattr(identity, "SECRET_FILE", auth_dir / "auth_secret")
    monkeypatch.setattr(identity, "LEGACY_USERS_FILE", tmp_path / "legacy_users.json")
    monkeypatch.setattr(identity, "LEGACY_SECRET_FILE", tmp_path / "legacy_secret")
    admin_root.mkdir(parents=True, exist_ok=True)
    with paths.user_context(paths.local_admin_user()):
        yield admin_root


@pytest.fixture
def companion(partners_root, monkeypatch, tmp_path):
    from deeptutor.services.partners.manager import (
        PartnerConfig,
        PartnerInstance,
        PartnerManager,
    )

    manager = PartnerManager()
    config = PartnerConfig(name="学伴", is_companion=True, disturbance_cap=2)
    manager.save_config("comp", config)
    manager._partners["comp"] = PartnerInstance(
        partner_id="comp", config=config, channel_manager=SimpleNamespace(channels={})
    )
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: manager)
    clock = Clock(local_ms(2026, 12, 7, 10))
    brain = MockBrain()
    scheduler = CompanionScheduler(
        CompanionStore(tmp_path / "companion.sqlite3"),
        PartnerCompanionDirectory(),
        brain=lambda: brain,
        delivery=PartnerDeliveryAdapter,
        now_ms=clock,
        default_timezone=lambda: TZ,
    )
    return SimpleNamespace(manager=manager, scheduler=scheduler, clock=clock, brain=brain)


def _once(scheduler: CompanionScheduler, at_ms: int, content: str):
    return scheduler.agreements.create(
        "",
        AgreementSpec(content=content, schedule=AgreementSchedule(kind="once", tz=TZ, at_ms=at_ms)),
        companion_id="comp",
    ).agreement


@pytest.mark.asyncio
async def test_b_delivers_through_c_and_respects_its_cap(companion) -> None:
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    scheduler = companion.scheduler
    for minute, text in ((30, "背单词"), (31, "复习线代"), (32, "做一题")):
        _once(scheduler, local_ms(2026, 12, 7, 10, minute), text)
    companion.clock.now = local_ms(2026, 12, 7, 10, 40)
    outcomes = await scheduler.tick()

    assert [o.status for o in outcomes] == ["delivered", "delivered", "skipped"]
    assert outcomes[2].detail == "skip_cap"
    first = scheduler.queue.get(outcomes[0].event_id)
    assert first["message_id"] == delivery_message_id(first["event_id"])
    assert first["delivery_status"] == "web_only"

    service = get_companion_delivery_service()
    assert service.get_unread_state("comp")["unread_count"] == 2
    messages = companion.manager.get_history("comp", session_key="companion:main")
    assert [m.get("content") for m in messages if m.get("role") == "assistant"] == [
        "[reminder] 背单词",
        "[reminder] 复习线代",
    ]

    # Re-delivering the same event is a no-op on C's side.
    again = await PartnerDeliveryAdapter().deliver(
        "comp",
        "[reminder] 背单词",
        message_id=first["message_id"],
        user_id="",
        trigger_type="reminder",
    )
    assert again.ok
    assert service.get_unread_state("comp")["unread_count"] == 2
