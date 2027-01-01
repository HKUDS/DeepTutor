"""Loopback, token rotation, and Responses contracts for ChatGPT plan usage."""

import asyncio
import base64
import hashlib
import hmac
import json
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import Fernet
from fastapi import FastAPI, Request, WebSocket
from fastapi.testclient import TestClient
import httpx
import pytest

from deeptutor.api import chatgpt_plan_origin
from deeptutor.services import chatgpt_plan
from deeptutor.services.chatgpt_plan_context import request_scope
from deeptutor.services.llm.exceptions import LLMChatGPTPlanUsageLimit
from deeptutor.services.llm.provider_core import chatgpt_plan_provider


def test_desktop_session_requires_a_shell_header_and_strips_it(monkeypatch):
    token = "a" * 43
    origin = "http://127.0.0.1:18802"
    monkeypatch.setenv("DEEPTUTOR_CHATGPT_PLAN_SESSION", token)
    readiness_key = "b" * 64
    monkeypatch.setenv("DEEPTUTOR_DESKTOP_READY_KEY", readiness_key)
    monkeypatch.setattr(chatgpt_plan_origin, "_session_token", None)
    monkeypatch.setattr(chatgpt_plan_origin, "_readiness_key", None)
    assert chatgpt_plan_origin.configure_desktop_request_auth()
    challenge = "c" * 64
    assert (
        chatgpt_plan_origin.desktop_ready_proof(challenge)
        == hmac.new(readiness_key.encode(), challenge.encode(), "sha256").hexdigest()
    )
    assert chatgpt_plan_origin.desktop_ready_proof("") is None

    app = FastAPI()
    app.add_middleware(chatgpt_plan_origin.DesktopOriginMiddleware, origin=origin)

    @app.api_route("/test", methods=["GET", "POST"])
    async def status(request: Request):
        return {
            "desktop": chatgpt_plan_origin.is_desktop_frontend(request.scope),
            "header_forwarded": "x-deeptutor-desktop-session" in request.headers,
        }

    @app.websocket("/ws")
    async def websocket(ws: WebSocket):
        await ws.accept()
        await ws.send_json(chatgpt_plan_origin.is_desktop_frontend(ws.scope))

    client = TestClient(app)
    valid = {"origin": origin, "x-deeptutor-desktop-session": token}
    assert client.post("/test", headers=valid).json() == {
        "desktop": True,
        "header_forwarded": False,
    }
    assert client.get("/test", headers={"x-deeptutor-desktop-session": token}).json()["desktop"]
    assert not client.get("/test", headers={"origin": origin}).json()["desktop"]
    assert not client.post("/test", headers={"x-deeptutor-desktop-session": token}).json()[
        "desktop"
    ]
    wrong_origin = client.post("/test", headers={**valid, "origin": "https://example.test"})
    assert wrong_origin.status_code == 200
    assert wrong_origin.json() == {"desktop": False, "header_forwarded": False}
    with client.websocket_connect("/ws", headers={"origin": origin}) as ws:
        assert ws.receive_json() is False
    with client.websocket_connect("/ws", headers=valid) as ws:
        assert ws.receive_json() is True

    monkeypatch.setenv("DEEPTUTOR_CHATGPT_PLAN_SESSION", token)
    assert not chatgpt_plan_origin.configure_desktop_request_auth()
    assert chatgpt_plan_origin.desktop_ready_proof(challenge) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("refresh_status", "error", "connected"),
    [
        (400, "invalid_grant", False),
        (503, "invalid_grant", True),
        (400, "invalid_client", True),
    ],
)
async def test_resource_rejection_clears_only_confirmed_invalid_grants(
    tmp_path, monkeypatch, refresh_status, error, connected
):
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    active = {
        "client_id": "selected",
        "credentials": dict(
            access_token="old",
            refresh_token="first",
            expires_at=10**12,
            scope=chatgpt_plan.USAGE_SCOPE,
        ),
    }
    session._save(
        dict(
            active="selected",
            accounts={"selected": active, "other": {"credentials": {"access_token": "other"}}},
        )
    )

    def response(request):
        if request.url.path == "/v1/models":
            return httpx.Response(401, json={"detail": "authentication failed"})
        assert str(request.url) == chatgpt_plan.TOKEN_URL
        return httpx.Response(refresh_status, json={"error": error})

    factory = httpx.AsyncClient
    monkeypatch.setattr(
        chatgpt_plan.httpx,
        "AsyncClient",
        lambda **_: factory(transport=httpx.MockTransport(response)),
    )
    expected = "connection_failed" if connected else "login_required"
    with pytest.raises(chatgpt_plan.PlanError, match=expected):
        await session.models()
    status = session.status()
    assert status["connected"] is connected
    assert status["sharing"] is connected
    assert status["error"] == (None if connected else "login_required")
    assert status["accounts"][1]["connected"]
    assert session._load()["accounts"]["selected"]["client_id"] == "selected"


