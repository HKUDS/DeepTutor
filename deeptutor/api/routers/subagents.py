"""Subagent connections API.

Backs the "My Agents → connected agents" feature: detect which local agent CLIs
or configured remote backends are usable, connect one as a pointer KB the chat
composer can select, and configure the consult budget. Connections are
stored as ``type: subagent`` knowledge bases (per-user, via the KB manager), so
they ride the same selection/persistence path as the other connected KB types —
the subagent capability drives them live, nothing is indexed.

Local CLIs run on the host with the host user's credentials; remote backends
use deployment-wide server configuration. Detection is therefore machine-
global. Unavailable runtimes are not offered by the connection UI.
"""

from __future__ import annotations

import asyncio
import json
import logging
import unicodedata

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from deeptutor.api.routers.auth import require_admin
from deeptutor.multi_user.knowledge_access import account_kb_manager
from deeptutor.services.subagent import (
    detect_all,
    list_backend_kinds,
    load_subagent_settings,
    save_subagent_settings,
    settings_from_dict,
)

logger = logging.getLogger(__name__)
router = APIRouter()


class ConnectSubagentRequest(BaseModel):
    name: str
    agent_kind: str
    cwd: str = ""


class SubagentSettingsPayload(BaseModel):
    consult_budget: int | None = None
    backends: dict[str, dict] | None = Field(default=None)


class SubagentMessageRequest(BaseModel):
    chat_session_id: str = ""
    message: str


@router.get("/detect")
async def detect_subagents():
    """Report which local and remote agent backends are usable."""
    detections = await detect_all()
    return {"backends": [d.to_dict() for d in detections]}


@router.get("/backends/options")
async def backend_options():
    """Synced model + reasoning-effort options per backend (settings page sync)."""
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.subagent.models import list_backend_options

    if get_current_user().is_admin:
        options = await list_backend_options()
    else:
        options = await list_backend_options(include_account_catalogs=False)
    return {"backends": [o.to_dict() for o in options]}


@router.post("/backends/{kind}/sync", dependencies=[Depends(require_admin)])
async def sync_backend(kind: str):
    """Re-pull one backend's model catalog (the settings "sync" button).

    For Claude Code this scrapes its ``/model`` TUI live and caches the result;
    for Codex it re-reads the CLI-maintained cache.
    """
    from deeptutor.services.subagent import get_backend
    from deeptutor.services.subagent.models import sync_backend_options

    backend = get_backend(kind)
    if backend is None or not getattr(backend, "local_cli", True):
        # Only local CLIs have a model catalog to sync; partners run their own.
        raise HTTPException(status_code=400, detail=f"Unknown agent kind: {kind!r}")
    options = await sync_backend_options(kind)
    return options.to_dict()


@router.get("/connections")
async def list_connections():
    """List the current user's connected subagents."""
    from deeptutor.modules.catalog import require_module

    require_module("knowledge")
    from deeptutor.knowledge.kb_types import SUBAGENT_KB_TYPE

    manager = account_kb_manager()
    connections = []
    for name in manager.list_knowledge_bases():
        meta = manager.get_metadata(name)
        if not isinstance(meta, dict) or meta.get("type") != SUBAGENT_KB_TYPE:
            continue
        if meta.get("agent_kind") == "partner":
            continue
        connections.append(
            {
                "name": name,
                "agent_kind": meta.get("agent_kind", ""),
                "cwd": meta.get("cwd", ""),
                "partner_id": meta.get("partner_id", ""),
                "description": meta.get("description", ""),
                "created_at": meta.get("created_at"),
                "updated_at": meta.get("updated_at"),
            }
        )
    return {"connections": connections}


