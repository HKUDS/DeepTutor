"""Tests for GitHubClient session reuse and bounded concurrent sync downloads."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Any

import httpx
import pytest

from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.source_progress import SourceProgress, active_source
from deeptutor.knowledge.staging import raw_staging_lock
from deeptutor.services.github_source import sync as sync_module
from deeptutor.services.github_source.client import GitHubAPIError, GitHubClient


def _setup_kb(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    glob: str = "*",
    on_index: Any = None,
) -> tuple[KnowledgeBaseManager, list[str]]:
    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    (tmp_path / "kb").mkdir()
    manager.register_knowledge_base("kb")
    manager.add_github_source("kb", "owner/repo", branch="main", path="", glob=glob)
    monkeypatch.setattr(
        "deeptutor.services.rag.provider_binding.resolve_bound_provider",
        lambda base_dir, kb_name: "llamaindex",
    )
    indexed: list[str] = []

    async def record_index(kb_name: str, files: list[str], base_dir: str, **kwargs: Any) -> int:
        if on_index is not None:
            on_index(files)
        indexed.extend(files)
        return len(files)

    monkeypatch.setattr(sync_module, "_index_files", record_index)
    return manager, indexed


class _TrackingTransport(httpx.AsyncBaseTransport):
    """Async httpx transport delegating to an async handler coroutine."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._handler(request)


@pytest.mark.asyncio
async def test_500_files_full_sync_reuses_single_client_and_closes_before_indexing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    factory_calls = 0
    closed_before_index: list[bool] = []
    client_closed = False

    def on_index(_files: list[str]) -> None:
        closed_before_index.append(client_closed)

    manager, indexed = _setup_kb(tmp_path, monkeypatch, on_index=on_index)
    names = [f"docs/f{i:03d}.md" for i in range(500)]

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-500"})
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={"tree": [{"path": p, "type": "blob", "sha": p, "size": 12} for p in names]},
            )
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, content=f"# {request.url.path}\n".encode())
        raise AssertionError(f"Unexpected request: {request.url}")

    @asynccontextmanager
    async def tracked_factory() -> AsyncIterator[httpx.AsyncClient]:
        nonlocal factory_calls, client_closed
        factory_calls += 1
        client_closed = False
        events.append("enter")
        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http_client:
                yield http_client
        finally:
            client_closed = True
            events.append("exit")

    client = GitHubClient(client_factory=tracked_factory)
    source = manager.get_github_sources("kb")[0]

    result = await sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)

    assert result.ok is True
    assert result.files_added == 500
    assert factory_calls == 1
    assert closed_before_index == [True]
    assert events == ["enter", "exit"]
    raw_dir = tmp_path / "kb" / "raw"
    assert [Path(p).relative_to(raw_dir).as_posix() for p in indexed] == names


@pytest.mark.asyncio
async def test_500_pending_incremental_and_compare_fallback_reuse_single_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch)
    pending_names = [f"docs/p{i:03d}.md" for i in range(500)]
    source = manager.get_github_sources("kb")[0]
    manager.update_github_source_state(
        "kb",
        source["id"],
        last_synced_sha="sha-1",
        pending_paths=pending_names,
    )

    factory_calls = 0

    def respond_pending(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-1"})
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, content=b"# pending\n")
        raise AssertionError(f"Unexpected request: {request.url}")

    def make_factory(handler: Any):
        def factory() -> httpx.AsyncClient:
            nonlocal factory_calls
            factory_calls += 1
            return httpx.AsyncClient(transport=httpx.MockTransport(handler))

        return factory

    # True incremental path with 500 pending files (same SHA, no compare truncation).
    client = GitHubClient(client_factory=make_factory(respond_pending))
    res1 = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
    )
    assert res1.ok is True
    assert res1.files_added == 500
    assert factory_calls == 1
    assert len(indexed) == 500

    # Compare >= 300 fallback to full tree sync still reuses a single AsyncClient.
    factory_calls = 0
    compare_files = [
        {"filename": f"docs/c{i}.md", "status": "modified", "sha": str(i)} for i in range(300)
    ]

    def respond_fallback(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-2"})
        if "/compare/" in request.url.path:
            return httpx.Response(200, json={"files": compare_files})
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={"tree": [{"path": "docs/kept.md", "type": "blob", "sha": "1", "size": 10}]},
            )
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, content=b"# kept\n")
        raise AssertionError(f"Unexpected request: {request.url}")

    client2 = GitHubClient(client_factory=make_factory(respond_fallback))
    res2 = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client2
    )
    assert res2.ok is True
    assert res2.files_added == 1
    assert factory_calls == 1


