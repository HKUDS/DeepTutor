"""HTTP boundaries of homework: the parent assigns, the learner sees her own."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import time

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest

Q12 = "Q12复杂逻辑推理"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_bank(root: Path, user_id: str) -> None:
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    db = root / "data" / "users" / user_id / "user" / "chat_history.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    SQLiteSessionStore(db_path=db)
    now = time.time()
    with sqlite3.connect(db) as conn:
        conn.executemany(
            "INSERT INTO notebook_entries(id, origin_type, origin_ref, question_id, question,"
            " correct_answer, created_at, updated_at) VALUES (?, 'import', 'f', ?, ?, '1', ?, ?)",
            [(i, f"q{i}", f"题{i}", now, now) for i in (1, 2, 3)],
        )
        conn.executemany(
            "INSERT INTO notebook_categories(id, name, created_at) VALUES (?, ?, ?)",
            [(1, Q12, now), (2, "聊天整理", now)],
        )
        conn.executemany(
            "INSERT INTO notebook_entry_categories VALUES (?, ?)", [(1, 1), (2, 1), (3, 2)]
        )


@pytest.fixture
def setup(mu_isolated_root, monkeypatch):
    from deeptutor.api.routers import auth as auth_router
    from deeptutor.api.routers.auth import require_admin, require_learning_surface
    from deeptutor.coco import routes
    from deeptutor.multi_user.identity import save_user
    from deeptutor.services.auth import TokenPayload, hash_password

    root = save_user("root", hash_password("root-password"), role="admin")
    learner = save_user("coco", hash_password("learner-password"), preset="learner")
    tokens = {
        "root": TokenPayload(username="root", role="admin", user_id=root["id"]),
        "coco": TokenPayload(username="coco", role="user", user_id=learner["id"]),
    }
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_router, "decode_token", lambda token: tokens.get(token))
    _seed_bank(mu_isolated_root, learner["id"])
    app = FastAPI()
    app.include_router(
        routes.admin_router, prefix="/api/coco/admin", dependencies=[Depends(require_admin)]
    )
    app.include_router(
        routes.router,
        prefix="/api/reading/coco",
        dependencies=[Depends(require_learning_surface)],
    )
    return TestClient(app), learner["id"]


def test_parent_assigns_and_she_sees_it(setup) -> None:
    client, learner = setup
    base = f"/api/coco/admin/learners/{learner}/homework"
    listed = client.get(base, headers=_auth("root")).json()
    assert {lesson["tag"]: lesson["total"] for lesson in listed["lessons"]} == {
        Q12: 2,
        "聊天整理": 1,
    }
    created = client.post(base, json={"tag": Q12, "mode": "new"}, headers=_auth("root"))
    assert created.status_code == 201
    assert (created.json()["total"], created.json()["remaining"]) == (2, [1, 2])

    mine = client.get("/api/reading/coco/homework", headers=_auth("coco")).json()["homework"]
    assert [(h["tag"], h["done"], h["total"]) for h in mine] == [(Q12, 0, 2)]

    client.delete(f"{base}/{created.json()['homework_id']}", headers=_auth("root"))
    assert client.get("/api/reading/coco/homework", headers=_auth("coco")).json() == {
        "homework": []
    }


def test_she_can_practise_one_lesson(setup) -> None:
    client, _learner = setup
    lessons = client.get("/api/reading/coco/lessons", headers=_auth("coco")).json()["lessons"]
    assert [lesson["tag"] for lesson in lessons] == [Q12, "聊天整理"]
    ids = client.get(
        "/api/reading/coco/lessons/questions",
        params={"tag": Q12, "mode": "all", "limit": 1},
        headers=_auth("coco"),
    ).json()["ids"]
    assert ids == [1]


def test_only_the_parent_assigns(setup) -> None:
    client, learner = setup
    base = f"/api/coco/admin/learners/{learner}/homework"
    assert client.post(base, json={"tag": Q12}, headers=_auth("coco")).status_code == 403
    assert client.get(base, headers=_auth("coco")).status_code == 403


def test_bad_requests(setup) -> None:
    client, learner = setup
    base = f"/api/coco/admin/learners/{learner}/homework"
    empty = client.post(base, json={"tag": "没有这讲"}, headers=_auth("root"))
    assert empty.status_code == 422 and "没有" in empty.json()["detail"]
    past = client.post(base, json={"tag": Q12, "due": "2020-01-01"}, headers=_auth("root"))
    assert past.status_code == 422
    assert (
        client.post(base, json={"tag": Q12, "limit": 500}, headers=_auth("root")).status_code == 422
    )
    assert (
        client.get("/api/coco/admin/learners/u_nope/homework", headers=_auth("root")).status_code
        == 404
    )
    assert client.delete(f"{base}/hw_nope", headers=_auth("root")).status_code == 404
