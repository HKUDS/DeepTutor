"""HTTP calendar authentication, account isolation and workspace projections."""

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import auth, calendar, task_board
from deeptutor.services.auth import TokenPayload
from deeptutor.services.workspace import get_content_workspace_service
from deeptutor.services.workspace.activity import WorkspaceActivityMiddleware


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
    with TestClient(app) as c:
        yield c


def h(user="alice"):
    return {"Authorization": f"Bearer {user}"}


def event(**extra):
    return {
        "title": "Private",
        "start": "2026-10-17T01:00:00Z",
        "end": "2026-10-17T02:00:00Z",
        **extra,
    }


def test_export_requires_auth_and_isolates_accounts(client):
    assert client.get("/api/calendar/export.ics").status_code == 401
    created = client.post("/api/calendar/events", headers=h(), json=event(title="Alice private"))
    assert created.status_code == 201, created.text
    alice = client.get("/api/calendar/export.ics", headers=h())
    bob = client.get("/api/calendar/export.ics", headers=h("bob"))
    assert alice.status_code == bob.status_code == 200
    assert b"SUMMARY:Alice private" in alice.content
    assert b"SUMMARY:Alice private" not in bob.content


def test_requires_auth_and_isolates_accounts(client):
    assert client.get("/api/calendar/calendars").status_code == 401
    created = client.post("/api/calendar/events", headers=h(), json=event())
    assert created.status_code == 201, created.text
    id = created.json()["event"]["id"]
    assert (
        client.get("/api/calendar/search", params={"q": "Private"}, headers=h("bob")).json()[
            "events"
        ]
        == []
    )
    assert (
        client.patch(
            f"/api/calendar/events/{id}", headers=h("bob"), json={"changes": {"title": "No"}}
        ).status_code
        == 404
    )
    assert client.delete(f"/api/calendar/events/{id}", headers=h("bob")).status_code == 404


def test_events_account_wide_but_task_links_workspace_scoped(client, as_user):
    with as_user("alice"):
        first = get_content_workspace_service().create_workspace("One")["workspace_id"]
        second = get_content_workspace_service().create_workspace("Two")["workspace_id"]
    card = client.post(
        "/api/task-board/cards", headers=h(), params={"dt_workspace": first}, json={"title": "Task"}
    ).json()["cards"][0]
    assert (
        client.post(
            "/api/calendar/events",
            headers=h(),
            params={"dt_workspace": second},
            json=event(task_id=card["id"], task_workspace_id=first),
        ).status_code
        == 404
    )
    response = client.post(
        "/api/calendar/events",
        headers=h(),
        params={"dt_workspace": first},
        json=event(task_id=card["id"]),
    )
    assert response.status_code == 201, response.text
    assert (
        len(
            client.get(
                "/api/calendar/events",
                headers=h(),
                params={
                    "dt_workspace": second,
                    "start": "2026-10-17T00:00:00Z",
                    "end": "2026-10-18T00:00:00Z",
                },
            ).json()["occurrences"]
        )
        == 1
    )


