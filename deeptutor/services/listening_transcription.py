"""Audio extraction, chunking and speech-to-text transcription for listening sessions."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
import math
import os
from pathlib import Path
import random
import shutil
import tempfile
from urllib.parse import urljoin
from weakref import WeakValueDictionary

import httpx

from deeptutor.partners.network import validate_url_target
from deeptutor.services.voice import (
    STTConfig,
    TranscriptCue,
    VoiceProviderError,
    transcribe_audio_cues,
)
from deeptutor.services.voice.base import VoiceProviderHTTPError, VoiceProviderTimeout

# 5-minute chunks keep each 16 kHz mono MP3 well below provider upload limits
# while giving timely per-chunk progress updates on long podcasts or lectures.
LISTENING_CHUNK_SECONDS = 300
MAX_REMOTE_AUDIO_BYTES = 200 * 1024 * 1024
_REDIRECTS = {301, 302, 303, 307, 308}
_MAX_REDIRECTS = 5
_MIN_CUE_DURATION_SECONDS = 0.25


class ListeningTranscriptionError(RuntimeError):
    """Typed failure during listening caption transcription."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class RebasedCaptionCue:
    start_seconds: float
    end_seconds: float
    text: str


ChunkTranscriber = Callable[..., Awaitable[list[TranscriptCue]]]
MediaChunker = Callable[[Path], Awaitable[list[tuple[float, float, bytes]]]]


def probe_listening_stt_ready() -> STTConfig:
    """Verify both an active STT configuration and ffmpeg before doing work."""
    from deeptutor.services.config.provider_runtime import resolve_stt_runtime_config

    try:
        config = resolve_stt_runtime_config()
    except Exception as exc:
        raise ListeningTranscriptionError(
            "stt_not_configured",
            str(exc) or "No speech-to-text model is configured.",
        ) from exc

    if shutil.which("ffmpeg") is None:
        raise ListeningTranscriptionError(
            "ffmpeg_missing",
            "Speech-to-text caption generation requires ffmpeg on the server.",
        )
    return config


def _segment_list_spans(listing: Path) -> dict[str, tuple[float, float]]:
    """Parse ffmpeg's ``filename,start,end`` segment list, tolerating absence."""
    try:
        rows = listing.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    spans: dict[str, tuple[float, float]] = {}
    for row in rows:
        parts = row.strip().split(",")
        if len(parts) < 3:
            continue
        try:
            start, end = float(parts[-2]), float(parts[-1])
        except ValueError:
            continue
        if not (math.isfinite(start) and math.isfinite(end)) or start < 0 or end < start:
            continue
        spans[Path(parts[0]).name] = (start, end)
    return spans


async def _extract_chunks(
    path: Path, tmp_dir: Path, chunk_seconds: int
) -> list[tuple[float, float, Path]]:
    """Leave audio on disk until a worker has capacity to read it."""
    pattern = tmp_dir / "chunk-%04d.mp3"
    listing = tmp_dir / "segments.csv"
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "segment",
        "-segment_time",
        str(chunk_seconds),
        "-segment_list",
        str(listing),
        "-segment_list_type",
        "csv",
        "-c:a",
        "libmp3lame",
        str(pattern),
    ]
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise ListeningTranscriptionError(
            "ffmpeg_missing",
            "Speech-to-text caption generation requires ffmpeg on the server.",
        ) from exc

    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=3600)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
        await process.communicate()
        if isinstance(exc, TimeoutError):
            raise ListeningTranscriptionError(
                "audio_extract_failed", "Audio extraction timed out."
            ) from exc
        raise
    if process.returncode:
        detail = (
            stderr.decode(errors="replace").strip()
            or "ffmpeg could not extract audio from this media"
        )
        raise ListeningTranscriptionError("audio_extract_failed", detail)

    def collect() -> list[tuple[float, float, Path]]:
        spans = _segment_list_spans(listing)
        chunks = []
        for index, chunk in enumerate(sorted(tmp_dir.glob("chunk-*.mp3"))):
            if not chunk.stat().st_size:
                continue
            start, end = spans.get(
                chunk.name,
                (float(index * chunk_seconds), float((index + 1) * chunk_seconds)),
            )
            chunks.append((start, end, chunk))
        return chunks

    return await asyncio.to_thread(collect)


async def chunk_listening_media(
    path: Path, *, chunk_seconds: int = LISTENING_CHUNK_SECONDS
) -> list[tuple[float, float, bytes]]:
    """Compatibility helper for callers explicitly requesting in-memory audio."""
    with tempfile.TemporaryDirectory(prefix="dt-listening-audio-") as directory:
        chunks = await _extract_chunks(path, Path(directory), chunk_seconds)
        return [(start, end, await _read_chunk(file)) for start, end, file in chunks]