@pytest.mark.asyncio
async def test_disconnect_retries_transient_failure_then_clears_local_credentials(
    tmp_path, monkeypatch
):
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    session._save(dict(client_id="selected", credentials={"refresh_token": "fixture"}))
    calls = []

    def response(request):
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200, json={"revocation_endpoint": f"{chatgpt_plan.ISSUER}/revoke"}
            )
        assert request.url.path == "/revoke"
        assert not session.status()["connected"]
        calls.append(request)
        return httpx.Response(503 if len(calls) == 1 else 200)

    factory = httpx.AsyncClient
    monkeypatch.setattr(
        chatgpt_plan.httpx,
        "AsyncClient",
        lambda **_: factory(transport=httpx.MockTransport(response)),
    )
    assert await session.disconnect()
    assert len(calls) == 2
    assert not session.status()["connected"]


@pytest.mark.asyncio
@pytest.mark.parametrize("refresh", ["refresh", None])
async def test_revocation_retry_after_reopen_cannot_reuse_the_saved_grant(
    tmp_path, monkeypatch, refresh
):
    key = Fernet.generate_key().decode()
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", key)
    session._save(
        dict(
            client_id="fixture",
            credentials=dict(
                access_token="access", refresh_token=refresh, scope=chatgpt_plan.USAGE_SCOPE
            ),
        )
    )
    account = session.status()["active_account_id"]

    async def failed(token, client_id, *, token_type_hint):
        assert (token, client_id, token_type_hint) == (
            refresh or "access",
            "fixture",
            "refresh_token" if refresh else "access_token",
        )
        return False

    monkeypatch.setattr(session, "_revoke", failed)
    assert not await session.disconnect()
    reopened = chatgpt_plan.PlanSession(session.path, key)
    assert reopened.status()["accounts"][0]["revocation_pending"]
    assert reopened.status()["error"] == "revoke_unconfirmed"
    with pytest.raises(chatgpt_plan.PlanError, match="login_required"):
        await reopened.access_token()
    with pytest.raises(chatgpt_plan.PlanError, match="revoke_unconfirmed"):
        await reopened.start(account_id=account)

    async def no_exchange(*args):
        pytest.fail("pending revocation must be rejected before the OAuth exchange")

    monkeypatch.setattr(reopened, "_exchange", no_exchange)
    params = parse_qs(urlsplit(await reopened.start(add=True)).query)
    assert await reopened.complete(
        urlsplit(params["redirect_uri"][0]).netloc,
        {"state": params["state"], "code": ["unused"], "client_id": ["fixture"]},
    )
    assert reopened.status()["accounts"][0]["revocation_pending"]

    async def revoked(token, client_id, *, token_type_hint):
        assert (token, client_id, token_type_hint) == (
            refresh or "access",
            "fixture",
            "refresh_token" if refresh else "access_token",
        )
        return True

    monkeypatch.setattr(reopened, "_revoke", revoked)
    assert await reopened.disconnect(account_id=account)
    assert not reopened.status()["accounts"][0]["revocation_pending"]
    assert not reopened.status()["connected"]


@pytest.mark.asyncio
@pytest.mark.parametrize("unavailable", ["previous", "replacement"])
async def test_cancelled_grant_cleanup_retries_all_saved_credentials(
    tmp_path, monkeypatch, unavailable
):
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    session._save(dict(client_id="fixture", credentials={"refresh_token": "previous"}))
    calls = []

    async def revoke(token, client_id, *, token_type_hint):
        assert client_id == "fixture" and token_type_hint == "refresh_token"
        calls.append(token)
        return token != unavailable or calls.count(unavailable) > 1

    monkeypatch.setattr(session, "_revoke", revoke)
    await session._discard_cancelled_grant(
        session._load(), "fixture", {"refresh_token": "replacement"}, None
    )
    assert not session.status()["connected"]
    assert session.status()["accounts"][0]["revocation_pending"]
    assert await session.disconnect()
    assert calls == ["previous", "replacement", unavailable]
    assert not session.status()["accounts"][0]["revocation_pending"]


@pytest.mark.asyncio
async def test_retired_access_only_grant_remains_available_for_revocation(tmp_path, monkeypatch):
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    session._save(
        dict(
            client_id="fixture",
            credentials=dict(
                access_token="fixture-access", expires_at=0, scope=chatgpt_plan.USAGE_SCOPE
            ),
        )
    )
    with pytest.raises(chatgpt_plan.PlanError, match="login_required"):
        await session.access_token()
    assert not session.status()["connected"]
    assert session.status()["accounts"][0]["revocation_pending"]

    async def revoked(token, client_id, *, token_type_hint):
        assert (token, client_id, token_type_hint) == ("fixture-access", "fixture", "access_token")
        return True

    monkeypatch.setattr(session, "_revoke", revoked)
    assert await session.disconnect()
    assert not session.status()["accounts"][0]["revocation_pending"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fields", "expected"),
    [({}, chatgpt_plan.SCOPES), ({"scope": "openid"}, "openid"), ({"scope": ""}, "")],
)
async def test_token_exchange_scope_defaults_only_when_omitted(
    tmp_path, monkeypatch, fields, expected
):
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    factory = httpx.AsyncClient
    monkeypatch.setattr(
        chatgpt_plan.httpx,
        "AsyncClient",
        lambda **_: factory(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json={"access_token": "fixture", **fields})
            )
        ),
    )
    result = await session._exchange({"grant_type": "authorization_code"}, chatgpt_plan.SCOPES)
    assert result["scope"] == expected


