"""Background SSE job orchestration for subtitle translation."""

import asyncio
from dataclasses import dataclass, field
from weakref import WeakValueDictionary

from fastapi import HTTPException, Request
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
    language: str = "zh"
    translations: dict[str, str] = field(default_factory=dict)
    total: int = 0
    completed: int = 0


_ACTIVE_TRANSLATION_JOBS: dict[tuple[str, str], TranslationJob] = {}
_SESSION_LOCKS: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def _session_lock(session_id: str) -> asyncio.Lock:
    # All targets share a single attachment. Serialize its read-modify-write
    # and registration/cancellation, never a model call or an SSE subscription.
    return _SESSION_LOCKS.setdefault(session_id, asyncio.Lock())


def _language(value: str) -> str:
    return value.strip().lower().replace("_", "-") or "zh"


async def translation_snapshot(
    session_id: str, target_language: str | None
) -> tuple[dict[str, str], TranslationJob | None]:
    async with _session_lock(session_id):
        cache = await load_caption_translations(session_id)
        language = _language(target_language) if target_language else cache.selected
        job = _ACTIVE_TRANSLATION_JOBS.get((session_id, language))
        # Include the in-flight batch. A reconnect may happen before the next
        # checkpoint, and the subscriber will only see events after this call.
        if job is not None:
            return job.translations.copy(), job
        return cache.by_language.get(language, {}), None


async def _checkpoint(job: TranslationJob) -> None:
    async with _session_lock(job.session_id):
        cache = await load_caption_translations(job.session_id)
        cache.by_language[job.language] = job.translations
        await save_caption_translations(job.session_id, cache)


async def cancel_translation_job(session_id: str, target_language: str | None) -> None:
    async with _session_lock(session_id):
        cache = await load_caption_translations(session_id)
        language = _language(target_language) if target_language else cache.selected
        job = _ACTIVE_TRANSLATION_JOBS.pop((session_id, language), None)
        if job is not None:
            await job.cancel()
            cache.by_language[language] = job.translations
            await save_caption_translations(session_id, cache)


async def clear_caption_translations(session_id: str) -> None:
    async with _session_lock(session_id):
        for key, job in list(_ACTIVE_TRANSLATION_JOBS.items()):
            if job.session_id == session_id:
                _ACTIVE_TRANSLATION_JOBS.pop(key, None)
                await job.cancel()
        await clear_caption_translations_storage(session_id)


async def _run_translation_job(
    job: TranslationJob,
    ordered_unique: list[str],
    pending: list[str],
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
                target_language=job.language,
            ):
                if not (1 <= pos <= len(batch)) or not translated:
                    continue
                key = batch[pos - 1]
                job.translations[key] = translated
                unsaved_count += 1
                job.completed = min(job.completed + 1, job.total)

                if unsaved_count >= 5:
                    await _checkpoint(job)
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
                await _checkpoint(job)
                unsaved_count = 0

        job.status = "done"
        job.broadcast({"type": "done", "total": job.total, "completed": job.completed})
    except asyncio.CancelledError:
        # The caller owns the session lock and decides whether to retain partial work.
        job.status = "cancelled"
        raise
    except (LLMConfigError, LLMError, RuntimeError, ValueError, HTTPException, OSError) as exc:
        if unsaved_count and not isinstance(exc, (HTTPException, OSError)):
            try:
                await _checkpoint(job)
            except (HTTPException, OSError, ValueError):
                pass
        job.status = "error"
        if isinstance(exc, LLMConfigError):
            job.error_code = "no_model"
            job.error_message = "No LLM model is configured for subtitle translation"
        else:
            job.error_code = "translation_failed"
            job.error_message = "Subtitle translation is unavailable right now"
        job.broadcast({"type": "error", "code": job.error_code, "message": job.error_message})
    finally:
        job_key = (job.session_id, job.language)
        if _ACTIVE_TRANSLATION_JOBS.get(job_key) is job:
            _ACTIVE_TRANSLATION_JOBS.pop(job_key, None)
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
    session_id: str, request: Request, target_language: str | None
) -> StreamingResponse:
    saved, job = await translation_snapshot(session_id, target_language)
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
    language = _language(target_language)
    key = (session_id, language)
    async with _session_lock(session_id):
        cache = await load_caption_translations(session_id)
        if cache.selected != language:
            # An unqualified GET follows the most recent request, even when an
            # older language finishes generating after this one.
            cache.selected = language
            await save_caption_translations(session_id, cache)

        existing_job = _ACTIVE_TRANSLATION_JOBS.get(key)
        saved = cache.by_language.get(language, {})
        if existing_job is not None:
            if not force:
                return subscribe_translation_job(
                    existing_job, request, initial_translations=existing_job.translations.copy()
                )
            await existing_job.cancel()
            saved = existing_job.translations

        pending = [line for line in ordered_unique if force or not saved.get(line)]
        total = len(ordered_unique)
        if not pending:
            return sse_static_response(
                [
                    {"type": "start", "total": total, "completed": total},
                    {"type": "done", "total": total, "completed": total},
                ]
            )

        job = TranslationJob(
            session_id=session_id,
            language=language,
            translations=saved,
            total=total,
            completed=total - len(pending),
        )
        _ACTIVE_TRANSLATION_JOBS[key] = job
        # Subscribe before scheduling so no early events are missed.
        response = subscribe_translation_job(job, request)
        job.task = asyncio.create_task(_run_translation_job(job, ordered_unique, pending))
        return response
