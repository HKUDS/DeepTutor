"""Hidden background child sessions for long research, visualize, and quiz work."""

from __future__ import annotations

import asyncio
import re
from typing import Any

BACKGROUND_SESSION_KIND = "background_task"
_ZH_DIGIT_MAP = {
    "一": 1,
    "二": 2,
    "两": 2,
    "兩": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
_QUIZ_COUNT_PATTERNS = (
    re.compile(r"\b(\d{1,2})\s*(?:-\s*)?(?:quiz\s+)?(?:questions?|preguntas?)\b", re.IGNORECASE),
    re.compile(r"(\d{1,2})\s*(?:道|题|題|問|问|문제)"),
    re.compile(r"([一二两兩三四五六七八九十])\s*(?:道|题|題|問|问)"),
)


def extract_requested_question_count(content: str) -> int | None:
    """Parse an explicit requested quiz count (clamped 1..20) from a user prompt."""
    text = str(content or "").strip()
    if not text:
        return None
    for pattern in _QUIZ_COUNT_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        raw = match.group(1)
        count = int(raw) if raw.isdigit() else _ZH_DIGIT_MAP.get(raw)
        if count is not None and 1 <= count <= 20:
            return count
    return None


BACKGROUND_CAPABILITIES = frozenset(
    {
        "deep_research",
        "visualize",
        "deep_question",
        "video_lesson",
        "math_animator",
        "audio_overview",
    }
)
MAX_RUNNING_CHILDREN = 3
RECENT_PARENT_TURNS = 8
RUNNING_STATUSES = frozenset({"queued", "running", "waiting_input"})
BACKGROUND_ONLY_MODES_FALLBACK = (
    "Background work is only available for Research, Visualize, Quiz, "
    "Video Lesson, Math Animator, and Audio Overview."
)
_PARENT_LOCKS: dict[str, asyncio.Lock] = {}


def _parent_lock(parent_id: str) -> asyncio.Lock:
    lock = _PARENT_LOCKS.get(parent_id)
    if lock is None:
        lock = asyncio.Lock()
        _PARENT_LOCKS[parent_id] = lock
    return lock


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
        "language": payload.get("language") or preferences.get("language") or "en",
        "tools": list(payload.get("tools") or preferences.get("tools") or []),
        "recent_turns": await recent_parent_turns(store, str(parent["id"])),
    }


