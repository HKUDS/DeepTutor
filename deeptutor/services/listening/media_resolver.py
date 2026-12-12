"""URL parsing, short-link resolution, and uploaded media validation."""

from pathlib import PurePosixPath
import re
from typing import Literal
from urllib.parse import SplitResult, parse_qs, unquote, urlencode, urljoin, urlsplit
from uuid import uuid4

from fastapi import HTTPException, UploadFile
import httpx

from deeptutor.services.listening.schemas import (
    ListeningAudioLink,
    ListeningLocalMedia,
    ListeningSource,
)
from deeptutor.utils.document_validator import DocumentValidator

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
BILIBILI_HOSTS = {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}
YOUTUBE_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
BILIBILI_PATH_RE = re.compile(r"/video/(BV[A-Za-z0-9]{10})/?", re.IGNORECASE | re.ASCII)
SHORT_PATH_RE = re.compile(r"/[A-Za-z0-9]{1,64}/?")
REDIRECT_STATUSES = {301, 302, 303, 307, 308}

AUDIO_LINK_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".flac": "audio/flac",
}
UPLOAD_TYPES = {
    **AUDIO_LINK_TYPES,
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


def split_url(value: str) -> SplitResult:
    url = urlsplit(value.strip())
    if (
        url.scheme not in {"http", "https"}
        or url.username is not None
        or url.password is not None
        or url.netloc.lower() != url.hostname
    ):
        raise ValueError("Invalid video link")
    return url


def start_time(value: str) -> float | None:
    if re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,6})?", value):
        return float(value)
    match = re.fullmatch(r"(?:([0-9]{1,5})h)?(?:([0-9]{1,5})m)?(?:([0-9]{1,5})s)?", value, re.I)
    if match and any(match.groups()):
        hours, minutes, seconds = (int(part or 0) for part in match.groups())
        return float(hours * 3600 + minutes * 60 + seconds)
    return None


def link_position(url: SplitResult) -> tuple[int | None, float | None]:
    query = parse_qs(url.query)
    page = query.get("p", [""])[0]
    part = int(page) if re.fullmatch(r"[1-9][0-9]{0,8}", page) else None
    fragment = parse_qs(url.fragment)
    for value in (query.get("t"), query.get("start"), fragment.get("t")):
        if value and (start := start_time(value[0])) is not None:
            return part, start
    return part, None


def parse_video_source(
    value: str, *, position: tuple[int | None, float | None] = (None, None)
) -> ListeningSource:
    url = split_url(value)
    page, start = link_position(url)
    if position[0] is not None:
        page = position[0]
    if position[1] is not None:
        start = position[1]
    start = float(start or 0.0)
    if url.hostname in YOUTUBE_HOSTS:
        if url.hostname == "youtu.be":
            path = re.fullmatch(r"/([A-Za-z0-9_-]{11})/?", url.path)
            video_id = path[1] if path else ""
        elif url.path.rstrip("/") == "/watch":
            video_id = parse_qs(url.query).get("v", [""])[0]
        else:
            path = re.fullmatch(r"/shorts/([A-Za-z0-9_-]{11})/?", url.path)
            video_id = path[1] if path else ""
        if YOUTUBE_ID_RE.fullmatch(video_id):
            params: dict[str, str | int] = {"v": video_id}
            if int(start):
                params["t"] = int(start)
            return ListeningSource(
                provider="youtube",
                video_id=video_id,
                start_seconds=int(start),
                original_url=f"https://www.youtube.com/watch?{urlencode(params)}",
            )
    if url.hostname in BILIBILI_HOSTS and (path := BILIBILI_PATH_RE.fullmatch(url.path)):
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


async def resolve_short_link(value: str) -> ListeningSource:
    url = split_url(value)
    position = link_position(url)
    async with httpx.AsyncClient(timeout=6, follow_redirects=False) as client:
        for _ in range(3):
            if url.hostname != "b23.tv" or not SHORT_PATH_RE.fullmatch(url.path):
                break
            # Fetch only the fixed short-link origin. Never request the destination.
            short_url = f"https://b23.tv{url.path}"
            async with client.stream("GET", short_url) as response:
                target = response.headers.get("location")
                if not target or response.status_code not in REDIRECT_STATUSES:
                    break
            destination = urljoin(short_url, target)
            url = split_url(destination)
            if url.hostname in BILIBILI_HOSTS:
                return parse_video_source(destination, position=position)
    raise ValueError("Bilibili short link could not be resolved")


async def resolve_video_link(raw_url: str) -> ListeningSource:
    try:
        url = split_url(raw_url)
        if url.hostname == "b23.tv":
            try:
                return await resolve_short_link(raw_url)
            except (ValueError, httpx.HTTPError) as exc:
                raise HTTPException(
                    502, detail="Bilibili short link could not be resolved"
                ) from exc
        return parse_video_source(raw_url)
    except ValueError as exc:
        raise HTTPException(400, detail="Unsupported YouTube or Bilibili video link") from exc


def parse_audio_link(value: str) -> ListeningAudioLink | None:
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
        if PurePosixPath(name).suffix.lower() in AUDIO_LINK_TYPES:
            return ListeningAudioLink(name=name, url=value)
    except ValueError:
        pass
    return None


def validate_upload_media(file: UploadFile, kind: Literal["audio", "video"]) -> ListeningLocalMedia:
    name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    supplied_type = (file.content_type or "").partition(";")[0].strip().lower()
    allowed_types = UPLOAD_TYPES.values()
    media_type = UPLOAD_TYPES.get(PurePosixPath(name).suffix.lower(), "")
    if supplied_type in allowed_types and supplied_type.startswith(f"{kind}/"):
        media_type = supplied_type
    if not name or not media_type.startswith(f"{kind}/") or not file.size:
        raise HTTPException(415, detail="Choose a supported nonempty audio or video file")
    if file.size > DocumentValidator.MAX_FILE_SIZE:
        raise HTTPException(413, detail="Listening media exceeds the 200 MB upload limit")
    return ListeningLocalMedia(
        kind=kind, name=name, media_type=media_type, attachment_id=uuid4().hex
    )
