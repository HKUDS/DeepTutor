"""Background SSE job orchestration for subtitle translation."""

import asyncio
from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import StreamingResponse

from deeptutor.services.listening.sse_jobs import (
    BroadcastJob,
    sse_static_response,
    subscribe_job_stream,
)
from deeptutor.services.listening.store import (
    clear_caption_translations_storage,
    load_caption_translations,
    save_caption_translations,
)
from deeptutor.services.listening_translation import (
    DEFAULT_TRANSLATION_BATCH_SIZE,
    stream_translate_listening_batch,
)
from deeptutor.services.llm.exceptions import LLMConfigError, LLMError


@dataclass
class TranslationJob(BroadcastJob):
    total: int = 0
    completed: int = 0


_ACTIVE_TRANSLATION_JOBS: dict[str, TranslationJob] = {}


def get_active_translation_job(session_id: str) -> TranslationJob | None:
    job = _ACTIVE_TRANSLATION_JOBS.get(session_id)
    if job is not None and job.status == "running":
        return job
    return None


async def cancel_translation_job(session_id: str) -> None:
    job = _ACTIVE_TRANSLATION_JOBS.pop(session_id, None)
    if job is not None:
        await job.cancel()


async def clear_caption_translations(session_id: str) -> None:
    await cancel_translation_job(session_id)
    await clear_caption_translations_storage(session_id)


async def _run_translation_job(
    job: TranslationJob,
    ordered_unique: list[str],
    pending: list[str],
    saved: dict[str, str],
    target_language: str,
) -> None:
    index_by_key = {key: idx for idx, key in enumerate(ordered_unique)}
    batch_size = max(1, DEFAULT_TRANSLATION_BATCH_SIZE)
    unsaved_count = 0

    try:
        for offset in range(0, len(pending), batch_size):
            batch = pending[offset : offset + batch_size]
            first_pos = index_by_key[batch[0]]
            previous_context = ordered_unique[max(0, first_pos - 2) : first_pos]

            async for pos, translated in stream_translate_listening_batch(
                batch,
                previous_context=previous_context,
                target_language=target_language,
            ):
                if not (1 <= pos <= len(batch)) or not translated:
                    continue
                key = batch[pos - 1]
                saved[key] = translated
                unsaved_count += 1
                job.completed = min(job.completed + 1, job.total)

                if unsaved_count >= 5:
                    await save_caption_translations(job.session_id, saved)
                    unsaved_count = 0

                job.broadcast(
                    {
                        "type": "batch",
                        "translations": {key: translated},
                        "completed": job.completed,
                        "total": job.total,
                    }
                )

            if unsaved_count > 0:
                await save_caption_translations(job.session_id, saved)
                unsaved_count = 0

        job.status = "done"
        job.broadcast({"type": "done", "total": job.total, "completed": job.completed})
    except asyncio.CancelledError:
        if unsaved_count > 0:
            await save_caption_translations(job.session_id, saved)
        job.status = "cancelled"
        raise
    except LLMConfigError:
        if unsaved_count > 0:
            await save_caption_translations(job.session_id, saved)
        job.status = "error"
        job.error_code = "no_model"
        job.error_message = "No LLM model is configured for subtitle translation"
        job.broadcast({"type": "error", "code": job.error_code, "message": job.error_message})
    except (LLMError, RuntimeError, ValueError):
        if unsaved_count > 0:
            await save_caption_translations(job.session_id, saved)
        job.status = "error"
        job.error_code = "translation_failed"
        job.error_message = "Subtitle translation is unavailable right now"
        job.broadcast({"type": "error", "code": job.error_code, "message": job.error_message})
    finally:
        if _ACTIVE_TRANSLATION_JOBS.get(job.session_id) is job:
            _ACTIVE_TRANSLATION_JOBS.pop(job.session_id, None)
        job.broadcast(None)


def subscribe_translation_job(
    job: TranslationJob,
    request: Request,
    *,
    initial_translations: dict[str, str] | None = None,
) -> StreamingResponse:
    initial_completed = job.completed
    initial_total = job.total
    prelude: list[dict] = [
        {"type": "start", "total": initial_total, "completed": initial_completed}
    ]
    if initial_translations:
        prelude.append(
            {
                "type": "batch",
                "translations": initial_translations,
                "completed": initial_completed,
                "total": initial_total,
            }
        )
    return subscribe_job_stream(job, request, initial_events=prelude)


async def subscribe_or_snapshot_translations(
    session_id: str, request: Request
) -> StreamingResponse:
    saved = await load_caption_translations(session_id)
    job = get_active_translation_job(session_id)
    if job is not None:
        return subscribe_translation_job(job, request, initial_translations=saved or None)

    total = len(saved)
    events: list[dict] = [{"type": "start", "total": total, "completed": total}]
    if saved:
        events.append({"type": "batch", "translations": saved, "completed": total, "total": total})
    events.append({"type": "done", "total": total, "completed": total})
    return sse_static_response(events)


async def start_or_attach_translation_job(
    session_id: str,
    ordered_unique: list[str],
    *,
    target_language: str,
    force: bool,
    request: Request,
) -> StreamingResponse:
    existing_job = get_active_translation_job(session_id)
    if existing_job is not None:
        if force:
            await cancel_translation_job(session_id)
        else:
            saved = await load_caption_translations(session_id)
            return subscribe_translation_job(
                existing_job, request, initial_translations=saved or None
            )

    saved = await load_caption_translations(session_id)
    if force:
        pending = list(ordered_unique)
        completed = 0
    else:
        pending = [key for key in ordered_unique if not saved.get(key)]
        completed = len(ordered_unique) - len(pending)

    total = len(ordered_unique)
    if not pending:
        return sse_static_response(
            [
                {"type": "start", "total": total, "completed": total},
                {"type": "done", "total": total, "completed": total},
            ]
        )

    job = TranslationJob(session_id=session_id, total=total, completed=completed)
    _ACTIVE_TRANSLATION_JOBS[session_id] = job
    # Register subscriber before scheduling the task so no early events are missed.
    response = subscribe_translation_job(job, request)
    job.task = asyncio.create_task(
        _run_translation_job(job, ordered_unique, pending, saved, target_language)
    )
    return response
