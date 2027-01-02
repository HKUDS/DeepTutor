"""Completed file reuse for chat read-aloud."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import voice as voice_router
from deeptutor.services import voice
from deeptutor.services.config import provider_runtime
from deeptutor.services.voice import replay, segments
from deeptutor.services.voice.base import VoiceProviderError
from deeptutor.services.voice.config import TTSConfig


@pytest.fixture
def synthesis(monkeypatch):
    config = TTSConfig(model="speech", voice="reader")
    monkeypatch.setattr(provider_runtime, "resolve_tts_runtime_config", lambda **_: replace(config))
    monkeypatch.setattr(voice, "_math_speak_from_settings", lambda: True)
    monkeypatch.setattr(voice, "read_aloud_cache", replay.AudioReplayCache())
    provider = AsyncMock(return_value=(b"complete audio", "audio/mpeg"))
    monkeypatch.setattr(segments, "synthesize_with_timeout", provider)
    return config, provider


def test_read_aloud_reuses_an_accounts_file_for_the_effective_text_and_settings(
    synthesis, monkeypatch
):
    config, provider = synthesis
    caller = SimpleNamespace(id="first")
    monkeypatch.setattr(voice_router, "get_current_user", lambda: caller)
    app = FastAPI()
    app.include_router(voice_router.router, prefix="/api/voice")
    with TestClient(app) as client:

        def read(text="Hello", **options):
            response = client.post("/api/voice/tts", json={"text": text, **options})
            assert response.status_code == 200
            assert response.content == b"complete audio"
            assert response.headers["content-type"] == "audio/mpeg"

        read("**Hello**")
        read()
        assert provider.await_count == 1
        caller.id = "second"
        read()
        read("Different words")
        read(voice="another voice")
        read(format="wav")
        config.extra_headers["X-Profile"] = "alternate"
        read()
        config.api_key = "different-test-key"
        read()
        assert provider.await_count == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [VoiceProviderError("unavailable"), asyncio.CancelledError()])
async def test_only_successful_read_aloud_files_are_reused(synthesis, error):
    _, provider = synthesis
    audio = (b"result", "audio/mpeg")
    provider.side_effect = [error, audio, audio, audio]
    with pytest.raises(type(error)):
        await voice.synthesize_speech("Hello", replay_for_user="reader")
    assert await voice.synthesize_speech("Hello", replay_for_user="reader") == audio
    assert await voice.synthesize_speech("Hello", replay_for_user="reader") == audio
    assert provider.await_count == 2
    # Provider checks and video generation omit the read-aloud account ID.
    await voice.synthesize_speech("Hello")
    await voice.synthesize_speech("Hello")
    assert provider.await_count == 4


def test_cache_limits_and_expiry(monkeypatch):
    now = 0
    monkeypatch.setattr(replay, "monotonic", lambda: now)
    cache = replay.AudioReplayCache(max_bytes=6, max_entries=2, ttl=5)
    clip = (b"abc", "audio/mpeg")
    cache.put(b"a", clip)
    cache.put(b"b", clip)
    assert cache.get(b"a") == clip
    cache.put(b"c", clip)
    assert cache.get(b"b") is None  # Least recently played.
    cache.put(b"d", (b"1234", "audio/mpeg"))
    assert cache.get(b"a") is None
    assert cache.get(b"c") is None  # Byte budget evicts another file.
    cache.put(b"large", (b"1234567", "audio/mpeg"))
    cache.put(b"empty", (b"", "audio/mpeg"))
    assert cache.get(b"large") is None
    assert cache.get(b"empty") is None
    now = 4
    assert cache.get(b"d") is not None
    now = 5
    assert cache.get(b"d") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("stream_mp3", [False, True])
@pytest.mark.parametrize("provider_error", [False, True])
async def test_playback_caches_only_a_complete_stream(monkeypatch, stream_mp3, provider_error):
    from types import SimpleNamespace

    from deeptutor.services.voice import replay as replay_store
    from deeptutor.services.voice.base import TTSConfig

    starts = []

    async def stream(text, config):
        starts.append(text)
        yield b"\x00\x00"
        if provider_error and len(starts) == 1:
            raise VoiceProviderError("Synthesis interrupted")
        yield b"\x01\x00"

    config = TTSConfig(model="test", voice="reader")
    monkeypatch.setattr(
        voice,
        "_prepare_speech",
        lambda text, **_: (
            SimpleNamespace(stream_pcm=stream, stream_mp3=stream),
            text,
            config,
        ),
    )
    monkeypatch.setattr(voice, "read_aloud_cache", replay_store.AudioReplayCache())
    partial = await voice.synthesize_for_playback(
        "read", replay_for_user="alice", stream_mp3=stream_mp3
    )
    await anext(partial)
    if provider_error:
        with pytest.raises(VoiceProviderError):
            await anext(partial)
    else:
        await partial.aclose()
    full = await voice.synthesize_for_playback(
        "read", replay_for_user="alice", stream_mp3=stream_mp3
    )
    assert len([chunk async for chunk in full]) == 2
    # Both clients can play a completed audio file, even across streamed formats.
    data, mime = await voice.synthesize_for_playback(
        "read", replay_for_user="alice", stream_mp3=not stream_mp3
    )
    if stream_mp3:
        assert (data, mime) == (b"\x00\x00\x01\x00", "audio/mpeg")
    else:
        assert mime == "audio/wav" and data.startswith(b"RIFF")
    assert len(starts) == 2
