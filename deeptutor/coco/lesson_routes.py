"""Admin endpoints of the 「导入一讲」 page (included into ``routes.admin_router``).

All paths come from the page but are checked here: folders must be absolute,
the lesson key must be a ``<年级>-<讲名>`` folder name, the knowledge base must
exist, and the student account must be a real learner. Tools run with a fixed
argv and no shell.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

router = APIRouter()


class GlobalSettingsRequest(BaseModel):
    douyin_root: str = Field(min_length=1, max_length=1000)
    extra_path: str = Field(default="", max_length=1000)


class LessonOptionsRequest(BaseModel):
    lesson: str = Field(min_length=1, max_length=200)
    options: dict[str, Any] = Field(default_factory=dict)


class LessonStepRequest(LessonOptionsRequest):
    kb: str = Field(min_length=1, max_length=200)
    step: Literal["notes", "teacher", "kb", "videos", "grant", "practice"]
    force: bool = False


def checked_kb(kb: str) -> str:
    from deeptutor.coco.kb_lessons import check_folder_name
    from deeptutor.coco.lesson_import import kb_raw_dir

    # The page may send a scoped reference such as "account:kb:<name>".
    plain = kb.rsplit(":kb:", 1)[-1]
    try:
        name = check_folder_name(plain)
    except ValueError:
        name = ""
    if not name or name != plain or not kb_raw_dir(name).is_dir():
        raise HTTPException(status_code=404, detail=f"找不到知识库「{kb}」")
    return name


def _learners() -> list[str]:
    from deeptutor.coco.accounts import learner_accounts

    return [name for _user_id, name in learner_accounts()]


def _resolve(payload: LessonOptionsRequest):
    """(settings, lesson, checked options) for a request; 400 on bad input."""
    from deeptutor.coco import lesson_options as lo

    settings = lo.load_settings()
    try:
        lesson = lo.parse_lesson(payload.lesson)
        base = lo.effective_options(settings, lesson)
        options = lo.apply_changes(settings, lesson, base, payload.options)
        lo.validate_options(lesson, options, _learners())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return settings, lesson, options


@router.get("/lessons")
async def lessons(kb: str = Query(min_length=1, max_length=200)) -> dict[str, Any]:
    from deeptutor.coco import lesson_import as li
    from deeptutor.coco.lesson_options import load_settings
    from deeptutor.coco.lesson_steps import read_library

    settings = load_settings()
    kb = checked_kb(kb)
    learners = _learners()
    try:
        library = await asyncio.to_thread(read_library, learners)  # the admin's library
        rows = await asyncio.to_thread(li.list_lessons, settings, kb, library)
        error = None
    except FileNotFoundError as exc:
        rows, error = [], str(exc)
    job = li.current_job()
    if job is not None and job.kb != kb:
        job = None
    return {
        "lessons": rows,
        "error": error,
        "voices": await asyncio.to_thread(li.all_voices, settings),
        "learners": learners,
        "douyin_root": str(settings.douyin_root),
        "extra_path": settings.extra_path,
        "running": job.view() if job else None,
    }


@router.put("/lessons/settings")
async def save_settings(payload: GlobalSettingsRequest) -> dict[str, str]:
    from deeptutor.coco.lesson_options import save_global

    try:
        settings = save_global(payload.douyin_root, payload.extra_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"douyin_root": str(settings.douyin_root), "extra_path": settings.extra_path}


@router.put("/lessons/options")
async def save_options(payload: LessonOptionsRequest) -> dict[str, Any]:
    from deeptutor.coco.lesson_options import save_lesson_options

    settings, lesson, options = _resolve(payload)
    save_lesson_options(settings, lesson, options)
    return asdict(options)


@router.get("/lessons/browse")
async def browse_folder(
    path: str = Query(default="", max_length=1000), files: bool = False
) -> dict[str, Any]:
    from deeptutor.coco.lesson_options import browse

    try:
        return await asyncio.to_thread(browse, path, files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/lessons/run")
async def run_lesson_step(payload: LessonStepRequest) -> dict[str, Any]:
    from deeptutor.coco import lesson_import as li
    from deeptutor.coco.lesson_options import save_lesson_options
    from deeptutor.coco.lesson_steps import VIDEO_STEPS

    kb = checked_kb(payload.kb)
    settings, lesson, options = _resolve(payload)
    try:
        if payload.step in VIDEO_STEPS and not li.has_video(options):
            raise ValueError("这一讲没有视频（没有讲解总表），不需要这一步")
        commands = li.step_commands(payload.step, lesson, options, kb, payload.force)
        job = li.start_job(lesson, payload.step, commands, settings, kb)
    except li.JobBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    save_lesson_options(settings, lesson, options)
    return job.view()


@router.get("/lessons/jobs/{job_id}")
async def lesson_job(job_id: str, since: int = Query(default=0, ge=0)) -> dict[str, Any]:
    from deeptutor.coco.lesson_import import get_job

    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job.view(since)
