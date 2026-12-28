"""One read-modify-write boundary for a knowledge base's metadata.json."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
import json
import os
from pathlib import Path
from typing import Any

from deeptutor.knowledge.staging import kb_file_lock
from deeptutor.services.file_io import atomic_write_json


def metadata_update(kb_dir: Path) -> AbstractContextManager[None]:
    """Lock the KB's metadata independently of raw staging and the replaced inode."""
    directory = kb_dir.resolve()
    return kb_file_lock(directory, os.path.normcase(str(directory / "metadata.json")))


def read_metadata(path: Path, *, strict: bool = True) -> dict[str, Any]:
    """Only a missing file starts empty. Tolerant reads are for display only."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Expected a metadata object in {path}")
        return data
    except FileNotFoundError:
        if strict and path.is_symlink():
            raise
        return {}
    except (OSError, ValueError):
        if strict:
            raise
        return {}


@contextmanager
def edit_metadata(
    kb_dir: Path,
    *,
    lock: Callable[[Path], AbstractContextManager[None]] = metadata_update,
    write: Callable[[Path, dict[str, Any]], None] = atomic_write_json,
) -> Iterator[tuple[dict[str, Any], Callable[[], None]]]:
    """Publish the latest metadata on successful exit only if save() was requested.

    Keep the entire block synchronous and short. Async callers run it in a worker.
    """
    path = kb_dir / "metadata.json"
    with lock(kb_dir):
        metadata = read_metadata(path)
        changed = False

        def save() -> None:
            nonlocal changed
            changed = True

        yield metadata, save
        if changed:
            write(path, metadata)