@pytest.mark.asyncio
async def test_loopback_accepts_one_callback_and_keeps_credentials_out_of_status(
    tmp_path, monkeypatch
):
    key = Fernet.generate_key().decode()
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", key)
    attempts = []

    async def exchange(data, scope):
        assert scope == chatgpt_plan.SCOPES
        attempts.append(data)
        return {
            "access_token": "only-in-vault",
            "scope": chatgpt_plan.USAGE_SCOPE,
            "id_token": "fixture-identity",
            "expires_at": 10**12,
            "refresh_token": "refresh-fixture",
        }

    async def identity(token, audience, nonce):
        assert token == "fixture-identity"
        assert audience == "oaiapp_fixture"
        assert nonce == params["nonce"][0]
        return {"sub": "fixture", "email": "learner@example.test"}

    monkeypatch.setattr(session, "_exchange", exchange)
    monkeypatch.setattr(session, "_identity", identity)
    url = await session.start()
    params = parse_qs(urlsplit(url).query)
    redirect = params["redirect_uri"][0]
    assert params["client_id"] == ["dynamic_agent_client"]
    assert urlsplit(redirect).hostname == "127.0.0.1"
    async with httpx.AsyncClient(trust_env=False) as client:
        accepted = {"state": params["state"][0], "code": "sample", "client_id": "oaiapp_fixture"}
        bad = await client.get(redirect, params={**accepted, "state": "wrong"})
        assert bad.status_code == 400 and not attempts
        assert session.status()["pending"]
        good = await client.get(redirect, params=accepted)
        assert good.status_code == 200
    assert len(attempts) == 1
    assert attempts[0]["redirect_uri"] == redirect
    expected_challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(attempts[0]["code_verifier"].encode()).digest())
        .decode()
        .rstrip("=")
    )
    assert params["code_challenge"] == [expected_challenge]
    status = session.status()
    assert status["connected"] and status["sharing"] and status["show_welcome"]
    assert status["account"] == "learner@example.test"
    assert status["active_account_id"] == status["accounts"][0]["id"]
    assert not status["pending"] and status["error"] is None
    await session.dismiss_welcome()
    assert b"only-in-vault" not in session.path.read_bytes()
    assert await session.access_token() == "only-in-vault"
    reopened = chatgpt_plan.PlanSession(session.path, key)
    assert reopened.status()["connected"]
    assert not reopened.status()["show_welcome"]
    next_url = await session.start()
    assert parse_qs(urlsplit(next_url).query)["client_id"] == ["oaiapp_fixture"]
    await session.cancel()
    assert session.status()["connected"]


@pytest.mark.asyncio
async def test_denial_never_exchanges_code(tmp_path, monkeypatch):
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())

    async def no_exchange(data, scope):
        pytest.fail("denial must not exchange tokens")

    monkeypatch.setattr(session, "_exchange", no_exchange)
    params = parse_qs(urlsplit(await session.start()).query)
    host = urlsplit(params["redirect_uri"][0]).netloc
    assert await session.complete(host, {"error": ["access_denied"], "state": params["state"]})
    assert session.status()["error"] == "authorization_denied"
    with pytest.raises(chatgpt_plan.PlanError, match="login_required"):
        await session.access_token()