@pytest.mark.asyncio
async def test_client_lifecycle_compat_reentry_custom_cm_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, _indexed = _setup_kb(tmp_path, monkeypatch)
    factory_calls = 0
    cm_exits = 0

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-1"})
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={"tree": [{"path": "a.md", "type": "blob", "sha": "1", "size": 5}]},
            )
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, content=b"hello")
        raise AssertionError(f"Unexpected request: {request.url}")

    class _NonSelfCM:
        """Context manager whose __aenter__ returns a distinct inner client."""

        def __init__(self) -> None:
            self._inner = httpx.AsyncClient(transport=httpx.MockTransport(respond))

        async def __aenter__(self) -> httpx.AsyncClient:
            return await self._inner.__aenter__()

        async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
            nonlocal cm_exits
            cm_exits += 1
            await self._inner.__aexit__(exc_type, exc_val, exc_tb)
            return False

    def factory() -> _NonSelfCM:
        nonlocal factory_calls
        factory_calls += 1
        return _NonSelfCM()

    client = GitHubClient(client_factory=factory)

    # Unentered direct download remains backwards-compatible.
    assert await client.download_file("owner/repo", "a.md", "sha-1") == b"hello"
    assert factory_calls == 1 and cm_exits == 1

    # Outer async with shares one client across two sequential sync_source calls.
    source = manager.get_github_sources("kb")[0]
    async with client:
        r1 = await sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)
        r2 = await sync_module.sync_source(
            "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
        )
    assert r1.ok is True and r2.ok is True and r2.skipped is True
    assert factory_calls == 2 and cm_exits == 2

    # Non-GitHubClient custom fake CM must not be entered automatically.
    class _FakeNonReentrantClient:
        entered = False

        async def __aenter__(self) -> Any:
            self.entered = True
            raise AssertionError("_client_session must not enter non-GitHubClient objects")

        async def __aexit__(self, *args: Any) -> None:
            raise AssertionError("_client_session must not exit non-GitHubClient objects")

        async def get_latest_commit_sha(self, repo: str, branch: str) -> str:
            return "sha-1"

    fake = _FakeNonReentrantClient()
    r3 = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=fake
    )
    assert r3.ok is True and r3.skipped is True and fake.entered is False

    # Failed __aenter__ does not corrupt state; subsequent entry succeeds.
    attempts = 0

    @asynccontextmanager
    async def flaky_enter() -> AsyncIterator[httpx.AsyncClient]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("boom on enter")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as hc:
            yield hc

    flaky_client = GitHubClient(client_factory=flaky_enter)
    with pytest.raises(RuntimeError, match="boom on enter"):
        async with flaky_client:
            pass
    async with flaky_client:
        assert await flaky_client.download_file("owner/repo", "a.md", "sha-1") == b"hello"

    # Failed __aexit__ fails sync_source before persisting success state.
    @asynccontextmanager
    async def failing_exit() -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as hc:
            yield hc
        raise RuntimeError("close failure")

    manager.update_github_source_state(
        "kb", source["id"], last_synced_sha="", last_sync_status="idle"
    )
    res_close_err = await sync_module.sync_source(
        "kb",
        manager.get_github_sources("kb")[0],
        base_dir=str(tmp_path),
        client=GitHubClient(client_factory=failing_exit),
    )
    assert res_close_err.ok is False
    assert "close failure" in res_close_err.error
    saved = manager.get_github_sources("kb")[0]
    assert saved["last_sync_status"] == "error"
    assert not saved.get("last_synced_sha")


