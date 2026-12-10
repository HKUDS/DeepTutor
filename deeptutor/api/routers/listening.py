"""Import listening sessions and fetch subtitle cues independently of playback."""

import asyncio
from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
from typing import Annotated, Literal, Self
from urllib.parse import SplitResult, parse_qs, unquote, urlencode, urljoin, urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
import httpx
from pydantic import BaseModel, Field, model_validator

from deeptutor.multi_user.context import get_current_user
from deeptutor.services.listening_speech import (
    ListeningSpeechAnalysis,
    analyze_listening_sentence,
    normalize_speech_sentence,
)
from deeptutor.services.listening_transcription import (
    ListeningTranscriptionError,
    download_remote_audio_to_temp,
    generated_caption_filename,
    probe_listening_stt_ready,
    transcribe_media_file,
)
from deeptutor.services.listening_translation import (
    DEFAULT_TRANSLATION_BATCH_SIZE,
    normalize_translation_sentence,
    stream_translate_listening_batch,
)
from deeptutor.services.llm.exceptions import LLMConfigError, LLMError
from deeptutor.services.session import get_session_store
from deeptutor.services.storage import get_attachment_store
from deeptutor.services.workspace.context import current_workspace_id
from deeptutor.utils.document_validator import DocumentValidator

router = APIRouter()

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
_BILIBILI_HOSTS = {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}
_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_BILIBILI_PATH = re.compile(r"/video/(BV[A-Za-z0-9]{10})/?", re.IGNORECASE | re.ASCII)
_SHORT_PATH = re.compile(r"/[A-Za-z0-9]{1,64}/?")
_REDIRECTS = {301, 302, 303, 307, 308}
_MAX_JSON_BYTES = 4 * 1024 * 1024
_LISTENING_SESSION_ID = re.compile(r"listening_[0-9a-f]{32}")
_CAPTION_ATTACHMENT_ID = "listening-captions"
_CAPTION_FILENAME = "track.json"
_MAX_CAPTION_TRACK_BYTES = 8 * 1024 * 1024
_SPEECH_ANALYSIS_ATTACHMENT_ID = "listening-speech-analyses"
_SPEECH_ANALYSIS_FILENAME = "analyses.json"
_MAX_SPEECH_ANALYSES_BYTES = 4 * 1024 * 1024
_TRANSLATION_ATTACHMENT_ID = "listening-translations"
_TRANSLATION_FILENAME = "translations.json"
_MAX_TRANSLATIONS_BYTES = 4 * 1024 * 1024
_AUDIO_LINK_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".flac": "audio/flac",
}
_UPLOAD_TYPES = {
    **_AUDIO_LINK_TYPES,
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".caf": "audio/x-caf",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".ogv": "video/ogg",
    ".avi": "video/x-msvideo",
}


class ImportLink(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class ListeningSource(BaseModel):
    provider: Literal["youtube", "bilibili"]
    video_id: str
    page: int = 1
    start_seconds: float = 0
    original_url: str


class ListeningAudioLink(BaseModel):
    provider: Literal["audio-link"] = "audio-link"
    name: str
    url: str


class ListeningLocalMedia(BaseModel):
    provider: Literal["local"] = "local"
    kind: Literal["audio", "video"]
    name: str
    media_type: str
    attachment_id: str


ListeningMedia = Annotated[
    ListeningSource | ListeningAudioLink | ListeningLocalMedia, Field(discriminator="provider")
]


class ListeningSession(BaseModel):
    session_id: str
    media: ListeningMedia


class CaptionCue(BaseModel):
    start_seconds: float
    text: str
    end_seconds: float | None = None


class ListeningCaptions(BaseModel):
    language: str = ""
    cues: list[CaptionCue] = Field(default_factory=list)


class ImportedCaptionCue(CaptionCue):
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_time_range(self) -> Self:
        if self.end_seconds <= self.start_seconds:
            raise ValueError("A caption must end after it starts")
        return self


class ListeningCaptionTrack(BaseModel):
    name: str = Field(max_length=255, pattern=r"(?i)\.(vtt|srt)$")
    cues: list[ImportedCaptionCue] = Field(min_length=1)
    offset_seconds: float = Field(default=0, ge=-3600, le=3600, allow_inf_nan=False)


class AnalyzeListeningSpeechRequest(BaseModel):
    sentence: str = Field(min_length=1, max_length=1000)
    previous_sentences: list[str] = Field(default_factory=list, max_length=2)
    next_sentences: list[str] = Field(default_factory=list, max_length=2)
    language: str = Field(default="zh", max_length=32)
    force: bool = False


class ListeningSpeechAnalysisMap(BaseModel):
    analyses: dict[str, ListeningSpeechAnalysis] = Field(default_factory=dict)


class ListeningSpeechAnalysisResult(BaseModel):
    key: str
    analysis: ListeningSpeechAnalysis
    cached: bool = False


class ListeningTranslationMap(BaseModel):
    translations: dict[str, str] = Field(default_factory=dict)
    active: bool = False
    completed: int = 0
    total: int = 0


class TranslateListeningCaptionsRequest(BaseModel):
    sentences: list[str] = Field(min_length=1, max_length=2000)
    target_language: str = Field(default="zh", max_length=32)
    force: bool = False


class TranscribeListeningCaptionsRequest(BaseModel):
    language: str | None = Field(default=None, max_length=32)


class ListeningTranscriptionStatus(BaseModel):
    active: bool = False
    stage: Literal["idle", "downloading", "extracting", "transcribing"] = "idle"
    completed: int = 0
    total: int = 0


def _split_url(value: str) -> SplitResult:
    url = urlsplit(value.strip())
    if (
        url.scheme not in {"http", "https"}
        or url.username is not None
        or url.password is not None
        or url.netloc.lower() != url.hostname
    ):
        raise ValueError("Invalid video link")
    return url


def _start_time(value: str) -> float | None:
    if re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,6})?", value):
        return float(value)
    match = re.fullmatch(r"(?:([0-9]{1,5})h)?(?:([0-9]{1,5})m)?(?:([0-9]{1,5})s)?", value, re.I)
    if match and any(match.groups()):
        hours, minutes, seconds = (int(part or 0) for part in match.groups())
        return float(hours * 3600 + minutes * 60 + seconds)
    return None


