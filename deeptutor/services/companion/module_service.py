"""Run module B inside the DeepTutor backend.

``start_companion`` / ``stop_companion`` are listed in the partners module
manifest, so only the elected background leader runs the scheduling loop.
Every worker shares the same database through :func:`get_scheduler` (API
calls create and edit agreements; the leader's loop picks them up within one
tick).
"""

from __future__ import annotations

import asyncio
import logging
import threading

from deeptutor.services.companion.companions import PartnerCompanionDirectory
from deeptutor.services.companion.runtime import CompanionScheduler, companion_db_path
from deeptutor.services.companion.store import CompanionStore

logger = logging.getLogger(__name__)

_scheduler: CompanionScheduler | None = None
_lock = threading.Lock()
_task: asyncio.Task | None = None


def get_scheduler() -> CompanionScheduler:
    global _scheduler
    with _lock:
        if _scheduler is None:
            _scheduler = CompanionScheduler(
                CompanionStore(companion_db_path()), PartnerCompanionDirectory()
            )
        return _scheduler


def reset_scheduler() -> None:
    """Tests only."""
    global _scheduler
    with _lock:
        _scheduler = None


async def start_companion(application_container) -> None:  # noqa: ARG001
    global _task
    if _task is not None and not _task.done():
        return
    scheduler = get_scheduler()
    _task = asyncio.create_task(scheduler.run_forever(), name="companion:scheduler")
    logger.info("Companion scheduler started (%s)", scheduler.store.path)


async def stop_companion(application_container) -> None:  # noqa: ARG001
    global _task
    task, _task = _task, None
    if task is None:
        return
    get_scheduler().stop()
    try:
        await asyncio.wait_for(task, timeout=10)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        task.cancel()


__all__ = ["get_scheduler", "reset_scheduler", "start_companion", "stop_companion"]
