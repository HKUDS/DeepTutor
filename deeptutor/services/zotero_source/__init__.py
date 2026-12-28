"""Zotero Web API v3 client and attachment types."""

from deeptutor.services.zotero_source.client import (
    ZoteroAPIError,
    ZoteroAttachment,
    ZoteroClient,
    ZoteroCollection,
    ZoteroFileTooLargeError,
)

__all__ = [
    "ZoteroAPIError",
    "ZoteroAttachment",
    "ZoteroClient",
    "ZoteroCollection",
    "ZoteroFileTooLargeError",
]
