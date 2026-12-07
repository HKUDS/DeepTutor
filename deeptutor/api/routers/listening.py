"""Resolve listening links and fetch subtitle cues independently of playback."""

import asyncio
import json
import math
import re
from typing import Literal
from urllib.parse import SplitResult, parse_qs, urlencode, urljoin, urlsplit

from fastapi import APIRouter, HTTPException
import httpx
from pydantic import BaseModel, Field

router = APIRouter()

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
_BILIBILI_HOSTS = {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}
_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_BILIBILI_PATH = re.compile(r"/video/(BV[A-Za-z0-9]{10})/?", re.IGNORECASE | re.ASCII)
_SHORT_PATH = re.compile(r"/[A-Za-z0-9]{1,64}/?")
_REDIRECTS = {301, 302, 303, 307, 308}
_MAX_JSON_BYTES = 4 * 1024 * 1024


class ImportLink(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class ListeningSource(BaseModel):
    provider: Literal["youtube", "bilibili"]
    video_id: str
    page: int = 1
    start_seconds: float = 0
    original_url: str


class CaptionCue(BaseModel):
    start_seconds: float
    text: str


class ListeningCaptions(BaseModel):
    language: str = ""
    cues: list[CaptionCue] = Field(default_factory=list)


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
    match = re.fullmatch(
        r"(?:([0-9]{1,5})h)?(?:([0-9]{1,5})m)?(?:([0-9]{1,5})s)?", value, re.I
    )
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
                raise HTTPException(502, detail="Bilibili short link could not be resolved") from exc
        return _source(payload.url)
    except ValueError as exc:
        raise HTTPException(400, detail="Unsupported YouTube or Bilibili video link") from exc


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
                    CaptionCue(start_seconds=row.start, text=row.text)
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


@router.post("/captions")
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
