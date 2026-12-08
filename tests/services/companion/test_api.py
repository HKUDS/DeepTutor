from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import companion as companion_router
from deeptutor.services.companion.companions import CompanionInfo, StaticCompanionDirectory
from deeptutor.services.companion.mocks import MockBrain, MockDelivery
from deeptutor.services.companion.runtime import CompanionScheduler
from deeptutor.services.companion.store import CompanionStore

from .conftest import TZ, Clock, local_ms


@pytest.fixture
def api(monkeypatch, tmp_path, clock: Clock):
    scheduler = CompanionScheduler(
        CompanionStore(tmp_path / "companion.sqlite3"),
        StaticCompanionDirectory(
            [CompanionInfo("c1", "u1", daily_cap=5), CompanionInfo("c2", "u2", daily_cap=3)]
        ),
        brain=lambda: MockBrain(),
        delivery=lambda: MockDelivery(cap=5),
        now_ms=clock,
        default_timezone=lambda: TZ,
    )
    user = SimpleNamespace(id="u1", is_admin=False)
    monkeypatch.setattr(companion_router, "_scheduler", lambda: scheduler)
    monkeypatch.setattr(companion_router, "get_current_user", lambda: user)
    app = FastAPI()
    app.include_router(companion_router.router, prefix="/api/companion")
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, user=user, scheduler=scheduler)


def _create(client, content="复习线代", **schedule):
    schedule = schedule or {"kind": "daily", "local_time": "20:30"}
    return client.post("/api/companion/agreements", json={"content": content, "schedule": schedule})


def test_overview_without_companion(api) -> None:
    api.user.id = "nobody"
    body = api.client.get("/api/companion").json()
    assert body == {"companion": None, "settings": None, "agreements": []}
    assert _create(api.client).status_code == 409


def test_create_list_and_dedupe(api) -> None:
    created = _create(api.client)
    assert created.status_code == 200
    body = created.json()
    assert body["status"] == "created"
    agreement = body["agreement"]
    assert agreement["schedule"]["tz"] == TZ  # defaulted to the companion's zone
    assert agreement["source"] == "list"
    assert agreement["trigger_type"] == "reminder"
    assert agreement["next_run_at_ms"] == local_ms(2026, 12, 7, 20, 30)

    assert _create(api.client).json()["status"] == "exists"
    overview = api.client.get("/api/companion").json()
    assert overview["companion"] == {"id": "c1", "daily_cap": 5}
    assert [a["id"] for a in overview["agreements"]] == [agreement["id"]]


def test_create_rejects_bad_input(api) -> None:
    past = _create(api.client, kind="once", at_ms=local_ms(2026, 12, 7, 9))
    assert past.status_code == 422
    bad_time = _create(api.client, kind="daily", local_time="25:00")
    assert bad_time.status_code == 422
    unknown_field = api.client.post(
        "/api/companion/agreements",
        json={"content": "x", "schedule": {"kind": "daily", "local_time": "08:00"}, "who": 1},
    )
    assert unknown_field.status_code == 422


def test_patch_pause_resume_and_reschedule(api) -> None:
    agreement_id = _create(api.client).json()["agreement"]["id"]
    url = f"/api/companion/agreements/{agreement_id}"

    paused = api.client.patch(url, json={"status": "paused"}).json()["agreement"]
    assert paused["status"] == "paused"
    resumed = api.client.patch(url, json={"status": "active"}).json()["agreement"]
    assert resumed["status"] == "active"

    moved = api.client.patch(
        url,
        json={
            "content": "复习线代第三章",
            "schedule": {"kind": "weekly", "local_time": "09:00", "weekdays": [2]},
        },
    ).json()["agreement"]
    assert moved["content"] == "复习线代第三章"
    assert moved["schedule"]["weekdays"] == [2]
    assert moved["next_run_at_ms"] == local_ms(2026, 12, 9, 9)

    assert (
        api.client.patch(
            url, json={"schedule": {"kind": "daily", "local_time": "99:00"}}
        ).status_code
        == 422
    )


def test_other_users_cannot_touch_my_agreements(api) -> None:
    agreement_id = _create(api.client).json()["agreement"]["id"]
    url = f"/api/companion/agreements/{agreement_id}"
    api.user.id = "u2"
    assert api.client.patch(url, json={"status": "paused"}).status_code == 404
    assert api.client.delete(url).status_code == 404
    assert api.client.get("/api/companion/agreements").json() == {"agreements": []}
    api.user.id = "u1"
    assert api.client.delete(url).json() == {"deleted": True}
    assert api.client.delete(url).status_code == 404
    assert api.client.get("/api/companion/agreements").json() == {"agreements": []}


def test_settings_round_trip(api) -> None:
    settings = api.client.get("/api/companion/settings").json()
    assert settings["quiet_start"] == "23:00"
    assert settings["effective_timezone"] == TZ
    assert settings["daily_cap"] == 5

    updated = api.client.put(
        "/api/companion/settings", json={"paused": True, "quiet_start": "22:00", "timezone": "UTC"}
    ).json()
    assert (updated["paused"], updated["quiet_start"], updated["quiet_end"]) == (
        True,
        "22:00",
        "08:00",
    )
    assert updated["effective_timezone"] == "UTC"
    assert (
        api.client.put("/api/companion/settings", json={"timezone": "Mars/Base"}).status_code == 422
    )
    assert (
        api.client.put("/api/companion/settings", json={"quiet_end": "8"}).json()["quiet_end"]
        == "08:00"
    )


@pytest.mark.asyncio
async def test_events_show_why_a_firing_was_skipped(api, clock: Clock) -> None:
    _create(api.client, kind="once", at_ms=local_ms(2026, 12, 7, 10, 30))
    api.client.put("/api/companion/settings", json={"paused": True})
    clock.advance(minutes=31)
    await api.scheduler.tick()
    events = api.client.get("/api/companion/events").json()["events"]
    assert [(e["status"], e["detail"]) for e in events] == [("skipped", "skip_paused")]