@pytest.mark.asyncio
async def test_saved_workspaces_are_isolated_and_switch_only_on_verified_callback(
    tmp_path, monkeypatch
):
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    session._save(
        dict(
            client_id="first-client",
            host_id="urn:uuid:fixture",
            subject="same-sub",
            account="learner@example.test",
            credentials=dict(
                access_token="first", expires_at=10**12, scope=chatgpt_plan.USAGE_SCOPE
            ),
        )
    )
    old_id = session.status()["active_account_id"]
    await session.set_web_search(old_id, True)

    async def exchange(data, scope):
        return dict(
            access_token=data["client_id"], expires_at=10**12, scope=chatgpt_plan.USAGE_SCOPE
        )

    async def identity(*args):
        return {"sub": "same-sub", "email": "learner@example.test"}

    monkeypatch.setattr(session, "_exchange", exchange)
    monkeypatch.setattr(session, "_identity", identity)
    new = parse_qs(urlsplit(await session.start(add=True, label="Study workspace")).query)
    assert new["client_id"] == ["dynamic_agent_client"]
    assert new["ext_agent_host_id"] == ["urn:uuid:fixture"]
    assert await session.access_token() == "first"
    assert await session.complete(
        urlsplit(new["redirect_uri"][0]).netloc,
        {"state": new["state"], "code": ["sample"], "client_id": ["second-client"]},
    )
    status = session.status()
    assert [row["label"] for row in status["accounts"]] == [
        "learner@example.test",
        "Study workspace",
    ]
    assert await session.access_token() == "second-client"
    assert not status["web_search_enabled"]
    assert status["active_account_id"] != old_id
    with request_scope(True, account_id=old_id):
        with pytest.raises(chatgpt_plan.PlanError, match="request_account_changed"):
            await session.access_token()
    returning = parse_qs(urlsplit(await session.start(account_id=old_id)).query)
    assert returning["client_id"] == ["first-client"]
    assert "agent_name_hint" not in returning
    assert await session.complete(
        urlsplit(returning["redirect_uri"][0]).netloc,
        {"state": returning["state"], "error": ["access_denied"]},
    )
    assert session.status()["active_account_id"] == status["active_account_id"]
    returning = parse_qs(urlsplit(await session.start(account_id=old_id)).query)
    assert await session.complete(
        urlsplit(returning["redirect_uri"][0]).netloc,
        {"state": returning["state"], "code": ["sample"]},
    )
    assert session.status()["active_account_id"] == old_id
    assert session.status()["web_search_enabled"]
    assert await session.access_token() == "first-client"

    async def revoke(token, client_id, *, token_type_hint):
        assert (token, client_id, token_type_hint) == (
            "first-client",
            "first-client",
            "access_token",
        )
        return False

    monkeypatch.setattr(session, "_revoke", revoke)
    assert not await session.disconnect()
    assert not session.status()["connected"]
    assert session.status()["accounts"][1]["connected"]


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement", ["rotated", None])
async def test_cancelled_request_waits_for_refreshed_credentials(
    tmp_path, monkeypatch, replacement
):
    session = chatgpt_plan.PlanSession(
        tmp_path / "plan.enc", Fernet.generate_key().decode(), loop=asyncio.get_running_loop()
    )
    session._save(
        dict(
            client_id="oaiapp_fixture",
            credentials={
                "access_token": "old",
                "refresh_token": "old",
                "expires_at": 0,
                "scope": chatgpt_plan.USAGE_SCOPE,
            },
        )
    )
    started, finish = asyncio.Event(), asyncio.Event()
    refreshes = []

    async def exchange(data, scope):
        refreshes.append(data["refresh_token"])
        started.set()
        await finish.wait()
        return dict(
            access_token="replacement", refresh_token=replacement, scope=scope, expires_at=10**12
        )

    monkeypatch.setattr(session, "_exchange", exchange)
    first = asyncio.create_task(session.access_token())
    await started.wait()
    first.cancel()
    second = asyncio.create_task(asyncio.to_thread(lambda: asyncio.run(session.access_token())))
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert await second == "replacement"
    assert session._load()["accounts"]["oaiapp_fixture"]["credentials"]["refresh_token"] == (
        replacement or "old"
    )
    assert refreshes == ["old"]


@pytest.mark.asyncio
async def test_refresh_resumes_after_jwks_outage_without_returning_an_expired_token(
    tmp_path, monkeypatch
):
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    session._save(
        dict(
            client_id="fixture",
            subject="account",
            pending_refresh=True,
            credentials=dict(
                access_token="expired",
                refresh_token="retained",
                id_token="old-id",
                expires_at=0,
                scope=chatgpt_plan.USAGE_SCOPE,
            ),
        )
    )

    for body in (b"not-json", b'{"keys": []}'):
        with monkeypatch.context() as patch:
            client = httpx.AsyncClient(
                transport=httpx.MockTransport(lambda req: httpx.Response(200, content=body))
            )
            patch.setattr(httpx, "AsyncClient", lambda **kw: client)
            with pytest.raises(httpx.DecodingError):
                await session.access_token()
            assert session.status()["connected"]

    async def unreachable(*args, **kwargs):
        raise httpx.ConnectTimeout("fixture")

    monkeypatch.setattr(session, "_identity", unreachable)
    with pytest.raises(httpx.ConnectTimeout):
        await session.access_token()
    assert session.status()["connected"]

    async def identity(token, audience, nonce, *, allow_expired):
        assert (token, audience, nonce, allow_expired) == ("old-id", "fixture", None, True)
        return {"sub": "account", "exp": 0}

    async def exchange(data, scope):
        assert data["refresh_token"] == "retained"
        return dict(access_token="fresh", refresh_token="rotated", expires_at=10**12, scope=scope)

    monkeypatch.setattr(session, "_identity", identity)
    monkeypatch.setattr(session, "_exchange", exchange)
    assert await session.access_token() == "fresh"


@pytest.mark.asyncio
@pytest.mark.parametrize("complete", [True, False, "limit"])
async def test_provider_uses_restricted_responses_and_requires_completion(monkeypatch, complete):
    class Session:
        async def access_token(self):
            return "mock-token"

    def handle(request):
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert request.headers["Authorization"] == "Bearer mock-token"
        payload = json.loads(request.content)
        assert payload == {
            "model": "fixture-model",
            "store": False,
            "stream": True,
            "input": [{"role": "developer", "content": "Guide"}, {"role": "user", "content": "Hi"}],
        }
        events = 'data: {"type":"response.output_text.delta","delta":"Hi!"}\n\n'
        if complete == "limit":
            events += (
                'data: {"type":"error","code":"subscription_sharing_usage_limit_exceeded"}\n\n'
            )
        elif complete:
            events += 'data: {"type":"response.completed","response":{"status":"completed","usage":{"total_tokens":9}}}\n\n'
        return httpx.Response(200, text=events)

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(chatgpt_plan, "get_session", Session)
    monkeypatch.setattr(chatgpt_plan_provider.httpx, "AsyncClient", lambda **kwargs: http_client)
    provider = chatgpt_plan_provider.ChatGPTPlanProvider("fixture-model")
    messages = [{"role": "system", "content": "Guide"}, {"role": "user", "content": "Hi"}]
    denied = await provider.chat(messages)
    assert denied.finish_reason == "error"
    assert "Desktop chat" in denied.content
    with request_scope(True):
        from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope

        with task_llm_scope(TaskKind.SESSION_TITLE):
            background = await provider.chat(messages)
            assert background.finish_reason == "error"
            assert background.content == denied.content
        if complete == "limit":
            with pytest.raises(LLMChatGPTPlanUsageLimit):
                await provider.chat(messages)
            return
        result = await provider.chat(messages, temperature=0.5, max_tokens=100)
    if complete:
        assert result.content == "Hi!"
        assert result.usage["total_tokens"] == 9
    else:
        assert result.finish_reason == "error"
        assert result.content != "Hi!"


