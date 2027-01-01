"""Scan a linked folder without mistaking "could not look" for "nothing there".

``Path.rglob`` silently skips every directory it may not list, so a folder
blocked by file permissions or macOS privacy controls looks exactly like an
empty one. A sync must not report success on that basis.

Scans only read, and :func:`run_scan` keeps them off the event loop: a large
folder, a slow network drive or an unanswered macOS permission prompt can hold
one up for as long as it likes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from contextvars import copy_context
from datetime import datetime
import logging
import os
from pathlib import Path
import stat
import threading
from typing import Any, TypeVar

from deeptutor.utils.file_types import FileTypeRouter

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Scans allowed at once in this process, one per knowledge base. A stuck scan
# keeps its place until the operating system lets it go.
MAX_CONCURRENT_SCANS = 4

_scanning: set[str] = set()
_scanning_guard = threading.Lock()


class LinkedFolderUnavailableError(Exception):
    """A linked folder could not be scanned; the message says how to fix it."""


class LinkedFolderBusyError(LinkedFolderUnavailableError):
    """No scan was started because earlier ones are still running."""


def parser_upload_extensions(engine: str | None) -> set[str]:
    """Formats of the KB's own parser, or of the global one when it has none."""
    if engine:
        return FileTypeRouter.upload_extensions_for_engine(engine)
    return FileTypeRouter.accepted_upload_extensions()


def kb_append_parser(kb_dir: Path, kb_entry: dict) -> str | None:
    """Resolve the KB's pinned parser, if any, for both uploads and scans."""
    from deeptutor.services.rag.factory import normalize_provider_name
    from deeptutor.services.rag.pipelines.llamaindex.indexing_params import (
        SUPPORTED_PROVIDER,
        append_parse_engine,
    )

    provider = normalize_provider_name(kb_entry.get("rag_provider"))
    return append_parse_engine(kb_dir, kb_entry) if provider == SUPPORTED_PROVIDER else None


def scan_for_kb(kb_dir: Path, entry: dict | None, scan: Callable[..., T], *args: Any) -> T:
    """Use the same published parser as an incremental upload to this KB."""
    if entry is not None and (engine := kb_append_parser(kb_dir, entry)):
        return scan(*args, parse_engine=engine)
    return scan(*args)


async def run_scan(
    kb_dir: Path,
    scan: Callable[..., T],
    *args: Any,
    kb_entry: dict | None = None,
    retain: Callable[[], Callable[[], None]] | None = None,
) -> T:
    """Run a read-only ``scan`` for ``kb_dir`` on its own thread.

    A thread cannot be stopped, so cancelling the caller only discards the
    result. The scan keeps its place, and whatever ``retain`` holds (it returns
    the matching release), until it really ends. ``scan`` must not write: the
    caller applies the result after checking that it still holds.

    Threads are daemonic and outside the shared executor, so a stuck scan
    neither takes a worker from other requests nor blocks shutdown.
    """
    key = os.path.realpath(kb_dir)
    with _scanning_guard:
        if key in _scanning:
            raise LinkedFolderBusyError(
                "A folder of this knowledge base is still being scanned. "
                "Wait for it to finish, then try again."
            )
        if len(_scanning) >= MAX_CONCURRENT_SCANS:
            raise LinkedFolderBusyError(
                "Too many folders are being scanned right now. Try again in a moment."
            )
        _scanning.add(key)

    release: Callable[[], None] | None = None

    def finish() -> None:
        with _scanning_guard:
            _scanning.discard(key)
        if release is not None:
            release()

    outcome: Future[T] = Future()
    outcome.set_running_or_notify_cancel()
    context = copy_context()

    def work() -> None:
        try:
            result = context.run(scan_for_kb, kb_dir, kb_entry, scan, *args)
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller
            finish()
            outcome.set_exception(exc)
        else:
            finish()
            outcome.set_result(result)

    try:
        if retain is not None:
            release = retain()
        threading.Thread(target=work, name="linked-folder-scan", daemon=True).start()
    except BaseException:
        finish()
        raise
    return await asyncio.wrap_future(outcome)


def scan_link_target(folder_path: str, *, parse_engine: str | None = None) -> tuple[Path, int]:
    """Resolve a folder the user wants to link and count its supported files."""
    from deeptutor.services.rag.linked_kb import assert_path_allowed

    folder = assert_path_allowed(folder_path)
    return folder, len(scan_supported_files(folder, parse_engine=parse_engine))


def find_folder_changes(
    folder_path: str, synced_files: dict[str, str], *, parse_engine: str | None = None
) -> dict:
    """Compare a linked folder with the modification times of its last sync."""
    new_files = []
    modified_files = []

    from deeptutor.services.rag.linked_kb import assert_path_allowed

    try:
        folder = assert_path_allowed(folder_path)
    except ValueError as exc:
        message = str(exc)
        if message.startswith("Folder does not exist") or message.startswith("Not a directory"):
            raise LinkedFolderUnavailableError(message) from exc
        raise
    for file_path in scan_supported_files(folder, parse_engine=parse_engine):
        file_str = str(file_path)
        file_mtime = datetime.fromtimestamp(file_path.stat().st_mtime)

        if file_str in synced_files:
            # Check if modified since last sync
            try:
                if file_mtime > datetime.fromisoformat(synced_files[file_str]):
                    modified_files.append(file_str)
            except Exception:
                modified_files.append(file_str)
        else:
            # New file (not in synced files)
            new_files.append(file_str)

    return {
        "new_files": sorted(new_files),
        "modified_files": sorted(modified_files),
        "has_changes": len(new_files) > 0 or len(modified_files) > 0,
        "new_count": len(new_files),
        "modified_count": len(modified_files),
    }


def scan_supported_files(folder: Path, *, parse_engine: str | None = None) -> list[Path]:
    """List the supported files under ``folder``, or raise if it can't be read.

    Hidden subfolders are the exception: a volume root holds system folders such
    as ``.Trashes`` that nobody can list, so those are logged and skipped.
    """

    def on_error(error: OSError) -> None:
        path = Path(error.filename or folder)
        if path != folder and any(part.startswith(".") for part in path.relative_to(folder).parts):
            logger.warning("Skipped unreadable hidden folder '%s': %s", path, error)
            return
        raise _unavailable(path, error) from error

    # Resolve the parser once per scan. The discovery catalog also contains
    # formats exclusive to inactive engines. An empty set means sniff all.
    supported = parser_upload_extensions(parse_engine)
    files: list[Path] = []
    for dirpath, _dirnames, filenames in os.walk(folder, onerror=on_error):
        for filename in filenames:
            path = Path(dirpath, filename)
            if supported and FileTypeRouter.get_extension(path, supported) not in supported:
                continue
            try:
                mode = path.stat().st_mode
            except PermissionError as exc:
                raise _unavailable(path, exc) from exc
            except OSError:
                continue  # Broken link, or removed since it was listed.
            if stat.S_ISREG(mode):
                files.append(path)
    return sorted(files, key=lambda path: str(path).lower())


def _unavailable(path: Path, error: OSError) -> LinkedFolderUnavailableError:
    if isinstance(error, FileNotFoundError):
        return LinkedFolderUnavailableError(f"Folder does not exist: {path}")
    if isinstance(error, PermissionError):
        return LinkedFolderUnavailableError(
            f"DeepTutor does not have permission to read: {path}. "
            "Allow access and try again. On macOS, check System Settings > "
            "Privacy & Security > Files and Folders for the app that runs DeepTutor."
        )
    return LinkedFolderUnavailableError(f"Could not read: {path} ({error.strerror or error})")
