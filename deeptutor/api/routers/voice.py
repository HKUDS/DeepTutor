"""Voice endpoints — text-to-speech and speech-to-text.

These are thin HTTP surfaces over :mod:`deeptutor.services.voice`. Config comes
from the admin-managed model catalog (``services.tts`` / ``services.stt``), so
voice is shared infrastructure like embedding/search — any authenticated user
may call it; it is not gated by per-user LLM grants.
"""

from __future__ import annotations

import base64
from collections.abc import AsyncGenerator
from contextlib import aclosing
import json
import logging

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.types import Receive, Scope, Send

from deeptutor.multi_user.context import get_current_user
from deeptutor.services.voice import (
    SpeechClip,
    SpeechClips,
    VoiceProviderError,
    stream_speech,
    synthesize_for_playback,
    synthesize_speech,
    transcribe_audio,
)
from deeptutor.services.voice.audio import _parse_pcm_content_type, _pcm16_to_wav
from deeptutor.services.voice.base import PLAYBACK_SAMPLE_RATE, VoiceProviderTimeout

logger = logging.getLogger(__name__)

router = APIRouter()

# Guard against pathological uploads (the providers cap well below this anyway).
_MAX_AUDIO_BYTES = 25 * 1024 * 1024  # 25 MB, matching OpenAI's limit.
_MP3_STREAM_TYPE = "application/vnd.deeptutor.mp3+ndjson"
_PCM_STREAM_TYPE = "application/x-ndjson"


class TTSRequest(BaseModel):
    """Text-to-speech request body."""

    text: str = Field(..., min_length=1)
    voice: str | None = None
    format: str | None = None
    stream: bool = Field(
        default_factory=bool, description="Allow independently playable clips for read-aloud."
    )


class _VoiceStreamResponse(StreamingResponse):
    def __init__(
        self,
        events: AsyncGenerator[str, None],
        chunks: AsyncGenerator[bytes | SpeechClip, None],
        *,
        media_type: str = "application/x-ndjson",
    ) -> None:
        self.chunks = chunks
        super().__init__(
            events,
            media_type=media_type,
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Close a primed stream even if sending its first frame fails.
        async with aclosing(self.chunks):
            await super().__call__(scope, receive, send)


class _PlaybackResponse(_VoiceStreamResponse):
    def __init__(self, first: bytes, chunks: AsyncGenerator[bytes, None], media_type: str) -> None:
        self.audio_chunks = chunks
        super().__init__(self._events(first), chunks, media_type=media_type)

    def _audio_event(self, chunk: bytes) -> str:
        encoded = base64.b64encode(chunk).decode("ascii")
        if self.media_type == _MP3_STREAM_TYPE:
            return json.dumps({"mp3": encoded}) + "\n"
        return json.dumps({"pcm": encoded, "sample_rate": PLAYBACK_SAMPLE_RATE}) + "\n"

    async def _events(self, first: bytes) -> AsyncGenerator[str, None]:
        yield self._audio_event(first)
        try:
            async for chunk in self.audio_chunks:
                yield self._audio_event(chunk)
        except VoiceProviderError:
            # Headers have been sent. Signal an incomplete stream without
            # exposing provider response bodies.
            logger.warning("Streaming TTS failed")
            yield '{"error":"Speech synthesis failed."}\n'
            return
        yield '{"done":true}\n'


async def _clip_events(
    first: SpeechClip, clips: AsyncGenerator[SpeechClip, None]
) -> AsyncGenerator[str, None]:
    def event(clip: SpeechClip) -> str:
        audio, content_type, final = clip
        audio, content_type = _browser_audio(audio, content_type)
        return (
            json.dumps(
                {
                    "audio": base64.b64encode(audio).decode("ascii"),
                    "content_type": content_type,
                    "final": final,
                }
            )
            + "\n"
        )

    yield event(first)
    try:
        async for clip in clips:
            yield event(clip)
    except (ValueError, VoiceProviderError):
        logger.warning("Segmented TTS failed")
        yield '{"detail":"Speech synthesis failed."}\n'


@router.post("/tts")
async def text_to_speech(payload: TTSRequest, request: Request) -> Response:
    """Synthesize ``text`` to audio using the active TTS provider."""
    try:
        accepted = [part.strip().lower() for part in request.headers.get("accept", "").split(",")]
        user_id = get_current_user().id
        stream_type = next((t for t in accepted if t in {_MP3_STREAM_TYPE, _PCM_STREAM_TYPE}), None)
        if payload.format is None and stream_type is not None:
            result = await synthesize_for_playback(
                payload.text,
                voice=payload.voice,
                replay_for_user=user_id,
                opening_clips=payload.stream,
                stream_mp3=stream_type == _MP3_STREAM_TYPE,
            )
        elif payload.stream:
            result = stream_speech(
                payload.text,
                voice=payload.voice,
                response_format=payload.format,
                replay_for_user=user_id,
            )
        else:
            result = await synthesize_speech(
                payload.text,
                voice=payload.voice,
                response_format=payload.format,
                replay_for_user=user_id,
            )

        if isinstance(result, SpeechClips):
            first_clip = await anext(result.chunks)
            return _VoiceStreamResponse(
                _clip_events(first_clip, result.chunks),
                result.chunks,
                media_type="application/x-ndjson; profile=clips",
            )
        if not isinstance(result, tuple):
            first = await anext(result, None)
            if first is None:
                raise VoiceProviderError("Speech provider returned empty audio.")
            return _PlaybackResponse(first, result, stream_type or _PCM_STREAM_TYPE)
        audio, content_type = result
    except ValueError as exc:  # missing/invalid configuration
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except VoiceProviderTimeout as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except VoiceProviderError as exc:
        logger.warning("TTS provider error: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    audio, content_type = _browser_audio(audio, content_type)
    return Response(
        content=audio,
        media_type=content_type,
        headers={"Cache-Control": "no-store"},
    )


def _browser_audio(audio: bytes, content_type: str) -> tuple[bytes, str]:
    pcm_info = _parse_pcm_content_type(content_type)
    if pcm_info:
        sample_rate, channels = pcm_info
        return _pcm16_to_wav(audio, sample_rate=sample_rate, channels=channels), "audio/wav"
    return audio, content_type


@router.post("/stt")
async def speech_to_text(
    file: UploadFile = File(...),
    language: str | None = Form(default=None),
) -> dict[str, str]:
    """Transcribe an uploaded audio clip using the active STT provider."""
    audio = await file.read()
    if not audio:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty audio upload.")
    if len(audio) > _MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Audio exceeds the 25 MB limit.",
        )
    try:
        text = await transcribe_audio(
            audio,
            filename=file.filename or "audio.webm",
            content_type=file.content_type or "application/octet-stream",
            language=language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except VoiceProviderError as exc:
        logger.warning("STT provider error: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return {"text": text}
