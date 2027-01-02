"""Practice workflow. Every operation resolves the current user's scoped store."""

from __future__ import annotations

import asyncio
import csv
from functools import partial
import io
import time
from typing import Annotated, Literal
import zipfile

from defusedxml.ElementTree import ParseError
from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from starlette.background import BackgroundTask

from deeptutor.core.assessment import AssessmentSource
from deeptutor.services.practice import duplicates
from deeptutor.services.practice.answers import check_answer
from deeptutor.services.practice.bank_answers import check_bank_answer
from deeptutor.services.practice.exporting import EXPORT_TYPES, ExportFormat, export_questions
from deeptutor.services.practice.importing import MAX_BYTES, MAX_CELL, preview
from deeptutor.services.practice.scheduler import Rating, day_bounds
from deeptutor.services.practice.storage import PracticeStore, ReviewConflict
from deeptutor.services.session import get_sqlite_session_store
from deeptutor.services.session.sqlite_store import QuestionBankQuery

from .question_notebook import NotebookEntryItem, ScoreTrend

router = APIRouter()


class DuplicateScope(BaseModel, extra="forbid"):
    category_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    uncategorized: bool = False
    mistakes_only: bool = False
    bookmarked: bool | None = None
    is_correct: bool | None = None
    source: AssessmentSource | Literal[""] = ""
    material_id: str = Field(default="", max_length=500)
    resolved: bool | None = None
    score_trend: ScoreTrend | Literal[""] = ""
    search: str = Field(default="", max_length=200)


class ArchiveDuplicates(BaseModel):
    scope: DuplicateScope
    keep_id: int | None = Field(default=None, strict=True, gt=0, le=2**63 - 1)
    token: str = Field(pattern=r"^[0-9a-f]{64}$")
    entry_ids: set[Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]] = Field(
        min_length=1, max_length=500
    )


class RestoreDuplicate(BaseModel):
    entry_id: int = Field(strict=True, gt=0, le=2**63 - 1)
    duplicate_archived_at: float = Field(gt=0, allow_inf_nan=False)


class PracticeSummary(BaseModel):
    total: int
    mistakes: int
    due: int
    overdue: int
    reviewed_today: int
    next_due_at: float | None
    day_end: float
    timezone: str


class PracticeQuestion(BaseModel):
    entry: NotebookEntryItem
    state: dict
    content_workspace_id: str = ""
    content_workspace_name: str = ""


class PracticeCounts(BaseModel):
    questions: int
    mistakes: int
    reviews: int


class PracticeDailyCounts(PracticeCounts):
    date: str


class PracticeSourceCounts(PracticeCounts):
    source: str


class PracticeAnalytics(BaseModel):
    timezone: str
    days: int
    start_date: str
    end_date: str
    updated_at: float
    daily: list[PracticeDailyCounts]
    sources: list[PracticeSourceCounts]
    totals: PracticeCounts


class AnswerRequest(BaseModel):
    answer: str = Field(default="", max_length=20000)


class PracticeFeedbackRequest(AnswerRequest):
    version: int = Field(ge=0)


class PracticeFeedback(BaseModel):
    result: Literal["correct", "partial", "incorrect"]
    feedback: str
    missing: str = ""


class ReviewRequest(AnswerRequest):
    self_report: bool = False
    request_id: str = Field(min_length=16, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    version: int = Field(ge=0)
    rating: Rating


class CommitRequest(BaseModel):
    token: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]+$")


class BankExportRequest(BaseModel):
    """The visible bank filters, without page/offset. A selection only narrows the result."""

    model_config = ConfigDict(extra="forbid")
    format: ExportFormat
    entry_ids: list[PositiveInt] | None = Field(default=None, min_length=1, max_length=500)
    category_id: PositiveInt | None = None
    uncategorized: bool = False
    mistakes_only: bool = False
    bookmarked: bool | None = None
    is_correct: bool | None = None
    resolved: bool | None = None
    source: AssessmentSource | Literal[""] = ""
    material_id: str = Field(default="", max_length=500)
    score_trend: ScoreTrend | Literal[""] = ""
    search: str = Field(default="", max_length=200)
    sort: Literal["recent", "oldest"] = "recent"


class BankQuestionInput(BaseModel):
    """Editable content only. Attempt data and origin belong to the source."""

    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=MAX_CELL)
    question_type: str = Field(default="short_answer", max_length=100)
    options: dict[str, str] = Field(default_factory=dict, max_length=10)
    correct_answer: str = Field(max_length=MAX_CELL)
    explanation: str = Field(default="", max_length=MAX_CELL)
    difficulty: str = Field(default="", max_length=MAX_CELL)
    tags: list[str] = Field(default_factory=list, max_length=20)
    updated_at: float | None = Field(default=None, ge=0, allow_inf_nan=False)


def _validate_timezone(timezone: str) -> tuple[float, float]:
    try:
        return day_bounds(timezone, time.time())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


