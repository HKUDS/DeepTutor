from __future__ import annotations

import asyncio
import gc
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
from typing import Any
import warnings
import wave

import pytest

from deeptutor.capabilities.audio_overview import pipeline as pipeline_module
from deeptutor.capabilities.audio_overview.capability import AudioOverviewCapability
from deeptutor.capabilities.audio_overview.pipeline import (
    AudioOverviewError,
    AudioOverviewPipeline,
    AudioOverviewScript,
    RetrievedContext,
    SourceCitation,
    _render_audio,
    normalize_rag_result,
    parse_script,
)
from deeptutor.capabilities.audio_overview.request_config import AudioOverviewRequestConfig
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.runtime.bootstrap.builtin_capabilities import (
    BUILTIN_CAPABILITY_CLASSES,
    BUILTIN_CAPABILITY_SPECS,
)
from deeptutor.runtime.request_contracts import CAPABILITY_CONFIG_MODELS
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.session._turn_runtime_shared import _should_capture_assistant_content


def test_audio_overview_is_registered_with_request_contract() -> None:
    assert "audio_overview" in BUILTIN_CAPABILITY_CLASSES
    assert (
        BUILTIN_CAPABILITY_SPECS["audio_overview"].class_path
        == (BUILTIN_CAPABILITY_CLASSES["audio_overview"])
    )
    assert CAPABILITY_CONFIG_MODELS["audio_overview"] is AudioOverviewRequestConfig

    manifest = AudioOverviewCapability.manifest
    assert manifest.stages == [
        "retrieving",
        "script_writing",
        "voice_generation",
        "publishing",
    ]
    assert manifest.request_schema["properties"]["target_minutes"]["default"] == 5


@pytest.mark.asyncio
async def test_audio_overview_requires_kb_before_external_calls() -> None:
    capability = AudioOverviewCapability()
    with pytest.raises(AudioOverviewError, match="knowledge base"):
        await capability.run(UnifiedContext(user_message="Summarize"), StreamBus())


def test_parse_script_enforces_alternation_and_known_citations() -> None:
    script = parse_script(
        json.dumps(
            {
                "title": "Overview",
                "segments": [
                    {"speaker": "host", "text": "Welcome.", "source_ids": []},
                    {"speaker": "expert", "text": "The mechanism.", "source_ids": ["S1", "S1"]},
                ],
            }
        ),
        {"S1"},
    )
    assert script.segments[1].source_ids == ["S1"]

    with pytest.raises(AudioOverviewError, match="segment 2"):
        parse_script(
            json.dumps(
                {
                    "title": "Overview",
                    "segments": [
                        {"speaker": "host", "text": "Welcome."},
                        {"speaker": "host", "text": "Wrong role."},
                    ],
                }
            ),
            {"S1"},
        )

    with pytest.raises(AudioOverviewError, match="Invalid citation"):
        parse_script(
            json.dumps(
                {
                    "title": "Overview",
                    "segments": [
                        {"speaker": "host", "text": "Welcome."},
                        {"speaker": "expert", "text": "Claim.", "source_ids": ["S9"]},
                    ],
                }
            ),
            {"S1"},
        )


def test_normalize_rag_result_maps_bounded_citations() -> None:
    context = normalize_rag_result(
        {
            "answer": "Grounded answer",
            "sources": [
                {
                    "title": "/tmp/library/Systems Design.pdf",
                    "page": 4,
                    "text": "Queues absorb bursts." * 300,
                }
            ],
        }
    )

    assert context.citation_ids == {"S1"}
    citation = context.citations[0]
    assert citation.title == "Systems Design.pdf"
    assert citation.locator == "4"
    assert len(citation.snippet) == 2_000