@pytest.mark.asyncio
async def test_download_concurrency_reaches_and_never_exceeds_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch)
    limit = sync_module.DEFAULT_DOWNLOAD_CONCURRENCY
    names = [f"docs/f{i:02d}.md" for i in range(32)]

    in_flight = 0
    peak = 0
    reached_limit = asyncio.Event()
    release_first_wave = asyncio.Event()

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-1"})
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={"tree": [{"path": p, "type": "blob", "sha": p, "size": 10} for p in names]},
            )
        if request.url.host == "raw.githubusercontent.com":
            in_flight += 1
            peak = max(peak, in_flight)
            try:
                if in_flight >= limit:
                    reached_limit.set()
                if not release_first_wave.is_set():
                    async with asyncio.timeout(5.0):
                        await release_first_wave.wait()
                else:
                    await asyncio.sleep(0)
                return httpx.Response(200, content=f"# {request.url.path}\n".encode())
            finally:
                in_flight -= 1
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle))
    )
    source = manager.get_github_sources("kb")[0]

    sync_task = asyncio.create_task(
        sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)
    )
    try:
        async with asyncio.timeout(5.0):
            await reached_limit.wait()
    except TimeoutError as exc:
        sync_task.cancel()
        raise AssertionError(
            f"Expected {limit} concurrent downloads, observed peak={peak}"
        ) from exc

    release_first_wave.set()
    result = await sync_task

    assert result.ok is True
    assert result.files_added == 32
    assert peak == limit
    raw_dir = tmp_path / "kb" / "raw"
    assert [Path(p).relative_to(raw_dir).as_posix() for p in indexed] == names

    # Concurrency=1 matches serial behavior identically.
    monkeypatch.setattr(sync_module, "DEFAULT_DOWNLOAD_CONCURRENCY", 1)
    indexed.clear()
    peak = 0
    manager.update_github_source_state("kb", source["id"], last_synced_sha="")
    res_serial = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
    )
    assert res_serial.ok is True
    assert peak == 1
    assert [Path(p).relative_to(raw_dir).as_posix() for p in indexed] == names


@pytest.mark.asyncio
async def test_payload_reservation_caps_large_documents_and_bounds_error_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, _indexed = _setup_kb(tmp_path, monkeypatch)
    # 8 unknown-size PDFs (each has MAX_DOCUMENT_FILE_BYTES = 20 MiB); 32 MiB cap allows only 1 in-flight.
    pdf_names = [f"papers/p{i}.pdf" for i in range(8)]
    source = manager.get_github_sources("kb")[0]
    manager.update_github_source_state("kb", source["id"], last_synced_sha="sha-1")

    in_flight = 0
    peak = 0

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-2"})
        if "/compare/" in request.url.path:
            return httpx.Response(
                200,
                json={"files": [{"filename": p, "status": "added", "sha": p} for p in pdf_names]},
            )
        if request.url.host == "raw.githubusercontent.com":
            in_flight += 1
            peak = max(peak, in_flight)
            try:
                await asyncio.sleep(0)
                return httpx.Response(200, content=b"%PDF-1.7\nbody")
            finally:
                in_flight -= 1
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle))
    )
    res = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
    )
    assert res.ok is True
    assert res.files_added == 8
    assert peak == 1

    # Non-2xx streamed response with huge body stops reading once error cap is reached.
    chunks_yielded = 0

    class _HugeErrorStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            nonlocal chunks_yielded
            for _ in range(100):
                chunks_yielded += 1
                yield b"E" * 1024

    async def handle_err(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, stream=_HugeErrorStream())

    err_client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle_err))
    )
    with pytest.raises(GitHubAPIError) as exc_info:
        await err_client.download_file("owner/repo", "docs/a.md", "main")
    assert exc_info.value.status_code == 500
    assert len(exc_info.value.message) == 500
    assert chunks_yielded <= 4