def _link_position(url: SplitResult) -> tuple[int | None, float | None]:
    query = parse_qs(url.query)
    page = query.get("p", [""])[0]
    part = int(page) if re.fullmatch(r"[1-9][0-9]{0,8}", page) else None
    fragment = parse_qs(url.fragment)
    for value in (query.get("t"), query.get("start"), fragment.get("t")):
        if value and (start := _start_time(value[0])) is not None:
            return part, start
    return part, None


def _source(
    value: str, *, position: tuple[int | None, float | None] = (None, None)
) -> ListeningSource:
    url = _split_url(value)
    page, start = _link_position(url)
    if position[0] is not None:
        page = position[0]
    if position[1] is not None:
        start = position[1]
    start = start or 0
    if url.hostname in _YOUTUBE_HOSTS:
        if url.hostname == "youtu.be":
            path = re.fullmatch(r"/([A-Za-z0-9_-]{11})/?", url.path)
            video_id = path[1] if path else ""
        elif url.path.rstrip("/") == "/watch":
            video_id = parse_qs(url.query).get("v", [""])[0]
        else:
            path = re.fullmatch(r"/shorts/([A-Za-z0-9_-]{11})/?", url.path)
            video_id = path[1] if path else ""
        if _YOUTUBE_ID.fullmatch(video_id):
            params: dict[str, str | int] = {"v": video_id}
            if int(start):
                params["t"] = int(start)
            return ListeningSource(
                provider="youtube",
                video_id=video_id,
                start_seconds=int(start),
                original_url=f"https://www.youtube.com/watch?{urlencode(params)}",
            )
    if url.hostname in _BILIBILI_HOSTS and (path := _BILIBILI_PATH.fullmatch(url.path)):
        video_id = f"BV{path[1][2:]}"
        params = {}
        if page and page > 1:
            params["p"] = page
        if start:
            params["t"] = str(int(start)) if start.is_integer() else str(start)
        suffix = f"?{urlencode(params)}" if params else ""
        return ListeningSource(
            provider="bilibili",
            video_id=video_id,
            page=page or 1,
            start_seconds=start,
            original_url=f"https://www.bilibili.com/video/{video_id}/{suffix}",
        )
    raise ValueError("Unsupported YouTube or Bilibili video link")


async def _resolve_short_link(value: str) -> ListeningSource:
    url = _split_url(value)
    position = _link_position(url)
    async with httpx.AsyncClient(timeout=6, follow_redirects=False) as client:
        for _ in range(3):
            if url.hostname != "b23.tv" or not _SHORT_PATH.fullmatch(url.path):
                break
            # Fetch only the fixed short-link origin. Never request the destination.
            short_url = f"https://b23.tv{url.path}"
            async with client.stream("GET", short_url) as response:
                target = response.headers.get("location")
                if not target or response.status_code not in _REDIRECTS:
                    break
            destination = urljoin(short_url, target)
            url = _split_url(destination)
            if url.hostname in _BILIBILI_HOSTS:
                return _source(destination, position=position)
    raise ValueError("Bilibili short link could not be resolved")


@router.post("/resolve")
async def resolve_listening_link(payload: ImportLink) -> ListeningSource:
    try:
        url = _split_url(payload.url)
        if url.hostname == "b23.tv":
            try:
                return await _resolve_short_link(payload.url)
            except (ValueError, httpx.HTTPError) as exc:
                raise HTTPException(
                    502, detail="Bilibili short link could not be resolved"
                ) from exc
        return _source(payload.url)
    except ValueError as exc:
        raise HTTPException(400, detail="Unsupported YouTube or Bilibili video link") from exc


def _audio_link(value: str) -> ListeningAudioLink | None:
    try:
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or any(ord(char) < 32 for char in value)
        ):
            return None
        name = unquote(url.path.rsplit("/", 1)[-1])
        if PurePosixPath(name).suffix.lower() in _AUDIO_LINK_TYPES:
            return ListeningAudioLink(name=name, url=value)
    except ValueError:
        pass
    return None


