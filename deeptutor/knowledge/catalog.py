"""Coordinate in-process knowledge base catalog updates and deletions."""

import asyncio
from contextlib import contextmanager
from functools import wraps
from os.path import normcase
from pathlib import Path
from threading import Lock, RLock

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
    def __init__(self):
        self.lock = RLock()
        self._deleting: dict[str, str] = {}

    def is_deleting(self, name: str) -> bool:
        """Whether ``name`` is currently reserved for a running delete.

        Deliberately lock-free. Async routes call this on the event loop, and
        waiting there for the lock would block every request behind whichever
        worker thread holds it — the stall this module exists to remove.

        Safety rests on the writes being single ``dict`` insert/delete under
        the lock, so a concurrent membership test sees the before or the after
        state, never a torn one, and it never iterates. That atomicity comes
        from the GIL on CPython and PyPy; free-threaded builds get it from the
        dict's per-object lock. ``deleting_names`` still takes the lock because
        it builds a snapshot rather than testing one key.
        """
        return normcase(name) in self._deleting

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
        with KB_DELETION_LOCK, self.lock:
            if key in self._deleting:
                raise KnowledgeBaseDeletionInProgress(name)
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
            catalog = KnowledgeBaseCatalog()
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
