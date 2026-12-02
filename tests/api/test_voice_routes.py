"""Voice router tests — /tts and /stt request/response contracts."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from types import SimpleNamespace
from typing import Any
import wave

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from starlette.requests import ClientDisconnect, Request

from deeptutor.api.routers import voice as voice_router
from deeptutor.services import voice
from deeptutor.services.config import provider_runtime
from deeptutor.services.voice import VoiceProviderError
from deeptutor.services.voice.base import VoiceProviderTimeout
from deeptutor.services.voice.replay import AudioReplayCache


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(voice_router.router, prefix="/api/voice")
    return TestClient(app)


def test_tts_returns_audio_bytes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_synth(text: str, *, voice=None, response_format=None, **_: Any):
        captured["text"] = text
        captured["voice"] = voice
        captured["format"] = response_format
        return b"audio-bytes", "audio/mpeg"

    monkeypatch.setattr(voice_router, "synthesize_speech", fake_synth)
    resp = client.post("/api/voice/tts", json={"text": "hello", "voice": "nova"})
    assert resp.status_code == 200
    assert resp.content == b"audio-bytes"
    assert resp.headers["content-type"] == "audio/mpeg"
    assert captured == {"text": "hello", "voice": "nova", "format": None}

    # Explicitly requesting a file format takes precedence over streamed playback.
    resp = client.post(
        "/api/voice/tts",
        json={"text": "hello", "format": "mp3"},
        headers={"Accept": "application/x-ndjson, audio/*"},
    )
    assert resp.content == b"audio-bytes"
    assert captured["format"] == "mp3"


@pytest.mark.parametrize("accept", ["application/x-ndjson, audio/*", "audio/*"])
def test_tts_stream_speaks_an_opening_clip_and_the_remainder(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, accept: str
) -> None:
    monkeypatch.setattr(voice, "read_aloud_cache", AudioReplayCache())
    captured = []
    opening = "Here is the first sentence."
    remainder = ("The rest of this explanation should stay together. " * 8).strip()

    async def synthesize(text: str, _config: voice.TTSConfig) -> tuple[bytes, str]:
        captured.append(text)
        return text.encode(), "audio/mpeg"

    monkeypatch.setattr(
        provider_runtime,
        "resolve_tts_runtime_config",
        lambda **_: voice.TTSConfig(model="test-model", adapter="test", max_input_chars=2000),
    )
    monkeypatch.setattr(
        voice,
        "get_tts_adapter",
        lambda _: SimpleNamespace(synthesize=synthesize, stream_pcm=lambda *_: None),
    )
    request = {"text": f"**{opening}** {remainder}", "stream": True}
    response = client.post("/api/voice/tts", headers={"Accept": accept}, json=request)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/x-ndjson; profile=clips"
    frames = [json.loads(line) for line in response.text.splitlines()]
    assert captured == [opening, remainder.strip()]
    assert [base64.b64decode(frame["audio"]).decode() for frame in frames] == captured
    assert [frame["final"] for frame in frames] == [False, True]

    replay = client.post("/api/voice/tts", headers={"Accept": accept}, json=request)
    assert replay.text == response.text
    assert captured == [opening, remainder]


def test_tts_wraps_pcm_bytes_as_browser_playable_wav(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pcm = b"\x00\x00\x01\x00" * 12

    async def fake_synth(text: str, *, voice=None, response_format=None, **_: Any):
        return pcm, "audio/pcm;rate=24000;channels=1"

    monkeypatch.setattr(voice_router, "synthesize_speech", fake_synth)
    resp = client.post("/api/voice/tts", json={"text": "hello"})

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/wav"
    assert resp.content.startswith(b"RIFF")
    with wave.open(io.BytesIO(resp.content), "rb") as wav:
        assert wav.getframerate() == 24000
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.readframes(wav.getnframes()) == pcm


@pytest.mark.parametrize("complete", [True, False])
@pytest.mark.parametrize("opening_clips", [True, False])
def test_tts_negotiates_stream_and_signals_completion(client, monkeypatch, complete, opening_clips):
    async def samples():
        yield b"12"
        if not complete:
            raise VoiceProviderError("private upstream response")

    async def playback(text, *, voice, replay_for_user, **options):
        assert (text, voice) == ("hello", "speaker")
        assert options == {"opening_clips": opening_clips}
        return samples()

    monkeypatch.setattr(voice_router, "synthesize_for_playback", playback)
    response = client.post(
        "/api/voice/tts",
        json={"text": "hello", "voice": "speaker", **({"stream": True} if opening_clips else {})},
        headers={"Accept": "application/x-ndjson, audio/*"},
    )
    assert response.headers["content-type"].startswith("application/x-ndjson")
    audio, terminal = [json.loads(line) for line in response.iter_lines()]
    assert audio == {"pcm": "MTI=", "sample_rate": 24000}
    assert terminal == ({"done": True} if complete else {"error": "Speech synthesis failed."})


def test_tts_file_only_adapter_serves_the_negotiated_request_once(client, monkeypatch):
    from deeptutor.services.config import provider_runtime
    from deeptutor.services.voice.adapters import get_tts_adapter
    from deeptutor.services.voice.config import TTSConfig

    config = TTSConfig(model="tts-1", adapter="openai_compat")
    monkeypatch.setattr(provider_runtime, "resolve_tts_runtime_config", lambda **_: config)
    calls = []

    async def synthesize(text, config):
        calls.append(text)
        return b"mp3", "audio/mpeg"

    monkeypatch.setattr(get_tts_adapter(config.adapter), "synthesize", synthesize)
    response = client.post(
        "/api/voice/tts",
        json={"text": "hello"},
        headers={"Accept": "application/x-ndjson, audio/*"},
    )
    assert calls == ["hello"]
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content == b"mp3"


@pytest.mark.parametrize(
    "error,status",
    [
        (VoiceProviderError("Speech credentials missing."), 502),
        (VoiceProviderTimeout(), 504),
    ],
)
def test_tts_provider_failure_before_first_chunk_retains_http_status(
    client, monkeypatch, error, status
):
    async def playback(*args, **kwargs):
        async def samples():
            raise error
            yield b"unreachable"

        return samples()

    monkeypatch.setattr(voice_router, "synthesize_for_playback", playback)
    response = client.post(
        "/api/voice/tts",
        json={"text": "hello"},
        headers={"Accept": "application/x-ndjson, audio/*"},
    )
    assert response.status_code == status
    assert response.json()["detail"] == str(error)


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect_at", ["http.response.start", "http.response.body"])
async def test_tts_closes_primed_stream_on_downstream_disconnect(monkeypatch, disconnect_at):
    closed = asyncio.Event()

    async def samples():
        try:
            yield b"12"
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def playback(*args, **kwargs):
        return samples()

    async def send(message):
        if message["type"] == disconnect_at:
            raise OSError("client disconnected")

    async def receive():
        await asyncio.Event().wait()

    monkeypatch.setattr(voice_router, "synthesize_for_playback", playback)
    scope = {
        "type": "http",
        "asgi": {"spec_version": "2.4"},
        "headers": [(b"accept", b"application/x-ndjson, audio/*")],
    }
    response = await voice_router.text_to_speech(
        voice_router.TTSRequest(text="hello"), Request(scope)
    )
    with pytest.raises(ClientDisconnect):
        await response(scope, receive, send)
    assert closed.is_set()


def test_tts_rejects_empty_text(client: TestClient) -> None:
    resp = client.post("/api/voice/tts", json={"text": ""})
    assert resp.status_code == 422  # pydantic min_length


def test_tts_provider_error_is_502(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*_: Any, **__: Any):
        raise VoiceProviderError("upstream down")

    monkeypatch.setattr(voice_router, "synthesize_speech", boom)
    resp = client.post("/api/voice/tts", json={"text": "hi"})
    assert resp.status_code == 502
    assert "upstream down" in resp.json()["detail"]


def test_tts_missing_config_is_400(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_config(*_: Any, **__: Any):
        raise ValueError("No active TTS model is configured.")

    monkeypatch.setattr(voice_router, "synthesize_speech", no_config)
    resp = client.post("/api/voice/tts", json={"text": "hi"})
    assert resp.status_code == 400


def test_tts_timeout_is_504_with_an_actionable_setting(client, monkeypatch) -> None:
    async def timeout(*args, **kwargs):
        raise VoiceProviderTimeout()

    monkeypatch.setattr(voice_router, "synthesize_speech", timeout)
    resp = client.post("/api/voice/tts", json={"text": "hello"})
    assert resp.status_code == 504
    assert "Request timeout (seconds)" in resp.json()["detail"]


def test_stt_returns_text(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_transcribe(audio: bytes, *, filename: str, content_type: str, language=None):
        captured["bytes"] = len(audio)
        captured["filename"] = filename
        captured["content_type"] = content_type
        return "hello world"

    monkeypatch.setattr(voice_router, "transcribe_audio", fake_transcribe)
    resp = client.post(
        "/api/voice/stt",
        files={"file": ("clip.webm", b"audiobytes", "audio/webm")},
    )
    assert resp.status_code == 200
    assert resp.json() == {"text": "hello world"}
    assert captured["filename"] == "clip.webm"
    assert captured["bytes"] == 10
    assert captured["content_type"] == "audio/webm"


def test_stt_forwards_the_browser_reported_mime_verbatim(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The route reports what the client sent; the adapter owns wire shaping.

    Stripping the codec parameter happens once, at the boundary that puts the
    value on the wire (``OpenAICompatSTTAdapter._post_multipart``), so the route
    must not normalize it a second time.
    """
    captured: dict[str, Any] = {}

    async def fake_transcribe(audio: bytes, *, filename: str, content_type: str, language=None):
        captured["content_type"] = content_type
        return "hello"

    monkeypatch.setattr(voice_router, "transcribe_audio", fake_transcribe)
    resp = client.post(
        "/api/voice/stt",
        files={"file": ("recording.webm", b"audiobytes", "audio/webm;codecs=opus")},
    )
    assert resp.status_code == 200
    assert captured["content_type"] == "audio/webm;codecs=opus"


def test_stt_rejects_empty_upload(client: TestClient) -> None:
    resp = client.post(
        "/api/voice/stt",
        files={"file": ("empty.webm", b"", "audio/webm")},
    )
    assert resp.status_code == 400
