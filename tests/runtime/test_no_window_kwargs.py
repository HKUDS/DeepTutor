"""Windows helpers spawn console children without visible console windows."""

from __future__ import annotations

import pytest

from deeptutor.services.sandbox import backends
from deeptutor.services.sandbox.spec import ExecRequest, ExecResult
from deeptutor.utils import process as runtime_process

CREATE_NO_WINDOW = 0x08000000


def test_no_window_kwargs_is_empty_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime_process.sys, "platform", "linux")
    assert runtime_process.no_window_kwargs() == {}


def test_no_window_kwargs_hides_console_children_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime_process.sys, "platform", "win32")
    monkeypatch.setattr(
        runtime_process.subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW, raising=False
    )
    assert runtime_process.no_window_kwargs() == {"creationflags": CREATE_NO_WINDOW}


def test_no_window_kwargs_without_windows_constant_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime_process.sys, "platform", "win32")
    monkeypatch.delattr(runtime_process.subprocess, "CREATE_NO_WINDOW", raising=False)
    assert runtime_process.no_window_kwargs() == {}


@pytest.mark.asyncio
async def test_windows_sandbox_exec_hides_the_powershell_console(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def fake_spawn(*args: object, **kwargs: object) -> object:
        captured["args"] = args
        captured["kwargs"] = kwargs
        return object()

    async def fake_communicate(process: object, timeout_s: float, max_chars: int) -> ExecResult:
        return ExecResult(stdout="ok")

    monkeypatch.setattr(backends.sys, "platform", "win32")
    monkeypatch.setattr(
        runtime_process.subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW, raising=False
    )
    # Executable discovery uses the host platform. Only emulate the child command
    # and creation flags here, without asking a POSIX host to resolve a Windows PATH.
    monkeypatch.setattr(
        backends.RestrictedSubprocessBackend, "_powershell_executable", staticmethod(lambda: "pwsh")
    )
    monkeypatch.setattr(backends.asyncio, "create_subprocess_exec", fake_spawn)
    monkeypatch.setattr(backends, "_communicate", fake_communicate)

    result = await backends.RestrictedSubprocessBackend().exec(ExecRequest(command="echo hi"))

    assert result.stdout == "ok", result.error
    argv = captured["args"]
    assert isinstance(argv, tuple) and argv[0] == "pwsh"
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["creationflags"] == CREATE_NO_WINDOW


def test_standalone_runner_needs_only_the_standard_library(tmp_path) -> None:
    from pathlib import Path
    import subprocess
    import sys

    runner = Path(__file__).resolve().parents[2] / "deeptutor/services/sandbox/runner/server.py"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            "import runpy, sys; runpy.run_path(sys.argv[1])",
            str(runner),
        ],
        cwd=tmp_path,
        check=True,
        timeout=10,
    )
