"""Post-turn and manual orchestration service for mathematical formula verification."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import time
from typing import Any, Protocol

from deeptutor.modules.catalog import module_enabled

from .extractor import extract_verifiable_formulas
from .models import (
    ExtractedFormula,
    MathVerifyRecord,
    VerifyItem,
    VerifyStatus,
    summarize_items,
)
from .pool import MathVerifyWorkerPool
from .settings import MathVerifySettings, load_math_verify_settings

logger = logging.getLogger(__name__)

MODULE_NAME = "math-verify"
METADATA_KEY = "math_verify"
STALE_JOB_TIMEOUT_SECONDS = 300.0


class _MetadataStoreProtocol(Protocol):
    async def update_message_metadata(
        self,
        message_id: int | str,
        patch: dict[str, Any],
        *,
        session_id: str | None = None,
    ) -> bool: ...


def is_math_verify_available() -> bool:
    """Return True when the ``math-verify`` module is enabled and dependencies exist."""

    try:
        if not module_enabled(MODULE_NAME):
            return False
    except (KeyError, ValueError):
        # Before manifest is registered or in isolated unit tests
        pass
    return (
        importlib.util.find_spec("sympy") is not None
        and importlib.util.find_spec("latex2sympy2_extended") is not None
    )


def normalize_math_verify_record(
    raw: dict[str, Any] | None,
    *,
    now: float | None = None,
    stale_after_s: float = STALE_JOB_TIMEOUT_SECONDS,
) -> dict[str, Any] | None:
    """Normalize a stored ``metadata.math_verify`` payload for API readers.

    Jobs stuck in ``pending`` or ``running`` past ``stale_after_s`` (e.g. after
    a server restart) are surfaced as ``failed`` so the UI offers a re-verify
    action instead of spinning forever.
    """

    if not isinstance(raw, dict):
        return None
    record = MathVerifyRecord.from_dict(raw)
    current_ts = time.time() if now is None else float(now)
    if record.status in {VerifyStatus.PENDING.value, VerifyStatus.RUNNING.value}:
        age = current_ts - record.updated_at
        if record.updated_at <= 0 or age > stale_after_s:
            record.status = VerifyStatus.FAILED.value
            record.error = "stale_timeout"
    return record.to_dict()


class MathVerifyCoordinator:
    """Manages detached background verification jobs keyed by ``(session_id, message_id)``."""

    def __init__(self, pool: MathVerifyWorkerPool | None = None) -> None:
        self._pool = pool if pool is not None else MathVerifyWorkerPool()
        self._tasks: dict[tuple[str, str], asyncio.Task[None]] = {}

    @property
    def pool(self) -> MathVerifyWorkerPool:
        return self._pool

    @property
    def active_job_count(self) -> int:
        return sum(1 for task in self._tasks.values() if not task.done())

    @staticmethod
    def _job_key(session_id: str, message_id: int | str) -> tuple[str, str]:
        return (str(session_id or ""), str(message_id))

    def cancel_job(self, session_id: str, message_id: int | str) -> bool:
        """Cancel an in-flight verification job for ``(session_id, message_id)``."""

        key = self._job_key(session_id, message_id)
        task = self._tasks.pop(key, None)
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    async def _persist(
        self,
        store: _MetadataStoreProtocol,
        *,
        session_id: str,
        message_id: int | str,
        record: MathVerifyRecord,
    ) -> None:
        record.updated_at = time.time()
        await store.update_message_metadata(
            message_id,
            {METADATA_KEY: record.to_dict()},
            session_id=session_id,
        )

    async def _run_job(
        self,
        *,
        job_key: tuple[str, str],
        store: _MetadataStoreProtocol,
        session_id: str,
        message_id: int | str,
        formulas: list[ExtractedFormula],
        overflow: int,
        trigger: str,
        timeout_s: float,
    ) -> None:
        try:
            running_record = MathVerifyRecord(
                status=VerifyStatus.RUNNING.value,
                trigger=trigger,
                summary=summarize_items([], unchecked=overflow),
                items=[],
            )
            await self._persist(
                store,
                session_id=session_id,
                message_id=message_id,
                record=running_record,
            )

            verified_items: list[VerifyItem] = []
            for formula in formulas:
                for claim in formula.claims:
                    item = await self._pool.verify_claim(
                        formula.formula_key,
                        claim,
                        timeout_s=timeout_s,
                    )
                    verified_items.append(item)

            done_record = MathVerifyRecord(
                status=VerifyStatus.DONE.value,
                trigger=trigger,
                summary=summarize_items(verified_items, unchecked=overflow),
                items=verified_items,
            )
            await self._persist(
                store,
                session_id=session_id,
                message_id=message_id,
                record=done_record,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Math verification job failed for session=%s message=%s: %s",
                session_id,
                message_id,
                exc,
                exc_info=True,
            )
            failed_record = MathVerifyRecord(
                status=VerifyStatus.FAILED.value,
                trigger=trigger,
                error=str(exc)[:240],
            )
            try:
                await self._persist(
                    store,
                    session_id=session_id,
                    message_id=message_id,
                    record=failed_record,
                )
            except Exception:
                logger.debug(
                    "Could not persist failed math_verify status for message %s",
                    message_id,
                    exc_info=True,
                )
        finally:
            current = asyncio.current_task()
            if self._tasks.get(job_key) is current:
                self._tasks.pop(job_key, None)

    def _spawn_detached(
        self,
        *,
        store: _MetadataStoreProtocol,
        session_id: str,
        message_id: int | str,
        formulas: list[ExtractedFormula],
        overflow: int,
        trigger: str,
        timeout_s: float,
    ) -> asyncio.Task[None]:
        job_key = self._job_key(session_id, message_id)
        existing = self._tasks.pop(job_key, None)
        if existing is not None and not existing.done():
            existing.cancel()

        task = asyncio.create_task(
            self._run_job(
                job_key=job_key,
                store=store,
                session_id=session_id,
                message_id=message_id,
                formulas=formulas,
                overflow=overflow,
                trigger=trigger,
                timeout_s=timeout_s,
            ),
            name=f"math-verify-{session_id}-{message_id}",
        )
        self._tasks[job_key] = task
        return task

    async def maybe_schedule_post_turn(
        self,
        *,
        store: _MetadataStoreProtocol,
        session_id: str,
        message_id: int | str,
        content: str,
        capability: str,
        replaced_message_id: int | str | None = None,
        settings: MathVerifySettings | None = None,
    ) -> dict[str, Any] | None:
        """Check post-turn eligibility, mark ``pending``, and dispatch detached verification.

        Returns the persisted ``pending`` record dict when scheduled, or ``None``
        when disabled, gated out by capability, or when the answer has no
        verifiable relational formulas.
        """

        if replaced_message_id is not None:
            self.cancel_job(session_id, replaced_message_id)

        if not content or not is_math_verify_available():
            return None

        resolved = settings if settings is not None else load_math_verify_settings()
        if not resolved.enabled or not resolved.allows_capability(capability):
            return None

        formulas, overflow = extract_verifiable_formulas(
            content,
            max_formulas=resolved.max_formulas_per_message,
        )
        if not formulas:
            return None

        pending_record = MathVerifyRecord(
            status=VerifyStatus.PENDING.value,
            trigger="auto",
            summary=summarize_items([], unchecked=overflow),
            items=[],
        )
        await self._persist(
            store,
            session_id=session_id,
            message_id=message_id,
            record=pending_record,
        )
        self._spawn_detached(
            store=store,
            session_id=session_id,
            message_id=message_id,
            formulas=formulas,
            overflow=overflow,
            trigger="auto",
            timeout_s=resolved.per_formula_timeout_s,
        )
        return pending_record.to_dict()

    async def trigger_manual(
        self,
        *,
        store: _MetadataStoreProtocol,
        session_id: str,
        message_id: int | str,
        content: str,
        settings: MathVerifySettings | None = None,
    ) -> dict[str, Any]:
        """Manually schedule or re-run verification for one assistant message.

        Bypasses the global ``enabled`` toggle and capability whitelist.
        """

        if not is_math_verify_available():
            raise RuntimeError("math-verify module is disabled or its dependencies are missing")

        resolved = settings if settings is not None else load_math_verify_settings()
        formulas, overflow = extract_verifiable_formulas(
            content or "",
            max_formulas=resolved.max_formulas_per_message,
        )
        if not formulas:
            self.cancel_job(session_id, message_id)
            empty_done = MathVerifyRecord(
                status=VerifyStatus.DONE.value,
                trigger="manual",
                summary=summarize_items([], unchecked=0),
                items=[],
            )
            await self._persist(
                store,
                session_id=session_id,
                message_id=message_id,
                record=empty_done,
            )
            return empty_done.to_dict()

        pending_record = MathVerifyRecord(
            status=VerifyStatus.PENDING.value,
            trigger="manual",
            summary=summarize_items([], unchecked=overflow),
            items=[],
        )
        await self._persist(
            store,
            session_id=session_id,
            message_id=message_id,
            record=pending_record,
        )
        self._spawn_detached(
            store=store,
            session_id=session_id,
            message_id=message_id,
            formulas=formulas,
            overflow=overflow,
            trigger="manual",
            timeout_s=resolved.per_formula_timeout_s,
        )
        return pending_record.to_dict()

    async def wait_for_job(self, session_id: str, message_id: int | str) -> None:
        """Await an active job (primarily for deterministic testing and clean shutdown)."""

        task = self._tasks.get(self._job_key(session_id, message_id))
        if task is not None:
            await task

    async def shutdown(self) -> None:
        """Cancel all active jobs and terminate worker subprocesses."""

        tasks = [t for t in self._tasks.values() if not t.done()]
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self._pool.shutdown()


_DEFAULT_COORDINATOR: MathVerifyCoordinator | None = None


def get_math_verify_coordinator() -> MathVerifyCoordinator:
    global _DEFAULT_COORDINATOR
    if _DEFAULT_COORDINATOR is None:
        _DEFAULT_COORDINATOR = MathVerifyCoordinator()
    return _DEFAULT_COORDINATOR


async def start_math_verify(_owner: Any = None) -> None:
    """Module service lifecycle hook (workers remain lazy until first formula)."""

    get_math_verify_coordinator()


async def stop_math_verify(_owner: Any = None) -> None:
    """Module service shutdown hook to reap worker subprocesses."""

    global _DEFAULT_COORDINATOR
    if _DEFAULT_COORDINATOR is not None:
        await _DEFAULT_COORDINATOR.shutdown()
        _DEFAULT_COORDINATOR = None