@router.post("/connections")
async def create_connection(payload: ConnectSubagentRequest):
    """Connect a local or remote subagent as a selectable KB."""
    name = (payload.name or "").strip()
    agent_kind = (payload.agent_kind or "").strip()
    if not name or not agent_kind:
        raise HTTPException(status_code=400, detail="Both name and agent_kind are required.")
    if agent_kind == "partner" or agent_kind not in list_backend_kinds():
        raise HTTPException(status_code=400, detail=f"Unknown agent kind: {agent_kind!r}")

    resolved_cwd = ""
    from deeptutor.services.subagent import get_backend

    backend = get_backend(agent_kind)
    raw_cwd = (payload.cwd or "").strip()
    if raw_cwd and backend is not None and getattr(backend, "local_cli", True):
        try:
            from deeptutor.services.rag.linked_kb import assert_path_allowed

            resolved_cwd = str(assert_path_allowed(raw_cwd))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    from deeptutor.modules.catalog import require_module

    require_module("knowledge")
    try:
        manager = account_kb_manager()
        entry = manager.register_subagent_connection(name, agent_kind, cwd=resolved_cwd)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Error connecting subagent: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "status": "connected",
        "name": entry.get("path") or name,
        "agent_kind": entry["agent_kind"],
        "cwd": entry["cwd"],
        "partner_id": entry.get("partner_id", ""),
    }


def _lookup_subagent_metadata(manager, name: str) -> tuple[str, dict] | None:
    """Resolve *name* (with NFC fallback) to ``(canonical_name, metadata)``."""
    from deeptutor.knowledge.kb_types import SUBAGENT_KB_TYPE

    meta = manager.get_metadata(name)
    if isinstance(meta, dict) and meta.get("type") == SUBAGENT_KB_TYPE:
        return str(meta.get("name") or name), meta
    normalized = unicodedata.normalize("NFC", name)
    if normalized != name:
        meta = manager.get_metadata(normalized)
        if isinstance(meta, dict) and meta.get("type") == SUBAGENT_KB_TYPE:
            return str(meta.get("name") or normalized), meta
    return None


@router.delete("/connections/{name}")
async def delete_connection(name: str):
    """Disconnect a subagent (removes the pointer KB; touches no files)."""
    from deeptutor.modules.catalog import require_module

    require_module("knowledge")
    from deeptutor.knowledge.kb_types import SUBAGENT_KB_TYPE

    manager = account_kb_manager()
    found = _lookup_subagent_metadata(manager, name)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No connected subagent named {name!r}.")
    canonical_name, meta = found
    try:
        deleted = await asyncio.to_thread(
            manager.delete_knowledge_base,
            canonical_name,
            confirm=True,
            expected_type=SUBAGENT_KB_TYPE,
            expected_connection_id=meta.get("connection_id"),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=404, detail=f"No connected subagent named {name!r}."
        ) from exc
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Error disconnecting subagent: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(
            status_code=409, detail=f"Failed to disconnect subagent {canonical_name!r}."
        )
    return {"status": "disconnected", "name": canonical_name}


