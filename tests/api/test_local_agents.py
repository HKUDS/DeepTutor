"""Only the local, single-user installation can discover and use host logins."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock

from fastapi import FastAPI
import httpx
import pytest
from starlette.requests import HTTPConnection

from deeptutor.api.local_agents import LocalBackendOnly, local_request
from deeptutor.api.routers import settings
from deeptutor.multi_user import context, model_access
from deeptutor.multi_user.paths import local_admin_user
from deeptutor.services import auth
from deeptutor.services.llm import utils
from deeptutor.services.local_agents import discovery
from deeptutor.services.local_agents.access import local_agents_enabled

_ENDPOINT = "/api/settings/local-agents/discover"
_ORIGIN = "http://localhost:3782"
_HEADERS = {"origin": _ORIGIN, "x-deeptutor-local-agents": "1"}
_DISABLED = {"enabled": False, "agents": []}


@pytest.fixture
def scan(monkeypatch):
    monkeypatch.setenv("FRONTEND_PORT", "3782")
    monkeypatch.setenv("DEEPTUTOR_LOCAL_AGENTS", "1")
    monkeypatch.setenv("DEEPTUTOR_LOOPBACK_SERVER", "1")
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    monkeypatch.setattr(auth, "AUTH_ENABLED", False)
    monkeypatch.setattr(utils, "running_in_container", lambda: False)
    monkeypatch.setattr(context, "get_current_user", local_admin_user)
    probe = AsyncMock(return_value=[{"id": "codex", "status": "installed"}])
    monkeypatch.setattr(discovery, "discover", probe)
    return probe


async def _request(headers, peer="127.0.0.1", method="POST"):
    # Exercise the route's own checks even when middleware is not mounted.
    app = FastAPI()
    app.include_router(settings.router, prefix="/api/settings")
    transport = httpx.ASGITransport(app=app, client=(peer, 3456))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8001") as client:
        response = await client.request(method, _ENDPOINT, headers=headers)
    if method == "POST":
        assert response.status_code == 200
        assert "no-store" in response.headers["cache-control"]
    return response


@pytest.mark.asyncio
async def test_local_browser_can_scan_and_get_cannot_trigger_a_probe(scan):
    assert local_agents_enabled()
    assert (await _request(_HEADERS, method="GET")).status_code == 405
    scan.assert_not_called()
    response = await _request({**_HEADERS, "x-deeptutor-frontend-host": "localhost:3782"})
    assert response.json() == {"enabled": True, "agents": scan.return_value}
    scan.assert_awaited_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "deployment",
    ["default", "nonlocal", "authenticated", "container", "kubernetes"],
)
async def test_untrusted_deployments_never_probe(scan, monkeypatch, deployment):
    if deployment == "default":
        monkeypatch.delenv("DEEPTUTOR_LOCAL_AGENTS")
    elif deployment == "nonlocal":
        monkeypatch.delenv("DEEPTUTOR_LOOPBACK_SERVER")
    elif deployment == "authenticated":
        monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    elif deployment == "container":
        monkeypatch.setattr(utils, "running_in_container", lambda: True)
    else:
        monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.0.0.1")
    assert not local_agents_enabled()
    assert (await _request(_HEADERS)).json() == _DISABLED
    scan.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [{"id": "another-admin"}, {"id": "learner", "role": "student"}, {"role": "user"}],
)
async def test_host_identity_is_not_shared_with_other_accounts(scan, monkeypatch, overrides):
    user = replace(local_admin_user(), **overrides)
    monkeypatch.setattr(context, "get_current_user", lambda: user)
    assert not local_agents_enabled()
    assert (await _request(_HEADERS)).json() == _DISABLED
    scan.assert_not_called()


def test_a_previous_grant_cannot_share_the_local_login(monkeypatch):
    # The operator may have switched a previously shared API profile to a CLI.
    def profile(binding):
        return {"id": binding, "binding": binding, "models": [{"id": "chat", "model": "model"}]}

    profiles = [profile("codex_cli"), profile("codex-cli"), profile("openai")]
    grants = [{"profile_id": p["id"], "model_ids": ["chat"]} for p in profiles]
    monkeypatch.setattr(model_access, "get_current_user", local_admin_user)
    monkeypatch.setattr(
        model_access, "admin_catalog", lambda: {"services": {"llm": {"profiles": profiles}}}
    )
    monkeypatch.setattr(model_access, "load_grant", lambda uid: {"models": {"llm": grants}})
    rows = model_access.redacted_model_access("learner")["llm"]
    assert [row["profile_id"] for row in rows] == ["openai"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [
        {"origin": _ORIGIN},
        {"x-deeptutor-local-agents": "1"},
        {**_HEADERS, "origin": "null"},
        {**_HEADERS, "origin": "http://127.0.0.1:9999"},
        {**_HEADERS, "x-deeptutor-frontend-host": "localhost:9090"},
        {**_HEADERS, "origin": "https://example.org"},
        {**_HEADERS, "host": "public.example"},
        {**_HEADERS, "x-deeptutor-frontend-host": "external.test:3000"},
    ],
)
async def test_browser_headers_are_required_even_on_loopback(scan, headers):
    assert (await _request(headers)).json() == _DISABLED
    scan.assert_not_called()


@pytest.mark.asyncio
async def test_spoofed_headers_cannot_make_a_remote_peer_local(scan):
    headers = {**_HEADERS, "x-forwarded-for": "127.0.0.1", "x-deeptutor-frontend-host": "localhost"}
    assert (await _request(headers, peer="192.0.2.1")).json() == _DISABLED
    scan.assert_not_called()


def _scope(kind, headers, peer="127.0.0.1"):
    return {
        "type": kind,
        "client": (peer, 1234) if peer else None,
        "path": "/ws" if kind == "websocket" else "/api/chat",
        "headers": [(k.encode(), v.encode()) for k, v in headers],
    }


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1:8001", "[::1]:3000"])
def test_loopback_authorities(host):
    headers = [("host", host), ("origin", "http://" + host), ("x-deeptutor-frontend-host", host)]
    assert local_request(HTTPConnection(_scope("http", headers, "::1")))


@pytest.mark.parametrize(
    "headers",
    [
        [("host", "localhost"), ("origin", "file://localhost")],
        [("host", "localhost"), ("origin", "https://localhost.example")],
        [("host", "localhost"), ("origin", "http://[::1")],
        [("host", "localhost"), ("origin", "http://localhost:99999")],
        [("host", "localhost"), ("origin", "http://example.org@localhost")],
        [("host", "localhost"), ("origin", _ORIGIN), ("origin", "https://example.org")],
        [("host", "localhost"), ("host", "example.org")],
        [("host", "localhost"), ("x-deeptutor-frontend-host", "[::1].example")],
        [("host", "localhost"), ("x-deeptutor-frontend-host", "localhost:3782,example.org")],
        [
            ("host", "localhost"),
            ("x-deeptutor-frontend-host", "localhost"),
            ("x-deeptutor-frontend-host", "example.org"),
        ],
    ],
)
def test_malformed_or_conflicting_headers_are_rejected(headers):
    assert not local_request(HTTPConnection(_scope("http", headers)))


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["http", "websocket"])
@pytest.mark.parametrize(
    "peer,origin",
    [
        ("127.0.0.1", "https://untrusted.example"),
        ("192.0.2.1", _ORIGIN),
        (None, _ORIGIN),
    ],
)
async def test_external_clients_cannot_use_an_already_connected_model(kind, peer, origin):
    app, receive, send = AsyncMock(), AsyncMock(), AsyncMock()
    scope = _scope(kind, [("host", "localhost"), ("origin", origin)], peer)
    await LocalBackendOnly(app)(scope, receive, send)
    app.assert_not_called()
    if kind == "websocket":
        send.assert_awaited_once_with({"type": "websocket.close", "code": 1008})
    else:
        assert send.await_args_list[0].args[0]["status"] == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["http", "websocket", "lifespan"])
async def test_local_backend_preserves_loopback_and_lifespan(kind, monkeypatch):
    monkeypatch.setenv("FRONTEND_PORT", "3782")
    app, receive, send = AsyncMock(), AsyncMock(), AsyncMock()
    scope = _scope(kind, [("host", "localhost"), ("origin", _ORIGIN)])
    await LocalBackendOnly(app)(scope, receive, send)
    app.assert_awaited_once_with(scope, receive, send)
