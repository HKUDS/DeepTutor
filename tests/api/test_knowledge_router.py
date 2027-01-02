from __future__ import annotations

import asyncio
import builtins
import hashlib
import importlib
from importlib import metadata
import io
import json
import logging
from pathlib import Path
import sys
from types import SimpleNamespace
import zipfile

import pytest
from starlette.routing import Match

from deeptutor.api.routers.auth import _learning_surface_for_path
from deeptutor.multi_user.context import (
    get_current_user_or_none,
    reset_current_user,
    set_current_user,
)
from deeptutor.multi_user.models import CurrentUser, UserScope
import deeptutor.services.config as config_module
from deeptutor.services.config.runtime_settings import RuntimeSettingsService
from deeptutor.services.rag.pipelines.ima.client import (
    ImaAPIError,
    ImaAuthError,
    ImaRateLimitError,
)
import deeptutor.services.rag.pipelines.ima.config as ima_config_module
from deeptutor.services.rag.pipelines.ima.models import ImaDocument, ImaFolder, ImaKnowledgePage
from tests.legacy_zip_fixture import legacy_zip_bytes, unicode_path_field

try:
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover - optional dependency in lightweight envs
    FastAPI = None
    TestClient = None

pytestmark = pytest.mark.skipif(
    FastAPI is None or TestClient is None, reason="fastapi not installed"
)

if FastAPI is not None and TestClient is not None:
    knowledge_router_module = importlib.import_module("deeptutor.api.routers.knowledge")
    router = knowledge_router_module.router
else:  # pragma: no cover - optional dependency in lightweight envs
    knowledge_router_module = None
    router = None


def _build_app() -> FastAPI:
    if FastAPI is None or router is None:  # pragma: no cover - guarded by pytestmark
        raise RuntimeError("fastapi is not installed")
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return app


def _materialized_routes(app: "FastAPI"):
    """Flatten app routes, materializing new-fastapi lazy ``_IncludedRouter``.

    Recent FastAPI (>=0.130) turns ``include_router`` into lazy wrappers whose
    ``original_router``/``include_context`` carry the prefix; ``app.routes``
    only exposes real routes after mounting. Same flatten pattern as
    ``tests/video_learning/test_router.py``. Method matching is not modelled —
    every surface checked here is a GET reading route.
    """
    from starlette.routing import compile_path

    for route in app.router.routes:
        nested = getattr(route, "original_router", None)
        if nested is None:
            yield route
            continue
        ctx = getattr(route, "include_context", None)
        prefix = str(getattr(ctx, "prefix", "") or "")
        for inner in nested.routes:
            template = prefix + str(getattr(inner, "path", ""))
            path_regex, _, _ = compile_path(template)

            def _matches(scope, _rx=path_regex):
                if _rx.match(scope.get("path", "")):
                    return (Match.FULL, {})
                return (Match.NONE, None)

            yield SimpleNamespace(path=template, matches=_matches)


@pytest.mark.parametrize(
    ("path", "route_path", "surface"),
    [
        ("/api/knowledge-bases", "/api/knowledge-bases", "reading"),
        (
            "/api/knowledge-bases/list",
            "/api/knowledge-bases/list",
            "reading",
        ),
        ("/api/knowledge-bases/demo", "/api/knowledge-bases/{kb_name}", "reading"),
        ("/api/knowledge-bases/demo/files", "/api/knowledge-bases/{kb_name}/files", "reading"),
        (
            "/api/knowledge-bases/demo/files/a.pdf",
            "/api/knowledge-bases/{kb_name}/files/{filename:path}",
            "reading",
        ),
        (
            "/api/knowledge-bases/demo/file-preview-text/a.pdf",
            "/api/knowledge-bases/{kb_name}/file-preview-text/{filename:path}",
            "reading",
        ),
        (
            "/api/knowledge-bases/demo/visual-assets/abc123",
            "/api/knowledge-bases/{kb_name}/visual-assets/{asset_id}",
            "reading",
        ),
        (
            "/api/knowledge-bases/demo/progress",
            "/api/knowledge-bases/{kb_name}/progress",
            "reading",
        ),
        ("/api/knowledge-bases/health", "/api/knowledge-bases/health", ""),
        ("/api/knowledge-bases/configs", "/api/knowledge-bases/configs", ""),
        (
            "/api/knowledge-bases/rag-pipelines/lightrag/config",
            "/api/knowledge-bases/rag-pipelines/lightrag/config",
            "",
        ),
        ("/api/knowledge-bases/demo/config", "/api/knowledge-bases/{kb_name}/config", ""),
        (
            "/api/knowledge-bases/demo/github-sources",
            "/api/knowledge-bases/{kb_name}/github-sources",
            "",
        ),
    ],
)
def test_learner_surface_uses_actual_kb_route_template(
    path: str, route_path: str, surface: str
) -> None:
    app = _build_app()
    scope = {"type": "http", "method": "GET", "path": path, "root_path": ""}
    matched = next(
        route for route in _materialized_routes(app) if route.matches(scope)[0] is Match.FULL
    )
    assert matched.path == route_path
    assert _learning_surface_for_path(path, "GET", route_path=matched.path) == surface


def test_knowledge_source_error_translation_is_consistent_and_sanitized() -> None:
    translate = knowledge_router_module._knowledge_source_errors

    with pytest.raises(HTTPException) as invalid:
        with translate("demo", validation_status=400):
            raise ValueError("invalid source")
    assert invalid.value.status_code == 400
    assert invalid.value.detail == "invalid source"

    with pytest.raises(HTTPException) as missing:
        with translate("demo"):
            raise ValueError("implementation-specific text")
    assert missing.value.status_code == 404
    assert missing.value.detail == "KB 'demo' not found"

    expected = HTTPException(status_code=409, detail="busy")
    with pytest.raises(HTTPException) as preserved:
        with translate("demo"):
            raise expected
    assert preserved.value is expected

    with pytest.raises(HTTPException) as unexpected:
        with translate("demo"):
            raise RuntimeError("internal secret")
    assert unexpected.value.status_code == 500
    assert unexpected.value.detail == "Knowledge source operation failed"


class _FakeKBManager:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.config_file = self.base_dir / "kb_config.json"
        self.config: dict[str, dict] = {"knowledge_bases": {}}

    def _load_config(self) -> dict:
        return self.config

    def catalog_transaction(self):
        from contextlib import nullcontext

        return nullcontext(self._load_config())

    def _save_config(self) -> None:
        pass

    def list_knowledge_bases(self) -> list[str]:
        return sorted(self.config.get("knowledge_bases", {}).keys())

    def update_kb_status(self, name: str, status: str, progress: dict | None = None) -> None:
        entry = self.config.setdefault("knowledge_bases", {}).setdefault(name, {"path": name})
        entry["status"] = status
        entry["progress"] = progress or {}

    def get_default(self, *, available_names: list[str] | None = None) -> str | None:
        names = available_names if available_names is not None else self.list_knowledge_bases()
        return names[0] if names else None

    def get_knowledge_base_path(self, name: str) -> Path:
        kb_dir = self.base_dir / name
        kb_dir.mkdir(parents=True, exist_ok=True)
        return kb_dir

    def register_lightrag_server_kb(
        self,
        name: str,
        server_url: str,
        *,
        api_key: str = "",
        search_mode: str = "",
        description: str = "",
    ) -> dict:
        if name in self.config.get("knowledge_bases", {}):
            raise ValueError(f"A knowledge base named '{name}' already exists.")
        entry = {
            "path": name,
            "type": "lightrag_server",
            "rag_provider": "lightrag-server",
            "server_url": server_url,
            "api_key": api_key,
            "status": "ready",
        }
        if search_mode:
            entry["search_mode"] = search_mode
        self.config.setdefault("knowledge_bases", {})[name] = entry
        return entry

    def register_weknora_kb(
        self,
        name: str,
        server_url: str,
        api_key: str,
        knowledge_base_id: str,
        *,
        description: str = "",
    ) -> dict:
        if name in self.config.get("knowledge_bases", {}):
            raise ValueError(f"A knowledge base named '{name}' already exists.")
        entry = {
            "path": name,
            "type": "weknora",
            "rag_provider": "weknora",
            "server_url": server_url,
            "api_key": api_key,
            "knowledge_base_id": knowledge_base_id,
            "status": "ready",
        }
        self.config.setdefault("knowledge_bases", {})[name] = entry
        return entry


class _FakeInitializer:
    def __init__(self, kb_name: str, base_dir: str, **_kwargs) -> None:
        self.kb_name = kb_name
        self.base_dir = base_dir
        self.kb_dir = Path(base_dir) / kb_name
        self.raw_dir = self.kb_dir / "raw"
        self.progress_tracker = _kwargs.get("progress_tracker")

    def create_directory_structure(self) -> None:
        self.raw_dir.mkdir(parents=True, exist_ok=True)

    def _register_to_config(self) -> None:
        pass


def _upload_payload() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", ("demo.txt", b"hello", "text/plain"))]


def _invalid_upload_payload() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", ("archive.unsupported", b"binary", "application/octet-stream"))]


def _uppercase_upload_payload() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", ("报告.PDF", b"%PDF-1.4\n", "application/pdf"))]


def _write_ready_llamaindex_version(kb_dir: Path) -> None:
    version_dir = kb_dir / "version-1"
    version_dir.mkdir(parents=True, exist_ok=True)
    (version_dir / "docstore.json").write_text("{}", encoding="utf-8")
    (version_dir / "index_store.json").write_text("{}", encoding="utf-8")
    (version_dir / "meta.json").write_text(
        json.dumps({"provider": "llamaindex", "signature": "sig", "version": "version-1"}),
        encoding="utf-8",
    )


def test_rag_providers_lists_llamaindex_and_pageindex(monkeypatch) -> None:
    monkeypatch.setattr(ima_config_module, "is_ima_configured", lambda: True)
    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/rag-providers")

    assert response.status_code == 200
    payload = response.json()
    by_id = {p["id"]: p for p in payload["providers"]}
    assert set(by_id) == {
        "llamaindex",
        "pageindex",
        "pageindex-oss",
        "graphrag",
        "lightrag",
        "lightrag-server",
        "ima",
        "weknora",
    }
    # LlamaIndex works out of the box; PageIndex needs an API key; GraphRAG and
    # LightRAG are optional local engines (no API key, configured = installed).
    assert by_id["llamaindex"]["requires_api_key"] is False
    assert by_id["pageindex"]["requires_api_key"] is True
    assert by_id["pageindex-oss"]["requires_api_key"] is False
    assert by_id["graphrag"]["requires_api_key"] is False
    assert by_id["lightrag"]["requires_api_key"] is False
    # LightRAG Server is a thin HTTP client: always available, no API key gate
    # (the per-KB endpoint is configured at connect time).
    assert by_id["lightrag-server"]["requires_api_key"] is False
    assert by_id["lightrag-server"]["configured"] is True
    assert by_id["weknora"]["requires_api_key"] is True
    assert by_id["weknora"]["configured"] is True
    # IMA is a thin HTTPS client with no install, but it does need an account
    # credential pair — configured here by the patched account settings.
    assert by_id["ima"]["requires_api_key"] is True
    assert by_id["ima"]["configured"] is True
    # Mode-aware engines advertise their retrieval modes; vector engines don't.
    assert "hybrid" in by_id["lightrag"]["modes"]
    assert "mix" in by_id["lightrag-server"]["modes"]
    assert not by_id["llamaindex"].get("modes")
    # IMA exposes a single retrieval call, so it advertises no modes.
    assert not by_id["ima"].get("modes")


class _ImaListStub:
    def __init__(self, *, result: dict | None = None, error: Exception | None = None) -> None:
        self.result = result or {
            "knowledge_bases": [],
            "next_cursor": "",
            "is_end": True,
        }
        self.error = error
        self.call: tuple[str, str, int] | None = None

    async def search_knowledge_bases(
        self, query: str = "", *, cursor: str = "", limit: int = 20
    ) -> dict:
        self.call = (query, cursor, limit)
        if self.error is not None:
            raise self.error
        return self.result


def test_browse_ima_files_uses_bound_library_and_paginates(monkeypatch) -> None:
    def resolve(ref):
        assert ref == "admin:kb:course"
        return SimpleNamespace(name="course")

    manager = SimpleNamespace(
        config={
            "knowledge_bases": {
                "course": {
                    "type": "ima",
                    "knowledge_base_id": "bound-ima-kb",
                    "client_id": "private-client",
                    "api_key": "private-key",
                }
            }
        }
    )

    manager._load_config = lambda: manager.config

    class StubClient:
        def __init__(self, config, *, timeout):
            assert config.knowledge_base_id == "bound-ima-kb"
            assert config.api_key == "private-key"

        async def get_knowledge_list(self, *, folder_id, cursor, limit):
            assert limit == 50
            if not folder_id:
                assert not cursor
                return ImaKnowledgePage(
                    folders=(ImaFolder("sub", "Notes"),),
                    documents=(ImaDocument("root-file", "Syllabus.md"),),
                    is_end=True,
                )
            assert folder_id == "sub"
            if not cursor:
                return ImaKnowledgePage(
                    documents=(ImaDocument("first", "Limits.md"),),
                    next_cursor="next",
                )
            assert cursor == "next"
            return ImaKnowledgePage(
                documents=(ImaDocument("last", "Series.md"),),
                next_cursor="ignored",
                is_end=True,
            )

    monkeypatch.setattr(knowledge_router_module, "resolve_kb", resolve)
    monkeypatch.setattr(knowledge_router_module, "manager_for_resource", lambda _resource: manager)
    monkeypatch.setattr(knowledge_router_module, "ImaClient", StubClient)
    with TestClient(_build_app()) as client:
        url = "/api/knowledge-bases/admin:kb:course/ima-files"
        root = client.get(url)
        assert root.status_code == 200
        assert root.json() == {
            "folders": [{"id": "sub", "name": "Notes"}],
            "files": [{"id": "root-file", "name": "Syllabus.md"}],
            "next_cursor": "",
        }
        assert "private-key" not in root.text
        assert client.get(url, params={"folder_id": "sub"}).json()["next_cursor"] == "next"
        last = client.get(url, params={"folder_id": "sub", "cursor": "next"}).json()
        assert last["files"] == [{"id": "last", "name": "Series.md"}]
        assert last["next_cursor"] == ""


def test_list_ima_returns_normalized_page(monkeypatch) -> None:
    captured: dict = {}
    stub = _ImaListStub(
        result={
            "knowledge_bases": [{"id": "kb-1", "name": "My Library", "description": "notes"}],
            "next_cursor": "cursor-2",
            "is_end": False,
        }
    )

    def build_client(config):
        captured["config"] = config
        return stub

    monkeypatch.setattr(knowledge_router_module, "ImaClient", build_client, raising=False)
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/list-ima",
            json={
                "client_id": " private-client ",
                "api_key": " private-key ",
                "cursor": " cursor-1 ",
                "limit": 20,
            },
        )

    assert response.status_code == 200
    assert stub.call == ("", "cursor-1", 20)
    assert captured["config"].client_id == "private-client"
    assert captured["config"].api_key == "private-key"
    assert captured["config"].knowledge_base_id == ""
    assert response.json() == stub.result
    assert "private-client" not in response.text
    assert "private-key" not in response.text


def test_list_ima_returns_an_empty_final_page(monkeypatch) -> None:
    stub = _ImaListStub()
    monkeypatch.setattr(knowledge_router_module, "ImaClient", lambda _config: stub, raising=False)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/list-ima",
            json={"client_id": "cid", "api_key": "key"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "knowledge_bases": [],
        "next_cursor": "",
        "is_end": True,
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"client_id": "", "api_key": "key"},
        {"client_id": "cid", "api_key": ""},
        {"client_id": "   ", "api_key": "key"},
        {"client_id": "cid", "api_key": "   "},
    ],
)
def test_list_ima_rejects_missing_credentials(payload: dict) -> None:
    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/list-ima", json=payload)

    assert response.status_code == 400
    assert "required" in response.json()["detail"]


@pytest.mark.parametrize("limit", [0, 51])
def test_list_ima_validates_official_page_limit(limit: int) -> None:
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/list-ima",
            json={"client_id": "cid", "api_key": "key", "limit": limit},
        )

    assert response.status_code == 422


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_detail"),
    [
        (ImaAuthError("private-key rejected"), 401, "IMA rejected the supplied credentials."),
        (ImaRateLimitError("private-key throttled"), 429, "IMA rate limit reached."),
        (ImaAPIError("private-key appeared upstream"), 502, "IMA returned an invalid response."),
        (RuntimeError("private-key transport failure"), 502, "Could not reach Tencent IMA."),
    ],
)
def test_list_ima_maps_upstream_errors_without_leaking_credentials(
    monkeypatch,
    error: Exception,
    expected_status: int,
    expected_detail: str,
) -> None:
    stub = _ImaListStub(error=error)
    monkeypatch.setattr(knowledge_router_module, "ImaClient", lambda _config: stub, raising=False)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/list-ima",
            json={"client_id": "private-client", "api_key": "private-key"},
        )

    assert response.status_code == expected_status
    assert expected_detail in response.json()["detail"]
    assert "private-client" not in response.text
    assert "private-key" not in response.text


