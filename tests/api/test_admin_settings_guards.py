"""Global deployment settings and probes stay behind the admin boundary.

The standard-user role must not be able to read or persist deployment-wide
capability/memory tunables, point IMA/LightRAG probes at internal services, or
run live provider connection tests.
"""

from __future__ import annotations

import importlib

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


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", True)
    app = FastAPI()
    app.include_router(capabilities_settings.router, prefix="/api/capabilities")
    app.include_router(memory.router, prefix="/api/memory")
    app.include_router(knowledge.router, prefix="/api")
    app.include_router(system.router, prefix="/api/system")
    app.dependency_overrides[require_auth] = lambda: TokenPayload(
        username="standard-user",
        role="user",
        user_id="u_standard",
    )
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("get", "/api/capabilities/settings", None),
        ("put", "/api/capabilities/settings", {"chat": {"temperature": 0.2}}),
        ("get", "/api/memory/settings", None),
        ("put", "/api/memory/settings", {"update": {"l2_budget": 20}}),
        (
            "post",
            "/api/knowledge-bases/probe-lightrag-server",
            {"server_url": "http://127.0.0.1:8001"},
        ),
        (
            "post",
            "/api/knowledge-bases/connect-lightrag-server",
            {"name": "remote", "server_url": "http://127.0.0.1:8001"},
        ),
        ("post", "/api/knowledge-bases/list-ima", {}),
        (
            "post",
            "/api/knowledge-bases/probe-ima",
            {"client_id": "id", "api_key": "key", "knowledge_base_id": "kb"},
        ),
        (
            "post",
            "/api/knowledge-bases/connect-ima",
            {"name": "ima", "client_id": "id", "api_key": "key", "knowledge_base_id": "kb"},
        ),
        ("post", "/api/system/test/llm", None),
        ("post", "/api/system/test/embeddings", None),
        ("post", "/api/system/test/search", None),
    ],
)
def test_global_settings_and_probes_require_admin(client, method, path, payload):
    request = getattr(client, method)
    response = request(path, json=payload) if payload is not None else request(path)
    assert response.status_code == 403
    assert response.json()["detail"] == "Admin access required"
