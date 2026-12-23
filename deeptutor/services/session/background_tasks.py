"""Hidden background child sessions for long research, visualize, and quiz work."""

from __future__ import annotations

from typing import Any

BACKGROUND_SESSION_KIND = "background_task"
BACKGROUND_CAPABILITIES = frozenset({"deep_research", "visualize", "deep_question"})
MAX_RUNNING_CHILDREN = 3
RECENT_PARENT_TURNS = 8
RUNNING_STATUSES = frozenset({"queued", "running", "waiting_input"})


class BackgroundTaskLimitError(RuntimeError):
    """Raised when a parent already has three running background children."""


class BackgroundTaskRejected(RuntimeError):
    """Raised when a background start is not an explicit allowed action."""


def is_background_session(session: dict[str, Any] | None) -> bool:
    preferences = (session or {}).get("preferences") or {}
    return str(preferences.get("session_kind") or "") == BACKGROUND_SESSION_KIND


def _session_id(row: dict[str, Any]) -> str:
    return str(row.get("id") or row.get("session_id") or "")


async def list_child_sessions(store: Any, parent_session_id: str) -> list[dict[str, Any]]:
    """Return hidden background children for one parent conversation."""
    snapshot = getattr(store, "list_sessions", None)
    rows: list[dict[str, Any]] = []
    if callable(snapshot):
        # Ordinary listing hides children; scan a wide page and keep matches.
        listed = await store.list_sessions(limit=200, offset=0)
        rows.extend(listed)
    getter = getattr(store, "get_session", None)
    children: list[dict[str, Any]] = []
    seen: set[str] = set()
    # Prefer a dedicated store scan when the ordinary list already omitted children.
    scanner = getattr(store, "list_background_sessions", None)
    if callable(scanner):
        rows = await scanner(parent_session_id)
    for row in rows:
        prefs = row.get("preferences") or {}
        if str(prefs.get("parent_session_id") or "") != parent_session_id:
            continue
        if str(prefs.get("session_kind") or "") != BACKGROUND_SESSION_KIND:
            continue
        sid = _session_id(row)
        if not sid or sid in seen:
            continue
        seen.add(sid)
        if callable(getter):
            full = await getter(sid)
            children.append(full or row)
        else:
            children.append(row)
    return children


async def running_child_count(store: Any, parent_session_id: str) -> int:
    count = 0
    for child in await list_child_sessions(store, parent_session_id):
        status = str((child.get("preferences") or {}).get("status") or "")
        if status in RUNNING_STATUSES:
            count += 1
            continue
        active = await store.list_active_turns(_session_id(child))
        if active:
            count += 1
    return count


async def recent_parent_turns(store: Any, parent_session_id: str) -> list[dict[str, Any]]:
    messages = await store.get_messages(parent_session_id)
    visible = [
        {
            "role": item.get("role"),
            "content": item.get("content"),
            "capability": item.get("capability"),
        }
        for item in messages
        if item.get("role") in {"user", "assistant"}
    ]
    return visible[-(RECENT_PARENT_TURNS * 2) :]


async def build_inherited_snapshot(
    store: Any,
    parent: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    preferences = parent.get("preferences") or {}
    return {
        "workspace_id": payload.get("workspace_id") or preferences.get("workspace_id"),
        "knowledge_bases": list(
            payload.get("knowledge_bases") or preferences.get("knowledge_bases") or []
        ),
        "llm_selection": payload.get("llm_selection") or preferences.get("llm_selection"),
        "recent_turns": await recent_parent_turns(store, str(parent["id"])),
    }


async def create_background_child(
    store: Any,
    *,
    parent: dict[str, Any],
    capability: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    if capability not in BACKGROUND_CAPABILITIES:
        raise BackgroundTaskRejected(
            "Background work is only available for Deep Research, Visualize, and Quiz generation."
        )
    if is_background_session(parent):
        raise BackgroundTaskRejected("A background conversation cannot start another background task.")
    parent_id = str(parent["id"])
    if await running_child_count(store, parent_id) >= MAX_RUNNING_CHILDREN:
        raise BackgroundTaskLimitError(
            "This conversation already has 3 background tasks running."
        )
    snapshot = await build_inherited_snapshot(store, parent, payload)
    child = await store.create_session(title=f"{capability} background task")
    await store.update_session_preferences(
        child["id"],
        {
            "parent_session_id": parent_id,
            "session_kind": BACKGROUND_SESSION_KIND,
            "capability": capability,
            "inherited_snapshot": snapshot,
            "status": "queued",
            "workspace_id": snapshot.get("workspace_id"),
            "knowledge_bases": snapshot.get("knowledge_bases") or [],
            "llm_selection": snapshot.get("llm_selection"),
        },
    )
    for turn in snapshot.get("recent_turns") or []:
        role = str(turn.get("role") or "")
        if role not in {"user", "assistant"}:
            continue
        await store.add_message(
            child["id"],
            role,
            str(turn.get("content") or ""),
            capability=str(turn.get("capability") or ""),
        )
    refreshed = await store.get_session(child["id"])
    return refreshed or child


async def mark_child_status(store: Any, session_id: str, status: str) -> None:
    await store.update_session_preferences(session_id, {"status": status}, touch=False)


async def write_result_card(
    store: Any,
    *,
    parent_session_id: str,
    child_session_id: str,
    capability: str,
    status: str,
    summary: str,
) -> None:
    """Append a result card to the parent without taking the parent turn lease."""
    await store.add_message(
        parent_session_id,
        "assistant",
        summary,
        capability=capability,
        metadata={
            "background_task_result": {
                "session_id": child_session_id,
                "capability": capability,
                "status": status,
                "summary": summary,
            }
        },
    )


async def start_background_child_turn(
    runtime: Any,
    *,
    parent: dict[str, Any],
    capability: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    child = await create_background_child(
        runtime.store, parent=parent, capability=capability, payload=payload
    )
    child_payload = {
        "content": payload.get("content") or "",
        "session_id": child["id"],
        "capability": capability,
        "tools": list(payload.get("tools") or []),
        "knowledge_bases": list(
            (child.get("preferences") or {}).get("knowledge_bases")
            or payload.get("knowledge_bases")
            or []
        ),
        "language": payload.get("language") or "en",
        "config": dict(payload.get("config") or {}),
        "llm_selection": payload.get("llm_selection"),
        "workspace_id": (child.get("preferences") or {}).get("workspace_id"),
        "capability_once": True,
        "background_task": False,
    }
    if capability == "deep_research":
        config = dict(child_payload["config"])
        config.setdefault("mode", "report")
        config.setdefault("depth", "standard")
        child_payload["config"] = config
    _session, turn = await runtime.start_turn(child_payload)
    await mark_child_status(runtime.store, child["id"], "running")
    return {
        "session_id": child["id"],
        "turn_id": turn["id"],
        "capability": capability,
        "status": "running",
        "parent_session_id": parent["id"],
    }


async def cancel_background_children(runtime: Any, parent_session_id: str) -> None:
    for child in await list_child_sessions(runtime.store, parent_session_id):
        child_id = _session_id(child)
        for turn in await runtime.store.list_active_turns(child_id):
            cancel = getattr(runtime, "cancel_turn", None)
            if callable(cancel):
                await cancel(turn["id"])
        await mark_child_status(runtime.store, child_id, "cancelled")
