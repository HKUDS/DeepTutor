"""RFC 5545 .ics parsing, idempotent import, read-only subscriptions and SSRF guards."""

from __future__ import annotations

from datetime import datetime, timezone
import socket

import httpx
import pytest

from deeptutor.services import net_policy
from deeptutor.services.calendar.ics import parse_calendar, render_calendar
from deeptutor.services.calendar.models import (
    EventInput,
    EventPatch,
    EventPatchRequest,
)
from deeptutor.services.calendar.store import CalendarStore
from deeptutor.services.calendar.subscription import (
    fetch_subscription_ics,
    normalize_subscription_url,
    validate_subscription_url,
)


@pytest.fixture
def store(tmp_path):
    return CalendarStore(tmp_path / "calendar.sqlite")


def test_round_trip_export_and_import_preserves_series_overrides_and_reminders(store, tmp_path):
    # 1. Zoned recurring series with one edited override and one deleted occurrence
    series = store.create(
        EventInput(
            title="Linear Algebra",
            notes="Bring notebook; chapter 3, section 2",
            location="Room 101, Building A",
            start="2026-03-22T08:00:00Z",
            end="2026-03-22T09:30:00Z",
            tzid="Europe/Berlin",
            rrule="FREQ=WEEKLY;COUNT=4",
            reminders=[30, 0],
        )
    )["event"]
    store.update(
        series.id,
        EventPatchRequest(
            changes=EventPatch(
                title="Linear Algebra (Makeup)",
                start="2026-03-29T10:00:00Z",
                end="2026-03-29T11:30:00Z",
            ),
            scope="this",
            occurrence="2026-03-29T07:00:00Z",
        ),
    )
    store.delete(series.id, "this", "2026-04-05T07:00:00Z")

    # 2. Multi-day all-day event with morning-of reminder (-540 = 09:00)
    store.create(
        EventInput(
            title="Reading Retreat",
            all_day=True,
            start="2026-03-24",
            end="2026-03-26",
            tzid="Europe/Berlin",
            reminders=[-540, 1440],
        )
    )

    calendars, events = store.export()
    ics_text = render_calendar(calendars, events, calendar_name="Spring Term")

    dest = CalendarStore(tmp_path / "imported.sqlite")
    parsed = parse_calendar(ics_text, default_tzid="UTC")
    assert parsed.name == "Spring Term"
    assert parsed.skipped == 0

    result = dest.import_ics(parsed, color="#0f8b6c")
    assert result["calendar"].name == "Spring Term"
    assert result["calendar"].subscribed is False
    # 2 masters + 1 override = 3 imported rows
    assert result["imported"] == 3
    assert result["updated"] == 0

    window = dest.occurrences(
        datetime(2026, 3, 20, tzinfo=timezone.utc),
        datetime(2026, 4, 20, tzinfo=timezone.utc),
        "Europe/Berlin",
    )["occurrences"]
    titles_and_starts = [(o.title, o.start, o.source) for o in window]
    assert titles_and_starts == [
        ("Linear Algebra", "2026-03-22T08:00:00Z", "import"),
        ("Reading Retreat", "2026-03-24", "import"),
        ("Linear Algebra (Makeup)", "2026-03-29T10:00:00Z", "import"),
        # 2026-04-05 was deleted via EXDATE
        ("Linear Algebra", "2026-04-12T07:00:00Z", "import"),
    ]
    all_day_occ = next(o for o in window if o.all_day)
    assert all_day_occ.end == "2026-03-26"
    assert all_day_occ.reminders == [-540, 1440]

    timed_occ = next(o for o in window if o.title == "Linear Algebra")
    assert timed_occ.notes == "Bring notebook; chapter 3, section 2"
    assert timed_occ.location == "Room 101, Building A"
    assert timed_occ.reminders == [0, 30]


