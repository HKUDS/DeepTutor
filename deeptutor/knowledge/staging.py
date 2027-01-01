#!/usr/bin/env python
"""Shared staging rule for putting source documents into a KB's ``raw/`` tree.

Both ways of filling a knowledge base — creating one from a docs directory, and
adding documents to an existing one — flatten sources to their basename, so two
documents that share a name want the same path. Only one place should answer
what happens then, or the two entry points drift apart: the incremental path
kept both files while the create path copied straight onto the taken name and
indexed only the last one, silently losing the rest (#2041).
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import itertools
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from typing import Callable, Container, Iterator

from deeptutor.utils.filenames import NAME_MAX_BYTES, fit_filename_bytes

# Engines that identify a document by its file name alone: LightRAG keys its
# documents and status rows by basename, PageIndex keys its manifest by it.
# For these, two KB files may not share a name, or the indexer sees one
# document twice and drops the other. Values mirror the provider ids in
# ``deeptutor.services.rag.factory``; tests keep the two in sync.
BASENAME_KEYED_PROVIDERS = frozenset({"lightrag", "pageindex", "pageindex-oss"})


# Per-KB resource locks live next to the KB folders, never inside one, so
# deleting and recreating a KB cannot swap the lock file underneath a holder.
# The name contains '#', which ``validate_knowledge_base_name`` rejects, so no
# knowledge base can own (and delete) this directory.
STAGING_LOCK_DIRNAME = ".staging-locks#"

_staging_locks: dict[str, threading.RLock] = {}
_staging_locks_guard = threading.Lock()
_staging_local = threading.local()


def _reset_staging_after_fork() -> None:
    global _staging_locks_guard, _staging_local
    _staging_locks.clear()
    _staging_locks_guard = threading.Lock()
    _staging_local = threading.local()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_staging_after_fork)


def raw_staging_lock(raw_dir: Path):
    """Serialize staging and rollback across threads and server processes."""
    return kb_file_lock(raw_dir.parent, str(raw_dir.resolve()))


@contextmanager
def kb_file_lock(kb_dir: Path, key: str) -> Iterator[None]:
    """Lock a stable resource key, re-entering only from its owning thread."""
    with _staging_locks_guard:
        lock = _staging_locks.setdefault(key, threading.RLock())
    with lock:
        held = getattr(_staging_local, "held", None)
        if held is None:
            held = _staging_local.held = {}
        if key in held:
            held[key] += 1
            try:
                yield
            finally:
                held[key] -= 1
            return
        lock_dir = kb_dir.parent / STAGING_LOCK_DIRNAME
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock_name = hashlib.sha256(os.fsencode(key)).hexdigest() + ".lock"
        with (lock_dir / lock_name).open("a+b") as handle:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0, 2)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                while True:
                    try:
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if exc.errno not in (11, 13, 36):
                            raise
                        time.sleep(0.05)
                held[key] = 1
                try:
                    yield
                finally:
                    del held[key]
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                held[key] = 1
                try:
                    yield
                finally:
                    del held[key]
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def basenames_in_kb(raw_dir: Path) -> set[str]:
    """Every file name stored anywhere under ``raw_dir``, folders ignored."""
    if not raw_dir.is_dir():
        return set()
    return {path.name for path in raw_dir.rglob("*") if path.is_file()}


def content_hash(file_path: Path) -> str:
    """SHA-256 of a file, streamed in blocks so large documents stay off memory."""
    sha256_hash = hashlib.sha256()
    with open(file_path, "rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            sha256_hash.update(block)
    return sha256_hash.hexdigest()


def sibling_path(dest_path: Path, index: int) -> Path:
    """The ``index``-th sibling name of *dest_path*: ``Slides (2).pdf``.

    The stem is trimmed before the `` (n)`` marker is added, never after, so a
    name already at the 255-byte limit still yields a distinct, storable
    sibling instead of one that fails with ``File name too long``.
    """
    suffix = dest_path.suffix
    marker = f" ({index})"
    budget = NAME_MAX_BYTES - len((marker + suffix).encode("utf-8"))
    stem = fit_filename_bytes(dest_path.stem, max_bytes=budget)
    return dest_path.with_name(f"{stem}{marker}{suffix}")


def non_colliding(dest_path: Path) -> Path:
    """A free sibling name for a *different* document that wants a taken one.

    Two files can legitimately share a name and hold different content — a
    docs tree with a README.md per folder is the ordinary case, and a book
    series saved with one ``full.md`` per volume is the same shape. Dropping
    the later one loses a document the user asked to index, silently.
    """
    if not dest_path.exists():
        return dest_path
    for index in itertools.count(2):
        candidate = sibling_path(dest_path, index)
        if not candidate.exists():
            return candidate
    raise AssertionError("unreachable")  # pragma: no cover


def _copy_new(source_path: Path, dest_path: Path) -> None:
    """Copy into a name that must not exist yet; leave nothing behind on failure.

    ``"xb"`` makes taking the name atomic, so a file another writer created
    after the caller's check is never overwritten (``FileExistsError``). The
    metadata copy is part of the copy: if it fails, the new file is removed
    too, so a rejected member never stays behind in the KB.
    """
    with open(source_path, "rb") as source:
        # Opening fails with FileExistsError when another writer holds the
        # name; that file is theirs, so nothing here may unlink it.
        sink = open(dest_path, "xb")
        try:
            with sink:
                shutil.copyfileobj(source, sink, 1 << 20)
            shutil.copystat(source_path, dest_path)
        except BaseException:
            dest_path.unlink(missing_ok=True)
            raise


def stage_source(
    source_path: Path,
    dest_path: Path,
    *,
    source_hash: str | None = None,
    taken_names: Container[str] | None = None,
    resolve_existing: Callable[[Path], Path] | None = None,
) -> tuple[Path, bool]:
    """Copy *source_path* to *dest_path* without replacing a different document.

    Returns the path the document actually landed on, and whether a copy was
    made. A name already holding the *same* content is reused rather than
    written twice; a name holding a different document is left alone and the
    newcomer takes a free sibling name, so both get indexed. A failed copy
    leaves no partial file behind.

    ``taken_names`` lists basenames already in use elsewhere in the KB. When
    given, a candidate whose basename is taken is skipped even though its own
    path is free, so the new file never shares a basename with another
    document (engines that key documents by basename need that). Identical
    content already at such a name is still reused by the usual same-path rule.
    ``resolve_existing`` looks up the stored spelling of each candidate without
    changing the validated name used to generate subsequent siblings.
    """
    current = source_hash
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    index = 1
    while True:
        staged = dest_path if index == 1 else sibling_path(dest_path, index)
        existing = resolve_existing(staged) if resolve_existing else staged
        if existing.exists():
            # Native aliases can have a parser-incompatible extension (e.g. .cſv).
            if existing.suffix.lower() == staged.suffix.lower():
                current = current or content_hash(source_path)
                if current == content_hash(existing):
                    return existing, False
            index += 1
            continue
        if taken_names is not None and staged.name in taken_names:
            index += 1
            continue
        try:
            _copy_new(source_path, staged)
        except FileExistsError:
            # Taken since the check: compare against it on the next pass. A
            # name that still does not "exist" (a dangling symlink) is skipped.
            if not staged.exists():
                index += 1
            continue
        return staged, True


__all__ = ["content_hash", "non_colliding", "sibling_path", "stage_source"]
