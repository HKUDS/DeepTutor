"""DeepSeek native TTS: the ``/v1/tools/tts`` protocol, offline."""

from __future__ import annotations

import json
from typing import Any
import unittest
from unittest.mock import patch

import httpx

from deeptutor.services.config.provider_runtime import TTS_PROVIDERS
from deeptutor.services.voice.adapters import get_tts_adapter
from deeptutor.services.voice.adapters.deepseek import DeepSeekTTSAdapter
from deeptutor.services.voice.audio import pcm_to_wav
from deeptutor.services.voice.base import VoiceProviderError, VoiceProviderHTTPError
from deeptutor.services.voice.config import TTSConfig
from deeptutor.services.voice.options import voice_options

_SAMPLE_WAV = pcm_to_wav(bytes(8), 24000)


class DeepSeekTTSTests(unittest.IsolatedAsyncioTestCase):
    """Exercise DeepSeek's wire protocol without making external requests."""

    def config(self, **overrides: Any) -> TTSConfig:
        values = {
            "model": "deepseek-tts",
            "provider_name": "deepseek",
            "adapter": "deepseek_tts",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "test-key",
            "voice": "stella",
            "response_format": "wav",
        }
        values.update(overrides)
        return TTSConfig(**values)

    async def invoke(
        self,
        config: TTSConfig,
        *,
        text: str = "你好",
        body: bytes = _SAMPLE_WAV,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> tuple[tuple[bytes, str], list[httpx.Request]]:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(
                status,
                content=body,
                headers=headers if headers is not None else {"content-type": "audio/wav"},
            )

        client_class = httpx.AsyncClient
        with patch(
            "deeptutor.services.voice.adapters.deepseek.httpx.AsyncClient",
            side_effect=lambda **kwargs: client_class(
                transport=httpx.MockTransport(handler), **kwargs
            ),
        ):
            result = await DeepSeekTTSAdapter().synthesize(text, config)
        return result, requests

    def test_provider_is_wired_into_the_voice_catalog(self) -> None:
        assert TTS_PROVIDERS["deepseek"].adapter == "deepseek_tts"
        assert TTS_PROVIDERS["deepseek"].default_voice == "stella"
        assert get_tts_adapter("deepseek_tts").__class__ is DeepSeekTTSAdapter

        options = voice_options("deepseek", "tts")
        assert [model["id"] for model in options["models"]] == ["deepseek-tts"]
        assert options["models"][0]["formats"] == ["wav", "pcm"]
        assert [voice["id"] for voice in options["models"][0]["voices"]] == [
            "stella",
            "tide",
        ]

    async def test_request_uses_the_native_tools_tts_shape(self) -> None:
        result, requests = await self.invoke(self.config(voice="tide"))

        assert result == (_SAMPLE_WAV, "audio/wav")
        assert len(requests) == 1
        request = requests[0]
        assert str(request.url) == "https://api.deepseek.com/v1/tools/tts"
        assert request.headers["Authorization"] == "Bearer test-key"
        assert json.loads(request.content) == {
            "text": "你好",
            "voice_id": "tide",
            "format": "wav",
            "filter_markdown": False,
        }

    async def test_gateway_error_page_is_rejected_on_http_success(self) -> None:
        with self.assertRaisesRegex(VoiceProviderError, "non-audio"):
            await self.invoke(
                self.config(),
                body=b"<html>upstream error</html>",
                headers={"content-type": "text/html"},
            )

    async def test_binary_response_still_needs_a_wav_container(self) -> None:
        with self.assertRaisesRegex(VoiceProviderError, "invalid WAV"):
            await self.invoke(self.config(), body=b"<html>failure</html>", headers={})
        pcm, _ = await self.invoke(
            self.config(response_format="pcm"),
            body=bytes(8),
            headers={"content-type": "application/octet-stream"},
        )
        assert pcm == (bytes(8), "audio/pcm")

    async def test_voice_defaults_to_stella(self) -> None:
        _, requests = await self.invoke(self.config(voice=""))

        assert json.loads(requests[0].content)["voice_id"] == "stella"

    async def test_unknown_format_falls_back_to_wav(self) -> None:
        _, requests = await self.invoke(self.config(response_format="mp3"))

        assert json.loads(requests[0].content)["format"] == "wav"

    async def test_endpoint_url_accepts_root_api_base_or_full_path(self) -> None:
        for base, expected in [
            ("https://api.deepseek.com", "https://api.deepseek.com/v1/tools/tts"),
            ("https://api.deepseek.com/v1", "https://api.deepseek.com/v1/tools/tts"),
            (
                "https://api.deepseek.com/v1/tools/tts",
                "https://api.deepseek.com/v1/tools/tts",
            ),
        ]:
            _, requests = await self.invoke(self.config(base_url=base))
            assert str(requests[0].url) == expected

    async def test_content_type_falls_back_to_the_requested_format(self) -> None:
        wav, _ = await self.invoke(self.config(response_format="wav"), headers={})
        pcm, _ = await self.invoke(self.config(response_format="pcm"), headers={})

        assert wav[1] == "audio/wav"
        assert pcm[1] == "audio/pcm"

    async def test_http_errors_surface_status_and_body(self) -> None:
        with self.assertRaises(VoiceProviderHTTPError) as ctx:
            await self.invoke(self.config(), status=401, body=b'{"error":"bad key"}')

        assert ctx.exception.status_code == 401
        assert "bad key" in ctx.exception.body

    async def test_empty_audio_is_rejected(self) -> None:
        with self.assertRaises(VoiceProviderError):
            await self.invoke(self.config(), body=b"")