@pytest.mark.asyncio
async def test_byte_budget_out_of_order_zero_byte_and_double_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch)
    monkeypatch.setattr(sync_module, "MAX_FILES_PER_SYNC", 3)
    monkeypatch.setattr(sync_module, "MAX_TOTAL_SYNC_BYTES", 10)
    names = ["a.md", "b.md", "c.md", "d.md", "e.md"]
    payloads = {
        "a.md": b"1234567890",  # exact budget = 10 bytes
        "b.md": b"",  # 0-byte file still fits when committed_bytes == budget
        "c.md": b"123456",  # pushes over 10 -> budget overflow: ["c.md"], count overflow: ["d.md", "e.md"]
        "d.md": b"12345",
        "e.md": b"12345",
    }

    # Release c.md and b.md before a.md inside the first window to verify out-of-order commit determinism.
    first_round_a_gate = asyncio.Event()
    round_num = 0
    seen_c_first_round = False
    requests_per_round: list[list[str]] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal seen_c_first_round
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-1"})
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {"path": p, "type": "blob", "sha": p, "size": len(payloads[p])}
                        for p in names
                    ]
                },
            )
        if request.url.host == "raw.githubusercontent.com":
            fname = request.url.path.rsplit("/", 1)[-1]
            requests_per_round[-1].append(fname)
            if round_num == 1 and fname == "c.md":
                seen_c_first_round = True
                first_round_a_gate.set()
            elif round_num == 1 and fname == "a.md":
                async with asyncio.timeout(5.0):
                    await first_round_a_gate.wait()
            return httpx.Response(200, content=payloads[fname])
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle))
    )

    # Round 1: full sync with double truncation (count cap 3 + byte cap 10).
    round_num = 1
    requests_per_round.append([])
    r1 = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
    )
    assert seen_c_first_round is True
    assert r1.ok is True
    assert r1.truncated is True
    assert r1.files_added == 2  # a.md (10B) + b.md (0B)
    assert r1.files_skipped == 3  # 1 budget overflow (c.md) + 2 file-count overflow (d.md, e.md)
    assert r1.pending == ["c.md", "d.md", "e.md"]

    # Round 2: incremental continuation from pending -> c.md (6B) commits, d.md (5B) crosses 10 -> pending ["d.md", "e.md"].
    round_num = 2
    requests_per_round.append([])
    r2 = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
    )
    assert r2.ok is True
    assert r2.truncated is True
    assert r2.files_added == 1
    assert r2.pending == ["d.md", "e.md"]
    assert "a.md" not in requests_per_round[1] and "b.md" not in requests_per_round[1]

    # Round 3: d.md (5B) + e.md (5B) == 10B exact budget -> no truncation, pending cleared.
    round_num = 3
    requests_per_round.append([])
    r3 = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
    )
    assert r3.ok is True
    assert r3.truncated is False
    assert r3.files_added == 2
    assert r3.pending == []
    assert [Path(p).name for p in indexed] == names


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [404, 429])
async def test_prefetch_error_after_budget_cutoff_preserves_serial_truncation_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status_code: int
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch)
    monkeypatch.setattr(sync_module, "DEFAULT_DOWNLOAD_CONCURRENCY", 3)
    monkeypatch.setattr(sync_module, "MAX_TOTAL_SYNC_BYTES", 10)
    names = ["a.md", "b.md", "c.md", "d.md", "e.md"]
    source = manager.get_github_sources("kb")[0]
    manager.update_github_source_state("kb", source["id"], last_synced_sha="sha-1")

    error_returned = asyncio.Event()
    requested: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-2"})
        if "/compare/" in request.url.path:
            return httpx.Response(
                200,
                json={"files": [{"filename": n, "status": "added", "sha": n} for n in names]},
            )
        if request.url.host == "raw.githubusercontent.com":
            fname = request.url.path.rsplit("/", 1)[-1]
            requested.append(fname)
            if fname == "c.md":
                error_returned.set()
                return httpx.Response(status_code, content=b"error")
            async with asyncio.timeout(5.0):
                await error_returned.wait()
            return httpx.Response(
                200, content=b"123456"
            )  # 6 bytes each -> a.md ok, b.md exceeds 10
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle))
    )
    res = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
    )

    assert res.ok is True
    assert res.truncated is True
    assert res.files_added == 1
    assert res.pending == ["b.md", "c.md", "d.md", "e.md"]
    assert [Path(p).name for p in indexed] == ["a.md"]
    assert "d.md" not in requested and "e.md" not in requested


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [401, 403, 429])
async def test_auth_and_rate_limit_errors_stop_dispatch_and_cancel_following(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status_code: int
) -> None:
    manager, _indexed = _setup_kb(tmp_path, monkeypatch)
    limit = sync_module.DEFAULT_DOWNLOAD_CONCURRENCY
    names = [f"docs/f{i:02d}.md" for i in range(50)]

    entered = 0
    all_window_entered = asyncio.Event()
    cancelled_following: list[str] = []
    requested: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal entered
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-1"})
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={"tree": [{"path": p, "type": "blob", "sha": p, "size": 10} for p in names]},
            )
        if request.url.host == "raw.githubusercontent.com":
            fname = request.url.path.rsplit("/", 1)[-1]
            requested.append(fname)
            entered += 1
            if entered >= limit:
                all_window_entered.set()
            async with asyncio.timeout(5.0):
                await all_window_entered.wait()
            if fname == "f00.md":
                return httpx.Response(status_code, content=b"rate limited or denied")
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled_following.append(fname)
                raise
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle))
    )
    source = manager.get_github_sources("kb")[0]

    res = await sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)

    assert res.ok is False
    assert str(status_code) in res.error
    assert len(requested) == limit
    assert len(cancelled_following) == limit - 1
    saved = manager.get_github_sources("kb")[0]
    assert saved["last_sync_status"] == "error"
    assert not saved.get("last_synced_sha")