@pytest.mark.asyncio
async def test_pipeline_generates_two_voices_and_publishes_workspace_items(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    rag_calls: list[tuple[str, str, int]] = []

    async def fake_rag(query: str, kb_name: str, *, top_k: int) -> dict[str, Any]:
        rag_calls.append((query, kb_name, top_k))
        return {
            "answer": "Retries use bounded backoff.",
            "sources": [{"title": "Reliability.pdf", "page": 2, "text": "Retry with backoff."}],
        }

    async def fake_complete(prompt: str, system_prompt: str) -> str:
        assert "Reliability.pdf" in prompt
        assert system_prompt
        return json.dumps(
            {
                "title": "Reliability Overview",
                "segments": [
                    {"speaker": "host", "text": "Let's begin.", "source_ids": []},
                    {
                        "speaker": "expert",
                        "text": "Backoff controls retries.",
                        "source_ids": ["S1"],
                    },
                ],
            }
        )

    speech_calls: list[dict[str, Any]] = []

    async def fake_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        speech_calls.append({"text": text, **kwargs})
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(24000)
            output.writeframes(b"\x00\x00" * 2400)
        return buffer.getvalue(), "audio/wav"

    published: list[list[dict[str, Any]]] = []

    class FakeWorkspaceService:
        def binding_by_id(self, workspace_id: str) -> SimpleNamespace:
            assert workspace_id == "ws_test"
            return SimpleNamespace(workspace_id=workspace_id)

        def publish(self, binding: SimpleNamespace, rows: list[dict[str, Any]]) -> list[Any]:
            published.append(rows)
            return [
                SimpleNamespace(
                    to_dict=lambda row=row, index=index: {
                        "workspace_id": binding.workspace_id,
                        "workspace_item_id": f"wsi_{index}",
                        "relative_path": row["path"],
                        "filename": Path(row["path"]).name,
                        "mime_type": "audio/mpeg" if index == 0 else "text/markdown",
                        "url": f"/files/workspace-items/{index}",
                        "title": row["title"],
                        "caption": row["caption"],
                        "generated": True,
                    }
                )
                for index, row in enumerate(rows)
            ]

    import deeptutor.services.workspace as workspace_module

    monkeypatch.setattr(
        workspace_module,
        "get_content_workspace_service",
        lambda: FakeWorkspaceService(),
    )

    output_dir = tmp_path / "outputs" / "audio_overview" / "session" / "turn"
    pipeline = AudioOverviewPipeline(
        language="en",
        system_prompt="Return JSON.",
        instruction_prompt="Create the overview.",
        rag_search_func=fake_rag,
        complete_func=fake_complete,
        speech_func=fake_speech,
        workspace_output_dir=output_dir,
        workspace_logical_dir="outputs/audio_overview/session/turn",
        workspace_id="ws_test",
    )
    context = await pipeline.retrieve(
        topic="reliability",
        kb_name="engineering",
        request_config=AudioOverviewRequestConfig(),
    )
    script = await pipeline.generate_script(
        topic="reliability",
        context=context,
        request_config=AudioOverviewRequestConfig(),
    )
    artifacts = await pipeline.publish(
        turn_id="turn-42",
        script=script,
        context=context,
        request_config=AudioOverviewRequestConfig(host_voice="alloy", expert_voice="nova"),
    )

    assert rag_calls == [("reliability audio overview", "engineering", 6)]
    assert [call["voice"] for call in speech_calls] == ["alloy", "nova"]
    with wave.open(str(artifacts.audio_path), "rb") as audio:
        assert audio.getnframes() == 4800
        assert audio.getframerate() == 24000
    assert "[S1] Reliability.pdf" in artifacts.transcript_path.read_text(encoding="utf-8")
    assert [row["path"] for row in published[0]] == [
        "outputs/audio_overview/session/turn/turn-42-audio-overview.wav",
        "outputs/audio_overview/session/turn/turn-42-audio-overview.md",
    ]
    assert [item["workspace_item_id"] for item in artifacts.workspace_items] == [
        "wsi_0",
        "wsi_1",
    ]


def _two_speaker_pipeline(tmp_path: Path) -> AudioOverviewPipeline:
    # No injected speech_func: exercises the runtime path that resolves
    # voices from the catalog, like the real server does.
    return AudioOverviewPipeline(
        language="en",
        system_prompt="Return JSON.",
        instruction_prompt="Create the overview.",
        workspace_output_dir=tmp_path,
    )


async def _silent_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(24000)
        output.writeframes(b"\x00\x00" * 2400)
    return buffer.getvalue(), "audio/wav"


def _two_speaker_inputs() -> tuple[Any, Any]:
    script = AudioOverviewScript(
        title="Voices",
        segments=[
            {"speaker": "host", "text": "Let's begin.", "source_ids": []},
            {"speaker": "expert", "text": "Backoff controls retries.", "source_ids": []},
        ],
    )
    context = SimpleNamespace(citations=[])
    return script, context


@pytest.mark.asyncio
async def test_publish_falls_back_to_configured_voices_without_voice_discovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """OpenAI-compatible providers report no voices, so the catalog decides."""

    import deeptutor.services.config.provider_runtime as provider_runtime
    import deeptutor.services.voice.options as voice_options

    monkeypatch.setattr(
        provider_runtime,
        "resolve_tts_runtime_config",
        lambda: SimpleNamespace(
            provider_name="openai",
            model="some-tts",
            voice="female",
            expert_voice="male",
        ),
    )
    monkeypatch.setattr(
        voice_options,
        "voice_model_options",
        lambda provider, service, model: {"voices": []},
    )

    used_voices: list[str] = []

    async def fake_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        used_voices.append(str(kwargs.get("voice")))
        return await _silent_speech(text, **kwargs)

    import deeptutor.services.voice as voice_module

    monkeypatch.setattr(voice_module, "synthesize_speech", fake_speech)

    script, context = _two_speaker_inputs()
    pipeline = _two_speaker_pipeline(tmp_path)

    await pipeline.publish(
        turn_id="turn-voices",
        script=script,
        context=context,
        request_config=AudioOverviewRequestConfig(),
    )

    assert used_voices == ["female", "male"]


@pytest.mark.asyncio
async def test_publish_names_the_two_voice_requirement_when_nothing_is_configured(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import deeptutor.services.config.provider_runtime as provider_runtime
    import deeptutor.services.voice.options as voice_options

    monkeypatch.setattr(
        provider_runtime,
        "resolve_tts_runtime_config",
        lambda: SimpleNamespace(
            provider_name="openai",
            model="some-tts",
            voice="female",
            expert_voice="",
        ),
    )
    monkeypatch.setattr(
        voice_options,
        "voice_model_options",
        lambda provider, service, model: {"voices": []},
    )

    async def unused_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        raise AssertionError("no audio should be requested without two voices")

    import deeptutor.services.voice as voice_module

    monkeypatch.setattr(voice_module, "synthesize_speech", unused_speech)

    script, context = _two_speaker_inputs()
    pipeline = _two_speaker_pipeline(tmp_path)

    with pytest.raises(AudioOverviewError, match="distinct host and expert voices"):
        await pipeline.publish(
            turn_id="turn-voices",
            script=script,
            context=context,
            request_config=AudioOverviewRequestConfig(),
        )


async def _run_capability_with_fake_pipeline() -> list[Any]:
    async def fake_retrieve(self, **kwargs: Any) -> Any:
        return normalize_rag_result(
            {
                "answer": "Context",
                "sources": [{"title": "Source.pdf", "page": 1, "text": "Evidence"}],
            }
        )

    async def fake_generate(self, **kwargs: Any) -> Any:
        return parse_script(
            json.dumps(
                {
                    "title": "Overview",
                    "segments": [
                        {"speaker": "host", "text": "Hello."},
                        {"speaker": "expert", "text": "Detail.", "source_ids": ["S1"]},
                    ],
                }
            ),
            {"S1"},
        )

    async def fake_publish(self, **kwargs: Any) -> Any:
        from deeptutor.capabilities.audio_overview.pipeline import AudioOverviewArtifacts

        return AudioOverviewArtifacts(
            title="Overview",
            script=kwargs["script"],
            transcript="# Overview\n",
            audio_path=Path("/tmp/unused.mp3"),
            transcript_path=Path("/tmp/unused.md"),
            citations=[{"source_id": "S1", "title": "Source.pdf", "locator": "1"}],
            workspace_items=[
                {"workspace_item_id": "audio", "filename": "overview.mp3"},
                {"workspace_item_id": "transcript", "filename": "overview.md"},
            ],
        )

    from unittest.mock import patch

    with (
        patch.object(AudioOverviewPipeline, "retrieve", fake_retrieve),
        patch.object(AudioOverviewPipeline, "generate_script", fake_generate),
        patch.object(AudioOverviewPipeline, "publish", fake_publish),
    ):
        bus = StreamBus()
        events: list[Any] = []

        async def consume() -> None:
            async for event in bus.subscribe():
                events.append(event)

        consumer = asyncio.create_task(consume())
        await asyncio.sleep(0)
        context = UnifiedContext(
            user_message="overview",
            knowledge_bases=["kb"],
            runtime=SimpleNamespace(
                workspace=SimpleNamespace(
                    output_dir="/tmp",
                    logical_output_dir="outputs/audio_overview/s/t",
                    workspace_id="ws",
                )
            ),
        )
        await AudioOverviewCapability().run(context, bus)
        await bus.close()
        await consumer
    return events


@pytest.mark.asyncio
async def test_capability_publishes_two_workspace_attachments() -> None:
    events = await _run_capability_with_fake_pipeline()

    source_events = [event for event in events if event.type == StreamEventType.SOURCES]
    assert len(source_events) == 2
    workspace_items = source_events[-1].metadata["sources"]
    assert [item["workspace_item_id"] for item in workspace_items] == [
        "audio",
        "transcript",
    ]
    assert all(item["type"] == "workspace_item" for item in workspace_items)


@pytest.mark.asyncio
async def test_capability_streams_transcript_as_persisted_answer_content() -> None:
    """Regression for #3622: the turn executor persists only captured CONTENT
    events as the assistant message, so the transcript must be streamed as
    answer content, not only carried in the RESULT payload."""
    events = await _run_capability_with_fake_pipeline()

    answer = "".join(event.content for event in events if _should_capture_assistant_content(event))
    assert answer == "# Overview\n"
    result = next(event for event in events if event.type == StreamEventType.RESULT)
    assert result.metadata["response"] == answer


def test_mp3_segments_are_remuxed_into_one_playable_file(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is needed to verify MP3 remuxing")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(24000)
        output.writeframes(b"\x00\x00" * 2400)
    mp3 = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "wav",
            "-i",
            "pipe:0",
            "-f",
            "mp3",
            "pipe:1",
        ],
        input=buffer.getvalue(),
        capture_output=True,
        check=True,
    ).stdout
    path = _render_audio([(mp3, "audio/mpeg"), (mp3, "audio/mpeg")], tmp_path, "overview")
    assert path.suffix == ".mp3"
    decoded = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "null", "-"],
        capture_output=True,
        check=False,
    )
    assert decoded.returncode == 0


