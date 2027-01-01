"""Native Mistral Voxtral voice adapters.

Mistral TTS is close to the OpenAI speech shape (``/v1/audio/speech``) but uses
``voice_id``, has no ``speed``/``instructions`` fields, and answers with JSON
carrying base64 ``audio_data`` rather than raw audio bytes. STT sends the audio
as multipart data directly to ``/v1/audio/transcriptions``; it does not create
persistent uploaded files or signed URLs.
"""

from __future__ import annotations

import base64
import binascii
import logging
from typing import Any

import httpx

from deeptutor.services.voice.adapters.openai_compat import _parse_cues
from deeptutor.services.voice.base import (
    BaseSTTAdapter,
    BaseTTSAdapter,
    TranscriptCue,
    VoiceProviderError,
    VoiceProviderHTTPError,
    build_auth_headers,
)
from deeptutor.services.voice.config import STTConfig, TTSConfig

logger = logging.getLogger(__name__)

_CONTENT_TYPES = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "pcm": "audio/pcm",
    "flac": "audio/flac",
    "opus": "audio/opus",
}


def _join(base_url: str, suffix: str) -> str:
    """Append an API path to a configured base, preserving query strings."""
    base = (base_url or "").strip()
    if not base:
        raise VoiceProviderError("No endpoint URL configured for Mistral voice.")
    split_at = min(
        (index for index in (base.find("?"), base.find("#")) if index >= 0),
        default=len(base),
    )
    head, tail = base[:split_at], base[split_at:]
    suffix = suffix.strip("/")
    if head.rstrip("/").endswith(f"/{suffix}"):
        return base
    joined = f"{head.rstrip('/')}/{suffix}"
    return f"{joined}{tail}"


def _raise_for_provider(resp: httpx.Response, action: str) -> None:
    if resp.status_code < 400:
        return
    body = resp.text or ""
    raise VoiceProviderHTTPError(
        f"{action} failed with HTTP {resp.status_code}.",
        status_code=resp.status_code,
        retry_after=resp.headers.get("Retry-After"),
        body=body,
    )


class MistralTTSAdapter(BaseTTSAdapter):
    """POST ``{base}/audio/speech`` with Mistral's ``input``/``voice_id`` shape."""

    async def synthesize(self, text: str, config: TTSConfig) -> tuple[bytes, str]:
        if not config.voice:
            raise VoiceProviderError("Choose a Mistral voice ID for speech synthesis.")
        fmt = (config.response_format or "mp3").strip().lower()
        payload: dict[str, Any] = {
            "model": config.model,
            "input": text,
            "voice_id": config.voice,
            "response_format": fmt,
        }
        if config.language:
            payload["language"] = config.language

        headers = {
            "Content-Type": "application/json",
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }
        url = _join(config.base_url, "audio/speech")
        logger.debug("Mistral TTS url=%s model=%s fmt=%s", url, config.model, fmt)
        try:
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                resp = await client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise VoiceProviderError(f"Mistral TTS request error: {exc}") from exc
        _raise_for_provider(resp, "Mistral TTS synthesis")
        audio = resp.content
        if "json" in resp.headers.get("content-type", "").lower():
            try:
                audio = base64.b64decode(resp.json()["audio_data"], validate=True)
            except (ValueError, KeyError, TypeError, binascii.Error) as exc:
                raise VoiceProviderError("Mistral TTS returned malformed audio data.") from exc
        if not audio:
            raise VoiceProviderError("Mistral TTS returned empty audio.")
        return audio, _CONTENT_TYPES.get(fmt, "audio/mpeg")


class MistralSTTAdapter(BaseSTTAdapter):
    """Transcribe multipart audio without creating a persistent remote file."""

    async def transcribe(
        self,
        audio: bytes,
        config: STTConfig,
        *,
        filename: str = "audio.webm",
        content_type: str = "application/octet-stream",
    ) -> str:
        response = await self._request(audio, config, filename, content_type)
        return _transcript(response)

    async def transcribe_cues(
        self,
        audio: bytes,
        config: STTConfig,
        *,
        filename: str = "audio.webm",
        content_type: str = "application/octet-stream",
    ) -> list[TranscriptCue]:
        """Timed segments, or the plain text when this model cannot time them."""
        try:
            response = await self._request(audio, config, filename, content_type, timed=True)
        except VoiceProviderHTTPError as exc:
            if exc.status_code not in {400, 422}:
                raise
            return await super().transcribe_cues(
                audio, config, filename=filename, content_type=content_type
            )
        text = _transcript(response)
        return _parse_cues(response) or [TranscriptCue(0.0, 0.0, text, timed=False)]

    async def _request(
        self,
        audio: bytes,
        config: STTConfig,
        filename: str,
        content_type: str,
        *,
        timed: bool = False,
    ) -> httpx.Response:
        if not audio:
            raise VoiceProviderError("No audio data to transcribe.")
        base = (config.base_url or "").rstrip("/")
        if not base:
            raise VoiceProviderError("No endpoint URL configured for Mistral STT.")
        headers = {
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }
        form = [
            ("file", (filename, audio, content_type)),
            ("model", (None, config.model or "voxtral-mini-transcribe-latest")),
        ]
        if config.language:
            form.append(("language", (None, config.language)))
        if timed:
            form.append(("timestamp_granularities", (None, "segment")))
        try:
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                response = await client.post(
                    _join(base, "audio/transcriptions"), headers=headers, files=form
                )
        except httpx.HTTPError as exc:
            raise VoiceProviderError(f"Mistral STT request error: {exc}") from exc
        _raise_for_provider(response, "Mistral STT transcription")
        return response


def _transcript(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError as exc:
        raise VoiceProviderError("Mistral STT returned invalid JSON.") from exc
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str) or not text.strip():
        segments = body.get("segments") if isinstance(body, dict) else None
        if isinstance(segments, list):
            text = " ".join(
                str(segment.get("text") or "").strip()
                for segment in segments
                if isinstance(segment, dict)
            ).strip()
    if not isinstance(text, str) or not text.strip():
        raise VoiceProviderError("Mistral STT returned no transcript.")
    return text.strip()


__all__ = ["MistralSTTAdapter", "MistralTTSAdapter"]
