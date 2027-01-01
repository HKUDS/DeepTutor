"""Reproduce lost updates of a knowledge base's ``metadata.json``.

Before the fix, R1-R6 are expected to FAIL and the C controls to pass. Read the
failure text, not just the colour:

* ``LOST UPDATE``, ``ORIGINAL FILE CHANGED`` and ``EVENT LOOP STALLED`` are the
  defects. Each compares what is on disk, or the order in which things ran.
* ``HarnessError`` means the scenario was never set up, so it proves nothing.

One writer is stopped by an event after it has read the file and just before it
replaces it. The other then runs until it has either finished or been seen
waiting for a lock the first one holds. No sleep decides the order; every
timeout only keeps a broken run from hanging.

Everything lives in ``tmp_path``. ``DEEPTUTOR_HOME`` must point outside the
repository, otherwise the tests skip rather than read the developer's settings.
"""

from __future__ import annotations

import asyncio
import builtins
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import importlib
import io
import json
import multiprocessing
import os
from pathlib import Path
import threading
from typing import Any

import pytest

from deeptutor.knowledge import add_documents as documents_module
from deeptutor.knowledge import manager as manager_module
from deeptutor.knowledge.add_documents import DocumentAdder
from deeptutor.knowledge.manager import KnowledgeBaseManager

WAIT = 5
PROCESS_WAIT = 60
KINDS = ("github", "web", "zotero")
REPO_ROOT = Path(__file__).resolve().parents[2]


class HarnessError(RuntimeError):
    """The scenario could not be set up; says nothing about the product."""


def _require(condition: object, message: str) -> None:
    if not condition:
        raise HarnessError(message)


# ---------------------------------------------------------------------------
# Isolation
# ---------------------------------------------------------------------------


def _isolate_settings(set_attribute: Callable[[Any, str, Any], None]) -> None:
    """Keep the manager from resolving embedding or PocketBase settings."""
    from deeptutor.services import pocketbase_client
    from deeptutor.services.rag import embedding_signature

    set_attribute(embedding_signature, "signature_from_embedding_config", lambda: None)
    set_attribute(manager_module, "_get_embedding_fingerprint", lambda: None)
    set_attribute(pocketbase_client, "is_pocketbase_enabled", lambda: False)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    home = os.environ.get("DEEPTUTOR_HOME", "").strip()
    if not home or Path(home).expanduser().resolve().is_relative_to(REPO_ROOT):
        pytest.skip("set DEEPTUTOR_HOME to a temporary directory outside the repository")
    _isolate_settings(monkeypatch.setattr)


class _Library:
    """A real manager over two registered, empty knowledge bases."""

    def __init__(self, tmp_path: Path) -> None:
        self.base = tmp_path / "kbs"
        self.notes = tmp_path / "notes"
        self.notes.mkdir()
        for name in ("kb", "other"):
            raw = self.base / name / "raw"
            raw.mkdir(parents=True)
            (raw / "a.md").write_text(f"text of {name}", encoding="utf-8")
        # Written directly: registering through the manager also looks up the
        # workspace catalog, which these tests have no reason to touch.
        catalog = {
            "knowledge_bases": {
                name: {"path": name, "description": name, "rag_provider": "llamaindex"}
                for name in ("kb", "other")
            }
        }
        (self.base / "kb_config.json").write_text(json.dumps(catalog), encoding="utf-8")
        self.manager = KnowledgeBaseManager(base_dir=str(self.base))

    def path(self, name: str = "kb") -> Path:
        return self.base / name / "metadata.json"

    def metadata(self, name: str = "kb") -> dict[str, Any]:
        path = self.path(name)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def record_hash(self, name: str = "kb") -> None:
        """What an indexing worker thread does after each indexed file."""
        self._adder(name)._record_successful_hash(self.base / name / "raw" / "a.md")

    def finish_upload(self) -> None:
        self._adder("kb").update_metadata(1)

    def link(self) -> None:
        self.manager.record_linked_folder("kb", self.notes, 0)

    def _adder(self, name: str) -> DocumentAdder:
        # The constructor requires a ready index, which is irrelevant here.
        adder = DocumentAdder.__new__(DocumentAdder)
        adder.kb_dir = self.base / name
        adder.raw_dir = adder.kb_dir / "raw"
        adder.metadata_file = adder.kb_dir / "metadata.json"
        adder.rag_provider = "llamaindex"
        return adder


