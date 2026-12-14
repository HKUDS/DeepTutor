import asyncio
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi import HTTPException
import httpx
import pytest

from deeptutor.services import listening_transcription as stt
from deeptutor.services.listening import store
from deeptutor.services.listening import transcription_jobs as jobs
from deeptutor.services.listening.schemas import ListeningAudioLink
from deeptutor.services.listening.transcription_checkpoint import ResumableTranscriber
from deeptutor.services.storage import LocalDiskAttachmentStore
from deeptutor.services.voice import STTConfig, TranscriptCue, VoiceProviderError
from deeptutor.services.voice.adapters import get_stt_adapter
from deeptutor.services.voice.base import VoiceProviderHTTPError

pytestmark = pytest.mark.asyncio


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "get_attachment_store", lambda: LocalDiskAttachmentStore(tmp_path))
    return STTConfig(model="test", base_url="https://example.org/stt", api_key="secret-value")


async def test_restart_validates_checkpoint_and_reuses_silence(config, monkeypatch, tmp_path):
    recognize = AsyncMock(return_value=[])
    monkeypatch.setattr(get_stt_adapter(config.adapter), "transcribe_cues", recognize)

    async def run(settings=config, audio=b"one", session="session"):
        return await ResumableTranscriber(session, settings)(
            audio, filename="chunk.mp3", content_type="audio/mpeg", language=settings.language
        )

    assert await run() == []
    assert await run() == []
    assert recognize.await_count == 1
    file = next(tmp_path.rglob("*.json"))
    assert config.api_key not in file.read_text()
    assert config.base_url not in file.read_text()
    file.write_text("{")
    await run()
    await run(audio=b"two")
    await run(replace(config, model="different"), audio=b"two")
    await run(replace(config, model="different", language="fr"), audio=b"two")
    await run(session="other")
    assert recognize.await_count == 6


async def test_cancel_and_resume_preserves_completed_work(config, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_LISTENING_STT_CONCURRENCY", "1")
    started = asyncio.Event()
    calls = []

    async def extract(path):
        return [(0, 1, b"a"), (1, 2, b"b")]

    async def recognize(audio, config, **kwargs):
        calls.append(audio)
        if len(calls) == 2:
            started.set()
            await asyncio.Event().wait()
        return [TranscriptCue(0, 1, audio.decode())]

    monkeypatch.setattr(get_stt_adapter(config.adapter), "transcribe_cues", recognize)

    def run():
        return stt.transcribe_media_file(
            Path("test"), chunker=extract, transcriber=ResumableTranscriber("session", config)
        )

    async with asyncio.timeout(5):
        task = asyncio.create_task(run())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert [cue.text for cue in await run()] == ["a", "b"]
    assert calls == [b"a", b"b", b"b"]


async def test_retry_releases_shared_slot_and_counts_success_once(monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_LISTENING_STT_CONCURRENCY", "1")
    backoff = asyncio.Event()
    release = asyncio.Event()
    progress = []

    async def pause(delay):
        assert delay == 7
        backoff.set()
        await release.wait()

    async def extract(path):
        return [(0, 1, b"a")]

    first = AsyncMock(
        side_effect=[VoiceProviderHTTPError("slow", status_code=429, retry_after="7"), []]
    )
    monkeypatch.setattr(stt.asyncio, "sleep", pause)
    async with asyncio.timeout(5):
        job = asyncio.create_task(
            stt.transcribe_media_file(
                Path("a"),
                chunker=extract,
                transcriber=first,
                on_progress=lambda *args: progress.append(args),
            )
        )
        await backoff.wait()
        await stt.transcribe_media_file(
            Path("b"), chunker=extract, transcriber=AsyncMock(return_value=[])
        )
        release.set()
        await job
    assert first.await_count == 2
    assert progress == [("extracting", 0, 0), ("transcribing", 0, 1), ("transcribing", 1, 1)]


@pytest.mark.parametrize(
    "status,body,attempts",
    [(401, "", 1), (400, "", 1), (429, "insufficient_quota", 1), (503, "", 3), (429, "", 3)],
)
async def test_provider_retry_budget(monkeypatch, status, body, attempts):
    async def extract(path):
        return [(0, 1, b"a")]

    sleep = AsyncMock()
    monkeypatch.setattr(stt.asyncio, "sleep", sleep)
    error = VoiceProviderHTTPError("private", status_code=status, body=body)
    request = AsyncMock(side_effect=error)
    with pytest.raises(stt.ListeningTranscriptionError) as exc:
        await stt.transcribe_media_file(Path("a"), chunker=extract, transcriber=request)
    assert "private" not in str(exc.value)
    assert request.await_count == attempts
    assert sleep.await_count == attempts - 1
    for i, call in enumerate(sleep.await_args_list):
        assert 2**i <= call.args[0] <= 2**i + 0.5


async def test_transport_timeout_and_retry_after_deadline():
    error = VoiceProviderError("wrapped")
    error.__cause__ = httpx.ReadTimeout("timeout")
    assert stt._retry_delay(error, 0) is not None
    assert stt._retry_delay(error, 2) is None
    assert (
        stt._retry_delay(VoiceProviderHTTPError("busy", status_code=429, retry_after="3600"), 0)
        is None
    )


async def test_rate_limit_does_not_trigger_format_fallback(monkeypatch, config):
    adapter = get_stt_adapter(config.adapter)
    post = AsyncMock(return_value=httpx.Response(429, headers={"Retry-After": "4"}))
    monkeypatch.setattr(adapter, "_post_multipart", post)
    with pytest.raises(VoiceProviderHTTPError) as exc:
        await adapter.transcribe_cues(
            b"audio", config, filename="test.mp3", content_type="audio/mpeg"
        )
    assert exc.value.retry_after == "4"
    assert post.await_count == 1


async def test_same_session_shares_job_but_rejects_language_conflict(monkeypatch):
    run = AsyncMock()
    monkeypatch.setattr(jobs, "_run_transcription_job", run)

    def start(language):
        return jobs.start_or_attach_transcription_job(
            "id",
            ListeningAudioLink(name="clip", url="https://example.org/clip"),
            local_path=None,
            language=language,
            request=AsyncMock(),
        )

    try:
        start(" en ")
        start("en")
        assert run.call_count == 1
        with pytest.raises(HTTPException) as exc:
            start("fr")
        assert exc.value.status_code == 409
    finally:
        await jobs.cancel_transcription_job("id")


async def test_real_ffmpeg_recut_reuses_identical_chunks(config, monkeypatch, tmp_path):
    import shutil
    import wave

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg unavailable")
    source = tmp_path / "recording.wav"
    with wave.open(str(source), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(80000))

    monkeypatch.setattr(stt, "LISTENING_CHUNK_SECONDS", 1)
    monkeypatch.setenv("DEEPTUTOR_LISTENING_STT_CONCURRENCY", "1")
    cue = TranscriptCue(0, 0, "spoken", timed=False)
    recognize = AsyncMock(side_effect=[[cue], [cue], VoiceProviderError("stop"), [cue]])
    monkeypatch.setattr(get_stt_adapter(config.adapter), "transcribe_cues", recognize)
    with pytest.raises(stt.ListeningTranscriptionError):
        await stt.transcribe_media_file(source, transcriber=ResumableTranscriber("id", config))
    cues = await stt.transcribe_media_file(source, transcriber=ResumableTranscriber("id", config))
    assert len(cues) == 3
    assert recognize.await_count == 4
    assert cues[0].end_seconds == cues[1].start_seconds
    assert cues[1].end_seconds == cues[2].start_seconds
