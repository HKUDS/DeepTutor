"""Parent endpoints for 聊天整理成练习 (mounted under ``/api/coco/admin``).

* ``GET  /learners/{id}/chats?day=&timezone=``: her conversations on a day,
  with counts for the last week and which ones were already organized;
* ``POST /learners/{id}/chats/{session}/draft``: draft questions from one
  conversation (one model call; nothing saved);
* ``POST /learners/{id}/chats/import``: put the confirmed questions into her
  question bank.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import date, datetime
import logging
import re
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from deeptutor.coco.accounts import learner_databases
from deeptutor.coco.chat_extract import extract
from deeptutor.coco.chat_import import (
    MAX_QUESTIONS,
    ChatQuestion,
    import_questions,
    load_organized,
    record_path,
)
from deeptutor.coco.chat_sessions import (
    SAFE_PART,
    Photo,
    day_counts,
    list_conversations,
    photo_path,
    read_conversation,
)
from deeptutor.coco.progress import LearnerDatabases, zone_of

logger = logging.getLogger(__name__)

router = APIRouter()

DRAFT_TIMEOUT_SECONDS = 240
SESSION_ID = r"^[A-Za-z0-9_.-]{1,128}$"
Timezone = Query(default=None, max_length=64)


class PhotoIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    attachment_id: str = Field(min_length=1, max_length=128)
    filename: str = Field(min_length=1, max_length=255)


class QuestionIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    answer: str = Field(min_length=1, max_length=2000)
    explanation: str = Field(default="", max_length=4000)
    kind: Literal["单选", "填空", "简答"]
    options: list[str] = Field(default_factory=list, max_length=4)
    review: bool = False
    source: str = Field(default="", max_length=200)
    photos: list[PhotoIn] = Field(default_factory=list, max_length=4)


class ImportRequest(BaseModel):
    day: date
    sessions: list[str] = Field(min_length=1, max_length=50)
    questions: list[QuestionIn] = Field(min_length=1, max_length=MAX_QUESTIONS)


def _databases(user_id: str) -> LearnerDatabases:
    found = learner_databases(user_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Learner not found")
    databases = found[1]
    if databases.coco is None:
        raise HTTPException(status_code=404, detail="Learner not found")
    return databases


def _check_session(session_id: str) -> None:
    if not re.match(SESSION_ID, session_id):
        raise HTTPException(status_code=422, detail="Invalid conversation id")


def _chats(databases: LearnerDatabases, day: date | None, timezone: str | None) -> dict[str, Any]:
    zone = zone_of(timezone)
    today = datetime.now(zone).date()
    chosen = day or today
    organized = load_organized(record_path(databases.coco))  # type: ignore[arg-type]
    return {
        "day": chosen.isoformat(),
        "days": [
            {"date": d.isoformat(), "count": n}
            for d, n in day_counts(databases.chat, zone, today=today).items()
        ],
        "conversations": [
            {**asdict(c), "organized": organized.get(c.session_id)}
            for c in list_conversations(databases.chat, chosen, zone)
        ],
    }


@router.get("/learners/{user_id}/chats")
async def learner_chats(
    user_id: str, day: date | None = None, timezone: str | None = Timezone
) -> dict[str, Any]:
    databases = _databases(user_id)
    return await asyncio.to_thread(_chats, databases, day, timezone)


@router.post("/learners/{user_id}/chats/{session_id}/draft")
async def draft_from_chat(user_id: str, session_id: str) -> dict[str, Any]:
    _check_session(session_id)
    databases = _databases(user_id)
    turns = await asyncio.to_thread(read_conversation, databases.chat, session_id)
    if not turns:
        raise HTTPException(status_code=404, detail="Conversation not found")
    user_dir = databases.chat.parent
    # Photo N in the transcript is item N-1 here; None when the file is gone.
    sent = [photo for turn in turns for photo in turn.photos]
    paths = [photo_path(user_dir, photo) for photo in sent]
    try:
        result = await asyncio.wait_for(extract(turns, paths), timeout=DRAFT_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="整理超时，请再试一次") from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=f"整理失败：{exc}") from exc
    except Exception as exc:  # the model provider failed; say so, keep details in the log
        logger.warning("Chat draft failed: %s", type(exc).__name__, exc_info=True)
        raise HTTPException(status_code=502, detail="整理失败：模型暂时不可用") from exc
    return {
        "questions": [asdict(q) for q in result.questions],
        "problems": list(result.problems),
        "photos": [
            {"number": n, **asdict(photo), "found": path is not None}
            for n, (photo, path) in enumerate(zip(sent, paths, strict=True), 1)
        ],
    }


@router.get("/learners/{user_id}/chats/{session_id}/photos/{attachment_id}/{filename}")
async def chat_photo(
    user_id: str, session_id: str, attachment_id: str, filename: str
) -> FileResponse:
    """One photo she sent, so the parent can check a draft against it."""
    if not all(SAFE_PART.match(part) for part in (session_id, attachment_id, filename)):
        raise HTTPException(status_code=404, detail="Photo not found")
    databases = _databases(user_id)
    path = photo_path(databases.chat.parent, Photo(session_id, attachment_id, filename))
    if path is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})


@router.post("/learners/{user_id}/chats/import")
async def import_chat_questions(user_id: str, payload: ImportRequest) -> dict[str, int]:
    for session_id in payload.sessions:
        _check_session(session_id)
    databases = _databases(user_id)
    user_dir = databases.chat.parent
    for q in payload.questions:
        for photo in q.photos:
            # Only her own stored photos can be shown with a question.
            if photo_path(user_dir, Photo(**photo.model_dump())) is None:
                raise HTTPException(status_code=422, detail="题目照片找不到了")
    questions = [
        ChatQuestion(
            question=q.question,
            answer=q.answer,
            explanation=q.explanation,
            kind=q.kind,
            options=tuple(q.options),
            review=q.review,
            source=q.source,
            photos=tuple(Photo(**photo.model_dump()) for photo in q.photos),
        )
        for q in payload.questions
    ]
    try:
        return await asyncio.to_thread(
            import_questions,
            databases.chat,
            record_path(databases.coco),  # type: ignore[arg-type]
            questions,
            day=payload.day,
            sessions=payload.sessions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
