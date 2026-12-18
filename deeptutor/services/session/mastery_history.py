"""Resolve deleted mastery conversations as ordinary chats in their own workspace."""

from __future__ import annotations

import asyncio
from typing import Any

from deeptutor.modules.catalog import module_enabled


def _resolve(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from deeptutor.learning.storage import LearningStore

    if not LearningStore.default_db_path().exists() and not any(
        _remembered_path(row.get("preferences") or {}) for row in rows
    ):
        return rows
    store = LearningStore()
    ids = [str(row.get("session_id") or row["id"]) for row in rows]
    active, detached = store.conversation_paths(ids)
    exists: dict[str, bool] = {}
    results = []
    for row, session_id in zip(rows, ids, strict=True):
        preferences = row.get("preferences") or {}
        remembered = _remembered_path(preferences)
        former = detached.get(session_id) or preferences.get("former_mastery_path_id")
        if session_id not in active and session_id not in detached and remembered:
            if remembered not in exists:
                try:
                    exists[remembered] = store.exists(remembered)
                except ValueError:
                    exists[remembered] = True
            former = remembered if not exists[remembered] else None
        if (
            session_id not in active
            and former
            and preferences.get("workspace_mode")
            in (
                None,
                "",
                "mastery_path",
            )
        ):
            preferences = {
                **preferences,
                "former_mastery_path_id": former,
                "workspace_mode": "",
                "mastery_path_id": "",
                "mastery_session_mode": "",
            }
            if preferences.get("capability") == "mastery_path":
                preferences["capability"] = "chat"
            row = {**row, "preferences": preferences}
        results.append(row)
    return results


def _remembered_path(preferences: dict[str, Any]) -> str:
    path = preferences.get("mastery_path_id")
    if isinstance(path, str) and (
        preferences.get("workspace_mode") == "mastery_path"
        or preferences.get("capability") == "mastery_path"
    ):
        return path
    return ""


async def resolve_mastery_history(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows or not module_enabled("mastery"):
        return rows
    return await asyncio.to_thread(_resolve, rows)
