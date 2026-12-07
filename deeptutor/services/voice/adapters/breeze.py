"""Breeze TTS adapter — a LAN FastAPI service speaking its own form fields.

The service (``breeze-tts-api``) exposes::

    POST /v1/audio/speech
    multipart/form-data:
        text=...          # the sentence to speak
        instruction=...   # optional voice/style description
        cfg_scale=4       # guidance strength

and streams raw mono 24 kHz s16le PCM (``Content-Type: audio/pcm``,
``X-Sample-Rate: 24000``). That is not the OpenAI JSON body — ``input`` and
``voice`` do not exist here — so it gets its own adapter like the other native
protocols in this package. The PCM reply is wrapped into WAV by the voice
API because browsers cannot play a headerless stream.

The service's fast path captures fixed text-encoder CUDA graphs at startup.
Its batch-4 profile stops at 256 tokens; a 400-character Chinese paragraph is
already 288 tokens, and the service then closes the stream mid-response
(``RemoteProtocolError: incomplete chunked read``). Long input is therefore
split on sentence boundaries and the PCM replies are concatenated — the same
strategy the user's narration script uses. The split target stays well below
the observed failure point, and a failed chunk is halved and retried.
"""

from __future__ import annotations

import re

import httpx

from deeptutor.services.voice.base import (
    BaseTTSAdapter,
    VoiceProviderError,
    VoiceProviderHTTPError,
    build_auth_headers,
)
from deeptutor.services.voice.config import TTSConfig

#: The value the service documents in its own request example.
DEFAULT_CFG_SCALE = 4.0
#: The service always answers at this rate; ``X-Sample-Rate`` overrides it.
DEFAULT_SAMPLE_RATE = 24000

#: ~216 CJK tokens, safely below the batch-4 CUDA-graph bucket at 256.
MAX_CHUNK_CHARS = 300
#: Do not keep halving below this; the failure is then not a length problem.
MIN_CHUNK_CHARS = 75

_SENTENCE_END = "。！？!?；;…\n"
_CLAUSE_END = "，,、：: "


def _pack(parts: list[str], limit: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for raw in parts:
        part = raw.strip()
        if not part:
            continue
        if len(part) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(part[i : i + limit] for i in range(0, len(part), limit))
            continue
        if current and len(current) + len(part) > limit:
            chunks.append(current)
            current = part
        else:
            current += part
    if current:
        chunks.append(current)
    return chunks


def _split_text(text: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split into sentence-sized chunks, then pack them up to ``limit``."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]

    sentence_re = f"[^{re.escape(_SENTENCE_END)}]*[{re.escape(_SENTENCE_END)}]?"
    clause_re = f"[^{re.escape(_CLAUSE_END)}]*[{re.escape(_CLAUSE_END)}]?"
    units: list[str] = []
    for sentence in re.findall(sentence_re, text):
        if not sentence.strip():
            continue
        if len(sentence) <= limit:
            units.append(sentence)
        else:
            units.extend(re.findall(clause_re, sentence))
    return _pack(units, limit)


def _halve(chunk: str) -> tuple[str, str]:
    """Split near the middle, preferring a sentence or clause boundary."""
    middle = len(chunk) // 2
    boundaries = [
        match.end()
        for match in re.finditer(f"[{re.escape(_SENTENCE_END + _CLAUSE_END)}]", chunk)
        if MIN_CHUNK_CHARS <= match.end() <= middle
    ]
    cut = boundaries[-1] if boundaries else middle
    return chunk[:cut], chunk[cut:]


def _speech_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise VoiceProviderError("No endpoint URL configured for Breeze TTS.")
    if base.endswith("/audio/speech"):
        return base
    if base.endswith("/v1"):
        return f"{base}/audio/speech"
    return f"{base}/v1/audio/speech"


def _audio_content_type(response: httpx.Response, sample_rate: int) -> str:
    """Raw PCM with its rate attached, so the API can wrap it into WAV."""
    header = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if header not in {"audio/pcm", "audio/x-pcm", "audio/l16", "application/octet-stream", ""}:
        return response.headers.get("content-type") or "audio/pcm"
    return f"audio/pcm; rate={sample_rate}"


class BreezeTTSAdapter(BaseTTSAdapter):
    """POST multipart forms and return the streamed PCM bytes concatenated."""

    async def _post_chunk(
        self,
        client: httpx.AsyncClient,
        url: str,
        text: str,
        *,
        cfg_scale: float,
        instruction: str,
        seed: int | None,
        headers: dict[str, str],
        sample_rate: int,
    ) -> tuple[bytes, str]:
        form: list[tuple[str, tuple[str | None, str]]] = [
            ("text", (None, text)),
            ("cfg_scale", (None, f"{cfg_scale:g}")),
        ]
        if instruction:
            form.append(("instruction", (None, instruction)))
        if seed is not None:
            form.append(("seed", (None, str(seed))))

        resp = await client.post(url, headers=headers, files=form)
        if resp.status_code >= 400:
            body = (resp.text or "").strip()[:400]
            raise VoiceProviderHTTPError(
                f"Breeze TTS failed with HTTP {resp.status_code}"
                + (f": {body}" if body else "."),
                status_code=resp.status_code,
                body=body,
            )

        audio = resp.content
        if not audio:
            raise VoiceProviderError("Breeze TTS returned empty audio.")

        try:
            rate = int(resp.headers.get("x-sample-rate") or sample_rate)
        except ValueError:
            rate = sample_rate or DEFAULT_SAMPLE_RATE
        return audio, _audio_content_type(resp, rate)

    async def _synthesize_chunk(
        self,
        client: httpx.AsyncClient,
        url: str,
        text: str,
        **kwargs,
    ) -> tuple[bytes, str]:
        try:
            return await self._post_chunk(client, url, text, **kwargs)
        except httpx.RemoteProtocolError as exc:
            # The service closes the stream when the text needs a CUDA-graph
            # bucket it did not warm up. Halving finds a length it can serve.
            if len(text) <= MIN_CHUNK_CHARS:
                raise VoiceProviderError(f"Breeze TTS request error: {exc}") from exc
            first, second = _halve(text)
            if not first or not second:
                raise VoiceProviderError(f"Breeze TTS request error: {exc}") from exc
            audio_a, content_type = await self._synthesize_chunk(
                client, url, first, **kwargs
            )
            audio_b, content_type = await self._synthesize_chunk(
                client, url, second, **kwargs
            )
            return audio_a + audio_b, content_type

    async def synthesize(self, text: str, config: TTSConfig) -> tuple[bytes, str]:
        url = _speech_url(config.base_url)
        cfg_scale = config.cfg_scale if config.cfg_scale is not None else DEFAULT_CFG_SCALE
        instruction = (config.instructions or "").strip()
        headers = {
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }
        chunks = _split_text(text) or [text]

        audio_parts: list[bytes] = []
        content_type = "audio/pcm; rate=24000"
        try:
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                for chunk in chunks:
                    audio, content_type = await self._synthesize_chunk(
                        client,
                        url,
                        chunk,
                        cfg_scale=cfg_scale,
                        instruction=instruction,
                        seed=config.seed,
                        headers=headers,
                        sample_rate=config.sample_rate,
                    )
                    audio_parts.append(audio)
        except httpx.HTTPError as exc:
            raise VoiceProviderError(f"Breeze TTS request error: {exc}") from exc

        return b"".join(audio_parts), content_type


__all__ = ["BreezeTTSAdapter"]
