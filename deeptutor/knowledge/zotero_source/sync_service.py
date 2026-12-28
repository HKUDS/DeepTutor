"""Background service that periodically syncs Zotero PDF sources into KBs."""

from __future__ import annotations

import logging
from pathlib import Path

from deeptutor.knowledge.zotero_source.sync import SYNC_INTERVAL_HOURS
from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.multi_user.paths import local_admin_user
from deeptutor.services.base_sync import BaseSourceSyncService, default_base_dir, is_stale
from deeptutor.services.github_source.sync import redact_sync_error

logger = logging.getLogger(__name__)


class ZoteroSourceSyncService(BaseSourceSyncService):
    """Periodically syncs all enabled Zotero sources."""

    def __init__(self, *, base_dir=None, client=None, check_interval_s=3600, owner=None):
        if owner is None and base_dir is not None:
            if Path(base_dir).resolve() != Path(default_base_dir()).resolve():
                raise ValueError("A custom Zotero sync base_dir requires an explicit owner.")
        super().__init__(base_dir=base_dir, check_interval_s=check_interval_s)
        self._client = client
        self._owner = owner or local_admin_user()

    @property
    def task_name(self) -> str:
        return "zotero-source-sync"

    async def _sync_one_cycle(self) -> None:
        from deeptutor.knowledge.manager import KnowledgeBaseManager
        from deeptutor.knowledge.zotero_source.sync import sync_source
        from deeptutor.services.web_source.ownership import SyncBusyError, SyncOwnership

        token = set_current_user(self._owner)
        try:
            base_dir = self.effective_base_dir
            manager = KnowledgeBaseManager(base_dir=base_dir)

            all_sources = manager.get_all_zotero_sources()
            for kb_name, source in all_sources:
                if not source.get("enabled", True):
                    continue
                if not is_stale(source, stale_hours=SYNC_INTERVAL_HOURS):
                    continue
                sid = source.get("id", "?")
                try:
                    async with SyncOwnership(Path(base_dir) / kb_name):
                        await sync_source(
                            kb_name=kb_name,
                            source=source,
                            base_dir=base_dir,
                            client=self._client,
                        )
                except SyncBusyError:
                    continue
                except Exception as exc:
                    manager.update_zotero_source_state(
                        kb_name=kb_name,
                        source_id=sid,
                        last_sync_status="error",
                        last_sync_error=redact_sync_error(exc),
                    )
        finally:
            reset_current_user(token)


_sync_service = None


def get_sync_service():
    global _sync_service
    if _sync_service is None:
        _sync_service = ZoteroSourceSyncService()
    return _sync_service
