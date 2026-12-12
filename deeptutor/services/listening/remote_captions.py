"""Fetch remote subtitle cues from YouTube and Bilibili."""

import asyncio
import json
import math
import re

from fastapi import HTTPException
import httpx

from deeptutor.services.listening.media_resolver import parse_video_source, split_url
from deeptutor.services.listening.schemas import CaptionCue, ListeningCaptions, ListeningSource

MAX_JSON_BYTES = 4 * 1024 * 1024


def fetch_youtube_captions(video_id: str) -> ListeningCaptions:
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
            if len(content) > MAX_JSON_BYTES:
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


async def fetch_bilibili_captions(source: ListeningSource) -> ListeningCaptions:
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
        url = split_url(subtitle_url)
        host = url.hostname or ""
        if url.scheme != "https" or (host != "hdslb.com" and not host.endswith(".hdslb.com")):
            raise ValueError("Unexpected Bilibili caption host")
        payload = await _json_response(client, subtitle_url)
        return ListeningCaptions(
            language=(track.get("lan") or "").removeprefix("ai-"),
            cues=_bilibili_cues(payload.get("body") or []),
        )


async def fetch_remote_captions(raw_url: str) -> ListeningCaptions:
    try:
        source = parse_video_source(raw_url)
    except ValueError as exc:
        raise HTTPException(400, detail="Unsupported YouTube or Bilibili video link") from exc
    try:
        if source.provider == "youtube":
            from requests import RequestException
            from youtube_transcript_api import CouldNotRetrieveTranscript

            try:
                return await asyncio.to_thread(fetch_youtube_captions, source.video_id)
            except (CouldNotRetrieveTranscript, RequestException) as exc:
                raise HTTPException(502, detail="YouTube captions unavailable") from exc
        return await fetch_bilibili_captions(source)
    except (httpx.HTTPError, AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(502, detail="Captions unavailable") from exc
