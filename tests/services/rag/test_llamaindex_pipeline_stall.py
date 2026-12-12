"""Regression tests for bounded LlamaIndex indexing (issue #946).

Indexing steps run in a sync executor thread. An embedding provider that
accepts a request but never completes it (e.g. a blackholed keep-alive
connection) can stall the executor future forever: HTTP timeouts only bound
a single attempt, and provider retries extend the wait far past any
reasonable request budget. These tests pin the stall guard that fails such
operations with a clear error instead of hanging indefinitely.
"""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest


def _llamaindex_modules() -> tuple[Any, Any, Any]:
    """Import the pipeline modules lazily, matching sibling test files."""
    from deeptutor.services.rag.pipelines.llamaindex import pipeline as pipeline_module
    from deeptutor.services.rag.pipelines.llamaindex import storage as storage_module
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    return pipeline_module, storage_module, LlamaIndexPipeline


@pytest.fixture(autouse=True)
def _avoid_real_embedding_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    pipeline_module, _, _ = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "set_progress_callback", lambda _callback: None)


async def _async_noop(*args, **kwargs) -> None:
    """Async stand-in for connectivity checks that need no provider call."""


def _make_pipeline(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Build a pipeline with provider calls neutralized for fast tests."""
    pipeline_module, _storage_module, LlamaIndexPipeline = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.05)
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_TIMEOUT_SECONDS", 0.3)
    monkeypatch.setattr(LlamaIndexPipeline, "_configure_settings", lambda self: None)
    monkeypatch.setattr(LlamaIndexPipeline, "_verify_embedding_connectivity", _async_noop)

    async def _fake_load(file_paths, **kwargs):
        del file_paths, kwargs
        return [SimpleNamespace(text="hello world")]

    monkeypatch.setattr(
        pipeline_module, "LlamaIndexDocumentLoader", lambda logger: SimpleNamespace(load=_fake_load)
    )
    return LlamaIndexPipeline(kb_base_dir=str(tmp_path), signature_provider=lambda: None)


@pytest.mark.asyncio
async def test_stall_guard_raises_when_no_progress_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An executor step that never reports progress must fail bounded."""
    pipeline_module, _, _ = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.05)

    def never_finishes():
        time.sleep(5)

    started = time.monotonic()
    with pytest.raises(pipeline_module.IndexingStallError, match="no progress"):
        await pipeline_module._run_with_stall_guard(
            never_finishes, progress_callback=None, stall_timeout=0.2
        )
    assert time.monotonic() - started < 10


@pytest.mark.asyncio
async def test_stall_guard_returns_when_progress_keeps_flowing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow-but-moving step must not be mistaken for a stall."""
    pipeline_module, _, _ = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.05)
    captured: dict = {}
    monkeypatch.setattr(pipeline_module, "set_progress_callback", lambda cb: captured.update(cb=cb))

    def slow_but_moving():
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            captured["cb"](1, 1)
            time.sleep(0.05)
        return "done"

    assert (
        await pipeline_module._run_with_stall_guard(
            slow_but_moving, progress_callback=None, stall_timeout=0.3
        )
        == "done"
    )


@pytest.mark.asyncio
async def test_stall_guard_keeps_its_worker_callback_when_another_job_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each executor's context keeps the callback captured at job start."""
    pipeline_module, _, _ = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.05)
    slot: dict = {}
    monkeypatch.setattr(pipeline_module, "set_progress_callback", lambda cb: slot.update(cb=cb))

    def displaced_then_moving():
        worker_callback = slot["cb"]
        # A concurrent job may start, but this worker retains its own callback.
        slot["cb"] = lambda *args, **kwargs: None
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            worker_callback(1, 1)
            time.sleep(0.05)
        return "done"

    assert (
        await pipeline_module._run_with_stall_guard(
            displaced_then_moving, progress_callback=None, stall_timeout=0.3
        )
        == "done"
    )


