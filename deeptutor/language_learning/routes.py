"""HTTP adapter for workspace-scoped language learning."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.routing import APIRoute

from deeptutor.modules.catalog import ModuleUnavailable

from .feedback import (
    FeedbackModelAccessDenied,
    FeedbackModelNotConfigured,
    FeedbackUnavailable,
    review_submission,
)
from .material_import import DOCX_UPLOAD_LIMIT, MaterialImportError, import_cowriter, import_docx
from .models import (
    Attempt,
    CoWriterMaterialInput,
    DraftInput,
    Language,
    Material,
    MaterialInput,
    Submission,
    SubmissionInput,
    Task,
    TaskInput,
    WritingFeedback,
)
from .storage import DraftConflict, EmptyDraft, LanguageLearningStore, RecordNotFound


class LanguageLearningRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RecordNotFound as exc:
                raise HTTPException(404, "Language learning record not found") from exc
            except DraftConflict as exc:
                raise HTTPException(409, "Writing draft version conflict") from exc
            except EmptyDraft as exc:
                raise HTTPException(422, "Write something before submitting") from exc
            except MaterialImportError as exc:
                raise HTTPException(422, str(exc)) from exc
            except FeedbackModelNotConfigured as exc:
                raise HTTPException(
                    503, "Configure a language model to get writing feedback."
                ) from exc
            except FeedbackModelAccessDenied as exc:
                raise HTTPException(403, "No language model is assigned to this account.") from exc
            except FeedbackUnavailable as exc:
                raise HTTPException(
                    502, "Writing feedback is unavailable. Please try again."
                ) from exc
            except ModuleUnavailable as exc:
                raise HTTPException(503, str(exc)) from exc

        return handle


router = APIRouter(route_class=LanguageLearningRoute)


def get_store() -> LanguageLearningStore:
    return LanguageLearningStore()


Store = Annotated[LanguageLearningStore, Depends(get_store)]


@router.get("/materials")
def list_language_materials(store: Store) -> list[Material]:
    return store.list_materials()


@router.post("/materials", status_code=201)
def create_language_material(data: MaterialInput, store: Store) -> Material:
    return store.create_material(data)


@router.post("/materials/import/co-writer", status_code=201)
def import_cowriter_material(data: CoWriterMaterialInput, store: Store) -> Material:
    return import_cowriter(store, data)


@router.post("/materials/import/docx", status_code=201)
async def import_docx_material(
    file: UploadFile, store: Store, language: Annotated[Language | None, Form()] = None
) -> Material:
    try:
        data = await file.read(DOCX_UPLOAD_LIMIT + 1)
    finally:
        await file.close()
    if len(data) > DOCX_UPLOAD_LIMIT:
        raise HTTPException(413, "The .docx file exceeds the 20 MB upload limit.")
    return await run_in_threadpool(import_docx, store, file.filename or "", data, language)


@router.get("/writing/tasks")
def list_writing_tasks(store: Store) -> list[Task]:
    return store.list_tasks()


@router.post("/writing/tasks", status_code=201)
def create_writing_task(data: TaskInput, store: Store) -> Task:
    return store.create_task(data)


@router.get("/writing/tasks/{task_id}")
def get_writing_task(task_id: UUID, store: Store) -> Task:
    return store.get_task(task_id)


@router.post("/writing/tasks/{task_id}/attempts")
def open_writing_attempt(task_id: UUID, store: Store) -> Attempt:
    return store.open_attempt(task_id)


@router.get("/writing/attempts/{attempt_id}")
def get_writing_attempt(attempt_id: UUID, store: Store) -> Attempt:
    return store.get_attempt(attempt_id)


@router.put("/writing/attempts/{attempt_id}/draft")
def save_writing_draft(attempt_id: UUID, data: DraftInput, store: Store) -> Attempt:
    return store.save_draft(attempt_id, data)


@router.get("/writing/attempts/{attempt_id}/submissions")
def list_writing_submissions(attempt_id: UUID, store: Store) -> list[Submission]:
    return store.list_submissions(attempt_id)


@router.post("/writing/attempts/{attempt_id}/submissions")
def submit_writing_draft(attempt_id: UUID, data: SubmissionInput, store: Store) -> Submission:
    return store.submit(attempt_id, data)


@router.post("/writing/submissions/{submission_id}/feedback")
async def generate_writing_feedback(
    submission_id: UUID, store: Store, refresh: bool = False
) -> WritingFeedback:
    return await review_submission(store, submission_id, refresh=refresh)
