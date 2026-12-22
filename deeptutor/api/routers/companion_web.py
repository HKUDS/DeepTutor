"""Companion web surface (A5).

Frontend-callable, auth-gated endpoints for the personal learning companion.
The companion is a regular Partner underneath; this router exposes the four
web entry points the companion UI drives:

* ``POST /init``   — idempotent onboarding: create the user's companion once
  (bound to the requested or the user's active workspace) and report its state.
* ``PUT /persona`` — confirm / switch personality. The first confirmation also
  writes the one-visit greeting to ``companion:main`` (deduped by a stable id,
  so refresh / retry / rapid-click never duplicate).
* ``GET /history`` — read-only, bounded pagination over ``companion:main``
  (no creation; 404 when there is no companion).
* ``POST /chat``   — stream one on-demand turn as server-sent events, reusing
  A3 (``send_companion_message``) so the turn runs under the owner's context
  with the full learning context.

Only the authenticated current user may talk to (and own) a companion. The
service layer raises a machine-readable :class:`CompanionError` whose
``error_code`` drives the HTTP status (never matching message strings);
``UnknownPersonaError`` is 422, anything unexpected is 500 with no stack leak.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from deeptutor.core.stream import StreamEventType
from deeptutor.multi_user.context import get_current_user_or_none
from deeptutor.services.companion.companion_chat import send_companion_message
from deeptutor.services.companion.companion_http import (
    companion_detail,
    companion_response,
    confirm_persona,
)
from deeptutor.services.companion.identities import (
    CompanionError,
    get_companion,
    get_or_create_companion,
)
from deeptutor.services.companion.personas import (
    COMPANION_PERSONAS,
    SOUL_ORIGIN_TYPE,
    UnknownPersonaError,
)
from deeptutor.services.partners.interaction import session_store_for

logger = logging.getLogger(__name__)

router = APIRouter()

# Fixed single session the whole web surface shares (see companion_session).
COMPANION_SESSION_KEY = "companion:main"


class InitRequest(BaseModel):
    """The user's chosen workspace for the companion (optional: falls back to
    the user's active / general workspace via :func:`get_or_create_companion`
    ``_user_workspace_id``)."""

    workspace_id: str | None = Field(default=None, description="Workspace id")


class PersonaRequest(BaseModel):
    persona_id: str = Field(min_length=1, description="Persona id, e.g. classmate")


class ChatRequest(BaseModel):
    content: str = Field(min_length=1, description="Message to send")


def _companion_error(exc: CompanionError) -> HTTPException:
    status, detail = companion_response(exc)
    return HTTPException(status_code=status, detail=detail)


def _current_actor() -> Any:
    """The authenticated current user, or :class:`CompanionError` if none."""
    user = get_current_user_or_none()
    if user is None:
        raise CompanionError("no authenticated user", error_code="actor_missing")
    return user


# ── helpers ─────────────────────────────────────────────────────────────


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _companion_personas() -> list[dict[str, str]]:
    return [{"id": p.id, "name": p.name, "description": p.description} for p in COMPANION_PERSONAS]


# ── endpoints ───────────────────────────────────────────────────────────


@router.post("/init")
async def companion_init(payload: InitRequest, actor=Depends(_current_actor)):
    """Create the user's companion exactly once and report its state."""
    try:
        companion = get_or_create_companion(actor, workspace_id=payload.workspace_id)
    except CompanionError as exc:
        raise _companion_error(exc) from None
    return {
        "partner_id": companion.companion_id,
        "persona_id": companion.persona_id,
        "confirmed": bool(companion.config.soul_origin.get("type") == SOUL_ORIGIN_TYPE),
        "personas": _companion_personas(),
        "workspace_id": companion.config.workspace_id,
    }


@router.put("/persona")
async def companion_persona(
    payload: PersonaRequest,
    actor=Depends(_current_actor),
):
    """Confirm / switch the companion's personality. The first confirmation
    writes the one-visit greeting."""
    try:
        identity, greeting = await confirm_persona(actor, payload.persona_id)
    except (CompanionError, UnknownPersonaError) as exc:
        raise _companion_error(exc) from None
    return {
        "partner_id": identity.companion_id,
        "persona_id": identity.persona_id,
        "greeting_sent": greeting.sent,
    }


@router.get("/history")
async def companion_history(
    before: int | None = Query(default=None, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    actor=Depends(_current_actor),
):
    """Read-only, bounded pagination over ``companion:main``."""
    try:
        companion = get_companion(actor)
    except CompanionError as exc:
        raise _companion_error(exc) from None
    if companion is None:
        raise HTTPException(status_code=404, detail="No companion yet for this account.")
    store = session_store_for(companion.companion_id, actor)
    return store.messages_page(COMPANION_SESSION_KEY, before=before, limit=limit)


async def _companion_chat_stream(actor: Any, content: str) -> AsyncGenerator[str, None]:
    """SSE stream for one companion turn. Mirrors the partners HTTP chat
    stream (queue + 0.15 s poll + final ``content``/``done``/``error``
    frames) but drives the turn through A3 (``send_companion_message``) so the
    companion runs under the owner's context with the learning context."""
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    done = asyncio.Event()
    holder: dict[str, Any] = {}

    async def on_event(event: Any) -> None:
        if event.type == StreamEventType.THINKING and event.content:
            await queue.put({"event": "thinking", "payload": {"content": event.content}})

    async def run() -> None:
        try:
            reply = await send_companion_message(content, source="web", on_event=on_event)
            holder["content"] = reply.final
            holder["partner_id"] = reply.companion_id
        except Exception as exc:  # noqa: BLE001
            logger.exception("Companion chat failed")
            holder["error"] = companion_detail(exc)
        finally:
            done.set()

    task = asyncio.create_task(run())
    try:
        while not done.is_set():
            try:
                item = await asyncio.wait_for(queue.get(), timeout=0.15)
            except asyncio.TimeoutError:
                continue
            yield _sse(item["event"], item["payload"])
        while not queue.empty():
            item = queue.get_nowait()
            yield _sse(item["event"], item["payload"])
        if holder.get("error"):
            yield _sse("error", {"detail": holder["error"]})
            return
        yield _sse("content", {"content": holder.get("content", "")})
        yield _sse("done", {"partner_id": holder.get("partner_id", "")})
    finally:
        if not task.done():
            task.cancel()


@router.post("/chat")
async def companion_chat(payload: ChatRequest, actor=Depends(_current_actor)):
    """Stream one on-demand companion turn."""
    try:
        companion = get_companion(actor)
    except CompanionError as exc:
        raise _companion_error(exc) from None
    if companion is None:
        raise HTTPException(status_code=404, detail="No companion yet for this account.")
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Message content is required.")
    return StreamingResponse(
        _companion_chat_stream(actor, content),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