def _make_wav_bytes(
    marker: int,
    *,
    frames: int = 1200,
    sample_rate: int = 24_000,
    channels: int = 1,
) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(struct.pack("<h", marker) * (frames * channels))
    return buffer.getvalue()


def _encode_mp3(wav_bytes: bytes) -> bytes:
    return subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "wav",
            "-i",
            "pipe:0",
            "-f",
            "mp3",
            "pipe:1",
        ],
        input=wav_bytes,
        capture_output=True,
        check=True,
    ).stdout


def _make_script(count: int) -> AudioOverviewScript:
    return AudioOverviewScript(
        title="Concurrency Overview",
        segments=[
            {
                "speaker": "host" if i % 2 == 0 else "expert",
                "text": f"Segment {i} content.",
                "source_ids": [],
            }
            for i in range(count)
        ],
    )


async def _publish(
    tmp_path: Path,
    speech_func: Any | None,
    *,
    count: int = 6,
    turn_id: str = "overview",
    script: AudioOverviewScript | None = None,
    workspace_logical_dir: str = "",
    workspace_id: str = "",
) -> Any:
    pipeline = AudioOverviewPipeline(
        language="en",
        system_prompt="Return JSON.",
        instruction_prompt="Create the overview.",
        speech_func=speech_func,
        workspace_output_dir=tmp_path,
        workspace_logical_dir=workspace_logical_dir,
        workspace_id=workspace_id,
    )
    return await pipeline.publish(
        turn_id=turn_id,
        script=script or _make_script(count),
        context=RetrievedContext(answer="Overview", citations=[]),
        request_config=AudioOverviewRequestConfig(host_voice="alloy", expert_voice="nova"),
    )


class _FakeProcess:
    """Async subprocess double whose kill() unblocks communicate()."""

    def __init__(
        self,
        *,
        stdout: bytes = b"\x01\x02" * 64,
        returncode: int = 0,
        hold_until_killed: bool = False,
        on_communicate: Any | None = None,
    ) -> None:
        self._stdout = stdout
        self._target_rc = returncode
        self._hold_until_killed = hold_until_killed
        self._on_communicate = on_communicate
        self.returncode: int | None = None
        self.killed = False
        self.stdin_closed = False
        self._killed_event = asyncio.Event()
        self.stdin = SimpleNamespace(
            is_closing=lambda: self.stdin_closed,
            close=lambda: setattr(self, "stdin_closed", True),
        )

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self._killed_event.set()

    async def communicate(self, input_data: bytes | None = None) -> tuple[bytes, bytes]:
        if self._on_communicate is not None:
            result = self._on_communicate(self, input_data)
            if asyncio.iscoroutine(result):
                await result
        if self._hold_until_killed:
            await self._killed_event.wait()
            return b"", b""
        if self.returncode is None:
            self.returncode = self._target_rc
        return self._stdout, b""

    async def wait(self) -> int:
        if self.returncode is None:
            await self._killed_event.wait()
            if self.returncode is None:
                self.returncode = self._target_rc
        return self.returncode


