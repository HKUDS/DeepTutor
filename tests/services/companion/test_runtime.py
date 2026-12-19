from __future__ import annotations

import asyncio

import pytest

from deeptutor.services.companion.contracts import (
    AgreementSchedule,
    AgreementSpec,
    CompanionSettings,
    delivery_message_id,
)
from deeptutor.services.companion.mocks import MockDelivery
from deeptutor.services.companion.runtime import MAX_ATTEMPTS

from .conftest import TZ, Harness, local_ms


def _once(harness: Harness, at_ms: int, content: str = "背单词"):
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


@pytest.mark.asyncio
async def test_due_agreement_passes_the_claimed_event_to_delivery(harness: Harness) -> None:
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    assert await harness.scheduler.tick() == []
    harness.clock.advance(minutes=30)
    outcomes = await harness.scheduler.tick()
    assert [o.status for o in outcomes] == ["delivered"]
    (trigger,) = harness.candidate.calls
    assert trigger.trigger_type == "agreement_due"
    assert trigger.prompt == "背单词"
    assert trigger.user_id == "u1" and not trigger.is_late
    event = _event(harness, agreement)
    assert event["status"] == "delivered"
    assert event["message_id"] == delivery_message_id(event["event_id"])
    delivered = harness.delivery.delivered[event["message_id"]]
    assert delivered["content"] == "[agreement_due] 背单词"
    assert delivered["event"].event_id == trigger.event_id
    assert delivered["event"].timer_revision == agreement.revision


@pytest.mark.asyncio
async def test_cap_is_read_before_the_model_call(harness: Harness) -> None:
    harness.delivery.count_today = 5  # C already charged five today
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    await harness.scheduler.tick()
    assert harness.candidate.calls == []
    event = _event(harness, agreement)
    assert (event["status"], event["detail"]) == ("skipped", "skip_cap")


@pytest.mark.asyncio
async def test_rate_limited_delivery_is_a_skip_not_an_error(harness: Harness) -> None:
    harness.delivery.cap = 0  # The quota was consumed between generation and publication.
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    await harness.scheduler.tick()
    assert len(harness.candidate.calls) == 1
    event = _event(harness, agreement)
    assert (event["status"], event["detail"], event["delivery_status"]) == (
        "skipped",
        "skip_cap",
        "rate_limited",
    )


@pytest.mark.asyncio
async def test_pause_and_deleted_agreements_skip(harness: Harness) -> None:
    deleted = _once(harness, local_ms(2026, 12, 7, 10, 30), "a")
    harness.clock.advance(minutes=30)
    harness.scheduler.agreements.fire_due()
    harness.scheduler.agreements.delete("u1", deleted.agreement_id)
    await harness.scheduler.tick()
    assert _event(harness, deleted)["detail"] == "skip_inactive"

    harness.scheduler.queue.save_settings(CompanionSettings(companion_id="c1", paused=True))
    paused = _once(harness, local_ms(2026, 12, 7, 11, 30), "b")
    harness.clock.advance(hours=1)
    await harness.scheduler.tick()
    assert _event(harness, paused)["detail"] == "skip_paused"
    assert harness.candidate.calls == []


@pytest.mark.asyncio
async def test_quiet_hours_defer_until_morning(harness: Harness) -> None:
    agreement = _once(harness, local_ms(2026, 12, 7, 23, 30))
    harness.clock.now = local_ms(2026, 12, 7, 23, 30)
    outcomes = await harness.scheduler.tick()
    assert [o.detail for o in outcomes] == ["skip_quiet"]
    event = _event(harness, agreement)
    assert event["status"] == "pending"
    assert event["not_before_ms"] == local_ms(2026, 12, 8, 8)
    harness.clock.now = local_ms(2026, 12, 8, 8)
    await harness.scheduler.tick()
    assert harness.candidate.calls[0].is_late
    assert _event(harness, agreement)["status"] == "delivered"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "delivery,expected",
    [("required", ("failed", "invalid_candidate")), ("conditional", ("skipped", "silent"))],
)
async def test_only_conditional_agreements_can_end_silently(
    harness: Harness, delivery, expected
) -> None:
    harness.candidate.reply = lambda trigger: None
    schedule = AgreementSchedule("once", TZ, at_ms=local_ms(2026, 12, 7, 10, 30))
    agreement = harness.scheduler.agreements.create(
        "u1", AgreementSpec("复习", schedule, delivery)
    ).agreement
    harness.clock.advance(minutes=30)
    await harness.scheduler.tick()
    assert (_event(harness, agreement)["status"], _event(harness, agreement)["detail"]) == expected
    assert harness.delivery.calls == 0


@pytest.mark.asyncio
async def test_failed_turns_retry_then_fail(harness: Harness) -> None:
    def boom(trigger):
        raise RuntimeError("model down")

    harness.candidate.reply = boom
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    for _ in range(MAX_ATTEMPTS):
        await harness.scheduler.tick()
        harness.clock.advance(minutes=10)
    event = _event(harness, agreement)
    assert event["status"] == "failed"
    assert event["attempts"] == MAX_ATTEMPTS
    assert len(harness.candidate.calls) == MAX_ATTEMPTS


@pytest.mark.asyncio
async def test_restart_resumes_at_delivery_without_rerunning_a(harness: Harness) -> None:
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    harness.scheduler.agreements.fire_due()
    # Simulate a crash after A answered but before C delivered.
    event = harness.scheduler.queue.claim_next("c1")
    harness.scheduler.queue.record_turn(event, "早就写好的提醒", [])
    harness.clock.advance(minutes=2)
    assert harness.scheduler.queue.requeue_running() == 1
    await harness.scheduler.tick()
    assert harness.candidate.calls == []
    row = _event(harness, agreement)
    assert row["status"] == "delivered"
    assert harness.delivery.delivered[row["message_id"]]["content"] == "早就写好的提醒"


