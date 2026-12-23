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
