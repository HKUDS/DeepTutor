"""Core sync logic: pull Zotero PDF attachments into a KB's raw/ dir and index them."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from typing import Any

from deeptutor.knowledge.add_documents import DEFAULT_BASE_DIR, add_documents, remove_raw_document
from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.source_progress import report_source
from deeptutor.knowledge.staging import raw_staging_lock
from deeptutor.services.config.runtime_settings import (
    load_zotero_settings,
    may_use_saved_zotero_credentials,
)
from deeptutor.services.github_source.sync import redact_sync_error
from deeptutor.services.rag import provider_binding
from deeptutor.services.zotero_source.client import (
    MAX_PDF_BYTES,
    ZoteroAPIError,
    ZoteroAttachment,
    ZoteroClient,
    ZoteroFileTooLargeError,
)

logger = logging.getLogger(__name__)

SYNC_INTERVAL_HOURS = 24
MAX_FILES_PER_SYNC = 200
MAX_TOTAL_SYNC_BYTES = 250 * 1024 * 1024  # 250 MB per sync batch
DEFAULT_DOWNLOAD_CONCURRENCY = 4
_DOWNLOADABLE_LINK_MODES = frozenset({"imported_file", "imported_url", ""})
_UNSAFE_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_PDF_MAGIC = b"%PDF-"
# One bad attachment must not block the rest, but a dead connection should stop.
_MAX_CONSECUTIVE_FAILURES = 3
_STOP_STATUS_CODES = frozenset({401, 429})


@dataclass
class ZoteroSyncResult:
    ok: bool
    skipped: bool = False
    files_added: int = 0
    files_updated: int = 0
    files_removed: int = 0
    files_skipped: int = 0
    linked_files_skipped: int = 0
    truncated: bool = False
    warning: str = ""
    error: str = ""


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sanitize_stem(name: str, fallback: str) -> str:
    stem = Path(name).stem if name.lower().endswith(".pdf") else name
    stem = _UNSAFE_FILENAME_CHARS.sub("_", stem).strip(" ._-")
    stem = re.sub(r"\s+", " ", stem)
    if len(stem) > 80:
        stem = stem[:80].rstrip(" ._-")
    return stem or fallback


def _attachment_rel_path(source_id: str, attachment: ZoteroAttachment) -> str:
    label = attachment.parent_title or attachment.title or attachment.filename or attachment.key
    stem = _sanitize_stem(label, attachment.key)
    return f"zotero/{source_id}/{stem}_{attachment.key}.pdf"


def _contained_dest(raw_dir: Path, rel: str) -> Path | None:
    candidate = (raw_dir / rel).resolve()
    root = raw_dir.resolve()
    if candidate != root and root not in candidate.parents:
        logger.warning("Zotero sync: refusing path outside KB raw dir: %s", rel)
        return None
    return candidate


def _write_raw_sync(raw_dir: Path, rel: str, content: bytes) -> Path | None:
    with raw_staging_lock(raw_dir):
        dest = _contained_dest(raw_dir, rel)
        if dest is None:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return dest


def _record_sync_failure(
    kb_name: str, source: dict, base_dir: str, error: str, **progress: Any
) -> None:
    try:
        KnowledgeBaseManager(base_dir=base_dir).update_zotero_source_state(
            kb_name=kb_name,
            source_id=source["id"],
            last_sync_status="error",
            last_sync_error=error,
            **progress,
        )
    except Exception:
        logger.warning("Could not persist Zotero sync failure status for '%s'", kb_name)


def _record_sync_success(
    kb_name: str,
    source: dict,
    base_dir: str,
    *,
    version: int,
    files_synced: int | None = None,
    synced_files: dict[str, str] | None = None,
    synced_versions: dict[str, int] | None = None,
    truncated: bool | None = None,
    warning: str | None = None,
) -> None:
    fields: dict[str, Any] = {}
    if files_synced is not None:
        fields["files_synced"] = files_synced
    if synced_files is not None:
        fields["synced_files"] = synced_files
    if synced_versions is not None:
        fields["synced_versions"] = synced_versions
    if truncated is not None:
        fields["last_sync_truncated"] = truncated
        fields["last_sync_warning"] = warning or None
    KnowledgeBaseManager(base_dir=base_dir).update_zotero_source_state(
        kb_name=kb_name,
        source_id=source["id"],
        last_synced_version=version,
        last_synced_at=_utcnow_iso(),
        last_sync_status="success",
        last_sync_error=None,
        **fields,
    )


def resolve_zotero_credentials(source: dict[str, Any]) -> tuple[str, str, str]:
    """Resolve ``(library_type, library_id, api_key)`` from source + global settings.

    In multi-user mode, non-admin users must never fall back to the globally
    configured admin Zotero credentials.
    """
    saved = load_zotero_settings() if may_use_saved_zotero_credentials() else {}
    library_type = str(source.get("library_type") or "user").strip().lower()
    if library_type not in {"user", "group"}:
        library_type = "user"
    library_id = str(source.get("library_id") or "").strip()
    if not library_id and library_type == "user":
        library_id = str(saved.get("user_id") or "").strip()
    api_key = str(source.get("api_key") or "").strip() or str(saved.get("api_key") or "").strip()
    return library_type, library_id, api_key


async def _index_files(kb_name, file_paths, base_dir, *, accepted_indexing_snapshot=None):
    if not file_paths:
        return 0
    count = await add_documents(
        kb_name=kb_name,
        source_files=file_paths,
        base_dir=base_dir,
        allow_duplicates=False,
        **(
            {"accepted_indexing_snapshot": accepted_indexing_snapshot}
            if accepted_indexing_snapshot is not None
            else {}
        ),
    )
    return count or 0


async def _remove_old_file(kb_dir: Path, raw_dir: Path, rel: str) -> bool:
    target = _contained_dest(raw_dir, rel)
    if target is None or not target.exists():
        return False
    try:
        await asyncio.to_thread(remove_raw_document, kb_dir, target)
        return True
    except Exception as exc:
        logger.warning("Zotero sync: failed to remove %s: %s", rel, exc)
        return False


@dataclass
class _DownloadOutcome:
    content: bytes | None = None
    error: Exception | None = None


@asynccontextmanager
async def _client_session(client: Any) -> AsyncIterator[Any]:
    if isinstance(client, ZoteroClient):
        async with client:
            yield client
    else:
        yield client


async def _download_one_attachment(
    client: Any,
    library_type: str,
    library_id: str,
    att: ZoteroAttachment,
    *,
    api_key: str,
) -> _DownloadOutcome:
    try:
        content = await client.download_attachment_file(
            library_type,
            library_id,
            att.key,
            api_key=api_key,
            max_bytes=MAX_PDF_BYTES,
        )
    except Exception as exc:
        return _DownloadOutcome(error=exc)
    return _DownloadOutcome(content=content)


async def _fetch_attachment_wave(
    client: Any,
    library_type: str,
    library_id: str,
    wave: list[ZoteroAttachment],
    *,
    api_key: str,
) -> list[_DownloadOutcome | None]:
    if len(wave) == 1:
        return [
            await _download_one_attachment(
                client, library_type, library_id, wave[0], api_key=api_key
            )
        ]

    pending: dict[asyncio.Task[_DownloadOutcome], int] = {
        asyncio.create_task(
            _download_one_attachment(client, library_type, library_id, att, api_key=api_key)
        ): offset
        for offset, att in enumerate(wave)
    }
    cancelling: set[asyncio.Task[_DownloadOutcome]] = set()
    outcomes: list[_DownloadOutcome | None] = [None] * len(wave)
    stop_offset = len(wave)
    saved_cancel: asyncio.CancelledError | None = None

    try:
        while pending:
            done, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                offset = pending.pop(task, None)
                if offset is None:
                    continue
                if task.cancelled():
                    raise asyncio.CancelledError()
                exc = task.exception()
                if exc is not None:
                    if not isinstance(exc, Exception):
                        raise exc
                    outcome = _DownloadOutcome(error=exc)
                else:
                    outcome = task.result()

                if offset >= stop_offset:
                    continue

                outcomes[offset] = outcome
                err = outcome.error
                if isinstance(err, ZoteroAPIError) and err.status_code in _STOP_STATUS_CODES:
                    stop_offset = offset
                    for j in range(stop_offset + 1, len(wave)):
                        outcomes[j] = None
                    for other_task, other_offset in list(pending.items()):
                        if other_offset > stop_offset:
                            pending.pop(other_task)
                            cancelling.add(other_task)
                            other_task.cancel()
    except asyncio.CancelledError as exc:
        saved_cancel = exc
    finally:
        for task in list(pending):
            pending.pop(task)
            cancelling.add(task)
            task.cancel()

        if cancelling:
            all_cancelling = list(cancelling)
            cancelling.clear()
            gather_fut = asyncio.gather(*all_cancelling, return_exceptions=True)
            while not gather_fut.done():
                try:
                    await asyncio.shield(gather_fut)
                except asyncio.CancelledError as exc:
                    if saved_cancel is None:
                        saved_cancel = exc
            for task in all_cancelling:
                if task.done() and not task.cancelled():
                    _ = task.exception()

    if saved_cancel is not None:
        raise saved_cancel

    return outcomes


async def sync_source(
    kb_name: str,
    source: dict[str, Any],
    *,
    base_dir: str = DEFAULT_BASE_DIR,
    client: ZoteroClient | None = None,
) -> ZoteroSyncResult:
    accepted_indexing_snapshot = None
    if provider_binding.resolve_bound_provider(base_dir, kb_name) == "lightrag":
        from deeptutor.services.rag.pipelines.lightrag.indexing_policy import (
            bind_target,
            resolve_write_snapshot,
        )

        kb_dir = Path(base_dir) / kb_name
        try:
            accepted_indexing_snapshot = bind_target(
                resolve_write_snapshot(kb_dir, base_dir=str(base_dir), kb_name=kb_name), kb_dir
            )
        except Exception as exc:
            error = redact_sync_error(exc)
            await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
            return ZoteroSyncResult(ok=False, error=error)

    indexing_options = (
        {"accepted_indexing_snapshot": accepted_indexing_snapshot}
        if accepted_indexing_snapshot is not None
        else {}
    )

    library_type, library_id, api_key = resolve_zotero_credentials(source)
    if not library_id:
        error = "Zotero library ID is not configured. Set your Zotero User ID in Settings or provide a Library ID."
        await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
        return ZoteroSyncResult(ok=False, error=error)

    client = client or ZoteroClient()
    kb_dir = Path(base_dir) / kb_name
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    source_id = str(source["id"])
    collection_key = str(source.get("collection_key") or "").strip()
    old_version = int(source.get("last_synced_version") or 0)
    synced_files: dict[str, str] = dict(source.get("synced_files") or {})
    synced_versions: dict[str, int] = {
        str(k): int(v) for k, v in (source.get("synced_versions") or {}).items()
    }
    had_prior_truncation = bool(source.get("last_sync_truncated"))

    async with _client_session(client):
        try:
            latest_version = await client.get_library_version(
                library_type, library_id, api_key=api_key
            )
        except (ZoteroAPIError, ValueError) as exc:
            error = redact_sync_error(exc)
            await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
            return ZoteroSyncResult(ok=False, error=error)
        except Exception as exc:
            error = f"Failed to probe Zotero library version: {redact_sync_error(exc)}"
            await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
            return ZoteroSyncResult(ok=False, error=error)

        if (
            not had_prior_truncation
            and old_version > 0
            and latest_version > 0
            and old_version == latest_version
        ):
            await asyncio.to_thread(
                _record_sync_success, kb_name, source, base_dir, version=latest_version
            )
            return ZoteroSyncResult(ok=True, skipped=True)

        since_version = old_version if old_version > 0 else None
        try:
            attachments, fetched_version = await client.list_pdf_attachments(
                library_type,
                library_id,
                api_key=api_key,
                collection_key=collection_key,
                since_version=None if collection_key else since_version,
            )
            effective_version = max(latest_version, fetched_version)

            deleted_keys: list[str] = []
            if collection_key:
                # Collection sync receives the full active attachment set; prune any
                # locally synced PDF whose attachment was deleted or removed from the
                # collection.
                active_keys = {att.key for att in attachments}
                deleted_keys = [key for key in synced_files if key not in active_keys]
            elif since_version is not None:
                deleted_keys = await client.list_deleted_item_keys(
                    library_type,
                    library_id,
                    api_key=api_key,
                    since_version=since_version,
                )
        except (ZoteroAPIError, ValueError) as exc:
            error = redact_sync_error(exc)
            await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
            return ZoteroSyncResult(ok=False, error=error)
        except Exception as exc:
            error = redact_sync_error(exc)
            await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
            return ZoteroSyncResult(ok=False, error=error)

        def _is_already_synced(att: ZoteroAttachment) -> bool:
            if att.key not in synced_files:
                return False
            if att.key in synced_versions:
                return att.version <= synced_versions[att.key]
            if old_version > 0:
                return att.version <= old_version
            return True

        downloadable: list[ZoteroAttachment] = []
        linked_skipped = 0
        files_skipped = 0
        for att in attachments:
            if _is_already_synced(att):
                continue
            if att.link_mode not in _DOWNLOADABLE_LINK_MODES:
                linked_skipped += 1
                files_skipped += 1
                continue
            downloadable.append(att)

        warnings: list[str] = []
        truncated = False
        if len(downloadable) > MAX_FILES_PER_SYNC:
            overflow = len(downloadable) - MAX_FILES_PER_SYNC
            logger.warning(
                "Zotero sync: batch capped at %d PDFs for %s/%s (%d remaining for next sync).",
                MAX_FILES_PER_SYNC,
                library_type,
                library_id,
                overflow,
            )
            truncated = True
            warnings.append(
                f"Sync batch capped at {MAX_FILES_PER_SYNC} PDFs ({overflow} remaining). "
                "Run sync again to continue syncing the rest."
            )
            files_skipped += overflow
            downloadable = downloadable[:MAX_FILES_PER_SYNC]

        downloaded_paths: list[str] = []
        files_added = 0
        files_updated = 0
        total_bytes = 0
        failures = 0
        consecutive_failures = 0
        failure = ""
        report_source("download", 0, len(downloadable))

        effective_concurrency = max(1, int(DEFAULT_DOWNLOAD_CONCURRENCY))
        probed = False
        idx = 0
        stopped = False
        while idx < len(downloadable) and not stopped:
            if not probed or consecutive_failures > 0 or total_bytes >= MAX_TOTAL_SYNC_BYTES:
                wave_size = 1
            else:
                wave_size = min(effective_concurrency, len(downloadable) - idx)
            wave = downloadable[idx : idx + wave_size]
            outcomes = await _fetch_attachment_wave(
                client,
                library_type,
                library_id,
                wave,
                api_key=api_key,
            )
            for offset, att in enumerate(wave):
                item_idx = idx + offset
                outcome = outcomes[offset]
                outcomes[offset] = None
                if outcome is None:
                    continue
                if outcome.error is not None:
                    download_err = outcome.error
                    if isinstance(download_err, ZoteroFileTooLargeError):
                        logger.info("Zotero sync: skipping oversized PDF: %s", download_err)
                        files_skipped += 1
                        probed = True
                        continue
                    status_code = (
                        download_err.status_code if isinstance(download_err, ZoteroAPIError) else 0
                    )
                    if status_code == 404:
                        # Attachment metadata exists in Zotero, but the binary file was not
                        # uploaded to Zotero Cloud (e.g. WebDAV or disabled file sync).
                        logger.info("Zotero sync: PDF file missing on server for key '%s'", att.key)
                        linked_skipped += 1
                        files_skipped += 1
                        probed = True
                        continue
                    failure = redact_sync_error(download_err)
                    logger.warning("Zotero sync: could not download '%s': %s", att.key, failure)
                    consecutive_failures += 1
                    if (
                        status_code in _STOP_STATUS_CODES
                        or consecutive_failures >= _MAX_CONSECUTIVE_FAILURES
                    ):
                        failures += len(downloadable) - item_idx
                        stopped = True
                        break
                    failures += 1
                    continue

                content = outcome.content or b""
                probed = True
                consecutive_failures = 0
                if not content.lstrip().startswith(_PDF_MAGIC):
                    logger.info(
                        "Zotero sync: skipping non-PDF payload for attachment '%s'", att.key
                    )
                    files_skipped += 1
                    continue

                if total_bytes + len(content) > MAX_TOTAL_SYNC_BYTES:
                    remaining = len(downloadable) - item_idx
                    logger.warning(
                        "Zotero sync: batch download budget (%d bytes) reached for %s/%s "
                        "(%d remaining for next sync).",
                        MAX_TOTAL_SYNC_BYTES,
                        library_type,
                        library_id,
                        remaining,
                    )
                    truncated = True
                    warnings.append(
                        f"Sync batch reached the {MAX_TOTAL_SYNC_BYTES // (1024 * 1024)} MB download "
                        f"budget ({remaining} PDF(s) remaining). Run sync again to continue."
                    )
                    files_skipped += remaining
                    stopped = True
                    break

                rel = _attachment_rel_path(source_id, att)
                prev_rel = synced_files.get(att.key)
                if prev_rel and prev_rel != rel:
                    await _remove_old_file(kb_dir, raw_dir, prev_rel)

                dest = await asyncio.to_thread(_write_raw_sync, raw_dir, rel, content)
                if dest is not None:
                    total_bytes += len(content)
                    downloaded_paths.append(str(dest))
                    synced_files[att.key] = rel
                    synced_versions[att.key] = att.version
                    if prev_rel:
                        files_updated += 1
                    else:
                        files_added += 1
                report_source("download", len(downloaded_paths), len(downloadable))
            idx += len(wave)

    # Clean up deleted or removed-from-collection Zotero attachments.
    removed_count = 0
    for key in deleted_keys:
        rel = synced_files.pop(key, None)
        synced_versions.pop(key, None)
        if rel and await _remove_old_file(kb_dir, raw_dir, rel):
            removed_count += 1

    # First sync with zero downloadable PDFs (and nothing synced in earlier batches)
    # should report an actionable error.
    if since_version is None and not failures and not downloaded_paths and not synced_files:
        if linked_skipped > 0:
            error = (
                f"Found {linked_skipped} Zotero PDF attachment(s), but none could be downloaded "
                "from Zotero Cloud (they may be linked local files or stored on external WebDAV)."
            )
        else:
            error = "No PDF attachments were found in the selected Zotero library or collection."
        await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
        return ZoteroSyncResult(
            ok=False,
            files_skipped=files_skipped,
            linked_files_skipped=linked_skipped,
            error=error,
        )

    if downloaded_paths:
        try:
            await _index_files(kb_name, downloaded_paths, base_dir, **indexing_options)
        except Exception as exc:
            error = redact_sync_error(exc)
            await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
            return ZoteroSyncResult(ok=False, error=error)

    if failures:
        # Keep what arrived and leave the cursor alone, so that the next sync
        # only downloads what is still missing.
        error = f"{failures} PDF(s) could not be downloaded and will be retried: {failure}"
        await asyncio.to_thread(
            _record_sync_failure,
            kb_name,
            source,
            base_dir,
            error,
            files_synced=len(synced_files),
            synced_files=synced_files,
            synced_versions=synced_versions,
        )
        return ZoteroSyncResult(
            ok=False,
            files_added=files_added,
            files_updated=files_updated,
            files_removed=removed_count,
            files_skipped=files_skipped,
            linked_files_skipped=linked_skipped,
            truncated=truncated,
            error=error,
        )

    warning_text = " ".join(warnings)
    # Keep the previous cursor when truncated so subsequent syncs resume and pull
    # remaining items (already-synced entries are skipped via synced_files/synced_versions).
    next_version = old_version if truncated else effective_version
    await asyncio.to_thread(
        _record_sync_success,
        kb_name,
        source,
        base_dir,
        version=next_version,
        files_synced=len(synced_files),
        synced_files=synced_files,
        synced_versions=synced_versions,
        truncated=truncated,
        warning=warning_text or None,
    )
    return ZoteroSyncResult(
        ok=True,
        files_added=files_added,
        files_updated=files_updated,
        files_removed=removed_count,
        files_skipped=files_skipped,
        linked_files_skipped=linked_skipped,
        truncated=truncated,
        warning=warning_text,
    )
