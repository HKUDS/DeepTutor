"""HTTP calendar export: content type, disposition, filtering and isolation."""

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import auth, calendar, task_board
from deeptutor.services.auth import TokenPayload
from deeptutor.services.calendar.subscription import FetchedFeed
from deeptutor.services.workspace.activity import WorkspaceActivityMiddleware
from tests.multi_user.conftest import mu_isolated_root as mu_isolated_root


@pytest.fixture
def client(mu_isolated_root, monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    monkeypatch.setattr(
        auth,
        "decode_token",
        lambda token: (
            TokenPayload(username=token, role="user", user_id=token)
            if token in {"alice", "bob"}
            else None
        ),
    )
    app = FastAPI()
    app.add_middleware(WorkspaceActivityMiddleware)
    for router, prefix in [
        (calendar.router, "/api/calendar"),
        (task_board.router, "/api/task-board"),
    ]:
        app.include_router(
            router, prefix=prefix, dependencies=[Depends(auth.require_learning_surface)]
        )
    with TestClient(app) as item:
        yield item


def h(user="alice"):
    return {"Authorization": f"Bearer {user}"}


def event(**extra):
    return {
        "title": "Private",
        "start": "2026-10-17T01:00:00Z",
        "end": "2026-10-17T02:00:00Z",
        **extra,
    }


def test_export_requires_auth(client):
    assert client.get("/api/calendar/export.ics").status_code == 401


def test_export_content_type_and_disposition(client):
    client.post("/api/calendar/events", headers=h(), json=event(title="Algebra"))
    response = client.get("/api/calendar/export.ics", headers=h())
    assert response.status_code == 200, response.text
    content_type = response.headers["content-type"].lower()
    assert "text/calendar" in content_type
    assert "charset=utf-8" in content_type
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert 'filename="deeptutor.ics"' in disposition
    assert "filename*=UTF-8''" in disposition
    assert response.content.startswith(b"BEGIN:VCALENDAR\r\n")
    assert b"SUMMARY:Algebra" in response.content


def test_export_calendar_id_filter_and_unknown_404(client):
    client.post("/api/calendar/events", headers=h(), json=event(title="Default class"))
    created = client.post(
        "/api/calendar/calendars", headers=h(), json={"name": "School", "color": "#112233"}
    )
    assert created.status_code == 201, created.text
    school_id = created.json()["calendar"]["id"]
    client.post(
        "/api/calendar/events",
        headers=h(),
        json=event(title="School class", calendar_id=school_id),
    )
    school = client.get("/api/calendar/export.ics", headers=h(), params={"calendar_id": school_id})
    assert school.status_code == 200, school.text
    assert b"SUMMARY:School class" in school.content
    assert b"SUMMARY:Default class" not in school.content
    assert "filename=" in school.headers["content-disposition"]
    missing = client.get("/api/calendar/export.ics", headers=h(), params={"calendar_id": "missing"})
    assert missing.status_code == 404


def test_export_does_not_include_another_users_events(client):
    client.post("/api/calendar/events", headers=h(), json=event(title="Alice only"))
    client.post("/api/calendar/events", headers=h("bob"), json=event(title="Bob only"))
    alice = client.get("/api/calendar/export.ics", headers=h())
    bob = client.get("/api/calendar/export.ics", headers=h("bob"))
    assert alice.status_code == bob.status_code == 200
    assert b"SUMMARY:Alice only" in alice.content
    assert b"SUMMARY:Bob only" not in alice.content
    assert b"SUMMARY:Bob only" in bob.content
    assert b"SUMMARY:Alice only" not in bob.content


def test_import_ics_into_existing_and_new_calendar_and_isolates_accounts(client):
    ics_payload = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "X-WR-CALNAME:Google Study",
            "BEGIN:VEVENT",
            "UID:gcal-1@google.com",
            "DTSTART:2026-10-17T03:00:00Z".replace("-", ""),
            "DTEND:2026-10-17T04:00:00Z".replace("-", ""),
            "SUMMARY:Imported Lecture",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    assert client.post("/api/calendar/import", json={"content": ics_payload}).status_code == 401

    invalid = client.post("/api/calendar/import", headers=h(), json={"content": "NOT AN ICS"})
    assert invalid.status_code == 400

    res = client.post(
        "/api/calendar/import",
        headers=h(),
        json={"content": ics_payload, "color": "#0f8b6c"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["calendar"]["name"] == "Google Study"
    assert body["calendar"]["subscribed"] is False
    assert body["imported"] == 1

    # Bob cannot see Alice's imported calendar or event
    bob_cals = client.get("/api/calendar/calendars", headers=h("bob")).json()["calendars"]
    assert all(c["name"] != "Google Study" for c in bob_cals)
    bob_events = client.get(
        "/api/calendar/events",
        headers=h("bob"),
        params={"start": "2026-10-17T00:00:00Z", "end": "2026-10-18T00:00:00Z"},
    ).json()["occurrences"]
    assert bob_events == []


def test_subscribe_and_sync_feed_redacts_secret_url_and_blocks_edits(client, monkeypatch):
    feeds = [
        "\r\n".join(
            [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "X-WR-CALNAME:Google Personal",
                "BEGIN:VEVENT",
                "UID:sub-1@google.com",
                "DTSTART:20261017T050000Z",
                "DTEND:20261017T060000Z",
                "SUMMARY:Doctor Appointment",
                "END:VEVENT",
                "END:VCALENDAR",
            ]
        ),
        "\r\n".join(
            [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "X-WR-CALNAME:Google Personal",
                "BEGIN:VEVENT",
                "UID:sub-1@google.com",
                "DTSTART:20261017T050000Z",
                "DTEND:20261017T060000Z",
                "SUMMARY:Doctor Appointment (Confirmed)",
                "END:VEVENT",
                "END:VCALENDAR",
            ]
        ),
    ]

    async def fake_fetch(url: str, *, etag=None, last_modified=None):
        assert "private-secret-token" in url
        return FetchedFeed(not_modified=False, content=feeds.pop(0), etag='"e1"')

    monkeypatch.setattr(calendar, "fetch_subscription_ics", fake_fetch)

    secret_url = "webcal://calendar.google.com/calendar/ical/alice/private-secret-token/basic.ics"
    assert client.post("/api/calendar/subscriptions", json={"url": secret_url}).status_code == 401

    created = client.post(
        "/api/calendar/subscriptions",
        headers=h(),
        json={"url": secret_url, "color": "#8a5cc2"},
    )
    assert created.status_code == 201, created.text
    sub_cal = created.json()["calendar"]
    assert sub_cal["name"] == "Google Personal"
    assert sub_cal["subscribed"] is True
    assert "private-secret-token" not in created.text

    # Listing calendars never leaks the secret subscription URL
    listed = client.get("/api/calendar/calendars", headers=h())
    assert "private-secret-token" not in listed.text

    # Read-only: creating or deleting events on the subscribed calendar returns 400
    occ = client.get(
        "/api/calendar/events",
        headers=h(),
        params={"start": "2026-10-17T00:00:00Z", "end": "2026-10-18T00:00:00Z"},
    ).json()["occurrences"][0]
    assert occ["title"] == "Doctor Appointment"
    assert client.delete(f"/api/calendar/events/{occ['event_id']}", headers=h()).status_code == 400

    # Bob cannot sync Alice's subscribed calendar
    assert (
        client.post(f"/api/calendar/calendars/{sub_cal['id']}/sync", headers=h("bob")).status_code
        == 404
    )

    # Alice syncs and receives the updated event
    synced = client.post(f"/api/calendar/calendars/{sub_cal['id']}/sync", headers=h())
    assert synced.status_code == 200, synced.text
    assert synced.json()["updated"] == 1
    occ_after = client.get(
        "/api/calendar/events",
        headers=h(),
        params={"start": "2026-10-17T00:00:00Z", "end": "2026-10-18T00:00:00Z"},
    ).json()["occurrences"][0]
    assert occ_after["title"] == "Doctor Appointment (Confirmed)"
