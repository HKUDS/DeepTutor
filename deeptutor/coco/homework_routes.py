"""Homework endpoints.

``learner_router`` (under ``/api/reading/coco``, learning auth) — her own:

* ``GET /homework``: what to do now, with progress and the questions left.
* ``GET /lessons``: every lesson in her bank, for 「按讲练习」.
* ``GET /lessons/questions?tag=&mode=&limit=``: question ids to practise.

``admin_router`` (under ``/api/coco/admin``, admin auth) — the parent's:

* ``GET /learners/{id}/homework``: assigned homework and her lessons.
* ``POST /learners/{id}/homework``: assign one lesson.
* ``DELETE /learners/{id}/homework/{hid}``: take it back.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
import logging
import sqlite3
import time
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from deeptutor.coco.accounts import learner_databases
from deeptutor.coco.homework import (
    MAX_LIMIT,
    TAG_CHARS,
    HomeworkStore,
    for_learner,
    homework_json,
    lessons,
    pick,
)
from deeptutor.coco.progress import LearnerDatabases, read_practice, zone_of
from deeptutor.multi_user.paths import get_current_path_service

logger = logging.getLogger(__name__)
learner_router = APIRouter()
admin_router = APIRouter()

Timezone = Query(default=None, max_length=64)
ModeQuery = Literal["new", "wrong", "all"]


class AssignRequest(BaseModel):
    tag: str = Field(min_length=1, max_length=TAG_CHARS)
    mode: ModeQuery = "all"
    limit: int = Field(default=0, ge=0, le=MAX_LIMIT)
    due: date | None = None


def _store(databases: LearnerDatabases) -> HomeworkStore:
    if databases.coco is None:
        raise HTTPException(status_code=404, detail="Learner not found")
    return HomeworkStore(databases.coco)


def _learner(user_id: str) -> LearnerDatabases:
    found = learner_databases(user_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Learner not found")
    return found[1]


async def _run(work, *args):  # type: ignore[no-untyped-def]
    try:
        return await asyncio.to_thread(work, *args)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sqlite3.Error as exc:
        logger.warning("CoCo homework data unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Temporarily unavailable") from exc


def _lessons(databases: LearnerDatabases) -> list[dict[str, Any]]:
    return [lesson.__dict__ for lesson in lessons(read_practice(databases.chat))]


def _mine() -> LearnerDatabases:
    return LearnerDatabases.from_path_service(get_current_path_service())


# -- learner --------------------------------------------------------------
@learner_router.get("/homework")
async def my_homework(timezone: str | None = Timezone) -> dict[str, Any]:
    databases = _mine()
    store = _store(databases)

    def work() -> list[dict[str, Any]]:
        return for_learner(store, read_practice(databases.chat), zone_of(timezone), time.time())

    return {"homework": await _run(work)}


@learner_router.get("/lessons")
async def my_lessons() -> dict[str, Any]:
    return {"lessons": await _run(_lessons, _mine())}


@learner_router.get("/lessons/questions")
async def lesson_questions(
    tag: str = Query(min_length=1, max_length=TAG_CHARS),
    mode: ModeQuery = "all",
    limit: int = Query(default=20, ge=0, le=MAX_LIMIT),
) -> dict[str, Any]:
    databases = _mine()

    def work() -> list[int]:
        return list(pick(read_practice(databases.chat), tag, mode, limit))

    return {"ids": await _run(work)}


# -- parent ---------------------------------------------------------------
@admin_router.get("/learners/{user_id}/homework")
async def learner_homework(user_id: str, timezone: str | None = Timezone) -> dict[str, Any]:
    databases = _learner(user_id)
    store = _store(databases)

    def work() -> dict[str, Any]:
        entries = read_practice(databases.chat)
        today = datetime.now(zone_of(timezone)).date()
        return {
            "homework": [homework_json(h, entries, today) for h in reversed(store.active())],
            "lessons": [lesson.__dict__ for lesson in lessons(entries)],
            "today": today.isoformat(),
        }

    return await _run(work)


@admin_router.post("/learners/{user_id}/homework", status_code=201)
async def assign_homework(
    user_id: str, payload: AssignRequest, timezone: str | None = Timezone
) -> dict[str, Any]:
    databases = _learner(user_id)
    store = _store(databases)

    def work() -> dict[str, Any]:
        entries = read_practice(databases.chat)
        today = datetime.now(zone_of(timezone)).date()
        due = payload.due or today
        if due < today:
            raise ValueError("截止日期不能早于今天")
        ids = pick(entries, payload.tag, payload.mode, payload.limit)
        homework = store.create(payload.tag, payload.mode, due, ids)
        return homework_json(homework, entries, today)

    return await _run(work)


@admin_router.delete("/learners/{user_id}/homework/{homework_id}")
async def remove_homework(user_id: str, homework_id: str) -> dict[str, bool]:
    store = _store(_learner(user_id))
    await _run(store.remove, homework_id)
    return {"ok": True}
