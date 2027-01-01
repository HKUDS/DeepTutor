"""Feedback written in the app, filed as a GitHub issue under its author's name."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Response

from deeptutor.api.utils.explained_errors import explained
from deeptutor.services.feedback import (
    AccountStatus,
    FeedbackDraft,
    FeedbackPreview,
    FiledIssue,
    build_report,
    file_issue,
    get_feedback_account,
)

router = APIRouter()


@router.get("/github", response_model=AccountStatus)
async def github_status(response: Response) -> AccountStatus:
    response.headers["Cache-Control"] = "no-store"
    with explained():
        return await get_feedback_account().named_status()


@router.post("/github/connect", response_model=AccountStatus)
async def connect_github(response: Response) -> AccountStatus:
    response.headers["Cache-Control"] = "no-store"
    with explained():
        return await get_feedback_account().connect()


@router.post("/github/poll", response_model=AccountStatus)
async def poll_github(response: Response) -> AccountStatus:
    response.headers["Cache-Control"] = "no-store"
    with explained():
        return await get_feedback_account().poll()


@router.delete("/github", response_model=AccountStatus)
async def disconnect_github() -> AccountStatus:
    with explained():
        return await asyncio.to_thread(get_feedback_account().disconnect)


@router.post("/preview", response_model=FeedbackPreview)
def preview_feedback(draft: FeedbackDraft) -> FeedbackPreview:
    return build_report(draft)


@router.post("/issues", response_model=FiledIssue, status_code=201)
async def file_feedback(draft: FeedbackDraft) -> FiledIssue:
    with explained():
        return await file_issue(draft, get_feedback_account())