async def _entry(entry_id: int) -> dict:
    store = get_sqlite_session_store()
    if not await asyncio.to_thread(PracticeStore(store.db_path).is_visible, entry_id):
        raise HTTPException(404, "Question not found")
    entry = await store.get_notebook_entry(entry_id)
    if entry is None:
        raise HTTPException(404, "Question not found")
    return entry


@router.post("/duplicates/preview")
async def preview_duplicates(scope: DuplicateScope, similar: bool = False):
    store = PracticeStore(get_sqlite_session_store().db_path)
    query = QuestionBankQuery(**scope.model_dump())
    if similar:
        try:
            return await duplicates.similar_preview(store, query)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return await asyncio.to_thread(duplicates.preview, store, query)


@router.post("/duplicates/archive")
async def archive_duplicates(payload: ArchiveDuplicates):
    store = PracticeStore(get_sqlite_session_store().db_path)
    try:
        await asyncio.to_thread(
            duplicates.archive,
            store,
            QuestionBankQuery(**payload.scope.model_dump()),
            payload.token,
            payload.entry_ids,
            payload.keep_id,
        )
    except ReviewConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"archived": len(payload.entry_ids)}


@router.get("/duplicates/archived")
async def archived_duplicates():
    return await asyncio.to_thread(
        duplicates.archived, PracticeStore(get_sqlite_session_store().db_path)
    )


@router.post("/duplicates/restore")
async def restore_duplicate(payload: RestoreDuplicate):
    store = PracticeStore(get_sqlite_session_store().db_path)
    try:
        await asyncio.to_thread(
            duplicates.restore, store, payload.entry_id, payload.duplicate_archived_at
        )
    except ReviewConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"restored": payload.entry_id}


