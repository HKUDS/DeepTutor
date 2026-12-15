"""Schedule arithmetic for agreements. Pure functions, no storage.

Every time is interpreted in the schedule's own IANA zone, never the server's.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from deeptutor.services.companion.contracts import AgreementSchedule


def parse_hhmm(value: str | None) -> tuple[int, int]:
    if not value:
        raise ValueError("a local time (HH:MM) is required")
    hour_s, _, minute_s = value.strip().partition(":")
    try:
        hour, minute = int(hour_s), int(minute_s or 0)
    except ValueError:
        raise ValueError(f"invalid local time: {value!r}") from None
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError(f"invalid local time: {value!r}")
    return hour, minute


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:
        raise ValueError(f"unknown timezone {name!r}") from None


def validate_schedule(schedule: AgreementSchedule) -> None:
    """Raise ``ValueError`` when the schedule cannot be computed."""
    if not schedule.tz:
        raise ValueError("timezone is required")
    zone(schedule.tz)
    if schedule.kind == "once":
        if not schedule.at_ms or schedule.at_ms <= 0:
            raise ValueError("a once schedule needs at_ms")
        return
    if schedule.kind not in ("daily", "weekly"):
        raise ValueError(f"unknown schedule kind {schedule.kind!r}")
    parse_hhmm(schedule.local_time)
    if schedule.kind == "weekly":
        if not schedule.weekdays or any(day not in range(7) for day in schedule.weekdays):
            raise ValueError("a weekly schedule needs weekdays in 0..6")


def normalize_content(text: str) -> str:
    return "".join(text.split()).rstrip("。.!！~～").lower()


def same_agreement(
    a_content: str, a: AgreementSchedule, b_content: str, b: AgreementSchedule
) -> bool:
    """Same thing at the same time: the de-duplication rule for agreements."""
    if normalize_content(a_content) != normalize_content(b_content) or a.kind != b.kind:
        return False
    if a.kind == "once":
        return a.at_ms == b.at_ms
    return a.local_time == b.local_time and tuple(sorted(a.weekdays)) == tuple(sorted(b.weekdays))


def _occurrence(day, hour: int, minute: int, tz: ZoneInfo) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz).timestamp() * 1000)


def next_run_at_ms(schedule: AgreementSchedule, after_ms: int) -> int | None:
    """First firing strictly after ``after_ms``; ``None`` when there is none."""
    validate_schedule(schedule)
    if schedule.kind == "once":
        assert schedule.at_ms is not None
        return schedule.at_ms if schedule.at_ms > after_ms else None
    tz = zone(schedule.tz)
    hour, minute = parse_hhmm(schedule.local_time)
    start = datetime.fromtimestamp(after_ms / 1000, tz=tz).date()
    for offset in range(0, 9):
        day = start + timedelta(days=offset)
        if schedule.kind == "weekly" and day.weekday() not in schedule.weekdays:
            continue
        candidate = _occurrence(day, hour, minute, tz)
        if candidate > after_ms:
            return candidate
    return None  # unreachable for a valid schedule


def latest_run_at_or_before(schedule: AgreementSchedule, at_ms: int) -> int | None:
    """Most recent firing at or before ``at_ms`` (periodic schedules only)."""
    validate_schedule(schedule)
    if schedule.kind == "once":
        assert schedule.at_ms is not None
        return schedule.at_ms if schedule.at_ms <= at_ms else None
    tz = zone(schedule.tz)
    hour, minute = parse_hhmm(schedule.local_time)
    start = datetime.fromtimestamp(at_ms / 1000, tz=tz).date()
    for offset in range(0, 9):
        day = start - timedelta(days=offset)
        if schedule.kind == "weekly" and day.weekday() not in schedule.weekdays:
            continue
        candidate = _occurrence(day, hour, minute, tz)
        if candidate <= at_ms:
            return candidate
    return None


def in_quiet_hours(at_ms: int, tz_name: str, quiet_start: str, quiet_end: str) -> bool:
    """Whether ``at_ms`` falls in the local quiet window (may cross midnight)."""
    start = parse_hhmm(quiet_start)
    end = parse_hhmm(quiet_end)
    if start == end:
        return False
    local = datetime.fromtimestamp(at_ms / 1000, tz=zone(tz_name))
    now = (local.hour, local.minute)
    if start < end:
        return start <= now < end
    return now >= start or now < end


def quiet_hours_end_ms(at_ms: int, tz_name: str, quiet_end: str) -> int:
    """The first local ``quiet_end`` strictly after ``at_ms``."""
    tz = zone(tz_name)
    hour, minute = parse_hhmm(quiet_end)
    day = datetime.fromtimestamp(at_ms / 1000, tz=tz).date()
    for offset in range(0, 2):
        candidate = _occurrence(day + timedelta(days=offset), hour, minute, tz)
        if candidate > at_ms:
            return candidate
    return _occurrence(day + timedelta(days=2), hour, minute, tz)


__all__ = [
    "in_quiet_hours",
    "latest_run_at_or_before",
    "next_run_at_ms",
    "normalize_content",
    "parse_hhmm",
    "quiet_hours_end_ms",
    "same_agreement",
    "validate_schedule",
    "zone",
]