@pytest.mark.asyncio
async def test_partial_skips_mid_failure_preservation_unsafe_paths_and_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch)
    raw_dir = tmp_path / "kb" / "raw"

    # (a) Concurrent skips (streamed FileTooLargeError without Content-Length, binary text, unsafe path)
    #     preserve all other succeeded files in deterministic order.
    class _ChunkedOversizedStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"a" * 600
            yield b"b" * 600

    monkeypatch.setattr(sync_module, "MAX_TEXT_FILE_BYTES", 1024)
    entries = [
        "good0.md",
        "too_big.md",
        "binary.md",
        "../escape.md",
        "good1.md",
        "good2.md",
    ]

    async def handle_skips(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-1"})
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={"tree": [{"path": p, "type": "blob", "sha": p} for p in entries]},
            )
        if request.url.host == "raw.githubusercontent.com":
            fname = request.url.path.rsplit("/", 1)[-1]
            if fname == "too_big.md":
                return httpx.Response(200, stream=_ChunkedOversizedStream())
            if fname == "binary.md":
                return httpx.Response(200, content=b"abc\x00def")
            return httpx.Response(200, content=f"# {fname}\n".encode())
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle_skips))
    )
    res = await sync_module.sync_source(
        "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
    )
    assert res.ok is True
    assert res.files_added == 3
    assert res.files_skipped == 3
    assert [Path(p).name for p in indexed] == ["good0.md", "good1.md", "good2.md"]

    # (b) Mid-sync failure after first 3 files are written preserves those 3 files on disk.
    raw_dir_b = tmp_path / "kb_b" / "raw"
    raw_dir_b.mkdir(parents=True)
    written_count = 0
    three_written = asyncio.Event()
    loop = asyncio.get_running_loop()
    orig_write = sync_module._write_raw_sync

    def spy_write(rd: Path, rel: str, content: bytes) -> Path | None:
        nonlocal written_count
        dest = orig_write(rd, rel, content)
        if rd == raw_dir_b:
            written_count += 1
            if written_count >= 3:
                loop.call_soon_threadsafe(three_written.set)
        return dest

    monkeypatch.setattr(sync_module, "_write_raw_sync", spy_write)
    names_b = [f"f{i}.md" for i in range(6)]

    async def handle_mid_err(request: httpx.Request) -> httpx.Response:
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={"tree": [{"path": p, "type": "blob", "sha": p} for p in names_b]},
            )
        if request.url.host == "raw.githubusercontent.com":
            fname = request.url.path.rsplit("/", 1)[-1]
            if fname == "f3.md":
                async with asyncio.timeout(5.0):
                    await three_written.wait()
                return httpx.Response(500, content=b"server error")
            return httpx.Response(200, content=f"# {fname}\n".encode())
        raise AssertionError(f"Unexpected request: {request.url}")

    client_b = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle_mid_err))
    )
    with pytest.raises(GitHubAPIError) as err_mid:
        await sync_module._full_sync(
            client_b, "kb_b", raw_dir_b, "owner/repo", "main", "", "*.md", "sha-2", str(tmp_path)
        )
    assert err_mid.value.status_code == 500
    for i in range(3):
        assert (raw_dir_b / f"f{i}.md").read_bytes() == f"# f{i}.md\n".encode()
    monkeypatch.setattr(sync_module, "_write_raw_sync", orig_write)

    # (c) All-unsafe paths do not trigger empty asyncio.wait() or deadlock.
    raw_dir_c = tmp_path / "kb_c" / "raw"
    raw_dir_c.mkdir(parents=True)

    @dataclass
    class _E:
        path: str

    class _UnsafeClient:
        async def get_tree(self, *args: Any, **kwargs: Any) -> list[_E]:
            return [_E("../a.md"), _E("../../b.md")]

        async def compare_commits(self, *args: Any, **kwargs: Any) -> list[Any]:
            from deeptutor.services.github_source.client import FileChange

            return [FileChange("../a.md", "added", "1"), FileChange("../../b.md", "added", "2")]

        async def download_file(self, *args: Any, **kwargs: Any) -> bytes:
            raise AssertionError("unsafe paths must not be downloaded")

    full_unsafe = await sync_module._full_sync(
        _UnsafeClient(), "kb_c", raw_dir_c, "owner/repo", "main", "", "*", "sha-1", str(tmp_path)
    )
    assert full_unsafe.ok is False and full_unsafe.files_skipped == 2

    inc_unsafe = await sync_module._incremental_sync(
        _UnsafeClient(),
        "kb_c",
        raw_dir_c,
        "owner/repo",
        "main",
        "",
        "*",
        "sha-0",
        "sha-1",
        str(tmp_path),
    )
    assert inc_unsafe.ok is True and inc_unsafe.files_added == 0 and inc_unsafe.files_skipped == 2

    # (d) Reverse completion within each window preserves exact order and monotonic progress.
    raw_dir_d = tmp_path / "kb_d" / "raw"
    raw_dir_d.mkdir(parents=True)
    names_d = [f"doc{i:02d}.md" for i in range(20)]
    window = sync_module.DEFAULT_DOWNLOAD_CONCURRENCY
    window_gates = [asyncio.Event() for _ in range(len(names_d))]
    window_arrived: dict[int, int] = {}

    async def handle_reverse(request: httpx.Request) -> httpx.Response:
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={"tree": [{"path": p, "type": "blob", "sha": p} for p in names_d]},
            )
        if request.url.host == "raw.githubusercontent.com":
            fname = request.url.path.rsplit("/", 1)[-1]
            idx = int(fname[3:5])
            group = idx // window
            group_size = min(window, len(names_d) - group * window)
            window_arrived[group] = window_arrived.get(group, 0) + 1
            if window_arrived[group] >= group_size:
                # Release from highest index to lowest inside this window.
                for j in range(group * window + group_size - 1, group * window - 1, -1):
                    window_gates[j].set()
            async with asyncio.timeout(5.0):
                await window_gates[idx].wait()
            # Yield more for smaller indices to encourage reverse completion.
            for _ in range((group_size - 1) - (idx % window)):
                await asyncio.sleep(0)
            return httpx.Response(200, content=f"# {fname}\n".encode())
        raise AssertionError(f"Unexpected request: {request.url}")

    # Layer 1: raw report_source calls + main task verification.
    raw_progress: list[tuple[str, int, int, asyncio.Task[Any] | None]] = []
    orig_report = sync_module.report_source
    main_task = asyncio.current_task()

    def record_progress(phase: str, current: int = 0, total: int = 0) -> None:
        raw_progress.append((phase, current, total, asyncio.current_task()))
        orig_report(phase, current, total)

    monkeypatch.setattr(sync_module, "report_source", record_progress)

    # Layer 2: real SourceProgress observer with ContextVar cleanup.
    tracker_updates: list[dict[str, Any]] = []

    class _FakeTracker:
        task_id = "task-1"

        def update(self, stage: Any, **kwargs: Any) -> None:
            tracker_updates.append(kwargs)

    observer = SourceProgress(_FakeTracker(), position=0, count=1, label="owner/repo")  # type: ignore[arg-type]
    token = active_source.set(observer)
    indexed.clear()
    try:
        client_d = GitHubClient(
            client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle_reverse))
        )
        res_d = await sync_module._full_sync(
            client_d, "kb_d", raw_dir_d, "owner/repo", "main", "", "*.md", "sha-1", str(tmp_path)
        )
    finally:
        active_source.reset(token)

    assert res_d.ok is True
    assert [Path(p).name for p in indexed] == names_d
    assert [(p, c, t) for p, c, t, _ in raw_progress] == [("download", i, 20) for i in range(21)]
    assert all(task is main_task for _, _, _, task in raw_progress)
    assert tracker_updates[-1]["message_params"]["current"] == 20
    assert tracker_updates[-1]["message_params"]["total"] == 20


