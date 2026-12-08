from __future__ import annotations

from datetime import datetime, timezone

import pytest

from deeptutor.services.companion import get_learning_snapshot, providers
from deeptutor.services.companion.contracts import (
    CompanionBrain,
    CompanionDelivery,
    DeliveryResult,
    LearningSnapshot,
    Trigger,
    agreement_event_id,
    delivery_message_id,
    trigger_type_for,
)
from deeptutor.services.companion.mocks import MockBrain, MockDelivery


def _trigger(**overrides) -> Trigger:
    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    values = dict(
        event_id="agreement:a1:1",
        trigger_type="reminder",
        companion_id="c1",
        user_id="u1",
        agreement_id="a1",
        prompt="背单词",
        scheduled_at=now,
        fired_at=now,
    )
    values.update(overrides)
    return Trigger(**values)


def test_event_and_message_ids_are_deterministic() -> None:
    event_id = agreement_event_id("a1", 1_700_000_000_000)
    assert event_id == "agreement:a1:1700000000000"
    assert delivery_message_id(event_id) == "cmp-agreement-a1-1700000000000"
    assert delivery_message_id(event_id) == delivery_message_id(event_id)
    with pytest.raises(ValueError):
        agreement_event_id("a:1", 1)
    with pytest.raises(ValueError):
        agreement_event_id("a1", 0)


def test_trigger_vocabulary_matches_resolution_d9() -> None:
    assert trigger_type_for("reminder") == "reminder"
    assert trigger_type_for("daily_question") == "daily_question"
    assert trigger_type_for("summary") == "weekly_summary"
    assert trigger_type_for("anything-else") == "custom"


def test_snapshot_stub_is_empty_and_never_raises() -> None:
    snapshot = get_learning_snapshot("nobody")
    assert isinstance(snapshot, LearningSnapshot)
    assert snapshot.user_id == "nobody"
    assert snapshot.is_empty
    assert snapshot.to_prompt() == ""
    assert snapshot.generated_at.tzinfo is not None


def test_snapshot_prompt_is_clipped() -> None:
    snapshot = LearningSnapshot(
        user_id="u1",
        generated_at=datetime.now(timezone.utc),
        memory_summary="x" * 5000,
        mistakes=[{"topic": "线代", "question": "特征值"}],
        mastery={"线代": 0.4},
        due_reviews=3,
    )
    text = snapshot.to_prompt(max_chars=200)
    assert len(text) <= 200
    assert "Recent mistakes" in text


def test_mocks_satisfy_protocols() -> None:
    assert isinstance(MockBrain(), CompanionBrain)
    assert isinstance(MockDelivery(), CompanionDelivery)
    assert isinstance(providers.TemplateBrain(), CompanionBrain)
    assert isinstance(providers.PartnerDeliveryAdapter(), CompanionDelivery)


@pytest.mark.asyncio
async def test_mock_delivery_is_idempotent_and_caps() -> None:
    delivery = MockDelivery(cap=1)
    first = await delivery.deliver(
        "c1", "hi", message_id="m1", user_id="u1", trigger_type="reminder"
    )
    again = await delivery.deliver(
        "c1", "hi", message_id="m1", user_id="u1", trigger_type="reminder"
    )
    over = await delivery.deliver(
        "c1", "hi", message_id="m2", user_id="u1", trigger_type="reminder"
    )
    assert first == again and first.ok
    assert over.status == "rate_limited"
    assert delivery.get_proactive_count_today("c1", user_id="u1") == 1


@pytest.mark.asyncio
async def test_template_brain_mentions_lateness() -> None:
    result = await providers.TemplateBrain().run_turn("c1", _trigger(is_late=True))
    assert "背单词" in (result.content or "")
    assert "晚了" in (result.content or "")


@pytest.mark.asyncio
async def test_adapter_without_module_c_fails_softly() -> None:
    adapter = providers.PartnerDeliveryAdapter("deeptutor.services.partners.no_such_module")
    result = await adapter.deliver(
        "c1", "hi", message_id="m1", user_id="u1", trigger_type="reminder"
    )
    assert result == DeliveryResult(
        ok=False,
        status="failed_fallback_web",
        message_id="m1",
        error_code="delivery_unavailable",
        error_message="deeptutor.services.partners.no_such_module is not installed",
    )
    assert adapter.get_proactive_count_today("c1", user_id="u1") is None


def test_registration_replaces_defaults() -> None:
    providers.reset_providers()
    try:
        assert isinstance(providers.get_brain(), providers.TemplateBrain)
        brain = MockBrain()
        providers.register_brain(brain)
        assert providers.get_brain() is brain
    finally:
        providers.reset_providers()