@pytest.fixture
def ima_account(tmp_path: Path, monkeypatch) -> RuntimeSettingsService:
    """Account-level IMA settings backed by a throwaway directory."""
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(config_module, "get_runtime_settings_service", lambda: service)
    return service


def test_list_ima_falls_back_to_the_account_credentials(monkeypatch, ima_account) -> None:
    ima_account.save_ima({"client_id": "account-client", "api_key": "account-key"})
    captured: dict = {}
    stub = _ImaListStub()

    def build_client(config):
        captured["config"] = config
        return stub

    monkeypatch.setattr(knowledge_router_module, "ImaClient", build_client, raising=False)
    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/list-ima", json={})

    assert response.status_code == 200
    assert captured["config"].client_id == "account-client"
    assert captured["config"].api_key == "account-key"


def test_list_ima_does_not_complete_half_a_supplied_pair(monkeypatch, ima_account) -> None:
    # Mixing one account's Client ID with another's key would fail at IMA with
    # a confusing verdict; ask for the missing half instead.
    ima_account.save_ima({"client_id": "account-client", "api_key": "account-key"})

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/list-ima", json={"client_id": "other"})

    assert response.status_code == 400
    assert "required" in response.json()["detail"]


def test_ima_config_reports_state_without_echoing_the_key(ima_account) -> None:
    with TestClient(_build_app()) as client:
        assert client.get("/api/knowledge-bases/rag-pipelines/ima/config").json() == {
            "client_id": "",
            "api_key_set": False,
            "configured": False,
        }

        response = client.put(
            "/api/knowledge-bases/rag-pipelines/ima/config",
            json={"client_id": " account-client ", "api_key": " private-key "},
        )

    assert response.status_code == 200
    assert response.json() == {
        "client_id": "account-client",
        "api_key_set": True,
        "configured": True,
    }
    assert "private-key" not in response.text
    assert ima_account.load_ima(include_process_overrides=False)["api_key"] == "private-key"


def test_ima_config_keeps_the_stored_key_when_omitted(ima_account) -> None:
    ima_account.save_ima({"client_id": "account-client", "api_key": "private-key"})

    with TestClient(_build_app()) as client:
        response = client.put(
            "/api/knowledge-bases/rag-pipelines/ima/config",
            json={"client_id": "renamed-client"},
        )

    assert response.status_code == 200
    assert response.json()["api_key_set"] is True
    stored = ima_account.load_ima(include_process_overrides=False)
    assert stored == {"version": 1, "client_id": "renamed-client", "api_key": "private-key"}


def test_ima_config_clears_the_key_on_an_empty_string(ima_account) -> None:
    ima_account.save_ima({"client_id": "account-client", "api_key": "private-key"})

    with TestClient(_build_app()) as client:
        response = client.put(
            "/api/knowledge-bases/rag-pipelines/ima/config",
            json={"api_key": ""},
        )

    assert response.json() == {
        "client_id": "account-client",
        "api_key_set": False,
        "configured": False,
    }


class _ProbeResult:
    def __init__(self) -> None:
        self.ok = True
        self.error = None
        self.description = "notes"

    def to_dict(self) -> dict:
        return {"ok": True, "error": None, "description": self.description}


def _capture_probe(monkeypatch) -> list[tuple[str, str, str]]:
    """Record the credentials the router probes with, without any network."""
    import deeptutor.services.rag.pipelines.ima.probe as probe_module

    calls: list[tuple[str, str, str]] = []

    async def fake_probe(client_id: str, api_key: str, knowledge_base_id: str, **_kwargs):
        calls.append((client_id, api_key, knowledge_base_id))
        return _ProbeResult()

    monkeypatch.setattr(probe_module, "probe_knowledge_base", fake_probe)
    return calls


def _real_manager(monkeypatch, tmp_path: Path):
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    return manager


def test_connect_ima_uses_the_account_pair_without_copying_it(
    monkeypatch, tmp_path: Path, ima_account
) -> None:
    ima_account.save_ima({"client_id": "account-client", "api_key": "account-key"})
    calls = _capture_probe(monkeypatch)
    manager = _real_manager(monkeypatch, tmp_path)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/connect-ima",
            json={"name": "IMA", "knowledge_base_id": "kb-1"},
        )

    assert response.status_code == 200
    # Probed with the account credentials …
    assert calls == [("account-client", "account-key", "kb-1")]
    # … but the KB keeps only the pointer, so rotating the key keeps it working.
    entry = manager.config["knowledge_bases"]["IMA"]
    assert entry["knowledge_base_id"] == "kb-1"
    assert "client_id" not in entry and "api_key" not in entry


def test_connect_ima_pins_supplied_credentials_to_the_kb(
    monkeypatch, tmp_path: Path, ima_account
) -> None:
    ima_account.save_ima({"client_id": "account-client", "api_key": "account-key"})
    calls = _capture_probe(monkeypatch)
    manager = _real_manager(monkeypatch, tmp_path)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/connect-ima",
            json={
                "name": "Other",
                "client_id": "other-client",
                "api_key": "other-key",
                "knowledge_base_id": "kb-2",
            },
        )

    assert response.status_code == 200
    assert calls == [("other-client", "other-key", "kb-2")]
    entry = manager.config["knowledge_bases"]["Other"]
    assert entry["client_id"] == "other-client"
    assert entry["api_key"] == "other-key"


def test_set_rag_provider_mode_persists_validates_and_reflects() -> None:
    with TestClient(_build_app()) as client:
        ok = client.put("/api/knowledge-bases/rag-providers/lightrag/mode", json={"mode": "MIX"})
        assert ok.status_code == 200
        assert ok.json()["mode"] == "mix"  # normalized

        providers = client.get("/api/knowledge-bases/rag-providers").json()["providers"]
        by_id = {p["id"]: p for p in providers}
        assert by_id["lightrag"]["default_mode"] == "mix"

        # Invalid mode for the engine → 400; mode-less engine → 404.
        assert (
            client.put(
                "/api/knowledge-bases/rag-providers/lightrag/mode", json={"mode": "bogus"}
            ).status_code
            == 400
        )
        assert (
            client.put(
                "/api/knowledge-bases/rag-providers/llamaindex/mode", json={"mode": "x"}
            ).status_code
            == 404
        )


def test_supported_file_types_returns_upload_policy(monkeypatch) -> None:
    monkeypatch.setattr(
        knowledge_router_module.FileTypeRouter,
        "accepted_upload_extensions",
        classmethod(lambda cls: {".pdf", ".md", ".docx"}),
    )
    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/supported-file-types")
    assert response.status_code == 200
    payload = response.json()
    assert payload["extensions"] == [".docx", ".md", ".pdf"]
    assert payload["max_file_size_bytes"] > 0
    assert ".pdf" in payload["accept"]
    assert ".doc" not in payload["extensions"]
    assert payload["allow_any_extension"] is False
    # Upload containers are listed separately from parser formats.
    assert payload["archive_extensions"] == [".zip"]
    assert ".zip" not in payload["extensions"]


def test_supported_file_types_can_delegate_all_extensions(monkeypatch) -> None:
    monkeypatch.setattr(
        knowledge_router_module.FileTypeRouter,
        "accepted_upload_extensions",
        classmethod(lambda cls: set()),
    )

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/supported-file-types")

    assert response.status_code == 200
    payload = response.json()
    assert payload["allow_any_extension"] is True
    assert payload["extensions"] == []
    assert payload["accept"] == ""


def test_supported_file_types_follow_the_parser_of_one_kb(monkeypatch, tmp_path) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import indexing_params

    manager = _ready_upload(monkeypatch, tmp_path)
    url = "/api/knowledge-bases/supported-file-types"
    with TestClient(_build_app()) as client:
        docling = client.get(url, params={"parse_engine": "docling"}).json()
        pymupdf = client.get(url, params={"parse_engine": "pymupdf4llm"}).json()
        tika = client.get(url, params={"parse_engine": "tika"}).json()
        assert client.get(url, params={"parse_engine": "nope"}).status_code == 400

        assert client.get(url, params={"kb_name": "kb"}).json()["parse_engine"] is None
        # An unbuilt KB uses its overrides; a published index keeps its own parser.
        entry = manager.config["knowledge_bases"]["kb"]
        entry["indexing_overrides"] = {"parse_engine": "docling"}
        assert client.get(url, params={"kb_name": "kb"}).json()["parse_engine"] == "docling"
        published = tmp_path / "published"
        published.mkdir()
        indexing_params.write_params(
            published, indexing_params.IndexingParams(512, 50, "pymupdf4llm")
        )
        monkeypatch.setattr(indexing_params, "_active_published_storage", lambda *_args: published)
        assert client.get(url, params={"kb_name": "kb"}).json()["parse_engine"] == "pymupdf4llm"
        rejected = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[("files", ("slides.docx", b"x", "application/octet-stream"))],
        )

    assert docling["parse_engine"] == "docling"
    assert ".doc" in docling["extensions"]
    assert ".docx" not in pymupdf["extensions"]
    assert {".pdf", ".md"} <= set(pymupdf["extensions"])
    assert {".pdf", ".docx", ".md"} <= set(tika["extensions"])
    assert tika["allow_any_extension"] is False
    assert rejected.status_code == 400


def test_create_accepts_formats_of_the_chosen_parser_only(monkeypatch, tmp_path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)
    monkeypatch.setattr(knowledge_router_module, "_assert_provider_ready", lambda _provider: None)
    monkeypatch.setattr(
        knowledge_router_module, "_resolve_embedding_form", lambda *args: (None, None)
    )
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={
                "name": "kb",
                "rag_provider": "llamaindex",
                "indexing_overrides": '{"parse_engine": "pymupdf4llm"}',
            },
            files=[("files", ("slides.docx", b"x", "application/octet-stream"))],
        )
    assert response.status_code == 400
    assert ".docx" in response.json()["detail"]


def test_damaged_catalog_is_reported_in_plain_words(monkeypatch, tmp_path) -> None:
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.config.kb_catalog import DAMAGED_CATALOG_MESSAGE

    root = tmp_path / "knowledge_bases"
    root.mkdir()
    (root / "kb_config.json").write_text('{"knowledge_bases": {"demo":')
    monkeypatch.setattr(
        knowledge_router_module, "get_kb_manager", lambda: KnowledgeBaseManager(str(root))
    )
    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases")
    assert response.status_code == 500
    assert response.json()["detail"] == DAMAGED_CATALOG_MESSAGE


def test_graphrag_model_compatibility_probes_candidate_without_switching(
    monkeypatch,
) -> None:
    captured: dict[str, str] = {}

    async def _probe(profile_id: str, model_id: str) -> dict:
        captured.update({"profile_id": profile_id, "model_id": model_id})
        return {
            "status": "compatible",
            "compatible": True,
            "code": "graphrag_model_compatible",
            "message": "The model returned valid GraphRAG structured output.",
            "model": "gpt-4o-mini",
            "binding": "openai",
            "retryable": False,
        }

    monkeypatch.setattr(
        knowledge_router_module,
        "_probe_graphrag_model_compatibility",
        _probe,
        raising=False,
    )

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/rag-pipelines/graphrag/model-compatibility",
            json={"profile_id": "profile-a", "model_id": "model-b"},
        )

    assert response.status_code == 200
    assert captured == {"profile_id": "profile-a", "model_id": "model-b"}
    assert response.json() == {
        "status": "compatible",
        "compatible": True,
        "code": "graphrag_model_compatible",
        "message": "The model returned valid GraphRAG structured output.",
        "model": "gpt-4o-mini",
        "binding": "openai",
        "retryable": False,
    }


def test_graphrag_model_compatibility_hides_unexpected_provider_details(
    monkeypatch,
) -> None:
    async def _probe(_profile_id: str, _model_id: str) -> dict:
        raise RuntimeError("provider leaked sk-secret-must-not-reach-client")

    monkeypatch.setattr(
        knowledge_router_module,
        "_probe_graphrag_model_compatibility",
        _probe,
        raising=False,
    )

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/rag-pipelines/graphrag/model-compatibility",
            json={"profile_id": "profile-a", "model_id": "model-b"},
        )

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "GraphRAG compatibility could not be tested because of an internal error."
    )
    assert "sk-secret" not in response.text


def test_create_kb_does_not_require_llm_precheck(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "KnowledgeBaseInitializer", _FakeInitializer)
    # Patch the source module, not the router's namespace: the router does not
    # import this symbol at all, so a `raising=False` patch on it would create
    # an attribute nobody reads and the guard would pass no matter what.
    monkeypatch.setattr(
        "deeptutor.services.llm.config.get_llm_config",
        lambda: (_ for _ in ()).throw(RuntimeError("should not be called")),
    )

    async def _noop_init_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", _noop_init_task)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-new", "rag_provider": "llamaindex"},
            files=_upload_payload(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "kb-new"
    assert isinstance(body.get("task_id"), str) and body["task_id"]
    assert manager.config["knowledge_bases"]["kb-new"]["rag_provider"] == "llamaindex"
    assert manager.config["knowledge_bases"]["kb-new"]["needs_reindex"] is False


def test_create_coerces_legacy_provider_to_llamaindex(monkeypatch, tmp_path: Path) -> None:
    """Unknown/removed provider strings silently normalize to llamaindex."""
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    async def _noop_init_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", _noop_init_task)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-legacy", "rag_provider": "raganything"},
            files=_upload_payload(),
        )

    assert response.status_code == 200
    assert manager.config["knowledge_bases"]["kb-legacy"]["rag_provider"] == "llamaindex"


def test_create_preserves_known_nondefault_provider(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "KnowledgeBaseInitializer", _FakeInitializer)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    pageindex_config = importlib.import_module("deeptutor.services.rag.pipelines.pageindex.config")
    monkeypatch.setattr(pageindex_config, "is_pageindex_configured", lambda: True)

    async def _noop_init_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", _noop_init_task)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-page", "rag_provider": "pageindex"},
            files=[("files", ("demo.pdf", b"%PDF-1.4\n", "application/pdf"))],
        )

    assert response.status_code == 200
    assert manager.config["knowledge_bases"]["kb-page"]["rag_provider"] == "pageindex"


def test_create_rejects_invalid_files_before_registering_kb(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-invalid", "rag_provider": "llamaindex"},
            files=_invalid_upload_payload(),
        )

    assert response.status_code == 400
    assert "unsupported file type" in response.json()["detail"].lower()
    assert "kb-invalid" not in manager.config["knowledge_bases"]


def test_create_rejects_invalid_kb_name_before_registering_kb(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "bad/name", "rag_provider": "llamaindex"},
            files=_upload_payload(),
        )

    assert response.status_code == 400
    assert "reserved characters" in response.json()["detail"].lower()
    assert manager.config["knowledge_bases"] == {}


def test_create_normalizes_uploaded_extension_to_lowercase(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "KnowledgeBaseInitializer", _FakeInitializer)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    async def _noop_init_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", _noop_init_task)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-uppercase", "rag_provider": "llamaindex"},
            files=_uppercase_upload_payload(),
        )

    assert response.status_code == 200
    assert response.json()["files"] == ["报告.pdf"]
    assert (tmp_path / "knowledge_bases" / "kb-uppercase" / "raw" / "报告.pdf").exists()


def test_create_extracts_zip_without_optional_markitdown(monkeypatch, tmp_path: Path) -> None:
    from deeptutor.services.parsing import service as parsing

    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "KnowledgeBaseInitializer", _FakeInitializer)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)
    monkeypatch.setattr(parsing.ParseService, "active_engine", lambda self: "text_only")
    real_get_parser = parsing.get_parser

    def get_parser(name):
        if name == "markitdown":
            raise ImportError("optional parser not installed")
        return real_get_parser(name)

    monkeypatch.setattr(parsing, "get_parser", get_parser)
    assert ".zip" not in knowledge_router_module.FileTypeRouter.accepted_upload_extensions()

    async def noop(*_args, **_kwargs):
        pass

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", noop)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("notes.md", "# lesson")
        zipped.writestr("../../escape.md", "# unsafe path")
        zipped.writestr("ignored.exe", b"ignored")
        zipped.writestr("nested.zip", b"PK\x03\x04")
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-zip", "rag_provider": "llamaindex"},
            files=[("files", ("notes.zip", archive.getvalue(), "application/zip"))],
        )
    assert response.status_code == 200, response.text
    assert response.json()["files"] == ["notes.md"]
    raw = manager.base_dir / "kb-zip" / "raw"
    assert (raw / "notes.md").read_text() == "# lesson"
    assert not (raw / "notes.zip").exists()
    assert not (raw / "ignored.exe").exists()
    assert not (raw / "nested.zip").exists()
    assert not (raw / "escape.md").exists()
    assert not (manager.base_dir / "escape.md").exists()