@pytest.mark.asyncio
async def test_missing_module_c_keeps_the_turn_for_a_retry(harness: Harness) -> None:
    class DownDelivery(MockDelivery):
        async def deliver(self, *args, **kwargs):
            from deeptutor.services.companion.contracts import DeliveryResult

            return DeliveryResult(
                ok=False, status="failed_fallback_web", error_code="delivery_unavailable"
            )

    down = DownDelivery()
    harness.scheduler._delivery = lambda: down
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    await harness.scheduler.tick()
    row = _event(harness, agreement)
    assert row["status"] == "turn_done"
    assert row["turn_content"] == "[agreement_due] 背单词"
    harness.scheduler._delivery = lambda: harness.delivery
    harness.clock.advance(minutes=2)
    await harness.scheduler.tick()
    assert _event(harness, agreement)["status"] == "delivered"
    assert len(harness.candidate.calls) == 1


@pytest.mark.asyncio
async def test_one_companion_runs_one_turn_at_a_time(harness: Harness) -> None:
    started: list[str] = []
    gate = asyncio.Event()

    async def slow_turn(trigger):
        started.append(trigger.prompt)
        await gate.wait()
        return trigger.prompt

    harness.candidate.reply = slow_turn
    _once(harness, local_ms(2026, 12, 7, 10, 30), "a")
    _once(harness, local_ms(2026, 12, 7, 10, 31), "b")
    harness.clock.advance(minutes=31)
    harness.scheduler.agreements.fire_due()
    first = asyncio.create_task(harness.scheduler.drain("c1"))
    await asyncio.sleep(0.01)
    assert started == ["a"]
    assert await harness.scheduler.tick() == []  # the busy companion is not drained twice
    gate.set()
    outcomes = await first
    assert [o.status for o in outcomes] == ["delivered", "delivered"]
    assert started == ["a", "b"]


class _FlakyDelivery(MockDelivery):
    """C answers ok=False (nothing saved, not even on Web) for the first
    ``failures`` calls, with the given error code."""

    def __init__(self, failures: int, error_code: str) -> None:
        super().__init__()
        self.failures = failures
        self.error_code = error_code

    async def deliver(self, companion_id, content, **kwargs):
        from deeptutor.services.companion.contracts import DeliveryResult

        if self.failures > 0:
            self.failures -= 1
            self.calls += 1
            return DeliveryResult(
                ok=False,
                status="failed_fallback_web",
                message_id=kwargs["message_id"],
                error_code=self.error_code,
                error_message="disk full",
            )
        return await super().deliver(companion_id, content, **kwargs)


@pytest.mark.asyncio
async def test_a_failed_delivery_is_retried_not_recorded_as_delivered(harness: Harness) -> None:
    flaky = _FlakyDelivery(failures=1, error_code="unexpected_delivery_error")
    harness.scheduler._delivery = lambda: flaky
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    outcomes = await harness.scheduler.tick()
    row = _event(harness, agreement)
    assert [o.status for o in outcomes] == [row["status"]] == ["turn_done"]
    assert row["turn_content"] == "[agreement_due] 背单词"
    harness.clock.advance(minutes=2)
    await harness.scheduler.tick()
    row = _event(harness, agreement)
    assert row["status"] == "delivered"
    assert harness.delivery.delivered == {}
    assert flaky.delivered[row["message_id"]]["content"] == "[agreement_due] 背单词"
    assert len(harness.candidate.calls) == 1


@pytest.mark.asyncio
async def test_an_unknown_companion_fails_without_retrying(harness: Harness) -> None:
    flaky = _FlakyDelivery(failures=99, error_code="partner_not_found")
    harness.scheduler._delivery = lambda: flaky
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    outcomes = await harness.scheduler.tick()
    assert [o.status for o in outcomes] == ["failed"]
    row = _event(harness, agreement)
    assert row["status"] == "failed"
    assert "partner_not_found" in row["detail"]
    harness.clock.advance(hours=1)
    await harness.scheduler.tick()
    assert flaky.calls == 1


@pytest.mark.asyncio
async def test_quiet_hours_use_the_agreement_zone_not_the_server_zone(harness: Harness) -> None:
    # A container without TZ: the server zone is UTC. 10:30 in Shanghai is
    # 02:30 UTC, inside 23:00–08:00 if the gate used the server's zone.
    harness.scheduler._default_timezone = lambda: "UTC"
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    outcomes = await harness.scheduler.tick()
    assert [o.status for o in outcomes] == ["delivered"]
    assert _event(harness, agreement)["status"] == "delivered"


@pytest.mark.asyncio
async def test_the_companion_zone_setting_wins_over_the_agreement_zone(harness: Harness) -> None:
    harness.scheduler.queue.save_settings(CompanionSettings(companion_id="c1", timezone="UTC"))
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    outcomes = await harness.scheduler.tick()
    assert [o.detail for o in outcomes] == ["skip_quiet"]
    assert _event(harness, agreement)["status"] == "pending"


@pytest.mark.asyncio
async def test_unknown_quota_defers_generation(harness):
    harness.delivery.count_known = False
    agreement = _once(harness, local_ms(2026, 12, 7, 10, 30))
    harness.clock.advance(minutes=30)
    await harness.scheduler.tick()
    assert not harness.candidate.calls
    assert _event(harness, agreement)["status"] == "pending"
    harness.delivery.count_known = True
    harness.clock.advance(minutes=2)
    await harness.scheduler.tick()
    assert len(harness.candidate.calls) == 1