def test_layer_reads_empty_workspace(client):
    response = client.get(
        "/api/calendar/layers",
        headers=h(),
        params={
            "start": "2026-10-17T00:00:00Z",
            "end": "2026-10-18T00:00:00Z",
            "tz": "Asia/Shanghai",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "workspace_id": "",
        "reviews": [],
        "automations": [],
        "footprints": [],
    }


@pytest.mark.parametrize(
    "params",
    [
        {"tz": "Not/AZone"},
        {"start": "yesterday"},
        {"end": "2026-01-01T00:00:00Z"},
        {"end": "2030-01-01T00:00:00Z"},
    ],
)
def test_bad_ranges_rejected(client, params):
    response = client.get(
        "/api/calendar/events",
        headers=h(),
        params={"start": "2026-10-17T00:00:00Z", "end": "2026-10-18T00:00:00Z", **params},
    )
    assert response.status_code == 400


def test_forecast_and_footprints_do_not_leak_between_workspaces(client, as_user):
    import sqlite3

    from deeptutor.services.calendar.recurrence import parse_instant
    from deeptutor.services.session import get_sqlite_session_store
    from deeptutor.services.workspace.context import workspace_context

    stamp = parse_instant("2026-10-16T17:00:00Z").timestamp()
    with as_user("alice"):
        first = get_content_workspace_service().create_workspace("Learning")["workspace_id"]
        second = get_content_workspace_service().create_workspace("Private")["workspace_id"]
        with workspace_context(first):
            store = get_sqlite_session_store()
            with sqlite3.connect(store.db_path) as db:
                db.execute(
                    "INSERT INTO sessions(id,title,created_at,updated_at) VALUES(?,?,?,?)",
                    ("s", "Calculus", stamp, stamp),
                )
                db.execute(
                    "INSERT INTO messages(session_id,role,content,created_at) VALUES(?,?,?,?)",
                    ("s", "user", "Study", stamp),
                )
                db.execute(
                    "INSERT INTO notebook_entries(origin_ref,question_id,question,created_at,updated_at,is_correct) VALUES('import','q','Question',?,?,0)",
                    (stamp - 86400, stamp - 86400),
                )
    params = {"start": "2026-10-16T16:00:00Z", "end": "2026-10-17T16:00:00Z", "tz": "Asia/Shanghai"}
    data = client.get(
        "/api/calendar/layers", headers=h(), params={**params, "dt_workspace": first}
    ).json()
    assert data["reviews"][0]["date"] == "2026-10-17"
    assert data["reviews"][0]["practice"] == 1
    assert data["footprints"][0]["sessions"] == [{"id": "s", "title": "Calculus"}]
    other = client.get(
        "/api/calendar/layers", headers=h(), params={**params, "dt_workspace": second}
    ).json()
    assert other["reviews"] == other["footprints"] == []


def test_layer_day_does_not_round_a_midnight_boundary_forward(client, as_user):
    import sqlite3

    from deeptutor.services.session import get_sqlite_session_store
    from deeptutor.services.workspace.context import workspace_context

    # 2026-12-31 23:59:59.9999995 in Asia/Shanghai: fromtimestamp() rounds
    # this float to 2027-01-01T00:00:00+08:00, while the instant is still 2026.
    stamp = 1798732799.9999995
    with as_user("alice"):
        workspace = get_content_workspace_service().create_workspace("Learning")["workspace_id"]
        with workspace_context(workspace):
            store = get_sqlite_session_store()
            with sqlite3.connect(store.db_path) as db:
                db.execute(
                    "INSERT INTO notebook_entries(origin_ref,question_id,question,created_at,updated_at,is_correct) VALUES('import','q','Question',?,?,1)",
                    (stamp - 86400, stamp - 86400),
                )
                entry_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
                db.execute(
                    "INSERT INTO practice_review_events(request_id,entry_id,rating,answer,reviewed_at,outcome_json) VALUES(?,?,?,?,?,?)",
                    ("req-midnight", entry_id, "good", "answer", stamp, "{}"),
                )
    data = client.get(
        "/api/calendar/layers",
        headers=h(),
        params={
            "start": "2026-12-31T00:00:00+08:00",
            "end": "2027-01-01T00:00:00+08:00",
            "tz": "Asia/Shanghai",
            "dt_workspace": workspace,
        },
    ).json()
    assert [row["date"] for row in data["footprints"]] == ["2026-12-31"]
    assert data["footprints"][0]["practice_reviews"] == 1


def test_automation_projection_and_cancellation_enforce_owner_and_workspace(
    client, as_user, monkeypatch
):
    from datetime import datetime, timedelta, timezone

    from deeptutor.services.calendar.recurrence import parse_instant
    from deeptutor.services.cron import service as cron

    due = datetime.now(timezone.utc) + timedelta(hours=2)
    with as_user("alice"):
        first = get_content_workspace_service().create_workspace("First")["workspace_id"]
        second = get_content_workspace_service().create_workspace("Second")["workspace_id"]
        service = cron.get_cron_service()
        job = service.add_job(
            name="Review",
            message="Study",
            schedule=cron.CronSchedule(kind="at", at_ms=int(due.timestamp() * 1000)),
            owner=cron.CronOwner(kind="chat", user_id="alice", workspace_id=first),
        )
    monkeypatch.setattr(cron, "get_cron_service", lambda: service)
    params = {
        "start": (due - timedelta(hours=1)).isoformat(),
        "end": (due + timedelta(hours=1)).isoformat(),
        "dt_workspace": first,
    }
    data = client.get("/api/calendar/layers", headers=h(), params=params).json()
    assert [r["job_id"] for r in data["automations"]] == [job.id]
    url = f"/api/calendar/automations/{job.id}"
    assert client.delete(url, headers=h("bob")).status_code == 404
    assert client.delete(url, headers=h(), params={"dt_workspace": second}).status_code == 404
    assert client.delete(url, headers=h(), params={"dt_workspace": first}).json() == {"ok": True}


def test_calendar_learning_policy_gate(client, monkeypatch):
    from deeptutor.multi_user.grants import learner_grant, save_grant
    from deeptutor.multi_user.identity import save_user

    save_user("admin", "placeholder", role="admin")
    learner = save_user("alice", "placeholder", preset="learner")
    monkeypatch.setattr(
        auth,
        "decode_token",
        lambda token: TokenPayload(username="alice", role="user", user_id=learner["id"]),
    )
    grant = learner_grant(learner["id"])
    save_grant(learner["id"], grant)
    assert client.get("/api/calendar/calendars", headers=h()).status_code == 200
    grant["learning_policy"]["allowed_surfaces"] = ["reading"]
    save_grant(learner["id"], grant)
    assert client.get("/api/calendar/calendars", headers=h()).status_code == 403


def workspaces(as_user):
    with as_user("alice"):
        service = get_content_workspace_service()
        return (
            service.create_workspace("One")["workspace_id"],
            service.create_workspace("Two")["workspace_id"],
        )


def board(client, workspace):
    return client.get("/api/task-board", headers=h(), params={"dt_workspace": workspace}).json()[
        "cards"
    ]


def instances(client, workspace, start="2026-10-01T00:00:00Z", end="2026-11-30T00:00:00Z"):
    return client.get(
        "/api/calendar/events",
        headers=h(),
        params={"dt_workspace": workspace, "start": start, "end": end, "tz": "Asia/Shanghai"},
    ).json()["occurrences"]


def test_add_to_task_board_creates_card_in_current_workspace_and_links_event(client, as_user):
    first, second = workspaces(as_user)
    scope = {"dt_workspace": first}
    # A missed event: 01:00 Shanghai on the 17th is still the 16th in UTC.
    id = client.post(
        "/api/calendar/events",
        headers=h(),
        json=event(
            title="Read chapter 3",
            notes="https://example.com/ch3 ",
            location="Library",
            start="2026-10-16T17:00:00Z",
            end="2026-10-16T18:00:00Z",
            tzid="Asia/Shanghai",
        ),
    ).json()["event"]["id"]
    response = client.post(f"/api/calendar/events/{id}/task", headers=h(), params=scope, json={})
    assert response.status_code == 201, response.text
    link = response.json()
    assert link["task_workspace_id"] == first
    [card] = board(client, first)
    assert card["id"] == link["task_id"]
    assert (card["title"], card["note"], card["due_date"], card["status"]) == (
        "Read chapter 3",
        "https://example.com/ch3\n\nLibrary",
        "2026-10-17",
        "todo",
    )
    assert board(client, second) == []
    [shown] = instances(client, first)
    assert (shown["task_id"], shown["task_workspace_id"]) == (card["id"], first)

    # Already linked, from this workspace or another: no second card.
    for workspace in (first, second):
        again = client.post(
            f"/api/calendar/events/{id}/task",
            headers=h(),
            params={"dt_workspace": workspace},
            json={},
        )
        assert again.status_code == 409
    assert len(board(client, first)) == 1 and board(client, second) == []
    assert client.post("/api/calendar/events/missing/task", headers=h(), json={}).status_code == 404

    moved = client.patch(
        f"/api/calendar/events/{id}",
        headers=h(),
        json={"changes": {"start": "2026-10-20T09:00:00Z", "end": "2026-10-20T10:00:00Z"}},
    )
    assert moved.status_code == 200, moved.text
    assert instances(client, first)[0]["task_id"] == card["id"]

    unlinked = client.delete(f"/api/calendar/events/{id}/task", headers=h())
    assert unlinked.status_code == 200, unlinked.text
    assert instances(client, first)[0]["task_id"] is None
    assert [(c["id"], c["archived"]) for c in board(client, first)] == [(card["id"], False)]


def test_add_to_task_board_uses_fallback_title_and_archives_card_when_link_fails(
    client, as_user, monkeypatch
):
    from deeptutor.services.calendar.store import CalendarStore, TaskLinked

    first, _ = workspaces(as_user)
    id = client.post(
        "/api/calendar/events",
        headers=h(),
        json=event(title="", all_day=True, start="2026-10-17", end="2026-10-18"),
    ).json()["event"]["id"]

    def race(self, *args):
        raise TaskLinked(args[0])

    url = f"/api/calendar/events/{id}/task"
    scope = {"dt_workspace": first}
    with monkeypatch.context() as patched:
        patched.setattr(CalendarStore, "link_task", race)
        response = client.post(url, headers=h(), params=scope, json={"untitled": "未命名"})
    assert response.status_code == 409
    [orphan] = board(client, first)
    assert (orphan["title"], orphan["due_date"], orphan["archived"]) == (
        "未命名",
        "2026-10-17",
        True,
    )
    assert client.post(url, headers=h(), params=scope, json={}).status_code == 201
    assert [c["title"] for c in board(client, first) if not c["archived"]] == ["Untitled"]


def test_add_to_task_board_links_only_the_clicked_occurrence(client, as_user):
    first, _ = workspaces(as_user)
    scope = {"dt_workspace": first}
    series = client.post(
        "/api/calendar/events",
        headers=h(),
        json=event(
            title="Seminar",
            all_day=True,
            start="2026-10-05",
            end="2026-10-06",
            rrule="FREQ=WEEKLY;COUNT=3",
        ),
    ).json()["event"]["id"]
    url = f"/api/calendar/events/{series}/task"
    assert client.post(url, headers=h(), params=scope, json={}).status_code == 400
    response = client.post(url, headers=h(), params=scope, json={"occurrence": "2026-10-12"})
    assert response.status_code == 201, response.text
    task_id = response.json()["task_id"]
    assert [card["due_date"] for card in board(client, first)] == ["2026-10-12"]
    blocks = client.get("/api/calendar/task-blocks", headers=h(), params=scope).json()
    assert blocks == {task_id: 1}
    rows = instances(client, first)
    assert [(r["start"], r["task_id"]) for r in rows] == [
        ("2026-10-05", None),
        ("2026-10-12", task_id),
        ("2026-10-19", None),
    ]
    assert (
        client.post(url, headers=h(), params=scope, json={"occurrence": "2026-10-12"}).status_code
        == 409
    )

    # "All events" edits, including a reschedule, keep the occurrence's own card.
    for changes in ({"title": "Lab"}, {"start": "2026-10-06", "end": "2026-10-07"}):
        response = client.patch(
            f"/api/calendar/events/{series}",
            headers=h(),
            json={"changes": changes, "scope": "all", "occurrence": "2026-10-05"},
        )
        assert response.status_code == 200, response.text
    rows = instances(client, first)
    assert [(r["start"], r["title"], r["task_id"]) for r in rows] == [
        ("2026-10-06", "Lab", None),
        ("2026-10-13", "Lab", task_id),
        ("2026-10-20", "Lab", None),
    ]

    override = rows[1]["event_id"]
    assert client.delete(f"/api/calendar/events/{override}/task", headers=h()).status_code == 200
    assert [r["task_id"] for r in instances(client, first)] == [None, None, None]
    assert [c["archived"] for c in board(client, first)] == [False]


def test_series_time_block_for_a_card_is_not_offered_a_new_card(client, as_user):
    first, _ = workspaces(as_user)
    scope = {"dt_workspace": first}
    card = client.post(
        "/api/task-board/cards", headers=h(), params=scope, json={"title": "Thesis"}
    ).json()["cards"][0]
    series = client.post(
        "/api/calendar/events",
        headers=h(),
        params=scope,
        json=event(rrule="FREQ=DAILY;COUNT=2", task_id=card["id"]),
    ).json()["event"]["id"]
    second_day = "2026-10-18T01:00:00Z"
    response = client.post(
        f"/api/calendar/events/{series}/task",
        headers=h(),
        params=scope,
        json={"occurrence": second_day},
    )
    assert response.status_code == 409
    assert len(board(client, first)) == 1
    # A series-wide card unlinks from the whole series.
    response = client.delete(
        f"/api/calendar/events/{series}/task", headers=h(), params={"occurrence": second_day}
    )
    assert response.status_code == 200, response.text
    assert [r["task_id"] for r in instances(client, first)] == [None, None]
    assert [c["archived"] for c in board(client, first)] == [False]


def test_move_to_in_progress_option_is_saved_per_card(client, as_user):
    first, _ = workspaces(as_user)
    scope = {"dt_workspace": first}
    timed = client.post("/api/calendar/events", headers=h(), json=event()).json()["event"]["id"]
    url = f"/api/calendar/events/{timed}/task/autostart"
    assert client.put(url, headers=h(), json={"enabled": True}).status_code == 400
    client.post(f"/api/calendar/events/{timed}/task", headers=h(), params=scope, json={})
    response = client.put(url, headers=h(), json={"enabled": True})
    assert response.status_code == 200, response.text
    [shown] = instances(client, first)
    assert shown["task_autostart"] is True
    client.delete(f"/api/calendar/events/{timed}/task", headers=h())
    assert instances(client, first)[0]["task_autostart"] is False
    assert (
        client.put(
            "/api/calendar/events/missing/task/autostart", headers=h(), json={"enabled": True}
        ).status_code
        == 404
    )

    day = client.post(
        "/api/calendar/events",
        headers=h(),
        json=event(all_day=True, start="2026-10-20", end="2026-10-21"),
    ).json()["event"]["id"]
    client.post(f"/api/calendar/events/{day}/task", headers=h(), params=scope, json={})
    rejected = client.put(
        f"/api/calendar/events/{day}/task/autostart", headers=h(), json={"enabled": True}
    )
    assert rejected.status_code == 400