@pytest.mark.parametrize("payload", [b"not a zip", b"PK\x03\x04"])
def test_create_rejects_invalid_zip_without_writing_documents(
    monkeypatch, tmp_path: Path, payload: bytes
) -> None:
    from deeptutor.services.parsing.service import ParseService

    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "KnowledgeBaseInitializer", _FakeInitializer)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)
    monkeypatch.setattr(ParseService, "active_engine", lambda self: "text_only")

    async def noop(*_args, **_kwargs):
        pass

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", noop)
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-invalid-zip", "rag_provider": "llamaindex"},
            files=[("files", ("broken.zip", payload, "application/zip"))],
        )
        assert response.status_code == 400
        assert "kb-invalid-zip" not in manager.config["knowledge_bases"]
        assert not (manager.base_dir / "kb-invalid-zip").exists()
        retry = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-invalid-zip", "rag_provider": "llamaindex"},
            files=[("files", ("notes.md", b"# lesson", "text/markdown"))],
        )
    assert retry.status_code == 200, retry.text


def test_rejected_zip_can_retry_name_with_real_catalog(monkeypatch, tmp_path: Path) -> None:
    import tempfile

    from deeptutor.knowledge import staging
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.parsing.service import ParseService

    private_tmp = tmp_path / "staging"
    private_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(private_tmp))
    original_locks = set(staging._staging_locks)

    base = tmp_path / "knowledge_bases"
    manager = KnowledgeBaseManager(base_dir=str(base))
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", base)
    monkeypatch.setattr(ParseService, "active_engine", lambda self: "text_only")

    async def noop(*_args, **_kwargs):
        pass

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", noop)
    with TestClient(_build_app()) as client:
        rejected = client.post(
            "/api/knowledge-bases",
            data={"name": "retry", "rag_provider": "llamaindex"},
            files=[("files", ("broken.zip", b"not a zip", "application/zip"))],
        )
        assert rejected.status_code == 400
        assert "retry" not in KnowledgeBaseManager(base_dir=str(base)).list_knowledge_bases()
        assert not (base / "retry").exists()
        assert not (private_tmp / staging.STAGING_LOCK_DIRNAME).exists()
        assert set(staging._staging_locks) == original_locks
        retry = client.post(
            "/api/knowledge-bases",
            data={"name": "retry", "rag_provider": "llamaindex"},
            files=[("files", ("notes.md", b"# lesson", "text/markdown"))],
        )
    assert retry.status_code == 200, retry.text
    assert (base / "retry" / "raw" / "notes.md").read_text() == "# lesson"


