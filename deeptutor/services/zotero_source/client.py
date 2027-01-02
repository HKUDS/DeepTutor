"""Minimal async Zotero Web API v3 client for KB PDF attachment syncing.

Uses only ``httpx`` (already a core project dependency). Supports both user
libraries (``/users/{id}``) and group libraries (``/groups/{id}``), optional
collection scoping, pagination, version-based incremental sync, deleted item
discovery, and bounded streaming PDF downloads.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

ZOTERO_API_BASE = "https://api.zotero.org"
DEFAULT_TIMEOUT_S = 30.0
PAGE_LIMIT = 100
MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB per PDF attachment
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_VALID_LIBRARY_TYPES = frozenset({"user", "group"})


@dataclass(frozen=True)
class ZoteroCollection:
    """One collection in a Zotero user or group library."""

    key: str
    name: str
    parent_key: str = ""


@dataclass(frozen=True)
class ZoteroAttachment:
    """One PDF attachment entry from Zotero."""

    key: str
    title: str
    filename: str
    content_type: str
    link_mode: str
    version: int = 0
    parent_key: str = ""
    parent_title: str = ""
    md5: str = ""


@dataclass
class ZoteroAPIError(Exception):
    """Raised when the Zotero API returns a non-2xx response or invalid payload."""

    status_code: int
    message: str

    def __str__(self) -> str:
        return f"Zotero API {self.status_code}: {self.message}"


@dataclass
class ZoteroFileTooLargeError(Exception):
    """Raised when a Zotero PDF attachment exceeds the download byte cap."""

    key: str
    size: int
    max_bytes: int

    def __str__(self) -> str:
        return f"Zotero attachment '{self.key}' exceeds size limit ({self.size} > {self.max_bytes} bytes)"


def _validate_library(library_type: str, library_id: str) -> tuple[str, str]:
    ltype = str(library_type or "user").strip().lower()
    if ltype not in _VALID_LIBRARY_TYPES:
        raise ValueError("Zotero library_type must be 'user' or 'group'.")
    lid = str(library_id or "").strip()
    if not lid or not _SAFE_ID_RE.fullmatch(lid):
        raise ValueError("Zotero library_id must be a non-empty URL-safe identifier.")
    return ltype, lid


def _validate_collection_key(collection_key: str) -> str:
    key = str(collection_key or "").strip()
    if key and not _SAFE_ID_RE.fullmatch(key):
        raise ValueError("Zotero collection_key must be a URL-safe identifier.")
    return key


def _library_prefix(library_type: str, library_id: str) -> str:
    ltype, lid = _validate_library(library_type, library_id)
    segment = "users" if ltype == "user" else "groups"
    return f"{ZOTERO_API_BASE}/{segment}/{lid}"


def _headers(api_key: str = "") -> dict[str, str]:
    headers = {
        "Zotero-API-Version": "3",
        "User-Agent": "DeepTutor/1.0 (+https://hkuds.dev/deeptutor)",
    }
    key = str(api_key or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _parse_version(headers: httpx.Headers) -> int:
    raw = headers.get("Last-Modified-Version") or headers.get("last-modified-version") or ""
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _is_pdf_attachment_data(data: dict[str, Any]) -> bool:
    if str(data.get("itemType") or "").strip().lower() != "attachment":
        return False
    content_type = str(data.get("contentType") or "").strip().lower()
    filename = str(data.get("filename") or "").strip().lower()
    return content_type == "application/pdf" or filename.endswith(".pdf")


def _attachment_from_item(
    item: dict[str, Any], parent_titles: dict[str, str]
) -> ZoteroAttachment | None:
    data = item.get("data")
    if not isinstance(data, dict) or not _is_pdf_attachment_data(data):
        return None
    key = str(data.get("key") or item.get("key") or "").strip()
    if not key:
        return None
    parent_key = str(data.get("parentItem") or "").strip()
    return ZoteroAttachment(
        key=key,
        title=str(data.get("title") or "").strip(),
        filename=str(data.get("filename") or "").strip(),
        content_type=str(data.get("contentType") or "").strip().lower(),
        link_mode=str(data.get("linkMode") or "").strip(),
        version=int(data.get("version") or item.get("version") or 0),
        parent_key=parent_key,
        parent_title=parent_titles.get(parent_key, ""),
        md5=str(data.get("md5") or "").strip(),
    )


class ZoteroClient:
    """Async client for Zotero Web API v3.

    Supports ``async with ZoteroClient(...) as client:`` to reuse a single
    underlying ``httpx.AsyncClient`` across requests in a sync session.
    An open session is intended for a single sync flow and should not be
    entered or exited concurrently across unrelated tasks.
    """

    def __init__(
        self,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        client_factory: Any = None,
    ) -> None:
        self._timeout_s = timeout_s
        self._client_factory = client_factory
        self._shared_cm: Any = None
        self._shared_client: Any = None
        self._session_depth: int = 0

    def _make_client(self) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory()
        return httpx.AsyncClient(timeout=self._timeout_s, follow_redirects=True)

    async def __aenter__(self) -> ZoteroClient:
        if self._session_depth == 0:
            cm = self._make_client()
            entered = await cm.__aenter__()
            self._shared_cm = cm
            self._shared_client = entered
        self._session_depth += 1
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        if self._session_depth <= 0:
            return False
        self._session_depth -= 1
        if self._session_depth == 0:
            cm = self._shared_cm
            self._shared_cm = None
            self._shared_client = None
            if cm is not None:
                await cm.__aexit__(exc_type, exc_val, exc_tb)
        return False

    @asynccontextmanager
    async def _acquire_http_client(self) -> AsyncIterator[Any]:
        if self._shared_client is not None:
            yield self._shared_client
            return
        async with self._make_client() as client:
            yield client

    async def _request_json(
        self,
        url: str,
        *,
        api_key: str = "",
        params: dict[str, Any] | None = None,
    ) -> tuple[Any, httpx.Headers]:
        async with self._acquire_http_client() as client:
            resp = await client.get(url, headers=_headers(api_key), params=params)
        backoff = resp.headers.get("Backoff") or resp.headers.get("Retry-After")
        if backoff and resp.status_code < 400:
            try:
                delay = min(float(backoff), 5.0)
                if delay > 0:
                    await asyncio.sleep(delay)
            except ValueError:
                pass
        if resp.status_code >= 400:
            msg = resp.text[:500].strip() or resp.reason_phrase or "Request failed"
            raise ZoteroAPIError(resp.status_code, msg)
        try:
            payload = resp.json()
        except ValueError as exc:
            raise ZoteroAPIError(resp.status_code, "Invalid JSON response from Zotero") from exc
        return payload, resp.headers

    async def _get_paginated(
        self,
        url: str,
        *,
        api_key: str = "",
        params: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        items: list[dict[str, Any]] = []
        start = 0
        latest_version = 0
        base_params = dict(params or {})

        while True:
            page_params = {**base_params, "limit": PAGE_LIMIT, "start": start}
            payload, headers = await self._request_json(url, api_key=api_key, params=page_params)
            if not isinstance(payload, list):
                raise ZoteroAPIError(502, "Unexpected non-list payload from Zotero")
            page_version = _parse_version(headers)
            if page_version > latest_version:
                latest_version = page_version
            dict_items = [row for row in payload if isinstance(row, dict)]
            items.extend(dict_items)

            total_header = headers.get("Total-Results") or headers.get("total-results")
            try:
                total_results = int(total_header) if total_header is not None else None
            except ValueError:
                total_results = None

            if not dict_items or len(dict_items) < PAGE_LIMIT:
                break
            start += len(dict_items)
            if total_results is not None and start >= total_results:
                break

        return items, latest_version

    async def get_library_version(
        self, library_type: str, library_id: str, *, api_key: str = ""
    ) -> int:
        prefix = _library_prefix(library_type, library_id)
        _, headers = await self._request_json(
            f"{prefix}/items",
            api_key=api_key,
            params={"limit": 1, "format": "versions"},
        )
        return _parse_version(headers)

    async def list_collections(
        self, library_type: str, library_id: str, *, api_key: str = ""
    ) -> list[ZoteroCollection]:
        prefix = _library_prefix(library_type, library_id)
        raw_items, _ = await self._get_paginated(
            f"{prefix}/collections",
            api_key=api_key,
            params={"format": "json"},
        )
        collections: list[ZoteroCollection] = []
        for item in raw_items:
            data = item.get("data")
            if not isinstance(data, dict):
                continue
            key = str(data.get("key") or item.get("key") or "").strip()
            name = str(data.get("name") or "").strip()
            if not key or not name:
                continue
            parent = data.get("parentCollection")
            parent_key = str(parent).strip() if isinstance(parent, str) else ""
            collections.append(ZoteroCollection(key=key, name=name, parent_key=parent_key))
        collections.sort(key=lambda c: c.name.lower())
        return collections

    async def list_pdf_attachments(
        self,
        library_type: str,
        library_id: str,
        *,
        api_key: str = "",
        collection_key: str = "",
        since_version: int | None = None,
    ) -> tuple[list[ZoteroAttachment], int]:
        prefix = _library_prefix(library_type, library_id)
        col_key = _validate_collection_key(collection_key)
        parent_titles: dict[str, str] = {}

        if col_key:
            # Fetch all items currently belonging to the collection so we capture
            # both direct attachments and parent item keys (Zotero child attachments
            # often do not inherit the parent's collection membership directly, and
            # adding an existing parent item to a collection does not bump its child
            # attachment's version). Returning the full active attachment set also
            # allows the caller to prune PDFs removed from the collection.
            col_items, col_version = await self._get_paginated(
                f"{prefix}/collections/{col_key}/items",
                api_key=api_key,
                params={"format": "json"},
            )
            allowed_parents: set[str] = set()
            direct_attachments: dict[str, ZoteroAttachment] = {}
            for item in col_items:
                data = item.get("data")
                if not isinstance(data, dict):
                    continue
                key = str(data.get("key") or item.get("key") or "").strip()
                item_type = str(data.get("itemType") or "").strip().lower()
                if item_type == "attachment":
                    att = _attachment_from_item(item, parent_titles)
                    if att is not None:
                        direct_attachments[att.key] = att
                elif key:
                    allowed_parents.add(key)
                    title = str(data.get("title") or "").strip()
                    if title:
                        parent_titles[key] = title

            merged: dict[str, ZoteroAttachment] = dict(direct_attachments)
            att_version = 0
            if allowed_parents:
                all_att_items, att_version = await self._get_paginated(
                    f"{prefix}/items",
                    api_key=api_key,
                    params={"format": "json", "itemType": "attachment"},
                )
                for item in all_att_items:
                    att = _attachment_from_item(item, parent_titles)
                    if att is not None and att.parent_key in allowed_parents:
                        merged[att.key] = att
            return list(merged.values()), max(col_version, att_version)

        # Whole library sync: fetch attachments (optionally incremental via ``since``).
        att_params: dict[str, Any] = {"format": "json", "itemType": "attachment"}
        if since_version is not None:
            att_params["since"] = since_version
        raw_items, latest_version = await self._get_paginated(
            f"{prefix}/items",
            api_key=api_key,
            params=att_params,
        )
        attachments: list[ZoteroAttachment] = []
        for item in raw_items:
            att = _attachment_from_item(item, parent_titles)
            if att is not None:
                attachments.append(att)
        return attachments, latest_version

    async def list_deleted_item_keys(
        self,
        library_type: str,
        library_id: str,
        *,
        api_key: str = "",
        since_version: int,
    ) -> list[str]:
        prefix = _library_prefix(library_type, library_id)
        payload, _ = await self._request_json(
            f"{prefix}/deleted",
            api_key=api_key,
            params={"since": since_version},
        )
        if not isinstance(payload, dict):
            return []
        deleted_items = payload.get("items")
        if not isinstance(deleted_items, list):
            return []
        return [str(k).strip() for k in deleted_items if str(k).strip()]

    async def download_attachment_file(
        self,
        library_type: str,
        library_id: str,
        item_key: str,
        *,
        api_key: str = "",
        max_bytes: int | None = MAX_PDF_BYTES,
    ) -> bytes:
        key = str(item_key or "").strip()
        if not key or not _SAFE_ID_RE.fullmatch(key):
            raise ValueError("Invalid Zotero attachment key.")
        prefix = _library_prefix(library_type, library_id)
        url = f"{prefix}/items/{key}/file"

        async with self._acquire_http_client() as client:
            async with client.stream("GET", url, headers=_headers(api_key)) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    msg = body.decode("utf-8", errors="replace")[:500].strip() or resp.reason_phrase
                    raise ZoteroAPIError(resp.status_code, str(msg))
                if max_bytes is not None:
                    content_length = resp.headers.get("content-length")
                    if content_length is not None:
                        try:
                            declared = int(content_length)
                        except ValueError:
                            declared = None
                        if declared is not None and declared > max_bytes:
                            raise ZoteroFileTooLargeError(key, declared, max_bytes)
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise ZoteroFileTooLargeError(key, total, max_bytes)
                    chunks.append(chunk)
                return b"".join(chunks)
