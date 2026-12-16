"""Mastery Path folders: filing paths never touches their learning state."""

import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers.mastery_path import router
from deeptutor.learning.storage import LearningStore

BASE = "/api/mastery-paths"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "deeptutor.api.routers.mastery_path.LearningStore",
        lambda root=None: LearningStore(root=tmp_path),
    )
    app = FastAPI()
    app.include_router(router, prefix=BASE)
    return TestClient(app)


def _create_topic(client, name: str, **extra) -> dict:
    response = client.post(
        f"{BASE}/topics",
        json={
            "name": name,
            "goal": f"Learn {name}",
            "sources": [],
            "modules": [
                {
                    "id": "m1",
                    "name": "M1",
                    "order": 0,
                    "knowledge_points": [
                        {"id": "kp1", "name": "KP1", "type": "concept", "module_id": "m1"}
                    ],
                }
            ],
            **extra,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create_folder(client, name: str) -> dict:
    response = client.post(f"{BASE}/folders", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _listed_folder_ids(client) -> dict[str, str]:
    topics = client.get(f"{BASE}/topics").json()["topics"]
    return {topic["path_id"]: topic["metadata"]["folder_id"] for topic in topics}


def test_folder_crud_and_name_conflicts(client):
    langchain = _create_folder(client, "  LangChain  ")
    assert langchain["name"] == "LangChain"
    _create_folder(client, "Git")

    assert client.post(f"{BASE}/folders", json={"name": "langchain"}).status_code == 409
    assert client.post(f"{BASE}/folders", json={"name": "   "}).status_code == 422
    assert (
        client.patch(f"{BASE}/folders/{langchain['folder_id']}", json={"name": "GIT"}).status_code
        == 409
    )

    renamed = client.patch(f"{BASE}/folders/{langchain['folder_id']}", json={"name": "Agents"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Agents"
    assert [folder["name"] for folder in client.get(f"{BASE}/folders").json()["folders"]] == [
        "Agents",
        "Git",
    ]

    assert client.patch(f"{BASE}/folders/folder_missing", json={"name": "X"}).status_code == 404
    assert client.delete(f"{BASE}/folders/folder_missing").status_code == 404


def test_moving_a_path_keeps_its_learning_state(client):
    folder = _create_folder(client, "Python")
    created = _create_topic(client, "Decorators")
    path_id = created["path_id"]
    before = client.get(f"{BASE}/topics/{path_id}").json()

    moved = client.put(f"{BASE}/topics/{path_id}/folder", json={"folder_id": folder["folder_id"]})

    assert moved.status_code == 200
    after = moved.json()
    assert after["metadata"]["folder_id"] == folder["folder_id"]
    assert after["path_revision"] == before["path_revision"]
    assert after["map"] == before["map"]
    assert after["name"] == before["name"]
    assert _listed_folder_ids(client) == {path_id: folder["folder_id"]}
    assert client.get(f"{BASE}/folders").json()["folders"][0]["path_count"] == 1

    back = client.put(f"{BASE}/topics/{path_id}/folder", json={"folder_id": ""})
    assert back.json()["metadata"]["folder_id"] == ""
    assert back.json()["path_revision"] == before["path_revision"]


def test_move_rejects_unknown_folder_and_path(client):
    path_id = _create_topic(client, "Git branches")["path_id"]

    unknown_folder = client.put(
        f"{BASE}/topics/{path_id}/folder", json={"folder_id": "folder_missing"}
    )
    assert unknown_folder.status_code == 404
    assert _listed_folder_ids(client) == {path_id: ""}

    folder = _create_folder(client, "Git")
    unknown_path = client.put(
        f"{BASE}/topics/topic_missing/folder", json={"folder_id": folder["folder_id"]}
    )
    assert unknown_path.status_code == 404


def test_deleting_a_folder_moves_its_paths_to_uncategorized(client):
    doomed = _create_folder(client, "Scratch")
    kept = _create_folder(client, "Keep")
    first = _create_topic(client, "One", folder_id=doomed["folder_id"])["path_id"]
    second = _create_topic(client, "Two", folder_id=doomed["folder_id"])["path_id"]
    third = _create_topic(client, "Three", folder_id=kept["folder_id"])["path_id"]

    assert client.delete(f"{BASE}/folders/{doomed['folder_id']}").status_code == 200

    assert _listed_folder_ids(client) == {first: "", second: "", third: kept["folder_id"]}
    assert [folder["folder_id"] for folder in client.get(f"{BASE}/folders").json()["folders"]] == [
        kept["folder_id"]
    ]


def test_create_topic_into_folder_and_edit_sources_keeps_it(client):
    folder = _create_folder(client, "SQLAlchemy")
    path_id = _create_topic(client, "ORM", folder_id=folder["folder_id"])["path_id"]

    edited = client.put(f"{BASE}/topics/{path_id}/sources", json={"sources": []})

    assert edited.status_code == 200
    assert edited.json()["metadata"]["folder_id"] == folder["folder_id"]
    assert (
        client.post(
            f"{BASE}/topics",
            json={"name": "Lost", "goal": "Nowhere", "sources": [], "folder_id": "folder_x"},
        ).status_code
        == 404
    )


def test_topic_payload_names_its_folder(client):
    folder = _create_folder(client, "Python")
    filed = _create_topic(client, "Decorators", folder_id=folder["folder_id"])
    loose = _create_topic(client, "Generators")

    assert filed["folder_name"] == "Python"
    assert loose["folder_name"] == ""
    client.patch(f"{BASE}/folders/{folder['folder_id']}", json={"name": "Py"})
    listed = {t["path_id"]: t["folder_name"] for t in client.get(f"{BASE}/topics").json()["topics"]}
    assert listed == {filed["path_id"]: "Py", loose["path_id"]: ""}
    assert client.get(f"{BASE}/topics/{filed['path_id']}").json()["folder_name"] == "Py"

    client.delete(f"{BASE}/folders/{folder['folder_id']}")
    assert client.get(f"{BASE}/topics/{filed['path_id']}").json()["folder_name"] == ""


def test_existing_database_gains_folder_column(tmp_path):
    db_path = tmp_path / LearningStore._DB_FILENAME
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE mastery_paths (
                path_id TEXT PRIMARY KEY, state_json TEXT NOT NULL,
                revision INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL
            );
            CREATE TABLE mastery_topic_meta (
                path_id TEXT PRIMARY KEY, goal TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '', emoji TEXT NOT NULL DEFAULT '🧭',
                map_seed INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'active',
                created_at REAL NOT NULL, updated_at REAL NOT NULL
            );
            """
        )

    store = LearningStore(root=tmp_path)

    with sqlite3.connect(store.db_path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(mastery_topic_meta)")}
    assert "folder_id" in columns
    assert store.list_topic_folders() == []