def _ndjson(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


@router.post("/connections/{name}/message")
async def message_connection(name: str, payload: SubagentMessageRequest):
    """Send a message straight to a connected subagent and stream its run.

    This is the sidebar's "talk to the agent directly" path: it resumes the same
    live session DeepTutor consults (shared via the cross-turn registry, keyed by
    chat session + connection), so the agent keeps full context. Streams the
    native run as newline-delimited JSON, in the same channel shape the chat WS
    uses, so the sidebar transcript renders it identically.
    """
    message = (payload.message or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="A non-empty 'message' is required.")

    from deeptutor.modules.catalog import require_module

    require_module("knowledge")
    from deeptutor.services.subagent import get_backend
    from deeptutor.services.subagent.sessions import (
        connection_generation,
        get_session_for_connection,
        lifecycle_epoch,
        remember_session,
        session_key,
        session_lock,
    )

    manager = account_kb_manager()
    epoch_before = lifecycle_epoch()
    found = _lookup_subagent_metadata(manager, name)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No connected subagent named {name!r}.")
    canonical_name, meta = found
    connection_id = str(meta.get("connection_id") or "")
    expected_generation = connection_generation(canonical_name)
    # Re-read metadata only if a connection lifecycle change raced with lookup.
    if lifecycle_epoch() != epoch_before:
        confirmed = _lookup_subagent_metadata(manager, canonical_name)
        if confirmed is None:
            raise HTTPException(status_code=404, detail=f"No connected subagent named {name!r}.")
        _, meta2 = confirmed
        if (
            str(meta2.get("connection_id") or "") != connection_id
            or str(meta2.get("agent_kind") or "") != str(meta.get("agent_kind") or "")
            or str(meta2.get("cwd") or "") != str(meta.get("cwd") or "")
        ):
            raise HTTPException(status_code=404, detail=f"No connected subagent named {name!r}.")

    kind = str(meta.get("agent_kind") or "")
    cwd = str(meta.get("cwd") or "")
    partner_id = str(meta.get("partner_id") or "")
    backend = get_backend(kind)
    if backend is None:
        raise HTTPException(status_code=400, detail=f"Unknown agent kind: {kind!r}")

    config = load_subagent_settings().backend(kind)
    skey = session_key(payload.chat_session_id, canonical_name) if payload.chat_session_id else ""

    async def event_stream():
        queue: asyncio.Queue = asyncio.Queue()

        async def on_event(event) -> None:
            await queue.put(("event", event))

        async def run() -> None:
            try:
                async with session_lock(skey):
                    resume_id = get_session_for_connection(skey, connection_id) if skey else None
                    if connection_generation(canonical_name) != expected_generation:
                        await queue.put(
                            ("fail", f"Subagent connection {canonical_name!r} was disconnected.")
                        )
                        return
                    res = await backend.consult(
                        message,
                        on_event=on_event,
                        cwd=cwd or None,
                        session_id=resume_id,
                        config=config,
                        partner_id=partner_id or None,
                    )
                    persisted_session_id = ""
                    if res.session_id:
                        if skey:
                            persisted = remember_session(
                                skey,
                                res.session_id,
                                kind=kind,
                                cwd=cwd,
                                connection=canonical_name,
                                expected_generation=expected_generation,
                                connection_id=connection_id,
                            )
                            if persisted is not False:
                                persisted_session_id = res.session_id
                        elif connection_generation(canonical_name) == expected_generation:
                            persisted_session_id = res.session_id
                await queue.put(("done", (res, persisted_session_id)))
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("subagent message failed: %s", exc, exc_info=True)
                await queue.put(("fail", str(exc)))

        task = asyncio.create_task(run())
        try:
            # The user's own message heads the exchange.
            yield _ndjson({"channel": "user_question", "text": message})
            while True:
                kind_, item = await queue.get()
                if kind_ == "event":
                    line = {"channel": item.kind, "text": item.text}
                    merge_id = (item.meta or {}).get("merge_id")
                    if merge_id:
                        # Namespace away from the chat turn's consult merge ids.
                        line["merge_id"] = f"side:{merge_id}"
                    yield _ndjson(line)
                elif kind_ == "done":
                    res, persisted_session_id = item
                    yield _ndjson(
                        {
                            "done": True,
                            "success": res.success,
                            "session_id": persisted_session_id,
                        }
                    )
                    break
                else:  # fail
                    yield _ndjson({"channel": "error", "text": item})
                    yield _ndjson({"done": True, "success": False})
                    break
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@router.get("/settings")
async def get_settings():
    """Read the consult budget and per-backend run config."""
    return load_subagent_settings().to_dict()


@router.put("/settings", dependencies=[Depends(require_admin)])
async def update_settings(payload: SubagentSettingsPayload):
    """Update the subagent settings (admin-gated; deployment-wide)."""
    merged = load_subagent_settings().to_dict()
    if payload.consult_budget is not None:
        merged["consult_budget"] = payload.consult_budget
    if payload.backends is not None:
        # Merge per backend (and per field) so saving one backend's settings
        # never clobbers the other's or any unsent field.
        backends = dict(merged.get("backends") or {})
        for kind, cfg in payload.backends.items():
            backends[str(kind)] = {**(backends.get(str(kind)) or {}), **(cfg or {})}
        merged["backends"] = backends
    settings = settings_from_dict(merged)
    save_subagent_settings(settings)
    return settings.to_dict()


__all__ = ["router"]
