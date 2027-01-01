"""Linked-folder scans run off the event loop without weakening their writes.

A scan can hang for as long as the operating system likes, so it must not hold
the loop. Leaving the loop also means everything checked before the scan can
change during it. Each test holds a fake scan open with events and changes
something meanwhile; none needs a large folder, real permissions or timing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextvars import ContextVar
from datetime import datetime
import importlib
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi import BackgroundTasks, HTTPException

from deeptutor.knowledge import linked_folders
from deeptutor.knowledge.add_documents import DocumentAdder
from deeptutor.knowledge.linked_folders import (
    MAX_CONCURRENT_SCANS,
    LinkedFolderBusyError,
    LinkedFolderUnavailableError,
    run_scan,
)
from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.metadata_lock import metadata_update
from deeptutor.services.web_source.ownership import SyncBusyError, SyncOwnership

router = importlib.import_module("deeptutor.api.routers.knowledge")

WAIT = 5
NO_CHANGES = {"new_files": [], "modified_files": [], "new_count": 0, "modified_count": 0}


class _HeldScan:
    """A scan that starts, then waits until the test lets it finish."""

    def __init__(self, result: Any = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple] = []
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, *args: Any) -> Any:
        self.calls.append(args)
        self.started.set()
        assert self.release.wait(WAIT), "the test never released the scan"
        if self.error is not None:
            raise self.error
        return self.result

    async def wait_started(self) -> None:
        assert await asyncio.to_thread(self.started.wait, WAIT), "the scan never started"


def _join_scan_threads() -> None:
    for thread in threading.enumerate():
        if thread.name == "linked-folder-scan":
            thread.join(WAIT)
            assert not thread.is_alive()


@pytest.fixture
def held() -> Iterator[Any]:
    scans: list[_HeldScan] = []

    def make(**kwargs: Any) -> _HeldScan:
        scans.append(_HeldScan(**kwargs))
        return scans[-1]

    yield make
    for scan in scans:
        scan.release.set()
    _join_scan_threads()
    assert linked_folders._scanning == set()


class _Library:
    """Real manager and metadata, reached through the routes' test seam."""

    def __init__(self, tmp_path: Path) -> None:
        self.manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
        self.base = Path(self.manager.base_dir)
        self.source = tmp_path / "notes"
        self.source.mkdir()
        self.folder_ids: dict[str, str] = {}
        for name in ("kb", "other"):
            (self.base / name).mkdir()
            self.manager.register_knowledge_base(name)
            folder = self.manager.record_linked_folder(name, self.source.resolve(), 0)
            self.folder_ids[name] = folder["id"]

    def metadata(self, name: str = "kb") -> dict:
        return json.loads((self.base / name / "metadata.json").read_text(encoding="utf-8"))

    def last_sync(self, name: str = "kb") -> str | None:
        return self.metadata(name)["linked_folders"][0]["last_sync"]

    def start(self, action: str, name: str = "kb") -> asyncio.Task:
        self.tasks = BackgroundTasks()
        if action == "link":
            request = router.LinkFolderRequest(folder_path=str(self.source / "new"))
            return asyncio.create_task(router.link_folder(name, request))
        return asyncio.create_task(router.sync_folder(name, self.folder_ids[name], self.tasks))


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Library:
    library = _Library(tmp_path)
    monkeypatch.setattr(router, "get_kb_manager", lambda: library.manager)
    monkeypatch.setattr(router, "get_current_user", lambda: None)
    monkeypatch.setattr(
        router, "resolve_kb", lambda name: SimpleNamespace(name=name, base_dir=library.base)
    )
    monkeypatch.setattr(router, "manager_for_resource", lambda _resource: library.manager)
    return library


def _install(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any, **kwargs: Any
) -> _HeldScan:
    """Use one held scan for both routes, shaped for whichever one runs."""
    scan = held(**kwargs)

    def link_scan(folder_path: str) -> tuple[Path, int]:
        scan(folder_path)
        return library.source / "new", 3

    def sync_scan(folder_path: str, synced_files: dict) -> dict:
        return scan(folder_path, synced_files) or NO_CHANGES

    monkeypatch.setattr(router, "scan_link_target", link_scan)
    monkeypatch.setattr(router, "find_folder_changes", sync_scan)
    return scan