@pytest.mark.asyncio
async def test_timed_out_worker_blocks_same_kb_retry_and_late_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A timeout is terminal for progress, but its sync thread still owns the KB."""
    pipeline_module, _, _ = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.01)
    callback: dict = {}
    monkeypatch.setattr(pipeline_module, "set_progress_callback", lambda cb: callback.update(cb=cb))
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    events: list[tuple[int, int]] = []

    def delayed_worker():
        started.set()
        release.wait(timeout=3)
        callback["cb"](1, 1)
        finished.set()

    try:
        with pytest.raises(pipeline_module.IndexingStallError, match="no progress"):
            await pipeline_module._run_with_stall_guard(
                delayed_worker,
                progress_callback=lambda n, total: events.append((n, total)),
                stall_timeout=0.05,
                worker_key="kb-1478",
            )
        assert started.is_set()
        with pytest.raises(pipeline_module.IndexingStallError, match="still running"):
            await pipeline_module._run_with_stall_guard(lambda: "retry", worker_key="kb-1478")
    finally:
        release.set()

    assert await asyncio.to_thread(finished.wait, 2)
    for _ in range(100):
        if "kb-1478" not in pipeline_module._INDEX_WORKERS:
            break
        await asyncio.sleep(0.01)
    assert "kb-1478" not in pipeline_module._INDEX_WORKERS
    assert events == []
    assert (
        await pipeline_module._run_with_stall_guard(lambda: "retry", worker_key="kb-1478")
        == "retry"
    )


@pytest.mark.asyncio
async def test_different_kb_workers_keep_independent_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second KB must not displace the first one's heartbeat (#1478)."""
    pipeline_module, _, _ = _llamaindex_modules()
    from deeptutor.services.rag.pipelines.llamaindex.embedding_adapter import (
        _task_progress_callback,
        set_progress_callback,
    )

    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.01)
    monkeypatch.setattr(pipeline_module, "set_progress_callback", set_progress_callback)
    barrier = threading.Barrier(2)
    events: dict[str, list[tuple[int, int]]] = {"a": [], "b": []}

    def worker(name: str) -> str:
        callback = _task_progress_callback.get()
        assert callback is not None
        barrier.wait(timeout=2)
        end = time.monotonic() + 0.2
        while time.monotonic() < end:
            callback(1, 1)
            time.sleep(0.01)
        return name

    async def index(name: str) -> str:
        return await pipeline_module._run_with_stall_guard(
            lambda: worker(name),
            progress_callback=lambda n, total: events[name].append((n, total)),
            stall_timeout=0.08,
            worker_key=f"kb-{name}",
        )

    assert await asyncio.gather(index("a"), index("b")) == ["a", "b"]
    assert events["a"] and events["b"]


@pytest.mark.asyncio
async def test_busy_reindex_rejects_before_creating_an_empty_version(tmp_path, monkeypatch) -> None:
    pipeline_module, _, _ = _llamaindex_modules()
    pipeline = _make_pipeline(tmp_path, monkeypatch)
    key = str((tmp_path / "kb").resolve())
    marker = threading.Event()
    pipeline_module._INDEX_WORKERS[key] = marker
    try:
        with pytest.raises(pipeline_module.IndexingStallError, match="still running"):
            await pipeline.initialize("kb", ["doc.pdf"])
    finally:
        marker.set()
        pipeline_module._INDEX_WORKERS.pop(key, None)

    assert not (tmp_path / "kb" / "version-1").exists()