def _upload_media(file: UploadFile, kind: Literal["audio", "video"]) -> ListeningLocalMedia:
    name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    supplied_type = (file.content_type or "").partition(";")[0].strip().lower()
    allowed_types = _UPLOAD_TYPES.values()
    media_type = _UPLOAD_TYPES.get(PurePosixPath(name).suffix.lower(), "")
    if supplied_type in allowed_types and supplied_type.startswith(f"{kind}/"):
        media_type = supplied_type
    if not name or not media_type.startswith(f"{kind}/") or not file.size:
        raise HTTPException(415, detail="Choose a supported nonempty audio or video file")
    if file.size > DocumentValidator.MAX_FILE_SIZE:
        raise HTTPException(413, detail="Listening media exceeds the 200 MB upload limit")
    return ListeningLocalMedia(
        kind=kind, name=name, media_type=media_type, attachment_id=uuid4().hex
    )


def _saved_listening_session(session: dict) -> ListeningSession:
    media = (session.get("preferences") or {}).get("listening_media")
    if media is None:
        raise HTTPException(404, detail="Listening session not found")
    return ListeningSession(session_id=session["id"], media=media)


@router.post("/sessions", status_code=201)
async def create_listening_session(
    request_id: Annotated[UUID, Form()],
    url: Annotated[str | None, Form(max_length=2048)] = None,
    kind: Annotated[Literal["audio", "video"] | None, Form()] = None,
    file: Annotated[UploadFile | None, File()] = None,
) -> ListeningSession:
    url = (url or "").strip()
    if bool(url) == bool(file) or (file is not None and kind is None):
        raise HTTPException(400, detail="Provide one media link or one audio or video file")

    identity = json.dumps([get_current_user().id, current_workspace_id(), request_id.hex]).encode()
    session_id = f"listening_{hashlib.sha256(identity).hexdigest()[:32]}"
    store = get_session_store()
    existing = await store.get_session(session_id)
    if existing is not None:
        return _saved_listening_session(existing)

    if file is not None and kind is not None:
        media = _upload_media(file, kind)
        attachments = get_attachment_store()
        await attachments.put_file(
            session_id=session_id,
            attachment_id=media.attachment_id,
            filename="media",
            file=file.file,
        )
    else:
        media = _audio_link(url) or await resolve_listening_link(ImportLink(url=url))

    if isinstance(media, ListeningSource):
        platform = "YouTube" if media.provider == "youtube" else "Bilibili"
        title = f"{platform} · {media.video_id}"
    else:
        title = media.name
    try:
        saved = await store.create_session(
            title=title,
            session_id=session_id,
            preferences={"listening_media": media.model_dump()},
        )
    except Exception:
        # A concurrent retry can win the insert. Its file uses a different
        # attachment id, so rolling back this upload cannot remove the winner.
        saved = await store.get_session(session_id)
        if isinstance(media, ListeningLocalMedia):
            saved_media = ((saved or {}).get("preferences") or {}).get("listening_media") or {}
            if saved_media.get("attachment_id") != media.attachment_id:
                await get_attachment_store().delete_attachment(session_id, media.attachment_id)
        if saved is None:
            raise
    return _saved_listening_session(saved)


