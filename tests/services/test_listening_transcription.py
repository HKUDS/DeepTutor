import asyncio
from pathlib import Path
import shutil
from unittest.mock import AsyncMock
import wave

import pytest

from deeptutor.services import listening_transcription as stt
from deeptutor.services.voice import TranscriptCue, VoiceProviderError

pytestmark = pytest.mark.asyncio


async def chunks(_path):
    return [(i * 300, (i + 1) * 300, bytes([i])) for i in range(6)]


async def test_out_of_order_transcripts_have_ordered_cues_and_monotonic_progress(monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_LISTENING_STT_CONCURRENCY", raising=False)
    progress = []
    finished = []
    release = asyncio.Event()

    async def transcribe(audio, *, filename, language, content_type):
        index = audio[0]
        assert filename == f"lecture-{index + 1:04d}.mp3"
        assert language == "en"
        assert content_type == "audio/mpeg"
        if index < 2:
            await release.wait()
        if index == 2:
            release.set()
        finished.append(index)
        return [TranscriptCue(1, 2, str(index))]

    async with asyncio.timeout(5):
        cues = await stt.transcribe_media_file(
            Path("lecture"),
            chunker=chunks,
            transcriber=transcribe,
            stem="lecture",
            language="en",
            on_progress=lambda *args: progress.append(args),
        )
    assert finished[0] == 2
    assert [cue.text for cue in cues] == list("012345")
    assert [cue.start_seconds for cue in cues] == [300 * i + 1 for i in range(6)]
    assert progress == [("extracting", 0, 0)] + [("transcribing", i, 6) for i in range(7)]


@pytest.mark.parametrize("limit", [1, 3])
async def test_sessions_share_slots_before_loading_audio(monkeypatch, limit):
    monkeypatch.setenv("DEEPTUTOR_LISTENING_STT_CONCURRENCY", str(limit))
    directories = []
    reads = []
    active = peak = 0
    full = asyncio.Event()
    release = asyncio.Event()

    async def extract(path, directory, seconds):
        directories.append(directory)
        files = []
        for i in range(6):
            file = directory / str(i)
            file.write_bytes(bytes([i]))
            files.append((i, i + 1, file))
        return files

    async def read(path):
        reads.append(path)
        return path.read_bytes()

    async def transcribe(audio, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        if active == limit:
            full.set()
        await release.wait()
        active -= 1
        return []

    monkeypatch.setattr(stt, "_extract_chunks", extract)
    monkeypatch.setattr(stt, "_read_chunk", read)
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        for name in ("one", "two"):
            group.create_task(stt.transcribe_media_file(Path(name), transcriber=transcribe))
        await full.wait()
        await asyncio.sleep(0)
        assert len(reads) == limit
        release.set()
    assert peak == limit
    assert len(set(reads)) == 12
    assert all(not directory.exists() for directory in directories)


@pytest.mark.parametrize("cancel", [False, True])
async def test_failure_or_cancel_stops_siblings_and_cleans_files(monkeypatch, cancel):
    monkeypatch.setenv("DEEPTUTOR_LISTENING_STT_CONCURRENCY", "2")
    started = asyncio.Event()
    active = set()
    paths = []

    async def extract(path, directory, seconds):
        for i in range(6):
            file = directory / str(i)
            file.write_bytes(bytes([i]))
            paths.append(file)
        return [(i, i + 1, file) for i, file in enumerate(paths)]

    async def transcribe(audio, **kwargs):
        active.add(audio)
        try:
            if len(active) == 2:
                started.set()
                if not cancel:
                    raise VoiceProviderError("internal", public_message="model unavailable")
            await asyncio.Event().wait()
        finally:
            active.remove(audio)

    monkeypatch.setattr(stt, "_extract_chunks", extract)
    async with asyncio.timeout(5):
        task = asyncio.create_task(stt.transcribe_media_file(Path("test"), transcriber=transcribe))
        await started.wait()
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(stt.ListeningTranscriptionError, match="model unavailable") as exc:
                await task
            assert exc.value.code == "transcription_failed"
    assert not active
    assert not paths[0].parent.exists()


async def test_cancel_extraction_reaps_ffmpeg(monkeypatch):
    running = asyncio.Event()
    process = AsyncMock(returncode=None)

    async def communicate():
        if process.returncode is None:
            running.set()
            await asyncio.Event().wait()
        return None, b""

    process.communicate = communicate
    process.kill = lambda: setattr(process, "returncode", -9)
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    async with asyncio.timeout(5):
        task = asyncio.create_task(stt.transcribe_media_file(Path("test")))
        await running.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert process.returncode == -9
    assert not Path(spawn.call_args.args[-1]).parent.exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg unavailable")
async def test_real_ffmpeg_segments_and_rebases_audio(tmp_path, monkeypatch):
    monkeypatch.setattr(stt, "LISTENING_CHUNK_SECONDS", 1)
    source = tmp_path / "sample.wav"
    with wave.open(str(source), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(80000))

    async def transcribe(audio, **kwargs):
        assert audio
        return [TranscriptCue(0, 0, "speech", timed=False)]

    cues = await stt.transcribe_media_file(source, transcriber=transcribe)
    assert len(cues) == 3
    assert cues[0].start_seconds == 0
    assert cues[1].start_seconds == cues[0].end_seconds
    assert cues[2].start_seconds == cues[1].end_seconds
    assert 2.4 < cues[2].end_seconds < 2.7


async def test_cancel_remote_download_removes_partial_file(tmp_path, monkeypatch):
    monkeypatch.setattr(stt.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(stt, "validate_url_target", lambda url: (True, None))
    downloading = asyncio.Event()

    async def stream():
        yield b"partial"
        downloading.set()
        await asyncio.Event().wait()

    response = AsyncMock(status_code=200)
    response.aiter_bytes = stream
    client = AsyncMock()
    client.stream = lambda *args: AsyncMock(__aenter__=AsyncMock(return_value=response))
    monkeypatch.setattr(
        stt.httpx,
        "AsyncClient",
        lambda **kwargs: AsyncMock(__aenter__=AsyncMock(return_value=client)),
    )
    async with asyncio.timeout(5):
        task = asyncio.create_task(stt.download_remote_audio_to_temp("https://example.org/audio"))
        await downloading.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not list(tmp_path.glob("dt-listening-remote-*"))