async def _status_of(task: asyncio.Task) -> int:
    with pytest.raises(HTTPException) as excinfo:
        await task
    return excinfo.value.status_code


both_actions = pytest.mark.parametrize("action", ["link", "sync"])


@both_actions
@pytest.mark.asyncio
async def test_loop_keeps_serving_other_requests_during_a_scan(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any, action: str
) -> None:
    scan = _install(monkeypatch, library, held)
    ticks = 0

    async def heartbeat() -> None:
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0)

    beat = asyncio.create_task(heartbeat())
    task = library.start(action)
    try:
        await scan.wait_started()
        before = ticks
        listed = await router.get_linked_folders("other")
        await asyncio.sleep(0.02)

        assert [folder.id for folder in listed] == [library.folder_ids["other"]]
        assert ticks > before
        assert not task.done()
    finally:
        scan.release.set()
        beat.cancel()
    await task


@pytest.mark.asyncio
async def test_sync_time_is_recorded_after_the_scan(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any
) -> None:
    scan = _install(monkeypatch, library, held)
    task = library.start("sync")
    await scan.wait_started()
    assert library.last_sync() is None
    released_at = datetime.now()
    scan.release.set()

    response = await task

    assert response.task_id is None
    assert datetime.fromisoformat(library.last_sync()) >= released_at


@both_actions
@pytest.mark.asyncio
async def test_scan_error_reaches_the_caller_and_frees_the_kb(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any, action: str
) -> None:
    before = library.metadata()
    scan = _install(monkeypatch, library, held, error=LinkedFolderUnavailableError("no access"))
    scan.release.set()

    with pytest.raises(HTTPException) as excinfo:
        await library.start(action)

    assert (excinfo.value.status_code, excinfo.value.detail) == (409, "no access")
    assert library.metadata() == before

    _install(monkeypatch, library, held).release.set()
    await library.start(action)


@pytest.mark.asyncio
async def test_cancelled_sync_keeps_the_kb_claimed_until_its_thread_ends(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any
) -> None:
    before = library.metadata()
    scan = _install(monkeypatch, library, held)
    task = library.start("sync")
    await scan.wait_started()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert await _status_of(library.start("sync")) == 409
    with pytest.raises(SyncBusyError):  # Uploads and other processes are kept out too.
        await SyncOwnership(library.base / "kb").acquire()
    assert len(scan.calls) == 1

    scan.release.set()
    await asyncio.to_thread(_join_scan_threads)
    await asyncio.sleep(0)
    assert library.metadata() == before, "a cancelled scan must not write late"

    await library.start("sync")
    assert library.last_sync() is not None


@pytest.mark.asyncio
async def test_cancelled_link_does_not_write_late_or_stack_scans(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any
) -> None:
    before = library.metadata()
    scan = _install(monkeypatch, library, held)
    task = library.start("link")
    await scan.wait_started()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert await _status_of(library.start("link")) == 409
    assert len(scan.calls) == 1

    scan.release.set()
    await asyncio.to_thread(_join_scan_threads)
    await asyncio.sleep(0)
    assert library.metadata() == before


@pytest.mark.parametrize(
    ("first", "second"), [("sync", "sync"), ("sync", "link"), ("link", "sync")]
)
@pytest.mark.asyncio
async def test_one_kb_runs_one_scan_at_a_time(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any, first: str, second: str
) -> None:
    scan = _install(monkeypatch, library, held)
    running = library.start(first)
    await scan.wait_started()

    assert await _status_of(library.start(second)) == 409

    scan.release.set()
    await running
    assert len(scan.calls) == 1


@pytest.mark.asyncio
async def test_different_kbs_scan_side_by_side(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any
) -> None:
    slow = _install(monkeypatch, library, held)
    slow_task = library.start("sync", "kb")
    await slow.wait_started()

    _install(monkeypatch, library, held).release.set()
    await library.start("sync", "other")

    assert library.last_sync("other") is not None
    assert library.last_sync("kb") is None
    assert not slow_task.done()
    slow.release.set()
    await slow_task