@router.get("/sessions/{session_id}/media", response_class=FileResponse)
@router.head("/sessions/{session_id}/media", include_in_schema=False)
async def get_listening_media(session_id: str) -> FileResponse:
    session = (
        await get_session_store().get_session(session_id)
        if _LISTENING_SESSION_ID.fullmatch(session_id)
        else None
    )
    media = _saved_listening_session(session).media if session is not None else None
    if not isinstance(media, ListeningLocalMedia):
        raise HTTPException(404, detail="Listening file not found")
    path = get_attachment_store().resolve_path(
        session_id=session_id, attachment_id=media.attachment_id, filename="media"
    )
    if path is None:
        raise HTTPException(404, detail="Listening file not found")
    return FileResponse(
        path,
        media_type=media.media_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


async def _require_listening_session_media(session_id: str) -> ListeningMedia:
    session = (
        await get_session_store().get_session(session_id)
        if _LISTENING_SESSION_ID.fullmatch(session_id)
        else None
    )
    if session is None or not (session.get("preferences") or {}).get("listening_media"):
        raise HTTPException(404, detail="Listening session not found")
    return _saved_listening_session(session).media


async def _require_listening_session(session_id: str) -> None:
    await _require_listening_session_media(session_id)


async def _load_caption_track_raw(session_id: str) -> ListeningCaptionTrack | None:
    path = get_attachment_store().resolve_path(
        session_id=session_id, attachment_id=_CAPTION_ATTACHMENT_ID, filename=_CAPTION_FILENAME
    )
    if path is None:
        return None
    try:
        saved = await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError:
        return None
    return None if saved == b"null" else ListeningCaptionTrack.model_validate_json(saved)


async def _load_speech_analyses(session_id: str) -> dict[str, ListeningSpeechAnalysis]:
    path = get_attachment_store().resolve_path(
        session_id=session_id,
        attachment_id=_SPEECH_ANALYSIS_ATTACHMENT_ID,
        filename=_SPEECH_ANALYSIS_FILENAME,
    )
    if path is None:
        return {}
    try:
        saved = await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError:
        return {}
    if not saved or saved == b"null":
        return {}
    try:
        return ListeningSpeechAnalysisMap.model_validate_json(saved).analyses
    except ValueError:
        return {}


async def _save_speech_analyses(
    session_id: str, analyses: dict[str, ListeningSpeechAnalysis]
) -> None:
    payload = ListeningSpeechAnalysisMap(analyses=analyses).model_dump_json().encode()
    if len(payload) > _MAX_SPEECH_ANALYSES_BYTES:
        raise HTTPException(413, detail="Speech analysis cache is too large")
    await get_attachment_store().put(
        session_id=session_id,
        attachment_id=_SPEECH_ANALYSIS_ATTACHMENT_ID,
        filename=_SPEECH_ANALYSIS_FILENAME,
        data=payload,
        mime_type="application/json",
    )


async def _clear_speech_analyses(session_id: str) -> None:
    store = get_attachment_store()
    if (
        store.resolve_path(
            session_id=session_id,
            attachment_id=_SPEECH_ANALYSIS_ATTACHMENT_ID,
            filename=_SPEECH_ANALYSIS_FILENAME,
        )
        is not None
    ):
        await store.put(
            session_id=session_id,
            attachment_id=_SPEECH_ANALYSIS_ATTACHMENT_ID,
            filename=_SPEECH_ANALYSIS_FILENAME,
            data=b"null",
            mime_type="application/json",
        )


async def _load_caption_translations(session_id: str) -> dict[str, str]:
    path = get_attachment_store().resolve_path(
        session_id=session_id,
        attachment_id=_TRANSLATION_ATTACHMENT_ID,
        filename=_TRANSLATION_FILENAME,
    )
    if path is None:
        return {}
    try:
        saved = await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError:
        return {}
    if not saved or saved == b"null":
        return {}
    try:
        return ListeningTranslationMap.model_validate_json(saved).translations
    except ValueError:
        return {}


async def _save_caption_translations(session_id: str, translations: dict[str, str]) -> None:
    payload = ListeningTranslationMap(translations=translations).model_dump_json().encode()
    if len(payload) > _MAX_TRANSLATIONS_BYTES:
        raise HTTPException(413, detail="Subtitle translation cache is too large")
    await get_attachment_store().put(
        session_id=session_id,
        attachment_id=_TRANSLATION_ATTACHMENT_ID,
        filename=_TRANSLATION_FILENAME,
        data=payload,
        mime_type="application/json",
    )


async def _clear_caption_translations(session_id: str) -> None:
    await _cancel_translation_job(session_id)
    store = get_attachment_store()
    if (
        store.resolve_path(
            session_id=session_id,
            attachment_id=_TRANSLATION_ATTACHMENT_ID,
            filename=_TRANSLATION_FILENAME,
        )
        is not None
    ):
        await store.put(
            session_id=session_id,
            attachment_id=_TRANSLATION_ATTACHMENT_ID,
            filename=_TRANSLATION_FILENAME,
            data=b"null",
            mime_type="application/json",
        )


@dataclass
class _TranslationJob:
    session_id: str
    total: int
    completed: int
    status: Literal["running", "done", "error", "cancelled"] = "running"
    error_code: str | None = None
    error_message: str | None = None
    task: asyncio.Task[None] | None = None
    subscribers: set[asyncio.Queue[dict | None]] = field(default_factory=set)

    def broadcast(self, event: dict | None) -> None:
        for queue in list(self.subscribers):
            queue.put_nowait(event)


_ACTIVE_TRANSLATION_JOBS: dict[str, _TranslationJob] = {}


async def _cancel_translation_job(session_id: str) -> None:
    job = _ACTIVE_TRANSLATION_JOBS.pop(session_id, None)
    if job is None:
        return
    job.status = "cancelled"
    if job.task is not None and not job.task.done():
        job.task.cancel()
        try:
            await job.task
        except asyncio.CancelledError:
            pass
    job.broadcast(None)


async def _run_translation_job(
    job: _TranslationJob,
    ordered_unique: list[str],
    pending: list[str],
    saved: dict[str, str],
    target_language: str,
) -> None:
    index_by_key = {key: idx for idx, key in enumerate(ordered_unique)}
    batch_size = max(1, DEFAULT_TRANSLATION_BATCH_SIZE)
    unsaved_count = 0

    try:
        for offset in range(0, len(pending), batch_size):
            batch = pending[offset : offset + batch_size]
            first_pos = index_by_key[batch[0]]
            previous_context = ordered_unique[max(0, first_pos - 2) : first_pos]

            async for pos, translated in stream_translate_listening_batch(
                batch,
                previous_context=previous_context,
                target_language=target_language,
            ):
                if not (1 <= pos <= len(batch)) or not translated:
                    continue
                key = batch[pos - 1]
                saved[key] = translated
                unsaved_count += 1
                job.completed = min(job.completed + 1, job.total)

                if unsaved_count >= 5:
                    await _save_caption_translations(job.session_id, saved)
                    unsaved_count = 0

                job.broadcast(
                    {
                        "type": "batch",
                        "translations": {key: translated},
                        "completed": job.completed,
                        "total": job.total,
                    }
                )

            if unsaved_count > 0:
                await _save_caption_translations(job.session_id, saved)
                unsaved_count = 0

        job.status = "done"
        job.broadcast({"type": "done", "total": job.total, "completed": job.completed})
    except asyncio.CancelledError:
        if unsaved_count > 0:
            await _save_caption_translations(job.session_id, saved)
        job.status = "cancelled"
        raise
    except LLMConfigError:
        if unsaved_count > 0:
            await _save_caption_translations(job.session_id, saved)
        job.status = "error"
        job.error_code = "no_model"
        job.error_message = "No LLM model is configured for subtitle translation"
        job.broadcast({"type": "error", "code": job.error_code, "message": job.error_message})
    except (LLMError, RuntimeError, ValueError):
        if unsaved_count > 0:
            await _save_caption_translations(job.session_id, saved)
        job.status = "error"
        job.error_code = "translation_failed"
        job.error_message = "Subtitle translation is unavailable right now"
        job.broadcast({"type": "error", "code": job.error_code, "message": job.error_message})
    finally:
        if _ACTIVE_TRANSLATION_JOBS.get(job.session_id) is job:
            _ACTIVE_TRANSLATION_JOBS.pop(job.session_id, None)
        job.broadcast(None)


def _subscribe_translation_job(
    job: _TranslationJob,
    request: Request,
    *,
    initial_translations: dict[str, str] | None = None,
) -> StreamingResponse:
    queue: asyncio.Queue[dict | None] = asyncio.Queue()
    job.subscribers.add(queue)
    initial_completed = job.completed
    initial_total = job.total

    async def _stream():
        try:
            yield _sse_event(
                {"type": "start", "total": initial_total, "completed": initial_completed}
            )
            if initial_translations:
                yield _sse_event(
                    {
                        "type": "batch",
                        "translations": initial_translations,
                        "completed": initial_completed,
                        "total": initial_total,
                    }
                )
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=1.0)
                except TimeoutError:
                    continue
                if event is None:
                    return
                yield _sse_event(event)
        finally:
            job.subscribers.discard(queue)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            # Prevent Next.js proxy from gzip-buffering SSE chunks until the stream closes.
            "Cache-Control": "no-cache, no-transform",
            "Content-Encoding": "identity",
            "X-Accel-Buffering": "no",
        },
    )


