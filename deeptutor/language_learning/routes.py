"""HTTP adapter for workspace-scoped language learning."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.routing import APIRoute

from deeptutor.modules.catalog import ModuleUnavailable

from .feedback import (
    FeedbackModelAccessDenied,
    FeedbackModelNotConfigured,
    FeedbackUnavailable,
    review_draft,
    review_submission,
)
from .guidance import guide_writing
from .material_import import DOCX_UPLOAD_LIMIT, MaterialImportError, import_cowriter, import_docx
from .models import (
    Attempt,
    CoWriterMaterialInput,
    DraftInput,
    DraftReview,
    DraftReviewInput,
    EvaluationSuggestionInput,
    Language,
    Material,
    MaterialInput,
    RevisionChange,
    Submission,
    SubmissionInput,
    Task,
    TaskInput,
    TaskMaterialInput,
    TaskTitleInput,
    WritingFeedback,
    WritingGuidance,
    WritingGuidanceInput,
    WritingMark,
    WritingMarkInput,
    WritingMarkUpdate,
)
from .storage import (
    DraftConflict,
    EmptyDraft,
    InvalidWritingMark,
    LanguageLearningStore,
    RecordNotFound,
)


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
            except InvalidWritingMark as exc:
                raise HTTPException(422, "Select text from the current draft to mark") from exc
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


@router.delete("/materials/{material_id}", status_code=204)
def remove_language_material(material_id: UUID, store: Store) -> Response:
    store.remove_material(material_id)
    return Response(status_code=204)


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


@router.patch("/writing/tasks/{task_id}")
def rename_writing_task(task_id: UUID, data: TaskTitleInput, store: Store) -> Task:
    return store.rename_task(task_id, data.title)


@router.delete("/writing/tasks/{task_id}", status_code=204)
def remove_writing_task(task_id: UUID, store: Store) -> Response:
    store.remove_task(task_id)
    return Response(status_code=204)


@router.put("/writing/tasks/{task_id}/material")
def change_writing_task_material(task_id: UUID, data: TaskMaterialInput, store: Store) -> Task:
    return store.set_task_material(task_id, data.material_id)


@router.post("/writing/tasks/{task_id}/attempts")
def open_writing_attempt(task_id: UUID, store: Store) -> Attempt:
    return store.open_attempt(task_id)


@router.get("/writing/attempts/{attempt_id}")
def get_writing_attempt(attempt_id: UUID, store: Store) -> Attempt:
    return store.get_attempt(attempt_id)


@router.put("/writing/attempts/{attempt_id}/draft")
def save_writing_draft(attempt_id: UUID, data: DraftInput, store: Store) -> Attempt:
    return store.save_draft(attempt_id, data)


@router.get("/writing/attempts/{attempt_id}/marks")
def list_writing_marks(attempt_id: UUID, store: Store) -> list[WritingMark]:
    return store.list_marks(attempt_id)


@router.post("/writing/attempts/{attempt_id}/marks", status_code=201)
def create_writing_mark(attempt_id: UUID, data: WritingMarkInput, store: Store) -> WritingMark:
    return store.create_mark(attempt_id, data)


@router.patch("/writing/attempts/{attempt_id}/marks/{mark_id}")
def update_writing_mark(
    attempt_id: UUID, mark_id: UUID, data: WritingMarkUpdate, store: Store
) -> WritingMark:
    return store.update_mark(attempt_id, mark_id, data)


@router.delete("/writing/attempts/{attempt_id}/marks/{mark_id}", status_code=204)
def remove_writing_mark(attempt_id: UUID, mark_id: UUID, store: Store) -> Response:
    store.remove_mark(attempt_id, mark_id)
    return Response(status_code=204)


@router.post("/writing/attempts/{attempt_id}/guidance")
async def get_writing_guidance(
    attempt_id: UUID, data: WritingGuidanceInput, store: Store
) -> WritingGuidance:
    if data.mode == "evaluation" and not data.text.strip():
        raise HTTPException(422, "Write a draft before requesting an evaluation")
    if data.mode == "patterns" and (data.pattern_source is None or data.selection_start is None):
        raise HTTPException(422, "Sentence patterns require a source and a starting offset")
    if data.mode in ("paragraph", "patterns") or (data.mode == "hint" and data.selection):
        matches = bool(data.selection.strip()) and data.selection in data.text
        if matches and data.selection_start is not None:
            start = data.selection_start * 2
            matches = data.text.encode("utf-16-le")[start:].startswith(
                data.selection.encode("utf-16-le")
            )
        if not matches:
            raise HTTPException(422, "Provide an excerpt from the current draft")
    return await guide_writing(store, attempt_id, data)


@router.get("/writing/attempts/{attempt_id}/guidance")
def list_writing_guidance(attempt_id: UUID, store: Store) -> list[WritingGuidance]:
    return store.list_guidance(attempt_id)


@router.put("/writing/attempts/{attempt_id}/guidance/{guidance_id}/suggestions/{index}")
def update_evaluation_suggestion(
    attempt_id: UUID, guidance_id: UUID, index: int, data: EvaluationSuggestionInput, store: Store
) -> WritingGuidance:
    return store.set_suggestion_addressed(attempt_id, guidance_id, index, data.addressed)


@router.post("/writing/attempts/{attempt_id}/review")
async def review_writing_draft(
    attempt_id: UUID, data: DraftReviewInput, store: Store
) -> DraftReview:
    return await review_draft(store, attempt_id, data.text, data.draft_version)


@router.get("/writing/attempts/{attempt_id}/reviews")
def list_writing_reviews(attempt_id: UUID, store: Store) -> list[DraftReview]:
    return store.list_reviews(attempt_id)


@router.put("/writing/attempts/{attempt_id}/reviews/{review_id}/ignored/{index}")
def ignore_writing_review_annotation(
    attempt_id: UUID, review_id: UUID, index: int, store: Store
) -> DraftReview:
    return store.ignore_review_annotation(attempt_id, review_id, index)


@router.get("/writing/attempts/{attempt_id}/submissions")
def list_writing_submissions(attempt_id: UUID, store: Store) -> list[Submission]:
    return store.list_submissions(attempt_id)


@router.post("/writing/attempts/{attempt_id}/submissions")
def submit_writing_draft(attempt_id: UUID, data: SubmissionInput, store: Store) -> Submission:
    return store.submit(attempt_id, data)


@router.get("/writing/submissions/{submission_id}/comparison")
def compare_writing_submission(submission_id: UUID, store: Store) -> list[RevisionChange]:
    return store.compare_with_previous(submission_id)


@router.post("/writing/submissions/{submission_id}/feedback")
async def generate_writing_feedback(
    submission_id: UUID, store: Store, refresh: bool = False
) -> WritingFeedback:
    return await review_submission(store, submission_id, refresh=refresh)
