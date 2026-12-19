from __future__ import annotations

from datetime import datetime, timezone

import pytest

from deeptutor.services.companion import get_learning_snapshot, providers
from deeptutor.services.companion.contracts import (
    CompanionDelivery,
    DeliveryResult,
    LearningSnapshot,
    Trigger,
    agreement_event_id,
    delivery_message_id,
)
from deeptutor.services.companion.mocks import MockCandidate, MockDelivery


def _trigger(**overrides) -> Trigger:
    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    values = dict(
        event_id="agreement:a1:1",
        trigger_type="agreement_due",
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


def test_mocks_satisfy_protocols(harness) -> None:
    assert isinstance(MockDelivery(), CompanionDelivery)
    assert isinstance(
        providers.PartnerDeliveryAdapter(
            harness.scheduler.store,
            harness.scheduler.queue,
            harness.clock,
            harness.scheduler.follow_ups,
        ),
        CompanionDelivery,
    )


@pytest.mark.asyncio
async def test_mock_delivery_is_idempotent_and_caps() -> None:
    delivery = MockDelivery(cap=1)
    first = await delivery.deliver(
        "c1", "hi", message_id="m1", user_id="u1", trigger_type="agreement_due"
    )
    again = await delivery.deliver(
        "c1", "hi", message_id="m1", user_id="u1", trigger_type="agreement_due"
    )
    over = await delivery.deliver(
        "c1", "hi", message_id="m2", user_id="u1", trigger_type="agreement_due"
    )
    assert first == again and first.ok
    assert over.status == "rate_limited"
    assert delivery.get_proactive_count_today("c1", user_id="u1") == 1


@pytest.mark.asyncio
async def test_candidate_distinguishes_reply_silence_and_superseded_input() -> None:
    trigger = _trigger(is_late=True)
    candidate = MockCandidate()
    result = await candidate(trigger, lambda: True)
    assert result.outcome == "reply" and trigger.prompt in result.content
    assert candidate.calls[0].is_late
    candidate.reply = lambda _: None
    assert (await candidate(trigger, lambda: True)).outcome == "silent"
    assert (await candidate(trigger, lambda: False)).outcome == "superseded"
