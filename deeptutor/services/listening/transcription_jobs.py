"""Background SSE job orchestration for STT caption transcription."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from deeptutor.services.listening.schemas import (
    ImportedCaptionCue,
    ListeningAudioLink,
    ListeningCaptionTrack,
    ListeningLocalMedia,
)
from deeptutor.services.listening.sse_jobs import (
    BroadcastJob,
    sse_static_response,
    subscribe_job_stream,
)
from deeptutor.services.listening.store import (
    MAX_CAPTION_TRACK_BYTES,
    clear_speech_analyses,
    clear_transcription_checkpoints,
    load_caption_track_raw,
    same_caption_cues,
    write_caption_track_bytes,
)
from deeptutor.services.listening.transcription_checkpoint import (
    ResumableTranscriber,
)
from deeptutor.services.listening.translation_jobs import clear_caption_translations
from deeptutor.services.listening_transcription import (
    ListeningTranscriptionError,
    download_remote_audio_to_temp,
    generated_caption_filename,
    probe_listening_stt_ready,
    transcribe_media_file,
)


@dataclass
class TranscriptionJob(BroadcastJob):
    language: str | None = None
    stage: Literal["downloading", "extracting", "transcribing"] = "extracting"
    completed: int = 0
    total: int = 0
    track: ListeningCaptionTrack | None = None


_ACTIVE_TRANSCRIPTION_JOBS: dict[str, TranscriptionJob] = {}


def get_active_transcription_job(session_id: str) -> TranscriptionJob | None:
    job = _ACTIVE_TRANSCRIPTION_JOBS.get(session_id)
    if job is not None and job.status == "running":
        return job
    return None


async def cancel_transcription_job(session_id: str) -> None:
    job = _ACTIVE_TRANSCRIPTION_JOBS.get(session_id)
    if job is not None:
        try:
            await job.cancel()
        finally:
            if _ACTIVE_TRANSCRIPTION_JOBS.get(session_id) is job:
                _ACTIVE_TRANSCRIPTION_JOBS.pop(session_id, None)


async def persist_caption_track(session_id: str, track: ListeningCaptionTrack) -> None:
    data = track.model_dump_json().encode()
    if len(data) > MAX_CAPTION_TRACK_BYTES:
        raise ListeningTranscriptionError(
            "captions_too_large",
            "The generated subtitle track is too large to save.",
        )
    existing = await load_caption_track_raw(session_id)
    await write_caption_track_bytes(session_id, data)
    if existing is not None and not same_caption_cues(existing, track):
        await clear_speech_analyses(session_id)
        await clear_caption_translations(session_id)


async def _run_transcription_job(
    job: TranscriptionJob,
    media: ListeningLocalMedia | ListeningAudioLink,
    *,
    local_path: Path | None = None,
) -> None:
    temp_path: Path | None = None
    try:
        config = probe_listening_stt_ready()

        if isinstance(media, ListeningAudioLink):
            job.stage = "downloading"
            job.broadcast({"type": "progress", "stage": "downloading", "completed": 0, "total": 0})
            temp_path = await download_remote_audio_to_temp(media.url)
            source_path = temp_path
        else:
            if local_path is None or not local_path.is_file():
                raise ListeningTranscriptionError(
                    "media_missing",
                    "The uploaded media file could not be found on the server.",
                )
            source_path = local_path

        def _on_progress(stage: str, completed: int, total: int) -> None:
            if stage in {"extracting", "transcribing"}:
                job.stage = stage  # type: ignore[assignment]
            job.completed = completed
            job.total = total
            job.broadcast(
                {
                    "type": "progress",
                    "stage": job.stage,
                    "completed": completed,
                    "total": total,
                }
            )

        stem = Path(media.name or "listening").stem.strip() or "listening"
        rebased = await transcribe_media_file(
            source_path,
            stem=stem,
            language=job.language or config.language,
            transcriber=ResumableTranscriber(job.session_id, config),
            on_progress=_on_progress,
        )
        if not rebased:
            await clear_transcription_checkpoints(job.session_id)
            raise ListeningTranscriptionError(
                "no_speech",
                "No recognizable speech was found in this media.",
            )

        track = ListeningCaptionTrack(
            name=generated_caption_filename(media.name),
            cues=[
                ImportedCaptionCue(
                    start_seconds=row.start_seconds,
                    end_seconds=row.end_seconds,
                    text=row.text,
                )
                for row in rebased
            ],
            offset_seconds=0,
        )
        await persist_caption_track(job.session_id, track)
        await clear_transcription_checkpoints(job.session_id)
        job.track = track
        job.status = "done"
        job.broadcast(
            {
                "type": "done",
                "track": track.model_dump(),
                "completed": job.completed,
                "total": job.total,
            }
        )
    except asyncio.CancelledError:
        job.status = "cancelled"
        raise
    except ListeningTranscriptionError as exc:
        job.status = "error"
        job.error_code = exc.code
        job.error_message = exc.message
        job.broadcast({"type": "error", "code": exc.code, "message": exc.message})
    except Exception:
        job.status = "error"
        job.error_code = "transcription_failed"
        job.error_message = "Speech-to-text caption generation failed."
        job.broadcast({"type": "error", "code": job.error_code, "message": job.error_message})
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        if _ACTIVE_TRANSCRIPTION_JOBS.get(job.session_id) is job:
            _ACTIVE_TRANSCRIPTION_JOBS.pop(job.session_id, None)
        job.broadcast(None)


def subscribe_transcription_job(
    job: TranscriptionJob,
    request: Request,
) -> StreamingResponse:
    return subscribe_job_stream(
        job,
        request,
        initial_events=[
            {
                "type": "start",
                "stage": job.stage,
                "completed": job.completed,
                "total": job.total,
            }
        ],
    )


async def subscribe_or_snapshot_transcription(
    session_id: str, request: Request
) -> StreamingResponse:
    job = get_active_transcription_job(session_id)
    if job is not None:
        return subscribe_transcription_job(job, request)
    saved = await load_caption_track_raw(session_id)
    return sse_static_response(
        [
            {"type": "start", "stage": "transcribing", "completed": 0, "total": 0},
            {
                "type": "done",
                "track": saved.model_dump() if saved is not None else None,
                "completed": 0,
                "total": 0,
            },
        ]
    )


def start_or_attach_transcription_job(
    session_id: str,
    media: ListeningLocalMedia | ListeningAudioLink,
    *,
    local_path: Path | None,
    language: str | None,
    request: Request,
) -> StreamingResponse:
    language = (language or "").strip() or None
    existing_job = _ACTIVE_TRANSCRIPTION_JOBS.get(session_id)
    if existing_job is not None:
        if existing_job.status != "running" or existing_job.language != language:
            raise HTTPException(409, detail="A different transcription is still in progress")
        return subscribe_transcription_job(existing_job, request)

    initial_stage: Literal["downloading", "extracting"] = (
        "downloading" if isinstance(media, ListeningAudioLink) else "extracting"
    )
    job = TranscriptionJob(session_id=session_id, stage=initial_stage, language=language)
    _ACTIVE_TRANSCRIPTION_JOBS[session_id] = job
    response = subscribe_transcription_job(job, request)
    job.task = asyncio.create_task(
        _run_transcription_job(
            job,
            media,
            local_path=local_path,
        )
    )
    return response