def _same_caption_cues(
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


@dataclass
class _TranscriptionJob:
    session_id: str
    stage: Literal["downloading", "extracting", "transcribing"] = "extracting"
    completed: int = 0
    total: int = 0
    status: Literal["running", "done", "error", "cancelled"] = "running"
    error_code: str | None = None
    error_message: str | None = None
    track: ListeningCaptionTrack | None = None
    task: asyncio.Task[None] | None = None
    subscribers: set[asyncio.Queue[dict | None]] = field(default_factory=set)

    def broadcast(self, event: dict | None) -> None:
        for queue in list(self.subscribers):
            queue.put_nowait(event)


_ACTIVE_TRANSCRIPTION_JOBS: dict[str, _TranscriptionJob] = {}


async def _cancel_transcription_job(session_id: str) -> None:
    job = _ACTIVE_TRANSCRIPTION_JOBS.pop(session_id, None)
    if job is None:
        return
    job.status = "cancelled"
    if job.task is not None and not job.task.done():
        job.task.cancel()
        try:
            await job.task
        except asyncio.CancelledError:
            pass
    job.broadcast(None)


async def _persist_caption_track(session_id: str, track: ListeningCaptionTrack) -> None:
    data = track.model_dump_json().encode()
    if len(data) > _MAX_CAPTION_TRACK_BYTES:
        raise ListeningTranscriptionError(
            "captions_too_large",
            "The generated subtitle track is too large to save.",
        )
    existing = await _load_caption_track_raw(session_id)
    await get_attachment_store().put(
        session_id=session_id,
        attachment_id=_CAPTION_ATTACHMENT_ID,
        filename=_CAPTION_FILENAME,
        data=data,
        mime_type="application/json",
    )
    if existing is not None and not _same_caption_cues(existing, track):
        await _clear_speech_analyses(session_id)
        await _clear_caption_translations(session_id)


async def _run_transcription_job(
    job: _TranscriptionJob,
    media: ListeningLocalMedia | ListeningAudioLink,
    *,
    local_path: Path | None = None,
    language: str | None = None,
) -> None:
    temp_path: Path | None = None
    try:
        probe_listening_stt_ready()

        if isinstance(media, ListeningAudioLink):
            job.stage = "downloading"
            job.broadcast({"type": "progress", "stage": "downloading", "completed": 0, "total": 0})
            temp_path = await download_remote_audio_to_temp(media.url)
            source_path = temp_path
        else:
            if local_path is None or not local_path.is_file():
                raise ListeningTranscriptionError(
                    "media_missing",
                    "The uploaded media file could not be found on the server.",
                )
            source_path = local_path

        def _on_progress(stage: str, completed: int, total: int) -> None:
            if stage in {"extracting", "transcribing"}:
                job.stage = stage  # type: ignore[assignment]
            job.completed = completed
            job.total = total
            job.broadcast(
                {
                    "type": "progress",
                    "stage": job.stage,
                    "completed": completed,
                    "total": total,
                }
            )

        stem = Path(media.name or "listening").stem.strip() or "listening"
        rebased = await transcribe_media_file(
            source_path,
            stem=stem,
            language=(language or "").strip() or None,
            on_progress=_on_progress,
        )
        if not rebased:
            raise ListeningTranscriptionError(
                "no_speech",
                "No recognizable speech was found in this media.",
            )

        track = ListeningCaptionTrack(
            name=generated_caption_filename(media.name),
            cues=[
                ImportedCaptionCue(
                    start_seconds=row.start_seconds,
                    end_seconds=row.end_seconds,
                    text=row.text,
                )
                for row in rebased
            ],
            offset_seconds=0,
        )
        await _persist_caption_track(job.session_id, track)
        job.track = track
        job.status = "done"
        job.broadcast(
            {
                "type": "done",
                "track": track.model_dump(),
                "completed": job.completed,
                "total": job.total,
            }
        )
    except asyncio.CancelledError:
        job.status = "cancelled"
        raise
    except ListeningTranscriptionError as exc:
        job.status = "error"
        job.error_code = exc.code
        job.error_message = exc.message
        job.broadcast({"type": "error", "code": exc.code, "message": exc.message})
    except Exception:
        job.status = "error"
        job.error_code = "transcription_failed"
        job.error_message = "Speech-to-text caption generation failed."
        job.broadcast({"type": "error", "code": job.error_code, "message": job.error_message})
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        if _ACTIVE_TRANSCRIPTION_JOBS.get(job.session_id) is job:
            _ACTIVE_TRANSCRIPTION_JOBS.pop(job.session_id, None)
        job.broadcast(None)


def _subscribe_transcription_job(
    job: _TranscriptionJob,
    request: Request,
) -> StreamingResponse:
    queue: asyncio.Queue[dict | None] = asyncio.Queue()
    job.subscribers.add(queue)
    initial_stage = job.stage
    initial_completed = job.completed
    initial_total = job.total

    async def _stream():
        try:
            yield _sse_event(
                {
                    "type": "start",
                    "stage": initial_stage,
                    "completed": initial_completed,
                    "total": initial_total,
                }
            )
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=1.0)
                except TimeoutError:
                    continue
                if event is None:
                    return
                yield _sse_event(event)
        finally:
            job.subscribers.discard(queue)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Content-Encoding": "identity",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/sessions/{session_id}/captions")
