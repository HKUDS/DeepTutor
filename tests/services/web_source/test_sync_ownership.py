"""Cancellation must not make live deletion workers invisible to other syncs."""

import asyncio
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from deeptutor.services.web_source.ownership import SyncBusyError, SyncOwnership


@pytest.mark.asyncio
async def test_active_removal_caller_receives_result_and_error(tmp_path):
    def fail():
        raise OSError("removal failed")

    async with SyncOwnership(tmp_path / "kb") as owner:
        assert await owner.remove(str, 42) == "42"
        with pytest.raises(OSError, match="removal failed"):
            await owner.remove(fail)


@pytest.mark.asyncio
async def test_cancelled_removal_keeps_cross_process_ownership_until_late_failure(tmp_path):
    entered = asyncio.Event()
    release = threading.Event()
    finished = asyncio.Event()
    loop = asyncio.get_running_loop()
    errors = []
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: errors.append(context))

    def removal():
        try:
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5)
            raise OSError("late removal failure")
        finally:
            loop.call_soon_threadsafe(finished.set)

    async def run():
        async with SyncOwnership(tmp_path / "kb") as owner:
            await owner.remove(removal)

    task = asyncio.create_task(run())
    try:
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        with pytest.raises(SyncBusyError):
            async with SyncOwnership(tmp_path / "kb"):
                pytest.fail("same-KB retry acquired ownership while removal still runs")
        script = """
import asyncio, sys
from pathlib import Path
from deeptutor.services.web_source.ownership import SyncBusyError, SyncOwnership
async def main():
    try:
        async with SyncOwnership(Path(sys.argv[1])):
            raise AssertionError('another process acquired a live sync lease')
    except SyncBusyError:
        pass
asyncio.run(main())
"""
        child = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-c", script, str(tmp_path / "kb")],
            cwd=Path(__file__).resolve().parents[3],
            env={**os.environ, "PYTHONUTF8": "1"},
            capture_output=True,
            timeout=5,
        )
        assert child.returncode == 0, child.stderr.decode(errors="replace")
    finally:
        release.set()
        await asyncio.wait_for(finished.wait(), 2)
        await asyncio.sleep(0.02)
        loop.set_exception_handler(previous_handler)
    assert not errors
    async with SyncOwnership(tmp_path / "kb"):
        pass


@pytest.mark.asyncio
async def test_cancellation_during_acquisition_does_not_leak_a_late_lock(tmp_path, monkeypatch):
    started = asyncio.Event()
    finished = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    original = SyncOwnership._acquire

    def acquire(owner):
        try:
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            original(owner)
        finally:
            loop.call_soon_threadsafe(finished.set)

    monkeypatch.setattr(SyncOwnership, "_acquire", acquire)

    async def run():
        async with SyncOwnership(tmp_path / "kb"):
            pytest.fail("cancelled acquisition entered the sync")

    task = asyncio.create_task(run())
    try:
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        await asyncio.wait_for(finished.wait(), 2)
    monkeypatch.setattr(SyncOwnership, "_acquire", original)
    async with SyncOwnership(tmp_path / "kb"):
        pass


@pytest.mark.asyncio
async def test_other_knowledge_bases_can_sync_while_one_is_busy(tmp_path):
    async with SyncOwnership(tmp_path / "first"):
        async with SyncOwnership(tmp_path / "second"):
            pass
