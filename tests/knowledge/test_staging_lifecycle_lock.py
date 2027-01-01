"""Cross-process lifecycle and async staging regressions."""

import asyncio
import multiprocessing
from pathlib import Path
import shutil
import time

import pytest

from deeptutor.knowledge.staging import raw_staging_lock


def _hold_lock(raw, ready, release):
    with raw_staging_lock(raw):
        ready.set()
        release.wait(5)


def _acquire_lock(raw, acquired):
    with raw_staging_lock(raw):
        acquired.set()


def test_lock_survives_kb_delete_and_recreate(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    ready, release, acquired = ctx.Event(), ctx.Event(), ctx.Event()
    first = ctx.Process(target=_hold_lock, args=(raw, ready, release))
    second = ctx.Process(target=_acquire_lock, args=(raw, acquired))
    first.start()
    try:
        assert ready.wait(4)
        shutil.rmtree(raw.parent)
        raw.mkdir(parents=True)
        second.start()
        assert not acquired.wait(1)
    finally:
        release.set()
        first.join(8)
        if second.pid:
            second.join(8)
        for process in (first, second):
            if process.is_alive():
                process.terminate()
                process.join()
    assert first.exitcode == 0 and second.exitcode == 0 and acquired.is_set()


def test_deleting_a_dot_locks_kb_keeps_other_locks_held(tmp_path):
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    ctx = multiprocessing.get_context("spawn")
    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    (tmp_path / ".locks" / "raw").mkdir(parents=True)
    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    manager.register_knowledge_base(".locks")
    ready, release, acquired = ctx.Event(), ctx.Event(), ctx.Event()
    first = ctx.Process(target=_hold_lock, args=(raw, ready, release))
    second = ctx.Process(target=_acquire_lock, args=(raw, acquired))
    first.start()
    try:
        assert ready.wait(4)
        assert manager.delete_knowledge_base(".locks", confirm=True) is True
        second.start()
        assert not acquired.wait(1)
    finally:
        release.set()
        first.join(8)
        if second.pid:
            second.join(8)
        for process in (first, second):
            if process.is_alive():
                process.terminate()
                process.join()
    assert acquired.is_set()


def test_lock_directory_name_is_not_a_valid_kb_name(tmp_path):
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.knowledge.naming import validate_knowledge_base_name
    from deeptutor.knowledge.staging import STAGING_LOCK_DIRNAME

    with pytest.raises(ValueError):
        validate_knowledge_base_name(STAGING_LOCK_DIRNAME)
    with raw_staging_lock(tmp_path / "kb" / "raw"):
        pass
    assert (tmp_path / STAGING_LOCK_DIRNAME).is_dir()
    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    with pytest.raises(ValueError):
        manager.delete_knowledge_base(STAGING_LOCK_DIRNAME, confirm=True)
    assert (tmp_path / STAGING_LOCK_DIRNAME).is_dir()


def test_manager_delete_waits_for_other_process(tmp_path):
    import threading

    from deeptutor.knowledge.manager import KnowledgeBaseManager

    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    manager.register_knowledge_base("kb")
    ctx = multiprocessing.get_context("spawn")
    ready, release = ctx.Event(), ctx.Event()
    holder = ctx.Process(target=_hold_lock, args=(raw, ready, release))
    holder.start()
    results = []
    worker = None
    try:
        assert ready.wait(4)
        worker = threading.Thread(
            target=lambda: results.append(manager.delete_knowledge_base("kb", confirm=True))
        )
        worker.start()
        worker.join(0.5)
        assert worker.is_alive() and raw.is_dir()
        release.set()
        worker.join(5)
        assert not worker.is_alive() and results == [True] and not raw.parent.exists()
        raw.mkdir(parents=True)
        assert raw.is_dir()
    finally:
        release.set()
        if worker:
            worker.join(8)
        holder.join(8)
        if holder.is_alive():
            holder.terminate()
            holder.join()


@pytest.mark.parametrize("operation", ["delete", "create"])
def test_kb_lifecycle_waits_for_staging_lock(tmp_path, monkeypatch, operation):
    import threading

    from deeptutor.knowledge.initializer import KnowledgeBaseInitializer
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    raw = tmp_path / "kb" / "raw"
    ctx = multiprocessing.get_context("spawn")
    ready, release = ctx.Event(), ctx.Event()
    holder = ctx.Process(target=_hold_lock, args=(raw, ready, release))
    holder.start()
    done = threading.Event()
    try:
        assert ready.wait(4)
        if operation == "delete":
            manager = object.__new__(KnowledgeBaseManager)
            manager.base_dir = tmp_path
            monkeypatch.setattr(manager, "_delete_knowledge_base", lambda name: done.set())

            def invoke():
                manager.delete_knowledge_base("kb", confirm=True)
        else:
            initializer = object.__new__(KnowledgeBaseInitializer)
            initializer.raw_dir = raw
            monkeypatch.setattr(initializer, "_create_directory_structure_locked", done.set)
            invoke = initializer.create_directory_structure
        worker = threading.Thread(target=invoke)
        worker.start()
        assert not done.wait(0.5)
        release.set()
        worker.join(5)
        assert done.is_set() and not worker.is_alive()
    finally:
        release.set()
        holder.join(8)
        if holder.is_alive():
            holder.terminate()
            holder.join()


@pytest.mark.parametrize("entry", ["add", "initialize"])
def test_async_staging_keeps_event_loop_responsive(tmp_path, monkeypatch, entry):
    from deeptutor.knowledge import add_documents as add_module
    from deeptutor.knowledge import initializer as init_module
    from deeptutor.knowledge import manager as manager_module

    raw = tmp_path / "kb" / "raw"
    ctx = multiprocessing.get_context("spawn")
    ready, release = ctx.Event(), ctx.Event()
    holder = ctx.Process(target=_hold_lock, args=(raw, ready, release))
    holder.start()
    assert ready.wait(4)

    class Manager:
        def __init__(self, **kwargs):
            pass

        def update_kb_status(self, **kwargs):
            pass

    class Adder:
        def __init__(self, **kwargs):
            pass

        def add_documents(self, *args, **kwargs):
            with raw_staging_lock(raw):
                return []

    class Initializer:
        def __init__(self, **kwargs):
            pass

        def create_directory_structure(self):
            pass

        def copy_documents(self, source_files):
            with raw_staging_lock(raw):
                return []

        async def process_documents(self):
            pass

    monkeypatch.setattr(manager_module, "KnowledgeBaseManager", Manager)
    monkeypatch.setattr(add_module, "DocumentAdder", Adder)
    monkeypatch.setattr(init_module, "KnowledgeBaseInitializer", Initializer)

    async def exercise():
        if entry == "add":
            task = asyncio.create_task(add_module.add_documents("kb", [], base_dir=str(tmp_path)))
        else:
            task = asyncio.create_task(
                init_module.initialize_knowledge_base("kb", [], base_dir=str(tmp_path))
            )
        await asyncio.sleep(0.2)
        responsive = not task.done()
        release.set()
        await task
        assert responsive

    try:
        asyncio.run(exercise())
    finally:
        release.set()
        holder.join(8)
        if holder.is_alive():
            holder.terminate()
            holder.join()