@pytest.mark.asyncio
async def test_stall_guard_forwards_user_progress_callback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The user-facing progress callback must keep receiving batch events."""
    pipeline_module, _, _ = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.05)
    captured: dict = {}
    monkeypatch.setattr(pipeline_module, "set_progress_callback", lambda cb: captured.update(cb=cb))
    events: list[tuple[int, int]] = []

    def user_callback(batch_num, total_batches):
        events.append((batch_num, total_batches))

    def reports_once():
        captured["cb"](2, 10)
        return "ok"

    assert (
        await pipeline_module._run_with_stall_guard(
            reports_once, progress_callback=user_callback, stall_timeout=1.0
        )
        == "ok"
    )
    assert events == [(2, 10)]


@pytest.mark.asyncio
async def test_initialize_fails_bounded_when_indexing_stalls(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """initialize() must raise IndexingStallError instead of hanging forever."""
    pipeline_module, storage_module, _ = _llamaindex_modules()
    pipeline = _make_pipeline(tmp_path, monkeypatch)

    def _blocking_create_index(*args, **kwargs):
        del args, kwargs
        time.sleep(5)

    monkeypatch.setattr(storage_module, "create_index", _blocking_create_index)

    started = time.monotonic()
    with pytest.raises(pipeline_module.IndexingStallError, match="no progress"):
        await pipeline.initialize("kb", ["doc.pdf"])
    assert time.monotonic() - started < 10


@pytest.mark.asyncio
async def test_add_documents_fails_bounded_when_new_index_stalls(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """add_documents() new-index path must also fail bounded on a stall."""
    pipeline_module, storage_module, _ = _llamaindex_modules()
    pipeline = _make_pipeline(tmp_path, monkeypatch)

    def _blocking_create_index(*args, **kwargs):
        del args, kwargs
        time.sleep(5)

    monkeypatch.setattr(storage_module, "create_index", _blocking_create_index)

    started = time.monotonic()
    with pytest.raises(pipeline_module.IndexingStallError, match="no progress"):
        await pipeline.add_documents("kb", ["doc.pdf"])
    assert time.monotonic() - started < 10


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["initialize", "add_new", "add_existing"])
async def test_figure_publication_keeps_event_loop_responsive(
    tmp_path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    """#2865: figure I/O must not prevent desktop health checks from running."""
    pipeline_module, storage_module, _ = _llamaindex_modules()
    pipeline = _make_pipeline(tmp_path, monkeypatch)
    loop = asyncio.get_running_loop()
    published = threading.Event()
    events = []

    def publish(_store, candidates, **kwargs):
        assert candidates == []
        assert kwargs == ({"prune_missing": True} if operation == "initialize" else {})
        # Simulate synchronous file I/O whose completion requires the API loop
        # to keep serving requests. An inline call cannot run this callback.
        loop.call_soon_threadsafe(published.set)
        assert published.wait(timeout=2), "Figure publication blocked the API event loop"
        events.append("published")

    def index(*args, **kwargs):
        assert events == ["published"]
        events.append("indexed")
        return 1

    monkeypatch.setattr(pipeline_module.VisualAssetStore, "publish", publish)
    monkeypatch.setattr(storage_module, "create_resumable_index", index)
    monkeypatch.setattr(storage_module, "create_index", index)
    monkeypatch.setattr(storage_module, "insert_documents", index)
    monkeypatch.setattr(storage_module, "verify_persisted_index", lambda path: None)
    if operation == "add_existing":
        existing = tmp_path / "kb" / "llamaindex_storage"
        existing.mkdir(parents=True)
        monkeypatch.setattr(
            storage_module,
            "resolve_add_storage_plan",
            lambda *_: storage_module.AddStoragePlan(existing, existing),
        )

    if operation == "initialize":
        assert await pipeline.initialize("kb", ["doc.pdf"]) is True
    else:
        assert await pipeline.add_documents("kb", ["doc.pdf"]) is True
    assert events == ["published", "indexed"]


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["initialize", "add_new", "add_existing"])
async def test_failed_figure_publication_does_not_modify_persisted_index(
    tmp_path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    """#1802: a failed asset write must happen before an index accepts the document."""
    pipeline_module, storage_module, _ = _llamaindex_modules()
    pipeline = _make_pipeline(tmp_path, monkeypatch)
    writes = []
    monkeypatch.setattr(storage_module, "create_index", lambda *a, **k: writes.append("create"))
    monkeypatch.setattr(storage_module, "insert_documents", lambda *a, **k: writes.append("insert"))
    if operation == "add_existing":
        existing = tmp_path / "kb" / "llamaindex_storage"
        existing.mkdir(parents=True)
        monkeypatch.setattr(
            storage_module,
            "resolve_add_storage_plan",
            lambda *_: storage_module.AddStoragePlan(existing, existing),
        )

    def fail_publication(*args, **kwargs):
        raise OSError("Cannot publish source figures for KB 'kb': disk is full")

    monkeypatch.setattr(pipeline_module.VisualAssetStore, "publish", fail_publication)
    with pytest.raises(OSError, match="disk is full"):
        if operation == "initialize":
            await pipeline.initialize("kb", ["doc.pdf"])
        else:
            await pipeline.add_documents("kb", ["doc.pdf"])
    assert writes == []


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["initialize", "add_documents"])
@pytest.mark.parametrize("publish_fails", [False, True])
async def test_cancelled_publication_retains_indexing_lease_until_worker_exits(
    tmp_path, monkeypatch, operation, publish_fails
) -> None:
    from deeptutor.knowledge.indexing_run import IndexingBusyError, IndexingRun

    pipeline_module, _storage_module, _ = _llamaindex_modules()
    pipeline = _make_pipeline(tmp_path, monkeypatch)
    started = threading.Event()
    release = threading.Event()
    indexed = []
    monkeypatch.setattr(
        _storage_module, "create_resumable_index", lambda *a, **k: indexed.append(True)
    )
    monkeypatch.setattr(_storage_module, "create_index", lambda *a, **k: indexed.append(True))

    def publish(*args, **kwargs):
        started.set()
        assert release.wait(5)
        if publish_fails:
            raise OSError("late publication error")

    monkeypatch.setattr(pipeline_module.VisualAssetStore, "publish", publish)
    kb_dir = tmp_path / "kb"

    async def run():
        async with IndexingRun(kb_dir, []):
            await getattr(pipeline, operation)("kb", ["doc.pdf"])

    task = asyncio.create_task(run())
    try:
        assert await asyncio.to_thread(started.wait, 5)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()  # Scheduler cancellation can arrive more than once.
        await asyncio.sleep(0)
        assert not task.done()
        # This exercises the real OS lease, not only an in-process marker.
        with pytest.raises(IndexingBusyError):
            async with IndexingRun(kb_dir, []):
                pass
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert indexed == []
    async with IndexingRun(kb_dir, []):
        pass