def test_concurrent_create_of_same_name_keeps_winner_documents(monkeypatch, tmp_path: Path) -> None:
    import httpx

    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.parsing.service import ParseService

    base = tmp_path / "knowledge_bases"
    manager = KnowledgeBaseManager(base_dir=str(base))
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", base)
    monkeypatch.setattr(ParseService, "active_engine", lambda self: "text_only")

    async def noop(*_args, **_kwargs):
        pass

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", noop)

    def lesson_zip(text: str) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("lesson.md", text)
        return buffer.getvalue()

    async def scenario():
        a_staged = asyncio.Event()
        b_finished = asyncio.Event()
        save = knowledge_router_module._save_uploaded_files_off_loop

        async def pause_a_after_staging(files, *args, **kwargs):
            result = await save(files, *args, **kwargs)
            if files[0].filename == "a.zip":
                a_staged.set()
                await b_finished.wait()
            return result

        monkeypatch.setattr(
            knowledge_router_module, "_save_uploaded_files_off_loop", pause_a_after_staging
        )
        transport = httpx.ASGITransport(app=_build_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            def create(filename: str, text: str):
                return client.post(
                    "/api/knowledge-bases",
                    data={"name": "shared", "rag_provider": "llamaindex"},
                    files=[("files", (filename, lesson_zip(text), "application/zip"))],
                )

            request_a = asyncio.create_task(create("a.zip", "# from A"))
            await a_staged.wait()
            response_b = await create("b.zip", "# from B")
            b_finished.set()
            return await request_a, response_b

    response_a, response_b = asyncio.run(scenario())

    assert response_b.status_code == 200, response_b.text
    assert response_a.status_code == 400
    assert response_a.json()["detail"] == "Knowledge base 'shared' already exists"
    assert (base / "shared" / "raw" / "lesson.md").read_text() == "# from B"


@pytest.mark.parametrize("case", ["direct", "zip", "folder_conflict"])
def test_create_publishes_staged_files_before_concurrent_append(
    monkeypatch, tmp_path: Path, case: str
) -> None:
    import threading

    import httpx

    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.parsing.service import ParseService

    base = tmp_path / "knowledge_bases"
    manager = KnowledgeBaseManager(base_dir=str(base))
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", base)
    monkeypatch.setattr(ParseService, "active_engine", lambda self: "text_only")

    async def noop(*_args, **_kwargs):
        pass

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", noop)
    monkeypatch.setattr(knowledge_router_module, "run_upload_processing_task", noop)

    if case == "folder_conflict":
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("chapter.md/lesson.md", "# from create")
            archive.writestr("other.md", "# other")
        create_files = [("files", ("lessons.zip", buffer.getvalue(), "application/zip"))]
        append_files = [("files", ("chapter.md", b"# from append", "text/markdown"))]
    elif case == "zip":
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("lesson.md", "# from create")
            archive.writestr("same.md", "# shared")
        create_files = [("files", ("lessons.zip", buffer.getvalue(), "application/zip"))]
    else:
        create_files = [
            ("files", ("lesson.md", b"# from create", "text/markdown")),
            ("files", ("same.md", b"# shared", "text/markdown")),
        ]

    if case != "folder_conflict":
        append_files = [
            ("files", ("lesson.md", b"# from append", "text/markdown")),
            ("files", ("same.md", b"# shared", "text/markdown")),
        ]

    registered = threading.Event()
    resume = threading.Event()
    raw = base / "shared" / "raw"
    publish = knowledge_router_module._publish_staged_files

    def pause_before_publish(*args, **kwargs):
        registered.set()
        assert resume.wait(timeout=30)
        return publish(*args, **kwargs)

    monkeypatch.setattr(knowledge_router_module, "_publish_staged_files", pause_before_publish)

    async def scenario():
        append_started = asyncio.Event()
        save = knowledge_router_module._save_uploaded_files_off_loop

        async def mark_append(files, target_dir, *args, **kwargs):
            if target_dir == raw:
                append_started.set()
            return await save(files, target_dir, *args, **kwargs)

        monkeypatch.setattr(knowledge_router_module, "_save_uploaded_files_off_loop", mark_append)
        transport = httpx.ASGITransport(app=_build_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            create = asyncio.create_task(
                client.post(
                    "/api/knowledge-bases",
                    data={"name": "shared", "rag_provider": "llamaindex"},
                    files=create_files,
                )
            )
            try:
                assert await asyncio.to_thread(registered.wait, 30)
                append = asyncio.create_task(
                    client.post("/api/knowledge-bases/shared/upload", files=append_files)
                )
                await asyncio.wait_for(append_started.wait(), timeout=10)
                # The append reached the actual raw directory while creation
                # paused, but it cannot write until the create batch publishes.
                done, _ = await asyncio.wait({append}, timeout=0.5)
                assert not done
            finally:
                resume.set()
            return await append, await create

    append, create = asyncio.run(scenario())

    assert create.status_code == 200, create.text
    if case == "folder_conflict":
        # The folder is published first, so this conflicting direct upload is
        # rejected just as it would be against an already-created KB.
        assert append.status_code == 400, append.text
        assert sorted(create.json()["files"]) == ["chapter.md/lesson.md", "other.md"]
        assert (raw / "chapter.md" / "lesson.md").read_text() == "# from create"
        assert (raw / "other.md").read_text() == "# other"
    else:
        assert append.status_code == 200, append.text
        assert append.json()["files"] == ["lesson (2).md"]
        assert sorted(create.json()["files"]) == ["lesson.md", "same.md"]
        assert (raw / "lesson.md").read_text() == "# from create"
        assert (raw / "lesson (2).md").read_text() == "# from append"
        assert (raw / "same.md").read_text() == "# shared"
        assert sorted(path.name for path in raw.iterdir()) == [
            "lesson (2).md",
            "lesson.md",
            "same.md",
        ]


def test_pageindex_oss_zip_never_treats_disjoint_formats_as_unrestricted(monkeypatch, tmp_path):
    router = knowledge_router_module
    manager = _ready_upload(monkeypatch, tmp_path)
    manager.config["knowledge_bases"]["kb"]["rag_provider"] = "pageindex-oss"
    monkeypatch.setattr(router, "_assert_provider_ready", lambda _provider: None)
    monkeypatch.setattr(router.FileTypeRouter, "accepted_upload_extensions", lambda: {".md"})

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/kb/upload", files=_gbk_zip_upload())

    assert response.status_code == 400
    assert "parser" in response.json()["detail"]
    assert not list((manager.base_dir / "kb" / "raw").iterdir())


@pytest.mark.parametrize(
    "provider", ["pageindex", "pageindex-oss", "llamaindex", "lightrag", "graphrag"]
)
@pytest.mark.parametrize("append", [False, True])
@pytest.mark.parametrize("include_supported", [False, True])
def test_zip_filters_members_before_indexing(
    monkeypatch, tmp_path, provider, append, include_supported
):
    from deeptutor.services.rag.service import RAGService

    router = knowledge_router_module
    manager = (
        _ready_kb_manager(tmp_path) if append else _FakeKBManager(tmp_path / "knowledge_bases")
    )
    if append:
        manager.config["knowledge_bases"]["kb"]["rag_provider"] = provider
    monkeypatch.setattr(router, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(router, "_kb_base_dir", manager.base_dir)
    monkeypatch.setattr(router, "_assert_provider_ready", lambda _provider: None)
    monkeypatch.setattr(
        router.FileTypeRouter, "accepted_upload_extensions", lambda: {".pdf", ".md", ".json"}
    )
    monkeypatch.setattr(router, "_resolve_embedding_form", lambda *args: (None, None))
    monkeypatch.setattr(router, "_freeze_default_indexing_llm", lambda: None)
    monkeypatch.setattr(router, "_freeze_append_indexing", lambda *args: None)
    indexed = []

    async def initialize(self, *, file_paths, **kwargs):
        indexed.extend(file_paths)
        return True

    async def upload(*, uploaded_file_paths, **kwargs):
        indexed.extend(uploaded_file_paths)

    monkeypatch.setattr(RAGService, "initialize", initialize)
    monkeypatch.setattr(router, "run_upload_processing_task", upload)
    archive = io.BytesIO()
    supported = "课件/lesson.pdf" if provider == "pageindex-oss" else "课件/lesson.md"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("ignored.exe", b"ignored")
        if provider in {"pageindex", "pageindex-oss"}:
            zipped.writestr("data.json", "{}")
        if provider == "pageindex-oss":
            zipped.writestr("notes.md", "# unsupported")
        if include_supported:
            zipped.writestr(supported.replace(".pdf", ".PDF"), b"lesson")
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload" if append else "/api/knowledge-bases",
            data={"name": "kb", "rag_provider": provider},
            files=[("files", ("documents.ZIP", archive.getvalue(), "application/zip"))],
        )
    raw = manager.base_dir / "kb" / "raw"
    if include_supported:
        assert response.status_code == 200, response.text
        assert response.json()["files"] == [supported]
        assert [Path(path) for path in indexed] == [raw / supported]
        assert (raw / supported).read_bytes() == b"lesson"
        assert not (raw / "data.json").exists()
        assert not (raw / "notes.md").exists()
    else:
        assert response.status_code == 400, response.text
        assert "no supported files" in response.json()["detail"]
        assert not indexed
        if append:
            assert not list(raw.iterdir())
        else:
            assert "kb" not in manager.config["knowledge_bases"]
            assert not raw.parent.exists()


@pytest.mark.parametrize(("role", "fail"), [("user", False), ("admin", True)])
def test_initialization_task_installs_owner_scope_and_restores_caller(
    monkeypatch, tmp_path: Path, role: str, fail: bool
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["kb"] = {"path": "kb", "status": "initializing"}
    raw_dir = manager.base_dir / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    owner = CurrentUser(
        id=f"owner-{role}",
        username=f"owner-{role}",
        role=role,
        scope=UserScope(kind=role, user_id=f"owner-{role}", root=tmp_path / "owner"),
    )
    ambient = CurrentUser(
        id="ambient",
        username="ambient",
        role="user",
        scope=UserScope(kind="user", user_id="ambient", root=tmp_path / "ambient"),
    )

    async def process_documents():
        assert get_current_user_or_none() == owner
        if fail:
            raise RuntimeError("indexing failed")

    tracker = SimpleNamespace(task_id=None, update=lambda *_args, **_kwargs: None)
    initializer = SimpleNamespace(
        owner=owner,
        progress_tracker=tracker,
        kb_name="kb",
        base_dir=manager.base_dir,
        raw_dir=raw_dir,
        process_documents=process_documents,
        index_published=False,
    )
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    token = set_current_user(ambient)
    try:
        asyncio.run(
            knowledge_router_module.run_initialization_task(
                initializer, f"owner-scope-{role}-{fail}"
            )
        )
        assert get_current_user_or_none() == ambient
    finally:
        reset_current_user(token)


def test_upload_returns_409_when_kb_needs_reindex(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["legacy-kb"] = {
        "path": "legacy-kb",
        "rag_provider": "llamaindex",
        "needs_reindex": True,
        "status": "needs_reindex",
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/legacy-kb/upload", files=_upload_payload())

    assert response.status_code == 409
    assert "needs reindex" in response.json()["detail"].lower()


def test_upload_ready_kb_returns_task_id(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["ready-kb"] = {
        "path": "ready-kb",
        "rag_provider": "llamaindex",
        "needs_reindex": False,
        "status": "ready",
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    async def _noop_upload_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_upload_processing_task", _noop_upload_task)

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/ready-kb/upload", files=_upload_payload())

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body.get("task_id"), str) and body["task_id"]


def test_upload_flips_ready_kb_to_processing_before_dispatch(monkeypatch, tmp_path: Path) -> None:
    """An existing ready KB must not keep reporting ``ready`` between the
    accepted upload response and the background task's first progress write."""
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["ready-kb"] = {
        "path": "ready-kb",
        "rag_provider": "llamaindex",
        "needs_reindex": False,
        "status": "ready",
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    async def _noop_upload_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_upload_processing_task", _noop_upload_task)

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/ready-kb/upload", files=_upload_payload())

    assert response.status_code == 200
    entry = manager.config["knowledge_bases"]["ready-kb"]
    assert entry["status"] == "processing"
    # Stage must be a member of the frontend's LIVE_PROGRESS_STAGES set.
    assert entry["progress"]["stage"] == "starting"
    assert entry["progress"]["task_id"] == response.json()["task_id"]


def test_upload_task_marks_provider_failures_as_error(monkeypatch, tmp_path: Path) -> None:
    base_dir = tmp_path / "knowledge_bases"
    kb_dir = base_dir / "kb"
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True)
    _write_ready_llamaindex_version(kb_dir)
    (base_dir / "kb_config.json").write_text(
        json.dumps(
            {
                "knowledge_bases": {
                    "kb": {
                        "path": "kb",
                        "rag_provider": "llamaindex",
                        "status": "ready",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    source = tmp_path / "bad.txt"
    source.write_text("bad", encoding="utf-8")

    class _FailingRagService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def add_documents(self, *_args, **_kwargs) -> bool:
            raise RuntimeError("parse failed loudly")

    monkeypatch.setattr(
        "deeptutor.knowledge.add_documents.RAGService",
        _FailingRagService,
    )

    asyncio.run(
        knowledge_router_module.run_upload_processing_task(
            kb_name="kb",
            base_dir=str(base_dir),
            uploaded_file_paths=[str(source)],
            task_id="upload-failure-test",
            rag_provider="llamaindex",
        )
    )

    persisted = json.loads((base_dir / "kb_config.json").read_text(encoding="utf-8"))
    entry = persisted["knowledge_bases"]["kb"]
    assert entry["status"] == "error"
    assert "parse failed loudly" in entry["last_error"]
    assert entry["progress"]["stage"] == "error"
    assert entry["progress"]["indexed_count"] == 0


def test_upload_task_bootstraps_empty_llamaindex_kb(monkeypatch, tmp_path: Path) -> None:
    """An empty LlamaIndex KB (no version-N) must accept its first upload (#1481)."""
    base_dir = tmp_path / "knowledge_bases"
    kb_dir = base_dir / "kb"
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True)
    (kb_dir / "metadata.json").write_text(
        json.dumps({"rag_provider": "llamaindex", "needs_reindex": False}),
        encoding="utf-8",
    )
    (base_dir / "kb_config.json").write_text(
        json.dumps(
            {
                "knowledge_bases": {
                    "kb": {
                        "path": "kb",
                        "rag_provider": "llamaindex",
                        "status": "ready",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    source = tmp_path / "README.md"
    source.write_text("hello", encoding="utf-8")

    class _SuccessfulRagService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def add_documents(self, *_args, **_kwargs) -> bool:
            return True

    monkeypatch.setattr(
        "deeptutor.knowledge.add_documents.RAGService",
        _SuccessfulRagService,
    )

    asyncio.run(
        knowledge_router_module.run_upload_processing_task(
            kb_name="kb",
            base_dir=str(base_dir),
            uploaded_file_paths=[str(source)],
            task_id="upload-empty-kb-bootstrap",
            rag_provider="llamaindex",
        )
    )

    persisted = json.loads((base_dir / "kb_config.json").read_text(encoding="utf-8"))
    entry = persisted["knowledge_bases"]["kb"]
    assert entry["status"] == "ready"
    assert "last_error" not in entry
    assert entry.get("last_indexed_count") == 1
    assert entry.get("last_indexed_action") == "upload"
    metadata = json.loads((kb_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata.get("file_hashes")


def test_upload_task_with_folder_root_preserves_subfolder_structure(
    monkeypatch, tmp_path: Path
) -> None:
    """A linked-folder sync (folder_root set) stages a nested file under the
    same relative subpath in raw/, instead of flattening it to its basename
    and colliding with a same-named file from another subfolder (#866)."""
    base_dir = tmp_path / "knowledge_bases"
    kb_dir = base_dir / "kb"
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True)
    _write_ready_llamaindex_version(kb_dir)
    (base_dir / "kb_config.json").write_text(
        json.dumps(
            {
                "knowledge_bases": {
                    "kb": {
                        "path": "kb",
                        "rag_provider": "llamaindex",
                        "status": "ready",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    linked_folder = tmp_path / "linked"
    (linked_folder / "sub").mkdir(parents=True)
    doc = linked_folder / "sub" / "note.md"
    doc.write_text("hello", encoding="utf-8")

    class _SucceedingRagService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def add_documents(self, *_args, **_kwargs) -> bool:
            return True

    monkeypatch.setattr(
        "deeptutor.knowledge.add_documents.RAGService",
        _SucceedingRagService,
    )

    asyncio.run(
        knowledge_router_module.run_upload_processing_task(
            kb_name="kb",
            base_dir=str(base_dir),
            uploaded_file_paths=[str(doc)],
            task_id="folder-sync-test",
            rag_provider="llamaindex",
            folder_root=str(linked_folder),
        )
    )

    assert (raw_dir / "sub" / "note.md").read_text(encoding="utf-8") == "hello"
    assert not (raw_dir / "note.md").exists()


def test_list_files_accepts_default_alias(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["actual-kb"] = {
        "path": "actual-kb",
        "status": "ready",
    }
    raw_dir = manager.base_dir / "actual-kb" / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "demo.txt").write_text("hello", encoding="utf-8")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/default/files")

    assert response.status_code == 200
    assert response.json()["files"][0]["name"] == "demo.txt"


def test_list_fallback_reports_error_status(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["broken-kb"] = {
        "path": "broken-kb",
        "status": "ready",
    }
    (manager.base_dir / "broken-kb").mkdir(parents=True)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases")

    assert response.status_code == 200
    [item] = response.json()
    assert item["status"] == "error"
    assert item["progress"]["stage"] == "error"
    assert "get_info" in item["progress"]["error"]


def test_list_reuses_manager_config_snapshot(monkeypatch, tmp_path: Path) -> None:
    class _CountingKBManager:
        def __init__(self) -> None:
            self.base_dir = tmp_path / "knowledge_bases"
            self.base_dir.mkdir(parents=True)
            self.names = ["kb-a", "kb-b", "kb-c"]
            self.list_calls = 0
            self.default_calls = 0
            self.info_calls: list[tuple[str, bool, str | None]] = []

        def list_knowledge_bases(self) -> list[str]:
            self.list_calls += 1
            return self.names

        def get_default(self, *, available_names: list[str] | None = None) -> str:
            self.default_calls += 1
            assert available_names == self.names
            return self.names[0]

        def get_info(
            self,
            name: str,
            *,
            refresh_config: bool,
            default_name: str | None,
        ) -> dict:
            self.info_calls.append((name, refresh_config, default_name))
            return {
                "name": name,
                "path": str(self.base_dir / name),
                "is_default": name == default_name,
                "statistics": {},
                "metadata": {"name": name},
                "status": "ready",
                "progress": None,
            }

    manager = _CountingKBManager()
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "list_visible_kb_access", lambda: [])

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases")

    assert response.status_code == 200
    assert [item["name"] for item in response.json()] == manager.names
    assert manager.list_calls == 1
    assert manager.default_calls == 1
    assert manager.info_calls == [(name, False, "kb-a") for name in manager.names]


def _ready_kb_manager(tmp_path: Path, name: str = "kb") -> "_FakeKBManager":
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"][name] = {
        "path": name,
        "rag_provider": "llamaindex",
        "needs_reindex": False,
        "status": "ready",
    }
    (manager.base_dir / name / "raw").mkdir(parents=True, exist_ok=True)
    return manager


def test_create_folder_makes_subdir(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/kb/folders", json={"path": "Papers/2024"})

    assert response.status_code == 200
    assert response.json()["path"] == "Papers/2024"
    assert (manager.base_dir / "kb" / "raw" / "Papers" / "2024").is_dir()


def test_create_folder_rejects_traversal(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/kb/folders", json={"path": "../escape"})

    assert response.status_code == 400


def test_list_files_returns_nested_tree(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    raw = manager.base_dir / "kb" / "raw"
    (raw / "Papers").mkdir(parents=True)
    (raw / "Papers" / "a.pdf").write_text("%PDF-1.4\n", encoding="utf-8")
    (raw / "root.txt").write_text("hi", encoding="utf-8")
    (raw / "Empty").mkdir()
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/kb/files")

    assert response.status_code == 200
    entries = {e["name"]: e for e in response.json()["files"]}
    assert entries["Papers"]["type"] == "folder"
    assert entries["Empty"]["type"] == "folder"  # empty folder still shows
    assert entries["Papers/a.pdf"]["type"] == "file"
    assert entries["root.txt"]["type"] == "file"


def test_remote_kb_file_listing_is_empty_without_creating_local_storage(
    monkeypatch, tmp_path: Path
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.register_lightrag_server_kb("remote", "http://localhost:9621")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/remote/files")

    assert response.status_code == 200
    assert response.json() == {"files": []}
    assert not (manager.base_dir / "remote").exists()


@pytest.mark.parametrize(
    ("method", "url", "kwargs"),
    [
        ("get", "/api/knowledge-bases/remote/files/demo.txt", {}),
        ("get", "/api/knowledge-bases/remote/file-preview-text/demo.txt", {}),
        ("delete", "/api/knowledge-bases/remote/files/demo.txt", {}),
        ("post", "/api/knowledge-bases/remote/folders", {"json": {"path": "notes"}}),
        (
            "post",
            "/api/knowledge-bases/remote/files/move",
            {"json": {"source": "demo.txt", "dest_folder": "notes"}},
        ),
        ("post", "/api/knowledge-bases/remote/upload", {"files": _upload_payload()}),
    ],
)
def test_remote_kb_rejects_local_file_operations_without_creating_storage(
    monkeypatch, tmp_path: Path, method: str, url: str, kwargs: dict
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.register_lightrag_server_kb("remote", "http://localhost:9621")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = getattr(client, method)(url, **kwargs)

    assert response.status_code == 409
    assert "external resource" in response.json()["detail"]
    assert not (manager.base_dir / "remote").exists()


def test_list_files_returns_404_for_unknown_kb_without_creating_storage(
    monkeypatch, tmp_path: Path
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/missing/files")

    assert response.status_code == 404
    assert not (manager.base_dir / "missing").exists()


def test_raw_file_download_rejects_traversal(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    (manager.base_dir / "secret.txt").write_text("secret", encoding="utf-8")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/kb/files/%2E%2E/secret.txt")

    assert response.status_code == 403


def test_raw_file_download_serves_html_sandboxed(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    raw_dir = manager.base_dir / "kb" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "pwn.html").write_text(
        "<script>fetch('/api/auth/status')</script>", encoding="utf-8"
    )
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/kb/files/pwn.html")

    assert response.status_code == 200
    assert response.headers["content-security-policy"] == "sandbox"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "<script>" in response.text


def test_upload_preserves_folder_structure(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    async def _noop_upload_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_upload_processing_task", _noop_upload_task)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[("files", ("note.txt", b"hi", "text/plain"))],
            data={"rel_paths": "MyFolder/sub/note.txt"},
        )

    assert response.status_code == 200
    assert (manager.base_dir / "kb" / "raw" / "MyFolder" / "sub" / "note.txt").is_file()


def test_upload_allows_same_filename_in_different_folders(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    async def _noop_upload_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_upload_processing_task", _noop_upload_task)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[
                ("files", ("note.txt", b"one", "text/plain")),
                ("files", ("note.txt", b"two", "text/plain")),
            ],
            data={"rel_paths": ["ModuleA/note.txt", "ModuleB/note.txt"]},
        )

    assert response.status_code == 200
    assert (manager.base_dir / "kb" / "raw" / "ModuleA" / "note.txt").is_file()
    assert (manager.base_dir / "kb" / "raw" / "ModuleB" / "note.txt").is_file()


def test_upload_places_a_batch_under_dest_subdir(monkeypatch, tmp_path: Path) -> None:
    """A folder pick reports paths relative to the chosen directory, so its
    ancestors never reach the server. dest_subdir re-attaches the batch where
    it belongs instead of stacking every batch at the KB root (#866)."""
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    async def _noop_upload_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_upload_processing_task", _noop_upload_task)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[("files", ("README.txt", b"cli", "text/plain"))],
            data={
                "rel_paths": "DingTalkCLI/README.txt",
                "dest_subdir": "AppDev",
            },
        )

    assert response.status_code == 200
    raw = manager.base_dir / "kb" / "raw"
    assert (raw / "AppDev" / "DingTalkCLI" / "README.txt").is_file()
    assert not (raw / "DingTalkCLI").exists()


def test_upload_dest_subdir_refuses_traversal(monkeypatch, tmp_path: Path) -> None:
    """dest_subdir is caller-supplied, so it goes through the same guard as a
    directory upload's own relative path — it can never escape raw/."""
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    async def _noop_upload_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_upload_processing_task", _noop_upload_task)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[("files", ("note.txt", b"hi", "text/plain"))],
            data={"dest_subdir": "../../escaped"},
        )

    assert response.status_code == 400
    assert not (manager.base_dir.parent / "escaped").exists()


def test_upload_without_dest_subdir_is_unchanged(monkeypatch, tmp_path: Path) -> None:
    """The parameter is optional; omitting it keeps the previous placement."""
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    async def _noop_upload_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_upload_processing_task", _noop_upload_task)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[("files", ("note.txt", b"hi", "text/plain"))],
            data={"rel_paths": "Folder/note.txt"},
        )

    assert response.status_code == 200
    assert (manager.base_dir / "kb" / "raw" / "Folder" / "note.txt").is_file()


def _gbk_zip_upload() -> list[tuple[str, tuple[str, bytes, str]]]:
    data = legacy_zip_bytes([("讲义.md".encode("gbk"), b"# notes")])
    return [("files", ("course.zip", data, "application/zip"))]


def _cafe_zip_upload(filename: str = "cafe.zip") -> list[tuple[str, tuple[str, bytes, str]]]:
    # CP437 "café.md" with a Unicode Path field: fine by default, but the bytes
    # are valid in neither GBK nor UTF-8.
    raw = b"caf\x82.md"
    data = legacy_zip_bytes(
        [("ok.md", b"ok"), (raw, b"x")], {raw: unicode_path_field(raw, "café.md")}
    )
    return [("files", (filename, data, "application/zip"))]


def _noop_upload_processing(monkeypatch) -> None:
    async def _noop_upload_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_upload_processing_task", _noop_upload_task)


def test_upload_reads_zip_names_in_the_chosen_encoding(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    _noop_upload_processing(monkeypatch)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=_gbk_zip_upload(),
            data={"zip_name_encoding": "gbk"},
        )

    assert response.status_code == 200
    assert response.json()["files"] == ["讲义.md"]
    assert (manager.base_dir / "kb" / "raw" / "讲义.md").read_bytes() == b"# notes"


def test_upload_keeps_zip_folders_in_the_chosen_encoding(monkeypatch, tmp_path: Path) -> None:
    # Two weeks hold a file with the same name; the folders keep them apart.
    # The second byte of 乗 is 0x5C, which must not split its folder.
    members = {
        "第一周/讲义.md": b"week 1",
        "第二周/讲义.md": b"week 2",
        "乗法/讲义.md": b"multiplication",
    }
    data = legacy_zip_bytes([(name.encode("gbk"), body) for name, body in members.items()])
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    _noop_upload_processing(monkeypatch)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[("files", ("course.zip", data, "application/zip"))],
            data={"zip_name_encoding": "gbk"},
        )

    assert response.status_code == 200
    assert sorted(response.json()["files"]) == sorted(members)
    raw = manager.base_dir / "kb" / "raw"
    for name, body in members.items():
        assert (raw / name).read_bytes() == body


def test_upload_without_zip_name_encoding_keeps_zipfile_names(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    _noop_upload_processing(monkeypatch)

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/kb/upload", files=_gbk_zip_upload())

    assert response.status_code == 200
    assert response.json()["files"] == ["讲义.md".encode("gbk").decode("cp437")]


@pytest.mark.parametrize("encoding", ["gbk", "utf-8"])
def test_upload_rejects_zip_names_invalid_in_the_chosen_encoding(
    monkeypatch, tmp_path: Path, encoding: str
) -> None:
    manager = _ready_kb_manager(tmp_path)
    raw = manager.base_dir / "kb" / "raw"
    (raw / "keep.md").write_bytes(b"existing")
    entry_before = dict(manager.config["knowledge_bases"]["kb"])
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    _noop_upload_processing(monkeypatch)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=_cafe_zip_upload(),
            data={"zip_name_encoding": encoding},
        )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail.startswith(f"Some file names in 'cafe.zip' are not valid {encoding}.")
    assert "zip_name_encoding to 'auto'" in detail
    assert sorted(p.name for p in raw.iterdir()) == ["keep.md"]
    assert manager.config["knowledge_bases"]["kb"] == entry_before


def _ready_upload(monkeypatch, tmp_path: Path) -> "_FakeKBManager":
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    _noop_upload_processing(monkeypatch)
    return manager


def test_upload_with_zip_name_encoding_still_reports_a_broken_zip(
    monkeypatch, tmp_path: Path
) -> None:
    _ready_upload(monkeypatch, tmp_path)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[("files", ("broken.zip", b"not a zip", "application/zip"))],
            data={"zip_name_encoding": "gbk"},
        )

    assert response.status_code == 400
    assert "'broken.zip' is not a valid zip archive" in response.json()["detail"]


def test_upload_zip_name_encoding_does_not_suggest_auto_when_the_default_fails(
    monkeypatch, tmp_path: Path
) -> None:
    # A name flagged as UTF-8 whose bytes are not UTF-8 fails every choice.
    data = legacy_zip_bytes([("badé.md", b"x")]).replace("badé.md".encode(), b"bad\xff\xff.md")
    manager = _ready_upload(monkeypatch, tmp_path)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[("files", ("odd.zip", data, "application/zip"))],
            data={"zip_name_encoding": "gbk"},
        )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "can't decode" in detail and "zip_name_encoding" not in detail
    assert list((manager.base_dir / "kb" / "raw").iterdir()) == []


def test_upload_zip_name_encoding_checks_only_zip_uploads(monkeypatch, tmp_path: Path) -> None:
    # A .docx is a zip container too, but it is stored as a document, not
    # expanded, so the names inside it are not the caller's concern.
    docx = _cafe_zip_upload()[0][1][1]
    manager = _ready_upload(monkeypatch, tmp_path)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=[("files", ("notes.docx", docx, "application/octet-stream"))],
            data={"zip_name_encoding": "gbk"},
        )

    assert response.status_code == 200
    assert (manager.base_dir / "kb" / "raw" / "notes.docx").read_bytes() == docx


def test_upload_rejects_an_unknown_zip_name_encoding(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files=_gbk_zip_upload(),
            data={"zip_name_encoding": "big5"},
        )

    assert response.status_code == 422
    assert not (manager.base_dir / "kb" / "raw" / "讲义.md").exists()


@pytest.mark.parametrize("filename", ["cafe.zip", "CAFE.ZIP"])
@pytest.mark.parametrize("encoding", ["gbk", "utf-8"])
def test_create_rejects_zip_names_invalid_in_the_chosen_encoding_before_registering_kb(
    monkeypatch, tmp_path: Path, encoding: str, filename: str
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    monkeypatch.setattr(
        knowledge_router_module.FileTypeRouter,
        "accepted_upload_extensions",
        classmethod(lambda cls: {".md", ".zip"}),
    )

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-zip", "rag_provider": "llamaindex", "zip_name_encoding": encoding},
            files=_cafe_zip_upload(filename),
        )

    assert response.status_code == 400
    # The name is the sanitized one, whose extension is lowercase.
    sanitized = f"{Path(filename).stem}.zip"
    assert response.json()["detail"].startswith(f"Some file names in '{sanitized}' are not valid")
    assert "kb-zip" not in manager.config["knowledge_bases"]
    assert not (tmp_path / "knowledge_bases" / "kb-zip").exists()


def test_create_reads_zip_names_in_the_chosen_encoding(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "KnowledgeBaseInitializer", _FakeInitializer)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    monkeypatch.setattr(
        knowledge_router_module.FileTypeRouter,
        "accepted_upload_extensions",
        classmethod(lambda cls: {".md", ".zip"}),
    )

    async def _noop_init_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", _noop_init_task)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-zip", "rag_provider": "llamaindex", "zip_name_encoding": "gbk"},
            files=_gbk_zip_upload(),
        )

    assert response.status_code == 200
    assert response.json()["files"] == ["讲义.md"]
    assert (tmp_path / "knowledge_bases" / "kb-zip" / "raw" / "讲义.md").is_file()


def test_move_file_into_folder(monkeypatch, tmp_path: Path) -> None:
    manager = _ready_kb_manager(tmp_path)
    raw = manager.base_dir / "kb" / "raw"
    (raw / "demo.txt").write_text("hi", encoding="utf-8")
    (raw / "Papers").mkdir()
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/files/move",
            json={"source": "demo.txt", "dest_folder": "Papers"},
        )

    assert response.status_code == 200
    assert (raw / "Papers" / "demo.txt").is_file()
    assert not (raw / "demo.txt").exists()


def test_list_files_preserves_kb_named_default(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["actual-kb"] = {
        "path": "actual-kb",
        "status": "ready",
    }
    manager.config["knowledge_bases"]["default"] = {
        "path": "default",
        "status": "ready",
    }
    actual_raw = manager.base_dir / "actual-kb" / "raw"
    actual_raw.mkdir(parents=True)
    (actual_raw / "actual.txt").write_text("hello", encoding="utf-8")
    default_raw = manager.base_dir / "default" / "raw"
    default_raw.mkdir(parents=True)
    (default_raw / "default.txt").write_text("hello", encoding="utf-8")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/default/files")

    assert response.status_code == 200
    assert response.json()["files"][0]["name"] == "default.txt"


def test_file_preview_text_accepts_default_alias(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["actual-kb"] = {
        "path": "actual-kb",
        "status": "ready",
    }
    raw_dir = manager.base_dir / "actual-kb" / "raw"
    raw_dir.mkdir(parents=True)
    target = raw_dir / "slides.pptx"
    target.write_bytes(b"PK\x03\x04")
    calls: dict[str, object] = {}

    def _fake_extract(path: Path, **kwargs) -> str:
        calls["path"] = path
        calls["kwargs"] = kwargs
        return "--- Slide 1 ---\nTitle"

    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "extract_text_from_path", _fake_extract)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/default/file-preview-text/slides.pptx")

    assert response.status_code == 200
    assert response.text == "--- Slide 1 ---\nTitle"
    assert calls["path"] == target
    assert calls["kwargs"]["max_chars"] == 200_000


def test_file_preview_text_returns_422_for_extraction_errors(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["actual-kb"] = {
        "path": "actual-kb",
        "status": "ready",
    }
    raw_dir = manager.base_dir / "actual-kb" / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "slides.pptx").write_bytes(b"PK\x03\x04")
    extraction_error = knowledge_router_module.DocumentExtractionError

    def _fake_extract(*_args, **_kwargs) -> str:
        raise extraction_error("slides.pptx: no extractable text")

    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "extract_text_from_path", _fake_extract)

    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/actual-kb/file-preview-text/slides.pptx")

    assert response.status_code == 422
    assert "no extractable text" in response.json()["detail"]


def test_reindex_accepts_default_alias(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["actual-kb"] = {
        "path": "actual-kb",
        "status": "ready",
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)

    class _Signature:
        def hash(self) -> str:
            return "sig"

    embedding_signature = importlib.import_module("deeptutor.services.rag.embedding_signature")
    index_versioning = importlib.import_module("deeptutor.services.rag.index_versioning")
    monkeypatch.setattr(
        embedding_signature, "signature_from_embedding_config", lambda: _Signature()
    )
    monkeypatch.setattr(index_versioning, "find_matching_version", lambda *_args, **_kwargs: None)

    async def _noop_reindex_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_reindex_task", _noop_reindex_task)

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/default/reindex")

    assert response.status_code == 200
    body = response.json()
    assert body["noop"] is False
    assert isinstance(body.get("task_id"), str) and body["task_id"]
    assert manager.config["knowledge_bases"]["actual-kb"]["status"] == "initializing"


def test_reindex_error_status_bypasses_existing_match_noop(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["failed-kb"] = {
        "path": "failed-kb",
        "status": "error",
        "progress": {"stage": "error", "message": "previous indexing failed"},
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)

    class _Signature:
        def hash(self) -> str:
            return "sig"

    embedding_signature = importlib.import_module("deeptutor.services.rag.embedding_signature")
    index_versioning = importlib.import_module("deeptutor.services.rag.index_versioning")
    monkeypatch.setattr(
        embedding_signature, "signature_from_embedding_config", lambda: _Signature()
    )
    monkeypatch.setattr(
        index_versioning,
        "find_matching_version",
        lambda *_args, **_kwargs: {"layout": "flat", "ready": True},
    )

    async def _noop_reindex_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_reindex_task", _noop_reindex_task)

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/failed-kb/reindex")

    assert response.status_code == 200
    body = response.json()
    assert body["noop"] is False
    assert isinstance(body.get("task_id"), str) and body["task_id"]
    assert manager.config["knowledge_bases"]["failed-kb"]["status"] == "initializing"


@pytest.mark.parametrize("embedding_changed", [False, True])
def test_reindex_task_persists_completed_progress(
    monkeypatch, tmp_path: Path, embedding_changed: bool
) -> None:
    from deeptutor.services.embedding.config import EmbeddingConfig
    from deeptutor.services.rag.pipelines.lightrag import storage

    embedding = EmbeddingConfig(model="original", dim=3, api_key="test-key")
    monkeypatch.setattr("deeptutor.services.embedding.get_embedding_config", lambda: embedding)
    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.lightrag.engine.installed_version", lambda: "1.5.7rc2"
    )
    base_dir = tmp_path / "knowledge_bases"
    raw_dir = base_dir / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "fixture.txt").write_text("synthetic fixture", encoding="utf-8")
    (base_dir / "kb_config.json").write_text(
        json.dumps(
            {
                "knowledge_bases": {
                    "kb": {
                        "path": "kb",
                        "rag_provider": "lightrag",
                        "status": "processing",
                        "needs_reindex": True,
                        "embedding_mismatch": {"reason": "test"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    class _SuccessfulRagService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def initialize(self, *_args, **kwargs) -> bool:
            kwargs["progress_callback"](1, 1)
            version = base_dir / "kb" / "version-1"
            version.mkdir()
            (version / "kv_store_doc_status.json").write_text(
                json.dumps({"fixture": {"status": "processed"}}), encoding="utf-8"
            )
            storage.write_meta(version)
            kwargs["indexed_file_callback"]([str(raw_dir / "fixture.txt")])
            if embedding_changed:
                embedding.model = "later-default"
            return True

    rag_service_module = importlib.import_module("deeptutor.services.rag.service")
    manager_module = importlib.import_module("deeptutor.knowledge.manager")
    manager = manager_module.KnowledgeBaseManager(base_dir=str(base_dir))
    monkeypatch.setattr(rag_service_module, "RAGService", _SuccessfulRagService)
    monkeypatch.setattr(
        knowledge_router_module,
        "get_kb_manager",
        lambda: manager,
    )

    asyncio.run(
        knowledge_router_module.run_reindex_task(
            kb_name="kb",
            base_dir=str(base_dir),
            task_id="reindex-success-test",
            signature_hash="lightrag",
        )
    )

    progress = json.loads((base_dir / "kb" / ".progress.json").read_text(encoding="utf-8"))
    assert progress == {
        "kb_name": "kb",
        "task_id": "reindex-success-test",
        "stage": "completed",
        "message": "Re-index complete",
        "current": 1,
        "total": 1,
        "file_name": "",
        "progress_percent": 100,
        "timestamp": progress["timestamp"],
        "indexed_count": 1,
        "index_changed": True,
        "index_action": "reindex",
    }
    monkeypatch.setattr(
        knowledge_router_module,
        "resolve_kb",
        lambda _name: SimpleNamespace(name="kb", base_dir=base_dir),
    )
    with TestClient(_build_app()) as client:
        response = client.get("/api/knowledge-bases/kb/progress")
    assert response.status_code == 200
    assert response.json() == progress

    persisted = json.loads((base_dir / "kb_config.json").read_text(encoding="utf-8"))
    entry = persisted["knowledge_bases"]["kb"]
    assert entry["status"] == "ready"
    assert "progress" not in entry
    assert entry["last_indexed_count"] == 1
    assert entry["last_indexed_action"] == "reindex"
    assert bool(entry.get("needs_reindex")) is embedding_changed
    assert bool(entry.get("embedding_mismatch")) is embedding_changed
    metadata = json.loads((base_dir / "kb" / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["file_hashes"] == {
        "fixture.txt": hashlib.sha256(b"synthetic fixture").hexdigest()
    }


def test_reindex_records_only_files_confirmed_in_llamaindex(monkeypatch, tmp_path: Path) -> None:
    """A reindexed file is a duplicate; one skipped by parsing remains retryable (#1481)."""
    from deeptutor.knowledge.add_documents import DocumentAdder

    base_dir = tmp_path / "knowledge_bases"
    kb_dir = base_dir / "kb"
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True)
    indexed = raw_dir / "indexed.txt"
    skipped = raw_dir / "skipped.txt"
    indexed.write_text("indexed content", encoding="utf-8")
    skipped.write_text("parse failed", encoding="utf-8")
    (kb_dir / "metadata.json").write_text(
        json.dumps({"file_hashes": {"removed.txt": "stale"}}), encoding="utf-8"
    )
    (base_dir / "kb_config.json").write_text(
        json.dumps(
            {
                "knowledge_bases": {
                    "kb": {"path": "kb", "rag_provider": "llamaindex", "status": "processing"}
                }
            }
        ),
        encoding="utf-8",
    )

    class _SuccessfulRagService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def initialize(self, *_args, **kwargs) -> bool:
            kwargs["indexed_file_callback"]([str(indexed)])
            _write_ready_llamaindex_version(kb_dir)
            return True

    rag_service_module = importlib.import_module("deeptutor.services.rag.service")
    monkeypatch.setattr(rag_service_module, "RAGService", _SuccessfulRagService)

    asyncio.run(
        knowledge_router_module.run_reindex_task(
            kb_name="kb",
            base_dir=str(base_dir),
            task_id="reindex-hashes-test",
            signature_hash="sig",
        )
    )

    metadata = json.loads((kb_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["file_hashes"] == {
        "indexed.txt": hashlib.sha256(b"indexed content").hexdigest()
    }
    assert metadata["last_indexed_count"] == 1
    progress = json.loads((kb_dir / ".progress.json").read_text(encoding="utf-8"))
    assert progress["indexed_count"] == 1
    adder = DocumentAdder("kb", base_dir=str(base_dir), rag_provider="llamaindex")
    duplicate = tmp_path / "indexed.txt"
    duplicate.write_text("indexed content", encoding="utf-8")
    retry = tmp_path / "skipped.txt"
    retry.write_text("parse failed", encoding="utf-8")
    assert adder.add_documents([str(duplicate)]) == []
    assert adder.add_documents([str(retry)]) == [skipped]


def test_reindex_task_preserves_prepublication_failure(monkeypatch, tmp_path: Path) -> None:
    base_dir = tmp_path / "knowledge_bases"
    raw_dir = base_dir / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "fixture.txt").write_text("fixture", encoding="utf-8")
    (base_dir / "kb_config.json").write_text(
        json.dumps(
            {
                "knowledge_bases": {
                    "kb": {
                        "path": "kb",
                        "rag_provider": "lightrag",
                        "status": "processing",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    class _FailingRagService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def initialize(self, *_args, **_kwargs) -> bool:
            raise RuntimeError("original indexing failure")

    rag_service_module = importlib.import_module("deeptutor.services.rag.service")
    monkeypatch.setattr(rag_service_module, "RAGService", _FailingRagService)
    task_id = knowledge_router_module._build_unique_task_id("kb_reindex", "prepublish-fail")

    asyncio.run(
        knowledge_router_module.run_reindex_task(
            kb_name="kb",
            base_dir=str(base_dir),
            task_id=task_id,
            signature_hash="lightrag",
        )
    )

    task = knowledge_router_module.TaskIDManager.get_instance().get_task_metadata(task_id)
    assert task is not None
    assert task["status"] == "error"
    assert task["error"] == "original indexing failure"


def test_reindex_task_surfaces_failed_error_progress_write(
    monkeypatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A failing error-progress write must not vanish silently.

    The rebuild's task-level failure stays authoritative; the router logs the
    degraded progress write instead of swallowing it with ``except: pass``.
    """
    base_dir = tmp_path / "knowledge_bases"
    raw_dir = base_dir / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "fixture.txt").write_text("fixture", encoding="utf-8")
    (base_dir / "kb_config.json").write_text(
        json.dumps(
            {
                "knowledge_bases": {
                    "kb": {
                        "path": "kb",
                        "rag_provider": "lightrag",
                        "status": "processing",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    class _FailingRagService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def initialize(self, *_args, **_kwargs) -> bool:
            raise RuntimeError("original indexing failure")

    rag_service_module = importlib.import_module("deeptutor.services.rag.service")
    monkeypatch.setattr(rag_service_module, "RAGService", _FailingRagService)

    class _ErrorWriteFailsTracker(knowledge_router_module.ProgressTracker):
        def update(self, stage, *args, **kwargs):
            if stage is knowledge_router_module.ProgressStage.ERROR:
                raise OSError("synthetic error progress write failure")
            return super().update(stage, *args, **kwargs)

    monkeypatch.setattr(knowledge_router_module, "ProgressTracker", _ErrorWriteFailsTracker)

    task_id = knowledge_router_module._build_unique_task_id("kb_reindex", "error-progress")
    with caplog.at_level(logging.WARNING, logger="deeptutor.api.routers.knowledge"):
        asyncio.run(
            knowledge_router_module.run_reindex_task(
                kb_name="kb",
                base_dir=str(base_dir),
                task_id=task_id,
                signature_hash="lightrag",
            )
        )

    task = knowledge_router_module.TaskIDManager.get_instance().get_task_metadata(task_id)
    assert task is not None
    assert task["status"] == "error"
    assert task["error"] == "original indexing failure"
    warnings = [
        record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING
    ]
    assert any("error progress" in message and "kb" in message for message in warnings), warnings


@pytest.mark.parametrize("failed_sink", ["progress_file", "central_config"])
def test_reindex_task_does_not_report_a_published_version_as_failed_when_bookkeeping_fails(
    monkeypatch, tmp_path: Path, failed_sink: str
) -> None:
    base_dir = tmp_path / "knowledge_bases"
    raw_dir = base_dir / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "fixture.txt").write_text("synthetic fixture", encoding="utf-8")
    (base_dir / "kb_config.json").write_text(
        json.dumps(
            {
                "knowledge_bases": {
                    "kb": {
                        "path": "kb",
                        "rag_provider": "lightrag",
                        "status": "processing",
                        "needs_reindex": True,
                        "embedding_mismatch": {"reason": "test"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    class _SuccessfulRagService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def initialize(self, *_args, **kwargs) -> bool:
            kwargs["progress_callback"](1, 1)
            return True

    rag_service_module = importlib.import_module("deeptutor.services.rag.service")
    manager_module = importlib.import_module("deeptutor.knowledge.manager")
    progress_module = importlib.import_module("deeptutor.knowledge.progress_tracker")
    task_manager = knowledge_router_module.TaskIDManager.get_instance()
    task_id = knowledge_router_module._build_unique_task_id(
        "kb_reindex", f"terminal-persistence-{failed_sink}"
    )
    manager = manager_module.KnowledgeBaseManager(base_dir=str(base_dir))
    monkeypatch.setattr(rag_service_module, "RAGService", _SuccessfulRagService)
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)

    if failed_sink == "progress_file":
        original_atomic_write_json = progress_module.atomic_write_json

        def _fail_completed_progress_file(path: Path, payload: dict) -> None:
            if path.name == ".progress.json" and payload.get("stage") == "completed":
                raise OSError("synthetic completed progress failure")
            original_atomic_write_json(path, payload)

        monkeypatch.setattr(progress_module, "atomic_write_json", _fail_completed_progress_file)
    else:
        original_update_kb_status = manager_module.KnowledgeBaseManager.update_kb_status

        def _fail_ready_status(self, name: str, status: str, progress=None) -> None:
            if name == "kb" and status == "ready":
                raise OSError("synthetic ready status failure")
            original_update_kb_status(self, name=name, status=status, progress=progress)

        monkeypatch.setattr(
            manager_module.KnowledgeBaseManager,
            "update_kb_status",
            _fail_ready_status,
        )

    asyncio.run(
        knowledge_router_module.run_reindex_task(
            kb_name="kb",
            base_dir=str(base_dir),
            task_id=task_id,
            signature_hash="lightrag",
        )
    )

    task = task_manager.get_task_metadata(task_id)
    assert task is not None
    assert task["status"] == "completed"
    progress = json.loads((base_dir / "kb" / ".progress.json").read_text(encoding="utf-8"))
    persisted = json.loads((base_dir / "kb_config.json").read_text(encoding="utf-8"))
    entry = persisted["knowledge_bases"]["kb"]
    if failed_sink == "progress_file":
        assert progress["stage"] != "error"
        assert entry["status"] == "ready"
    else:
        assert progress["stage"] == "completed"
        assert entry["status"] == "processing"
    assert entry["needs_reindex"] is True
    assert entry["embedding_mismatch"] == {"reason": "test"}


def test_retry_error_status_queues_reindex(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["failed-kb"] = {
        "path": "failed-kb",
        "status": "error",
        "progress": {"stage": "error", "message": "previous indexing failed"},
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)

    class _Signature:
        def hash(self) -> str:
            return "sig"

    embedding_signature = importlib.import_module("deeptutor.services.rag.embedding_signature")
    index_versioning = importlib.import_module("deeptutor.services.rag.index_versioning")
    monkeypatch.setattr(
        embedding_signature, "signature_from_embedding_config", lambda: _Signature()
    )
    monkeypatch.setattr(
        index_versioning,
        "find_matching_version",
        lambda *_args, **_kwargs: {"layout": "flat", "ready": True},
    )

    async def _noop_reindex_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_reindex_task", _noop_reindex_task)

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/failed-kb/retry")

    assert response.status_code == 200
    body = response.json()
    assert body["noop"] is False
    assert isinstance(body.get("task_id"), str) and body["task_id"]
    assert manager.config["knowledge_bases"]["failed-kb"]["status"] == "initializing"


def test_retry_rejects_non_error_kb(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["ready-kb"] = {
        "path": "ready-kb",
        "status": "ready",
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/ready-kb/retry")

    assert response.status_code == 409
    assert "not in an error state" in response.json()["detail"]


def test_reindex_bypasses_existing_match_when_vectors_are_invalid(
    monkeypatch, tmp_path: Path
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["bad-index-kb"] = {
        "path": "bad-index-kb",
        "status": "ready",
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)

    class _Signature:
        def hash(self) -> str:
            return "sig"

    kb_dir = manager.base_dir / "bad-index-kb"
    version_dir = kb_dir / "version-1"
    version_dir.mkdir(parents=True)
    (version_dir / "docstore.json").write_text("{}", encoding="utf-8")
    (version_dir / "index_store.json").write_text("{}", encoding="utf-8")
    (version_dir / "meta.json").write_text(
        json.dumps({"signature": "sig", "version": "version-1"}),
        encoding="utf-8",
    )
    (version_dir / "default__vector_store.json").write_text(
        json.dumps({"embedding_dict": {"bad-node": [0.1, None, 0.3]}}),
        encoding="utf-8",
    )

    embedding_signature = importlib.import_module("deeptutor.services.rag.embedding_signature")
    monkeypatch.setattr(
        embedding_signature, "signature_from_embedding_config", lambda: _Signature()
    )

    async def _noop_reindex_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_reindex_task", _noop_reindex_task)

    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/bad-index-kb/reindex")

    assert response.status_code == 200
    body = response.json()
    assert body["noop"] is False
    assert isinstance(body.get("task_id"), str) and body["task_id"]
    assert manager.config["knowledge_bases"]["bad-index-kb"]["status"] == "initializing"


@pytest.fixture
def config_manager(monkeypatch, tmp_path):
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    manager = KnowledgeBaseManager(tmp_path)
    (tmp_path / "demo").mkdir()
    manager.config_service.set_rag_provider("demo", "llamaindex")
    monkeypatch.setattr(knowledge_router_module, "kb_manager", manager)
    return manager


@pytest.mark.parametrize(
    "provider, expected", [("raganything", "llamaindex"), ("pageindex", "pageindex")]
)
def test_update_config_normalizes_provider(config_manager, provider, expected):
    with TestClient(_build_app()) as client:
        response = client.put("/api/knowledge-bases/demo/config", json={"rag_provider": provider})
    assert response.status_code == 200
    entry = config_manager.config_service.get_kb_config("demo")
    assert entry["rag_provider"] == expected
    if provider == "pageindex":
        assert entry["needs_reindex"] and entry["status"] == "needs_reindex"


def test_update_config_rejects_provider_change_for_ready_index(config_manager):
    _write_ready_llamaindex_version(config_manager.base_dir / "demo")
    with TestClient(_build_app()) as client:
        response = client.put(
            "/api/knowledge-bases/demo/config", json={"rag_provider": "pageindex"}
        )
    assert response.status_code == 409
    assert "ready llamaindex index" in response.json()["detail"]
    from deeptutor.services.config.knowledge_base_config import BindingConflict

    with pytest.raises(BindingConflict):
        config_manager.config_service.set_rag_provider("demo", "pageindex")
    assert config_manager.get_kb_entry("demo")["rag_provider"] == "llamaindex"


def test_private_config_fields_are_neither_returned_nor_writable(config_manager, monkeypatch):
    resource = SimpleNamespace(name="demo", base_dir=config_manager.base_dir, assigned=False)
    monkeypatch.setattr(knowledge_router_module, "resolve_kb", lambda ref: resource)
    monkeypatch.setattr(knowledge_router_module, "manager_for_resource", lambda ref: config_manager)
    config_manager.config_service.set_kb_config("demo", {"api_key": "private-key"})
    with TestClient(_build_app()) as client:
        url = "/api/knowledge-bases/demo/config"
        for endpoint in (url, "/api/knowledge-bases/configs"):
            response = client.get(endpoint)
            assert response.status_code == 200
            assert "private-key" not in response.text
        saved = client.put(url, json={"search_mode": "local"})
        assert saved.status_code == 200
        assert "private-key" not in saved.text
        for key in ("api_key", "path", "type", "status", "default_kb", "provider_modes"):
            assert client.put(url, json={key: "replacement"}).status_code == 422
        assert client.put(url, json={"description": []}).status_code == 422
    assert config_manager.get_kb_entry("demo")["api_key"] == "private-key"


@pytest.mark.asyncio
async def test_config_update_checks_resource_write_access(monkeypatch):
    from deeptutor.core.errors import AccessError

    def deny(ref):
        assert ref == "admin:kb:demo"
        raise AccessError(status_code=403, detail="Read-only")

    monkeypatch.setattr(knowledge_router_module, "assert_writable", deny)
    with pytest.raises(AccessError) as exc:
        await knowledge_router_module.update_kb_config("admin:kb:demo", {"search_mode": "local"})
    assert exc.value.status_code == 403


def test_rag_providers_marks_linkable() -> None:
    with TestClient(_build_app()) as client:
        providers = client.get("/api/knowledge-bases/rag-providers").json()["providers"]
    by_id = {p["id"]: p for p in providers}
    # Self-contained local indexes can be linked in place; PageIndex (cloud) and
    # LightRAG Server (remote, no local folder) can't.
    assert by_id["llamaindex"]["linkable"] is True
    assert by_id["graphrag"]["linkable"] is True
    assert by_id["lightrag"]["linkable"] is True
    assert by_id["pageindex"]["linkable"] is False
    assert by_id["lightrag-server"]["linkable"] is False


def test_probe_folder_endpoint_finds_ready_index(tmp_path: Path) -> None:
    version = tmp_path / "version-1"
    version.mkdir()
    (version / "docstore.json").write_text("{}", encoding="utf-8")
    (version / "index_store.json").write_text("{}", encoding="utf-8")
    (version / "meta.json").write_text(
        json.dumps({"version": "version-1", "signature": "x", "layout": "flat"}),
        encoding="utf-8",
    )

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/probe-folder",
            json={"folder_path": str(tmp_path), "rag_provider": "llamaindex"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["version"] == "version-1"


def test_probe_folder_endpoint_rejects_pageindex(tmp_path: Path) -> None:
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/probe-folder",
            json={"folder_path": str(tmp_path), "rag_provider": "pageindex"},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is False
    assert payload["error"]


def _patch_server_probe(monkeypatch, *, ok: bool, error: str | None = None) -> None:
    """Stub the LightRAG server probe so router tests need no live server."""
    from deeptutor.services.rag.pipelines.lightrag_server import probe as probe_module

    async def _fake_probe(server_url: str, api_key: str = "", **_kwargs):
        result = probe_module.ServerProbe(base_url=server_url.rstrip("/"))
        result.ok = ok
        result.reachable = ok
        result.auth_required = bool(api_key)
        result.auth_ok = ok
        result.error = error
        return result

    monkeypatch.setattr(probe_module, "probe_server", _fake_probe)


def test_probe_lightrag_server_endpoint_reports_verdict(monkeypatch) -> None:
    _patch_server_probe(monkeypatch, ok=True)
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/probe-lightrag-server",
            json={"server_url": "http://localhost:9621", "api_key": "k"},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["base_url"] == "http://localhost:9621"


def test_connect_lightrag_server_registers_pointer(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    _patch_server_probe(monkeypatch, ok=True)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/connect-lightrag-server",
            json={
                "name": "remote-kb",
                "server_url": "http://localhost:9621/",
                "api_key": "secret",
                "search_mode": "MIX",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["rag_provider"] == "lightrag-server"
    entry = manager.config["knowledge_bases"]["remote-kb"]
    assert entry["type"] == "lightrag_server"
    assert entry["server_url"] == "http://localhost:9621"
    assert entry["search_mode"] == "mix"  # normalized + validated


def test_connect_lightrag_server_rejects_unreachable(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    _patch_server_probe(monkeypatch, ok=False, error="Could not reach a LightRAG server")

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/connect-lightrag-server",
            json={"name": "bad", "server_url": "http://nope:9621"},
        )

    assert response.status_code == 400
    assert "LightRAG" in response.json()["detail"]
    assert "bad" not in manager.config["knowledge_bases"]


def _patch_weknora_probe(monkeypatch, *, ok: bool, error: str | None = None) -> None:
    from deeptutor.services.rag.pipelines.weknora import probe as probe_module

    async def _fake_probe(server_url: str, api_key: str, knowledge_base_id: str, **_kwargs):
        result = probe_module.WeKnoraProbe(
            base_url=server_url.rstrip("/"),
            knowledge_base_id=knowledge_base_id,
        )
        result.ok = ok
        result.reachable = ok
        result.credentials_ok = ok
        result.knowledge_base_found = ok
        result.knowledge_base_name = "Research" if ok else None
        result.error = error
        return result

    monkeypatch.setattr(probe_module, "probe_weknora", _fake_probe)


def test_weknora_probe_and_connect_endpoints(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    _patch_weknora_probe(monkeypatch, ok=True)

    with TestClient(_build_app()) as client:
        probe = client.post(
            "/api/knowledge-bases/probe-weknora",
            json={
                "server_url": "http://localhost:8080/",
                "api_key": "secret",
                "knowledge_base_id": "kb-1",
            },
        )
        connected = client.post(
            "/api/knowledge-bases/connect-weknora",
            json={
                "name": "weknora-kb",
                "server_url": "http://localhost:8080/",
                "api_key": "secret",
                "knowledge_base_id": "kb-1",
            },
        )

    assert probe.status_code == 200
    assert probe.json()["ok"] is True
    assert probe.json()["knowledge_base_name"] == "Research"
    assert connected.status_code == 200
    body = connected.json()
    assert body["rag_provider"] == "weknora"
    entry = manager.config["knowledge_bases"]["weknora-kb"]
    assert entry["server_url"] == "http://localhost:8080"
    assert entry["knowledge_base_id"] == "kb-1"


def test_weknora_connection_routes_are_admin_gated() -> None:
    from deeptutor.api.routers.auth import require_admin

    routes = {
        route.path: route
        for route in knowledge_router_module.router.routes
        if route.path in {"/knowledge-bases/probe-weknora", "/knowledge-bases/connect-weknora"}
    }
    assert set(routes) == {
        "/knowledge-bases/probe-weknora",
        "/knowledge-bases/connect-weknora",
    }
    for route in routes.values():
        assert any(dependency.call is require_admin for dependency in route.dependant.dependencies)


def test_connect_weknora_rejects_failed_probe(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    _patch_weknora_probe(monkeypatch, ok=False, error="Knowledge base missing")

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/connect-weknora",
            json={
                "name": "bad",
                "server_url": "http://localhost:8080",
                "api_key": "secret",
                "knowledge_base_id": "missing",
            },
        )

    assert response.status_code == 400
    assert "WeKnora" in response.json()["detail"] or "Knowledge base" in response.json()["detail"]
    assert "bad" not in manager.config["knowledge_bases"]


def test_assert_not_connected_kb_blocks_connected_writes() -> None:
    from fastapi import HTTPException

    guard = knowledge_router_module._assert_not_connected_kb
    for kind in ("linked", "obsidian", "lightrag_server", "weknora"):
        with pytest.raises(HTTPException) as excinfo:
            guard("kb", {"type": kind})
        assert excinfo.value.status_code == 409
    # An ordinary KB is writable — the guard is a no-op.
    guard("kb", {"path": "kb", "status": "ready"})


def _write_upload_task_kb(tmp_path: Path) -> Path:
    base_dir = tmp_path / "knowledge_bases"
    kb_dir = base_dir / "kb"
    (kb_dir / "raw").mkdir(parents=True)
    _write_ready_llamaindex_version(kb_dir)
    (base_dir / "kb_config.json").write_text(
        json.dumps(
            {
                "knowledge_bases": {
                    "kb": {
                        "path": "kb",
                        "rag_provider": "llamaindex",
                        "status": "ready",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    return base_dir


def test_create_pageindex_oss_persists_optional_mode(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "KnowledgeBaseInitializer", _FakeInitializer)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    preflight = importlib.import_module("deeptutor.services.rag.preflight")
    monkeypatch.setattr(preflight, "engine_preflight", lambda _provider: {"ok": True, "checks": []})

    async def _noop_init_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", _noop_init_task)
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={
                "name": "kb-oss",
                "rag_provider": "pageindex-oss",
                "pageindex_mode": "standard",
            },
            files=[("files", ("demo.pdf", b"%PDF-1.4\n", "application/pdf"))],
        )

    assert response.status_code == 200
    entry = manager.config["knowledge_bases"]["kb-oss"]
    assert entry["rag_provider"] == "pageindex-oss"
    assert entry["pageindex_mode"] == "standard"


def test_create_mode_aware_kb_persists_per_kb_search_mode(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.lightrag.indexing_policy.bind_target",
        lambda snapshot, _kb_dir, **_kwargs: snapshot,
    )
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    snapshot = SimpleNamespace(
        persisted_policy=lambda: {
            "policy": "pinned",
            "selection": {"profile_id": "profile-1", "model_id": "model-1"},
            "descriptor": {"model": "safe-model"},
            "fingerprint": "a" * 64,
            "vision_available": True,
        }
    )
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "KnowledgeBaseInitializer", _FakeInitializer)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    preflight = importlib.import_module("deeptutor.services.rag.preflight")
    monkeypatch.setattr(preflight, "engine_preflight", lambda _provider: {"ok": True, "checks": []})
    lightrag_config = importlib.import_module("deeptutor.services.rag.pipelines.lightrag.config")
    monkeypatch.setattr(lightrag_config, "is_lightrag_available", lambda: True)
    monkeypatch.setattr(
        knowledge_router_module,
        "_freeze_default_indexing_llm",
        lambda: snapshot,
    )

    async def _noop_init_task(*_args, **_kwargs):
        return None

    monkeypatch.setattr(knowledge_router_module, "run_initialization_task", _noop_init_task)
    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={
                "name": "kb-light",
                "rag_provider": "lightrag",
                "search_mode": "hybrid",
            },
            files=_upload_payload(),
        )

    assert response.status_code == 200
    assert manager.config["knowledge_bases"]["kb-light"]["search_mode"] == "hybrid"


def test_create_empty_lightrag_kb_does_not_persist_creation_time_policy(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.lightrag.indexing_policy.bind_target",
        lambda snapshot, _kb_dir, **_kwargs: snapshot,
    )
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    snapshot = SimpleNamespace(
        persisted_policy=lambda: {
            "policy": "pinned",
            "selection": {"profile_id": "profile-1", "model_id": "model-1"},
            "descriptor": {"model": "safe-model"},
            "fingerprint": "a" * 64,
            "vision_available": True,
        }
    )
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "KnowledgeBaseInitializer", _FakeInitializer)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)
    monkeypatch.setattr(knowledge_router_module, "_assert_provider_ready", lambda _provider: None)
    monkeypatch.setattr(knowledge_router_module, "_freeze_default_indexing_llm", lambda: snapshot)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={
                "name": "kb-pending",
                "rag_provider": "lightrag",
            },
        )

    assert response.status_code == 200
    assert response.json()["task_id"] is None
    assert "pending_indexing_policy" not in manager.config["knowledge_bases"]["kb-pending"]
    assert not list((manager.base_dir / "kb-pending").glob("version-*"))


def test_create_rejects_indexing_selection_for_other_provider_before_registration(
    monkeypatch, tmp_path: Path
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={
                "name": "wrong-provider",
                "rag_provider": "llamaindex",
                "indexing_llm": json.dumps({"profile_id": "profile-1", "model_id": "model-1"}),
            },
        )

    assert response.status_code == 400
    assert manager.config["knowledge_bases"] == {}


def test_empty_lightrag_kb_rejects_obsolete_pending_model_edits(
    monkeypatch, tmp_path: Path
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["empty"] = {
        "rag_provider": "lightrag",
        "status": "ready",
        "progress": {"stage": "completed"},
    }
    (manager.base_dir / "empty" / "raw").mkdir(parents=True)
    policy = {
        "policy": "pending_pinned",
        "selection": {
            "profile_id": "profile-1",
            "model_id": "model-1",
            "reasoning_effort": "none",
        },
        "descriptor": {"model": "safe-model", "reasoning_effort": "none"},
        "fingerprint": "b" * 64,
        "vision_available": False,
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.lightrag.storage.latest_published_root",
        lambda _kb_dir: None,
    )
    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.lightrag.indexing_policy.pending_policy_for_selection",
        lambda selection: policy if selection["reasoning_effort"] == "none" else None,
    )

    with TestClient(_build_app()) as client:
        response = client.put(
            "/api/knowledge-bases/empty/indexing-policy",
            json={
                "profile_id": "profile-1",
                "model_id": "model-1",
                "reasoning_effort": "none",
            },
        )

    assert response.status_code == 409
    assert "Settings" in response.json()["detail"]
    assert "pending_indexing_policy" not in manager.config["knowledge_bases"]["empty"]


@pytest.mark.parametrize("reason", ["published", "documents", "active"])
def test_pending_indexing_policy_update_rejects_ineligible_kb(
    monkeypatch, tmp_path: Path, reason: str
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    entry = {"rag_provider": "lightrag", "status": "ready"}
    manager.config["knowledge_bases"]["kb"] = entry
    raw_dir = manager.base_dir / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    if reason == "documents":
        (raw_dir / "doc.txt").write_text("content", encoding="utf-8")
    if reason == "active":
        entry.update({"status": "processing", "progress": {"stage": "processing_file"}})
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.lightrag.storage.latest_published_root",
        lambda _kb_dir: object() if reason == "published" else None,
    )

    with TestClient(_build_app()) as client:
        response = client.put(
            "/api/knowledge-bases/kb/indexing-policy",
            json={"profile_id": "profile-1", "model_id": "model-1"},
        )

    assert response.status_code == 409
    assert "pending_indexing_policy" not in entry


def test_reindex_passes_frozen_lightrag_snapshot_to_background_task(
    monkeypatch, tmp_path: Path
) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["kb"] = {
        "path": "kb",
        "rag_provider": "lightrag",
        "status": "ready",
    }
    (manager.base_dir / "kb" / "raw").mkdir(parents=True)
    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.lightrag.indexing_policy.bind_target",
        lambda snapshot, _kb_dir, **_kwargs: snapshot,
    )
    snapshot = object()
    captured: dict[str, object] = {}

    async def capture_task(*_args, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", manager.base_dir)
    monkeypatch.setattr(knowledge_router_module, "_assert_provider_ready", lambda _provider: None)
    monkeypatch.setattr(
        knowledge_router_module,
        "_freeze_default_indexing_llm",
        lambda: snapshot,
    )
    monkeypatch.setattr(knowledge_router_module, "run_reindex_task", capture_task)
    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.lightrag.indexing_policy.public_rebuild_config",
        lambda accepted, selection=None: (
            {"fingerprint": "confirmed"} if accepted is snapshot else {}
        ),
    )

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases/kb/reindex",
            data={"config_fingerprint": "confirmed"},
        )

    assert response.status_code == 200
    assert captured["indexing_snapshot"] is snapshot


def test_create_pageindex_oss_rejects_non_pdf(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", tmp_path / "knowledge_bases")
    preflight = importlib.import_module("deeptutor.services.rag.preflight")
    monkeypatch.setattr(preflight, "engine_preflight", lambda _provider: {"ok": True, "checks": []})

    with TestClient(_build_app()) as client:
        response = client.post(
            "/api/knowledge-bases",
            data={"name": "kb-oss-docx", "rag_provider": "pageindex-oss"},
            files=[
                (
                    "files",
                    (
                        "demo.docx",
                        b"placeholder",
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ),
                )
            ],
        )

    assert response.status_code == 400
    assert "accept: .pdf" in response.json()["detail"]
    assert "kb-oss-docx" not in manager.config["knowledge_bases"]


def test_upload_progress_counts_completed_files_and_reports_reliable_stages(
    monkeypatch, tmp_path: Path
) -> None:
    base_dir = _write_upload_task_kb(tmp_path)
    source = tmp_path / "ok.txt"
    source.write_text("ok", encoding="utf-8")

    class _SuccessfulRagService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def add_documents(self, *_args, **_kwargs) -> bool:
            return True

    monkeypatch.setattr(
        "deeptutor.knowledge.add_documents.RAGService",
        _SuccessfulRagService,
    )
    updates: list[tuple[str, int, int]] = []
    original_update = knowledge_router_module.ProgressTracker.update

    def _record_update(self, stage, message="", current=0, total=0, **kwargs):
        # Producers name a template plus its values so the web log box can
        # translate; record the line a consumer actually sees, which is what
        # this test is about.
        from deeptutor.knowledge.progress_tracker import render_message_template

        key = kwargs.get("message_key")
        rendered = message or (
            render_message_template(key, kwargs.get("message_params") or {}) if key else ""
        )
        updates.append((rendered, current, total))
        return original_update(
            self,
            stage,
            message,
            current=current,
            total=total,
            **kwargs,
        )

    monkeypatch.setattr(knowledge_router_module.ProgressTracker, "update", _record_update)

    asyncio.run(
        knowledge_router_module.run_upload_processing_task(
            kb_name="kb",
            base_dir=str(base_dir),
            uploaded_file_paths=[str(source)],
            task_id="upload-progress-test",
            rag_provider="llamaindex",
        )
    )

    assert updates == [
        ("Validating 1 file(s)...", 0, 1),
        ("Staged 1 new file(s)", 0, 1),
        ("Indexing ok.txt", 0, 1),
        ("Indexed ok.txt", 1, 1),
        ("Saving metadata...", 1, 1),
        ("Successfully processed 1 files!", 1, 1),
    ]


def test_lightrag_config_endpoint_round_trips_the_indexing_knobs(
    monkeypatch, tmp_path: Path
) -> None:
    """The contract the settings UI edits: GET exposes the knobs, PUT keeps them.

    EngineDetail's LightRAG form reads every field off this payload and sends
    all five back on save, so a field the router drops is a field the UI
    silently cannot change.
    """
    from deeptutor.services.config.runtime_settings import RuntimeSettingsService

    service = RuntimeSettingsService(tmp_path, process_env={})
    monkeypatch.setattr(
        "deeptutor.services.config.get_runtime_settings_service",
        lambda: service,
    )

    client = TestClient(_build_app())

    initial = client.get("/api/knowledge-bases/rag-pipelines/lightrag/config")
    assert initial.status_code == 200
    assert initial.json()["reranker_model"] == ""
    for key in ("top_k", "response_type", "max_concurrent_files", "llm_model_max_async"):
        assert key in initial.json(), f"{key} missing from the payload the UI reads"

    saved = client.put(
        "/api/knowledge-bases/rag-pipelines/lightrag/config",
        json={
            "top_k": 42,
            "response_type": "Single Paragraph",
            "reranker_model": " BAAI/bge-reranker-base ",
            "max_concurrent_files": 4,
            "llm_model_max_async": 8,
            "entity_extract_max_gleaning": 2,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["max_concurrent_files"] == 4
    assert saved.json()["llm_model_max_async"] == 8
    assert saved.json()["entity_extract_max_gleaning"] == 2

    # And they survive a reload rather than living only in the response.
    again = client.get("/api/knowledge-bases/rag-pipelines/lightrag/config").json()
    assert again["max_concurrent_files"] == 4
    assert again["entity_extract_max_gleaning"] == 2
    assert again["top_k"] == 42
    assert again["reranker_model"] == "BAAI/bge-reranker-base"

    cleared = client.put(
        "/api/knowledge-bases/rag-pipelines/lightrag/config", json={"reranker_model": ""}
    )
    assert cleared.status_code == 200
    assert cleared.json()["reranker_model"] == ""
    assert cleared.json()["top_k"] == 42


def test_lightrag_server_defaults_are_redacted_and_reused_for_probe(
    monkeypatch, tmp_path: Path
) -> None:
    service = RuntimeSettingsService(tmp_path, process_env={})
    monkeypatch.setattr(config_module, "get_runtime_settings_service", lambda: service)
    monkeypatch.setattr(
        config_module, "load_lightrag_server_settings", service.load_lightrag_server
    )

    calls: list[tuple[str, str]] = []

    class Result:
        ok = True

        def to_dict(self) -> dict:
            return {
                "ok": True,
                "base_url": "http://localhost:9621",
                "reachable": True,
                "auth_required": True,
                "auth_ok": True,
                "core_version": "1.0",
                "api_version": "1",
                "error": None,
            }

    async def fake_probe(server_url: str, api_key: str):
        calls.append((server_url, api_key))
        return Result()

    probe_module = importlib.import_module("deeptutor.services.rag.pipelines.lightrag_server.probe")
    monkeypatch.setattr(probe_module, "probe_server", fake_probe)

    with TestClient(_build_app()) as client:
        saved = client.put(
            "/api/knowledge-bases/rag-pipelines/lightrag-server/config",
            json={"server_url": "http://localhost:9621/", "api_key": "private-key"},
        )
        assert saved.status_code == 200
        assert saved.json() == {
            "server_url": "http://localhost:9621",
            "api_key_set": True,
            "configured": True,
        }
        assert "private-key" not in saved.text

        probed = client.post(
            "/api/knowledge-bases/probe-lightrag-server",
            json={
                "server_url": "http://localhost:9621",
                "use_saved_api_key": True,
            },
        )

    assert probed.status_code == 200
    assert calls == [("http://localhost:9621", "private-key")]


@pytest.mark.parametrize(
    ("package_metadata", "effective_profile"),
    [
        pytest.param(b"Version: 0.7.1\n", "hybrid", id="installed"),
        pytest.param(None, "vector", id="not-installed"),
        pytest.param(b"\xff", "vector", id="corrupt-metadata"),
        pytest.param(b"", "vector", id="empty-metadata"),
        pytest.param(b"Version: invalid\n", "vector", id="invalid-version"),
        pytest.param(b"Name: llama-index-retrievers-bm25\n", "vector", id="missing-version"),
        pytest.param(b"Version: \n", "vector", id="empty-version"),
        pytest.param(PermissionError("unreadable metadata"), "vector", id="unreadable-metadata"),
    ],
)
def test_llamaindex_status_uses_metadata_without_importing_retrievers(
    monkeypatch, tmp_path, package_metadata, effective_profile
):
    service = RuntimeSettingsService(tmp_path, process_env={})
    monkeypatch.setattr(config_module, "get_runtime_settings_service", lambda: service)

    dist_info = tmp_path / "llama_index_retrievers_bm25-0.7.1.dist-info"
    dist_info.mkdir()
    if isinstance(package_metadata, bytes):
        (dist_info / "METADATA").write_bytes(package_metadata)

    original_distribution = metadata.distribution

    def distribution(name):
        if name != "llama-index-retrievers-bm25":
            return original_distribution(name)
        if package_metadata is None:
            raise metadata.PackageNotFoundError(name)
        if isinstance(package_metadata, OSError):
            raise package_metadata
        return metadata.PathDistribution(dist_info)

    monkeypatch.setattr(metadata, "distribution", distribution)
    forbidden_modules = (
        "deeptutor.services.rag.pipelines.llamaindex.retrievers",
        "llama_index.core",
        "numpy",
    )
    attempted = []
    original_import = builtins.__import__
    original_import_module = importlib.import_module

    def reject_heavy_import(name):
        if any(name == target or name.startswith(target + ".") for target in forbidden_modules):
            attempted.append(name)
            raise ImportError(f"Status checks must not import {name}")

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        package = (globals or {}).get("__package__")
        qualified = importlib.util.resolve_name("." * level + name, package) if package else name
        reject_heavy_import(qualified)
        for member in fromlist or ():
            reject_heavy_import(f"{qualified}.{member}")
        return original_import(name, globals, locals, fromlist, level)

    def guarded_import_module(name, package=None):
        if name.startswith(".") and package:
            reject_heavy_import(importlib.util.resolve_name(name, package))
        else:
            reject_heavy_import(name)
        return original_import_module(name, package)

    # Cover import attempts even when the modules were cached by earlier tests.
    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(importlib, "import_module", guarded_import_module)
    for name in (
        "deeptutor.services.rag.pipelines.llamaindex.config",
        "deeptutor.services.rag.preflight",
    ):
        if name in sys.modules:
            importlib.reload(sys.modules[name])

    client = TestClient(_build_app())
    config = client.get("/api/knowledge-bases/rag-pipelines/llamaindex/config")
    assert attempted == []
    assert config.status_code == 200
    assert config.json()["effective_retrieval_profile"] == effective_profile

    preflight = client.get("/api/knowledge-bases/rag-pipelines/llamaindex/preflight")
    assert attempted  # Explicit readiness probes the native import.
    assert preflight.status_code == 200
    bm25 = next(check for check in preflight.json()["checks"] if check["key"] == "bm25")
    assert bm25["ok"] is False


def test_llamaindex_config_endpoint_round_trips_vector_index_knobs(
    monkeypatch, tmp_path: Path
) -> None:
    """The vector-index form depends on every field surviving a save/reload."""
    service = RuntimeSettingsService(tmp_path, process_env={})
    monkeypatch.setattr(config_module, "get_runtime_settings_service", lambda: service)

    client = TestClient(_build_app())
    initial = client.get("/api/knowledge-bases/rag-pipelines/llamaindex/config")
    assert initial.status_code == 200
    assert initial.json()["vector_index_type"] == "flat"

    saved = client.put(
        "/api/knowledge-bases/rag-pipelines/llamaindex/config",
        json={
            "vector_index_type": "hnsw",
            "hnsw_m": 24,
            "hnsw_ef_construction": 128,
            "hnsw_ef_search": 48,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["vector_index_type"] == "hnsw"
    assert saved.json()["hnsw_m"] == 24
    assert saved.json()["hnsw_ef_construction"] == 128
    assert saved.json()["hnsw_ef_search"] == 48

    again = client.get("/api/knowledge-bases/rag-pipelines/llamaindex/config").json()
    assert again["vector_index_type"] == "hnsw"
    assert again["hnsw_ef_search"] == 48


def test_llamaindex_config_endpoint_round_trips_reranker_knobs(monkeypatch, tmp_path: Path) -> None:
    """The reranker form depends on both fields surviving save/reload."""
    service = RuntimeSettingsService(tmp_path, process_env={})
    monkeypatch.setattr(config_module, "get_runtime_settings_service", lambda: service)

    client = TestClient(_build_app())
    initial = client.get("/api/knowledge-bases/rag-pipelines/llamaindex/config")
    assert initial.status_code == 200
    assert initial.json()["reranker_model"] == ""
    assert initial.json()["rerank_top_k"] == 50

    saved = client.put(
        "/api/knowledge-bases/rag-pipelines/llamaindex/config",
        json={
            "reranker_model": " BAAI/bge-reranker-base ",
            "rerank_top_k": 25,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["reranker_model"] == "BAAI/bge-reranker-base"
    assert saved.json()["rerank_top_k"] == 25

    again = client.get("/api/knowledge-bases/rag-pipelines/llamaindex/config").json()
    assert again["reranker_model"] == "BAAI/bge-reranker-base"
    assert again["rerank_top_k"] == 25


def test_lightrag_config_validates_dedicated_llm_selection(monkeypatch, tmp_path: Path) -> None:
    from deeptutor.services.config.model_catalog import ModelCatalogService

    settings_service = RuntimeSettingsService(tmp_path, process_env={})
    settings_service.save_lightrag({"version": 1})
    catalog_service = ModelCatalogService(tmp_path / "model_catalog.json")
    catalog_service.save(
        {
            "services": {
                "llm": {
                    "active_profile_id": "profile-1",
                    "active_model_id": "model-1",
                    "profiles": [
                        {
                            "id": "profile-1",
                            "name": "Dedicated",
                            "binding": "openai",
                            "base_url": "https://api.openai.com/v1",
                            "api_key": "secret",
                            "models": [{"id": "model-1", "name": "Model", "model": "gpt-4o"}],
                        }
                    ],
                }
            }
        }
    )
    monkeypatch.setattr(config_module, "get_runtime_settings_service", lambda: settings_service)
    monkeypatch.setattr(config_module, "get_model_catalog_service", lambda: catalog_service)

    client = TestClient(_build_app())
    saved = client.put(
        "/api/knowledge-bases/rag-pipelines/lightrag/config",
        json={"llm_profile_id": "profile-1", "llm_model_id": "model-1"},
    )
    assert saved.status_code == 200

    unknown = client.put(
        "/api/knowledge-bases/rag-pipelines/lightrag/config",
        json={"llm_model_id": "missing"},
    )
    assert unknown.status_code == 422

    cleared = client.put(
        "/api/knowledge-bases/rag-pipelines/lightrag/config",
        json={"llm_profile_id": "", "llm_model_id": ""},
    )
    assert cleared.status_code == 200


@pytest.mark.parametrize("role, expected", [("user", 403), ("admin", 200)])
def test_shared_lightrag_settings_require_admin_over_http(monkeypatch, tmp_path, role, expected):
    auth = importlib.import_module("deeptutor.api.routers.auth")
    service = RuntimeSettingsService(tmp_path, process_env={})
    monkeypatch.setattr(config_module, "get_runtime_settings_service", lambda: service)
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    app = _build_app()

    async def authenticated():
        return SimpleNamespace(role=role)

    app.dependency_overrides[auth.require_auth] = authenticated
    before = service.load_lightrag()
    response = TestClient(app).put(
        "/api/knowledge-bases/rag-pipelines/lightrag/config", json={"top_k": 31}
    )
    assert response.status_code == expected
    assert service.load_lightrag()["top_k"] == (31 if role == "admin" else before["top_k"])


def test_lightrag_role_settings_validate_before_save(monkeypatch, tmp_path):
    from deeptutor.services.rag.pipelines.lightrag import roles

    service = RuntimeSettingsService(tmp_path, process_env={})
    monkeypatch.setattr(config_module, "get_runtime_settings_service", lambda: service)
    observed = []

    def validate(models):
        observed.append(models)
        if models.base.model_id == "deleted":
            raise ValueError("Selected model is unavailable.")

    monkeypatch.setattr(roles, "validate_models", validate)
    client = TestClient(_build_app())
    url = "/api/knowledge-bases/rag-pipelines/lightrag/config"
    fresh = client.get(url).json()
    assert fresh["version"] == 2
    assert (
        client.put(url, json={"llm_profile_id": "public", "llm_model_id": "ok"}).status_code == 422
    )
    assert client.get(url).json() == fresh
    models = {
        "base": {"profile_id": "public", "model_id": "ok"},
        "query": {"mode": "inherit", "reasoning_effort": "adaptive"},
    }
    response = client.put(url, json={"role_models": models})
    assert response.status_code == 200
    before = client.get(url).json()
    assert before["role_models"]["query"]["reasoning_effort"] == "adaptive"
    assert before["role_models"]["vlm"]["mode"] == "disabled"
    assert len(observed) == 1
    for invalid in (
        {"role_models": {**models, "base": {"profile_id": "public", "model_id": "deleted"}}},
        {"role_models": {**models, "vlm": {"mode": "disabled", "selection": models["base"]}}},
        {"role_models": None},
        {"llm_profile_id": "other", "llm_model_id": "other"},
    ):
        assert client.put(url, json=invalid).status_code == 422
        assert client.get(url).json() == before


def test_lightrag_retry_requires_confirmed_rebuild(monkeypatch, tmp_path: Path) -> None:
    manager = _FakeKBManager(tmp_path / "knowledge_bases")
    manager.config["knowledge_bases"]["failed-kb"] = {
        "path": "failed-kb",
        "status": "error",
        "rag_provider": "lightrag",
    }
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    calls = []

    async def reindex(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(knowledge_router_module, "reindex_knowledge_base", reindex)
    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/failed-kb/retry")
    assert response.status_code == 409
    assert "confirm" in response.json()["detail"]
    assert calls == []
    assert manager.config["knowledge_bases"]["failed-kb"]["status"] == "error"


def test_delete_by_body_reaches_a_name_the_path_route_cannot(monkeypatch, tmp_path: Path) -> None:
    """A slash in the name breaks path addressing, not the manager.

    uvicorn percent-decodes the request path before routing, so ``%2F`` is a
    real separator by the time Starlette matches ``{kb_name}`` — compiled to
    ``[^/]+``, which cannot span it. Names like this were registered before
    the ``register_*`` methods validated one, and the only way out was hand
    editing ``kb_config.json``. Deleting by body sidesteps the path entirely.
    """
    manager = _real_manager(monkeypatch, tmp_path)
    # Written straight into the config: registering it through the manager is
    # exactly what is refused now, and the point is to clean up what predates
    # that guard.
    manager.config.setdefault("knowledge_bases", {})["数学/物理"] = {
        "path": "数学/物理",
        "type": "weknora",
        "server_url": "http://localhost:8080",
        "knowledge_base_id": "kb-1",
    }
    manager._save_config()

    with TestClient(_build_app()) as client:
        stranded = client.delete("/api/knowledge-bases/数学/物理")
        assert stranded.status_code == 404

        removed = client.post("/api/knowledge-bases/delete", json={"name": "数学/物理"})

    assert removed.status_code == 200
    assert "数学/物理" not in manager._load_config().get("knowledge_bases", {})


def test_delete_reports_a_missing_knowledge_base_as_404(monkeypatch, tmp_path: Path) -> None:
    """The catch-all used to swallow the 404 and answer 500 with it inside."""
    _real_manager(monkeypatch, tmp_path)
    with TestClient(_build_app()) as client:
        response = client.post("/api/knowledge-bases/delete", json={"name": "never-created"})
    assert response.status_code == 404


def test_delete_kb_file_success_and_traversal(monkeypatch, tmp_path: Path) -> None:
    manager = _real_manager(monkeypatch, tmp_path)
    kb_dir = tmp_path / "kbs" / "chem"
    kb_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    test_file = raw_dir / "notes.txt"
    test_file.write_text("chemical reaction formulas")
    manager.config.setdefault("knowledge_bases", {})["chem"] = {
        "rag_provider": "llamaindex",
        "status": "ready",
    }
    manager._save_config()

    with TestClient(_build_app()) as client:
        # Non-existent file
        res_404 = client.delete("/api/knowledge-bases/chem/files/nonexistent.txt")
        assert res_404.status_code == 404

        # Successful deletion
        res_ok = client.delete("/api/knowledge-bases/chem/files/notes.txt")
        assert res_ok.status_code == 200
        assert res_ok.json()["status"] == "ok"
        assert not test_file.exists()


@pytest.mark.parametrize("first_upload_fails", [False, True])
def test_create_empty_llamaindex_kb_then_upload_and_retry(
    monkeypatch, tmp_path, first_upload_fails
):
    """The Web's empty-KB workflow can index, retry, and add another file (#1458)."""
    from fastapi import BackgroundTasks

    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.knowledge.progress_tracker import ProgressTracker

    base = tmp_path / "knowledge_bases"
    base.mkdir()
    manager = KnowledgeBaseManager(base_dir=str(base))
    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_current_kb_base_dir", lambda: base)
    monkeypatch.setattr(knowledge_router_module, "_assert_provider_ready", lambda *_a, **_k: None)
    calls = []

    class Rag:
        def __init__(self, *_a, **_k):
            pass

        async def add_documents(self, kb_name, files, **_kwargs):
            calls.append(list(files))
            if first_upload_fails and len(calls) == 1:
                raise RuntimeError("temporary indexing failure")
            version = base / kb_name / "version-1"
            version.mkdir(exist_ok=True)
            for name in ("docstore.json", "index_store.json"):
                (version / name).write_text("{}")
            (version / "meta.json").write_text(
                json.dumps({"provider": "llamaindex", "version": "version-1"})
            )
            return True

    monkeypatch.setattr("deeptutor.knowledge.add_documents.RAGService", Rag)

    async def workflow():
        await knowledge_router_module.create_knowledge_base(
            BackgroundTasks(),
            name="Medicine",
            files=[],
            rag_provider="llamaindex",
            pageindex_mode="",
            search_mode="",
            rel_paths=None,
            indexing_llm="",
        )
        kb_dir = base / "Medicine"
        assert not (kb_dir / "version-1").exists()
        source = kb_dir / "raw" / "first.txt"
        source.write_text("First document", encoding="utf-8")

        async def upload(file, task):
            await knowledge_router_module.run_upload_processing_task(
                "Medicine", str(base), [str(file)], task, rag_provider="llamaindex"
            )

        await upload(source, "empty-kb-first")
        if first_upload_fails:
            assert ProgressTracker("Medicine", base).get_progress()["stage"] == "error"
            metadata = json.loads((kb_dir / "metadata.json").read_text())
            assert not metadata.get("file_hashes", {}).get("first.txt")
            await upload(source, "empty-kb-retry")
        assert ProgressTracker("Medicine", base).get_progress()["stage"] == "completed"
        second = kb_dir / "raw" / "second.txt"
        second.write_text("Second document", encoding="utf-8")
        await upload(second, "empty-kb-second")
        assert ProgressTracker("Medicine", base).get_progress()["stage"] == "completed"
        metadata = json.loads((kb_dir / "metadata.json").read_text())
        assert set(metadata["file_hashes"]) == {"first.txt", "second.txt"}
        assert len(calls) == (3 if first_upload_fails else 2)

    asyncio.run(workflow())


@pytest.mark.asyncio
async def test_slow_catalog_read_leaves_event_loop_responsive(monkeypatch):
    """The single-worker API can serve other work during disk probes (#1711)."""
    import asyncio
    from contextvars import ContextVar
    from threading import Event

    started, release = Event(), Event()
    request_scope = ContextVar("test_catalog_scope", default="missing")

    def slow_list():
        assert request_scope.get() == "workspace-user"
        started.set()
        assert release.wait(timeout=2)
        return []

    monkeypatch.setattr(knowledge_router_module, "_list_knowledge_bases", slow_list)
    token = request_scope.set("workspace-user")
    task = asyncio.create_task(knowledge_router_module.list_knowledge_bases())
    try:
        await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1)
        # This await must run while the filesystem worker is still blocked.
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
        request_scope.reset(token)
    assert await task == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target", "attribute", "call"),
    [
        (
            "deeptutor.api.routers.knowledge",
            "_rag_providers_payload",
            lambda router: router.get_rag_providers(),
        ),
        (
            "deeptutor.services.rag.preflight",
            "engine_preflight",
            lambda router: router.get_rag_pipeline_preflight("llamaindex"),
        ),
        (
            "deeptutor.services.rag.pipelines.lightrag.roles",
            "model_options",
            lambda router: router.get_lightrag_model_options(),
        ),
        (
            "deeptutor.api.routers.knowledge",
            "_model_options_payload",
            lambda router: router.get_rag_model_options(),
        ),
    ],
)
async def test_create_dialog_discovery_leaves_event_loop_responsive(
    monkeypatch, target, attribute, call
):
    """Opening Create Knowledge Base must not stall health probes (#3374)."""
    from contextvars import ContextVar
    from threading import Event

    started, release = Event(), Event()
    request_scope = ContextVar("test_discovery_scope", default="missing")

    def slow_discovery(*_args):
        assert request_scope.get() == "workspace-user"
        started.set()
        assert release.wait(timeout=2)
        return {"ok": True}

    monkeypatch.setattr(importlib.import_module(target), attribute, slow_discovery)
    token = request_scope.set("workspace-user")
    task = asyncio.create_task(call(knowledge_router_module))
    try:
        await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1)
        # This await must run while the discovery worker is still blocked.
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
        request_scope.reset(token)
    assert await task == {"ok": True}


@pytest.mark.asyncio
async def test_health_counts_registry_without_constructing_index_manager(tmp_path, monkeypatch):
    config = tmp_path / "kb_config.json"
    config.write_text(json.dumps({"knowledge_bases": {"one": {}, "two": {}}}))
    monkeypatch.setattr(knowledge_router_module, "current_kb_base_dir", lambda: tmp_path)

    def unexpected_manager():
        raise AssertionError("health must not initialize or probe indexes")

    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", unexpected_manager)
    result = await knowledge_router_module.health_check()
    assert result["status"] == "ok"
    assert result["knowledge_bases_count"] == 2


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/knowledge-bases/missing-kb"),
        ("DELETE", "/api/knowledge-bases/missing-kb"),
        ("PUT", "/api/knowledge-bases/default/missing-kb"),
        ("GET", "/api/knowledge-bases/missing-kb/progress"),
        ("POST", "/api/knowledge-bases/missing-kb/progress/clear"),
        ("POST", "/api/knowledge-bases/missing-kb/reindex"),
        ("POST", "/api/knowledge-bases/missing-kb/retry"),
        ("GET", "/api/knowledge-bases/missing-kb/linked-folders"),
        ("DELETE", "/api/knowledge-bases/missing-kb/linked-folders/x"),
        ("POST", "/api/knowledge-bases/missing-kb/sync-folder/x"),
        ("GET", "/api/knowledge-bases/missing-kb/github-sources"),
        ("DELETE", "/api/knowledge-bases/missing-kb/github-source/x"),
        ("POST", "/api/knowledge-bases/missing-kb/sync-github"),
        ("GET", "/api/knowledge-bases/missing-kb/web-sources"),
        ("GET", "/api/knowledge-bases/missing-kb/web-source-sync"),
        ("DELETE", "/api/knowledge-bases/missing-kb/web-source/x"),
        ("POST", "/api/knowledge-bases/missing-kb/web-source/x/cancel"),
        ("GET", "/api/knowledge-bases/missing-kb/web-source/x/pairings"),
        ("POST", "/api/knowledge-bases/missing-kb/web-source/x/retry"),
        ("POST", "/api/knowledge-bases/missing-kb/sync-web"),
    ],
)
def test_missing_kb_returns_404_instead_of_500(method: str, path: str) -> None:
    """The resolver raises ``AccessError``; the routes' re-raise guards must let it
    reach the app handler instead of their ``except Exception`` turning it into 500."""
    from deeptutor.api.main import app

    response = TestClient(app, raise_server_exceptions=False).request(method, path, json={})

    assert response.status_code == 404, response.text