async def create_background_child(
    store: Any,
    *,
    parent: dict[str, Any],
    capability: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    language = str(
        payload.get("language") or (parent.get("preferences") or {}).get("language") or "en"
    )
    from deeptutor.services.i18n import t

    if capability not in BACKGROUND_CAPABILITIES:
        raise BackgroundTaskRejected(
            t(
                "background.only_modes",
                BACKGROUND_ONLY_MODES_FALLBACK,
                language=language,
            )
        )
    if is_background_session(parent):
        raise BackgroundTaskRejected(
            t(
                "background.nested_forbidden",
                "A background conversation cannot start another background task.",
                language=language,
            )
        )
    parent_id = str(parent["id"])
    if await running_child_count(store, parent_id) >= MAX_RUNNING_CHILDREN:
        raise BackgroundTaskLimitError(
            t(
                "background.limit_reached",
                "This conversation already has {limit} background tasks running.",
                language=language,
                limit=MAX_RUNNING_CHILDREN,
            )
        )
    snapshot = await build_inherited_snapshot(store, parent, payload)
    language = str(snapshot.get("language") or language or "en")
    display_name = t(f"capability.{capability}", capability, language=language)
    prompt_snippet = " ".join(str(payload.get("content") or "").split())[:48]
    title = prompt_snippet or t(
        "background.title",
        "{name} background task",
        language=language,
        name=display_name,
    )
    child = await store.create_session(title=title)
    await store.update_session_preferences(
        child["id"],
        {
            "parent_session_id": parent_id,
            "session_kind": BACKGROUND_SESSION_KIND,
            "capability": capability,
            "inherited_snapshot": snapshot,
            "status": "queued",
            "prompt": str(payload.get("content") or ""),
            "stage": None,
            "error": None,
            "turn_id": None,
            "artifact_ref": None,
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


async def update_child_fields(store: Any, session_id: str, **fields: Any) -> None:
    payload = {
        key: value
        for key, value in fields.items()
        if value is not None or key in {"stage", "error", "artifact_ref"}
    }
    if payload:
        await store.update_session_preferences(session_id, payload, touch=False)


def task_from_child(child: dict[str, Any]) -> dict[str, Any]:
    prefs = child.get("preferences") or {}
    session_id = _session_id(child)
    created_at = child.get("created_at")
    updated_at = child.get("updated_at")
    return {
        "session_id": session_id,
        "parent_session_id": str(prefs.get("parent_session_id") or ""),
        "session_kind": BACKGROUND_SESSION_KIND,
        "capability": str(prefs.get("capability") or "chat"),
        "turn_id": prefs.get("turn_id"),
        "prompt": str(prefs.get("prompt") or ""),
        "stage": prefs.get("stage"),
        "error": prefs.get("error"),
        "inherited_snapshot": prefs.get("inherited_snapshot") or {},
        "status": str(prefs.get("status") or "queued"),
        "summary": prefs.get("summary"),
        "artifact_ref": prefs.get("artifact_ref"),
        "created_at": float(created_at) if created_at is not None else None,
        "updated_at": float(updated_at) if updated_at is not None else None,
    }


async def build_parallel_task_overview(store: Any, parent_session_id: str) -> dict[str, Any]:
    children = await list_child_sessions(store, parent_session_id)
    tasks: list[dict[str, Any]] = []
    for child in children:
        task = task_from_child(child)
        turn_id = task.get("turn_id")
        if (
            task["status"] in RUNNING_STATUSES
            and isinstance(turn_id, str)
            and turn_id
            and hasattr(store, "get_turn")
        ):
            try:
                turn_row = await store.get_turn(turn_id)
            except Exception:
                turn_row = None
            if turn_row is None:
                task["status"] = "failed"
                task["stage"] = None
                if not task.get("error"):
                    task["error"] = "Server shutdown interrupted this turn"
                await update_child_fields(
                    store,
                    task["session_id"],
                    status="failed",
                    stage=None,
                    error=task["error"],
                )
            else:
                import time

                durable_status = str(turn_row.get("status") or "")
                turn_updated = float(turn_row.get("updated_at") or task.get("updated_at") or 0)
                is_orphaned_stale = (
                    durable_status in RUNNING_STATUSES
                    and turn_updated > 0
                    and (time.time() - turn_updated) > 6 * 3600
                )
                if durable_status in {"completed", "failed", "cancelled"} or is_orphaned_stale:
                    resolved_status = "failed" if is_orphaned_stale else durable_status
                    task["status"] = resolved_status
                    task["stage"] = None
                    if resolved_status == "failed" and not task.get("error"):
                        task["error"] = (
                            "Server shutdown interrupted this turn"
                            if is_orphaned_stale
                            else (str(turn_row.get("error") or "") or None)
                        )
                    await update_child_fields(
                        store,
                        task["session_id"],
                        status=resolved_status,
                        stage=None,
                        error=task.get("error"),
                    )
        tasks.append(task)
    tasks.sort(
        key=lambda item: (
            float(item.get("updated_at") or item.get("created_at") or 0),
            str(item.get("session_id") or ""),
        ),
        reverse=True,
    )
    active_count = sum(1 for task in tasks if task["status"] in RUNNING_STATUSES)
    return {
        "parent_session_id": parent_session_id,
        "active_count": active_count,
        "limit": MAX_RUNNING_CHILDREN,
        "tasks": tasks,
    }


async def require_owned_child(
    store: Any, parent_session_id: str, child_session_id: str
) -> dict[str, Any]:
    child = await store.get_session(child_session_id)
    prefs = (child or {}).get("preferences") or {}
    if (
        child is None
        or str(prefs.get("parent_session_id") or "") != parent_session_id
        or str(prefs.get("session_kind") or "") != BACKGROUND_SESSION_KIND
    ):
        raise KeyError(child_session_id)
    return child


async def write_result_card(
    store: Any,
    *,
    parent_session_id: str,
    child_session_id: str,
    capability: str,
    status: str,
    summary: str,
    error: str | None = None,
    artifact_ref: dict[str, Any] | None = None,
) -> None:
    """Append a result card to the parent without taking the parent turn lease."""
    ref = artifact_ref or {"session_id": child_session_id, "kind": "background_task"}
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
                "error": error,
                "artifact_ref": ref,
                "system_event": True,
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
    parent_id = str(parent["id"])
    async with _parent_lock(parent_id):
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
            "config": (
                {
                    key: value
                    for key, value in dict(payload.get("config") or {}).items()
                    if key in {"mode", "depth"}
                }
                if capability == "deep_research"
                else dict(payload.get("config") or {})
            ),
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
        elif capability == "deep_question":
            config = dict(child_payload["config"])
            if "num_questions" not in config:
                requested_count = extract_requested_question_count(
                    str(payload.get("content") or "")
                )
                if requested_count is not None:
                    config["num_questions"] = requested_count
            child_payload["config"] = config
        _session, turn = await runtime.start_turn(child_payload)
        await update_child_fields(
            runtime.store,
            child["id"],
            status="running",
            turn_id=turn["id"],
            prompt=str(payload.get("content") or ""),
            stage="running",
            error=None,
        )
    return {
        "session_id": child["id"],
        "turn_id": turn["id"],
        "capability": capability,
        "status": "running",
        "prompt": str(payload.get("content") or ""),
        "parent_session_id": parent["id"],
    }


async def _cancel_turn(runtime: Any, turn_id: str) -> None:
    cancel_and_wait = getattr(runtime, "cancel_turn_and_wait", None)
    if callable(cancel_and_wait):
        await cancel_and_wait(turn_id)
        return
    cancel = getattr(runtime, "cancel_turn", None)
    if callable(cancel):
        await cancel(turn_id)


async def cancel_background_child(
    runtime: Any, parent_session_id: str, child_session_id: str
) -> dict[str, Any]:
    child = await require_owned_child(runtime.store, parent_session_id, child_session_id)
    for turn in await runtime.store.list_active_turns(child_session_id):
        await _cancel_turn(runtime, turn["id"])
    await update_child_fields(
        runtime.store,
        child_session_id,
        status="cancelled",
        stage="cancelled",
    )
    refreshed = await runtime.store.get_session(child_session_id)
    return task_from_child(refreshed or child)


async def retry_background_child(
    runtime: Any, parent_session_id: str, child_session_id: str
) -> dict[str, Any]:
    async with _parent_lock(parent_session_id):
        child = await require_owned_child(runtime.store, parent_session_id, child_session_id)
        prefs = child.get("preferences") or {}
        status = str(prefs.get("status") or "")
        snapshot = prefs.get("inherited_snapshot") or {}
        language = str(snapshot.get("language") or prefs.get("language") or "en")
        from deeptutor.services.i18n import t

        if status in RUNNING_STATUSES:
            raise BackgroundTaskRejected(
                t(
                    "background.already_running",
                    "This background task is already running.",
                    language=language,
                )
            )
        if await running_child_count(runtime.store, parent_session_id) >= MAX_RUNNING_CHILDREN:
            raise BackgroundTaskLimitError(
                t(
                    "background.limit_reached",
                    "This conversation already has {limit} background tasks running.",
                    language=language,
                    limit=MAX_RUNNING_CHILDREN,
                )
            )
        parent = await runtime.store.get_session(parent_session_id)
        if parent is not None:
            snapshot = await build_inherited_snapshot(
                runtime.store,
                parent,
                {
                    "tools": list(snapshot.get("tools") or []),
                    "knowledge_bases": list(snapshot.get("knowledge_bases") or []),
                    "language": str(snapshot.get("language") or language),
                    "llm_selection": snapshot.get("llm_selection"),
                },
            )
            language = str(snapshot.get("language") or language)
        capability = str(prefs.get("capability") or "")
        payload = {
            "content": str(prefs.get("prompt") or ""),
            "session_id": child_session_id,
            "capability": capability,
            "tools": list(snapshot.get("tools") or []),
            "knowledge_bases": list(snapshot.get("knowledge_bases") or []),
            "language": str(snapshot.get("language") or "en"),
            "config": {"mode": "report", "depth": "standard"}
            if capability == "deep_research"
            else {},
            "llm_selection": snapshot.get("llm_selection"),
            "workspace_id": snapshot.get("workspace_id"),
            "capability_once": True,
            "background_task": False,
        }
        _session, turn = await runtime.start_turn(payload)
        await update_child_fields(
            runtime.store,
            child_session_id,
            status="running",
            turn_id=turn["id"],
            stage="running",
            error=None,
            inherited_snapshot=snapshot,
            workspace_id=snapshot.get("workspace_id"),
            knowledge_bases=snapshot.get("knowledge_bases") or [],
            llm_selection=snapshot.get("llm_selection"),
        )
    return {
        "session_id": child_session_id,
        "turn_id": turn["id"],
        "capability": capability,
        "status": "running",
        "prompt": payload["content"],
        "parent_session_id": parent_session_id,
    }


async def cancel_background_children(runtime: Any, parent_session_id: str) -> None:
    for child in await list_child_sessions(runtime.store, parent_session_id):
        child_id = _session_id(child)
        for turn in await runtime.store.list_active_turns(child_id):
            await _cancel_turn(runtime, turn["id"])
        await mark_child_status(runtime.store, child_id, "cancelled")
