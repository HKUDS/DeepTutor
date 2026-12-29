"""Feedback written in the app, filed as a GitHub issue under its author's name."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Response

from deeptutor.services.feedback import (
    AccountStatus,
    FeedbackDraft,
    FeedbackError,
    FeedbackPreview,
    FiledIssue,
    build_report,
    file_issue,
    get_feedback_account,
)

router = APIRouter()


@contextmanager
def _explained() -> Iterator[None]:
    try:
        yield
    except FeedbackError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"error_code": exc.code, "message": str(exc)}
        ) from exc


@router.get("/github", response_model=AccountStatus)
async def github_status(response: Response) -> AccountStatus:
    response.headers["Cache-Control"] = "no-store"
    with _explained():
        return await get_feedback_account().named_status()


@router.post("/github/connect", response_model=AccountStatus)
async def connect_github(response: Response) -> AccountStatus:
    response.headers["Cache-Control"] = "no-store"
    with _explained():
        return await get_feedback_account().connect()


@router.post("/github/poll", response_model=AccountStatus)
async def poll_github(response: Response) -> AccountStatus:
    response.headers["Cache-Control"] = "no-store"
    with _explained():
        return await get_feedback_account().poll()


@router.delete("/github", response_model=AccountStatus)
async def disconnect_github() -> AccountStatus:
    with _explained():
        return await asyncio.to_thread(get_feedback_account().disconnect)


@router.post("/preview", response_model=FeedbackPreview)
def preview_feedback(draft: FeedbackDraft) -> FeedbackPreview:
    return build_report(draft)


@router.post("/issues", response_model=FiledIssue, status_code=201)
async def file_feedback(draft: FeedbackDraft) -> FiledIssue:
    with _explained():
        return await file_issue(draft, get_feedback_account())
