"""所有工作进程共用同一收件箱。后端选出的主进程扫描定时器并接手失联请求。"""

from __future__ import annotations

import asyncio
import logging
import threading

from deeptutor.services.companion.companions import PartnerCompanionDirectory
from deeptutor.services.companion.runtime import CompanionRuntime, companion_db_path
from deeptutor.services.companion.store import CompanionStore

logger = logging.getLogger(__name__)

_scheduler: CompanionRuntime | None = None
_lock = threading.Lock()
_task: asyncio.Task | None = None


def create_scheduler(**options) -> CompanionRuntime:
    from deeptutor.services.partners.companion_runtime import (
        generate_candidate,
        recover_user,
        run_task,
    )

    options.setdefault("candidate", generate_candidate)
    options.setdefault("task_runner", run_task)
    scheduler = CompanionRuntime(
        CompanionStore(companion_db_path()),
        PartnerCompanionDirectory(),
        recover_user=recover_user,
        **options,
    )
    if "delivery" not in options:
        from deeptutor.services.partners.companion_outbox import CompanionOutbox

        scheduler.on_tick = CompanionOutbox(
            scheduler.store, scheduler.now_ms, scheduler.can_notify
        ).flush
    return scheduler


def get_scheduler() -> CompanionRuntime:
    global _scheduler
    with _lock:
        if _scheduler is None or _scheduler.store.path != companion_db_path():
            _scheduler = create_scheduler()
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


__all__ = [
    "create_scheduler",
    "get_scheduler",
    "reset_scheduler",
    "start_companion",
    "stop_companion",
]