@pytest.fixture
def library(tmp_path: Path) -> _Library:
    return _Library(tmp_path)


def _add_source(manager: KnowledgeBaseManager, kind: str, tag: str, name: str = "kb") -> str:
    """Register one synthetic source. None of these calls uses the network."""
    if kind == "github":
        info = manager.add_github_source(name, f"owner/repo-{tag}")
    elif kind == "web":
        info = manager.add_web_source(name, f"https://{tag}.example.invalid/docs")
    else:
        library_id = {"first": "1001", "second": "1002"}[tag]
        info = manager.add_zotero_source(name, library_type="group", library_id=library_id)
    return info["id"]


def _remove_source(manager: KnowledgeBaseManager, kind: str, source_id: str) -> None:
    _require(
        getattr(manager, f"remove_{kind}_source")("kb", source_id),
        f"the {kind} source to remove was not registered",
    )


def _source_ids(metadata: dict[str, Any], kind: str) -> set[str]:
    return {source["id"] for source in metadata.get(f"{kind}_sources", [])}


def _hashed(metadata: dict[str, Any]) -> bool:
    return "a.md" in metadata.get("file_hashes", {})


# ---------------------------------------------------------------------------
# Controlled interleaving
# ---------------------------------------------------------------------------


class _Writer:
    """Run one update on its own thread and keep its result or error."""

    def __init__(self, name: str, update: Callable[[], Any], on_finish: Callable[[], None]) -> None:
        self.result: Any = None
        self.error: BaseException | None = None
        self.finished = threading.Event()
        self._update = update
        self._on_finish = on_finish
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)

    def _run(self) -> None:
        try:
            self.result = self._update()
        except BaseException as exc:  # noqa: BLE001 - reported by join()
            self.error = exc
        finally:
            self.finished.set()
            self._on_finish()

    def join(self) -> None:
        self.thread.join(WAIT)
        _require(not self.thread.is_alive(), f"{self.thread.name} never finished")
        if self.error is not None:
            raise HarnessError(f"{self.thread.name} raised {self.error!r}") from self.error


class _WriteGate:
    """Stop one thread after its read and just before it replaces the file."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, module: Any) -> None:
        self.thread: threading.Thread | None = None
        self.reached = threading.Event()
        self.release = threading.Event()
        real_write = module.atomic_write_json

        def write(path: Path, payload: dict[str, Any], *args: Any, **kwargs: Any) -> None:
            if threading.current_thread() is self.thread and Path(path).name == "metadata.json":
                self.reached.set()
                _require(self.release.wait(WAIT), "the stopped writer was never released")
            real_write(path, payload, *args, **kwargs)

        monkeypatch.setattr(module, "atomic_write_json", write)


class _LockWatch:
    """Notice, without changing the lock, who waits for whom."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, on_blocked: Callable[[], None]) -> None:
        self.waiting_threads: list[int] = []
        self._holders: dict[str, int] = {}
        self._on_blocked = on_blocked
        self._real = manager_module.metadata_update
        for module in (manager_module, documents_module):
            monkeypatch.setattr(module, "metadata_update", self.update)

    @contextmanager
    def update(self, kb_dir: Path) -> Iterator[None]:
        key = os.path.realpath(kb_dir)
        me = threading.get_ident()
        # Reliable because the holder is stopped on an event while others ask.
        if self._holders.get(key, me) != me:
            self.waiting_threads.append(me)
            self._on_blocked()
        with self._real(kb_dir):
            outer = self._holders.get(key)
            self._holders[key] = me
            try:
                yield
            finally:
                if outer is None:
                    del self._holders[key]
                else:
                    self._holders[key] = outer


