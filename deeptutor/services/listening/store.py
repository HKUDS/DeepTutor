"""Session validation and JSON attachment persistence for listening data."""

import asyncio
import re

from fastapi import HTTPException
from pydantic import BaseModel, Field

from deeptutor.services.listening.schemas import (
    DictationProgress,
    ListeningCaptions,
    ListeningCaptionTrack,
    ListeningLocalMedia,
    ListeningMedia,
    ListeningSession,
    ListeningSpeechAnalysisMap,
)
from deeptutor.services.listening_speech import ListeningSpeechAnalysis
from deeptutor.services.session import get_session_store
from deeptutor.services.storage import get_attachment_store

LISTENING_SESSION_ID_RE = re.compile(r"listening_[0-9a-f]{32}")
CAPTION_ATTACHMENT_ID = "listening-captions"
CHECKPOINT_ATTACHMENT_ID = "listening-transcription"
REMOTE_CAPTION_ATTACHMENT_ID = "listening-platform-captions"
CAPTION_FILENAME = "track.json"
MAX_CAPTION_TRACK_BYTES = 8 * 1024 * 1024
SPEECH_ANALYSIS_ATTACHMENT_ID = "listening-speech-analyses"
SPEECH_ANALYSIS_FILENAME = "analyses.json"
MAX_SPEECH_ANALYSES_BYTES = 4 * 1024 * 1024
TRANSLATION_ATTACHMENT_ID = "listening-translations"
TRANSLATION_FILENAME = "translations.json"
MAX_TRANSLATIONS_BYTES = 4 * 1024 * 1024
DICTATION_ATTACHMENT_ID = "listening-dictation"
DICTATION_FILENAME = "progress.json"
MAX_DICTATION_BYTES = 2 * 1024 * 1024


def saved_listening_session(session: dict) -> ListeningSession:
    media = (session.get("preferences") or {}).get("listening_media")
    if media is None:
        raise HTTPException(404, detail="Listening session not found")
    return ListeningSession(session_id=session["id"], media=media)


async def require_listening_session_media(session_id: str) -> ListeningMedia:
    session = (
        await get_session_store().get_session(session_id)
        if LISTENING_SESSION_ID_RE.fullmatch(session_id)
        else None
    )
    if session is None or not (session.get("preferences") or {}).get("listening_media"):
        raise HTTPException(404, detail="Listening session not found")
    return saved_listening_session(session).media


async def require_listening_session(session_id: str) -> None:
    await require_listening_session_media(session_id)


async def _read_attachment_bytes(
    session_id: str, attachment_id: str, filename: str
) -> bytes | None:
    path = get_attachment_store().resolve_path(
        session_id=session_id, attachment_id=attachment_id, filename=filename
    )
    if path is None:
        return None
    try:
        return await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError:
        return None


async def _write_json_attachment(
    session_id: str,
    attachment_id: str,
    filename: str,
    data: bytes,
    *,
    max_bytes: int,
    too_large_detail: str,
) -> None:
    if len(data) > max_bytes:
        raise HTTPException(413, detail=too_large_detail)
    await get_attachment_store().put(
        session_id=session_id,
        attachment_id=attachment_id,
        filename=filename,
        data=data,
        mime_type="application/json",
    )


async def _clear_json_attachment(session_id: str, attachment_id: str, filename: str) -> None:
    store = get_attachment_store()
    if (
        store.resolve_path(session_id=session_id, attachment_id=attachment_id, filename=filename)
        is not None
    ):
        await store.put(
            session_id=session_id,
            attachment_id=attachment_id,
            filename=filename,
            data=b"null",
            mime_type="application/json",
        )


async def load_transcription_checkpoint(session_id: str, filename: str) -> bytes | None:
    return await _read_attachment_bytes(session_id, CHECKPOINT_ATTACHMENT_ID, filename)


async def save_transcription_checkpoint(session_id: str, filename: str, data: bytes) -> None:
    # Finish the atomic replace even if a sibling fails during this write.
    write = asyncio.create_task(
        _write_json_attachment(
            session_id,
            CHECKPOINT_ATTACHMENT_ID,
            filename,
            data,
            max_bytes=MAX_CAPTION_TRACK_BYTES,
            too_large_detail="The transcription checkpoint is too large",
        )
    )
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        await write
        raise


async def clear_transcription_checkpoints(session_id: str) -> None:
    await get_attachment_store().delete_attachment(session_id, CHECKPOINT_ATTACHMENT_ID)


def same_caption_cues(
    existing: ListeningCaptionTrack | None, incoming: ListeningCaptionTrack
) -> bool:
    if existing is None or len(existing.cues) != len(incoming.cues):
        return False
    return all(
        left.text == right.text
        and left.start_seconds == right.start_seconds
        and left.end_seconds == right.end_seconds
        for left, right in zip(existing.cues, incoming.cues, strict=True)
    )


