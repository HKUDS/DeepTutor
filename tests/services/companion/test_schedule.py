from __future__ import annotations

import pytest

from deeptutor.services.companion.agreements import same_agreement
from deeptutor.services.companion.contracts import AgreementSchedule
from deeptutor.services.companion.schedule import (
    in_quiet_hours,
    latest_run_at_or_before,
    next_run_at_ms,
    quiet_hours_end_ms,
    validate_schedule,
)

from .conftest import TZ, local_ms


def test_daily_next_run_uses_the_schedule_zone() -> None:
    daily = AgreementSchedule(kind="daily", tz=TZ, local_time="20:00")
    assert next_run_at_ms(daily, local_ms(2026, 12, 7, 10)) == local_ms(2026, 12, 7, 20)
    assert next_run_at_ms(daily, local_ms(2026, 12, 7, 20)) == local_ms(2026, 12, 8, 20)


def test_weekly_next_and_latest_run() -> None:
    weekly = AgreementSchedule(kind="weekly", tz=TZ, local_time="09:00", weekdays=(6,))
    # 2026-12-07 is a Monday; the next Sunday is 12-13.
    assert next_run_at_ms(weekly, local_ms(2026, 12, 7, 10)) == local_ms(2026, 12, 13, 9)
    assert latest_run_at_or_before(weekly, local_ms(2026, 12, 7, 10)) == local_ms(2026, 12, 6, 9)


def test_once_has_no_next_run_after_it_passed() -> None:
    once = AgreementSchedule(kind="once", tz=TZ, at_ms=local_ms(2026, 12, 7, 12))
    assert next_run_at_ms(once, local_ms(2026, 12, 7, 10)) == local_ms(2026, 12, 7, 12)
    assert next_run_at_ms(once, local_ms(2026, 12, 7, 13)) is None


@pytest.mark.parametrize(
    "schedule",
    [
        AgreementSchedule(kind="daily", tz="", local_time="08:00"),
        AgreementSchedule(kind="daily", tz="Mars/Base", local_time="08:00"),
        AgreementSchedule(kind="daily", tz=TZ, local_time="25:00"),
        AgreementSchedule(kind="weekly", tz=TZ, local_time="08:00"),
        AgreementSchedule(kind="once", tz=TZ),
    ],
)
def test_invalid_schedules_are_rejected(schedule: AgreementSchedule) -> None:
    with pytest.raises(ValueError):
        validate_schedule(schedule)


def test_same_agreement_ignores_spacing_and_punctuation() -> None:
    daily = AgreementSchedule(kind="daily", tz=TZ, local_time="20:00")
    assert same_agreement("复习 线代。", daily, "复习线代", daily)
    other = AgreementSchedule(kind="daily", tz=TZ, local_time="21:00")
    assert not same_agreement("复习线代", daily, "复习线代", other)


def test_quiet_hours_cross_midnight() -> None:
    assert in_quiet_hours(local_ms(2026, 12, 7, 23, 30), TZ, "23:00", "08:00")
    assert in_quiet_hours(local_ms(2026, 12, 8, 7, 59), TZ, "23:00", "08:00")
    assert not in_quiet_hours(local_ms(2026, 12, 8, 8, 0), TZ, "23:00", "08:00")
    assert not in_quiet_hours(local_ms(2026, 12, 8, 3), TZ, "08:00", "08:00")
    assert quiet_hours_end_ms(local_ms(2026, 12, 7, 23, 30), TZ, "08:00") == local_ms(
        2026, 12, 8, 8
    )