@pytest.mark.asyncio
async def test_external_cancellation_cleans_streams_write_lock_and_double_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # (a) Stream cancellation invokes stream.aclose() BEFORE AsyncClient.__aexit__,
    #     surviving double cancel.
    events: list[str] = []
    started_streams = 0
    all_streams_started = asyncio.Event()
    raw_dir = tmp_path / "kb_cancel" / "raw"
    raw_dir.mkdir(parents=True)

    class _SlowCancelStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            nonlocal started_streams
            started_streams += 1
            if started_streams >= 4:
                all_streams_started.set()
            await asyncio.Event().wait()
            yield b""

        async def aclose(self) -> None:
            await asyncio.sleep(0)
            events.append("stream_aclose")

    async def handle_stream(request: httpx.Request) -> httpx.Response:
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "tree": [{"path": f"f{i}.md", "type": "blob", "sha": str(i)} for i in range(4)]
                },
            )
        return httpx.Response(200, stream=_SlowCancelStream())

    @asynccontextmanager
    async def tracked_cm() -> AsyncIterator[httpx.AsyncClient]:
        try:
            async with httpx.AsyncClient(transport=_TrackingTransport(handle_stream)) as hc:
                yield hc
        finally:
            events.append("client_aexit")

    async def no_index(*args: Any, **kwargs: Any) -> int:
        return 0

    monkeypatch.setattr(sync_module, "_index_files", no_index)
    client = GitHubClient(client_factory=tracked_cm)

    task = asyncio.create_task(
        sync_module._full_sync(
            client, "kb_cancel", raw_dir, "owner/repo", "main", "", "*.md", "sha-1", str(tmp_path)
        )
    )
    async with asyncio.timeout(5.0):
        await all_streams_started.wait()
    task.cancel()
    await asyncio.sleep(0)
    task.cancel()  # Second cancel during cleanup must not break draining.
    with pytest.raises(asyncio.CancelledError):
        await task

    assert events.count("stream_aclose") == started_streams == 4
    assert events[-1] == "client_aexit"

    # (b) Cancellation while a write thread is blocked on raw_staging_lock waits for write completion.
    raw_dir_lock = tmp_path / "kb_lock" / "raw"
    raw_dir_lock.mkdir(parents=True)
    write_entered = threading.Event()
    release_lock = threading.Event()
    lock_acquired = threading.Event()
    write_finished_before_return: list[bool] = []
    write_done = threading.Event()
    orig_write = sync_module._write_raw_sync

    def blocking_write(rd: Path, rel: str, content: bytes) -> Path | None:
        write_entered.set()
        try:
            return orig_write(rd, rel, content)
        finally:
            write_done.set()

    monkeypatch.setattr(sync_module, "_write_raw_sync", blocking_write)

    def hold_staging_lock() -> None:
        with raw_staging_lock(raw_dir_lock):
            lock_acquired.set()
            release_lock.wait(5.0)

    holder = threading.Thread(target=hold_staging_lock)
    holder.start()
    assert lock_acquired.wait(5.0)

    async def handle_one(request: httpx.Request) -> httpx.Response:
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={"tree": [{"path": "a.md", "type": "blob", "sha": "1"}]},
            )
        return httpx.Response(200, content=b"# locked\n")

    client_lock = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=_TrackingTransport(handle_one))
    )
    sync_task = asyncio.create_task(
        sync_module._full_sync(
            client_lock,
            "kb_lock",
            raw_dir_lock,
            "owner/repo",
            "main",
            "",
            "*.md",
            "sha-1",
            str(tmp_path),
        )
    )
    try:
        async with asyncio.timeout(5.0):
            while not write_entered.is_set():
                await asyncio.sleep(0.01)
        sync_task.cancel()
        await asyncio.sleep(0.05)
        # Task must NOT exit before the in-progress write finishes.
        assert not sync_task.done()
        release_lock.set()
        with pytest.raises(asyncio.CancelledError):
            await sync_task
        write_finished_before_return.append(write_done.is_set())
    finally:
        release_lock.set()
        holder.join(5.0)

    assert write_finished_before_return == [True]
    assert (raw_dir_lock / "a.md").read_bytes() == b"# locked\n"