@pytest.mark.asyncio
async def test_id_token_requires_signature_audience_and_nonce(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from jose import jwt

    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    numbers = private.public_key().public_numbers()

    def encoded(num):
        return (
            base64.urlsafe_b64encode(num.to_bytes((num.bit_length() + 7) // 8, "big"))
            .decode()
            .rstrip("=")
        )

    def jwks(request):
        assert str(request.url) == "https://auth.openai.com/.well-known/jwks.json"
        return httpx.Response(
            200,
            json={
                "keys": [
                    {
                        "alg": "RS256",
                        "kty": "RSA",
                        "kid": "test",
                        "n": encoded(numbers.n),
                        "e": encoded(numbers.e),
                    }
                ]
            },
        )

    client_factory = httpx.AsyncClient
    http_client = client_factory(transport=httpx.MockTransport(jwks))
    monkeypatch.setattr(chatgpt_plan.httpx, "AsyncClient", lambda **kwargs: http_client)
    identity = {
        "iss": chatgpt_plan.ISSUER,
        "sub": "persona",
        "aud": "oaiapp_test",
        "nonce": "nonce",
        "exp": 2200000000,
    }
    token = jwt.encode(identity, key, algorithm="RS256", headers={"kid": "test"})
    assert (await session._identity(token, "oaiapp_test", "nonce"))["sub"] == "persona"
    http_client = client_factory(transport=httpx.MockTransport(jwks))
    with pytest.raises(chatgpt_plan.PlanError, match="invalid_identity"):
        await session._identity(token, "different-client", "nonce")
    http_client = client_factory(transport=httpx.MockTransport(jwks))
    with pytest.raises(chatgpt_plan.PlanError, match="invalid_identity"):
        await session._identity(token, "oaiapp_test", "different-nonce")
    expired = jwt.encode({**identity, "exp": 1}, key, algorithm="RS256", headers={"kid": "test"})
    http_client = client_factory(transport=httpx.MockTransport(jwks))
    with pytest.raises(chatgpt_plan.PlanError, match="invalid_identity"):
        await session._identity(expired, "oaiapp_test", "nonce")
    http_client = client_factory(transport=httpx.MockTransport(jwks))
    verified = await session._identity(expired, "oaiapp_test", None, allow_expired=True)
    assert verified["sub"] == "persona" and verified["exp"] == 1


@pytest.mark.asyncio
async def test_web_search_opt_in_is_account_scoped(tmp_path):
    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    session._save(
        {
            "active": "first",
            "accounts": {
                "first": {"credentials": {"scope": chatgpt_plan.USAGE_SCOPE}},
                "second": {"credentials": {"scope": chatgpt_plan.USAGE_SCOPE}},
            },
        }
    )
    first = session.status()["active_account_id"]
    assert not session.status()["web_search_enabled"]
    await session.set_web_search(first, True)
    assert session.status()["web_search_enabled"]
    assert not session.web_search_enabled()
    with request_scope(True, account_id=first):
        assert session.web_search_enabled()
        saved = session._load()
        saved["active"] = "second"
        session._save(saved)
        assert not session.web_search_enabled()
        with pytest.raises(chatgpt_plan.PlanError, match="request_account_changed"):
            await session.set_web_search(first, False)
    assert not session.status()["web_search_enabled"]


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled,blocked", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("terminal_output", [True, False])
async def test_plan_web_search_sends_only_native_tool_and_filters_citations(
    monkeypatch, enabled, blocked, terminal_output
):
    from types import SimpleNamespace

    from deeptutor.services import config, search
    from deeptutor.services.settings import interface_settings

    monkeypatch.setattr(interface_settings, "get_enabled_optional_tools", lambda: ["web_search"])

    class Session:
        def web_search_enabled(self):
            return enabled

        async def access_token(self):
            return "mock-token"

    text = "A public source."
    output = {
        "status": "completed",
        "output": [
            {"type": "web_search_call"},
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": text,
                        "annotations": [
                            {
                                "type": "url_citation",
                                "start_index": 0,
                                "end_index": len(text),
                                "title": "Source",
                                "url": "https://example.org/article",
                            }
                        ],
                    }
                ],
            },
        ],
    }
    captured = []

    def respond(request):
        captured.append(json.loads(request.content))
        events = [
            {"type": "response.output_text.delta", "delta": text},
        ]
        if not terminal_output:
            events.extend(
                {"type": "response.output_item.done", "output_index": i, "item": item}
                for i, item in enumerate(output["output"])
            )
        events.append(
            {
                "type": "response.completed",
                "response": output if terminal_output else {"status": "completed", "output": []},
            }
        )
        return httpx.Response(
            200, text="".join("data: " + json.dumps(event) + "\n\n" for event in events)
        )

    monkeypatch.setattr(chatgpt_plan, "get_session", Session)
    monkeypatch.setattr(search, "_get_web_search_config", lambda: {"enabled": True})
    monkeypatch.setattr(
        config,
        "resolve_search_runtime_config",
        lambda: SimpleNamespace(requested_provider="duckduckgo"),
    )
    monkeypatch.setattr(
        search,
        "_get_source_filter_settings",
        lambda: {"enabled": True, "blocked_domains": ["example.org"] if blocked else []},
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(chatgpt_plan_provider.httpx, "AsyncClient", lambda **kwargs: client)
    provider = chatgpt_plan_provider.ChatGPTPlanProvider("fixture-model")
    tools = [{"type": "function", "function": {"name": "web_search"}}]
    deltas = []

    async def on_delta(delta):
        deltas.append(delta)

    with request_scope(True, account_id="fixture"):
        result = await provider.chat_stream(
            [{"role": "user", "content": "Search"}], tools=tools, on_content_delta=on_delta
        )
    if not enabled:
        assert not captured
        assert result.finish_reason == "error"
    else:
        assert captured[0]["tools"] == [{"type": "web_search"}]
        assert captured[0]["store"] is False
        if blocked:
            assert result.finish_reason == "error"
            assert not deltas
        else:
            assert result.finish_reason == "stop"
            assert result.content == "A public source. [Source 1](https://example.org/article)"
            assert deltas == [result.content]
            assert result.provider_specific_fields["citations"] == [
                {"title": "Source", "url": "https://example.org/article"}
            ]


def test_search_routes_require_desktop_origin(monkeypatch):
    from deeptutor.api.routers import settings

    monkeypatch.setattr(settings, "_require_settings_admin", lambda: None)
    monkeypatch.setattr(chatgpt_plan, "available", lambda: True)
    app = FastAPI()
    app.include_router(settings.router, prefix="/settings")
    client = TestClient(app)
    for action, payload in [
        ("web-search", {"enabled": True}),
        ("search-preview", {"query": "test"}),
    ]:
        response = client.post(
            f"/settings/providers/chatgpt-plan/{action}", json={"account_id": "1" * 24, **payload}
        )
        assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "opted_in,requested,engine,expected",
    [
        (True, True, "duckduckgo", True),
        (False, True, "duckduckgo", False),
        (True, False, "duckduckgo", False),
        (True, True, "none", False),
    ],
)
async def test_plan_search_chat_pipeline_only_exposes_opted_in_search(
    monkeypatch, opted_in, requested, engine, expected
):
    from types import SimpleNamespace

    from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
    from deeptutor.agents.loop import agent_loop
    from deeptutor.core.context import UnifiedContext
    from deeptutor.services import config, search
    from deeptutor.services.settings import interface_settings

    monkeypatch.setattr(interface_settings, "get_enabled_optional_tools", lambda: ["web_search"])

    monkeypatch.setattr(
        chatgpt_plan, "get_session", lambda: SimpleNamespace(web_search_enabled=lambda: opted_in)
    )
    monkeypatch.setattr(
        config, "resolve_search_runtime_config", lambda: SimpleNamespace(requested_provider=engine)
    )
    monkeypatch.setattr(search, "_get_web_search_config", lambda: {"enabled": True})
    captured = []

    class Loop:
        def __init__(self, **kwargs):
            captured.append(kwargs)

        async def run(self):
            return {"response": "OK"}

    async def nothing(*args):
        return None

    pipeline = AgenticChatPipeline(language="en")
    pipeline.binding = "openai_chatgpt_plan"
    monkeypatch.setattr(pipeline, "_prepare_deferred_tools", nothing)
    monkeypatch.setattr(pipeline, "_prepare_kb_manifests", nothing)
    monkeypatch.setattr(pipeline, "_exec_allowed", nothing)
    monkeypatch.setattr(
        pipeline, "_compose_enabled_tools", lambda context: ["brainstorm", *context.enabled_tools]
    )
    monkeypatch.setattr(
        pipeline,
        "_build_llm_tool_schemas",
        lambda names, context: [{"type": "function", "function": {"name": name}} for name in names],
    )
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: object())
    monkeypatch.setattr(agent_loop, "AgentLoop", Loop)
    context = UnifiedContext(
        active_capability="chat", enabled_tools=["web_search"] if requested else []
    )
    context.runtime.workspace = object()
    with request_scope(True, account_id="fixture"):
        await pipeline.run(context, None)
    # Regeneration may replay a previously saved tool list after the user disabled it.
    monkeypatch.setattr(interface_settings, "get_enabled_optional_tools", lambda: [])
    with request_scope(True, account_id="fixture"):
        await pipeline.run(context, None)
    assert not captured[-1]["tool_schemas"]
    assert captured[0]["enabled_tools"] == (["web_search"] if expected else [])
    assert captured[0]["tool_schemas"] == (
        [{"type": "function", "function": {"name": "web_search"}}] if expected else None
    )


