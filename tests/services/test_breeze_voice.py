"""Breeze TTS: the LAN service's multipart protocol and PCM framing, offline."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import httpx
import pytest

from deeptutor.services.config.provider_runtime import (
    TTS_PROVIDERS,
    resolve_tts_runtime_config,
)
from deeptutor.services.voice.adapters import get_tts_adapter
from deeptutor.services.voice.adapters.breeze import (
    MAX_CHUNK_CHARS,
    BreezeTTSAdapter,
)
from deeptutor.services.voice.base import VoiceProviderHTTPError
from deeptutor.services.voice.config import TTSConfig
from deeptutor.services.voice.options import voice_options


def config(**overrides: Any) -> TTSConfig:
    values = {
        "model": "breeze-tts",
        "provider_name": "breeze",
        "adapter": "breeze_tts",
        "base_url": "http://192.168.1.39:7860",
        "api_key": "sk-no-key-required",
        "response_format": "pcm",
        "sample_rate": 24000,
        "instructions": "一位声音清亮的年轻女性。",
        "cfg_scale": 4.0,
        "seed": 42,
    }
    values.update(overrides)
    return TTSConfig(**values)


async def invoke(
    tts_config: TTSConfig,
    *,
    text: str = "你好",
    body: bytes = b"\x00\x01",
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> tuple[tuple[bytes, str], list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status,
            content=body,
            headers=headers
            or {"content-type": "audio/pcm", "x-sample-rate": "24000"},
        )

    client_class = httpx.AsyncClient
    with patch(
        "deeptutor.services.voice.adapters.breeze.httpx.AsyncClient",
        side_effect=lambda **kwargs: client_class(
            transport=httpx.MockTransport(handler), **kwargs
        ),
    ):
        result = await BreezeTTSAdapter().synthesize(text, tts_config)
    return result, requests


def test_provider_is_wired_into_the_voice_catalog() -> None:
    assert TTS_PROVIDERS["breeze"].adapter == "breeze_tts"
    assert get_tts_adapter("breeze_tts").__class__ is BreezeTTSAdapter

    options = voice_options("breeze", "tts")
    assert [model["id"] for model in options["models"]] == ["breeze-tts"]
    assert options["models"][0]["formats"] == ["pcm"]
    assert options["models"][0]["instructions"] is True


@pytest.mark.asyncio
async def test_multipart_fields_and_pcm_content_type() -> None:
    (audio, content_type), requests = await invoke(config())

    assert audio == b"\x00\x01"
    assert content_type == "audio/pcm; rate=24000"
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == "http://192.168.1.39:7860/v1/audio/speech"
    assert request.headers["content-type"].startswith("multipart/form-data")
    body = request.content.decode("utf-8")
    assert 'name="text"' in body and "你好" in body
    assert 'name="instruction"' in body and "一位声音清亮的年轻女性。" in body
    assert 'name="cfg_scale"' in body and "4" in body
    assert 'name="seed"' in body and "42" in body


@pytest.mark.asyncio
async def test_instruction_is_omitted_when_blank() -> None:
    _, requests = await invoke(config(instructions="  "))

    body = requests[0].content.decode("utf-8")
    assert 'name="instruction"' not in body


@pytest.mark.asyncio
async def test_cfg_scale_defaults_to_the_documented_value() -> None:
    _, requests = await invoke(config(cfg_scale=None))

    assert 'name="cfg_scale"' in requests[0].content.decode("utf-8")


@pytest.mark.asyncio
async def test_seed_is_omitted_when_unset() -> None:
    _, requests = await invoke(config(seed=None))

    assert 'name="seed"' not in requests[0].content.decode("utf-8")


def multipart_text(request: httpx.Request) -> str:
    body = request.content.decode("utf-8")
    start = body.index("\r\n\r\n", body.index('name="text"')) + 4
    end = body.index("\r\n--", start)
    return body[start:end]


@pytest.mark.asyncio
async def test_long_text_is_chunked_and_pcm_is_concatenated() -> None:
    # The upstream's batch-4 CUDA graph stops at 256 tokens; ~400 Chinese
    # characters already needs 288. Chunks stay below the bucket and are
    # concatenated, exactly as the narration script does.
    text = "这是一句用于测试分块合成的话。" * 50
    (audio, content_type), requests = await invoke(config(), text=text)

    chunks = [multipart_text(request) for request in requests]
    assert len(chunks) >= 3
    assert all(0 < len(chunk) <= MAX_CHUNK_CHARS for chunk in chunks)
    assert "".join(chunks) == text
    assert audio == b"\x00\x01" * len(requests)
    assert content_type == "audio/pcm; rate=24000"


@pytest.mark.asyncio
async def test_a_rejected_chunk_is_halved_and_retried() -> None:
    text = "这是一句用于测试退避分块的话。" * 30
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(multipart_text(request)) > 200:
            raise httpx.RemoteProtocolError("peer closed connection")
        return httpx.Response(
            200,
            content=b"\x00\x01",
            headers={"content-type": "audio/pcm", "x-sample-rate": "24000"},
        )

    client_class = httpx.AsyncClient
    with patch(
        "deeptutor.services.voice.adapters.breeze.httpx.AsyncClient",
        side_effect=lambda **kwargs: client_class(
            transport=httpx.MockTransport(handler), **kwargs
        ),
    ):
        audio, _ = await BreezeTTSAdapter().synthesize(text, config())

    chunks = [multipart_text(request) for request in requests]
    assert any(len(chunk) > 200 for chunk in chunks)
    served = [chunk for chunk in chunks if len(chunk) <= 200]
    assert "".join(served) == text
    assert audio == b"\x00\x01" * len(served)


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("http://192.168.1.39:7860", "http://192.168.1.39:7860/v1/audio/speech"),
        ("http://192.168.1.39:7860/v1", "http://192.168.1.39:7860/v1/audio/speech"),
        (
            "http://192.168.1.39:7860/v1/audio/speech",
            "http://192.168.1.39:7860/v1/audio/speech",
        ),
    ],
)
@pytest.mark.asyncio
async def test_endpoint_url_accepts_root_or_api_base(base_url: str, expected: str) -> None:
    _, requests = await invoke(config(base_url=base_url))

    assert str(requests[0].url) == expected


@pytest.mark.asyncio
async def test_http_errors_surface_with_status_and_body() -> None:
    with pytest.raises(VoiceProviderHTTPError) as excinfo:
        await invoke(config(), status=503, body=b"model busy")

    assert excinfo.value.status_code == 503
    assert "model busy" in str(excinfo.value)


def catalog(**model: Any) -> dict[str, Any]:
    return {
        "version": 1,
        "connections": [],
        "services": {
            "tts": {
                "active_profile_id": "p",
                "active_model_id": "m",
                "profiles": [
                    {
                        "id": "p",
                        "name": "Breeze TTS",
                        "binding": "breeze",
                        "base_url": "http://192.168.1.39:7860",
                        "api_key": "",
                        "extra_headers": {},
                        "models": [{"id": "m", "model": "breeze-tts", **model}],
                    }
                ],
            }
        },
    }


def test_catalog_resolution_keeps_the_cfg_scale() -> None:
    resolved = resolve_tts_runtime_config(
        catalog(
            response_format="pcm",
            instructions="一位声音清亮的年轻女性。",
            cfg_scale=2.5,
            seed=42,
        )
    )

    assert resolved.provider_name == "breeze"
    assert resolved.adapter == "breeze_tts"
    assert resolved.base_url == "http://192.168.1.39:7860"
    assert resolved.response_format == "pcm"
    assert resolved.instructions == "一位声音清亮的年轻女性。"
    assert resolved.cfg_scale == 2.5
    assert resolved.seed == 42
    assert resolved.sample_rate == 24000
