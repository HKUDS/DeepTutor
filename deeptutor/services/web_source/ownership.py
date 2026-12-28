"""Retain web-sync ownership until both its coroutine and deletion workers exit."""

from __future__ import annotations

import asyncio
from contextvars import copy_context
import errno
from hashlib import sha256
import os
from pathlib import Path
import threading


class SyncBusyError(RuntimeError):
    pass


class SyncOwnership:
    """One web sync per KB across processes, including cancelled removals.

    Crawling writes raw pages, so ownership starts before the crawl, not just
    before deletion. Nonblocking acquisition keeps retry responsive. The OS
    releases ownership on process exit; persistent lock files stay outside KBs.
    """

    def __init__(self, kb_dir: Path):
        self.kb_dir = kb_dir.resolve()
        self._mutex = threading.Lock()
        self._active = True
        self._workers = 0
        self._handle = None

    def _acquire(self):
        directory = self.kb_dir.parent / ".web-source-locks"
        if directory.is_symlink():
            raise OSError("Web-source lock directory cannot be a symbolic link")
        directory.mkdir(parents=True, exist_ok=True)
        key = sha256(os.path.normcase(str(self.kb_dir)).encode()).hexdigest()
        path = directory / f"{key}.lock"
        if path.is_symlink():
            raise OSError("Web-source lock cannot be a symbolic link")
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        handle = os.fdopen(descriptor, "r+b")
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise SyncBusyError(
                    "A previous sync or indexing worker still owns this knowledge base. "
                    "Wait for it to finish before retrying."
                ) from exc
            raise
        with self._mutex:
            # Cancellation may have closed the owner while acquisition ran.
            if self._active:
                self._handle = handle
            else:
                handle.close()

    async def __aenter__(self):
        return await self.acquire()

    async def acquire(self):
        try:
            await asyncio.to_thread(self._acquire)
        except BaseException:
            self.close()
            raise
        return self

    async def __aexit__(self, *_args):
        self.close()

    def _release_if_idle(self):
        if not self._active and not self._workers and self._handle is not None:
            self._handle.close()  # Closing releases flock/Windows byte locks.
            self._handle = None

    def close(self):
        with self._mutex:
            self._active = False
            self._release_if_idle()

    def retain(self):
        """Keep ownership past close() until the returned function is called once."""
        with self._mutex:
            if not self._active or self._handle is None:
                raise RuntimeError("Web sync no longer owns this knowledge base")
            self._workers += 1

        def release():
            with self._mutex:
                self._workers -= 1
                self._release_if_idle()

        return release

    async def remove(self, operation, *args):
        release = self.retain()

        def work():
            try:
                return operation(*args)
            finally:
                release()

        try:
            worker = asyncio.get_running_loop().run_in_executor(None, copy_context().run, work)
        except BaseException:
            release()
            raise
        worker.add_done_callback(lambda future: None if future.cancelled() else future.exception())
        # Wait without propagating cancellation or adding shield's late-error logger.
        await asyncio.wait({worker})
        return worker.result()