async def _read_chunk(path: Path) -> bytes:
    # A cancelled to_thread call can still hold the file open on Windows.
    read = asyncio.create_task(asyncio.to_thread(path.read_bytes))
    try:
        return await asyncio.shield(read)
    except asyncio.CancelledError:
        await read
        raise


async def download_remote_audio_to_temp(
    url: str,
    *,
    max_bytes: int = MAX_REMOTE_AUDIO_BYTES,
) -> Path:
    """Download a validated remote audio link to a temporary file."""
    current = url
    tmp_file = tempfile.NamedTemporaryFile(
        prefix="dt-listening-remote-", suffix=".audio", delete=False
    )
    tmp_path = Path(tmp_file.name)
    tmp_file.close()

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=15.0),
            follow_redirects=False,
        ) as client:
            for _ in range(_MAX_REDIRECTS + 1):
                ok, err = validate_url_target(current)
                if not ok:
                    raise ListeningTranscriptionError(
                        "audio_download_failed",
                        err or "This audio link cannot be fetched by the server.",
                    )
                async with client.stream("GET", current) as response:
                    if response.status_code in _REDIRECTS and response.headers.get("location"):
                        current = urljoin(current, response.headers["location"])
                        continue
                    if response.status_code >= 400:
                        raise ListeningTranscriptionError(
                            "audio_download_failed",
                            f"Could not download the audio link (HTTP {response.status_code}).",
                        )
                    total = 0
                    with tmp_path.open("wb") as out:
                        async for chunk in response.aiter_bytes():
                            total += len(chunk)
                            if total > max_bytes:
                                raise ListeningTranscriptionError(
                                    "audio_too_large",
                                    "The remote audio file exceeds the transcription size limit.",
                                )
                            out.write(chunk)
                    if total == 0:
                        raise ListeningTranscriptionError(
                            "audio_download_failed",
                            "The remote audio link returned an empty response.",
                        )
                    return tmp_path
        raise ListeningTranscriptionError(
            "audio_download_failed",
            "Too many redirects while downloading the audio link.",
        )
    except (ListeningTranscriptionError, asyncio.CancelledError):
        tmp_path.unlink(missing_ok=True)
        raise
    except httpx.HTTPError as exc:
        tmp_path.unlink(missing_ok=True)
        raise ListeningTranscriptionError(
            "audio_download_failed",
            f"Could not download the audio link: {exc}",
        ) from exc
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def rebase_transcript_cues(
    spoken: list[TranscriptCue] | str,
    chunk_start: float,
    chunk_end: float,
) -> list[RebasedCaptionCue]:
    """Place one chunk's STT cues onto the full media timeline with valid ranges."""
    safe_start = max(0.0, float(chunk_start))
    safe_end = max(safe_start + _MIN_CUE_DURATION_SECONDS, float(chunk_end))

    if isinstance(spoken, str):
        text = spoken.strip()
        return [RebasedCaptionCue(safe_start, safe_end, text)] if text else []

    raw_rows: list[tuple[float, float, str]] = []
    for cue in spoken or []:
        text = str(getattr(cue, "text", "") or "").strip()
        if not text:
            continue
        if not getattr(cue, "timed", False):
            raw_rows.append((safe_start, safe_end, text))
            continue
        rel_start = float(getattr(cue, "start_seconds", 0.0))
        rel_end = float(getattr(cue, "end_seconds", rel_start))
        if not math.isfinite(rel_start) or rel_start < 0:
            rel_start = 0.0
        if not math.isfinite(rel_end) or rel_end < rel_start:
            rel_end = rel_start
        cue_start = safe_start + rel_start
        cue_end = safe_start + rel_end
        raw_rows.append((cue_start, cue_end, text))

    normalized: list[RebasedCaptionCue] = []
    for idx, (cue_start, cue_end, text) in enumerate(raw_rows):
        if cue_end <= cue_start:
            next_start = raw_rows[idx + 1][0] if idx + 1 < len(raw_rows) else safe_end
            fallback_end = min(safe_end, next_start) if next_start > cue_start else safe_end
            cue_end = max(cue_start + _MIN_CUE_DURATION_SECONDS, fallback_end)
        normalized.append(
            RebasedCaptionCue(
                start_seconds=round(cue_start, 3),
                end_seconds=round(cue_end, 3),
                text=text,
            )
        )
    return normalized