@router.get("/summary", response_model=PracticeSummary)
async def summary(timezone: str = "UTC"):
    store = get_sqlite_session_store()
    try:
        return await asyncio.to_thread(PracticeStore(store.db_path).overview, timezone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/queue", response_model=list[PracticeQuestion])
async def queue(
    timezone: str = "UTC",
    category_id: int | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    mastery_path_id: str | None = Query(default=None, min_length=1),
):
    store = get_sqlite_session_store()
    practice = PracticeStore(store.db_path)
    try:
        ids = await asyncio.to_thread(
            practice.queue, timezone, category_id, limit, mastery_path_id=mastery_path_id
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    from deeptutor.services.workspace.context import current_workspace_id

    questions = []
    for entry_id in ids:
        entry = await store.get_notebook_entry(entry_id)
        if entry:
            questions.append(
                {
                    "entry": entry,
                    "state": await asyncio.to_thread(practice.state, entry_id),
                    "content_workspace_id": current_workspace_id(),
                }
            )
    return questions


@router.get("/analytics", response_model=PracticeAnalytics)
async def practice_analytics(timezone: str = "UTC", days: int = 30):
    _validate_timezone(timezone)
    if days not in {7, 30, 90}:
        raise HTTPException(422, "Days must be 7, 30, or 90")
    store = get_sqlite_session_store()
    try:
        return await asyncio.to_thread(PracticeStore(store.db_path).analytics, timezone, days)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


async def _save_question(payload: BankQuestionInput, entry_id: int | None = None) -> dict:
    practice = PracticeStore(get_sqlite_session_store().db_path)
    try:
        saved_id = await asyncio.to_thread(practice.save_question, payload.model_dump(), entry_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ReviewConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return await _entry(saved_id)


@router.post("/questions", response_model=NotebookEntryItem, status_code=201)
async def create_question(payload: BankQuestionInput):
    return await _save_question(payload)


@router.put("/questions/{entry_id}", response_model=NotebookEntryItem)
async def edit_question(entry_id: int, payload: BankQuestionInput):
    return await _save_question(payload, entry_id)


@router.get("/questions/{entry_id}", response_model=PracticeQuestion)
async def practice_question(entry_id: int):
    entry = await _entry(entry_id)
    state = await asyncio.to_thread(
        PracticeStore(get_sqlite_session_store().db_path).state, entry_id
    )
    return {"entry": entry, "state": state}


@router.post("/questions/{entry_id}/check")
async def check(entry_id: int, payload: AnswerRequest, question_bank: bool = False):
    entry = await _entry(entry_id)
    grade = check_bank_answer if question_bank else check_answer
    return {"correct": grade(entry, payload.answer)}


@router.post("/questions/{entry_id}/feedback", response_model=PracticeFeedback)
async def practice_feedback(entry_id: int, payload: PracticeFeedbackRequest):
    """Offer advice about one original quiz card without recording a review."""
    from deeptutor.learning.semantic_assessment import AssessmentUnavailable, judge_answers

    async def current_card():
        card = await practice_question(entry_id)
        if card["state"]["version"] != payload.version:
            raise HTTPException(409, "The question changed. Reload it before requesting feedback.")
        return card["entry"]

    entry = await current_card()
    answer = payload.answer.strip()
    if (
        entry.get("source") != "mastery_path"
        or not entry.get("mastery_path_id")
        or entry.get("assessment_type") != "quiz"
        or entry.get("result") == "voided"
        or entry.get("options")
        or not answer
        or not (entry.get("correct_answer") or "").strip()
        or check_answer(entry, answer) is not None
    ):
        raise HTTPException(422, "Feedback requires an answered, self-assessed Mastery quiz.")

    # Never send stored learner history, session metadata or other cards.
    item = {
        "question_id": "review",
        "prompt": entry["question"],
        "expected_answer": entry["correct_answer"],
        "answer": answer,
    }
    try:
        decisions = await judge_answers(None, [item])
    except AssessmentUnavailable as exc:
        raise HTTPException(503, "Tutor feedback is unavailable.") from exc
    await current_card()
    verdict = decisions["review"].receipt()
    if not verdict["final"]:
        raise HTTPException(422, "The tutor could not assess this answer confidently.")
    return PracticeFeedback.model_validate(verdict)


@router.post("/questions/{entry_id}/review")
async def review(entry_id: int, payload: ReviewRequest, question_bank: bool = False):
    try:
        return await asyncio.to_thread(
            PracticeStore(get_sqlite_session_store().db_path).review,
            entry_id,
            payload.request_id,
            payload.version,
            payload.rating,
            payload.answer,
            self_report=payload.self_report,
            question_bank=question_bank,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ReviewConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/export", response_class=StreamingResponse)
async def export_bank(payload: BankExportRequest):
    store = get_sqlite_session_store()
    query = QuestionBankQuery(**payload.model_dump(exclude={"format", "entry_ids"}))
    rows = store.iter_question_bank_export(query, payload.entry_ids)
    try:
        stream = await asyncio.to_thread(export_questions, rows, payload.format)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    media, extension = EXPORT_TYPES[payload.format]
    return StreamingResponse(
        iter(partial(stream.read, 64 * 1024), b""),
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="question-bank.{extension}"',
            "Cache-Control": "no-store",
        },
        background=BackgroundTask(stream.close),
    )


@router.get("/import/template")
async def import_template(format: Literal["csv", "xlsx"] = "csv"):
    rows = [
        [
            "question",
            "question_type",
            "A",
            "B",
            "C",
            "D",
            "correct_answer",
            "explanation",
            "tags",
            "user_answer",
        ],
        ["2 + 2 = ?", "single_choice", "3", "4", "5", "6", "B", "2 + 2 = 4", "Math,Addition", ""],
        [
            "Select the prime numbers",
            "multi_choice",
            "2",
            "3",
            "4",
            "6",
            "A,B",
            "2 and 3 are prime",
            "Math",
            "",
        ],
        ["The Earth orbits the Sun", "true_false", "", "", "", "", "true", "", "Science", ""],
        [
            "Explain photosynthesis",
            "short_answer",
            "",
            "",
            "",
            "",
            "Plants convert light into chemical energy.",
            "",
            "Biology",
            "",
        ],
    ]
    if format == "xlsx":
        from openpyxl import Workbook

        book = Workbook()
        for row in rows:
            book.active.append(row)
        output = io.BytesIO()
        book.save(output)
        book.close()
        data = output.getvalue()
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        output = io.StringIO(newline="")
        csv.writer(output).writerows(rows)
        data, media = output.getvalue().encode("utf-8-sig"), "text/csv"
    return Response(
        data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="practice-template.{format}"'},
    )


@router.post("/import/preview")
async def import_preview(
    file: UploadFile = File(...),
    target: Literal["bank", "mistakes", "restore"] = Form("bank"),
    skip_invalid: bool = Form(False),
):
    try:
        data = await file.read(MAX_BYTES + 1)
        parsed = await asyncio.to_thread(
            preview,
            data,
            file.filename or "",
            skip_invalid=skip_invalid,
            restore_results=target == "restore",
        )
    except (ValueError, UnicodeError, OSError, zipfile.BadZipFile, KeyError, ParseError) as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        await file.close()
    token = None
    if parsed["questions"] and (skip_invalid or not parsed["errors"]):
        token = await asyncio.to_thread(
            PracticeStore(get_sqlite_session_store().db_path).stage_import,
            file.filename or "",
            target,
            parsed["questions"],
            skipped_invalid=len(parsed["errors"]),
        )
    return {
        "token": token,
        "total": len(parsed["questions"]) + len(parsed["errors"]),
        "valid": len(parsed["questions"]),
        "exam": parsed["exam"],
        "missing_answers": sum(not question["correct_answer"] for question in parsed["questions"]),
        "errors": parsed["errors"],
        "samples": parsed["questions"] if parsed["exam"] else parsed["questions"][:5],
    }


@router.post("/import/commit")
async def import_commit(payload: CommitRequest):
    try:
        return await asyncio.to_thread(
            PracticeStore(get_sqlite_session_store().db_path).commit_import, payload.token
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