def _track_tempdir(
    monkeypatch: pytest.MonkeyPatch,
    events: list[str] | None = None,
) -> list[Path]:
    created: list[Path] = []
    orig_tempdir = tempfile.TemporaryDirectory

    class TrackedTempDir:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._inner = orig_tempdir(*args, **kwargs)

        def __enter__(self) -> str:
            path = self._inner.__enter__()
            created.append(Path(path))
            return path

        def __exit__(self, *args: Any) -> Any:
            if events is not None:
                events.append("tempdir_exit")
            return self._inner.__exit__(*args)

    monkeypatch.setattr(tempfile, "TemporaryDirectory", TrackedTempDir)
    return created


async def _wait_thread_event(event: threading.Event, *, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not event.is_set():
            await asyncio.sleep(0.005)


@pytest.mark.asyncio
async def test_publish_synthesizes_segments_bounded_concurrently_in_order(tmp_path: Path) -> None:
    limit = pipeline_module._MAX_TTS_CONCURRENCY
    assert limit == 4
    total_segments = 10  # waves of 4, 4, 2
    script = _make_script(total_segments)
    active = max_active = 0
    wave_sizes = [4, 4, 2]
    wave_entered = [0, 0, 0]
    wave_ready = [asyncio.Event() for _ in wave_sizes]
    voice_by_text: dict[str, str] = {}

    async def fake_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        nonlocal active, max_active
        idx = int(text.split()[1])
        wave_idx = idx // limit
        voice_by_text[text] = str(kwargs["voice"])
        active += 1
        max_active = max(max_active, active)
        try:
            wave_entered[wave_idx] += 1
            if wave_entered[wave_idx] == wave_sizes[wave_idx]:
                wave_ready[wave_idx].set()
            await asyncio.wait_for(wave_ready[wave_idx].wait(), timeout=5.0)
            for _ in range(limit - (idx % limit)):
                await asyncio.sleep(0)
            return _make_wav_bytes(100 + idx, frames=16), "audio/wav"
        finally:
            active -= 1

    artifacts = await asyncio.wait_for(_publish(tmp_path, fake_speech, script=script), timeout=5.0)
    assert max_active == limit
    for idx, segment in enumerate(script.segments):
        assert voice_by_text[segment.text] == ("alloy" if idx % 2 == 0 else "nova")
    with wave.open(str(artifacts.audio_path), "rb") as audio:
        samples = struct.unpack(f"<{audio.getnframes()}h", audio.readframes(audio.getnframes()))
    assert [set(samples[i * 16 : (i + 1) * 16]) for i in range(total_segments)] == [
        {100 + i} for i in range(total_segments)
    ]


@pytest.mark.asyncio
async def test_publish_mp3_end_to_end_registers_audio_path_and_workspace_items(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is needed for end-to-end MP3 publish test")
    mp3 = _encode_mp3(_make_wav_bytes(50, frames=2400))
    published: list[list[dict[str, Any]]] = []

    class FakeWorkspaceService:
        def binding_by_id(self, workspace_id: str) -> SimpleNamespace:
            return SimpleNamespace(workspace_id=workspace_id)

        def publish(self, binding: SimpleNamespace, rows: list[dict[str, Any]]) -> list[Any]:
            published.append(rows)
            return [
                SimpleNamespace(
                    to_dict=lambda row=row, idx=idx: {
                        "workspace_id": binding.workspace_id,
                        "workspace_item_id": f"wsi_{idx}",
                        "relative_path": row["path"],
                        "filename": Path(row["path"]).name,
                    }
                )
                for idx, row in enumerate(rows)
            ]

    import deeptutor.services.workspace as workspace_module

    monkeypatch.setattr(
        workspace_module, "get_content_workspace_service", lambda: FakeWorkspaceService()
    )

    async def fake_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return mp3, "audio/mpeg"

    artifacts = await _publish(
        tmp_path,
        fake_speech,
        count=6,
        turn_id="turn-mp3",
        workspace_logical_dir="outputs/audio_overview/s/t",
        workspace_id="ws_mp3",
    )
    assert artifacts.audio_path == tmp_path / "turn-mp3-audio-overview.mp3"
    assert [row["path"] for row in published[0]] == [
        "outputs/audio_overview/s/t/turn-mp3-audio-overview.mp3",
        "outputs/audio_overview/s/t/turn-mp3-audio-overview.md",
    ]
    decoded = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(artifacts.audio_path),
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        check=False,
    )
    assert decoded.returncode == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    ["error", "empty_audio", "worker_cancel", "concurrent_errors", "sibling_cleanup_error"],
)
async def test_publish_fail_fast_cancels_inflight_and_skips_queued(
    tmp_path: Path,
    case: str,
) -> None:
    all_four = asyncio.Event()
    started: list[int] = []
    cleaned: list[int] = []

    async def fake_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        idx = int(text.split()[1])
        started.append(idx)
        if len(started) == 4:
            all_four.set()
        await asyncio.wait_for(all_four.wait(), timeout=5.0)
        if case == "error" and idx == 1:
            raise RuntimeError("tts boom")
        if case == "empty_audio" and idx == 0:
            return b"", "audio/mpeg"
        if case == "worker_cancel" and idx == 0:
            raise asyncio.CancelledError
        if case == "concurrent_errors" and idx in (1, 2):
            raise RuntimeError(f"boom-{idx}")
        if case == "sibling_cleanup_error" and idx == 2:
            raise RuntimeError("originating-seg-2")
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await asyncio.sleep(0)
            cleaned.append(idx)
            if case == "sibling_cleanup_error" and idx == 0:
                raise RuntimeError("cleanup-error-seg-0") from None
            raise
        raise AssertionError("unreachable")

    expected: dict[str, tuple[type[BaseException], str | None]] = {
        "error": (RuntimeError, "tts boom"),
        "empty_audio": (AudioOverviewError, "empty audio"),
        "worker_cancel": (asyncio.CancelledError, None),
        "concurrent_errors": (RuntimeError, "boom-1"),
        "sibling_cleanup_error": (RuntimeError, "originating-seg-2"),
    }
    exc_type, pattern = expected[case]
    with pytest.raises(exc_type, match=pattern) as exc_info:
        await asyncio.wait_for(_publish(tmp_path, fake_speech, count=10), timeout=5.0)

    assert not isinstance(exc_info.value, BaseExceptionGroup)
    assert sorted(started) == [0, 1, 2, 3]
    expected_cleaned = {
        "error": [0, 2, 3],
        "empty_audio": [1, 2, 3],
        "worker_cancel": [1, 2, 3],
        "concurrent_errors": [0, 3],
        "sibling_cleanup_error": [0, 1, 3],
    }[case]
    assert sorted(cleaned) == expected_cleaned


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["repeated_parent_cancel", "cancel_during_failure_drain"])
async def test_publish_cancellation_drains_siblings_cleanly(tmp_path: Path, case: str) -> None:
    all_four = asyncio.Event()
    cleanup_entered = asyncio.Event()
    allow_cleanup = asyncio.Event()
    started: list[int] = []
    cancel_counts: dict[int, int] = {}
    cleaned: list[int] = []
    expected_siblings = 4 if case == "repeated_parent_cancel" else 3

    async def fake_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        idx = int(text.split()[1])
        started.append(idx)
        if len(started) == 4:
            all_four.set()
        await asyncio.wait_for(all_four.wait(), timeout=5.0)
        if case == "cancel_during_failure_drain" and idx == 0:
            raise RuntimeError("worker failed")
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancel_counts[idx] = cancel_counts.get(idx, 0) + 1
            if len(cancel_counts) == expected_siblings:
                cleanup_entered.set()
            await asyncio.wait_for(allow_cleanup.wait(), timeout=5.0)
            cleaned.append(idx)
            raise
        raise AssertionError("unreachable")

    parent = asyncio.create_task(_publish(tmp_path, fake_speech, count=10))
    try:
        await asyncio.wait_for(all_four.wait(), timeout=5.0)
        if case == "repeated_parent_cancel":
            parent.cancel()
        await asyncio.wait_for(cleanup_entered.wait(), timeout=5.0)
        parent.cancel()
        await asyncio.sleep(0)
        assert not parent.done()
    finally:
        allow_cleanup.set()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(parent, timeout=5.0)

    assert sorted(started) == [0, 1, 2, 3]
    expected_ids = [0, 1, 2, 3] if case == "repeated_parent_cancel" else [1, 2, 3]
    assert sorted(cleaned) == expected_ids
    assert cancel_counts == {idx: 1 for idx in expected_ids}


