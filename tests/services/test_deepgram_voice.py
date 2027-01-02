"""Deepgram Aura TTS and Nova STT: the native REST protocol, offline."""

from __future__ import annotations

import io
import json
from typing import Any
import unittest
from unittest.mock import patch
import wave

import httpx

from deeptutor.services.config.provider_runtime import (
    STT_PROVIDERS,
    TTS_PROVIDERS,
    resolve_stt_runtime_config,
    resolve_tts_runtime_config,
)
from deeptutor.services.voice import synthesize_speech
from deeptutor.services.voice.adapters import get_stt_adapter, get_tts_adapter
from deeptutor.services.voice.adapters.deepgram import (
    DeepgramSTTAdapter,
    DeepgramTTSAdapter,
)
from deeptutor.services.voice.base import TranscriptCue, VoiceProviderHTTPError
from deeptutor.services.voice.config import AUTH_TOKEN, STTConfig, TTSConfig
from deeptutor.services.voice.options import voice_options


def _catalog(service: str, model: str) -> dict[str, Any]:
    return {
        "version": 1,
        "services": {
            service: {
                "active_profile_id": "p",
                "active_model_id": "m",
                "profiles": [
                    {
                        "id": "p",
                        "binding": "deepgram",
                        "api_key": "dg-key",
                        "models": [{"id": "m", "model": model}],
                    }
                ],
            }
        },
    }


class DeepgramVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, handler, coro_factory):
        requests: list[httpx.Request] = []

        def record(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return handler(request)

        client_class = httpx.AsyncClient
        with patch(
            "deeptutor.services.voice.adapters.deepgram.httpx.AsyncClient",
            side_effect=lambda **kw: client_class(transport=httpx.MockTransport(record), **kw),
        ):
            result = await coro_factory()
        return result, requests

    def tts_config(self, **overrides: Any) -> TTSConfig:
        values = {
            "model": "aura-2-thalia-en",
            "adapter": "deepgram_tts",
            "auth_style": AUTH_TOKEN,
            "api_key": "dg-key",
            "base_url": "https://api.deepgram.com/v1",
        }
        return TTSConfig(**(values | overrides))

    def stt_config(self, **overrides: Any) -> STTConfig:
        values = {
            "model": "nova-3",
            "adapter": "deepgram_stt",
            "auth_style": AUTH_TOKEN,
            "api_key": "dg-key",
            "base_url": "https://api.deepgram.com/v1",
        }
        return STTConfig(**(values | overrides))

    def test_provider_is_wired_into_the_voice_catalog(self) -> None:
        assert get_tts_adapter("deepgram_tts").__class__ is DeepgramTTSAdapter
        assert get_stt_adapter("deepgram_stt").__class__ is DeepgramSTTAdapter
        assert TTS_PROVIDERS["deepgram"].auth_style == AUTH_TOKEN
        assert STT_PROVIDERS["deepgram"].auth_style == AUTH_TOKEN

        tts = resolve_tts_runtime_config(_catalog("tts", "aura-2-luna-en"))
        assert (tts.adapter, tts.auth_style, tts.base_url, tts.response_format) == (
            "deepgram_tts",
            AUTH_TOKEN,
            "https://api.deepgram.com/v1",
            "mp3",
        )
        stt = resolve_stt_runtime_config(_catalog("stt", "nova-3"))
        assert (stt.adapter, stt.auth_style, stt.base_url) == (
            "deepgram_stt",
            AUTH_TOKEN,
            "https://api.deepgram.com/v1",
        )
        assert [m["id"] for m in voice_options("deepgram", "stt")["models"]] == [
            "nova-3",
            "nova-2",
        ]

    async def test_tts_request_shape_and_voice_override(self) -> None:
        (audio, mime), requests = await self.call(
            lambda _: httpx.Response(200, content=b"ID3", headers={"content-type": "audio/mpeg"}),
            lambda: DeepgramTTSAdapter().synthesize(
                "Hello there.", self.tts_config(voice="aura-2-apollo-en")
            ),
        )
        assert (audio, mime) == (b"ID3", "audio/mpeg")
        [request] = requests
        assert request.url.path == "/v1/speak"
        assert dict(request.url.params) == {"model": "aura-2-apollo-en", "encoding": "mp3"}
        assert request.headers["authorization"] == "Token dg-key"
        assert json.loads(request.content) == {"text": "Hello there."}

    async def test_long_text_uses_the_shared_splitter_within_deepgrams_limit(self) -> None:
        # Listed and unlisted Aura models both carry the 2,000-character limit.
        for model in ("aura-2-thalia-en", "aura-2-luna-en"):
            assert resolve_tts_runtime_config(_catalog("tts", model)).max_input_chars == 2000

        text = " ".join(f"Sentence number {i} is here." for i in range(150))
        (audio, mime), requests = await self.call(
            lambda _: httpx.Response(200, content=b"\x01\x00" * 4),
            lambda: synthesize_speech(
                text, catalog=_catalog("tts", "aura-2-thalia-en"), response_format="wav"
            ),
        )
        sent = [json.loads(request.content)["text"] for request in requests]
        assert len(sent) > 1 and all(len(piece) <= 2000 for piece in sent)
        assert sorted(" ".join(sent).split()) == sorted(text.split())
        assert mime == "audio/wav"
        assert requests[0].url.params["encoding"] == "linear16"
        assert requests[0].url.params["container"] == "none"
        with wave.open(io.BytesIO(audio)) as wav:
            assert wav.getnframes() == 4 * len(sent)

    async def test_error_statuses_are_actionable(self) -> None:
        for status, hint in [(401, "API key"), (429, "rate limit")]:
            with self.assertRaises(VoiceProviderHTTPError) as ctx:
                await self.call(
                    lambda _, s=status: httpx.Response(s, text="secret body"),
                    lambda: DeepgramTTSAdapter().synthesize("Hi.", self.tts_config()),
                )
            assert ctx.exception.status_code == status
            assert hint in str(ctx.exception) and "secret body" not in str(ctx.exception)

    async def test_stt_raw_body_and_word_timed_cues(self) -> None:
        words = [
            {"word": "hello", "punctuated_word": "Hello", "start": 0.1, "end": 0.4},
            {"word": "world", "punctuated_word": "world.", "start": 0.5, "end": 0.9},
            {"word": "again", "punctuated_word": "Again", "start": 1.2, "end": 1.6},
        ]
        body = {"results": {"channels": [{"alternatives": [
            {"transcript": "Hello world. Again", "words": words}
        ]}]}}  # fmt: skip
        cues, requests = await self.call(
            lambda _: httpx.Response(200, json=body),
            lambda: DeepgramSTTAdapter().transcribe_cues(
                b"webm-bytes",
                self.stt_config(language="en"),
                content_type="audio/webm;codecs=opus",
            ),
        )
        [request] = requests
        assert request.url.path == "/v1/listen"
        assert dict(request.url.params) == {
            "model": "nova-3",
            "smart_format": "true",
            "punctuate": "true",
            "language": "en",
        }
        assert request.headers["content-type"] == "audio/webm"
        assert request.headers["authorization"] == "Token dg-key"
        assert request.content == b"webm-bytes"
        assert cues == [
            TranscriptCue(0.1, 0.9, "Hello world."),
            TranscriptCue(1.2, 1.6, "Again"),
        ]

    async def test_stt_transcript_and_untimed_fallback(self) -> None:
        body = {"results": {"channels": [{"alternatives": [{"transcript": " Hi there "}]}]}}
        text, _ = await self.call(
            lambda _: httpx.Response(200, json=body),
            lambda: DeepgramSTTAdapter().transcribe(b"a", self.stt_config()),
        )
        assert text == "Hi there"
        cues, _ = await self.call(
            lambda _: httpx.Response(200, json=body),
            lambda: DeepgramSTTAdapter().transcribe_cues(b"a", self.stt_config()),
        )
        assert cues == [TranscriptCue(0.0, 0.0, "Hi there", timed=False)]


if __name__ == "__main__":
    unittest.main()