@pytest.mark.asyncio
async def test_scan_limit_rejects_instead_of_queueing(tmp_path: Path, held: Any) -> None:
    scans = [held(result=index) for index in range(MAX_CONCURRENT_SCANS)]
    running = [
        asyncio.create_task(run_scan(tmp_path / str(index), scan))
        for index, scan in enumerate(scans)
    ]
    for scan in scans:
        await scan.wait_started()
    retained: list[str] = []

    with pytest.raises(LinkedFolderBusyError):
        await run_scan(tmp_path / "extra", lambda: None, retain=lambda: retained.append("held"))

    assert retained == []
    for scan in scans:
        scan.release.set()
    assert await asyncio.gather(*running) == list(range(MAX_CONCURRENT_SCANS))
    assert await run_scan(tmp_path / "extra", lambda: "ok") == "ok"


@pytest.mark.asyncio
async def test_thread_that_cannot_start_releases_everything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    released: list[bool] = []

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as patch:
        patch.setattr(linked_folders.threading, "Thread", refuse)
        with pytest.raises(RuntimeError):
            await run_scan(tmp_path, lambda: None, retain=lambda: lambda: released.append(True))

    assert released == [True]
    assert await run_scan(tmp_path, lambda: "ok") == "ok"


@both_actions
@pytest.mark.asyncio
async def test_kb_deleted_during_the_scan_is_not_brought_back(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any, action: str
) -> None:
    scan = _install(monkeypatch, library, held, result={**NO_CHANGES, "new_files": ["/a.md"]})
    task = library.start(action)
    await scan.wait_started()
    assert library.manager.delete_knowledge_base("kb", confirm=True)
    scan.release.set()

    assert await _status_of(task) in {404, 409}
    assert not (library.base / "kb").exists()
    assert library.tasks.tasks == []