@pytest.mark.asyncio
async def test_publish_nested_tts_splitting_integration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Real synthesize_speech -> split_for_speech -> synthesize_segments fan-out."""
    import deeptutor.services.config.provider_runtime as provider_runtime
    import deeptutor.services.voice as voice_module
    from deeptutor.services.voice.base import BaseTTSAdapter
    from deeptutor.services.voice.config import TTSConfig

    active = max_active = 0
    reached_nested = asyncio.Event()

    class SplittingFakeAdapter(BaseTTSAdapter):
        async def synthesize(self, text: str, config: TTSConfig) -> tuple[bytes, str]:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            try:
                if active >= 6:
                    reached_nested.set()
                await asyncio.wait_for(reached_nested.wait(), timeout=5.0)
                return _make_wav_bytes(int(text.split()[0].lstrip("S")), frames=10), "audio/wav"
            finally:
                active -= 1

    monkeypatch.setattr(
        provider_runtime,
        "resolve_tts_runtime_config",
        lambda **_: TTSConfig(
            model="fake-tts",
            provider_name="openai",
            adapter="fake_split",
            voice="alloy",
            expert_voice="nova",
            response_format="wav",
            max_input_chars=24,
        ),
    )
    monkeypatch.setattr(voice_module, "get_tts_adapter", lambda _: SplittingFakeAdapter())

    script = AudioOverviewScript(
        title="Nested Split Overview",
        segments=[
            {
                "speaker": "host" if i % 2 == 0 else "expert",
                "text": (
                    f"S{i * 3 + 1} first short part. "
                    f"S{i * 3 + 2} second short part. "
                    f"S{i * 3 + 3} third short part."
                ),
                "source_ids": [],
            }
            for i in range(6)
        ],
    )
    artifacts = await asyncio.wait_for(_publish(tmp_path, None, script=script), timeout=5.0)
    assert 4 < max_active <= 12
    with wave.open(str(artifacts.audio_path), "rb") as audio:
        samples = struct.unpack(f"<{audio.getnframes()}h", audio.readframes(audio.getnframes()))
    assert [set(samples[i * 10 : (i + 1) * 10]) for i in range(18)] == [{i + 1} for i in range(18)]


@pytest.mark.asyncio
async def test_publish_wav_fast_path_skips_ffmpeg(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fail_spawn(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("ffmpeg should not be invoked for uniform WAV inputs")

    async def wav_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return _make_wav_bytes(11, frames=400), "audio/wav"

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_spawn)
    artifacts = await _publish(tmp_path, wav_speech, count=2)
    assert artifacts.audio_path.suffix == ".wav"
    with wave.open(str(artifacts.audio_path), "rb") as audio:
        assert audio.getnframes() == 800


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["mid_write", "post_write_pre_commit"])
async def test_publish_wav_cancellation_preserves_existing_output(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stage: str,
) -> None:
    existing = tmp_path / "overview-audio-overview.wav"
    existing.write_bytes(b"EXISTING-WAV")
    entered = threading.Event()
    closed = threading.Event()
    release = threading.Event()
    orig_write = pipeline_module._write_staged_wav

    def hooked_write(parts: Any, params: Any, staged: Path) -> int:
        try:
            if stage == "mid_write":
                with staged.open("wb") as handle:
                    handle.write(b"PARTIAL")
                    entered.set()
                    release.wait(timeout=5.0)
                return 0
            frames = orig_write(parts, params, staged)
            entered.set()
            release.wait(timeout=5.0)
            return frames
        finally:
            closed.set()

    async def wav_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return _make_wav_bytes(1, frames=200), "audio/wav"

    monkeypatch.setattr(pipeline_module, "_write_staged_wav", hooked_write)
    task = asyncio.create_task(_publish(tmp_path, wav_speech, count=2))
    try:
        await _wait_thread_event(entered)
        task.cancel()
        task.cancel()
        await asyncio.sleep(0.02)
        assert not task.done()
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5.0)
    assert closed.is_set()
    assert existing.read_bytes() == b"EXISTING-WAV"
    assert list(tmp_path.glob(".overview-*.tmp.wav")) == []


@pytest.mark.asyncio
async def test_publish_pcm_writer_closes_before_tempdir_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    events: list[str] = []
    writer_opened = threading.Event()
    release_writer = threading.Event()
    created_tempdir = _track_tempdir(monkeypatch, events=events)
    orig_open = Path.open

    def tracked_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        handle = orig_open(self, *args, **kwargs)
        if self.name != "joined.pcm":
            return handle

        class _BlockingWriter:
            def __enter__(self) -> Any:
                return self

            def writelines(self, lines: Any) -> None:
                handle.writelines(lines)
                writer_opened.set()
                release_writer.wait(timeout=5.0)

            def __exit__(self, *exc: Any) -> Any:
                result = handle.__exit__(*exc)
                events.append("file_closed")
                return result

        return _BlockingWriter()

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        return _FakeProcess(stdout=b"\x01\x02" * 64)

    async def mp3_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return b"mp3-bytes", "audio/mpeg"

    monkeypatch.setattr(Path, "open", tracked_open)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_spawn)
    task = asyncio.create_task(_publish(tmp_path, mp3_speech, count=2))
    try:
        await _wait_thread_event(writer_opened)
        task.cancel()
        task.cancel()
        await asyncio.sleep(0.02)
        assert not task.done()
    finally:
        release_writer.set()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5.0)
    assert events == ["file_closed", "tempdir_exit"]
    assert created_tempdir and not created_tempdir[0].exists()


@pytest.mark.asyncio
async def test_publish_decode_out_of_order_preserves_pcm_concatenation_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured_pcm: list[bytes] = []
    wave_sizes, wave_entered = [4, 2], [0, 0]
    wave_ready = [asyncio.Event(), asyncio.Event()]

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        if "libmp3lame" in args:
            raw_path, staged = Path(args[args.index("-i") + 1]), Path(args[-1])

            def on_encode(_proc: _FakeProcess, _data: bytes | None) -> None:
                captured_pcm.append(raw_path.read_bytes())
                staged.write_bytes(b"FAKE-MP3-OUT")

            return _FakeProcess(stdout=b"", on_communicate=on_encode)

        async def on_decode(proc: _FakeProcess, input_data: bytes | None) -> None:
            idx = int((input_data or b"").decode())
            wave_idx = idx // 4
            wave_entered[wave_idx] += 1
            if wave_entered[wave_idx] == wave_sizes[wave_idx]:
                wave_ready[wave_idx].set()
            await asyncio.wait_for(wave_ready[wave_idx].wait(), timeout=5.0)
            for _ in range(4 - (idx % 4)):
                await asyncio.sleep(0)
            proc._stdout = f"PCM-{idx:02d}|".encode()

        return _FakeProcess(stdout=b"", on_communicate=on_decode)

    async def indexed_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return text.split()[1].encode(), "audio/mpeg"

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_spawn)
    artifacts = await asyncio.wait_for(_publish(tmp_path, indexed_speech, count=6), timeout=5.0)
    assert artifacts.audio_path.read_bytes() == b"FAKE-MP3-OUT"
    assert captured_pcm == [b"".join(f"PCM-{i:02d}|".encode() for i in range(6))]


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["decode", "encode"])
async def test_publish_ffmpeg_timeout_kills_reaps_and_preserves_existing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    phase: str,
) -> None:
    existing = tmp_path / "overview-audio-overview.mp3"
    existing.write_bytes(b"ORIGINAL-MP3")
    created_tempdir = _track_tempdir(monkeypatch)
    timed_out_procs: list[_FakeProcess] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        is_encode = "libmp3lame" in args
        if phase == "decode" and not is_encode:
            proc = _FakeProcess(hold_until_killed=True)
            timed_out_procs.append(proc)
            return proc
        if phase == "encode" and is_encode:
            staged = Path(args[-1])
            proc = _FakeProcess(
                hold_until_killed=True,
                on_communicate=lambda _p, _d: staged.write_bytes(b"PARTIAL"),
            )
            timed_out_procs.append(proc)
            return proc
        return _FakeProcess(stdout=b"\x01\x02" * 64)

    async def mp3_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return b"mp3", "audio/mpeg"

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_spawn)
    timeout_attr = (
        "_FFMPEG_DECODE_TIMEOUT_SECONDS" if phase == "decode" else "_FFMPEG_ENCODE_TIMEOUT_SECONDS"
    )
    monkeypatch.setattr(pipeline_module, timeout_attr, 0.05)

    pattern = "Timed out while decoding" if phase == "decode" else "Timed out while encoding"
    with pytest.raises(AudioOverviewError, match=pattern):
        await _publish(tmp_path, mp3_speech, count=2)

    assert len(timed_out_procs) == (2 if phase == "decode" else 1)
    assert all(p.killed and p.returncode is not None for p in timed_out_procs)
    assert existing.read_bytes() == b"ORIGINAL-MP3"
    assert list(tmp_path.glob(".overview-*.tmp.mp3")) == []
    assert created_tempdir and not created_tempdir[0].exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["decode", "encode"])
async def test_publish_ffmpeg_cancellation_kills_reaps_and_preserves_existing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    phase: str,
) -> None:
    existing = tmp_path / "overview-audio-overview.mp3"
    existing.write_bytes(b"ORIGINAL-MP3")
    created_tempdir = _track_tempdir(monkeypatch)
    ready = asyncio.Event()
    active_procs: list[_FakeProcess] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        is_encode = "libmp3lame" in args
        if phase == "decode" and not is_encode:
            proc = _FakeProcess(hold_until_killed=True)
            active_procs.append(proc)
            if len(active_procs) == 4:
                ready.set()
            return proc
        if phase == "encode" and is_encode:
            staged = Path(args[-1])

            def on_encode(_p: _FakeProcess, _d: bytes | None) -> None:
                staged.write_bytes(b"PARTIAL")
                ready.set()

            proc = _FakeProcess(hold_until_killed=True, on_communicate=on_encode)
            active_procs.append(proc)
            return proc
        return _FakeProcess(stdout=b"\x01\x02" * 64)

    async def mp3_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return b"mp3", "audio/mpeg"

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_spawn)
    task = asyncio.create_task(_publish(tmp_path, mp3_speech, count=6 if phase == "decode" else 2))
    await asyncio.wait_for(ready.wait(), timeout=5.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5.0)

    assert len(active_procs) == (4 if phase == "decode" else 1)
    assert all(p.killed and p.returncode is not None for p in active_procs)
    assert existing.read_bytes() == b"ORIGINAL-MP3"
    assert list(tmp_path.glob(".overview-*.tmp.mp3")) == []
    assert created_tempdir and not created_tempdir[0].exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "expected_msg"),
    [
        ("decode_rc1", "could not be decoded"),
        ("decode_empty_stdout", "could not be decoded"),
        ("encode_rc1", "Could not encode"),
        ("encode_missing_output", "Could not encode"),
        ("encode_empty_output", "Could not encode"),
        ("missing_ffmpeg", "ffmpeg is required"),
    ],
)
async def test_publish_ffmpeg_failure_variants_preserve_existing_output(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
    expected_msg: str,
) -> None:
    existing = tmp_path / "overview-audio-overview.mp3"
    existing.write_bytes(b"ORIGINAL-MP3")
    decode_procs: list[_FakeProcess] = []
    four_started = asyncio.Event()

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        if mode == "missing_ffmpeg":
            raise FileNotFoundError("ffmpeg")
        if "libmp3lame" in args:
            staged = Path(args[-1])

            def on_encode(_p: _FakeProcess, _d: bytes | None) -> None:
                if mode == "encode_rc1":
                    staged.write_bytes(b"CORRUPT")
                elif mode == "encode_missing_output":
                    staged.unlink(missing_ok=True)
                elif mode == "encode_empty_output":
                    staged.write_bytes(b"")

            return _FakeProcess(
                stdout=b"",
                returncode=1 if mode == "encode_rc1" else 0,
                on_communicate=on_encode,
            )
        if mode == "decode_rc1":
            idx = len(decode_procs)
            proc = (
                _FakeProcess(
                    stdout=b"",
                    returncode=1,
                    on_communicate=lambda _p, _d: asyncio.wait_for(four_started.wait(), 5.0),
                )
                if idx == 1
                else _FakeProcess(hold_until_killed=True)
            )
            decode_procs.append(proc)
            if len(decode_procs) == 4:
                four_started.set()
            return proc
        if mode == "decode_empty_stdout":
            return _FakeProcess(stdout=b"", returncode=0)
        return _FakeProcess(stdout=b"\x01\x02" * 64)

    async def mp3_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return b"mp3", "audio/mpeg"

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_spawn)
    with pytest.raises(AudioOverviewError, match=expected_msg):
        await _publish(tmp_path, mp3_speech, count=6 if mode == "decode_rc1" else 2)

    if mode == "decode_rc1":
        assert len(decode_procs) == 4
        assert all(
            decode_procs[i].killed and decode_procs[i].returncode is not None for i in (0, 2, 3)
        )
    assert existing.read_bytes() == b"ORIGINAL-MP3"
    assert list(tmp_path.glob(".overview-*.tmp.mp3")) == []


def test_run_ffmpeg_real_subprocess_pipe_pressure_and_grace_fallback() -> None:
    """Real >512 KiB stdout+stderr pipe pressure and grace fallback under an OS-level watchdog."""
    harness = r"""
