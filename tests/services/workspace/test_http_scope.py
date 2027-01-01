from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import book, mastery_path, reading, sessions, video_learning, workspace
from deeptutor.api.routers.auth import _install_request_workspace
from deeptutor.book.models import Book
from deeptutor.book.storage import get_book_storage
from deeptutor.services.session import get_sqlite_session_store
from deeptutor.services.workspace.activity import WorkspaceActivityMiddleware
from deeptutor.services.workspace.context import workspace_context
from deeptutor.video_learning.service import get_timed_media_store
from tests.services.workspace.test_data_scope import account as account


@pytest.fixture
def scoped_client(account):
    async def select(request: Request):
        _install_request_workspace(request)

    app = FastAPI(dependencies=[Depends(select)])
    app.add_middleware(WorkspaceActivityMiddleware)
    app.include_router(book.router, prefix="/api/book")
    app.include_router(mastery_path.router, prefix="/api/mastery-paths")
    app.include_router(reading.router, prefix="/api/reading")
    app.include_router(video_learning.router, prefix="/api/video-learning")
    app.include_router(sessions.router, prefix="/api/sessions")
    app.include_router(workspace.settings_router, prefix="/api/settings/workspace")
    with TestClient(app) as client:
        yield client


def test_http_lists_direct_access_and_uploads_are_isolated(account, scoped_client):
    client = scoped_client
    a = account.create_workspace("A")["workspace_id"]
    b = account.create_workspace("B")["workspace_id"]
    headers = {"X-DeepTutor-Workspace": a}
    uploaded = client.post(
        "/api/reading/materials",
        headers=headers,
        files={"file": ("lesson.txt", b"A private lesson about vectors.", "text/plain")},
    )
    assert uploaded.status_code == 200, uploaded.text
    material_id = uploaded.json()["material_id"]
    topic = client.post(
        "/api/mastery-paths/topics",
        headers=headers,
        json={"name": "Private path", "goal": "Learn vectors"},
    )
    assert topic.status_code == 200, topic.text
    topic_id = topic.json()["path_id"]
    with workspace_context(a):
        get_book_storage().save_book(Book(id="bk_scope", title="Private Book"))
        get_timed_media_store().save(
            {
                "material_id": "0123456789abcdef",
                "type": "timed_media",
                "metadata": {"title": "Private Video"},
            }
        )
        session = asyncio.run(get_sqlite_session_store().create_session("Private conversation"))
    for endpoint in (
        f"/api/mastery-paths/topics/{topic_id}",
        f"/api/reading/materials/{material_id}",
        "/api/book/books/bk_scope",
        "/api/video-learning/materials/0123456789abcdef",
        f"/api/sessions/{session['id']}",
    ):
        response = client.get(endpoint, headers=headers)
        assert response.status_code == 200, response.text
        for wid in ("", b):
            response = client.get(endpoint, headers={"X-DeepTutor-Workspace": wid})
            assert response.status_code == 404, (endpoint, response.text)
    assert client.get("/api/reading/materials", headers={"X-DeepTutor-Workspace": b}).json() == []
    assert client.get("/api/book/books", headers={"X-DeepTutor-Workspace": b}).json()["books"] == []
    conflict = client.get(
        "/api/reading/materials?dt_workspace=" + a, headers={"X-DeepTutor-Workspace": b}
    )
    assert conflict.status_code == 400


def test_recovery_settings_remain_available_with_invalid_active_workspace(account, scoped_client):
    response = scoped_client.get("/api/settings/workspace/data/operations?dt_workspace=ws_missing")
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("external", [True, False])
def test_remove_archived_workspace_keeps_files_and_conversations(
    account, scoped_client, tmp_path, external
):
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.workspace.file_grants import grant_files, has_file_grant
    from deeptutor.services.workspace.models import WorkspaceError

    external_folder = tmp_path / "course"
    external_folder.mkdir()
    row = account.create_workspace("Course", str(external_folder) if external else None)
    wid = row["workspace_id"]
    grant_files(wid)
    root = Path(row["path"])
    notes = root / "notes.md"
    notes.write_text("Keep me", encoding="utf-8")
    (root / "outputs" / "report.txt").write_text("Results", encoding="utf-8")
    with workspace_context(wid):
        session = asyncio.run(get_sqlite_session_store().create_session("Course notes"))
        db = get_path_service().get_chat_history_db()
    account.update_workspace(wid, archived=True)
    url = f"/api/settings/workspace/registrations/{wid}"
    preview = scoped_client.get(f"{url}/removal-preview").json()
    assert preview == {
        "display_name": "Course",
        "path": row["path"],
        "files": 2,
        "conversations": 1,
    }
    result = scoped_client.post(f"{url}/remove", json=preview)
    assert result.status_code == 200, result.text
    assert wid not in {item["workspace_id"] for item in account.list_workspaces()}
    assert wid not in {item.workspace_id for item in account.registered_bindings()}
    assert not has_file_grant(wid)
    with pytest.raises(WorkspaceError):
        account.binding_by_id(wid)
    assert notes.read_text(encoding="utf-8") == "Keep me"
    assert (root / "outputs" / "report.txt").read_text(encoding="utf-8") == "Results"
    from contextlib import closing
    import sqlite3

    with closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)) as conn:
        assert conn.execute("SELECT id FROM sessions").fetchone() == (session["id"],)
    assert scoped_client.get(f"/api/sessions/{session['id']}?dt_workspace={wid}").status_code == 404
    assert scoped_client.post(f"{url}/remove", json=preview).status_code == 409


