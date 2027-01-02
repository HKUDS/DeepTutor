"""Global deployment settings and probes stay behind the admin boundary.

The standard-user role must not be able to read or persist deployment-wide
capability/memory tunables, point IMA/LightRAG probes at internal services, or
run live provider connection tests. Admins and auth-disabled single-user
deployments keep access to those same routes.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from deeptutor.api.routers import auth as auth_router  # noqa: E402
from deeptutor.api.routers import (  # noqa: E402
    capabilities_settings,
    knowledge,
    memory,
    system,
)
from deeptutor.api.routers.auth import TokenPayload, require_auth  # noqa: E402

GLOBAL_ROUTES = [
    ("get", "/api/capabilities/settings", None, 200),
    ("put", "/api/capabilities/settings", {"chat": {"temperature": 0.2}}, 200),
    ("get", "/api/memory/settings", None, 200),
    ("put", "/api/memory/settings", {"update": {"l2_budget": 20}}, 200),
    (
        "post",
        "/api/knowledge-bases/probe-lightrag-server",
        {"server_url": "http://127.0.0.1:8001"},
        200,
    ),
    (
        "post",
        "/api/knowledge-bases/connect-lightrag-server",
        {"name": "remote", "server_url": "http://127.0.0.1:8001"},
        400,
    ),
    ("post", "/api/knowledge-bases/list-ima", {}, 200),
    (
        "post",
        "/api/knowledge-bases/probe-ima",
        {"client_id": "id", "api_key": "key", "knowledge_base_id": "kb"},
        200,
    ),
    (
        "post",
        "/api/knowledge-bases/connect-ima",
        {"name": "ima", "client_id": "id", "api_key": "key", "knowledge_base_id": "kb"},
        400,
    ),
    ("post", "/api/system/test/llm", None, 200),
    ("post", "/api/system/test/embeddings", None, 200),
    ("post", "/api/system/test/search", None, 200),
]


def _make_client(monkeypatch: pytest.MonkeyPatch, role: str | None) -> TestClient:
    """Build the gated app for a standard user, an admin, or auth disabled."""
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", role is not None)
    app = FastAPI()
    app.include_router(capabilities_settings.router, prefix="/api/capabilities")
    app.include_router(memory.router, prefix="/api/memory")
    app.include_router(knowledge.router, prefix="/api")
    app.include_router(system.router, prefix="/api/system")
    if role is not None:
        app.dependency_overrides[require_auth] = lambda: TokenPayload(
            username=f"{role}-user",
            role=role,
            user_id=f"u_{role}",
        )
    return TestClient(app)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    with _make_client(monkeypatch, "user") as test_client:
        yield test_client


@pytest.fixture
def stubbed_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the positive-path probes offline and side-effect free."""
    from deeptutor.services.config import capabilities_settings as capabilities_service
    from deeptutor.services.memory import settings as memory_service
    from deeptutor.services.rag.pipelines.ima import probe as ima_probe
    from deeptutor.services.rag.pipelines.lightrag_server import probe as lightrag_probe

    class FakeImaClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def search_knowledge_bases(self, *_args, **_kwargs) -> dict:
            return {"knowledge_bases": [], "next_cursor": "", "is_end": True}

    async def fake_probe_server(*_args, **_kwargs):
        return SimpleNamespace(
            ok=False,
            error="stub",
            base_url="",
            to_dict=lambda: {"ok": False, "error": "stub"},
        )

    async def fake_probe_knowledge_base(*_args, **_kwargs):
        return SimpleNamespace(
            ok=False,
            error="stub",
            to_dict=lambda: {"ok": False, "error": "stub"},
        )

    def fail_config(*_args, **_kwargs):
        raise ValueError("stub config")

    monkeypatch.setattr(
        capabilities_service, "capabilities_settings_dict", lambda: {"chat": {}}
    )
    monkeypatch.setattr(
        capabilities_service,
        "save_capabilities_settings",
        lambda payload: {"chat": payload.get("chat", {})},
    )
    monkeypatch.setattr(memory_service, "memory_settings_dict", lambda: {"update": {}})
    monkeypatch.setattr(memory_service, "save_memory_settings", lambda _payload: None)
    monkeypatch.setattr(lightrag_probe, "probe_server", fake_probe_server)
    monkeypatch.setattr(ima_probe, "probe_knowledge_base", fake_probe_knowledge_base)
    monkeypatch.setattr(
        knowledge,
        "_resolve_ima_credentials",
        lambda client_id, api_key: SimpleNamespace(
            complete=True,
            client_id=client_id or "id",
            api_key=api_key or "key",
        ),
    )
    monkeypatch.setattr(knowledge, "ImaClient", FakeImaClient)
    monkeypatch.setattr(system, "get_llm_config", fail_config)
    monkeypatch.setattr(system, "get_embedding_config", fail_config)
    monkeypatch.setattr(system, "resolve_search_runtime_config", fail_config)


@pytest.mark.parametrize(("method", "path", "payload", "_expected"), GLOBAL_ROUTES)
def test_global_settings_and_probes_require_admin(client, method, path, payload, _expected):
    request = getattr(client, method)
    response = request(path, json=payload) if payload is not None else request(path)
    assert response.status_code == 403
    assert response.json()["detail"] == "Admin access required"


@pytest.mark.parametrize(("method", "path", "payload", "expected"), GLOBAL_ROUTES)
def test_admin_can_reach_global_settings_and_probes(
    monkeypatch, stubbed_endpoints, method, path, payload, expected
):
    with _make_client(monkeypatch, "admin") as admin_client:
        request = getattr(admin_client, method)
        response = request(path, json=payload) if payload is not None else request(path)
        assert response.status_code == expected


@pytest.mark.parametrize(("method", "path", "payload", "expected"), GLOBAL_ROUTES)
def test_auth_disabled_single_user_can_reach_global_settings_and_probes(
    monkeypatch, stubbed_endpoints, method, path, payload, expected
):
    with _make_client(monkeypatch, None) as local_client:
        request = getattr(local_client, method)
        response = request(path, json=payload) if payload is not None else request(path)
        assert response.status_code == expected
