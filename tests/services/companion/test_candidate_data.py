"""主动轮写下的通用记录，以及按主人查询已推送消息的接口。"""

from __future__ import annotations

import pytest

from deeptutor.services.companion.companion_inbox import CompanionInbox
from deeptutor.services.companion.contracts import (
    AgreementSchedule,
    AgreementSpec,
    PartnerCandidate,
    delivery_message_id,
)
from deeptutor.services.companion.store import CompanionStore

from .conftest import TZ, Harness, local_ms


def _once(harness: Harness, at_ms: int, content: str = "每日一题"):
    result = harness.scheduler.agreements.create(
        "u1",
        AgreementSpec(content=content, schedule=AgreementSchedule(kind="once", tz=TZ, at_ms=at_ms)),
    )
    assert result.status == "created"
    return result.agreement


def _event(harness: Harness, agreement) -> dict:
    rows = [
        row
        for row in harness.scheduler.queue.list_for_user("u1")
        if row["agreement_id"] == agreement.agreement_id
    ]
    assert len(rows) == 1
    return rows[0]


def _stored_event(harness: Harness, records: list[dict] | None = None):
    """把一次到期的约定推进到 turn_done，但先不发布到 Web。"""
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    harness.scheduler.agreements.fire_due()
    event = harness.scheduler.queue.claim_next("c1")
    assert event is not None
    assert harness.scheduler.queue.record_turn(event, "矩阵的秩是多少？", records or [])
    return event


@pytest.mark.asyncio
async def test_proactive_learning_events_are_stored_and_queryable(harness: Harness) -> None:
    records = [
        {
            "kind": "daily_question",
            "question_id": "q-1",
            "source": "mistake",
            "topic": "矩阵",
        }
    ]

    async def candidate(trigger, is_current):
        return PartnerCandidate("reply", "矩阵的秩是多少？", learning_events=records)

    harness.scheduler._candidate = candidate
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    outcomes = await harness.scheduler.tick()
    assert [outcome.status for outcome in outcomes] == ["delivered"]

    event = _event(harness, agreement)
    with harness.scheduler.store.tx() as conn:
        conn.execute(
            "UPDATE outbox SET web_at_ms=?,channel=?,im_status=? WHERE event_id=?",
            (local_ms(2026, 12, 7, 10, 31), "feishu", "delivered", event["event_id"]),
        )

    message = harness.scheduler.queue.get_message("u1", message_id=event["message_id"])
    assert message is not None
    assert message.event_id == event["event_id"]
    assert message.message_id == event["message_id"]
    assert message.user_id == "u1"
    assert message.companion_id == "c1"
    assert message.channel == "feishu"
    assert message.content == "矩阵的秩是多少？"
    assert message.learning_events == records
    assert message.web_delivered is True
    assert message.delivery_status == "web_only"
    assert harness.scheduler.queue.get_message("u1", event_id=event["event_id"]) == message


def test_message_query_is_scoped_to_the_current_owner(harness: Harness) -> None:
    event = _stored_event(harness)
    message_id = delivery_message_id(event.event_id)
    queue = harness.scheduler.queue

    assert queue.get_message("u1", message_id=message_id) is not None
    assert queue.get_message("u1", event_id=event.event_id) is not None
    assert queue.get_message("u2", message_id=message_id) is None
    assert queue.get_message("u2", event_id=event.event_id) is None


def test_unpublished_message_is_reported_as_not_delivered(harness: Harness) -> None:
    event = _stored_event(harness)
    queue = harness.scheduler.queue
    message = queue.get_message("u1", message_id=delivery_message_id(event.event_id))

    assert message is not None
    assert message.web_at_ms is None
    assert message.web_delivered is False
    assert message.delivery_status == ""

    assert queue.finish(
        event,
        "failed",
        detail="delivery failed",
        delivery_status="failed_fallback_web",
    )
    failed = queue.get_message("u1", event_id=event.event_id)
    assert failed is not None
    assert failed.web_delivered is False
    assert failed.delivery_status == "failed_fallback_web"


def test_message_query_survives_a_store_reopen(tmp_path, harness: Harness) -> None:
    records = [{"kind": "daily_question", "question_id": "q-1"}]
    event = _stored_event(harness, records)

    inbox = CompanionInbox(CompanionStore(tmp_path / "companion.sqlite3"))
    message = inbox.get_message("u1", message_id=delivery_message_id(event.event_id))

    assert message is not None
    assert message.content == "矩阵的秩是多少？"
    assert message.learning_events == records


def test_message_query_requires_one_reference(harness: Harness) -> None:
    queue = harness.scheduler.queue
    with pytest.raises(ValueError):
        queue.get_message("u1")
    with pytest.raises(ValueError):
        queue.get_message("u1", message_id="cmp-a", event_id="agreement:a:1")
