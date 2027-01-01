"""Tests for subagent subprocess env scrubbing, POSIX group teardown, and cwd boundaries."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from deeptutor.services.subagent.process import (
    SubagentBoundaryError,
    scrubbed_parent_env,
    stream_process_lines,
    validate_subagent_cwd,
)


def test_scrubbed_parent_env_strips_host_secrets_and_keeps_cli_runtime() -> None:
    base = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/tmp/home",
        "ANTHROPIC_API_KEY": "cli-runtime-dummy",
        "DEEPTUTOR_AUTH_SECRET": "host-secret-dummy",
        "DEEPTUTOR_DB_PASSWORD": "host-db-dummy",
        "DATABASE_URL": "postgresql://local/test",
        "JWT_SECRET_KEY": "jwt-dummy",
        "POCKETBASE_ADMIN_TOKEN": "pb-dummy",
        "FEISHU_APP_SECRET": "feishu-dummy",
    }
    cleaned = scrubbed_parent_env(
        extra_env={"DEEPTUTOR_EXPLICIT": "allowed-override"},
        base_env=base,
    )

    assert cleaned["PATH"] == "/usr/bin:/bin"
    assert cleaned["HOME"] == "/tmp/home"
    assert cleaned["ANTHROPIC_API_KEY"] == "cli-runtime-dummy"
    assert cleaned["DEEPTUTOR_EXPLICIT"] == "allowed-override"
    for leaked in (
        "DEEPTUTOR_AUTH_SECRET",
        "DEEPTUTOR_DB_PASSWORD",
        "DATABASE_URL",
        "JWT_SECRET_KEY",
        "POCKETBASE_ADMIN_TOKEN",
        "FEISHU_APP_SECRET",
    ):
        assert leaked not in cleaned


def test_validate_subagent_cwd_blocks_traversal_and_symlink_escape(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    inside = allowed / "subdir"
    inside.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    escape_link = allowed / "escape"
    escape_link.symlink_to(outside)

    assert validate_subagent_cwd(str(inside), allowed_roots=[allowed]) == str(inside.resolve())

    with pytest.raises(SubagentBoundaryError):
        validate_subagent_cwd(str(outside), allowed_roots=[allowed])

    with pytest.raises(SubagentBoundaryError):
        validate_subagent_cwd(str(inside / ".." / ".." / "outside"), allowed_roots=[allowed])

    with pytest.raises(SubagentBoundaryError):
        validate_subagent_cwd(str(escape_link), allowed_roots=[allowed])


@pytest.mark.asyncio
async def test_stream_process_lines_scrubs_parent_env_for_child(monkeypatch) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOST_SECRET_TEST", "do-not-leak")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///secret")
    script = (
        "import os; "
        "print(os.environ.get('DEEPTUTOR_HOST_SECRET_TEST', 'ABSENT')); "
        "print(os.environ.get('DATABASE_URL', 'ABSENT')); "
        "print(os.environ.get('EXPLICIT_CHILD_FLAG', 'ABSENT'))"
    )
    lines = [
        line
        async for channel, line in stream_process_lines(
            [sys.executable, "-c", script],
            env={"EXPLICIT_CHILD_FLAG": "present"},
        )
        if channel == "stdout"
    ]
    assert lines == ["ABSENT", "ABSENT", "present"]


def test_signal_process_tree_without_killpg_terminates_child(monkeypatch) -> None:
    from deeptutor.services.subagent import process

    child = Mock(pid=123)
    monkeypatch.setattr(process, "os", SimpleNamespace(name="posix"))

    process._signal_process_tree(child, process.signal.SIGTERM)

    child.terminate.assert_called_once_with()


@pytest.mark.asyncio
async def test_model_probe_without_sigkill_still_reaps_child(monkeypatch) -> None:
    from deeptutor.services.subagent import models

    child = Mock(pid=123, returncode=None, wait=AsyncMock(return_value=0))
    killpg = Mock()
    monkeypatch.setattr(models, "os", SimpleNamespace(name="posix", killpg=killpg))
    monkeypatch.setattr(models, "signal", SimpleNamespace())

    await models._terminate_subprocess(child)

    killpg.assert_not_called()
    child.kill.assert_called_once_with()
    child.wait.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups only")
async def test_stream_process_lines_terminates_grandchild_group_on_cancel(
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "grandchild.pid"
    script = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "print('READY', flush=True)\n"
        "time.sleep(60)\n"
    )

    ready = asyncio.Event()

    async def _runner() -> None:
        async for channel, line in stream_process_lines([sys.executable, "-c", script]):
            if channel == "stdout" and line == "READY":
                ready.set()

    task = asyncio.create_task(_runner())
    await asyncio.wait_for(ready.wait(), timeout=10.0)
    grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # Poll briefly for kernel reaping of the grandchild PID.
    deadline = time.monotonic() + 5.0
    alive = True
    while time.monotonic() < deadline:
        try:
            os.kill(grandchild_pid, 0)
        except ProcessLookupError:
            alive = False
            break
        await asyncio.sleep(0.05)

    assert not alive, f"Grandchild PID {grandchild_pid} leaked after process-group teardown"