async def load_platform_captions(session_id: str) -> ListeningCaptions | None:
    saved = await _read_attachment_bytes(session_id, REMOTE_CAPTION_ATTACHMENT_ID, CAPTION_FILENAME)
    if not saved:
        return None
    try:
        captions = ListeningCaptions.model_validate_json(saved)
    except ValueError:
        return None
    return captions if captions.cues else None


async def save_platform_captions(session_id: str, captions: ListeningCaptions) -> None:
    await _write_json_attachment(
        session_id,
        REMOTE_CAPTION_ATTACHMENT_ID,
        CAPTION_FILENAME,
        captions.model_dump_json().encode(),
        max_bytes=MAX_CAPTION_TRACK_BYTES,
        too_large_detail="The platform subtitle track is too large",
    )


async def load_caption_track_raw(session_id: str) -> ListeningCaptionTrack | None:
    saved = await _read_attachment_bytes(session_id, CAPTION_ATTACHMENT_ID, CAPTION_FILENAME)
    if saved is None or saved == b"null":
        return None
    return ListeningCaptionTrack.model_validate_json(saved)


async def write_caption_track_bytes(session_id: str, data: bytes) -> None:
    await get_attachment_store().put(
        session_id=session_id,
        attachment_id=CAPTION_ATTACHMENT_ID,
        filename=CAPTION_FILENAME,
        data=data,
        mime_type="application/json",
    )


async def clear_caption_track_raw(session_id: str) -> None:
    await _clear_json_attachment(session_id, CAPTION_ATTACHMENT_ID, CAPTION_FILENAME)


async def load_speech_analyses(session_id: str) -> dict[str, ListeningSpeechAnalysis]:
    saved = await _read_attachment_bytes(
        session_id, SPEECH_ANALYSIS_ATTACHMENT_ID, SPEECH_ANALYSIS_FILENAME
    )
    if not saved or saved == b"null":
        return {}
    try:
        return ListeningSpeechAnalysisMap.model_validate_json(saved).analyses
    except ValueError:
        return {}


async def save_speech_analyses(
    session_id: str, analyses: dict[str, ListeningSpeechAnalysis]
) -> None:
    payload = ListeningSpeechAnalysisMap(analyses=analyses).model_dump_json().encode()
    await _write_json_attachment(
        session_id,
        SPEECH_ANALYSIS_ATTACHMENT_ID,
        SPEECH_ANALYSIS_FILENAME,
        payload,
        max_bytes=MAX_SPEECH_ANALYSES_BYTES,
        too_large_detail="Speech analysis cache is too large",
    )


async def clear_speech_analyses(session_id: str) -> None:
    await _clear_json_attachment(
        session_id, SPEECH_ANALYSIS_ATTACHMENT_ID, SPEECH_ANALYSIS_FILENAME
    )


class CaptionTranslationCache(BaseModel):
    """Internal attachment shape. The public response exposes one language only."""

    selected: str = "zh"
    by_language: dict[str, dict[str, str]] = Field(default_factory=dict)


async def load_caption_translations(session_id: str) -> CaptionTranslationCache:
    saved = await _read_attachment_bytes(
        session_id, TRANSLATION_ATTACHMENT_ID, TRANSLATION_FILENAME
    )
    if saved and saved != b"null":
        try:
            return CaptionTranslationCache.model_validate_json(saved)
        except ValueError:
            pass
    return CaptionTranslationCache()


async def save_caption_translations(session_id: str, cache: CaptionTranslationCache) -> None:
    payload = cache.model_dump_json().encode()
    await _write_json_attachment(
        session_id,
        TRANSLATION_ATTACHMENT_ID,
        TRANSLATION_FILENAME,
        payload,
        max_bytes=MAX_TRANSLATIONS_BYTES,
        too_large_detail="Subtitle translation cache is too large",
    )


async def clear_caption_translations_storage(session_id: str) -> None:
    await _clear_json_attachment(session_id, TRANSLATION_ATTACHMENT_ID, TRANSLATION_FILENAME)


async def load_dictation_progress(session_id: str) -> DictationProgress | None:
    saved = await _read_attachment_bytes(session_id, DICTATION_ATTACHMENT_ID, DICTATION_FILENAME)
    if not saved or saved == b"null":
        return None
    try:
        return DictationProgress.model_validate_json(saved)
    except ValueError:
        return None


async def save_dictation_progress(session_id: str, progress: DictationProgress) -> None:
    await _write_json_attachment(
        session_id,
        DICTATION_ATTACHMENT_ID,
        DICTATION_FILENAME,
        progress.model_dump_json().encode(),
        max_bytes=MAX_DICTATION_BYTES,
        too_large_detail="Dictation progress is too large",
    )


def resolve_local_media_path(session_id: str, media: ListeningLocalMedia):
    return get_attachment_store().resolve_path(
        session_id=session_id, attachment_id=media.attachment_id, filename="media"
    )