import asyncio, sys, tempfile
from pathlib import Path
from deeptutor.capabilities.audio_overview import pipeline as p

FLOOD_CHILD = (
    "import sys\n"
    "while True:\n"
    "    sys.stdout.buffer.write(b'O' * 65536); sys.stdout.buffer.flush()\n"
    "    sys.stderr.buffer.write(b'E' * 65536); sys.stderr.buffer.flush()\n"
)

READY_CHILD = (
    "import pathlib, sys, time\n"
    "sys.stdout.buffer.write(b'O' * 524288); sys.stdout.buffer.flush()\n"
    "sys.stderr.buffer.write(b'E' * 524288); sys.stderr.buffer.flush()\n"
    "pathlib.Path(sys.argv[1]).write_text('ready')\n"
    "time.sleep(30)\n"
)

async def wait_file(path: Path) -> None:
    async with asyncio.timeout(5.0):
        while not path.exists():
            await asyncio.sleep(0.01)

async def run_all() -> None:
    orig_exec = asyncio.create_subprocess_exec
    with tempfile.TemporaryDirectory() as tmp:
        ready_file = Path(tmp) / "ready"
        spawned, idx = [], 0

        async def redirect_exec(*args, **kwargs):
            nonlocal idx
            cmd = [sys.executable, "-c", FLOOD_CHILD] if idx == 0 else [
                sys.executable, "-c", READY_CHILD, str(ready_file)
            ]
            idx += 1
            proc = await orig_exec(
                *cmd,
                stdin=kwargs.get("stdin"),
                stdout=kwargs.get("stdout"),
                stderr=kwargs.get("stderr"),
            )
            spawned.append(proc)
            return proc

        asyncio.create_subprocess_exec = redirect_exec
        try:
            # 1. Real timeout while child continuously floods stdout & stderr pipes.
            try:
                await p._run_ffmpeg(["-i", "pipe:0", "pipe:1"], stdin_data=b"Z" * 131072, timeout=0.2)
                raise AssertionError("expected TimeoutError")
            except TimeoutError:
                pass
            assert spawned[-1].returncode is not None

            # 2. Real cancellation synchronized on observable >512 KiB child progress.
            task = asyncio.create_task(
                p._run_ffmpeg(["-i", "pipe:0", "pipe:1"], stdin_data=b"Z" * 131072, timeout=30.0)
            )
            await wait_file(ready_file)
            task.cancel()
            try:
                await task
                raise AssertionError("expected CancelledError")
            except asyncio.CancelledError:
                pass
            assert spawned[-1].returncode is not None
        finally:
            asyncio.create_subprocess_exec = orig_exec

    # 3. Grace-period expiration fallback with intentionally stuck communicate() & wait().
    class StuckProc:
        returncode = None
        killed = False
        async def communicate(self, data=None):
            await asyncio.Future()
        def kill(self):
            self.killed = True
        async def wait(self):
            await asyncio.Future()

    old_grace = p._FFMPEG_CLEANUP_GRACE_SECONDS
    p._FFMPEG_CLEANUP_GRACE_SECONDS = 0.05
    try:
        sp = StuckProc()
        ct = asyncio.create_task(sp.communicate())
        t0 = asyncio.get_running_loop().time()
        await p._terminate_process(sp, ct)
        assert sp.killed and (asyncio.get_running_loop().time() - t0) < 1.0
    finally:
        p._FFMPEG_CLEANUP_GRACE_SECONDS = old_grace