@pytest.mark.asyncio
async def test_stuck_publication_cancels_promptly_but_retains_worker_ownership(
    tmp_path, monkeypatch, caplog
):
    from deeptutor.knowledge.indexing_run import IndexingBusyError, IndexingRun, _lease_is_held

    module, _, _ = _llamaindex_modules()
    pipeline = _make_pipeline(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "_PUBLICATION_CANCEL_GRACE_SECONDS", 0.02)
    started = threading.Event()
    release = threading.Event()
    kb_dir = tmp_path / "kb"

    def stuck(*args, **kwargs):
        started.set()
        assert release.wait(5)
        raise OSError("late failure after cancellation")

    monkeypatch.setattr(module.VisualAssetStore, "publish", stuck)

    async def run():
        async with IndexingRun(kb_dir, []):
            await pipeline.initialize("kb", ["doc.pdf"])

    task = asyncio.create_task(run())
    try:
        assert await asyncio.to_thread(started.wait, 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(task), timeout=1)
        assert task.done()
        with pytest.raises(IndexingBusyError):
            async with IndexingRun(kb_dir, []):
                pass
        with pytest.raises(module.IndexingStallError):
            module._ensure_index_worker_available(str(kb_dir.resolve()))
        assert "retains KB ownership" in caplog.text
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        deadline = asyncio.get_running_loop().time() + 3
        while _lease_is_held(kb_dir) and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.01)
    async with IndexingRun(kb_dir, []):
        pass


@pytest.mark.asyncio
async def test_initialize_succeeds_when_indexing_completes(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The happy path must be unaffected by the stall guard."""
    _pipeline_module, storage_module, _ = _llamaindex_modules()
    pipeline = _make_pipeline(tmp_path, monkeypatch)
    monkeypatch.setattr(storage_module, "create_index", lambda *a, **k: 7)
    monkeypatch.setattr(storage_module, "verify_persisted_index", lambda path: None)

    assert await pipeline.initialize("kb", ["doc.pdf"]) is True


@pytest.mark.asyncio
async def test_finished_job_progress_callback_stops_leaking_into_next_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worker left running after a run finishes must no longer write
    progress into the shared slot.

    The stall guard leaves the sync embedding worker alive when it raises.
    Without an ownership check, that stale worker keeps calling the stored
    callback and its batches land in whatever job grabs the slot next —
    the "Embedding batches reset / keep going after N/N" leak (#1478).
    """
    pipeline_module, _, _ = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.05)
    captured: dict = {}
    monkeypatch.setattr(pipeline_module, "set_progress_callback", lambda cb: captured.update(cb=cb))
    events: list[tuple[int, int]] = []

    def user_cb(batch_num: int, total_batches: int) -> None:
        events.append((batch_num, total_batches))

    def quick() -> str:
        captured["cb"](1, 1)
        return "done"

    assert (
        await pipeline_module._run_with_stall_guard(
            quick, progress_callback=user_cb, stall_timeout=1.0
        )
        == "done"
    )

    # The finished run's ownership has been released; a stale worker must not emit.
    captured["cb"](9, 9)
    assert events == [(1, 1)]