def test_google_and_outlook_quirks_windows_tz_cancelled_orphan_and_valarm_description():
    ics_text = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "X-WR-CALNAME:My Google Calendar",
            "X-WR-TIMEZONE:Asia/Tokyo",
            # Cancelled override appears BEFORE master and must add EXDATE to master
            "BEGIN:VEVENT",
            "UID:series-1@google.com",
            "RECURRENCE-ID;TZID=Tokyo Standard Time:20260508T090000",
            "DTSTART;TZID=Tokyo Standard Time:20260508T090000",
            "DTEND;TZID=Tokyo Standard Time:20260508T100000",
            "STATUS:CANCELLED",
            "SUMMARY:Morning Standup",
            "END:VEVENT",
            # Master with Windows TZID, DURATION, and VALARM containing its own DESCRIPTION
            "BEGIN:VEVENT",
            "UID:series-1@google.com",
            'DTSTART;TZID="Tokyo Standard Time":20260501T090000',
            "DURATION:PT45M",
            "RRULE:FREQ=WEEKLY;COUNT=3;X-GOOGLE-FOO=BAR",
            "SUMMARY:Morning Standup",
            "DESCRIPTION:Actual meeting notes",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "DESCRIPTION:This alarm text must not overwrite event notes",
            "TRIGGER:-PT15M",
            "END:VALARM",
            "END:VEVENT",
            # Cancelled standalone event -> skipped
            "BEGIN:VEVENT",
            "UID:cancelled-single@google.com",
            "DTSTART:20260502T010000Z",
            "DTEND:20260502T020000Z",
            "STATUS:CANCELLED",
            "SUMMARY:Cancelled Event",
            "END:VEVENT",
            # Orphan RECURRENCE-ID without master in feed -> kept as standalone event
            "BEGIN:VEVENT",
            "UID:old-series@google.com",
            "RECURRENCE-ID:20260503T030000Z",
            "DTSTART:20260504T040000Z",
            "SUMMARY:Rescheduled Single Instance",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    parsed = parse_calendar(ics_text, default_tzid="UTC")
    assert parsed.name == "My Google Calendar"
    assert len(parsed.masters) == 2

    standup = next(m for m in parsed.masters if m.uid == "series-1@google.com")
    assert standup.tzid == "Asia/Tokyo"
    assert standup.start == "2026-05-01T00:00:00Z"
    assert standup.end == "2026-05-01T00:45:00Z"
    assert standup.notes == "Actual meeting notes"
    assert standup.reminders == [15]
    assert standup.exdates == ["2026-05-08T00:00:00Z"]

    orphan = next(m for m in parsed.masters if m.title == "Rescheduled Single Instance")
    assert orphan.rrule is None
    assert orphan.start == "2026-05-04T04:00:00Z"
    assert orphan.end == "2026-05-04T04:30:00Z"


def test_reimport_is_idempotent_and_preserves_local_color(store):
    first_ics = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "BEGIN:VEVENT",
            "UID:evt-1@google.com",
            "DTSTART:20260601T100000Z",
            "DTEND:20260601T110000Z",
            "SUMMARY:Draft Title",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    res1 = store.import_ics(parse_calendar(first_ics), calendar_id="default")
    assert (res1["imported"], res1["updated"]) == (1, 0)

    # User customises event color locally
    occ = store.occurrences(
        datetime(2026, 6, 1, tzinfo=timezone.utc),
        datetime(2026, 6, 2, tzinfo=timezone.utc),
        "UTC",
    )["occurrences"][0]
    store.update(occ.event_id, EventPatchRequest(changes=EventPatch(color="#e03e3e")))

    # Re-importing identical ICS reports 0 imported, 0 updated
    res2 = store.import_ics(parse_calendar(first_ics), calendar_id="default")
    assert (res2["imported"], res2["updated"]) == (0, 0)

    # Re-importing with updated title updates in place without duplicating or losing color
    second_ics = first_ics.replace("SUMMARY:Draft Title", "SUMMARY:Final Title")
    res3 = store.import_ics(parse_calendar(second_ics), calendar_id="default")
    assert (res3["imported"], res3["updated"]) == (0, 1)

    after = store.occurrences(
        datetime(2026, 6, 1, tzinfo=timezone.utc),
        datetime(2026, 6, 2, tzinfo=timezone.utc),
        "UTC",
    )["occurrences"]
    assert len(after) == 1
    assert after[0].title == "Final Title"
    assert after[0].color == "#e03e3e"


