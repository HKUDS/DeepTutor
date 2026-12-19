"""执行权、内容和用户版本必须在发布事务里复核。"""

import pytest

from deeptutor.services.companion.contracts import delivery_message_id
from deeptutor.services.companion.providers import PartnerDeliveryAdapter

from .test_inbox import another_worker, due, receive


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["interrupt", "expired", "content"])
async def test_publish_checks_current_draft_under_write_lock(harness, change, monkeypatch):
    from deeptutor.services.partners.companion_delivery import get_companion_delivery_service

    due(harness)
    queue = harness.scheduler.queue
    event = queue.claim_next("c1")
    assert queue.record_turn(event, "初稿", [])
    adapter = PartnerDeliveryAdapter(
        harness.scheduler.store, queue, harness.clock, harness.scheduler.follow_ups
    )
    monkeypatch.setattr(
        get_companion_delivery_service(), "publish", lambda *a: pytest.fail("stale")
    )
    if change == "interrupt":
        receive(another_worker(harness), "new", "换一题")
    elif change == "expired":
        harness.clock.advance(minutes=2)
    result = await adapter.deliver(
        "c1",
        "错稿" if change == "content" else "初稿",
        message_id=delivery_message_id(event.event_id),
        user_id="u1",
        trigger_type="agreement_due",
        event=event,
    )
    assert result.error_code == "superseded"
    assert not harness.scheduler.store.query("SELECT * FROM outbox WHERE web_at_ms IS NOT NULL")
