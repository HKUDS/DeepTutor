"""Audio extraction, chunking and speech-to-text transcription for listening sessions."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.parse import urljoin

import httpx

from deeptutor.partners.network import validate_url_target
from deeptutor.services.voice import TranscriptCue, VoiceProviderError, transcribe_audio_cues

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


ChunkTransriber = Callable[..., Awaitable[list[TranscriptCue]]]
MediaChunker = Callable[[Path], Awaitable[list[tuple[float, float, bytes]]]]


def probe_listening_stt_ready() -> None:
    """Verify both an active STT configuration and ffmpeg before doing work."""
    from deeptutor.services.config.provider_runtime import resolve_stt_runtime_config

    try:
        resolve_stt_runtime_config()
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


async def chunk_listening_media(
    path: Path,
    *,
    chunk_seconds: int = LISTENING_CHUNK_SECONDS,
) -> list[tuple[float, float, bytes]]:
    """Extract mono 16 kHz MP3 chunks and their exact timeline spans via ffmpeg."""
    if shutil.which("ffmpeg") is None:
        raise ListeningTranscriptionError(
            "ffmpeg_missing",
            "Speech-to-text caption generation requires ffmpeg on the server.",
        )

    def run() -> list[tuple[float, float, bytes]]:
        tmp_dir = Path(tempfile.mkdtemp(prefix="dt-listening-audio-"))
        try:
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
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=3600,
                check=False,
            )
            if completed.returncode != 0:
                detail = (
                    completed.stderr.strip() or "ffmpeg could not extract audio from this media"
                )
                raise ListeningTranscriptionError("audio_extract_failed", detail)
            spans = _segment_list_spans(listing)
            chunks: list[tuple[float, float, bytes]] = []
            for index, chunk in enumerate(sorted(tmp_dir.glob("chunk-*.mp3"))):
                if not chunk.stat().st_size:
                    continue
                start, end = spans.get(
                    chunk.name,
                    (float(index * chunk_seconds), float((index + 1) * chunk_seconds)),
                )
                chunks.append((start, end, chunk.read_bytes()))
            return chunks
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return await asyncio.to_thread(run)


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
    except ListeningTranscriptionError:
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


async def transcribe_media_file(
    path: Path,
    *,
    stem: str = "listening",
    language: str | None = None,
    chunker: MediaChunker = chunk_listening_media,
    transcriber: ChunkTransriber = transcribe_audio_cues,
    on_progress: Callable[[str, int, int], None] | None = None,
) -> list[RebasedCaptionCue]:
    """Chunk ``path`` with ffmpeg and transcribe each chunk into timed cues."""
    if on_progress:
        on_progress("extracting", 0, 0)

    chunks = await chunker(path)
    total = len(chunks)
    if on_progress:
        on_progress("transcribing", 0, total)

    cues: list[RebasedCaptionCue] = []
    for index, (start, end, audio) in enumerate(chunks, start=1):
        try:
            spoken = await transcriber(
                audio,
                filename=f"{stem}-{index:04d}.mp3",
                content_type="audio/mpeg",
                language=language,
            )
        except VoiceProviderError as exc:
            raise ListeningTranscriptionError(
                "transcription_failed",
                exc.public_message or str(exc) or "Speech-to-text transcription failed.",
            ) from exc
        cues.extend(rebase_transcript_cues(spoken, start, end))
        if on_progress:
            on_progress("transcribing", index, total)

    return cues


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