def test_authorized_preview_pins_account_and_active_model(monkeypatch):
    from types import SimpleNamespace

    from deeptutor.api.routers import settings
    from deeptutor.services import config
    from deeptutor.services.chatgpt_plan_context import request_account_id, request_allowed
    from deeptutor.services.llm.provider_core.base import LLMResponse
    from deeptutor.services.settings import interface_settings

    monkeypatch.setattr(settings, "_require_desktop_plan", lambda request: None)
    monkeypatch.setattr(interface_settings, "get_enabled_optional_tools", lambda: ["web_search"])
    monkeypatch.setattr(
        config,
        "resolve_llm_runtime_config",
        lambda: SimpleNamespace(binding="openai_chatgpt_plan", model="fixture-plan"),
    )
    captured = []

    async def chat(self, messages, tools):
        assert request_allowed.get() and request_account_id.get() == "1" * 24
        assert self.default_model == "fixture-plan"
        assert tools == [{"type": "function", "function": {"name": "web_search"}}]
        captured.append(messages)
        return LLMResponse(
            content="A source. [Source 1](https://example.org)",
            provider_specific_fields={
                "citations": [{"title": "Source", "url": "https://example.org"}]
            },
        )

    monkeypatch.setattr(chatgpt_plan_provider.ChatGPTPlanProvider, "chat", chat)
    app = FastAPI()
    app.include_router(settings.router, prefix="/settings")
    client = TestClient(app)
    path = "/settings/providers/chatgpt-plan/search-preview"
    payload = {"account_id": "1" * 24, "query": "public facts"}
    result = client.post(path, json=payload)
    assert result.status_code == 200
    assert result.json()["citations"] == [{"title": "Source", "url": "https://example.org"}]
    assert captured[0][0]["content"].endswith("public facts")
    monkeypatch.setattr(interface_settings, "get_enabled_optional_tools", lambda: [])
    assert client.post(path, json=payload).status_code == 400
    assert len(captured) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("revoked", [True, False])
