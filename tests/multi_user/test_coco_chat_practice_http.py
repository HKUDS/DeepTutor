"""HTTP boundaries of 聊天整理成练习 (parent only)."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest

ZONE = ZoneInfo("Asia/Shanghai")
TODAY = datetime.now(ZONE).replace(hour=9, minute=0, second=0, microsecond=0)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_chat(root: Path, user_id: str) -> Path:
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    db = root / "data" / "users" / user_id / "user" / "chat_history.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    SQLiteSessionStore(db_path=db)
    at = TODAY.timestamp()
    photo = json.dumps(
        [{"type": "image", "url": "/files/attachments/s1/a1/image.png", "filename": "image.png"}]
    )
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO sessions(id, title, created_at, updated_at) VALUES ('s1', '这题怎么解', ?, ?)",
            (at, at),
        )
        conn.executemany(
            "INSERT INTO messages(session_id, role, content, attachments_json, created_at)"
            " VALUES ('s1', ?, ?, ?, ?)",
            [
                ("user", "这题怎么解", photo, at),
                ("assistant", "先想想长和宽。", "[]", at + 60),
            ],
        )
    return db


@pytest.fixture
def setup(mu_isolated_root, monkeypatch):
    from deeptutor.api.routers import auth as auth_router
    from deeptutor.api.routers.auth import require_admin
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
    db = _seed_chat(mu_isolated_root, learner["id"])
    app = FastAPI()
    app.include_router(
        routes.admin_router, prefix="/api/coco/admin", dependencies=[Depends(require_admin)]
    )
    return TestClient(app), learner["id"], db


def test_parent_lists_the_days_conversations(setup) -> None:
    client, learner, _db = setup
    body = client.get(
        f"/api/coco/admin/learners/{learner}/chats?timezone=Asia/Shanghai",
        headers=_auth("root"),
    ).json()
    (chat,) = body["conversations"]
    assert (chat["session_id"], chat["title"], chat["asked"], chat["photos"]) == (
        "s1",
        "这题怎么解",
        1,
        1,
    )
    assert chat["organized"] is None
    assert len(body["days"]) == 7 and body["days"][-1]["count"] == 1


def test_learner_cannot_use_it(setup) -> None:
    client, learner, _db = setup
    base = f"/api/coco/admin/learners/{learner}/chats"
    assert client.get(base, headers=_auth("coco")).status_code == 403
    assert client.post(f"{base}/s1/draft", headers=_auth("coco")).status_code == 403


def test_unknown_learner_and_bad_ids(setup) -> None:
    client, learner, _db = setup
    assert (
        client.get("/api/coco/admin/learners/u_nope/chats", headers=_auth("root")).status_code
        == 404
    )
    bad = f"/api/coco/admin/learners/{learner}/chats/..%2Fx/draft"
    assert client.post(bad, headers=_auth("root")).status_code in (404, 422)
    missing = f"/api/coco/admin/learners/{learner}/chats/nope/draft"
    assert client.post(missing, headers=_auth("root")).status_code == 404


def test_draft_returns_questions_from_the_model(setup, monkeypatch) -> None:
    from deeptutor.coco import chat_extract

    client, learner, _db = setup
    seen = {}

    async def fake(prompt: str, **kwargs: object) -> str:
        seen["prompt"] = prompt
        return json.dumps(
            {"questions": [{"question": "1+1=?", "answer": "2", "kind": "填空", "variant": None}]}
        )

    monkeypatch.setattr(chat_extract, "ask_llm", fake)
    body = client.post(
        f"/api/coco/admin/learners/{learner}/chats/s1/draft", headers=_auth("root")
    ).json()
    assert [q["question"] for q in body["questions"]] == ["1+1=?"]
    assert "孩子：这题怎么解［照片1］" in seen["prompt"]
    assert "没能读取" in seen["prompt"]  # the photo file is not on disk here


def test_model_failure_is_reported(setup, monkeypatch) -> None:
    from deeptutor.coco import chat_extract

    client, learner, _db = setup

    async def broken(prompt: str, **kwargs: object) -> str:
        return "不是 JSON"

    monkeypatch.setattr(chat_extract, "ask_llm", broken)
    response = client.post(
        f"/api/coco/admin/learners/{learner}/chats/s1/draft", headers=_auth("root")
    )
    assert response.status_code == 502 and "整理失败" in response.json()["detail"]


def test_import_puts_questions_in_her_bank_and_marks_the_chat(setup) -> None:
    client, learner, db = setup
    day = TODAY.date().isoformat()
    response = client.post(
        f"/api/coco/admin/learners/{learner}/chats/import",
        json={
            "day": day,
            "sessions": ["s1"],
            "questions": [
                {"question": "1+1=?", "answer": "2", "kind": "填空", "review": True},
                {"question": "选", "answer": "A", "kind": "单选", "options": ["1", "2"]},
            ],
        },
        headers=_auth("root"),
    )
    assert response.json() == {"created": 2, "duplicates": 0, "review": 1}
    with sqlite3.connect(db) as conn:
        titles = {row[0] for row in conn.execute("SELECT material_title FROM notebook_entries")}
    assert titles == {f"聊天整理-{day}"}
    listed = client.get(
        f"/api/coco/admin/learners/{learner}/chats?timezone=Asia/Shanghai",
        headers=_auth("root"),
    ).json()
    assert listed["conversations"][0]["organized"]["questions"] == 2


def test_import_rejects_bad_input(setup) -> None:
    client, learner, _db = setup
    url = f"/api/coco/admin/learners/{learner}/chats/import"
    day = TODAY.date().isoformat()
    bad_choice = {"question": "选", "answer": "C", "kind": "单选", "options": ["1", "2"]}
    for body in (
        {"day": day, "sessions": ["s1"], "questions": []},
        {"day": day, "sessions": ["../x"], "questions": [bad_choice]},
        {"day": day, "sessions": ["s1"], "questions": [bad_choice]},
        {
            "day": day,
            "sessions": ["s1"],
            "questions": [{"question": "q", "answer": "a", "kind": "计算"}],
        },
    ):
        assert client.post(url, json=body, headers=_auth("root")).status_code == 422


def _store_photo(db: Path) -> bytes:
    stored = db.parent / "workspaces" / "ws_1" / "chat" / "attachments" / "s1" / "a1_image.png"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"\x89PNG fake")
    return stored.read_bytes()


def test_draft_lists_her_photos(setup, monkeypatch) -> None:
    from deeptutor.coco import chat_extract

    client, learner, db = setup
    _store_photo(db)

    async def fake(prompt: str, **kwargs: object) -> str:
        return json.dumps({"questions": [{"question": "q", "answer": "1", "photos": [1]}]})

    monkeypatch.setattr(chat_extract, "combine_photos", lambda paths: ("eA==", "image/png"))
    monkeypatch.setattr(chat_extract, "_open", lambda path: object())
    monkeypatch.setattr(chat_extract, "ask_llm", fake)
    body = client.post(
        f"/api/coco/admin/learners/{learner}/chats/s1/draft", headers=_auth("root")
    ).json()
    assert body["photos"] == [
        {
            "number": 1,
            "session_id": "s1",
            "attachment_id": "a1",
            "filename": "image.png",
            "found": True,
        }
    ]
    assert body["questions"][0]["photos"] == [1]


def test_parent_can_see_her_photo_but_not_escape(setup) -> None:
    client, learner, db = setup
    data = _store_photo(db)
    base = f"/api/coco/admin/learners/{learner}/chats"
    ok = client.get(f"{base}/s1/photos/a1/image.png", headers=_auth("root"))
    assert ok.status_code == 200 and ok.content == data
    assert client.get(f"{base}/s1/photos/a1/image.png", headers=_auth("coco")).status_code == 403
    assert client.get(f"{base}/s1/photos/zz/image.png", headers=_auth("root")).status_code == 404
    assert client.get(f"{base}/s1/photos/a1/..", headers=_auth("root")).status_code == 404


def test_import_embeds_only_her_own_photos(setup) -> None:
    client, learner, db = setup
    _store_photo(db)
    url = f"/api/coco/admin/learners/{learner}/chats/import"
    question = {"question": "看图", "answer": "1", "kind": "填空"}
    photo = {"session_id": "s1", "attachment_id": "a1", "filename": "image.png"}
    body = {"day": TODAY.date().isoformat(), "sessions": ["s1"]}
    missing = {**photo, "attachment_id": "nope"}
    refused = client.post(
        url, json={**body, "questions": [{**question, "photos": [missing]}]}, headers=_auth("root")
    )
    assert refused.status_code == 422
    saved = client.post(
        url, json={**body, "questions": [{**question, "photos": [photo]}]}, headers=_auth("root")
    )
    assert saved.json()["created"] == 1
    with sqlite3.connect(db) as conn:
        (text,) = conn.execute("SELECT question FROM notebook_entries").fetchone()
    assert text == "看图\n\n![题目照片1](/files/attachments/s1/a1/image.png)"