@both_actions
@pytest.mark.asyncio
async def test_kb_recreated_during_the_scan_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any, action: str
) -> None:
    scan = _install(monkeypatch, library, held)
    task = library.start(action)
    await scan.wait_started()
    # Moved aside rather than deleted, so the new directory can't reuse its inode.
    kb_dir = library.base / "kb"
    kb_dir.rename(library.base.parent / "old-kb")
    kb_dir.mkdir()
    scan.release.set()

    assert await _status_of(task) == 409
    assert list(kb_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_kb_marked_for_reindex_during_the_scan_queues_nothing(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any
) -> None:
    scan = _install(monkeypatch, library, held, result={**NO_CHANGES, "new_files": ["/a.md"]})
    task = library.start("sync")
    await scan.wait_started()
    with library.manager.catalog_transaction() as config:
        config["knowledge_bases"]["kb"]["needs_reindex"] = True
        library.manager._save_config()
    scan.release.set()

    assert await _status_of(task) == 409
    assert library.tasks.tasks == []
    assert library.last_sync() is None


@pytest.mark.asyncio
async def test_folder_unlinked_during_the_scan_queues_nothing(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any
) -> None:
    scan = _install(monkeypatch, library, held, result={**NO_CHANGES, "new_files": ["/a.md"]})
    task = library.start("sync")
    await scan.wait_started()
    assert library.manager.unlink_folder("kb", library.folder_ids["kb"])
    scan.release.set()

    assert await _status_of(task) == 409
    assert library.tasks.tasks == []
    assert library.metadata()["linked_folders"] == []


@both_actions
@pytest.mark.parametrize(("change", "status"), [("moved", 409), ("revoked", 403)])
@pytest.mark.asyncio
async def test_workspace_and_access_are_checked_again_after_the_scan(
    monkeypatch: pytest.MonkeyPatch,
    library: _Library,
    held: Any,
    action: str,
    change: str,
    status: int,
) -> None:
    before = library.metadata()
    scan = _install(monkeypatch, library, held)
    task = library.start(action)
    await scan.wait_started()

    def resolve_again(name: str) -> tuple[KnowledgeBaseManager, str, Path]:
        if change == "revoked":
            raise HTTPException(status_code=403, detail="Access denied")
        return library.manager, name, library.base.parent / "another-workspace"

    monkeypatch.setattr(router, "_writable_kb", resolve_again)
    scan.release.set()

    assert await _status_of(task) == status
    assert library.metadata() == before


@both_actions
@pytest.mark.asyncio
async def test_metadata_written_during_the_scan_survives(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any, action: str
) -> None:
    scan = _install(monkeypatch, library, held)
    task = library.start(action)
    await scan.wait_started()
    path = library.base / "kb" / "metadata.json"
    path.write_text(
        json.dumps({**library.metadata(), "file_hashes": {"a.md": "hash"}}), encoding="utf-8"
    )
    scan.release.set()
    await task

    metadata = library.metadata()
    assert metadata["file_hashes"] == {"a.md": "hash"}
    assert len(metadata["linked_folders"]) == (2 if action == "link" else 1)
    assert (metadata["linked_folders"][0]["last_sync"] is not None) == (action == "sync")


@pytest.mark.parametrize("writer", ["link", "unlink", "sync-state", "file-hash"])
def test_metadata_writers_wait_for_each_other(library: _Library, writer: str) -> None:
    kb_dir = library.base / "kb"
    document = kb_dir / "raw" / "a.md"
    document.parent.mkdir(exist_ok=True)
    document.write_text("text", encoding="utf-8")
    folder_id = library.folder_ids["kb"]

    def write() -> None:
        if writer == "link":
            library.manager.record_linked_folder("kb", library.source / "new", 1)
        elif writer == "unlink":
            library.manager.unlink_folder("kb", folder_id)
        elif writer == "sync-state":
            library.manager.update_folder_sync_state("kb", folder_id, [])
        else:
            adder = DocumentAdder.__new__(DocumentAdder)
            adder.kb_dir = kb_dir
            adder.raw_dir = kb_dir / "raw"
            adder.metadata_file = kb_dir / "metadata.json"
            adder._record_successful_hash(document)

    thread = threading.Thread(target=write, daemon=True)
    with metadata_update(kb_dir):
        metadata = library.metadata()
        thread.start()
        thread.join(0.1)
        assert thread.is_alive(), "the writer did not wait for the update in progress"
        metadata["marker"] = "kept"
        (kb_dir / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    thread.join(WAIT)
    assert not thread.is_alive()

    after = library.metadata()
    assert after["marker"] == "kept"
    folders = after["linked_folders"]
    assert {
        "link": len(folders) == 2,
        "unlink": folders == [],
        "sync-state": bool(folders and folders[0]["last_sync"]),
        "file-hash": "a.md" in after.get("file_hashes", {}),
    }[writer]


@pytest.mark.asyncio
async def test_queued_sync_hands_the_claim_to_its_background_task(
    monkeypatch: pytest.MonkeyPatch, library: _Library, held: Any
) -> None:
    changes = {**NO_CHANGES, "new_files": ["/notes/a.md"], "new_count": 1}
    _install(monkeypatch, library, held, result=changes).release.set()

    response = await library.start("sync")

    assert response.files == ["/notes/a.md"]
    assert library.last_sync() is None
    [task] = library.tasks.tasks
    lease = task.args[0]
    with pytest.raises(SyncBusyError):
        await SyncOwnership(library.base / "kb").acquire()
    lease.close()
    (await SyncOwnership(library.base / "kb").acquire()).close()


@pytest.mark.asyncio
async def test_each_scan_sees_only_its_own_request_context(tmp_path: Path, held: Any) -> None:
    current: ContextVar[str] = ContextVar("current", default="none")
    gates = {name: held() for name in ("alice", "bob")}

    def scan(name: str) -> str:
        gates[name]()
        seen = current.get()
        current.set("changed by the scan")
        return seen

    async def request(name: str) -> tuple[str, str]:
        current.set(name)
        return await run_scan(tmp_path / name, scan, name), current.get()

    requests = [asyncio.create_task(request(name)) for name in gates]
    for gate in gates.values():
        await gate.wait_started()
    for gate in gates.values():
        gate.release.set()

    assert await asyncio.gather(*requests) == [("alice", "alice"), ("bob", "bob")]
    assert current.get() == "none"
