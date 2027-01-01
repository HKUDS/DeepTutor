"""Adding a source checks its format; sources saved before the check still load."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
TestClient = pytest.importorskip("fastapi.testclient").TestClient

from deeptutor.knowledge.manager import KnowledgeBaseManager


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from deeptutor.api.routers import knowledge as knowledge_router

    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    (manager.base_dir / "kb").mkdir(parents=True)
    manager.register_knowledge_base("kb")
    monkeypatch.setattr(
        knowledge_router, "_writable_kb", lambda _name: (manager, "kb", manager.base_dir)
    )
    app = fastapi.FastAPI()
    app.include_router(knowledge_router.router, prefix="/api")
    return TestClient(app), manager


@pytest.mark.parametrize(
    ("kind", "payload", "message"),
    [
        ("github", {"repo": "not-a-repo"}, "owner/name"),
        ("zotero", {"library_type": "user", "library_id": "abc"}, "only digits"),
        ("zotero", {"library_type": "group", "library_id": "my-group"}, "only digits"),
    ],
)
def test_malformed_source_is_a_readable_400(client, kind: str, payload: dict, message: str) -> None:
    test_client, _manager = client
    response = test_client.post(f"/api/knowledge-bases/kb/{kind}-source", json=payload)
    assert response.status_code == 400
    assert message in response.json()["detail"]
    assert test_client.get(f"/api/knowledge-bases/kb/{kind}-sources").json() == []


@pytest.mark.parametrize(
    ("kind", "saved"),
    [
        ("github", {"repo": "not-a-repo", "branch": "main", "path": "", "glob": "*.md"}),
        ("zotero", {"library_type": "user", "library_id": "abc"}),
    ],
)
def test_malformed_source_saved_earlier_can_be_listed_updated_and_removed(
    client, kind: str, saved: dict
) -> None:
    test_client, manager = client
    metadata_file = manager.base_dir / "kb" / "metadata.json"
    metadata_file.write_text(
        json.dumps({f"{kind}_sources": [{"id": "legacy01", **saved}]}), encoding="utf-8"
    )
    before = metadata_file.read_text(encoding="utf-8")

    listed = test_client.get(f"/api/knowledge-bases/kb/{kind}-sources")
    assert listed.status_code == 200
    assert [{key: item[key] for key in saved} for item in listed.json()] == [saved]
    # Reading does not migrate the entry.
    assert metadata_file.read_text(encoding="utf-8") == before

    update = getattr(manager, f"update_{kind}_source_state")
    update("kb", "legacy01", last_sync_status="error")
    updated = test_client.get(f"/api/knowledge-bases/kb/{kind}-sources").json()
    assert updated[0]["last_sync_status"] == "error"

    removed = test_client.delete(f"/api/knowledge-bases/kb/{kind}-source/legacy01")
    assert removed.status_code == 200
    assert test_client.get(f"/api/knowledge-bases/kb/{kind}-sources").json() == []
