"""Caption track CRUD, remote subtitle fetching, and STT transcription endpoints."""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from deeptutor.services.listening.remote_captions import fetch_remote_captions
from deeptutor.services.listening.schemas import (
    ListeningAudioLink,
    ListeningCaptionRequest,
    ListeningCaptions,
    ListeningCaptionTrack,
    ListeningLocalMedia,
    ListeningSource,
    ListeningTranscriptionStatus,
    TranscribeListeningCaptionsRequest,
)
from deeptutor.services.listening.store import (
    MAX_CAPTION_TRACK_BYTES,
    clear_caption_track_raw,
    clear_speech_analyses,
    clear_transcription_checkpoints,
    load_caption_track_raw,
    load_platform_captions,
    require_listening_session,
    require_listening_session_media,
    resolve_local_media_path,
    same_caption_cues,
    save_platform_captions,
    write_caption_track_bytes,
)
from deeptutor.services.listening.transcription_jobs import (
    cancel_transcription_job,
    get_active_transcription_job,
    start_or_attach_transcription_job,
    subscribe_or_snapshot_transcription,
)
from deeptutor.services.listening.translation_jobs import clear_caption_translations

router = APIRouter()


@router.post("/captions", response_model_exclude_none=True)
async def get_listening_captions(payload: ListeningCaptionRequest) -> ListeningCaptions:
    session_id = payload.session_id
    if session_id is None:
        return await fetch_remote_captions(payload.url)

    media = await require_listening_session_media(session_id)
    if not isinstance(media, ListeningSource) or media.original_url != payload.url:
        raise HTTPException(400, detail="Video does not match this listening session")
    saved = await load_platform_captions(session_id)
    if saved is not None:
        return saved

    captions = await fetch_remote_captions(media.original_url)
    if captions.cues:
        await save_platform_captions(session_id, captions)
    return captions


@router.get("/sessions/{session_id}/captions")
async def get_listening_caption_track(
    session_id: str, response: Response
) -> ListeningCaptionTrack | None:
    await require_listening_session(session_id)
    response.headers["Cache-Control"] = "private, no-store"
    return await load_caption_track_raw(session_id)


@router.put("/sessions/{session_id}/captions", status_code=204)
async def save_listening_caption_track(session_id: str, track: ListeningCaptionTrack) -> None:
    await require_listening_session(session_id)
    await cancel_transcription_job(session_id)
    data = track.model_dump_json().encode()
    if len(data) > MAX_CAPTION_TRACK_BYTES:
        raise HTTPException(413, detail="The subtitle track is too large")
    existing = await load_caption_track_raw(session_id)
    await write_caption_track_bytes(session_id, data)
    if same_caption_cues(existing, track):
        return
    await clear_transcription_checkpoints(session_id)
    if existing is not None:
        await clear_speech_analyses(session_id)
        await clear_caption_translations(session_id)


@router.delete("/sessions/{session_id}/captions", status_code=204)
async def remove_listening_caption_track(session_id: str) -> None:
    await require_listening_session(session_id)
    await cancel_transcription_job(session_id)
    await clear_transcription_checkpoints(session_id)
    await clear_caption_track_raw(session_id)
    await clear_speech_analyses(session_id)
    await clear_caption_translations(session_id)


@router.get("/sessions/{session_id}/captions/transcribe")
async def get_listening_transcription_status(
    session_id: str, response: Response
) -> ListeningTranscriptionStatus:
    await require_listening_session(session_id)
    response.headers["Cache-Control"] = "private, no-store"
    job = get_active_transcription_job(session_id)
    if job is not None:
        return ListeningTranscriptionStatus(
            active=True,
            stage=job.stage,
            completed=job.completed,
            total=job.total,
        )
    return ListeningTranscriptionStatus()


@router.post("/sessions/{session_id}/captions/transcribe/cancel", status_code=204)
async def cancel_listening_transcription(session_id: str) -> None:
    await require_listening_session(session_id)
    await cancel_transcription_job(session_id)


@router.get("/sessions/{session_id}/captions/transcribe/stream")
async def subscribe_listening_transcription(
    session_id: str,
    request: Request,
) -> StreamingResponse:
    await require_listening_session(session_id)
    return await subscribe_or_snapshot_transcription(session_id, request)


@router.post("/sessions/{session_id}/captions/transcribe/stream")
async def stream_listening_transcription(
    session_id: str,
    request: Request,
    payload: TranscribeListeningCaptionsRequest | None = None,
) -> StreamingResponse:
    media = await require_listening_session_media(session_id)
    if not isinstance(media, (ListeningLocalMedia, ListeningAudioLink)):
        raise HTTPException(
            400,
            detail="AI caption generation is only available for uploaded media or direct audio links",
        )

    local_path: Path | None = None
    if isinstance(media, ListeningLocalMedia):
        local_path = resolve_local_media_path(session_id, media)
        if local_path is None or not local_path.is_file():
            raise HTTPException(404, detail="Listening file not found")

    return start_or_attach_transcription_job(
        session_id,
        media,
        local_path=local_path,
        language=payload.language if payload else None,
        request=request,
    )
