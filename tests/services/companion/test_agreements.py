from __future__ import annotations

import pytest

from deeptutor.services.companion.agreements import AgreementNotFound
from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec

from .conftest import TZ, Harness, local_ms


def _daily(content: str = "复习线代", at: str = "20:00", kind: str = "reminder") -> AgreementSpec:
    return AgreementSpec(
        content=content, schedule=AgreementSchedule(kind="daily", tz=TZ, local_time=at), kind=kind
    )


def test_create_dedupes_and_resolves_the_companion(harness: Harness) -> None:
    service = harness.scheduler.agreements
    created = service.create("u1", _daily())
    assert created.status == "created"
    assert created.agreement.companion_id == "c1"
    assert created.agreement.next_run_at_ms == local_ms(2026, 12, 7, 20)
    again = service.create("u1", _daily(" 复习 线代。"))
    assert again.status == "exists"
    assert again.agreement.agreement_id == created.agreement.agreement_id
    assert service.create("u1", _daily(at="21:00")).status == "created"


@pytest.mark.parametrize(
    ("user", "spec", "error"),
    [
        ("nobody", _daily(), "user has no companion"),
        ("u1", _daily(content="  "), "content is required"),
        ("u1", _daily(kind="nap"), "unknown kind 'nap'"),
        (
            "u1",
            AgreementSpec(content="x", schedule=AgreementSchedule(kind="once", tz=TZ, at_ms=1_000)),
            "the time has already passed",
        ),
    ],
)
def test_create_rejects(harness: Harness, user: str, spec: AgreementSpec, error: str) -> None:
    result = harness.scheduler.agreements.create(user, spec)
    assert result.status == "rejected"
    assert result.error == error


def test_manage_lifecycle_is_scoped_to_the_owner(harness: Harness) -> None:
    service = harness.scheduler.agreements
    agreement = service.create("u1", _daily()).agreement
    with pytest.raises(AgreementNotFound):
        service.pause("someone-else", agreement.agreement_id)
    assert service.pause("u1", agreement.agreement_id).status == "paused"
    assert service.resume("u1", agreement.agreement_id).status == "active"
    updated = service.update("u1", agreement.agreement_id, _daily("复习概率", "07:30"))
    assert updated.spec.content == "复习概率"
    assert updated.next_run_at_ms == local_ms(2026, 12, 8, 7, 30)
    assert service.delete("u1", agreement.agreement_id)
    assert service.list_for_user("u1") == []
    assert not service.delete("u1", agreement.agreement_id)


def test_fire_due_enqueues_once_per_firing(harness: Harness) -> None:
    service = harness.scheduler.agreements
    agreement = service.create("u1", _daily()).agreement
    assert service.fire_due() == 0
    harness.clock.now = local_ms(2026, 12, 7, 20)
    assert service.fire_due() == 1
    assert service.fire_due() == 0
    event = harness.scheduler.queue.get(
        f"agreement:{agreement.agreement_id}:{local_ms(2026, 12, 7, 20)}"
    )
    assert event["status"] == "pending"
    assert event["trigger_type"] == "reminder"
    assert service.get("u1", agreement.agreement_id).next_run_at_ms == local_ms(2026, 12, 8, 20)


def test_summary_agreements_trigger_weekly_summary(harness: Harness) -> None:
    service = harness.scheduler.agreements
    spec = AgreementSpec(
        content="本周学习小结",
        schedule=AgreementSchedule(kind="weekly", tz=TZ, local_time="20:00", weekdays=(6,)),
        kind="summary",
    )
    agreement = service.create("u1", spec).agreement
    harness.clock.now = agreement.next_run_at_ms
    service.fire_due()
    rows = harness.scheduler.queue.list_for_user("u1")
    assert [row["trigger_type"] for row in rows] == ["weekly_summary"]


def test_downtime_catch_up_policy(harness: Harness) -> None:
    service = harness.scheduler.agreements
    once_recent = service.create(
        "u1",
        AgreementSpec(
            content="交作业",
            schedule=AgreementSchedule(kind="once", tz=TZ, at_ms=local_ms(2026, 12, 7, 11)),
        ),
    ).agreement
    once_old = service.create(
        "u1",
        AgreementSpec(
            content="开会",
            schedule=AgreementSchedule(kind="once", tz=TZ, at_ms=local_ms(2026, 12, 7, 10, 30)),
        ),
    ).agreement
    daily = service.create("u1", _daily("背单词", "11:00")).agreement

    # The server was down from 10:00 to 12:40, then three days pass for the daily one.
    harness.clock.now = local_ms(2026, 12, 7, 12, 40)
    service.fire_due()
    rows = {row["agreement_id"]: row for row in harness.scheduler.queue.list_for_user("u1")}
    assert rows[once_recent.agreement_id]["status"] == "pending"
    assert rows[once_recent.agreement_id]["is_late"] == 1
    assert rows[once_old.agreement_id]["status"] == "skipped"
    assert rows[once_old.agreement_id]["detail"] == "missed"
    assert service.get("u1", once_old.agreement_id).status == "done"

    harness.clock.now = local_ms(2026, 12, 10, 11, 30)
    service.fire_due()
    daily_rows = [
        row
        for row in harness.scheduler.queue.list_for_user("u1")
        if row["agreement_id"] == daily.agreement_id
    ]
    # 12-07 fired on time; only the latest missed firing (12-10) is caught up.
    assert sorted(row["scheduled_at_ms"] for row in daily_rows) == [
        local_ms(2026, 12, 7, 11),
        local_ms(2026, 12, 10, 11),
    ]
    assert service.get("u1", daily.agreement_id).next_run_at_ms == local_ms(2026, 12, 11, 11)