@dataclass
class _Race:
    overtook: bool
    """The second writer finished while the first still held its older copy."""
    during: dict[str, Any]
    """What was on disk just before the first writer was allowed to replace it."""
    result: Any


def _race(
    monkeypatch: pytest.MonkeyPatch,
    library: _Library,
    *,
    stop_in: Any,
    stopped: Callable[[], Any],
    second: Callable[[], Any],
    second_kb: str = "kb",
) -> _Race:
    settled = threading.Event()
    gate = _WriteGate(monkeypatch, stop_in)
    _LockWatch(monkeypatch, on_blocked=settled.set)
    first_writer = _Writer("stopped-writer", stopped, on_finish=lambda: None)
    second_writer = _Writer("second-writer", second, on_finish=settled.set)
    gate.thread = first_writer.thread
    first_writer.thread.start()
    try:
        _require(
            gate.reached.wait(WAIT),
            f"the first writer never reached its write (error: {first_writer.error!r})",
        )
        second_writer.thread.start()
        _require(settled.wait(WAIT), "the second writer neither finished nor waited for the lock")
        overtook = second_writer.finished.is_set()
        during = library.metadata(second_kb)
    finally:
        gate.release.set()
    first_writer.join()
    second_writer.join()
    return _Race(overtook, during, second_writer.result)


# ---------------------------------------------------------------------------
# R1-R3: threads of one process
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_r1_source_added_while_a_hash_is_recorded_survives(
    monkeypatch: pytest.MonkeyPatch, library: _Library, kind: str
) -> None:
    race = _race(
        monkeypatch,
        library,
        stop_in=documents_module,
        stopped=library.record_hash,
        second=lambda: _add_source(library.manager, kind, "first"),
    )
    if race.overtook:
        _require(race.result in _source_ids(race.during, kind), "the source never reached disk")

    after = library.metadata()
    assert race.result in _source_ids(after, kind), (
        f"LOST UPDATE: the {kind} source was saved, then erased by an older copy; "
        f"keys left: {sorted(after)}"
    )
    assert _hashed(after), "LOST UPDATE: the file hash is missing"


@pytest.mark.parametrize("kind", KINDS)
def test_r2_hash_recorded_while_a_source_is_added_survives(
    monkeypatch: pytest.MonkeyPatch, library: _Library, kind: str
) -> None:
    race = _race(
        monkeypatch,
        library,
        stop_in=manager_module,
        stopped=lambda: _add_source(library.manager, kind, "first"),
        second=library.record_hash,
    )
    if race.overtook:
        _require(_hashed(race.during), "the hash never reached disk")

    after = library.metadata()
    assert _hashed(after), (
        f"LOST UPDATE: the file hash was saved, then erased by adding a {kind} source; "
        f"keys left: {sorted(after)}"
    )
    assert _source_ids(after, kind), "LOST UPDATE: the source is missing"


@pytest.mark.parametrize("kind", KINDS)
def test_r3_source_removed_while_a_hash_is_recorded_stays_removed(
    monkeypatch: pytest.MonkeyPatch, library: _Library, kind: str
) -> None:
    removed = _add_source(library.manager, kind, "first")
    kept = _add_source(library.manager, kind, "second")
    race = _race(
        monkeypatch,
        library,
        stop_in=documents_module,
        stopped=library.record_hash,
        second=lambda: _remove_source(library.manager, kind, removed),
    )
    if race.overtook:
        _require(_source_ids(race.during, kind) == {kept}, "the removal never reached disk")

    after = library.metadata()
    assert removed not in _source_ids(after, kind), (
        f"LOST UPDATE: the removed {kind} source came back and would be synced again"
    )
    assert _source_ids(after, kind) == {kept}
    assert _hashed(after), "LOST UPDATE: the file hash is missing"


# ---------------------------------------------------------------------------
# R4: a failed read must not become an empty file
# ---------------------------------------------------------------------------