def generated_caption_filename(media_name: str) -> str:
    """Build a valid ``.vtt`` filename for an ASR-generated caption track."""
    stem = Path(media_name or "listening").stem.strip() or "listening"
    safe_stem = "".join(ch if ch not in {"/", "\\", "\x00"} else "_" for ch in stem)[:200]
    return f"{safe_stem or 'listening'}-asr.vtt"


# The API runs one event loop per worker. Share slots across listening sessions
# without keeping closed loops alive or binding a semaphore to another loop.
_SLOTS: WeakValueDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakValueDictionary()


def _concurrency() -> int:
    try:
        return max(1, int(os.getenv("DEEPTUTOR_LISTENING_STT_CONCURRENCY", "3")))
    except ValueError:
        return 3


def _retry_delay(error: VoiceProviderError, attempt: int) -> float | None:
    """Only retry transient errors, at most twice per chunk."""
    if attempt >= 2:
        return None
    if isinstance(error, VoiceProviderHTTPError):
        if error.status_code not in {408, 429, 500, 502, 503, 504}:
            return None
        if error.status_code == 429 and any(
            code in error.body.lower()
            for code in ("insufficient_quota", "billing_hard_limit_reached", "insufficient_balance")
        ):
            return None
        if error.retry_after:
            from deeptutor.services.llm.error_mapping import parse_retry_after_seconds

            seconds = parse_retry_after_seconds(error.retry_after)
            if seconds is not None:
                # Do not retry before a long provider deadline. Leave the
                # checkpoint available for a later, user-initiated retry.
                return seconds if seconds <= 60 else None
    elif not isinstance(error, VoiceProviderTimeout) and not isinstance(
        error.__cause__,
        (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError, TimeoutError),
    ):
        return None
    return 2**attempt + random.uniform(0, 0.5)


async def transcribe_media_file(
    path: Path,
    *,
    stem: str = "listening",
    language: str | None = None,
    chunker: MediaChunker | None = None,
    transcriber: ChunkTranscriber = transcribe_audio_cues,
    on_progress: Callable[[str, int, int], None] | None = None,
) -> list[RebasedCaptionCue]:
    """Process chunks concurrently, publishing only a complete, ordered track."""
    if on_progress:
        on_progress("extracting", 0, 0)

    with tempfile.TemporaryDirectory(prefix="dt-listening-audio-") as directory:
        chunks: list[tuple[float, float, Path]] | list[tuple[float, float, bytes]]
        if chunker is None:
            chunks = await _extract_chunks(path, Path(directory), LISTENING_CHUNK_SECONDS)
        else:
            chunks = await chunker(path)
        total = len(chunks)
        if on_progress:
            on_progress("transcribing", 0, total)

        limit = _concurrency()
        slots = _SLOTS.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(limit))
        # All chunks are known. A shared iterator is a FIFO with no await between
        # claiming an index and advancing it, and needs no sentinels on shutdown.
        pending = iter(enumerate(chunks))
        results: dict[int, list[RebasedCaptionCue]] = {}

        async def worker() -> None:
            for index, (start, end, source) in pending:
                attempt = 0
                while True:
                    try:
                        async with slots:
                            spoken = await transcriber(
                                await _read_chunk(source) if isinstance(source, Path) else source,
                                filename=f"{stem}-{index + 1:04d}.mp3",
                                content_type="audio/mpeg",
                                language=language,
                            )
                        break
                    except VoiceProviderError as exc:
                        delay = _retry_delay(exc, attempt)
                        if delay is None:
                            raise
                    # Release the shared slot and audio buffer during backoff.
                    attempt += 1
                    await asyncio.sleep(delay)
                results[index] = rebase_transcript_cues(spoken, start, end)
                if on_progress:
                    on_progress("transcribing", len(results), total)

        try:
            async with asyncio.TaskGroup() as group:
                for _ in range(min(limit, total)):
                    group.create_task(worker())
        except* VoiceProviderError as errors:
            exc = errors.exceptions[0]
            if not isinstance(exc, VoiceProviderError):
                raise
            raise ListeningTranscriptionError(
                "transcription_failed",
                exc.public_message or "Speech-to-text transcription failed.",
            ) from exc

        return [cue for index in range(total) for cue in results[index]]


__all__ = [
    "LISTENING_CHUNK_SECONDS",
    "MAX_REMOTE_AUDIO_BYTES",
    "ListeningTranscriptionError",
    "RebasedCaptionCue",
    "chunk_listening_media",
    "download_remote_audio_to_temp",
    "generated_caption_filename",
    "probe_listening_stt_ready",
    "rebase_transcript_cues",
    "transcribe_media_file",
]
