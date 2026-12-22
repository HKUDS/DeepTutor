"""Speech analysis and subtitle translation endpoints."""

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from deeptutor.services.listening.schemas import (
    AnalyzeListeningSpeechRequest,
    ListeningSpeechAnalysisMap,
    ListeningSpeechAnalysisResult,
    ListeningTranslationMap,
    TranslateListeningCaptionsRequest,
)
from deeptutor.services.listening.store import (
    load_speech_analyses,
    require_listening_session,
    save_speech_analyses,
)
from deeptutor.services.listening.translation_jobs import (
    cancel_translation_job,
    clear_caption_translations,
    start_or_attach_translation_job,
    subscribe_or_snapshot_translations,
    translation_snapshot,
)
from deeptutor.services.listening_speech import (
    analyze_listening_sentence,
    normalize_speech_sentence,
)
from deeptutor.services.listening_translation import normalize_translation_sentence
from deeptutor.services.llm.exceptions import LLMConfigError, LLMError

router = APIRouter()


@router.get("/sessions/{session_id}/speech-analyses")
async def get_listening_speech_analyses(
    session_id: str, response: Response
) -> ListeningSpeechAnalysisMap:
    await require_listening_session(session_id)
    response.headers["Cache-Control"] = "private, no-store"
    return ListeningSpeechAnalysisMap(analyses=await load_speech_analyses(session_id))


@router.post("/sessions/{session_id}/speech-analyses")
async def analyze_listening_speech(
    session_id: str, payload: AnalyzeListeningSpeechRequest
) -> ListeningSpeechAnalysisResult:
    await require_listening_session(session_id)
    key = normalize_speech_sentence(payload.sentence)
    if not key:
        raise HTTPException(400, detail="Sentence must not be empty")

    analyses = await load_speech_analyses(session_id)
    existing = analyses.get(key)
    if not payload.force and existing is not None and existing.language == payload.language:
        return ListeningSpeechAnalysisResult(key=key, analysis=existing, cached=True)

    try:
        analysis = await analyze_listening_sentence(
            key,
            previous_sentences=payload.previous_sentences,
            next_sentences=payload.next_sentences,
            language=payload.language,
        )
    except LLMConfigError as exc:
        raise HTTPException(503, detail="No LLM model is configured for speech analysis") from exc
    except (LLMError, RuntimeError, ValueError) as exc:
        raise HTTPException(502, detail="Speech analysis is unavailable right now") from exc

    analyses[key] = analysis
    await save_speech_analyses(session_id, analyses)
    return ListeningSpeechAnalysisResult(key=key, analysis=analysis, cached=False)


@router.get("/sessions/{session_id}/translations")
async def get_listening_translations(
    session_id: str, response: Response, target_language: str | None = None
) -> ListeningTranslationMap:
    await require_listening_session(session_id)
    response.headers["Cache-Control"] = "private, no-store"
    translations, job = await translation_snapshot(session_id, target_language)
    active = job is not None
    return ListeningTranslationMap(
        translations=translations,
        active=active,
        completed=job.completed if active and job is not None else len(translations),
        total=job.total if active and job is not None else len(translations),
    )


@router.delete("/sessions/{session_id}/translations", status_code=204)
async def clear_listening_translations(session_id: str) -> None:
    await require_listening_session(session_id)
    await clear_caption_translations(session_id)


@router.post("/sessions/{session_id}/translations/cancel", status_code=204)
async def cancel_listening_translations(
    session_id: str, target_language: str | None = None
) -> None:
    await require_listening_session(session_id)
    await cancel_translation_job(session_id, target_language)


@router.get("/sessions/{session_id}/translations/stream")
async def subscribe_listening_translations(
    session_id: str,
    request: Request,
    target_language: str | None = None,
) -> StreamingResponse:
    await require_listening_session(session_id)
    return await subscribe_or_snapshot_translations(session_id, request, target_language)


@router.post("/sessions/{session_id}/translations/stream")
async def stream_listening_translations(
    session_id: str,
    payload: TranslateListeningCaptionsRequest,
    request: Request,
) -> StreamingResponse:
    await require_listening_session(session_id)

    ordered_unique: list[str] = []
    seen: set[str] = set()
    for raw in payload.sentences:
        key = normalize_translation_sentence(raw)
        if key and key not in seen:
            seen.add(key)
            ordered_unique.append(key)

    if not ordered_unique:
        raise HTTPException(400, detail="Provide at least one non-empty subtitle sentence")

    return await start_or_attach_translation_job(
        session_id,
        ordered_unique,
        target_language=payload.target_language,
        force=payload.force,
        request=request,
    )
