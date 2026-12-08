"""DeepSeek native TTS adapter.

DeepSeek exposes speech synthesis at ``POST /v1/tools/tts`` (not the
OpenAI-compatible ``/v1/audio/speech`` shape):

    {"text": "...", "voice_id": "stella", "format": "wav",
     "filter_markdown": false}

The response body is the audio stream itself (``audio/wav`` for ``wav``,
raw 24 kHz s16 mono for ``pcm``). Voices are fixed — ``stella`` (female,
default) and ``tide`` (male) — and the language is detected from the text.
There is no speed control. Requests cap at 10,000 billed characters and the
API rejects bodies above 64 KiB.
"""

from __future__ import annotations

import httpx

from deeptutor.services.voice.base import (
    BaseTTSAdapter,
    VoiceProviderError,
    VoiceProviderHTTPError,
    build_auth_headers,
)
from deeptutor.services.voice.config import TTSConfig

_DEFAULT_VOICE = "stella"
_FORMATS = {"wav", "pcm"}


def _speech_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise VoiceProviderError("No endpoint URL configured for DeepSeek TTS.")
    if base.endswith("/tools/tts"):
        return base
    if base.endswith("/v1"):
        return f"{base}/tools/tts"
    return f"{base}/v1/tools/tts"


class DeepSeekTTSAdapter(BaseTTSAdapter):
    """POST ``{base}/tools/tts`` and return the audio bytes verbatim."""

    async def synthesize(self, text: str, config: TTSConfig) -> tuple[bytes, str]:
        url = _speech_url(config.base_url)
        fmt = (config.response_format or "wav").strip().lower()
        if fmt not in _FORMATS:
            fmt = "wav"
        payload = {
            "text": text,
            "voice_id": (config.voice or _DEFAULT_VOICE).strip() or _DEFAULT_VOICE,
            "format": fmt,
            # DeepTutor already stripped Markdown and verbalized math; asking
            # the service to filter again only risks eating literal characters.
            "filter_markdown": False,
        }
        headers = {
            "Content-Type": "application/json",
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }
        try:
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                resp = await client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise VoiceProviderError(f"DeepSeek TTS request error: {exc}") from exc

        if resp.status_code >= 400:
            body = (resp.text or "").strip()[:400]
            raise VoiceProviderHTTPError(
                f"DeepSeek TTS failed with HTTP {resp.status_code}"
                + (f": {body}" if body else "."),
                status_code=resp.status_code,
                body=body,
            )

        audio = resp.content
        if not audio:
            raise VoiceProviderError("DeepSeek TTS returned empty audio.")
        content_type = resp.headers.get("content-type") or (
            "audio/wav" if fmt == "wav" else "audio/pcm"
        )
        media_type = content_type.partition(";")[0].strip().lower()
        if not media_type.startswith("audio/") and media_type != "application/octet-stream":
            raise VoiceProviderError("DeepSeek TTS returned a non-audio response.")
        if fmt == "wav" and not (audio.startswith(b"RIFF") and audio[8:12] == b"WAVE"):
            raise VoiceProviderError("DeepSeek TTS returned invalid WAV audio.")
        if media_type == "application/octet-stream":
            content_type = "audio/wav" if fmt == "wav" else "audio/pcm"
        return audio, content_type


__all__ = ["DeepSeekTTSAdapter"]