def test_workspace_removal_rechecks_eligibility_and_excludes_migration(account, scoped_client):
    from deeptutor.services.workspace.activity import data_activity

    wid = account.create_workspace("Course")["workspace_id"]
    endpoint = "/api/settings/workspace/registrations"
    url = f"{endpoint}/{wid}"
    account.update_workspace(wid, archived=True)
    preview = scoped_client.get(f"{url}/removal-preview").json()
    for other in (
        account.system_binding().workspace_id,
        account.general_binding().workspace_id,
        "missing",
    ):
        assert scoped_client.get(f"{endpoint}/{other}/removal-preview").status_code == 409
        assert scoped_client.post(f"{endpoint}/{other}/remove", json=preview).status_code == 409
    for selection in (
        {"params": {"dt_workspace": wid}},
        {"headers": {"X-DeepTutor-Workspace": wid}},
    ):
        assert scoped_client.get(f"{url}/removal-preview", **selection).status_code == 409
        assert scoped_client.post(f"{url}/remove", json=preview, **selection).status_code == 409
    for exclusive in (False, True):
        with data_activity(exclusive=exclusive):
            assert scoped_client.post(f"{url}/remove", json=preview).status_code == 409
    account.update_workspace(wid, name="Updated")
    assert scoped_client.post(f"{url}/remove", json=preview).status_code == 409
    account.update_workspace(wid, name="Course", archived=False)
    assert scoped_client.post(f"{url}/remove", json=preview).status_code == 409
    assert scoped_client.get(f"{url}/removal-preview").status_code == 409
    assert account.binding_by_id(wid).display_name == "Course"


@pytest.mark.parametrize("registered_first", [True, False])
def test_removed_legacy_binding_stays_unregistered_after_refresh(
    account, scoped_client, tmp_path, registered_first
):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    if registered_first:
        wid = account.create_workspace("Legacy", str(legacy))["workspace_id"]
        account.set_workspace(legacy)
    else:
        wid = account.set_workspace(legacy).workspace_id
    account.list_workspaces()
    account.update_workspace(wid, archived=True)
    url = f"/api/settings/workspace/registrations/{wid}"
    assert scoped_client.get(f"{url}/removal-preview").status_code == 409
    account.set_workspace(None)
    preview = scoped_client.get(f"{url}/removal-preview").json()
    assert scoped_client.post(f"{url}/remove", json=preview).status_code == 200
    assert wid not in {item["workspace_id"] for item in account.list_workspaces()}
    assert str(legacy) not in {item["path"] for item in account.list_workspaces()}
    assert legacy.exists()


def test_archived_registration_removal_requires_storage_and_workspace_access(
    account, scoped_client, monkeypatch
):
    from types import SimpleNamespace

    wid = account.create_workspace("Retained")["workspace_id"]
    account.update_workspace(wid, archived=True)
    url = f"/api/settings/workspace/registrations/{wid}"
    preview = scoped_client.get(f"{url}/removal-preview").json()
    for admin, surfaces in [(False, ["chat"]), (True, ["reading"])]:
        monkeypatch.setattr(
            workspace, "get_current_user", lambda admin=admin: SimpleNamespace(is_admin=admin)
        )
        monkeypatch.setattr(
            workspace,
            "current_learning_policy",
            lambda surfaces=surfaces: {"allowed_surfaces": surfaces},
        )
        assert scoped_client.get(f"{url}/removal-preview").status_code == 403
        assert scoped_client.post(f"{url}/remove", json=preview).status_code == 403
    assert account.binding_by_id(wid).display_name == "Retained"