@pytest.mark.parametrize("vault_unwritable", [False, True])
async def test_failed_identity_revokes_issued_grant_or_retains_retry(
    tmp_path, monkeypatch, revoked, vault_unwritable
):
    from unittest.mock import AsyncMock

    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    session.pending = dict(
        host="127.0.0.1:12345",
        state="fixture",
        client_id="fixture-client",
        redirect_uri="http://127.0.0.1:12345/auth/callback",
        verifier="fixture",
        nonce="fixture",
        label=None,
    )
    monkeypatch.setattr(
        session,
        "_exchange",
        AsyncMock(
            return_value={
                "access_token": "fixture-access",
                "refresh_token": "fixture-refresh",
                "id_token": "fixture-id",
            }
        ),
    )
    monkeypatch.setattr(
        session, "_identity", AsyncMock(side_effect=chatgpt_plan.PlanError("invalid_identity"))
    )
    revoke = AsyncMock(return_value=revoked)
    monkeypatch.setattr(session, "_revoke", revoke)
    if vault_unwritable:
        from unittest.mock import Mock

        monkeypatch.setattr(session, "_save", Mock(side_effect=OSError("read-only vault")))
    assert await session.complete("127.0.0.1:12345", {"state": ["fixture"], "code": ["fixture"]})
    revoke.assert_awaited_once_with(
        "fixture-refresh", "fixture-client", token_type_hint="refresh_token"
    )
    assert not session.status()["connected"]
    assert not session.status()["pending"]
    if vault_unwritable:
        assert session.status()["error"] == "vault_unavailable"
        assert session._pending_cleanup is not None
        if not revoked:
            assert session.status()["accounts"][0]["revocation_pending"]
        monkeypatch.undo()
        revoke.return_value = True
        monkeypatch.setattr(session, "_revoke", revoke)
        await session.disconnect(session.status()["accounts"][0]["id"])
        assert session._pending_cleanup is None
        assert not session.status()["accounts"][0]["revocation_pending"]
        return
    if revoked:
        assert not session.status()["accounts"]
    else:
        assert session.status()["accounts"][0]["revocation_pending"]
        assert b"fixture-refresh" not in session.path.read_bytes()
        revoke.return_value = True
        await session.disconnect(session.status()["accounts"][0]["id"])
        assert not session.status()["accounts"][0]["revocation_pending"]


@pytest.mark.parametrize(
    "kind",
    [
        "reading_translation",
        "reading_vocabulary",
        "reading_quiz",
        "reading_guidance",
        "session_title",
        "chat_starters",
    ],
)
@pytest.mark.parametrize("authorized", [False, True])
def test_manual_task_requires_existing_desktop_authorization(monkeypatch, kind, authorized):
    from unittest.mock import Mock

    from deeptutor.services.chatgpt_plan_context import request_account_id, request_allowed
    from deeptutor.services.model_selection import tasks

    monkeypatch.setattr(tasks, "get_model_catalog_service", lambda: Mock(load=lambda: {}))
    with request_scope(authorized, account_id="fixture"):
        with tasks.task_llm_scope(tasks.TaskKind(kind)):
            expected = authorized and kind.startswith("reading_")
            assert request_allowed.get() is expected
            assert request_account_id.get() == ("fixture" if expected else None)
        assert request_allowed.get() is authorized


