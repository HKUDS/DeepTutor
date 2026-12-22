"""Router endpoint tests for the companion web surface (A5).

Endpoints are exercised directly (``actor`` is passed explicitly, bypassing
FastAPI's ``Depends`` injection) with the service layer monkeypatched, so the
tests pin the HTTP logic: request handling, ``error_code`` -> status mapping,
response shapes, and the SSE event ordering for chat.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
import pytest

from deeptutor.api.routers.companion_web import (
    _companion_chat_stream,
    companion_chat,
    companion_history,
    companion_init,
    companion_persona,
)
from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.multi_user.context import CurrentUser
from deeptutor.multi_user.models import UserScope
from deeptutor.services.companion.companion_chat import CompanionTurnReply
from deeptutor.services.companion.companion_http import GreetingResult
from deeptutor.services.companion.identities import CompanionError

_H = "deeptutor.api.routers.companion_web"


def _actor() -> CurrentUser:
    return CurrentUser(
        id="u-1",
        username="alice",
        role="user",
        scope=UserScope(kind="user", user_id="u-1", root=Path("/tmp/u-1")),
    )


def _identity(confirmed: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        partner_id="comp-u-1",
        companion_id="comp-u-1",
        persona_id="classmate",
        config=SimpleNamespace(
            soul_origin={"type": "companion", "id": "classmate"} if confirmed else {},
            workspace_id="ws-1",
        ),
    )


def _run(coro):
    return asyncio.run(coro)


class _FakeStore:
    def __init__(self, page=None):
        self.page = page or {"messages": [], "next_before": None, "start": 0, "total": 0}
        self.calls = []

    def messages_page(self, key, before=None, limit=None):
        self.calls.append((key, before, limit))
        return self.page


# ── init ──────────────────────────────────────────────────────────────


def test_init_returns_companion_state(monkeypatch) -> None:
    monkeypatch.setattr(
        f"{_H}.get_or_create_companion",
        lambda actor, workspace_id=None: _identity(confirmed=False),
    )
    resp = _run(companion_init(payload=SimpleNamespace(workspace_id="ws-9"), actor=_actor()))
    assert resp["partner_id"] == "comp-u-1"
    assert resp["persona_id"] == "classmate"
    assert resp["confirmed"] is False
    assert resp["workspace_id"] == "ws-1"
    assert {p["id"] for p in resp["personas"]} == {"classmate", "senior", "sharp"}


def test_init_confirmed_shape(monkeypatch) -> None:
    monkeypatch.setattr(
        f"{_H}.get_or_create_companion", lambda actor, workspace_id=None: _identity()
    )
    resp = _run(companion_init(payload=SimpleNamespace(workspace_id=None), actor=_actor()))
    assert resp["confirmed"] is True
    assert len(resp["personas"]) == 3


@pytest.mark.parametrize(
    "code,status",
    [("companion_not_found", 404), ("create_lock_timeout", 503), ("actor_mismatch", 403)],
)
def test_init_maps_error_code(monkeypatch, code: str, status: int) -> None:
    def _raise(*_a, **_kw):
        raise CompanionError("boom", error_code=code)

    monkeypatch.setattr(f"{_H}.get_or_create_companion", _raise)
    with pytest.raises(HTTPException) as exc:
        _run(companion_init(payload=SimpleNamespace(workspace_id=None), actor=_actor()))
    assert exc.value.status_code == status


# ── persona ───────────────────────────────────────────────────────────


def test_persona_confirms_and_reports_greeting(monkeypatch) -> None:
    async def _confirm(*_a, **_kw):
        return _identity(confirmed=True), GreetingResult("comp-u-1", True, "sent")

    monkeypatch.setattr(f"{_H}.confirm_persona", _confirm)
    resp = _run(companion_persona(payload=SimpleNamespace(persona_id="senior"), actor=_actor()))
    assert resp["partner_id"] == "comp-u-1"
    assert resp["greeting_sent"] is True


def test_persona_reconfirm_does_not_resend_greeting(monkeypatch) -> None:
    async def _confirm(*_a, **_kw):
        return _identity(confirmed=True), GreetingResult("comp-u-1", False, "already_sent")

    monkeypatch.setattr(f"{_H}.confirm_persona", _confirm)
    resp = _run(companion_persona(payload=SimpleNamespace(persona_id="classmate"), actor=_actor()))
    assert resp["greeting_sent"] is False


def test_persona_unknown_persona_422(monkeypatch) -> None:
    from deeptutor.services.companion.personas import UnknownPersonaError

    def _raise(*_a, **_kw):
        raise UnknownPersonaError("nope")

    monkeypatch.setattr(f"{_H}.confirm_persona", _raise)
    with pytest.raises(HTTPException) as exc:
        _run(companion_persona(payload=SimpleNamespace(persona_id="x"), actor=_actor()))
    assert exc.value.status_code == 422


# ── history ───────────────────────────────────────────────────────────


def test_history_paginates(monkeypatch) -> None:
    page = {
        "messages": [{"role": "user", "content": "hi"}],
        "next_before": 5,
        "start": 0,
        "total": 12,
    }
    store = _FakeStore(page=page)
    monkeypatch.setattr(f"{_H}.get_companion", lambda a: _identity())
    monkeypatch.setattr(f"{_H}.session_store_for", lambda pid, actor: store)
    resp = _run(companion_history(before=0, limit=5, actor=_actor()))
    assert resp == page
    assert store.calls == [("companion:main", 0, 5)]


def test_history_missing_404(monkeypatch) -> None:
    monkeypatch.setattr(f"{_H}.get_companion", lambda a: None)
    with pytest.raises(HTTPException) as exc:
        _run(companion_history(before=None, limit=10, actor=_actor()))
    assert exc.value.status_code == 404


def test_history_unresolvable_workspace_500(monkeypatch) -> None:
    def _raise(*_a, **_kw):
        raise CompanionError("boom", error_code="workspace_unresolvable")

    monkeypatch.setattr(f"{_H}.get_companion", _raise)
    with pytest.raises(HTTPException) as exc:
        _run(companion_history(before=None, limit=10, actor=_actor()))
    assert exc.value.status_code == 500


# ── chat (SSE) ────────────────────────────────────────────────────────


def _collect(gen):
    async def _gather():
        out = []
        async for chunk in gen:
            out.append(chunk if isinstance(chunk, bytes) else str(chunk))
        return out

    return asyncio.run(_gather())


def test_chat_stream_emits_thinking_content_done(monkeypatch) -> None:
    reply = CompanionTurnReply(
        companion_id="comp-u-1", owner_id="u-1", session_key="companion:main", final="Let's start."
    )

    async def _fake_send(content, *, source, on_event=None, **_kw):
        if on_event:
            await on_event(StreamEvent(type=StreamEventType.THINKING, content="hmm..."))
        return reply

    monkeypatch.setattr(f"{_H}.get_companion", lambda a: _identity())
    monkeypatch.setattr(f"{_H}.send_companion_message", _fake_send)
    body = "".join(_collect(_companion_chat_stream(_actor(), "hello")))
    assert "event: thinking" in body
    assert "hmm..." in body
    assert "event: content" in body
    assert "Let's start." in body
    assert "event: done" in body
    assert '"partner_id": "comp-u-1"' in body


def test_chat_stream_error_event(monkeypatch, caplog) -> None:
    async def _fake_send(*_a, **_kw):
        raise RuntimeError("model exploded")

    monkeypatch.setattr(f"{_H}.get_companion", lambda a: _identity())
    monkeypatch.setattr(f"{_H}.send_companion_message", _fake_send)
    body = "".join(_collect(_companion_chat_stream(_actor(), "hi")))
    assert "event: error" in body
    assert "model exploded" not in body
    assert "Something went wrong. Please try again." in body
    assert "model exploded" in caplog.text
    assert "event: done" not in body


def test_chat_empty_content_400(monkeypatch) -> None:
    monkeypatch.setattr(f"{_H}.get_companion", lambda a: _identity())
    with pytest.raises(HTTPException) as exc:
        _run(companion_chat(payload=SimpleNamespace(content="   "), actor=_actor()))
    assert exc.value.status_code == 400


def test_chat_no_companion_404(monkeypatch) -> None:
    monkeypatch.setattr(f"{_H}.get_companion", lambda a: None)
    with pytest.raises(HTTPException) as exc:
        _run(companion_chat(payload=SimpleNamespace(content="hi"), actor=_actor()))
    assert exc.value.status_code == 404


def test_chat_endpoint_returns_streaming_response(monkeypatch) -> None:
    monkeypatch.setattr(f"{_H}.get_companion", lambda a: _identity())
    result = _run(companion_chat(payload=SimpleNamespace(content="hi"), actor=_actor()))
    assert isinstance(result, StreamingResponse)
    assert result.media_type == "text/event-stream"