async def get_listening_caption_track(
    session_id: str, response: Response
) -> ListeningCaptionTrack | None:
    await _require_listening_session(session_id)
    response.headers["Cache-Control"] = "private, no-store"
    return await _load_caption_track_raw(session_id)


@router.put("/sessions/{session_id}/captions", status_code=204)
async def save_listening_caption_track(session_id: str, track: ListeningCaptionTrack) -> None:
    await _require_listening_session(session_id)
    await _cancel_transcription_job(session_id)
    data = track.model_dump_json().encode()
    if len(data) > _MAX_CAPTION_TRACK_BYTES:
        raise HTTPException(413, detail="The subtitle track is too large")
    existing = await _load_caption_track_raw(session_id)
    await get_attachment_store().put(
        session_id=session_id,
        attachment_id=_CAPTION_ATTACHMENT_ID,
        filename=_CAPTION_FILENAME,
        data=data,
        mime_type="application/json",
    )
    if existing is not None and not _same_caption_cues(existing, track):
        await _clear_speech_analyses(session_id)
        await _clear_caption_translations(session_id)


@router.delete("/sessions/{session_id}/captions", status_code=204)
async def remove_listening_caption_track(session_id: str) -> None:
    await _require_listening_session(session_id)
    await _cancel_transcription_job(session_id)
    store = get_attachment_store()
    if (
        store.resolve_path(
            session_id=session_id, attachment_id=_CAPTION_ATTACHMENT_ID, filename=_CAPTION_FILENAME
        )
        is not None
    ):
        # Replace the snapshot atomically, just like a subtitle import.
        await store.put(
            session_id=session_id,
            attachment_id=_CAPTION_ATTACHMENT_ID,
            filename=_CAPTION_FILENAME,
            data=b"null",
            mime_type="application/json",
        )
    await _clear_speech_analyses(session_id)
    await _clear_caption_translations(session_id)


@router.get("/sessions/{session_id}/captions/transcribe")
async def get_listening_transcription_status(
    session_id: str, response: Response
) -> ListeningTranscriptionStatus:
    await _require_listening_session(session_id)
    response.headers["Cache-Control"] = "private, no-store"
    job = _ACTIVE_TRANSCRIPTION_JOBS.get(session_id)
    if job is not None and job.status == "running":
        return ListeningTranscriptionStatus(
            active=True,
            stage=job.stage,
            completed=job.completed,
            total=job.total,
        )
    return ListeningTranscriptionStatus()


@router.post("/sessions/{session_id}/captions/transcribe/cancel", status_code=204)
async def cancel_listening_transcription(session_id: str) -> None:
    await _require_listening_session(session_id)
    await _cancel_transcription_job(session_id)