asyncio.run(run_all())
"""
    env = dict(os.environ)
    repo_root = str(Path(__file__).resolve().parents[2])
    env["PYTHONPATH"] = (
        f"{repo_root}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else repo_root
    )
    result = subprocess.run(
        [sys.executable, "-c", harness],
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
        check=False,
    )
    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr}"


@pytest.mark.asyncio
async def test_publish_heterogeneous_pcm_args_and_real_ffmpeg_remux(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    recorded: list[tuple[Any, ...]] = []

    async def inspect_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        recorded.append(args)
        if "libmp3lame" in args:
            staged = Path(args[-1])
            return _FakeProcess(
                stdout=b"", on_communicate=lambda _p, _d: staged.write_bytes(b"MP3")
            )
        return _FakeProcess(stdout=b"\x00\x00" * 160)

    async def pcm_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return b"\x00\x00" * 320, "audio/pcm;rate=16000;channels=2"

    monkeypatch.setattr(asyncio, "create_subprocess_exec", inspect_spawn)
    await _publish(tmp_path, pcm_speech, count=2)
    assert list(recorded[0][5:13]) == ["-f", "s16le", "-ar", "16000", "-ac", "2", "-i", "pipe:0"]

    monkeypatch.undo()
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is needed for heterogeneous remux integration check")

    mixed_inputs = [
        (_encode_mp3(_make_wav_bytes(300, frames=2400)), "audio/mpeg"),
        (struct.pack("<h", 500) * (1600 * 2), "audio/pcm;rate=16000;channels=2"),
        (_make_wav_bytes(700, frames=4410, sample_rate=44_100), "audio/wav"),
    ]

    async def mixed_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return mixed_inputs[int(text.split()[1])]

    artifacts = await _publish(tmp_path, mixed_speech, count=3, turn_id="mixed")
    assert artifacts.audio_path == tmp_path / "mixed-audio-overview.mp3"
    decoded = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(artifacts.audio_path),
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        check=False,
    )
    assert decoded.returncode == 0


@pytest.mark.asyncio
async def test_publish_selector_event_loop_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def unsupported_spawn(*args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("Windows SelectorEventLoop")

    async def mp3_speech(text: str, **kwargs: Any) -> tuple[bytes, str]:
        return b"mp3", "audio/mpeg"

    monkeypatch.setattr(asyncio, "create_subprocess_exec", unsupported_spawn)

    def ok_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if "libmp3lame" in argv:
            Path(argv[-1]).write_bytes(b"SYNC-MP3")
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        return subprocess.CompletedProcess(argv, 0, b"\x01\x02" * 64, b"")

    monkeypatch.setattr(subprocess, "run", ok_run)
    artifacts = await _publish(tmp_path, mp3_speech, count=2, turn_id="selector")
    assert artifacts.audio_path.read_bytes() == b"SYNC-MP3"

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(argv, kw["timeout"])),
    )
    with pytest.raises(AudioOverviewError, match="Timed out while decoding"):
        await _publish(tmp_path, mp3_speech, count=2, turn_id="selector-timeout")

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, **kw: (_ for _ in ()).throw(FileNotFoundError("ffmpeg")),
    )
    with pytest.raises(AudioOverviewError, match="ffmpeg is required"):
        await _publish(tmp_path, mp3_speech, count=2, turn_id="selector-missing")

    # Cancellation waits for the active fallback worker before cleaning up staged/temp files.
    events: list[str] = []
    started, release = threading.Event(), threading.Event()
    _track_tempdir(monkeypatch, events=events)

    def slow_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if "libmp3lame" in argv:
            Path(argv[-1]).write_bytes(b"PARTIAL")
            started.set()
            release.wait(timeout=5.0)
            events.append("fallback_finished")
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        return subprocess.CompletedProcess(argv, 0, b"\x01\x02" * 64, b"")

    monkeypatch.setattr(subprocess, "run", slow_run)
    task = asyncio.create_task(_publish(tmp_path, mp3_speech, count=2, turn_id="selector-cancel"))
    try:
        await _wait_thread_event(started)
        task.cancel()
        await asyncio.sleep(0.02)
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5.0)
    assert events == ["fallback_finished", "tempdir_exit"]
    assert list(tmp_path.glob(".selector-cancel-*.tmp.mp3")) == []


@pytest.mark.asyncio
async def test_render_audio_sync_wrapper_rejects_running_event_loop_without_warning(
    tmp_path: Path,
) -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RuntimeWarning)
        with pytest.raises(RuntimeError, match="running event loop"):
            _render_audio([(_make_wav_bytes(1, frames=10), "audio/wav")], tmp_path, "sync-fail")
        gc.collect()
    assert [w for w in caught if "was never awaited" in str(w.message)] == []
