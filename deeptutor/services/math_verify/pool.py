"""Lazy persistent subprocess worker pool with per-formula hard timeouts.

Uses ``sys.executable -m deeptutor.services.math_verify.worker`` over newline-
delimited JSON pipes rather than ``multiprocessing.spawn`` so it works reliably
inside Uvicorn, the CLI, pytest, and packaged desktop apps on macOS/Windows.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
import time
from typing import Any

from .cache import VerificationCache
from .models import RelationClaim, UndecidableReason, Verdict, VerifyItem

logger = logging.getLogger(__name__)

_WORKER_MODULE = "deeptutor.services.math_verify.worker"
DEFAULT_MAX_WORKERS = 2
DEFAULT_IDLE_TTL_SECONDS = 300.0


def _default_worker_limit() -> int:
    try:
        return max(1, int(os.environ.get("DEEPTUTOR_MATH_VERIFY_WORKERS", "2") or "2"))
    except ValueError:
        return DEFAULT_MAX_WORKERS


class _SubprocessWorker:
    """One live child interpreter speaking JSON lines over stdin/stdout."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self.last_used: float = time.monotonic()
        self._req_seq: int = 0

    @property
    def alive(self) -> bool:
        return self.process.returncode is None

    async def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.alive or self.process.stdin is None or self.process.stdout is None:
            raise RuntimeError("Math verify worker process is not alive")
        self._req_seq += 1
        req_id = self._req_seq
        frame = dict(payload, id=req_id)
        data = (json.dumps(frame, ensure_ascii=False) + "\n").encode("utf-8")
        self.process.stdin.write(data)
        await self.process.stdin.drain()
        raw_line = await self.process.stdout.readline()
        if not raw_line:
            raise RuntimeError("Math verify worker closed stdout unexpectedly")
        resp = json.loads(raw_line.decode("utf-8", errors="replace"))
        if not isinstance(resp, dict) or resp.get("id") != req_id:
            raise RuntimeError("Math verify worker returned out-of-sync frame")
        self.last_used = time.monotonic()
        return resp

    async def terminate(self) -> None:
        if self.process.returncode is not None:
            return
        with contextlib.suppress(Exception):
            if self.process.stdin is not None:
                self.process.stdin.close()
        with contextlib.suppress(ProcessLookupError, OSError):
            self.process.kill()
        with contextlib.suppress(Exception):
            await self.process.wait()


