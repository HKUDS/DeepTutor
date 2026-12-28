"""Tests for Zotero Web API v3 PDF source sync, incremental updates, and settings."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.services.config.runtime_settings import RuntimeSettingsService
from deeptutor.services.zotero_source import sync as sync_module
from deeptutor.services.zotero_source.client import ZoteroClient, ZoteroFileTooLargeError


def _setup_kb(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    library_type: str = "user",
    library_id: str = "12345",
    collection_key: str = "",
):
    settings_dir = tmp_path / "settings"
    svc = RuntimeSettingsService(settings_dir=settings_dir)
    svc.save_zotero({"user_id": "12345", "api_key": "secret-zotero-key"})
    monkeypatch.setattr(sync_module, "load_zotero_settings", svc.load_zotero)
    monkeypatch.setattr(
        "deeptutor.services.config.runtime_settings.load_zotero_settings",
        svc.load_zotero,
    )

    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    (tmp_path / "kbs" / "kb").mkdir(parents=True)
    manager.register_knowledge_base("kb")
    manager.add_zotero_source(
        "kb",
        library_type=library_type,
        library_id=library_id,
        collection_key=collection_key,
        collection_name="Papers" if collection_key else "",
    )
    monkeypatch.setattr(
        "deeptutor.services.rag.provider_binding.resolve_bound_provider",
        lambda base_dir, kb_name: "llamaindex",
    )
    indexed: list[str] = []

    async def record_index(_kb_name, files, _base_dir):
        indexed.extend(files)
        return len(files)

    monkeypatch.setattr(sync_module, "_index_files", record_index)
    return manager, indexed, str(tmp_path / "kbs")


@pytest.mark.asyncio
async def test_collection_sync_fetches_child_pdfs_and_skips_linked_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed, base_dir = _setup_kb(
        tmp_path, monkeypatch, library_type="user", library_id="", collection_key="COL12345"
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer secret-zotero-key"
        path = request.url.path
        if path == "/users/12345/items" and request.url.params.get("format") == "versions":
            return httpx.Response(200, json={}, headers={"Last-Modified-Version": "42"})
        if path == "/users/12345/collections/COL12345/items":
            return httpx.Response(
                200,
                json=[
                    {
                        "key": "PARENT1",
                        "data": {
                            "key": "PARENT1",
                            "itemType": "journalArticle",
                            "title": "Attention Is All You Need",
                        },
                    },
                    {
                        "key": "PARENT2",
                        "data": {
                            "key": "PARENT2",
                            "itemType": "journalArticle",
                            "title": "Local Only Paper",
                        },
                    },
                ],
                headers={"Last-Modified-Version": "42", "Total-Results": "2"},
            )
        if path == "/users/12345/items" and request.url.params.get("itemType") == "attachment":
            return httpx.Response(
                200,
                json=[
                    {
                        "key": "ATT1",
                        "data": {
                            "key": "ATT1",
                            "itemType": "attachment",
                            "parentItem": "PARENT1",
                            "contentType": "application/pdf",
                            "filename": "fulltext.pdf",
                            "linkMode": "imported_file",
                            "version": 42,
                        },
                    },
                    {
                        "key": "ATT2",
                        "data": {
                            "key": "ATT2",
                            "itemType": "attachment",
                            "parentItem": "PARENT2",
                            "contentType": "application/pdf",
                            "filename": "local.pdf",
                            "linkMode": "linked_file",
                            "version": 42,
                        },
                    },
                    {
                        "key": "ATT_OTHER",
                        "data": {
                            "key": "ATT_OTHER",
                            "itemType": "attachment",
                            "parentItem": "OUTSIDE_COLLECTION",
                            "contentType": "application/pdf",
                            "filename": "other.pdf",
                            "linkMode": "imported_file",
                            "version": 42,
                        },
                    },
                ],
                headers={"Last-Modified-Version": "42", "Total-Results": "3"},
            )
        if path == "/users/12345/items/ATT1/file":
            return httpx.Response(200, content=b"%PDF-1.7\nhello world\n")
        raise AssertionError(f"Unexpected request: {request.url}")

    client = ZoteroClient(
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(respond), follow_redirects=True
        )
    )
    source = manager.get_zotero_sources("kb")[0]
    assert source["library_id"] == "12345"

    result = await sync_module.sync_source("kb", source, base_dir=base_dir, client=client)

    assert result.ok is True
    assert result.files_added == 1
    assert result.linked_files_skipped == 1
    assert len(indexed) == 1
    assert indexed[0].endswith("Attention Is All You Need_ATT1.pdf")
    assert Path(indexed[0]).read_bytes().startswith(b"%PDF-1.7")

    saved = manager.get_zotero_sources("kb")[0]
    assert saved["last_synced_version"] == 42
    assert saved["files_synced"] == 1
    assert saved["last_sync_status"] == "success"
    assert "api_key" not in saved


@pytest.mark.asyncio
async def test_incremental_sync_handles_unchanged_version_and_deletions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed, base_dir = _setup_kb(
        tmp_path, monkeypatch, library_type="group", library_id="999"
    )
    source = manager.get_zotero_sources("kb")[0]
    raw_dir = Path(base_dir) / "kb" / "raw"
    existing_rel = f"zotero/{source['id']}/Old Paper_OLD1.pdf"
    existing_file = raw_dir / existing_rel
    existing_file.parent.mkdir(parents=True, exist_ok=True)
    existing_file.write_bytes(b"%PDF-1.4\nold")

    manager.update_zotero_source_state(
        "kb",
        source["id"],
        last_synced_version=10,
        synced_files={"OLD1": existing_rel},
        files_synced=1,
    )
    source = manager.get_zotero_sources("kb")[0]

    # 1) Same version -> skipped without downloading.
    def unchanged_respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/groups/999/items":
            return httpx.Response(200, json={}, headers={"Last-Modified-Version": "10"})
        raise AssertionError(f"Unexpected request on unchanged version: {request.url}")

    client_same = ZoteroClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(unchanged_respond))
    )
    skipped_res = await sync_module.sync_source("kb", source, base_dir=base_dir, client=client_same)
    assert skipped_res.ok is True
    assert skipped_res.skipped is True

    # 2) Newer version -> removes deleted key and indexes newly added PDF.
    def updated_respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/groups/999/items" and request.url.params.get("format") == "versions":
            return httpx.Response(200, json={}, headers={"Last-Modified-Version": "15"})
        if path == "/groups/999/items" and request.url.params.get("since") == "10":
            return httpx.Response(
                200,
                json=[
                    {
                        "key": "NEW1",
                        "data": {
                            "key": "NEW1",
                            "itemType": "attachment",
                            "contentType": "application/pdf",
                            "title": "New Paper",
                            "filename": "new.pdf",
                            "linkMode": "imported_file",
                            "version": 15,
                        },
                    }
                ],
                headers={"Last-Modified-Version": "15"},
            )
        if path == "/groups/999/deleted" and request.url.params.get("since") == "10":
            return httpx.Response(200, json={"items": ["OLD1"]})
        if path == "/groups/999/items/NEW1/file":
            return httpx.Response(200, content=b"%PDF-1.7\nnew")
        raise AssertionError(f"Unexpected request: {request.url}")

    client_upd = ZoteroClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(updated_respond))
    )
    res = await sync_module.sync_source("kb", source, base_dir=base_dir, client=client_upd)

    assert res.ok is True
    assert res.files_added == 1
    assert res.files_removed == 1
    assert not existing_file.exists()
    assert len(indexed) == 1
    assert indexed[0].endswith("New Paper_NEW1.pdf")


@pytest.mark.asyncio
async def test_first_sync_with_only_linked_files_returns_actionable_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed, base_dir = _setup_kb(tmp_path, monkeypatch)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("format") == "versions":
            return httpx.Response(200, json={}, headers={"Last-Modified-Version": "5"})
        return httpx.Response(
            200,
            json=[
                {
                    "key": "LINK1",
                    "data": {
                        "key": "LINK1",
                        "itemType": "attachment",
                        "contentType": "application/pdf",
                        "filename": "local.pdf",
                        "linkMode": "linked_file",
                        "version": 5,
                    },
                }
            ],
            headers={"Last-Modified-Version": "5"},
        )

    client = ZoteroClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    source = manager.get_zotero_sources("kb")[0]

    res = await sync_module.sync_source("kb", source, base_dir=base_dir, client=client)

    assert res.ok is False
    assert res.linked_files_skipped == 1
    assert "Zotero Cloud" in res.error
    assert indexed == []


@pytest.mark.asyncio
async def test_download_attachment_rejects_oversized_stream() -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"%PDF-" + b"x" * 2048)

    client = ZoteroClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    with pytest.raises(ZoteroFileTooLargeError):
        await client.download_attachment_file("user", "12345", "ATT1", max_bytes=1024)


@pytest.mark.asyncio
async def test_zotero_runtime_settings_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = RuntimeSettingsService(settings_dir=tmp_path / "settings")
    svc.save_zotero({"user_id": "111", "api_key": "saved-key"})
    assert svc.load_zotero() == {"version": 1, "user_id": "111", "api_key": "saved-key"}

    monkeypatch.setenv("ZOTERO_API_KEY", "env-key")
    assert svc.load_zotero()["api_key"] == "env-key"
    assert svc.load_zotero(include_process_overrides=False)["api_key"] == "saved-key"


def test_zotero_config_route_precedes_dynamic_kb_config_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import knowledge as knowledge_router

    svc = RuntimeSettingsService(settings_dir=tmp_path / "settings")
    monkeypatch.setattr(
        "deeptutor.services.config.runtime_settings.load_zotero_settings",
        svc.load_zotero,
    )
    monkeypatch.setattr(
        "deeptutor.services.config.get_runtime_settings_service",
        lambda: svc,
    )

    app = FastAPI()
    app.include_router(knowledge_router.router, prefix="/api")
    client = TestClient(app)

    resp = client.get("/api/knowledge-bases/zotero/config")
    assert resp.status_code == 200
    assert resp.json() == {"user_id": "", "api_key_set": False, "configured": False}

    put_resp = client.put(
        "/api/knowledge-bases/zotero/config",
        json={"user_id": "12345", "api_key": "my-secret"},
    )
    assert put_resp.status_code == 200
    assert put_resp.json() == {"user_id": "12345", "api_key_set": True, "configured": True}
    assert "my-secret" not in put_resp.text


def test_zotero_global_routes_require_admin_and_non_admin_cannot_borrow_global_creds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import auth as auth_router
    from deeptutor.api.routers import knowledge as knowledge_router
    from deeptutor.multi_user.context import reset_current_user, set_current_user
    from deeptutor.multi_user.models import CurrentUser, UserScope

    svc = RuntimeSettingsService(settings_dir=tmp_path / "settings")
    svc.save_zotero({"user_id": "admin-uid", "api_key": "admin-secret-key"})
    monkeypatch.setattr(sync_module, "load_zotero_settings", svc.load_zotero)
    monkeypatch.setattr(
        "deeptutor.services.config.runtime_settings.load_zotero_settings",
        svc.load_zotero,
    )

    async def deny_non_admin():
        raise HTTPException(status_code=403, detail="Admin access required")

    app = FastAPI()
    app.include_router(knowledge_router.router, prefix="/api")
    app.dependency_overrides[auth_router.require_admin] = deny_non_admin
    client = TestClient(app)

    assert client.get("/api/knowledge-bases/zotero/config").status_code == 403
    assert (
        client.put(
            "/api/knowledge-bases/zotero/config", json={"user_id": "x", "api_key": "y"}
        ).status_code
        == 403
    )
    assert client.get("/api/knowledge-bases/zotero/collections").status_code == 403

    # Non-admin user must not inherit global admin api_key or user_id.
    learner = CurrentUser(
        id="u-learner",
        username="alice",
        role="user",
        scope=UserScope(kind="user", user_id="u-learner", root=tmp_path / "users" / "alice"),
    )
    token = set_current_user(learner)
    try:
        ltype, lid, api_key = sync_module.resolve_zotero_credentials(
            {"library_type": "user", "library_id": ""}
        )
        assert (ltype, lid, api_key) == ("user", "", "")

        # Even if a non-admin specifies a library_id, they still must not get admin's api_key.
        _, lid2, api_key2 = sync_module.resolve_zotero_credentials(
            {"library_type": "user", "library_id": "admin-uid"}
        )
        assert lid2 == "admin-uid"
        assert api_key2 == ""

        manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
        (tmp_path / "kbs" / "kb").mkdir(parents=True)
        manager.register_knowledge_base("kb")
        with pytest.raises(ValueError, match="library_id is required"):
            manager.add_zotero_source("kb", library_type="user", library_id="")
    finally:
        reset_current_user(token)


@pytest.mark.asyncio
async def test_collection_incremental_sync_pulls_newly_added_old_item_and_prunes_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed, base_dir = _setup_kb(
        tmp_path, monkeypatch, library_type="user", library_id="12345", collection_key="COL1"
    )
    source = manager.get_zotero_sources("kb")[0]
    raw_dir = Path(base_dir) / "kb" / "raw"

    kept_rel = f"zotero/{source['id']}/Kept Paper_ATT_KEPT.pdf"
    removed_rel = f"zotero/{source['id']}/Removed From Col_ATT_REMOVED.pdf"
    for rel in (kept_rel, removed_rel):
        path = raw_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"%PDF-1.4\nexisting")

    manager.update_zotero_source_state(
        "kb",
        source["id"],
        last_synced_version=10,
        synced_files={"ATT_KEPT": kept_rel, "ATT_REMOVED": removed_rel},
        synced_versions={"ATT_KEPT": 5, "ATT_REMOVED": 5},
        files_synced=2,
    )
    source = manager.get_zotero_sources("kb")[0]

    downloaded_keys: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/users/12345/items" and request.url.params.get("format") == "versions":
            return httpx.Response(200, json={}, headers={"Last-Modified-Version": "20"})
        if path == "/users/12345/collections/COL1/items":
            return httpx.Response(
                200,
                json=[
                    {
                        "key": "P_KEPT",
                        "data": {
                            "key": "P_KEPT",
                            "itemType": "journalArticle",
                            "title": "Kept Paper",
                        },
                    },
                    {
                        "key": "P_OLD_ADDED",
                        "data": {
                            "key": "P_OLD_ADDED",
                            "itemType": "journalArticle",
                            "title": "Old Paper Newly Added To Col",
                        },
                    },
                ],
                headers={"Last-Modified-Version": "20", "Total-Results": "2"},
            )
        if path == "/users/12345/items" and request.url.params.get("itemType") == "attachment":
            # Collection sync must NOT pass `since` here, otherwise ATT_OLD (version=3 <= 10)
            # would be missed when its parent item is dragged into the collection.
            assert "since" not in request.url.params
            return httpx.Response(
                200,
                json=[
                    {
                        "key": "ATT_KEPT",
                        "data": {
                            "key": "ATT_KEPT",
                            "itemType": "attachment",
                            "parentItem": "P_KEPT",
                            "contentType": "application/pdf",
                            "filename": "kept.pdf",
                            "linkMode": "imported_file",
                            "version": 5,
                        },
                    },
                    {
                        "key": "ATT_OLD",
                        "data": {
                            "key": "ATT_OLD",
                            "itemType": "attachment",
                            "parentItem": "P_OLD_ADDED",
                            "contentType": "application/pdf",
                            "filename": "old_added.pdf",
                            "linkMode": "imported_file",
                            "version": 3,
                        },
                    },
                ],
                headers={"Last-Modified-Version": "20", "Total-Results": "2"},
            )
        if path == "/users/12345/items/ATT_OLD/file":
            downloaded_keys.append("ATT_OLD")
            return httpx.Response(200, content=b"%PDF-1.7\nold paper added to collection")
        raise AssertionError(f"Unexpected request: {request.url}")

    client = ZoteroClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    res = await sync_module.sync_source("kb", source, base_dir=base_dir, client=client)

    assert res.ok is True
    assert res.files_added == 1
    assert res.files_removed == 1
    assert downloaded_keys == ["ATT_OLD"]
    assert (raw_dir / kept_rel).exists()
    assert not (raw_dir / removed_rel).exists()
    assert len(indexed) == 1
    assert indexed[0].endswith("Old Paper Newly Added To Col_ATT_OLD.pdf")

    saved = manager.get_zotero_sources("kb")[0]
    assert set(saved["synced_files"].keys()) == {"ATT_KEPT", "ATT_OLD"}
    assert saved["last_synced_version"] == 20


@pytest.mark.asyncio
async def test_batch_truncation_keeps_cursor_and_resumes_on_next_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed, base_dir = _setup_kb(
        tmp_path, monkeypatch, library_type="user", library_id="12345"
    )
    monkeypatch.setattr(sync_module, "MAX_FILES_PER_SYNC", 2)

    all_attachments = [
        {
            "key": f"ATT{i}",
            "data": {
                "key": f"ATT{i}",
                "itemType": "attachment",
                "title": f"Paper {i}",
                "contentType": "application/pdf",
                "filename": f"paper_{i}.pdf",
                "linkMode": "imported_file",
                "version": 50,
            },
        }
        for i in (1, 2, 3)
    ]
    downloaded_keys: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/users/12345/items" and request.url.params.get("format") == "versions":
            return httpx.Response(200, json={}, headers={"Last-Modified-Version": "50"})
        if path == "/users/12345/items" and request.url.params.get("itemType") == "attachment":
            return httpx.Response(
                200,
                json=all_attachments,
                headers={"Last-Modified-Version": "50", "Total-Results": "3"},
            )
        if path.startswith("/users/12345/items/ATT") and path.endswith("/file"):
            key = path.split("/")[-2]
            downloaded_keys.append(key)
            return httpx.Response(200, content=b"%PDF-1.7\ncontent")
        raise AssertionError(f"Unexpected request: {request.url}")

    client = ZoteroClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )

    # Batch 1: downloads first 2, marks truncated, and does NOT advance version.
    source = manager.get_zotero_sources("kb")[0]
    res1 = await sync_module.sync_source("kb", source, base_dir=base_dir, client=client)
    assert res1.ok is True
    assert res1.files_added == 2
    assert res1.truncated is True
    assert "capped at 2 PDFs" in res1.warning
    assert downloaded_keys == ["ATT1", "ATT2"]

    after_batch1 = manager.get_zotero_sources("kb")[0]
    assert after_batch1["last_synced_version"] == 0
    assert after_batch1["last_sync_truncated"] is True
    assert set(after_batch1["synced_files"].keys()) == {"ATT1", "ATT2"}

    # Batch 2: skips ATT1 & ATT2 via synced_files/synced_versions, downloads ATT3, advances version.
    res2 = await sync_module.sync_source("kb", after_batch1, base_dir=base_dir, client=client)
    assert res2.ok is True
    assert res2.files_added == 1
    assert res2.truncated is False
    assert res2.warning == ""
    assert downloaded_keys == ["ATT1", "ATT2", "ATT3"]

    after_batch2 = manager.get_zotero_sources("kb")[0]
    assert after_batch2["last_synced_version"] == 50
    assert after_batch2["last_sync_truncated"] is False
    assert after_batch2["last_sync_warning"] is None
    assert set(after_batch2["synced_files"].keys()) == {"ATT1", "ATT2", "ATT3"}
    assert len(indexed) == 3


def _library_client(keys: list[str], failing: dict, downloads: list[str]) -> ZoteroClient:
    """A library of PDFs where ``failing`` maps a key to an error or status code."""

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        headers = {"Last-Modified-Version": "50", "Total-Results": str(len(keys))}
        if path.endswith("/file"):
            key = path.split("/")[-2]
            downloads.append(key)
            failure = failing.get(key)
            if isinstance(failure, Exception):
                raise failure
            if failure:
                return httpx.Response(failure, text="nope")
            return httpx.Response(200, content=b"%PDF-1.7\ncontent")
        if request.url.params.get("format") == "versions":
            return httpx.Response(200, json={}, headers=headers)
        rows = [
            {
                "key": key,
                "data": {
                    "key": key,
                    "itemType": "attachment",
                    "title": key,
                    "contentType": "application/pdf",
                    "filename": f"{key}.pdf",
                    "linkMode": "imported_file",
                    "version": 50,
                },
            }
            for key in keys
        ]
        return httpx.Response(200, json=rows, headers=headers)

    return ZoteroClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [500, httpx.ReadTimeout("timed out")])
async def test_failed_download_keeps_the_rest_and_only_retries_what_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure
) -> None:
    manager, indexed, base_dir = _setup_kb(tmp_path, monkeypatch)
    failing = {"P2": failure}
    downloads: list[str] = []
    client = _library_client(["P1", "P2", "P3"], failing, downloads)

    first = await sync_module.sync_source(
        "kb", manager.get_zotero_sources("kb")[0], base_dir=base_dir, client=client
    )

    assert first.ok is False
    assert first.files_added == 2
    assert first.error.startswith("1 PDF(s) could not be downloaded")
    assert len(indexed) == 2
    saved = manager.get_zotero_sources("kb")[0]
    assert saved["last_sync_status"] == "error"
    assert set(saved["synced_files"]) == {"P1", "P3"}
    assert saved["files_synced"] == 2

    failing.clear()
    downloads.clear()
    second = await sync_module.sync_source("kb", saved, base_dir=base_dir, client=client)

    assert second.ok is True
    assert downloads == ["P2"]
    assert len(indexed) == 3
    saved = manager.get_zotero_sources("kb")[0]
    assert saved["last_synced_version"] == 50
    assert saved["last_sync_error"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "attempts"), [(429, 1), (httpx.ConnectError("down"), 3)])
async def test_sync_stops_asking_when_zotero_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure, attempts: int
) -> None:
    manager, indexed, base_dir = _setup_kb(tmp_path, monkeypatch)
    keys = [f"P{i}" for i in range(6)]
    downloads: list[str] = []
    client = _library_client(keys, dict.fromkeys(keys, failure), downloads)

    result = await sync_module.sync_source(
        "kb", manager.get_zotero_sources("kb")[0], base_dir=base_dir, client=client
    )

    assert result.ok is False
    assert len(downloads) == attempts
    assert result.error.startswith("6 PDF(s) could not be downloaded")
    assert indexed == []


@pytest.mark.parametrize("library_type", ["user", "group"])
@pytest.mark.parametrize("library_id", ["abc", "12-3", "\uff11\uff12\uff13"])
def test_add_zotero_source_rejects_non_numeric_library_id(
    tmp_path: Path, library_type: str, library_id: str
) -> None:
    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    (tmp_path / "kbs" / "kb").mkdir(parents=True)
    manager.register_knowledge_base("kb")
    with pytest.raises(ValueError, match="only digits"):
        manager.add_zotero_source("kb", library_type=library_type, library_id=library_id)
    assert manager.get_zotero_sources("kb") == []
