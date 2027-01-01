"""English reading material, translation, comprehension and article conversation API."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, HttpUrl, StringConstraints

from deeptutor.language import (
    chat,
    imports,
    quiz,
    sentence_analysis,
    splitter,
    translation_jobs,
    translator,
)
from deeptutor.language.models import (
    ArticleTranslationProgress,
    ArticleWorkspace,
    ChatMessage,
    ChoiceIndex,
    Goal,
    ImmersiveTranslation,
    LanguageArticle,
    LanguageDocument,
    LibraryReadingMaterial,
    MissingRecord,
    ModelUnavailable,
    QuizRecord,
    ReadingConflict,
    ReadingPosition,
    SentenceAnalysis,
    TranslationResult,
)
from deeptutor.language.storage import LanguageReadingStore, navigation_documents
from deeptutor.multi_user.learning_access import (
    allowed_reading_extensions,
    assert_learning_material,
    assert_learning_material_mutation,
    learning_material_allowed,
)
from deeptutor.reading.models import ReadingError
from deeptutor.utils.document_validator import DocumentValidator

router = APIRouter()
_EXTENSIONS = {".txt", ".md", ".pdf", ".epub", ".docx"}
Selection = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16000)]


class ReadingGoalInput(BaseModel):
    goal_prompt: Goal


class ReadingURLImport(BaseModel):
    url: HttpUrl
    goal_prompt: Goal = ""


class ReadingTextImport(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1_000_000)
    ]
    goal_prompt: Goal = ""


class ReadingLibraryImport(BaseModel):
    material_id: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    goal_prompt: Goal = ""


class ReadingTranslationInput(BaseModel):
    selection: Selection
    context_sentence: str = Field(default="", max_length=24000)


class ReadingSentenceInput(BaseModel):
    start: int = Field(strict=True, ge=0)
    sentence: str = Field(min_length=1, max_length=12000)
    force: bool = False


class ReadingTranslationStart(BaseModel):
    first_paragraph: int = Field(default=0, strict=True, ge=0)


class ReadingStepAnswer(BaseModel):
    choice_index: ChoiceIndex


class ReadingNextStep(BaseModel):
    after_question_id: str | None = Field(default=None, min_length=1)


class ArticleChatInput(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)
    ]
    quoted_text: Selection | None = None


async def _store() -> AsyncIterator[LanguageReadingStore]:
    try:
        yield await asyncio.to_thread(LanguageReadingStore, include_quiz=_feature_allowed("quiz"))
    except MissingRecord as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except ReadingConflict as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except (ValueError, ReadingError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except ModelUnavailable as exc:
        raise HTTPException(502, detail=str(exc)) from exc


Store = Annotated[LanguageReadingStore, Depends(_store)]


def _grant_id(store: LanguageReadingStore, document_id: str) -> str:
    # A library copy receives a new UUID. Learners may still be assigned the original
    # material; recheck that grant on every access so revocation takes effect.
    source = store.library_source_id(document_id)
    return source if source and learning_material_allowed(source) else document_id


def _article(article_id: str, store: Store) -> LanguageArticle:
    article = store.article(article_id)
    assert_learning_material(_grant_id(store, article.document_id))
    return article


Article = Annotated[LanguageArticle, Depends(_article)]


def _feature_allowed(name: str) -> bool:
    allowed = allowed_reading_extensions()
    return allowed is None or name in allowed


def _require_feature(name: str) -> None:
    if not _feature_allowed(name):
        raise PermissionError("This feature is not enabled for this learning account.")


async def reading_navigation() -> list[dict]:
    """One grant-filtered link per material, scoped by the dashboard caller."""
    docs = await asyncio.to_thread(navigation_documents, include_quiz=_feature_allowed("quiz"))
    rows = []
    for doc, source in docs:
        if not (
            learning_material_allowed(doc.document_id)
            or (source and learning_material_allowed(source))
        ):
            continue
        if not doc.articles or (doc.source_type == "example" and not doc.resume_article_id):
            continue
        article = next(
            (a for a in doc.articles if a.article_id == doc.resume_article_id), doc.articles[0]
        )
        rows.append(
            {
                "document_id": doc.document_id,
                "title": doc.title,
                "created_at": doc.created_at,
                "updated_at": max(doc.updated_at, article.last_read_at or 0),
                "article_id": article.article_id,
                "article_index": article.article_index,
                "article_count": len(doc.articles),
                "mastered_count": doc.mastered_count,
            }
        )
    return rows


@router.get("/documents")
def list_language_documents(store: Store) -> list[LanguageDocument]:
    return [
        doc
        for doc in store.documents()
        if learning_material_allowed(
            _grant_id(store, doc.document_id) if doc.source_type == "library" else doc.document_id
        )
    ]


def _extract_upload(file: UploadFile, path: Path) -> tuple[str, list[str]]:
    size = 0
    with path.open("wb") as output:
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > DocumentValidator.MAX_FILE_SIZE:
                raise HTTPException(413, detail="This file exceeds the reading upload size limit.")
            output.write(chunk)
    if not size:
        raise ValueError("The uploaded file is empty.")
    return splitter.extract_paragraphs(path)


@router.post("/documents/upload", status_code=201)
async def upload_language_document(
    store: Store,
    file: Annotated[UploadFile, File()],
    goal_prompt: Annotated[str, Form(max_length=2000)] = "",
) -> LanguageDocument:
    assert_learning_material("", upload=True)
    filename = DocumentValidator.validate_upload_safety(file.filename or "", None, _EXTENSIONS)
    limit = DocumentValidator.MAX_FILE_SIZE
    if file.size is not None and file.size > limit:
        raise HTTPException(413, detail="This file exceeds the reading upload size limit.")
    with TemporaryDirectory(prefix="dt-language-reading-") as tmp:
        path = Path(tmp) / ("source" + Path(filename).suffix)
        title, paragraphs = await asyncio.to_thread(_extract_upload, file, path)
        return await imports.create_document(
            store,
            title=title or Path(filename).stem,
            filename=filename,
            paragraphs=paragraphs,
            goal=goal_prompt,
            source_path=path,
        )


@router.post("/documents/url", status_code=201)
async def import_language_url(payload: ReadingURLImport, store: Store) -> LanguageDocument:
    assert_learning_material("", upload=True)
    return await imports.import_url(store, str(payload.url), payload.goal_prompt)


@router.post("/documents/text", status_code=201)
async def import_language_text(payload: ReadingTextImport, store: Store) -> LanguageDocument:
    assert_learning_material("", upload=True)
    paragraphs = await asyncio.to_thread(splitter.normalize_paragraphs, [payload.text])
    return await imports.create_document(
        store, title=payload.title, paragraphs=paragraphs, goal=payload.goal_prompt, method="text"
    )


@router.get("/library/materials")
def list_language_library_sources() -> list[LibraryReadingMaterial]:
    return imports.list_library_materials()


@router.post("/documents/library", status_code=201)
async def import_language_library(payload: ReadingLibraryImport, store: Store) -> LanguageDocument:
    assert_learning_material("", upload=True)
    assert_learning_material(payload.material_id)
    title, filename, paragraphs = await asyncio.to_thread(
        imports.library_paragraphs, payload.material_id
    )
    return await imports.create_document(
        store,
        title=title,
        filename=filename,
        paragraphs=paragraphs,
        goal=payload.goal_prompt,
        method="library",
        reference=payload.material_id,
    )


@router.patch("/documents/{document_id}")
def update_language_reading_goal(
    document_id: str, payload: ReadingGoalInput, store: Store
) -> LanguageDocument:
    assert_learning_material_mutation(_grant_id(store, document_id))
    return store.update_goal(document_id, payload.goal_prompt)


@router.delete("/documents/{document_id}", status_code=204)
def delete_language_document(document_id: str, store: Store) -> Response:
    assert_learning_material_mutation(_grant_id(store, document_id))
    store.delete_document(document_id)
    return Response(status_code=204)


@router.get("/documents/{document_id}/articles/{article_id}")
def get_language_article(document_id: str, article: Article, store: Store) -> ArticleWorkspace:
    if document_id != article.document_id:
        raise MissingRecord("Article not found in this material.")
    translation = (
        translation_jobs.snapshot(store, article) if _feature_allowed("translation") else None
    )
    return ArticleWorkspace(
        document=store.document(document_id),
        article=article,
        quiz=store.latest_quiz(article.article_id) if _feature_allowed("quiz") else None,
        chat=store.chat_history(article.article_id),
        immersive_translation=ImmersiveTranslation(paragraphs=translation.paragraphs)
        if translation and translation.status == "done"
        else None,
        translation_progress=translation if translation and translation.status != "done" else None,
        translation_allowed=_feature_allowed("translation"),
        analysis_allowed=_feature_allowed("vocabulary") and _feature_allowed("translation"),
        quiz_allowed=_feature_allowed("quiz"),
    )


@router.put("/articles/{article_id}/position", status_code=204)
def save_language_reading_position(
    payload: ReadingPosition, article: Article, store: Store
) -> Response:
    store.save_position(article, payload)
    return Response(status_code=204)


@router.post("/articles/{article_id}/immersive-translation")
async def translate_language_paragraphs(article: Article, store: Store) -> ImmersiveTranslation:
    _require_feature("translation")
    return await translator.translate_paragraphs(store, article)


def _translation_stream(
    store: LanguageReadingStore, article: LanguageArticle, state: ArticleTranslationProgress
) -> StreamingResponse:
    return StreamingResponse(
        translation_jobs.events(store, article, state),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "private, no-store, no-transform",
            "Content-Encoding": "identity",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/articles/{article_id}/immersive-translation/stream")
async def stream_language_translation(
    article: Article, store: Store, payload: ReadingTranslationStart
) -> StreamingResponse:
    _require_feature("translation")
    state = await translation_jobs.start(store, article, payload.first_paragraph)
    return _translation_stream(store, article, state)


@router.get("/articles/{article_id}/immersive-translation/stream")
async def watch_language_translation(article: Article, store: Store) -> StreamingResponse:
    _require_feature("translation")
    state = await asyncio.to_thread(translation_jobs.snapshot, store, article)
    if not state:
        raise MissingRecord("No translation has started.")
    return _translation_stream(store, article, state)


@router.post("/articles/{article_id}/immersive-translation/{job_id}/cancel")
async def cancel_language_translation(
    job_id: str, article: Article, store: Store
) -> ArticleTranslationProgress:
    _require_feature("translation")
    await translation_jobs.cancel(store, article, job_id)
    state = await asyncio.to_thread(translation_jobs.snapshot, store, article)
    if not state:
        raise MissingRecord("No translation has started.")
    return state


@router.post("/articles/{article_id}/sentence-analysis")
async def analyze_language_sentence(
    payload: ReadingSentenceInput, article: Article, store: Store
) -> SentenceAnalysis:
    _require_feature("vocabulary")
    _require_feature("translation")
    return await sentence_analysis.analyze(
        store, article, payload.start, payload.sentence, force=payload.force
    )


@router.post("/articles/{article_id}/translate")
async def translate_language_selection(
    payload: ReadingTranslationInput, article: Article, store: Store
) -> TranslationResult:
    _require_feature("translation")
    return await translator.translate(store, article, payload.selection, payload.context_sentence)


@router.post("/articles/{article_id}/quiz/generate")
async def generate_language_quiz(article: Article, store: Store) -> QuizRecord:
    _require_feature("quiz")
    document = await asyncio.to_thread(store.document, article.document_id)
    return await quiz.start_guided_quiz(store, article, document.goal_prompt)


@router.post("/articles/{article_id}/quiz/{quiz_id}/questions/{question_id}/answer")
async def answer_language_question(
    quiz_id: str, question_id: str, payload: ReadingStepAnswer, article: Article, store: Store
) -> QuizRecord:
    _require_feature("quiz")
    return await quiz.submit_question_answer(
        store, article, quiz_id, question_id, payload.choice_index
    )


@router.post("/articles/{article_id}/quiz/{quiz_id}/next")
async def next_language_question(
    quiz_id: str, article: Article, store: Store, payload: ReadingNextStep | None = None
) -> QuizRecord:
    _require_feature("quiz")
    return await quiz.advance_next_question(
        store, article, quiz_id, payload.after_question_id if payload else None
    )


@router.post("/articles/{article_id}/chat")
async def ask_language_article(
    payload: ArticleChatInput, article: Article, store: Store
) -> list[ChatMessage]:
    return await chat.ask(store, article, payload.question, payload.quoted_text)