class MathVerifyWorkerPool:
    """Bounded async pool of isolated math verification worker processes."""

    def __init__(
        self,
        *,
        max_workers: int | None = None,
        idle_ttl_s: float = DEFAULT_IDLE_TTL_SECONDS,
        cache: VerificationCache | None = None,
        _worker_cmd: list[str] | None = None,
    ) -> None:
        self._max_workers = max(1, int(max_workers or _default_worker_limit()))
        self._idle_ttl_s = max(1.0, float(idle_ttl_s))
        self._cache = cache if cache is not None else VerificationCache()
        self._worker_cmd = (
            list(_worker_cmd)
            if _worker_cmd
            else [
                sys.executable,
                "-m",
                _WORKER_MODULE,
            ]
        )
        self._loop: asyncio.AbstractEventLoop | None = None
        self._semaphore: asyncio.Semaphore | None = None
        self._idle_workers: list[_SubprocessWorker] = []
        self._reaper_handle: asyncio.TimerHandle | None = None

    @property
    def cache(self) -> VerificationCache:
        return self._cache

    @property
    def idle_worker_count(self) -> int:
        return sum(1 for w in self._idle_workers if w.alive)

    def _ensure_loop_state(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._loop is not loop or self._semaphore is None:
            # Event loop changed (common across isolated pytest functions):
            # best-effort kill stale child processes from the retired loop.
            for stale in self._idle_workers:
                if stale.process.returncode is None:
                    with contextlib.suppress(Exception):
                        stale.process.kill()
            self._idle_workers.clear()
            if self._reaper_handle is not None:
                with contextlib.suppress(Exception):
                    self._reaper_handle.cancel()
                self._reaper_handle = None
            self._loop = loop
            self._semaphore = asyncio.Semaphore(self._max_workers)
        return self._semaphore

    def _schedule_idle_reaper(self) -> None:
        if self._loop is None or not self._idle_workers:
            return
        if self._reaper_handle is not None:
            self._reaper_handle.cancel()
        delay = min(self._idle_ttl_s, max(0.2, self._idle_ttl_s / 2.0))
        self._reaper_handle = self._loop.call_later(
            delay,
            lambda: asyncio.create_task(self.reap_idle_workers()),
        )

    async def reap_idle_workers(self) -> int:
        """Terminate idle workers past ``idle_ttl_s`` to reclaim SymPy memory."""

        now = time.monotonic()
        kept: list[_SubprocessWorker] = []
        expired: list[_SubprocessWorker] = []
        for worker in self._idle_workers:
            if not worker.alive:
                continue
            if now - worker.last_used >= self._idle_ttl_s:
                expired.append(worker)
            else:
                kept.append(worker)
        self._idle_workers = kept
        for worker in expired:
            await worker.terminate()
        if self._idle_workers:
            self._schedule_idle_reaper()
        else:
            self._reaper_handle = None
        return len(expired)

    async def _acquire_worker(self) -> _SubprocessWorker:
        await self.reap_idle_workers()
        while self._idle_workers:
            candidate = self._idle_workers.pop()
            if candidate.alive:
                return candidate
        proc = await asyncio.create_subprocess_exec(
            *self._worker_cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        return _SubprocessWorker(proc)

    def _release_worker(self, worker: _SubprocessWorker) -> None:
        if worker.alive:
            worker.last_used = time.monotonic()
            self._idle_workers.append(worker)
            self._schedule_idle_reaper()

    async def verify_claim(
        self,
        formula_key: str,
        claim: RelationClaim,
        *,
        timeout_s: float = 2.0,
    ) -> VerifyItem:
        """Verify ``claim`` inside an isolated worker with hard timeout protection."""

        if claim.precheck_undecidable is not None:
            return VerifyItem(
                formula_key=formula_key,
                tex=claim.raw_tex,
                relation_index=claim.relation_index,
                verdict=Verdict.UNDECIDABLE,
                reason=claim.precheck_undecidable.value,
                elapsed_ms=0,
            )

        cached = self._cache.get(formula_key, claim)
        if cached is not None:
            return cached

        sem = self._ensure_loop_state()
        t0 = time.perf_counter()
        async with sem:
            # Re-check cache after waiting on semaphore in case a sibling finished the same formula.
            cached = self._cache.get(formula_key, claim)
            if cached is not None:
                return cached

            try:
                worker = await self._acquire_worker()
            except Exception as exc:
                logger.warning("Failed to spawn math_verify worker: %s", exc)
                return VerifyItem(
                    formula_key=formula_key,
                    tex=claim.raw_tex,
                    relation_index=claim.relation_index,
                    verdict=Verdict.UNDECIDABLE,
                    reason=UndecidableReason.PARSE_FAILED.value,
                    elapsed_ms=int((time.perf_counter() - t0) * 1000),
                )

            payload = {
                "formula_key": formula_key,
                "relation_index": claim.relation_index,
                "lhs_tex": claim.lhs_tex,
                "op": claim.op,
                "rhs_tex": claim.rhs_tex,
                "raw_tex": claim.raw_tex,
                "has_condition_context": claim.has_condition_context,
                "is_continuation": claim.is_continuation,
                "precheck_undecidable": None,
            }

            try:
                resp = await asyncio.wait_for(
                    worker.request(payload),
                    timeout=max(0.05, float(timeout_s)),
                )
            except asyncio.TimeoutError:
                await worker.terminate()
                return VerifyItem(
                    formula_key=formula_key,
                    tex=claim.raw_tex,
                    relation_index=claim.relation_index,
                    verdict=Verdict.UNDECIDABLE,
                    reason=UndecidableReason.TIMEOUT.value,
                    elapsed_ms=int((time.perf_counter() - t0) * 1000),
                )
            except asyncio.CancelledError:
                await asyncio.shield(worker.terminate())
                raise
            except Exception as exc:
                logger.debug("Math verify worker crashed on %r: %s", claim.raw_tex, exc)
                await worker.terminate()
                return VerifyItem(
                    formula_key=formula_key,
                    tex=claim.raw_tex,
                    relation_index=claim.relation_index,
                    verdict=Verdict.UNDECIDABLE,
                    reason=UndecidableReason.PARSE_FAILED.value,
                    elapsed_ms=int((time.perf_counter() - t0) * 1000),
                )

            self._release_worker(worker)

            if resp.get("ok") and isinstance(resp.get("item"), dict):
                item = VerifyItem.from_dict(resp["item"])
                self._cache.put(claim, item)
                return item

            return VerifyItem(
                formula_key=formula_key,
                tex=claim.raw_tex,
                relation_index=claim.relation_index,
                verdict=Verdict.UNDECIDABLE,
                reason=UndecidableReason.PARSE_FAILED.value,
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
            )

    async def shutdown(self) -> None:
        """Terminate all idle worker processes immediately."""

        if self._reaper_handle is not None:
            with contextlib.suppress(Exception):
                self._reaper_handle.cancel()
            self._reaper_handle = None
        workers = list(self._idle_workers)
        self._idle_workers.clear()
        for worker in workers:
            await worker.terminate()
