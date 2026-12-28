"""Zotero Web API v3 PDF source sync for Knowledge Bases."""

from deeptutor.knowledge.zotero_source.client import (
    ZoteroAPIError,
    ZoteroAttachment,
    ZoteroClient,
    ZoteroCollection,
    ZoteroFileTooLargeError,
)
from deeptutor.knowledge.zotero_source.sync import ZoteroSyncResult, sync_source
from deeptutor.knowledge.zotero_source.sync_service import (
    ZoteroSourceSyncService,
    get_sync_service,
)

__all__ = [
    "ZoteroAPIError",
    "ZoteroAttachment",
    "ZoteroClient",
    "ZoteroCollection",
    "ZoteroFileTooLargeError",
    "ZoteroSourceSyncService",
    "ZoteroSyncResult",
    "get_sync_service",
    "sync_source",
]
