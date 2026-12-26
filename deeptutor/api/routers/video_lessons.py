"""Narration of saved video lessons: what is voiced, and recording it again."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from deeptutor.agents.video_lesson.narration import selected_voice
from deeptutor.agents.video_lesson.renarrate import (
    PAGE,
    LessonStateError,
    RenarrateError,
    SavedNarration,
    load_narration,
    rerecord,
)
from deeptutor.api.routers.outputs import _request_path_service
from deeptutor.services.workspace.activity import workspace_writer
from deeptutor.services.workspace.models import WorkspaceError

router = APIRouter()

# Lessons being recorded in this process. One recording per lesson at a time: a second
# request is rejected rather than queued, so it cannot pay for the same speech twice.
_recording: set[Path] = set()


class NarrationVoice(BaseModel):
    provider: str
    label: str
    model: str
    voice: str
    billed: bool


class VideoLessonNarration(BaseModel):
    available: bool
    recording: bool
    scenes: int = 0
    missing: list[str] = []
    voice: NarrationVoice | None = None
    duration_seconds: int | None = None


class RecordNarrationRequest(BaseModel):
    scope: Literal["missing", "all"]


def _lesson_dir(lesson_id: str) -> Path:
    """The caller's own lesson directory, via the same allowlist that serves its page."""
    page = _request_path_service().resolve_public_output_path(
        f"workspace/chat/video_lesson/{lesson_id}/{PAGE.as_posix()}"
    )
    if page is None:
        raise HTTPException(status_code=404, detail="Video lesson not found")
    return page.parent.parent


def _status(
    lesson_dir: Path, saved: SavedNarration | None, seconds: int | None = None
) -> VideoLessonNarration:
    recording = lesson_dir in _recording
    if saved is None:
        return VideoLessonNarration(available=False, recording=recording)
    return VideoLessonNarration(
        available=True,
        recording=recording,
        scenes=len(saved.scenes),
        missing=saved.missing,
        voice=NarrationVoice(**asdict(selected_voice(saved.language))),
        duration_seconds=seconds,
    )


@router.get("/{lesson_id}/narration", response_model=VideoLessonNarration)
async def get_narration(lesson_id: str) -> VideoLessonNarration:
    lesson_dir = _lesson_dir(lesson_id)
    return _status(lesson_dir, await asyncio.to_thread(load_narration, lesson_dir))


@router.post("/{lesson_id}/narration", response_model=VideoLessonNarration)
async def record_narration(lesson_id: str, payload: RecordNarrationRequest) -> VideoLessonNarration:
    lesson_dir = _lesson_dir(lesson_id)
    if lesson_dir in _recording:
        raise HTTPException(
            status_code=409, detail="Narration for this lesson is already being recorded."
        )
    _recording.add(lesson_dir)

    @workspace_writer
    async def perform() -> tuple[SavedNarration, int]:
        return await rerecord(lesson_dir, missing_only=payload.scope == "missing")

    async def run() -> tuple[SavedNarration, int]:
        try:
            return await perform()
        finally:
            _recording.discard(lesson_dir)

    # A closed tab must not abandon a paid recording halfway: the job finishes (and
    # keeps the lesson locked) on its own, and publishing is all-or-nothing either way.
    task = asyncio.create_task(run())
    task.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)
    try:
        saved, seconds = await asyncio.shield(task)
    except (LessonStateError, WorkspaceError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RenarrateError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _status(lesson_dir, saved, seconds)