def test_subscription_reconciliation_prunes_deleted_and_enforces_read_only(store):
    feed_v1 = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "X-WR-CALNAME:Google Work",
            "BEGIN:VEVENT",
            "UID:keep@google.com",
            "DTSTART:20260701T090000Z",
            "DTEND:20260701T100000Z",
            "SUMMARY:1:1 Sync",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:drop@google.com",
            "DTSTART:20260702T090000Z",
            "DTEND:20260702T100000Z",
            "SUMMARY:Temporary Hold",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    sub = store.create_subscription(
        url="https://calendar.google.com/calendar/ical/secret/basic.ics",
        tzid="UTC",
        parsed=parse_calendar(feed_v1),
        etag='"v1"',
    )
    cal = sub["calendar"]
    assert cal.subscribed is True
    assert cal.name == "Google Work"
    assert sub["imported"] == 2

    # Subscribed calendar is strictly read-only for manual edits and imports
    occ = store.occurrences(
        datetime(2026, 7, 1, tzinfo=timezone.utc),
        datetime(2026, 7, 3, tzinfo=timezone.utc),
        "UTC",
    )["occurrences"][0]
    with pytest.raises(ValueError, match="read-only"):
        store.create(
            EventInput(
                calendar_id=cal.id,
                title="Nope",
                start="2026-07-01T12:00:00Z",
                end="2026-07-01T13:00:00Z",
            )
        )
    with pytest.raises(ValueError, match="read-only"):
        store.update(occ.event_id, EventPatchRequest(changes=EventPatch(title="Edit")))
    with pytest.raises(ValueError, match="read-only"):
        store.delete(occ.event_id)
    with pytest.raises(ValueError, match="read-only"):
        store.link_task(occ.event_id, None, "card-1", "")
    with pytest.raises(ValueError, match="read-only"):
        store.import_ics(parse_calendar(feed_v1), calendar_id=cal.id)

    # Upstream feed updates one event and removes the other
    feed_v2 = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "BEGIN:VEVENT",
            "UID:keep@google.com",
            "DTSTART:20260701T090000Z",
            "DTEND:20260701T100000Z",
            "SUMMARY:1:1 Sync (Updated)",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    synced = store.apply_subscription_sync(cal.id, parsed=parse_calendar(feed_v2), etag='"v2"')
    assert (synced["imported"], synced["updated"], synced["removed"]) == (0, 1, 1)

    # Sync error preserves cached events
    errored = store.record_subscription_error(cal.id, "Upstream HTTP 503")
    assert errored.sync_error == "Upstream HTTP 503"
    remaining = store.occurrences(
        datetime(2026, 7, 1, tzinfo=timezone.utc),
        datetime(2026, 7, 3, tzinfo=timezone.utc),
        "UTC",
    )["occurrences"]
    assert [o.title for o in remaining] == ["1:1 Sync (Updated)"]

    # Unsubscribing deletes the calendar and all synced events
    store.delete_calendar(cal.id)
    assert (
        store.occurrences(
            datetime(2026, 7, 1, tzinfo=timezone.utc),
            datetime(2026, 7, 3, tzinfo=timezone.utc),
            "UTC",
        )["occurrences"]
        == []
    )


def test_ssrf_url_validation_and_redirect_guard(monkeypatch):
    assert (
        normalize_subscription_url("webcal://calendar.google.com/basic.ics")
        == "https://calendar.google.com/basic.ics"
    )
    with pytest.raises(ValueError, match="http, https, and webcal"):
        validate_subscription_url("file:///etc/passwd")
    with pytest.raises(ValueError, match="credentials or fragments"):
        validate_subscription_url("https://user:secret@calendar.google.com/basic.ics")

    def fake_getaddrinfo(host, port, family=0, socktype=0):
        mapping = {
            "calendar.example.com": "93.184.216.34",
            "loopback.example.com": "127.0.0.1",
            "metadata.example.com": "169.254.169.254",
            "lan.example.com": "192.168.1.20",
        }
        ip = mapping[host]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(
        net_policy,
        "current_policy",
        lambda: net_policy.NetPolicy(protection_enabled=True, synthetic=()),
    )

    assert (
        validate_subscription_url("webcal://calendar.example.com/feed.ics")
        == "https://calendar.example.com/feed.ics"
    )
    for blocked in ("loopback.example.com", "metadata.example.com", "lan.example.com"):
        with pytest.raises(ValueError, match="Blocked calendar host"):
            validate_subscription_url(f"https://{blocked}/feed.ics")


@pytest.mark.asyncio
async def test_fetch_subscription_blocks_redirect_to_loopback_and_supports_304(monkeypatch):
    def fake_getaddrinfo(host, port, family=0, socktype=0):
        ip = "127.0.0.1" if host == "internal.local" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/redirect-ssrf":
            return httpx.Response(302, headers={"Location": "http://internal.local/admin"})
        if request.headers.get("If-None-Match") == '"etag-1"':
            return httpx.Response(304, headers={"ETag": '"etag-1"'})
        return httpx.Response(
            200,
            headers={"ETag": '"etag-1"'},
            content=b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n",
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(transport=transport, **kwargs),
    )

    with pytest.raises(ValueError, match="Blocked calendar host"):
        await fetch_subscription_ics("https://calendar.example.com/redirect-ssrf")

    first = await fetch_subscription_ics("https://calendar.example.com/basic.ics")
    assert not first.not_modified
    assert first.etag == '"etag-1"'
    assert "BEGIN:VCALENDAR" in first.content

    cached = await fetch_subscription_ics("https://calendar.example.com/basic.ics", etag='"etag-1"')
    assert cached.not_modified is True