@router.get("/sessions/{session_id}/captions/transcribe/stream")
async def subscribe_listening_transcription(
    session_id: str,
    request: Request,
) -> StreamingResponse:
    await _require_listening_session(session_id)
    job = _ACTIVE_TRANSCRIPTION_JOBS.get(session_id)
    if job is not None and job.status == "running":
        return _subscribe_transcription_job(job, request)
    saved = await _load_caption_track_raw(session_id)

    async def _finished():
        yield _sse_event({"type": "start", "stage": "transcribing", "completed": 0, "total": 0})
        if saved is not None:
            yield _sse_event(
                {"type": "done", "track": saved.model_dump(), "completed": 0, "total": 0}
            )
        else:
            yield _sse_event({"type": "done", "track": None, "completed": 0, "total": 0})

    return StreamingResponse(
        _finished(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Content-Encoding": "identity",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sessions/{session_id}/captions/transcribe/stream")
async def stream_listening_transcription(
    session_id: str,
    request: Request,
    payload: TranscribeListeningCaptionsRequest | None = None,
) -> StreamingResponse:
    media = await _require_listening_session_media(session_id)
    if not isinstance(media, (ListeningLocalMedia, ListeningAudioLink)):
        raise HTTPException(
            400,
            detail="AI caption generation is only available for uploaded media or direct audio links",
        )

    local_path: Path | None = None
    if isinstance(media, ListeningLocalMedia):
        local_path = get_attachment_store().resolve_path(
            session_id=session_id,
            attachment_id=media.attachment_id,
            filename="media",
        )
        if local_path is None or not local_path.is_file():
            raise HTTPException(404, detail="Listening file not found")

    existing_job = _ACTIVE_TRANSCRIPTION_JOBS.get(session_id)
    if existing_job is not None and existing_job.status == "running":
        return _subscribe_transcription_job(existing_job, request)

    initial_stage: Literal["downloading", "extracting"] = (
        "downloading" if isinstance(media, ListeningAudioLink) else "extracting"
    )
    job = _TranscriptionJob(session_id=session_id, stage=initial_stage)
    _ACTIVE_TRANSCRIPTION_JOBS[session_id] = job
    response = _subscribe_transcription_job(job, request)
    job.task = asyncio.create_task(
        _run_transcription_job(
            job,
            media,
            local_path=local_path,
            language=payload.language if payload else None,
        )
    )
    return response


@router.get("/sessions/{session_id}/speech-analyses")
async def get_listening_speech_analyses(
    session_id: str, response: Response
) -> ListeningSpeechAnalysisMap:
    await _require_listening_session(session_id)
    response.headers["Cache-Control"] = "private, no-store"
    return ListeningSpeechAnalysisMap(analyses=await _load_speech_analyses(session_id))


@router.post("/sessions/{session_id}/speech-analyses")
async def analyze_listening_speech(
    session_id: str, payload: AnalyzeListeningSpeechRequest
) -> ListeningSpeechAnalysisResult:
    await _require_listening_session(session_id)
    key = normalize_speech_sentence(payload.sentence)
    if not key:
        raise HTTPException(400, detail="Sentence must not be empty")

    analyses = await _load_speech_analyses(session_id)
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
    await _save_speech_analyses(session_id, analyses)
    return ListeningSpeechAnalysisResult(key=key, analysis=analysis, cached=False)


def _sse_event(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/sessions/{session_id}/translations")
async def get_listening_translations(
    session_id: str, response: Response
) -> ListeningTranslationMap:
    await _require_listening_session(session_id)
    response.headers["Cache-Control"] = "private, no-store"
    translations = await _load_caption_translations(session_id)
    job = _ACTIVE_TRANSLATION_JOBS.get(session_id)
    active = job is not None and job.status == "running"
    return ListeningTranslationMap(
        translations=translations,
        active=active,
        completed=job.completed if active and job is not None else len(translations),
        total=job.total if active and job is not None else len(translations),
    )


@router.delete("/sessions/{session_id}/translations", status_code=204)
async def clear_listening_translations(session_id: str) -> None:
    await _require_listening_session(session_id)
    await _clear_caption_translations(session_id)


@router.post("/sessions/{session_id}/translations/cancel", status_code=204)
async def cancel_listening_translations(session_id: str) -> None:
    await _require_listening_session(session_id)
    await _cancel_translation_job(session_id)


@router.get("/sessions/{session_id}/translations/stream")
async def subscribe_listening_translations(
    session_id: str,
    request: Request,
) -> StreamingResponse:
    await _require_listening_session(session_id)
    saved = await _load_caption_translations(session_id)
    job = _ACTIVE_TRANSLATION_JOBS.get(session_id)
    if job is not None and job.status == "running":
        return _subscribe_translation_job(job, request, initial_translations=saved or None)

    async def _finished():
        total = len(saved)
        yield _sse_event({"type": "start", "total": total, "completed": total})
        if saved:
            yield _sse_event(
                {"type": "batch", "translations": saved, "completed": total, "total": total}
            )
        yield _sse_event({"type": "done", "total": total, "completed": total})

    return StreamingResponse(
        _finished(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Content-Encoding": "identity",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sessions/{session_id}/translations/stream")
async def stream_listening_translations(
    session_id: str,
    payload: TranslateListeningCaptionsRequest,
    request: Request,
) -> StreamingResponse:
    await _require_listening_session(session_id)

    ordered_unique: list[str] = []
    seen: set[str] = set()
    for raw in payload.sentences:
        key = normalize_translation_sentence(raw)
        if key and key not in seen:
            seen.add(key)
            ordered_unique.append(key)

    if not ordered_unique:
        raise HTTPException(400, detail="Provide at least one non-empty subtitle sentence")

    existing_job = _ACTIVE_TRANSLATION_JOBS.get(session_id)
    if existing_job is not None and existing_job.status == "running":
        if payload.force:
            await _cancel_translation_job(session_id)
        else:
            saved = await _load_caption_translations(session_id)
            return _subscribe_translation_job(
                existing_job, request, initial_translations=saved or None
            )

    saved = await _load_caption_translations(session_id)
    if payload.force:
        pending = list(ordered_unique)
        completed = 0
    else:
        pending = [key for key in ordered_unique if not saved.get(key)]
        completed = len(ordered_unique) - len(pending)

    total = len(ordered_unique)
    if not pending:

        async def _already_done():
            yield _sse_event({"type": "start", "total": total, "completed": total})
            yield _sse_event({"type": "done", "total": total, "completed": total})

        return StreamingResponse(
            _already_done(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Content-Encoding": "identity",
                "X-Accel-Buffering": "no",
            },
        )

    job = _TranslationJob(session_id=session_id, total=total, completed=completed)
    _ACTIVE_TRANSLATION_JOBS[session_id] = job
    # Register subscriber before scheduling the task so no early events are missed.
    response = _subscribe_translation_job(job, request)
    job.task = asyncio.create_task(
        _run_translation_job(job, ordered_unique, pending, saved, payload.target_language)
    )
    return response


def _youtube_captions(video_id: str) -> ListeningCaptions:
    from requests import Session
    from youtube_transcript_api import NoTranscriptFound, TranscriptsDisabled, YouTubeTranscriptApi

    class CaptionSession(Session):
        def request(self, *args, **kwargs):
            kwargs.setdefault("timeout", 6)
            return super().request(*args, **kwargs)

    with CaptionSession() as session:
        try:
            tracks = YouTubeTranscriptApi(http_client=session).list(video_id)
            try:
                track = tracks.find_transcript(["en", "en-US", "en-GB"])
            except NoTranscriptFound:
                track = next(iter(tracks), None)
            if track is None:
                return ListeningCaptions()
            return ListeningCaptions(
                language=track.language_code,
                cues=[
                    CaptionCue(
                        start_seconds=row.start,
                        text=row.text,
                        end_seconds=row.start + row.duration if row.duration > 0 else None,
                    )
                    for row in track.fetch()
                    if row.text.strip()
                ],
            )
        except TranscriptsDisabled:
            return ListeningCaptions()


async def _json_response(client: httpx.AsyncClient, url: str, **params) -> dict:
    async with client.stream("GET", url, params=params or None) as response:
        response.raise_for_status()
        content = bytearray()
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > _MAX_JSON_BYTES:
                raise ValueError("Bilibili response exceeds the size limit")
    payload = json.loads(content)
    if not isinstance(payload, dict) or payload.get("code", 0) != 0:
        raise ValueError("Bilibili could not load captions")
    return payload


def _bilibili_cues(rows: list) -> list[CaptionCue]:
    cues = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        start, text = row.get("from"), row.get("content")
        if isinstance(start, (int, float)) and math.isfinite(start) and start >= 0:
            if isinstance(text, str) and text.strip():
                cues.append(CaptionCue(start_seconds=start, text=text.strip()))
    return sorted(cues, key=lambda row: row.start_seconds)


async def _bilibili_captions(source: ListeningSource) -> ListeningCaptions:
    headers = {"Referer": source.original_url, "User-Agent": "Mozilla/5.0 DeepTutor"}
    async with httpx.AsyncClient(timeout=7, follow_redirects=False, headers=headers) as client:
        view = await _json_response(
            client, "https://api.bilibili.com/x/web-interface/view", bvid=source.video_id
        )
        pages = view["data"]["pages"]
        if source.page > len(pages):
            return ListeningCaptions()
        cid = pages[source.page - 1]["cid"]
        player = await _json_response(
            client, "https://api.bilibili.com/x/player/v2", bvid=source.video_id, cid=cid
        )
        subtitle = player["data"].get("subtitle") or {}
        tracks = [
            track
            for track in subtitle.get("subtitles") or []
            if isinstance(track, dict)
            and isinstance(track.get("subtitle_url"), str)
            and track["subtitle_url"]
        ]
        if not tracks:
            return ListeningCaptions()
        track = next(
            (track for track in tracks if re.match(r"^(?:ai-)?en(?:-|$)", track.get("lan") or "")),
            tracks[0],
        )
        subtitle_url = track["subtitle_url"]
        if subtitle_url.startswith("//"):
            subtitle_url = f"https:{subtitle_url}"
        url = _split_url(subtitle_url)
        host = url.hostname or ""
        if url.scheme != "https" or (host != "hdslb.com" and not host.endswith(".hdslb.com")):
            raise ValueError("Unexpected Bilibili caption host")
        payload = await _json_response(client, subtitle_url)
        return ListeningCaptions(
            language=(track.get("lan") or "").removeprefix("ai-"),
            cues=_bilibili_cues(payload.get("body") or []),
        )


@router.post("/captions", response_model_exclude_none=True)
async def get_listening_captions(payload: ImportLink) -> ListeningCaptions:
    try:
        source = _source(payload.url)
    except ValueError as exc:
        raise HTTPException(400, detail="Unsupported YouTube or Bilibili video link") from exc
    try:
        if source.provider == "youtube":
            from requests import RequestException
            from youtube_transcript_api import CouldNotRetrieveTranscript

            try:
                return await asyncio.to_thread(_youtube_captions, source.video_id)
            except (CouldNotRetrieveTranscript, RequestException) as exc:
                raise HTTPException(502, detail="YouTube captions unavailable") from exc
        return await _bilibili_captions(source)
    except (httpx.HTTPError, AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(502, detail="Captions unavailable") from exc
