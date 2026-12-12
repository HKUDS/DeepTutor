"""Coordinate knowledge base catalog updates and deletions."""

import asyncio
from contextlib import ExitStack, contextmanager
import errno
from functools import wraps
from hashlib import sha256
import os
from os.path import normcase
from pathlib import Path
import sys
from threading import Lock, RLock

from deeptutor.services.config.catalog_lock import catalog_lock

# Resolve and reserve the name before another deletion can release it.
KB_DELETION_LOCK = RLock()


class KnowledgeBaseDeletionInProgress(Exception):
    """The name is reserved by a delete that has not finished cleaning up.

    Deliberately not a ``ValueError``. Several write routes translate
    ``ValueError`` into a *client* fault — 400 for a bad connect payload, 404
    for an unknown KB name. Inheriting it made this one condition surface as
    400, 404, 409 or 500 depending on which route the caller happened to hit,
    so a client could not retry on a single status. The HTTP layer maps this
    type to 409 in one place instead.
    """

    def __init__(self, name: str):
        super().__init__(f"Knowledge base '{name}' is already being deleted")


class KnowledgeBaseCatalog:
    def __init__(self, root: Path):
        self._root = root
        self.lock = RLock()
        self._deleting: dict[str, str] = {}

    @contextmanager
    def _deletion_lease(self, name: str, *, create: bool):
        """Try to own one name without waiting behind a storage cleanup.

        Keep the inode outside the removable KB. A lock, never the file's
        presence, denotes ownership, so a crashed worker cannot strand a name.
        Hash the catalog key since legacy connected names can contain slashes.
        """
        key = sha256(normcase(name).encode()).hexdigest()
        path = self._root / f".kb-delete-{key}.lock"
        if path.is_symlink():
            raise OSError("A deletion lock cannot be a symbolic link.")
        flags = os.O_RDWR | os.O_CREAT if create else os.O_RDONLY
        descriptor = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(descriptor, "r+b" if create else "rb") as handle:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    # Windows byte locks are exclusive even for probes. The
                    # catalog transaction serializes probes, and no caller
                    # needs to read or write the locked byte.
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    mode = fcntl.LOCK_EX if create else fcntl.LOCK_SH
                    fcntl.flock(handle.fileno(), mode | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise KnowledgeBaseDeletionInProgress(name) from exc
                raise
            yield  # Closing releases the byte lock on Windows and flock on POSIX.

    def is_deleting(self, name: str) -> bool:
        """Probe under the catalog transaction, on a worker in async routes."""
        if normcase(name) in self._deleting:
            return True
        try:
            with self._deletion_lease(name, create=False):
                return False
        except FileNotFoundError:
            return False
        except KnowledgeBaseDeletionInProgress:
            return True

    def deleting_names(self) -> set[str]:
        """Names under deletion, as registered (the spelling callers passed in).

        Callers use this for display, in particular to keep a KB listed while
        its folder is being removed. Do not compare it against a name you were
        handed: ``is_deleting`` is the folded comparison, this is the literal
        one.
        """
        with self.lock:
            return set(self._deleting.values())

    @contextmanager
    def reserve_deletion(self, name: str):
        key = normcase(name)
        with ExitStack() as leases:
            # Writers test this lease inside their catalog transactions. Only
            # admission needs that lock; unrelated writes can run during rmtree.
            with KB_DELETION_LOCK, self.lock, catalog_lock(self._root / "kb_config.json"):
                if key in self._deleting:
                    raise KnowledgeBaseDeletionInProgress(name)
                leases.enter_context(self._deletion_lease(name, create=True))
                self._deleting[key] = name
            try:
                yield
            finally:
                with KB_DELETION_LOCK, self.lock:
                    del self._deleting[key]


_catalogs: dict[Path, "KnowledgeBaseCatalog"] = {}
_catalogs_lock = Lock()


def kb_catalog(base_dir: Path) -> KnowledgeBaseCatalog:
    """The catalog coordinating one knowledge-base root.

    Kept in a plain dict, not a ``WeakValueDictionary``. Callers write
    ``with kb_catalog(path).lock:`` — the with-statement binds only the lock,
    so a weakly held catalog can be collected mid-block and the next caller
    then gets a fresh lock that excludes nobody. One entry per knowledge-base
    root, and those roots are bounded by the workspaces that exist, so
    holding them is not a leak.
    """
    key = base_dir.resolve()
    with _catalogs_lock:
        catalog = _catalogs.get(key)
        if catalog is None:
            catalog = KnowledgeBaseCatalog(key)
            _catalogs[key] = catalog
        return catalog


def serialize_catalog(method):
    """Keep one catalog read-modify-write together across manager instances."""

    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._catalog.lock:
            return method(self, *args, **kwargs)

    return locked


async def finish_catalog_write(write, *args):
    """Keep write ownership until the worker has finished, even on cancellation."""
    worker = asyncio.create_task(asyncio.to_thread(write, *args))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        while not worker.done():
            try:
                await asyncio.wait({worker})
            except asyncio.CancelledError:
                continue
        if not worker.cancelled():
            worker.exception()
        raise