def test_only_authenticated_manual_reading_routes_enter_plan_scope(monkeypatch):
    from deeptutor.services.chatgpt_plan_context import request_account_id, request_allowed

    monkeypatch.setattr(chatgpt_plan_origin, "_session_token", b"fixture")
    monkeypatch.setattr(chatgpt_plan, "active_account_id", lambda: "fixture-account")
    app = FastAPI()
    app.add_middleware(chatgpt_plan_origin.DesktopOriginMiddleware, origin="http://127.0.0.1:18802")

    @app.post("/api/reading/materials/{material}/extensions/{extension}/actions/{action}")
    async def inspect_scope(material: str, extension: str, action: str):
        return {"allowed": request_allowed.get(), "account": request_account_id.get()}

    client = TestClient(app)
    path = "/api/reading/materials/fixture/extensions/translation/actions/translate_en"
    trusted = {"origin": "http://127.0.0.1:18802", "x-deeptutor-desktop-session": "fixture"}
    assert client.post(path, headers=trusted).json() == {
        "allowed": True,
        "account": "fixture-account",
    }
    assert client.post(path).json() == {"allowed": False, "account": None}
    assert not client.post(path, headers={**trusted, "origin": "https://example.test"}).json()[
        "allowed"
    ]
    assert not client.post(
        path.replace("translation/actions/translate_en", "custom/actions/run"), headers=trusted
    ).json()["allowed"]


@pytest.mark.asyncio
async def test_failed_reauthorization_save_revokes_both_grants(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock, Mock, call

    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    session._save(
        {
            "active": "fixture",
            "accounts": {
                "fixture": {
                    "client_id": "fixture",
                    "subject": "learner",
                    "credentials": {"refresh_token": "previous"},
                }
            },
        }
    )
    session.pending = dict(
        host="127.0.0.1:12345",
        state="fixture",
        client_id="fixture",
        redirect_uri="http://127.0.0.1:12345/auth/callback",
        verifier="fixture",
        nonce="fixture",
        label=None,
    )
    monkeypatch.setattr(
        session, "_exchange", AsyncMock(return_value={"refresh_token": "replacement"})
    )
    monkeypatch.setattr(session, "_identity", AsyncMock(return_value={"sub": "learner"}))
    monkeypatch.setattr(session, "_save", Mock(side_effect=OSError("read-only vault")))
    revoke = AsyncMock(return_value=True)
    monkeypatch.setattr(session, "_revoke", revoke)
    assert await session.complete("127.0.0.1:12345", {"state": ["fixture"], "code": ["fixture"]})
    assert revoke.await_args_list == [
        call("previous", "fixture", token_type_hint="refresh_token"),
        call("replacement", "fixture", token_type_hint="refresh_token"),
    ]
    assert session.error == "vault_unavailable"
    assert session.pending is None


def test_open_socket_rechecks_runtime_readiness(tmp_path, monkeypatch):
    ready = tmp_path / "ready"
    monkeypatch.setattr(chatgpt_plan_origin, "_ready_file", ready)
    scope = {chatgpt_plan_origin._SCOPE_KEY: True}
    ready.touch()
    assert chatgpt_plan_origin.is_desktop_frontend(scope)
    ready.unlink()
    assert not chatgpt_plan_origin.is_desktop_frontend(scope)


def test_plan_never_switches_search_provider(monkeypatch):
    from types import SimpleNamespace

    from deeptutor.runtime.agentic import chain_client
    from deeptutor.services.chatgpt_plan_context import BINDING

    template = SimpleNamespace(binding=BINDING)
    monkeypatch.setattr(chain_client, "build_openai_client", lambda config: config)
    monkeypatch.setattr(
        chain_client.failover, "declared_candidates", lambda _: pytest.fail("fallback")
    )
    assert chain_client.build_chain_client(template) is template


@pytest.mark.asyncio
async def test_rejected_refresh_remains_revocable(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    session = chatgpt_plan.PlanSession(tmp_path / "plan.enc", Fernet.generate_key().decode())
    session._save(
        dict(
            client_id="fixture",
            subject="account",
            pending_refresh=True,
            credentials=dict(
                access_token="expired",
                refresh_token="rotated",
                id_token="id",
                expires_at=0,
                scope=chatgpt_plan.USAGE_SCOPE,
            ),
        )
    )
    monkeypatch.setattr(session, "_identity", AsyncMock(return_value={"sub": "different"}))
    with pytest.raises(chatgpt_plan.PlanError, match="login_required"):
        await session.access_token()
    assert not session.status()["connected"]
    revoke = AsyncMock(return_value=True)
    monkeypatch.setattr(session, "_revoke", revoke)
    assert await session.disconnect()
    revoke.assert_awaited_once_with("rotated", "fixture", token_type_hint="refresh_token")