@contextmanager
def _reads_denied(monkeypatch: pytest.MonkeyPatch, target: Path) -> Iterator[list[str]]:
    """Refuse to open one file for reading, without touching real permissions."""
    denied: list[str] = []
    real_open = builtins.open

    def guarded(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if isinstance(file, (str, os.PathLike)) and Path(file) == target and "r" in mode:
            denied.append(mode)
            raise PermissionError(errno.EACCES, "simulated read failure", str(target))
        return real_open(file, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", guarded)
        patch.setattr(io, "open", guarded)  # Used by pathlib.
        yield denied


@pytest.mark.parametrize("damage", ["truncated", "read-denied"])
@pytest.mark.parametrize("writer", [*KINDS, "file-hash", "link", "upload-finish"])
def test_r4_unreadable_metadata_is_left_as_it_was(
    monkeypatch: pytest.MonkeyPatch, library: _Library, writer: str, damage: str
) -> None:
    for kind in KINDS:
        _add_source(library.manager, kind, "first")
    path = library.path()
    if damage == "truncated":
        path.write_bytes(path.read_bytes()[:-20])
        with pytest.raises(ValueError):
            json.loads(path.read_bytes())
    original = path.read_bytes()

    updates: dict[str, Callable[[], Any]] = {
        "file-hash": library.record_hash,
        "link": library.link,
        "upload-finish": library.finish_upload,
    }
    update = updates.get(writer) or (lambda: _add_source(library.manager, writer, "second"))

    error: Exception | None = None

    def attempt() -> None:
        nonlocal error
        try:
            update()
        except Exception as exc:  # noqa: BLE001 - refusing is the wanted outcome
            error = exc

    if damage == "read-denied":
        with _reads_denied(monkeypatch, path) as denied:
            attempt()
        _require(denied, f"the {writer} update never tried to read the metadata")
    else:
        attempt()

    assert path.read_bytes() == original, (
        f"ORIGINAL FILE CHANGED: the {writer} update could not read the metadata ({damage}) "
        f"and replaced it; keys left: {sorted(json.loads(path.read_bytes()))}"
    )
    assert error is not None, "the update was dropped without telling the caller"


# ---------------------------------------------------------------------------
# R5: two processes, as with several workers or the CLI beside a server
# ---------------------------------------------------------------------------


def _add_source_in_process(base_dir: str, reached: Any, release: Any) -> None:
    _isolate_settings(setattr)
    manager = KnowledgeBaseManager(base_dir=base_dir)
    real_write = manager_module.atomic_write_json

    def write(path: Path, payload: dict[str, Any], *args: Any, **kwargs: Any) -> None:
        if Path(path).name == "metadata.json":
            reached.set()
            _require(release.wait(PROCESS_WAIT), "the stopped process was never released")
        real_write(path, payload, *args, **kwargs)

    manager_module.atomic_write_json = write
    _add_source(manager, "github", "first")


def _reap_child(process: Any, finish: float = PROCESS_WAIT, stop: float = WAIT) -> None:
    """Wait for this test's own child, then stop it; every wait is bounded."""
    process.join(finish)
    for force in (process.terminate, process.kill):
        if not process.is_alive():
            return
        force()
        process.join(stop)
    _require(not process.is_alive(), f"child process {process.pid} could not be stopped")


def test_r5_sources_added_by_two_processes_both_survive(library: _Library) -> None:
    context = multiprocessing.get_context("spawn")
    reached, release = context.Event(), context.Event()
    child = context.Process(
        target=_add_source_in_process, args=(str(library.base), reached, release), daemon=True
    )
    second = _Writer(
        "second-process-writer",
        lambda: _add_source(library.manager, "github", "second"),
        on_finish=lambda: None,
    )
    child.start()
    try:
        _require(reached.wait(PROCESS_WAIT), "the child process never reached its write")
        second.thread.start()
        # A lock held by another process cannot be observed from here. Not
        # finishing within the limit is taken as waiting; both are then checked.
        if second.finished.wait(WAIT) and second.error is None:
            _require(
                second.result in _source_ids(library.metadata(), "github"),
                "the second source never reached disk",
            )
    finally:
        release.set()
        _reap_child(child)
    _require(child.exitcode == 0, f"the child process failed with {child.exitcode}")
    second.join()

    sources = library.metadata().get("github_sources", [])
    assert {source["repo"] for source in sources} == {"owner/repo-first", "owner/repo-second"}, (
        "LOST UPDATE: one process erased the source the other had saved"
    )


# ---------------------------------------------------------------------------
# R6: the event loop must not wait for the metadata lock
# ---------------------------------------------------------------------------


def test_r6_loop_answers_while_the_metadata_lock_is_held(
    monkeypatch: pytest.MonkeyPatch, library: _Library
) -> None:
    """The loop runs on another thread, so this one can watch it and let go."""
    pytest.importorskip("fastapi")
    router = importlib.import_module("deeptutor.api.routers.knowledge")
    # Setting the module's own manager keeps the routes off the real library.
    monkeypatch.setattr(router, "kb_manager", library.manager)

    settled = threading.Event()
    answered = threading.Event()
    order: list[str] = []
    loops: list[asyncio.AbstractEventLoop] = []
    watch = _LockWatch(monkeypatch, on_blocked=settled.set)

    def answer() -> None:
        order.append("loop answered")
        answered.set()

    async def link() -> None:
        loops.append(asyncio.get_running_loop())
        request = router.LinkFolderRequest(folder_path=str(library.notes))
        await router.link_folder("kb", request)

    loop_thread = _Writer("event-loop", lambda: asyncio.run(link()), on_finish=settled.set)
    with watch.update(library.base / "kb"):
        loop_thread.thread.start()
        _require(settled.wait(WAIT), "the link request never asked for the metadata lock")
        _require(
            watch.waiting_threads,
            f"the link request ended without waiting (error: {loop_thread.error!r})",
        )
        loops[0].call_soon_threadsafe(answer)
        answered.wait(1)  # Bounds the wait; the recorded order is what is checked.
        order.append("lock released")
    loop_thread.join()

    blocked_loop = loop_thread.thread.ident in watch.waiting_threads
    assert order[0] == "loop answered", (
        "EVENT LOOP STALLED: it answered nothing until the metadata lock was released; "
        f"the loop's own thread was waiting for the lock: {blocked_loop}"
    )
    assert not blocked_loop
    assert len(library.metadata()["linked_folders"]) == 1


# ---------------------------------------------------------------------------
# Controls: must pass before and after the fix
# ---------------------------------------------------------------------------


def test_c1_two_locked_writers_wait_and_both_survive(
    monkeypatch: pytest.MonkeyPatch, library: _Library
) -> None:
    race = _race(
        monkeypatch,
        library,
        stop_in=documents_module,
        stopped=library.record_hash,
        second=library.link,
    )
    after = library.metadata()
    assert not race.overtook
    assert _hashed(after)
    assert len(after["linked_folders"]) == 1


def test_c2_another_knowledge_base_neither_waits_nor_loses(
    monkeypatch: pytest.MonkeyPatch, library: _Library
) -> None:
    race = _race(
        monkeypatch,
        library,
        stop_in=documents_module,
        stopped=library.record_hash,
        second=lambda: _add_source(library.manager, "github", "first", name="other"),
        second_kb="other",
    )
    assert race.overtook
    assert _hashed(library.metadata("kb"))
    assert _source_ids(library.metadata("other"), "github") == {race.result}


@pytest.mark.parametrize("kind", KINDS)
def test_c3_the_same_updates_one_after_another_both_survive(library: _Library, kind: str) -> None:
    source_id = _add_source(library.manager, kind, "first")
    library.record_hash()
    after = library.metadata()
    assert _source_ids(after, kind) == {source_id}
    assert _hashed(after)
