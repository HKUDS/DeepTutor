"""Regression coverage for whole-series calendar rescheduling."""

from datetime import date, timedelta
from pathlib import Path

import pytest

from deeptutor.services.calendar.models import EventInput, EventPatch, EventPatchRequest
from deeptutor.services.calendar.recurrence import parse_instant
from deeptutor.services.calendar.store import CalendarStore


@pytest.mark.parametrize(
    "target_start,target_end,expected",
    [
        (
            "2026-03-30T06:00:00Z",
            "2026-03-30T07:00:00Z",
            ["2026-03-23T07:00:00Z", "2026-03-30T06:00:00Z", "2026-04-06T06:00:00Z"],
        ),
        (
            "2026-03-30T08:00:00Z",
            "2026-03-30T09:00:00Z",
            ["2026-03-23T09:00:00Z", "2026-03-30T08:00:00Z", "2026-04-06T08:00:00Z"],
        ),
        (
            "2026-03-29T06:00:00Z",
            "2026-03-29T07:00:00Z",
            ["2026-03-22T07:00:00Z", "2026-03-29T06:00:00Z", "2026-04-05T06:00:00Z"],
        ),
    ],
)
def test_series_drag_uses_calendar_days_not_rounded_negative_timedelta(
    tmp_path: Path, target_start: str, target_end: str, expected: list[str]
) -> None:
    """A backwards hour must not silently turn Monday sessions into Sundays."""
    store = CalendarStore(tmp_path / "calendar.sqlite")
    event = store.create(
        EventInput(
            title="Monday class",
            start="2026-03-23T08:00:00Z",
            end="2026-03-23T09:00:00Z",
            tzid="Europe/Berlin",
            rrule="FREQ=WEEKLY;COUNT=3;BYDAY=MO",
        )
    )["event"]
    store.update(
        event.id,
        EventPatchRequest(
            changes=EventPatch(start=target_start, end=target_end),
            scope="all",
            occurrence="2026-03-30T07:00:00Z",
        ),
    )
    rows = CalendarStore(store.path).occurrences(
        parse_instant("2026-03-20T00:00:00Z"),
        parse_instant("2026-04-10T00:00:00Z"),
        "Europe/Berlin",
    )["occurrences"]
    assert [row.start for row in rows] == expected
    assert len(rows) == 3
    assert all(
        (parse_instant(row.end) - parse_instant(row.start)).total_seconds() == 3600 for row in rows
    )


def _monthly(store: CalendarStore, start: str, rule: str) -> str:
    """An all-day event repeating on the same weekday of every month."""
    return store.create(
        EventInput(
            title="Department seminar",
            start=start,
            end=(date.fromisoformat(start) + timedelta(days=1)).isoformat(),
            all_day=True,
            tzid="Europe/Berlin",
            rrule=rule,
        )
    )["event"].id


def _days(store: CalendarStore) -> list[str]:
    rows = store.occurrences(
        parse_instant("2026-08-01T00:00:00Z"),
        parse_instant("2027-04-01T00:00:00Z"),
        "Europe/Berlin",
    )["occurrences"]
    return [row.start for row in rows]


@pytest.mark.parametrize(
    "start,rule,occurrence,target,expected",
    [
        # The day after the first Monday can be the second Tuesday.
        (
            "2026-12-07",
            "1MO",
            "2026-12-07",
            "2026-12-08",
            ["2026-12-08", "2027-01-12", "2027-02-09"],
        ),
        # The dropped occurrence decides, and every month follows it.
        (
            "2026-12-07",
            "1MO",
            "2027-01-04",
            "2027-01-05",
            ["2026-12-01", "2027-01-05", "2027-02-02"],
        ),
        # A week later keeps the weekday and changes only its position.
        (
            "2026-12-14",
            "2MO",
            "2026-12-14",
            "2026-12-21",
            ["2026-12-21", "2027-01-18", "2027-02-15"],
        ),
        # The last Monday moved into the next month, from a later occurrence.
        (
            "2026-10-26",
            "-1MO",
            "2026-11-30",
            "2026-12-01",
            ["2026-11-03", "2026-12-01", "2027-01-05"],
        ),
        # A weekday that is still the last of its month stays "last".
        (
            "2026-12-28",
            "-1MO",
            "2026-12-28",
            "2026-12-29",
            ["2026-12-29", "2027-01-26", "2027-02-23"],
        ),
        # Not every month has a fifth weekday, so the 29th to 31st become "last".
        (
            "2026-09-28",
            "4MO",
            "2026-09-28",
            "2026-09-29",
            ["2026-09-29", "2026-10-27", "2026-11-24"],
        ),
    ],
)
def test_moving_a_monthly_weekday_series_keeps_every_occurrence(
    tmp_path: Path, start: str, rule: str, occurrence: str, target: str, expected: list[str]
) -> None:
    store = CalendarStore(tmp_path / "calendar.sqlite")
    series = _monthly(store, start, f"FREQ=MONTHLY;BYDAY={rule};COUNT=3")
    store.update(
        series,
        EventPatchRequest(
            changes=EventPatch(
                start=target, end=(date.fromisoformat(target) + timedelta(days=1)).isoformat()
            ),
            scope="all",
            occurrence=occurrence,
        ),
    )
    assert _days(store) == expected


def test_moving_following_monthly_weekday_occurrences_keeps_the_moved_one(tmp_path: Path) -> None:
    store = CalendarStore(tmp_path / "calendar.sqlite")
    series = _monthly(store, "2026-11-02", "FREQ=MONTHLY;BYDAY=1MO;COUNT=4")
    store.update(
        series,
        EventPatchRequest(
            changes=EventPatch(start="2026-12-08", end="2026-12-09"),
            scope="following",
            occurrence="2026-12-07",
        ),
    )
    assert _days(store) == ["2026-11-02", "2026-12-08", "2027-01-12", "2027-02-09"]


def test_moving_a_timed_monthly_weekday_series_keeps_its_local_time(tmp_path: Path) -> None:
    store = CalendarStore(tmp_path / "calendar.sqlite")
    series = store.create(
        EventInput(
            title="Office hours",
            start="2026-10-05T07:00:00Z",
            end="2026-10-05T08:00:00Z",
            tzid="Europe/Berlin",
            rrule="FREQ=MONTHLY;BYDAY=1MO;COUNT=3",
        )
    )["event"].id
    # Monday 09:00 to Tuesday 10:00, dropped after the clocks went back.
    store.update(
        series,
        EventPatchRequest(
            changes=EventPatch(start="2026-12-08T09:00:00Z", end="2026-12-08T10:00:00Z"),
            scope="all",
            occurrence="2026-12-07T08:00:00Z",
        ),
    )
    assert _days(store) == [
        "2026-10-13T08:00:00Z",
        "2026-11-10T09:00:00Z",
        "2026-12-08T09:00:00Z",
    ]