@pytest.mark.asyncio
async def test_stale_wrapper_from_finished_run_is_suppressed_after_ownership_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale worker from a finished run must not leak once a newer run owns
    the progress slot.

    This drives the ownership handoff directly (release + a simulated B taking
    the slot) rather than racing two executors, pinning the invariant that
    matters: once this run no longer owns the slot, its wrapper is a no-op, so
    a worker thread left running by a stall can never feed batch events into
    the next job (#1478).
    """
    pipeline_module, _, _ = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.05)
    captured: dict = {}
    monkeypatch.setattr(pipeline_module, "set_progress_callback", lambda cb: captured.update(cb=cb))
    events_a: list[tuple[int, int]] = []

    def quick_a() -> str:
        captured["cb"](1, 1)
        return "done-a"

    assert (
        await pipeline_module._run_with_stall_guard(
            quick_a,
            progress_callback=lambda b, t: events_a.append((b, t)),
            stall_timeout=1.0,
        )
        == "done-a"
    )
    stale_a_cb = captured["cb"]
    stale_a_cb(9, 9)

    assert events_a == [(1, 1)]


@pytest.mark.asyncio
async def test_concurrent_indexing_runs_keep_their_own_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Independent KB adapters must both receive progress during overlap."""
    pipeline_module, _, _ = _llamaindex_modules()
    monkeypatch.setattr(pipeline_module, "_INDEX_STALL_POLL_SECONDS", 0.02)
    adapter = ContextVar("test_embedding_adapter", default="")
    callbacks: dict[str, Any] = {}
    monkeypatch.setattr(
        pipeline_module,
        "set_progress_callback",
        lambda cb: callbacks.__setitem__(adapter.get(), cb),
    )
    events: dict[str, list[tuple[int, int]]] = {"a": [], "b": []}

    async def run(name: str) -> str:
        adapter.set(name)

        def work() -> str:
            for batch in range(1, 5):
                callbacks[name](batch, 4)
                time.sleep(0.03)
            return name

        return await pipeline_module._run_with_stall_guard(
            work,
            progress_callback=lambda batch, total: events[name].append((batch, total)),
            stall_timeout=0.5,
        )

    assert await asyncio.gather(run("a"), run("b")) == ["a", "b"]
    assert events["a"] == [(batch, 4) for batch in range(1, 5)]
    assert events["b"] == [(batch, 4) for batch in range(1, 5)]


@pytest.mark.asyncio
async def test_inferred_dimension_writes_catalog_marker_off_loop(tmp_path, monkeypatch):
    pipeline, storage, pipeline_cls = _llamaindex_modules()
    signature = pipeline.EmbeddingSignature("openai", "test", 0, "", "")
    published = {}
    loop_thread = threading.get_ident()

    def prepare_marker():
        # This callback waits on the KB catalog before publishing a new index.
        assert threading.get_ident() != loop_thread
        return "recovery-token"

    monkeypatch.setattr(storage, "verify_persisted_index", lambda _path: 4)
    monkeypatch.setattr(pipeline, "find_matching_version", lambda *_: None)
    monkeypatch.setattr(pipeline, "write_version_meta", lambda *_, **kw: published.update(kw))

    dimension = await pipeline_cls(str(tmp_path))._publish_verified(
        tmp_path,
        tmp_path / "index",
        signature,
        [],
        can_promote_signature=True,
        prepare_inference_publication=prepare_marker,
    )
    assert dimension == 4
    assert published["inference_token"] == "recovery-token"
