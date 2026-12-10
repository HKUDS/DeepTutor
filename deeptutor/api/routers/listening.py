"""Import listening sessions and fetch subtitle cues independently of playback."""

import asyncio
import hashlib
import json
import math
from pathlib import PurePosixPath
import re
from typing import Annotated, Literal, Self
from urllib.parse import SplitResult, parse_qs, unquote, urlencode, urljoin, urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
import httpx
from pydantic import BaseModel, Field, model_validator

from deeptutor.multi_user.context import get_current_user
from deeptutor.services.listening_speech import (
    ListeningSpeechAnalysis,
    analyze_listening_sentence,
    normalize_speech_sentence,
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


async def _require_listening_session(session_id: str) -> None:
    session = (
        await get_session_store().get_session(session_id)
        if _LISTENING_SESSION_ID.fullmatch(session_id)
        else None
    )
    if session is None or not (session.get("preferences") or {}).get("listening_media"):
        raise HTTPException(404, detail="Listening session not found")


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


@router.delete("/sessions/{session_id}/captions", status_code=204)
async def remove_listening_caption_track(session_id: str) -> None:
    await _require_listening_session(session_id)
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
