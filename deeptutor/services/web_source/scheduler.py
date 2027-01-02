"""Durable background scheduler for account-scoped web sources."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any
import uuid

from deeptutor.services.web_source.repository import (
    SQLiteWebSourceSyncRepository,
    WebSourceSyncJob,
)

logger = logging.getLogger(__name__)

WEB_SYNC_MIN_INTERVAL_HOURS = 1
WEB_SYNC_MAX_INTERVAL_HOURS = 168
WEB_SYNC_INTERVAL_HOURS = 24
WEB_SYNC_CHECK_SECONDS = 15
WEB_SYNC_LEASE_SECONDS = 60
WEB_SYNC_LEASE_RENEW_SECONDS = 20
WEB_SYNC_MAX_CONCURRENCY = 2

_SourceMap = dict[tuple[str, str, str], dict[str, Any]]


def _now_ms() -> int:
    return int(time.time() * 1000)


def _hours_ms(hours: int) -> int:
    return hours * 60 * 60 * 1000


def _owner_ids() -> list[str]:
    from deeptutor.multi_user.paths import (
        LOCAL_ADMIN_ID,
        USERS_ROOT,
        migrate_legacy_multi_user_tree,
    )

    migrate_legacy_multi_user_tree()
    return [LOCAL_ADMIN_ID, *(path.name for path in USERS_ROOT.glob("*") if path.is_dir())]


def default_repository() -> SQLiteWebSourceSyncRepository:
    from deeptutor.multi_user.paths import SYSTEM_ROOT

    return SQLiteWebSourceSyncRepository(SYSTEM_ROOT / "web-source-sync.sqlite")


def normalize_sync_interval(value: Any) -> int:
    try:
        interval = int(value)
    except (TypeError, ValueError):
        return WEB_SYNC_INTERVAL_HOURS
    return max(WEB_SYNC_MIN_INTERVAL_HOURS, min(WEB_SYNC_MAX_INTERVAL_HOURS, interval))


def _poll_seconds() -> int:
    try:
        seconds = int(os.getenv("DEEPTUTOR_WEB_SYNC_CHECK_SECONDS", ""))
    except ValueError:
        return WEB_SYNC_CHECK_SECONDS
    return seconds if 1 <= seconds <= 3600 else WEB_SYNC_CHECK_SECONDS


class WebSourceSyncScheduler:
    """Run due web-source jobs while preserving state across restarts."""

    def __init__(
        self,
        *,
        repository: SQLiteWebSourceSyncRepository | None = None,
        manager_factory: Callable[[], Any] | None = None,
        check_interval_s: float | None = None,
        max_concurrency: int = WEB_SYNC_MAX_CONCURRENCY,
    ) -> None:
        self._repository = repository
        self._manager_factory = manager_factory
        self._check_interval_s = _poll_seconds() if check_interval_s is None else check_interval_s
        self._max_concurrency = max_concurrency
        self._runner_id = f"web-sync-{uuid.uuid4().hex}"
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._run_tasks: dict[tuple[str, str, str], asyncio.Task[None]] = {}
        self._sources: _SourceMap = {}

    @property
    def repo(self) -> SQLiteWebSourceSyncRepository:
        if self._repository is None:
            self._repository = default_repository()
        return self._repository

    def _make_manager(self, base_dir: Path | None = None) -> Any:
        if self._manager_factory is not None:
            return self._manager_factory()
        from deeptutor.knowledge.manager import KnowledgeBaseManager
        from deeptutor.multi_user.knowledge_access import current_kb_base_dir

        return KnowledgeBaseManager(base_dir=str(base_dir or current_kb_base_dir()))

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self.repo.recover_interrupted(self._runner_id)
        self._task = asyncio.create_task(self._loop(), name="web-source-sync:scheduler")
        logger.info("Web source sync scheduler started")

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        if self._run_tasks:
            for task in self._run_tasks.values():
                task.cancel()
            await asyncio.gather(*self._run_tasks.values(), return_exceptions=True)
            self._run_tasks.clear()

    async def _loop(self) -> None:
        while self._running:
            try:
                await self._synchronize_sources()
                await asyncio.to_thread(self.repo.recover_interrupted, self._runner_id)
                self._start_due_jobs()
            except Exception:
                logger.exception("Web source scheduler cycle failed")
            await asyncio.sleep(self._check_interval_s)

    def _sources_for_owner(self, owner_id: str) -> list[tuple[str, dict]]:
        from deeptutor.multi_user.models import CurrentUser
        from deeptutor.multi_user.paths import (
            LOCAL_ADMIN_ID,
            get_path_service_for_scope,
            local_admin_user,
            scope_for_user,
            user_context,
        )

        user = (
            local_admin_user()
            if owner_id == LOCAL_ADMIN_ID
            else CurrentUser(
                id=owner_id,
                username=owner_id,
                role="user",
                scope=scope_for_user(owner_id, is_admin=False),
            )
        )
        with user_context(user):
            base_dir = get_path_service_for_scope(user.scope).get_knowledge_bases_root()
            if self._manager_factory is None:
                # An idle poll must not create a workspace just to discover
                # that it has no sources. Recheck on each poll for new KBs.
                try:
                    with os.scandir(base_dir) as entries:
                        if next(entries, None) is None:
                            return []
                except FileNotFoundError:
                    return []
            return self._make_manager(base_dir).get_all_web_sources()

    def _collect_sources(self, cancelled: threading.Event) -> tuple[_SourceMap, set[str]]:
        sources: _SourceMap = {}
        scanned_owner_ids: set[str] = set()
        for owner_id in _owner_ids():
            if cancelled.is_set():
                break
            owner_sources: _SourceMap = {}
            try:
                inventory = self._sources_for_owner(owner_id)
                for kb_name, source in inventory:
                    if not source.get("enabled", True) or not source.get("auto_sync_enabled", True):
                        continue
                    source_id = str(source.get("id") or "")
                    kb_key = str(kb_name)
                    if source_id and kb_key:
                        owner_sources[owner_id, kb_key, source_id] = dict(source)
            except Exception:
                logger.exception("Failed to enumerate web sources for owner %s", owner_id)
                continue
            scanned_owner_ids.add(owner_id)
            sources.update(owner_sources)
        return sources, scanned_owner_ids

    async def _synchronize_sources(self) -> None:
        # One worker handoff per inventory, even for thousands of idle accounts.
        cancelled = threading.Event()
        try:
            sources, scanned_owner_ids = await asyncio.to_thread(self._collect_sources, cancelled)
        except asyncio.CancelledError:
            # Cancelling to_thread leaves its worker running. Stop between owners.
            cancelled.set()
            raise
        self._sources = sources
        await asyncio.to_thread(
            self.repo.reconcile_sources, set(sources), scanned_owner_ids=scanned_owner_ids
        )

    def _start_due_jobs(self) -> None:
        for job in self.repo.due_jobs():
            key = self.repo.key(job)
            if key in self._run_tasks or key not in self._sources:
                continue
            if len(self._run_tasks) >= self._max_concurrency:
                return
            task = asyncio.create_task(self._run_job(job), name=f"web-source-sync:{key[2]}")
            self._run_tasks[key] = task
            task.add_done_callback(lambda _task, item=key: self._run_tasks.pop(item, None))  # type: ignore[misc]

    async def _run_job(self, scheduled: WebSourceSyncJob) -> None:
        from deeptutor.multi_user.context import reset_current_user, set_current_user
        from deeptutor.multi_user.models import CurrentUser
        from deeptutor.multi_user.paths import (
            LOCAL_ADMIN_ID,
            ensure_scope_workspace,
            local_admin_user,
            scope_for_user,
        )
        from deeptutor.services.web_source.sync import sync_source

        key = self.repo.key(scheduled)
        lease_until = _now_ms() + WEB_SYNC_LEASE_SECONDS * 1000
        claimed = await asyncio.to_thread(
            self.repo.claim,
            scheduled,
            runner_id=f"{self._runner_id}:{uuid.uuid4().hex}",
            lease_until_ms=lease_until,
        )
        if claimed is None:
            return
        source = self._sources.get(key)
        if source is None:
            # A scan may have failed after this job was queued. Keep the job
            # retryable until its owner's inventory is read successfully.
            self.repo.mark_interrupted(claimed)
            return

        user = (
            local_admin_user()
            if claimed.owner_id == LOCAL_ADMIN_ID
            else CurrentUser(
                id=claimed.owner_id,
                username=claimed.owner_id,
                role="user",
                scope=scope_for_user(claimed.owner_id, is_admin=False),
            )
        )
        if user.scope.kind == "user":
            ensure_scope_workspace(user.scope)
        token = set_current_user(user)
        owner_task = asyncio.current_task()
        assert owner_task is not None
        lease_task = asyncio.create_task(
            self._renew_lease(claimed, owner_task), name=f"web-source-sync:lease:{key[2]}"
        )
        try:
            current = await asyncio.to_thread(self.repo.get, key)
            if current is not None and current.cancel_requested:
                self.repo.mark_cancelled(current)
                return
            result = await sync_source(
                kb_name=claimed.kb_name,
                source=source,
                base_dir=str(self._make_manager().base_dir),
                max_depth=source.get("max_depth"),
                max_pages=source.get("max_pages"),
            )
            current = await asyncio.to_thread(self.repo.get, key)
            if current is not None and current.cancel_requested:
                self.repo.mark_cancelled(current)
                return
            if result.ok:
                interval = normalize_sync_interval(source.get("sync_interval_hours"))
                self.repo.mark_success(claimed, _now_ms() + _hours_ms(interval))
            else:
                self._mark_failure(claimed, source, result.error or "Web synchronization failed")
        except asyncio.CancelledError:
            current = self.repo.get(key)
            if current is not None and current.cancel_requested:
                self.repo.mark_cancelled(claimed, _now_ms())
            else:
                self.repo.mark_interrupted(claimed)
            raise
        except Exception as exc:
            logger.exception("Scheduled web source sync failed for %s", source.get("url"))
            self._mark_failure(claimed, source, str(exc))
        finally:
            lease_task.cancel()
            await asyncio.gather(lease_task, return_exceptions=True)
            reset_current_user(token)

    async def _renew_lease(self, job: WebSourceSyncJob, owner_task: asyncio.Task[None]) -> None:
        while True:
            await asyncio.sleep(WEB_SYNC_LEASE_RENEW_SECONDS)
            renewed = await asyncio.to_thread(
                self.repo.renew_lease, job, _now_ms() + WEB_SYNC_LEASE_SECONDS * 1000
            )
            if not renewed:
                owner_task.cancel()
                return

    def _mark_failure(
        self,
        job: WebSourceSyncJob,
        source: dict[str, Any],
        error: str,
    ) -> None:
        interval = normalize_sync_interval(source.get("sync_interval_hours"))
        backoff = min(interval, WEB_SYNC_MIN_INTERVAL_HOURS * max(1, job.attempt + 1))
        self.repo.mark_failure(
            job,
            error=error,
            next_run_at_ms=_now_ms() + _hours_ms(backoff),
        )

    async def request_cancel(self, owner_id: str, kb_name: str, source_id: str) -> bool:
        key = owner_id, kb_name, source_id
        if not await asyncio.to_thread(self.repo.request_cancel, key):
            return False
        task = self._run_tasks.get(key)
        if task is not None and not task.done():
            task.cancel()
        return True

    async def retry(self, owner_id: str, kb_name: str, source_id: str) -> bool:
        job = await asyncio.to_thread(self.repo.retry, (owner_id, kb_name, source_id))
        return job is not None


_scheduler: WebSourceSyncScheduler | None = None


def get_web_source_sync_scheduler() -> WebSourceSyncScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = WebSourceSyncScheduler()
    return _scheduler


async def start_web_source_sync_scheduler() -> None:
    await get_web_source_sync_scheduler().start()


async def stop_web_source_sync_scheduler() -> None:
    await get_web_source_sync_scheduler().stop()


__all__ = [
    "WEB_SYNC_INTERVAL_HOURS",
    "WEB_SYNC_MAX_INTERVAL_HOURS",
    "WEB_SYNC_MIN_INTERVAL_HOURS",
    "WebSourceSyncScheduler",
    "get_web_source_sync_scheduler",
    "normalize_sync_interval",
    "start_web_source_sync_scheduler",
    "stop_web_source_sync_scheduler",
]
