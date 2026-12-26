"""Native Deepgram voice adapters (Aura TTS, Nova STT).

Deepgram's REST API is not OpenAI-compatible and authenticates with
``Authorization: Token <key>`` (``AUTH_TOKEN``):

* ``POST {base}/speak?model=aura-2-thalia-en&encoding=mp3`` with JSON
  ``{"text": "..."}`` returns the audio bytes. The Aura model id *is* the
  voice, and one request accepts at most 2,000 characters, so longer text is
  split at sentence boundaries and the audio pieces are joined.
* ``POST {base}/listen?model=nova-3&smart_format=true`` takes the raw audio as
  the request body and returns ``results.channels[0].alternatives[0]`` with a
  ``transcript`` and per-word ``start``/``end`` seconds.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from typing import Any

import httpx

from deeptutor.services.voice.audio import pcm_to_wav
from deeptutor.services.voice.base import (
    BaseSTTAdapter,
    BaseTTSAdapter,
    TranscriptCue,
    VoiceProviderError,
    VoiceProviderHTTPError,
    build_auth_headers,
    normalize_stt_content_type,
)
from deeptutor.services.voice.config import STTConfig, TTSConfig

logger = logging.getLogger(__name__)

DEFAULT_TTS_MODEL = "aura-2-thalia-en"
DEFAULT_STT_MODEL = "nova-3"
MAX_SPEAK_CHARS = 2000
# Words per cue when the transcript has no sentence punctuation to split on.
_MAX_CUE_WORDS = 30

_SENTENCE_END = re.compile(r"(?<=[.!?。！？；;])\s+|(?<=[。！？；])|\n+")

_STATUS_HINTS = {
    400: "Deepgram rejected the request. Check the model and voice id (for example aura-2-thalia-en or nova-3).",
    401: "Deepgram rejected the API key. Check the key in the voice provider settings.",
    402: "Deepgram reports insufficient account credits.",
    403: "This Deepgram API key is not allowed to use this model or endpoint.",
    404: "Deepgram endpoint or model not found. Check the provider URL (https://api.deepgram.com/v1) and model id.",
    413: "The request is too large for Deepgram. Try shorter text or a shorter recording.",
    429: "Deepgram rate limit reached. Wait a moment and try again.",
}


def _join(base_url: str, suffix: str) -> str:
    """Append ``/speak`` or ``/listen`` unless the admin pasted the full endpoint."""
    base = (base_url or "").strip()
    if not base:
        raise VoiceProviderError("No endpoint URL configured for Deepgram.")
    head = base.partition("?")[0].rstrip("/")
    return head if head.endswith(f"/{suffix}") else f"{head}/{suffix}"


def _raise_for_provider(resp: httpx.Response, action: str) -> None:
    if resp.status_code < 400:
        return
    hint = _STATUS_HINTS.get(resp.status_code)
    if hint is None and resp.status_code >= 500:
        hint = "Deepgram is temporarily unavailable. Try again shortly."
    # Do not echo the upstream body into the message: it can quote input text.
    raise VoiceProviderHTTPError(
        f"{action} failed with HTTP {resp.status_code}." + (f" {hint}" if hint else ""),
        status_code=resp.status_code,
        body=resp.text or "",
        public_message=hint,
    )


def split_for_speak(text: str, limit: int = MAX_SPEAK_CHARS) -> list[str]:
    """Pack sentences into pieces of at most ``limit`` characters.

    Sentences longer than the limit are cut at the last space before it (or
    hard-cut for unspaced scripts) so no request is ever rejected for length.
    """
    pieces: list[str] = []
    current = ""
    for sentence in (s.strip() for s in _SENTENCE_END.split(text or "")):
        while len(sentence) > limit:
            cut = sentence.rfind(" ", 0, limit + 1)
            cut = cut if cut > limit // 2 else limit
            head, sentence = sentence[:cut].strip(), sentence[cut:].strip()
            if current:
                pieces.append(current)
                current = ""
            pieces.append(head)
        if not sentence:
            continue
        joined = f"{current} {sentence}" if current else sentence
        if len(joined) <= limit:
            current = joined
        else:
            pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    return pieces


def _speak_model(config: TTSConfig) -> str:
    """Aura voices are model ids; a full ``aura-*`` voice overrides the model."""
    voice = (config.voice or "").strip()
    if voice.startswith("aura"):
        return voice
    return (config.model or "").strip() or DEFAULT_TTS_MODEL


class DeepgramTTSAdapter(BaseTTSAdapter):
    """POST ``{base}/speak`` per sentence-packed piece and join the audio."""

    async def synthesize(self, text: str, config: TTSConfig) -> tuple[bytes, str]:
        fmt = (config.response_format or "mp3").strip().lower()
        if fmt not in {"mp3", "wav"}:
            raise VoiceProviderError("Deepgram TTS in DeepTutor supports mp3 or wav output.")
        pieces = split_for_speak(text)
        if not pieces:
            raise VoiceProviderError("Nothing to speak.")

        params: dict[str, Any] = {"model": _speak_model(config)}
        if fmt == "mp3":
            params["encoding"] = "mp3"
        else:
            # Headerless PCM concatenates cleanly; wrap it once at the end.
            params |= {
                "encoding": "linear16",
                "container": "none",
                "sample_rate": config.sample_rate,
            }
        headers = {
            "Content-Type": "application/json",
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }
        url = _join(config.base_url, "speak")
        logger.debug("Deepgram TTS url=%s model=%s pieces=%d", url, params["model"], len(pieces))

        async def speak(client: httpx.AsyncClient, piece: str) -> bytes:
            resp = await client.post(url, params=params, headers=headers, json={"text": piece})
            _raise_for_provider(resp, "Deepgram TTS synthesis")
            if not resp.content:
                raise VoiceProviderError("Deepgram TTS returned empty audio.")
            return resp.content

        try:
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                parts = await asyncio.gather(*(speak(client, piece) for piece in pieces))
        except httpx.HTTPError as exc:
            raise VoiceProviderError(f"Deepgram TTS request error: {exc}") from exc
        audio = b"".join(parts)
        if fmt == "wav":
            return pcm_to_wav(audio, config.sample_rate), "audio/wav"
        return audio, "audio/mpeg"


def _words_to_cues(words: list[Any]) -> list[TranscriptCue]:
    """Group Deepgram word timings into sentence-sized cues."""
    cues: list[TranscriptCue] = []
    tokens: list[str] = []
    start = end = 0.0
    for word in words:
        if not isinstance(word, dict):
            continue
        token = str(word.get("punctuated_word") or word.get("word") or "").strip()
        try:
            w_start, w_end = float(word["start"]), float(word["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if not token or not (math.isfinite(w_start) and math.isfinite(w_end)):
            continue
        if not tokens:
            start = w_start
        tokens.append(token)
        end = max(end, w_end)
        if token[-1] in ".!?。！？" or len(tokens) >= _MAX_CUE_WORDS:
            cues.append(TranscriptCue(start, end, " ".join(tokens)))
            tokens = []
    if tokens:
        cues.append(TranscriptCue(start, end, " ".join(tokens)))
    return cues


class DeepgramSTTAdapter(BaseSTTAdapter):
    """POST the raw recording to ``{base}/listen`` (prerecorded audio)."""

    async def _listen(self, audio: bytes, config: STTConfig, content_type: str) -> dict[str, Any]:
        if not audio:
            raise VoiceProviderError("No audio data to transcribe.")
        params: dict[str, str] = {
            "model": config.model or DEFAULT_STT_MODEL,
            "smart_format": "true",
            "punctuate": "true",
        }
        if config.language:
            params["language"] = config.language
        headers = {
            "Content-Type": normalize_stt_content_type(content_type),
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }
        try:
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                resp = await client.post(
                    _join(config.base_url, "listen"), params=params, headers=headers, content=audio
                )
        except httpx.HTTPError as exc:
            raise VoiceProviderError(f"Deepgram STT request error: {exc}") from exc
        _raise_for_provider(resp, "Deepgram STT transcription")
        try:
            alternative = resp.json()["results"]["channels"][0]["alternatives"][0]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise VoiceProviderError("Deepgram STT returned an unexpected response.") from exc
        if not isinstance(alternative, dict) or not isinstance(alternative.get("transcript"), str):
            raise VoiceProviderError("Deepgram STT returned no transcript.")
        return alternative

    async def transcribe(
        self,
        audio: bytes,
        config: STTConfig,
        *,
        filename: str = "audio.webm",
        content_type: str = "application/octet-stream",
    ) -> str:
        # Silence is a valid recording: Deepgram answers with an empty transcript.
        return (await self._listen(audio, config, content_type))["transcript"].strip()

    async def transcribe_cues(
        self,
        audio: bytes,
        config: STTConfig,
        *,
        filename: str = "audio.webm",
        content_type: str = "application/octet-stream",
    ) -> list[TranscriptCue]:
        alternative = await self._listen(audio, config, content_type)
        words = alternative.get("words")
        cues = _words_to_cues(words) if isinstance(words, list) else []
        if cues:
            return cues
        text = alternative["transcript"].strip()
        return [TranscriptCue(0.0, 0.0, text, timed=False)] if text else []


__all__ = ["DeepgramSTTAdapter", "DeepgramTTSAdapter", "split_for_speak"]
