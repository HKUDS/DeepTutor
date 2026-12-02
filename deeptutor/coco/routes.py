"""CoCo progress endpoints.

``router`` is mounted under ``/api/reading/coco`` with learning auth, so a
learner with the reading surface reads her own progress. ``admin_router`` is
mounted under ``/api/coco/admin`` with admin auth: the parent's view of every
learner account, with the wrong answers and the questions asked.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from deeptutor.coco.progress import LearnerDatabases, build_progress
from deeptutor.multi_user.identity import get_user_by_id, list_user_info
from deeptutor.multi_user.paths import (
    get_current_path_service,
    get_path_service_for_scope,
    scope_for_user,
)

logger = logging.getLogger(__name__)
router = APIRouter()
admin_router = APIRouter()

LEARNER_PRESET = "learner"


async def _report(
    databases: LearnerDatabases, *, detail: bool, timezone: str | None
) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            build_progress, databases, detail=detail, timezone=timezone, now=time.time()
        )
    except sqlite3.Error as exc:
        # A database busy with a write (or mid-migration): ask the page to retry.
        logger.warning("CoCo progress unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Progress is temporarily unavailable") from exc


@router.get("/progress")
async def my_progress(timezone: str | None = Query(default=None, max_length=64)) -> dict[str, Any]:
    databases = LearnerDatabases.from_path_service(get_current_path_service())
    return await _report(databases, detail=False, timezone=timezone)


@admin_router.get("/learners")
async def learners() -> dict[str, Any]:
    rows = [
        {"user_id": user["id"], "username": user["username"]}
        for user in list_user_info()
        if user["preset"] == LEARNER_PRESET and user["role"] != "admin" and not user["disabled"]
    ]
    return {"learners": rows}


@admin_router.get("/learners/{user_id}/progress")
async def learner_progress(
    user_id: str, timezone: str | None = Query(default=None, max_length=64)
) -> dict[str, Any]:
    found = get_user_by_id(user_id)
    if found is None or str(found[1].get("role") or "user") == "admin":
        raise HTTPException(status_code=404, detail="Learner not found")
    paths = get_path_service_for_scope(scope_for_user(user_id, is_admin=False))
    databases = LearnerDatabases.from_path_service(paths)
    report = await _report(databases, detail=True, timezone=timezone)
    return {"user_id": user_id, "username": found[0], **report}
