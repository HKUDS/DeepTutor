"""Sandbox: backend selection, restricted subprocess exec, quota, level gating."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shlex
import signal
import sys
import tempfile
import time
import tracemalloc

import pytest

from deeptutor.services.sandbox.backends import (
    BwrapBackend,
    RestrictedSubprocessBackend,
    RunnerSidecarBackend,
    _BoundedTextCapture,
    _capture_limited,
    _communicate,
    _decode_process_output,
)
from deeptutor.services.sandbox.config import SandboxSettings, build_backend
from deeptutor.services.sandbox.quota import QuotaExceeded, UserExecQuota
from deeptutor.services.sandbox.service import SandboxService
from deeptutor.services.sandbox.spec import (
    ExecRequest,
    ExecResult,
    IsolationLevel,
    Mount,
    ResourceLimits,
)


def test_backend_selection_runner_url() -> None:
    from deeptutor.services.sandbox.backends import RunnerSidecarBackend

    settings = SandboxSettings(runner_url="http://sandbox-runner:8900")
    backend = build_backend(settings)
    assert isinstance(backend, RunnerSidecarBackend)
    assert backend.level is IsolationLevel.SYSTEM


def test_backend_selection_none_without_optin() -> None:
    # No runner, subprocess not allowed → no backend (on non-bwrap hosts).
    settings = SandboxSettings(runner_url="", allow_subprocess=False)
    backend = build_backend(settings)
    # On a Linux host with bwrap installed this could be BwrapBackend; the
    # invariant we assert is that subprocess fallback is NOT silently used.
    from deeptutor.services.sandbox.backends import RestrictedSubprocessBackend

    assert not isinstance(backend, RestrictedSubprocessBackend)


def test_backend_selection_subprocess_optin() -> None:
    settings = SandboxSettings(runner_url="", allow_subprocess=True)
    # build_backend prefers bwrap on Linux; force the subprocess path by
    # asserting only when no bwrap candidate is chosen.
    backend = build_backend(settings)
    assert backend is not None


def test_bwrap_binds_usr_local_when_available(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    usr = tmp_path / "usr"
    usr_local = tmp_path / "usr" / "local"
    missing = tmp_path / "missing"
    usr_local.mkdir(parents=True)

    monkeypatch.setattr(
        BwrapBackend,
        "_RO_SYSTEM_DIRS",
        (str(usr), str(usr_local), str(missing)),
    )

    argv = BwrapBackend(bwrap_path="bwrap")._build_argv(ExecRequest(command="true"))

    usr_index = argv.index(str(usr))
    assert argv[usr_index - 1 : usr_index + 2] == ["--ro-bind", str(usr), str(usr)]
    assert str(usr_local) in argv
    assert str(missing) not in argv


def _bwrap_setenv(argv: list[str]) -> dict[str, str]:
    return {
        argv[index + 1]: argv[index + 2] for index, item in enumerate(argv) if item == "--setenv"
    }


def test_bwrap_mounts_only_the_active_virtualenv_read_only(tmp_path) -> None:
    workspace = tmp_path / "workspace"
    venv = workspace / ".venv"
    (venv / "bin").mkdir(parents=True)
    existing_path = ["/custom/bin", "/usr/bin"]

    argv = BwrapBackend(venv_path=venv)._build_argv(
        ExecRequest(
            command="python -c 'import pptx'",
            env={"PATH": os.pathsep.join(existing_path), "VIRTUAL_ENV": "/untrusted"},
        )
    )
    resolved_venv = str(venv.resolve())
    ro_binds = [
        tuple(argv[index + 1 : index + 3]) for index, item in enumerate(argv) if item == "--ro-bind"
    ]
    env = _bwrap_setenv(argv)

    assert (resolved_venv, resolved_venv) in ro_binds
    assert (str(workspace.resolve()), str(workspace.resolve())) not in ro_binds
    assert env["VIRTUAL_ENV"] == resolved_venv
    assert env["PATH"].split(os.pathsep) == [str(venv.resolve() / "bin"), *existing_path]


def test_bwrap_mounts_only_the_uv_python_runtime_roots(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    venv = tmp_path / "workspace" / ".venv"
    # The interpreter discovers the active venv from the host's layout,
    # even when inspecting a Linux bwrap command on Windows.
    (venv / ("Scripts" if sys.platform == "win32" else "bin")).mkdir(parents=True)
    runtime = tmp_path / "uv" / "cpython-3.12.13-linux-x86_64"
    runtime_alias = tmp_path / "uv" / "cpython-3.12-linux-x86_64"
    (runtime / "bin").mkdir(parents=True)
    (runtime / "lib").mkdir()
    runtime_alias.symlink_to(runtime, target_is_directory=True)

    monkeypatch.setattr("sys.prefix", str(venv))
    monkeypatch.setattr("sys.base_prefix", str(runtime))
    monkeypatch.setattr("sys.base_exec_prefix", str(runtime))
    monkeypatch.setattr("sys._base_executable", str(runtime_alias / "bin" / "python3.12"))

    argv = BwrapBackend()._build_argv(ExecRequest(command="python -V"))
    ro_binds = [
        tuple(argv[index + 1 : index + 3]) for index, item in enumerate(argv) if item == "--ro-bind"
    ]

    resolved_runtime = str(runtime.resolve())
    assert (resolved_runtime, resolved_runtime) in ro_binds
    assert (resolved_runtime, str(runtime_alias.absolute())) in ro_binds
    assert (str(venv.resolve()), str(venv.resolve())) in ro_binds
    assert (str((tmp_path / "uv").resolve()), str((tmp_path / "uv").resolve())) not in ro_binds
    assert (str(tmp_path.resolve()), str(tmp_path.resolve())) not in ro_binds


def test_bwrap_virtualenv_mount_overrides_a_writable_parent_mount(tmp_path) -> None:
    workspace = tmp_path / "workspace"
    venv = workspace / ".venv"
    (venv / "bin").mkdir(parents=True)
    resolved_workspace = str(workspace.resolve())
    resolved_venv = str(venv.resolve())

    argv = BwrapBackend(venv_path=venv)._build_argv(
        ExecRequest(
            command="true",
            mounts=(Mount(resolved_workspace, resolved_workspace, read_only=False),),
        )
    )

    writable_index = argv.index(resolved_workspace)
    venv_index = argv.index(resolved_venv)
    assert argv[writable_index - 1 : writable_index + 2] == [
        "--bind",
        resolved_workspace,
        resolved_workspace,
    ]
    assert argv[venv_index - 1 : venv_index + 2] == [
        "--ro-bind",
        resolved_venv,
        resolved_venv,
    ]
    assert venv_index > writable_index


def test_bwrap_can_disable_virtualenv_inheritance() -> None:
    argv = BwrapBackend(inherit_virtualenv=False)._build_argv(
        ExecRequest(command="true", env={"PATH": "/custom/bin"})
    )
    env = _bwrap_setenv(argv)

    assert env == {"PATH": "/custom/bin"}


@pytest.mark.asyncio
async def test_restricted_subprocess_runs() -> None:
    backend = RestrictedSubprocessBackend()
    result = await backend.exec(ExecRequest(command="echo hello"))
    assert result.ok
    assert "hello" in result.stdout
    assert result.exit_code == 0


def test_restricted_subprocess_prefers_configured_virtualenv(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bare ``python``/``pip`` must resolve inside DeepTutor's own env.

    A Windows desktop install can inherit MSYS Python before the interpreter
    that launched DeepTutor.  That split makes ``pip install`` and the next
    ``python -c`` target different environments.
    """
    venv = tmp_path / "deeptutor-venv"
    bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
    bin_dir.mkdir(parents=True)
    monkeypatch.setenv("PATH", os.pathsep.join(["foreign-python", "system-tools"]))

    backend = RestrictedSubprocessBackend(venv_path=venv)
    env = backend._build_env({})

    assert env["VIRTUAL_ENV"] == str(venv.resolve())
    assert env["PATH"].split(os.pathsep)[0] == str(bin_dir.resolve())
    assert env["PATH"].split(os.pathsep).count(str(bin_dir.resolve())) == 1


def test_restricted_subprocess_request_path_keeps_virtualenv_first(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    venv = tmp_path / "deeptutor-venv"
    bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
    bin_dir.mkdir(parents=True)
    monkeypatch.setenv("PATH", "host-tools")

    backend = RestrictedSubprocessBackend(venv_path=venv)
    env = backend._build_env({"PATH": os.pathsep.join(["turn-tools", str(bin_dir)])})

    assert env["PATH"].split(os.pathsep) == [str(bin_dir.resolve()), "turn-tools"]


def test_restricted_subprocess_passes_the_windows_home_and_temp(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("USERPROFILE", "TEMP", "TMP"):
        monkeypatch.setenv(key, str(tmp_path / key.lower()))
    monkeypatch.setenv("DEEPTUTOR_TEST_PROVIDER_KEY", "not-for-model-code")

    env = RestrictedSubprocessBackend(inherit_virtualenv=False)._build_env({})

    assert env["USERPROFILE"] == str(tmp_path / "userprofile")
    assert env["TEMP"] == str(tmp_path / "temp")
    assert env["TMP"] == str(tmp_path / "tmp")
    assert "DEEPTUTOR_TEST_PROVIDER_KEY" not in env


@pytest.mark.skipif(sys.platform != "win32", reason="Windows home and temp resolution")
def test_restricted_subprocess_code_finds_home_and_temp_on_windows(tmp_path) -> None:
    probe = "from pathlib import Path; import tempfile; print(Path.home()); print(tempfile.gettempdir())"
    result = asyncio.run(
        RestrictedSubprocessBackend().exec(
            ExecRequest.of_argv([sys.executable, "-c", probe], workdir=str(tmp_path))
        )
    )

    assert result.exit_code == 0, result.stderr
    home, temp = result.stdout.strip().splitlines()
    assert home == str(Path.home())
    assert temp == tempfile.gettempdir()


def test_restricted_subprocess_passes_systemdrive_next_to_systemroot(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # SYSTEMROOT without SYSTEMDRIVE makes a Python installed from the
    # Microsoft Store drop a "%SystemDrive%" folder into the workdir.
    monkeypatch.setenv("SYSTEMDRIVE", "C:")
    monkeypatch.setenv("SYSTEMROOT", str(tmp_path / "systemroot"))

    env = RestrictedSubprocessBackend(inherit_virtualenv=False)._build_env({})

    assert env["SYSTEMDRIVE"] == "C:"
    assert env["SYSTEMROOT"] == str(tmp_path / "systemroot")


@pytest.mark.skipif(sys.platform != "win32", reason="Microsoft Store Python cache path")
def test_restricted_subprocess_code_leaves_no_systemdrive_folder_on_windows(tmp_path) -> None:
    result = asyncio.run(
        RestrictedSubprocessBackend().exec(
            ExecRequest.of_argv([sys.executable, "-c", "pass"], workdir=str(tmp_path))
        )
    )

    assert result.exit_code == 0, result.stderr
    assert not (tmp_path / "%SystemDrive%").exists()


def test_backends_inherit_the_conda_environment_that_launched_deeptutor(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A base Conda env has prefix == base_prefix but is still authoritative."""
    conda_env = tmp_path / "miniconda" / "envs" / "deeptutor"
    bin_dir = conda_env / ("Scripts" if sys.platform == "win32" else "bin")
    bin_dir.mkdir(parents=True)
    executable = bin_dir / ("python.exe" if sys.platform == "win32" else "python")
    executable.touch()

    monkeypatch.setattr(sys, "prefix", str(conda_env))
    monkeypatch.setattr(sys, "base_prefix", str(conda_env))
    monkeypatch.setattr(sys, "executable", str(executable))
    monkeypatch.setenv("PATH", "system-tools")

    subprocess_backend = RestrictedSubprocessBackend()
    env = subprocess_backend._build_env({})

    assert env["VIRTUAL_ENV"] == str(conda_env.resolve())
    assert env["PATH"].split(os.pathsep)[0] == str(bin_dir.resolve())

    if sys.platform != "win32":
        argv = BwrapBackend()._build_argv(ExecRequest(command="python3 -V"))
        resolved_env = str(conda_env.resolve())
        ro_binds = [
            tuple(argv[index + 1 : index + 3])
            for index, item in enumerate(argv)
            if item == "--ro-bind"
        ]
        assert (resolved_env, resolved_env) in ro_binds
        assert _bwrap_setenv(argv)["PATH"].split(os.pathsep)[0] == str(bin_dir.resolve())


def test_windows_process_output_falls_back_to_the_console_encoding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = "不是内部或外部命令"
    monkeypatch.setattr("deeptutor.services.sandbox.backends.sys.platform", "win32")
    monkeypatch.setattr(
        "deeptutor.services.sandbox.backends.locale.getpreferredencoding",
        lambda _do_setlocale=False: "gbk",
    )

    assert _decode_process_output(message.encode("gbk")) == message


def test_powershell_commands_default_to_utf8_files() -> None:
    command = RestrictedSubprocessBackend._powershell_command("Get-Content notes.md")

    assert "$PSDefaultParameterValues['*:Encoding'] = 'utf8'" in command
    assert command.endswith("; Get-Content notes.md")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell file encodings")
def test_windows_powershell_reads_and_writes_text_files_as_utf8(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows PowerShell 5.1, even on a PC where the backend would pick PowerShell 7.
    monkeypatch.setattr(
        RestrictedSubprocessBackend,
        "_powershell_executable",
        staticmethod(lambda: "powershell.exe"),
    )
    text = "Café 微积分"
    for name in ("read.md", "appended.md"):
        (tmp_path / name).write_text(f"{text}\n", encoding="utf-8")

    command = (
        f"Get-Content read.md; '{text}' > redirected.md; "
        f"'{text}' >> appended.md; Set-Content set.md '{text}'"
    )
    result = asyncio.run(
        RestrictedSubprocessBackend().exec(ExecRequest(command=command, workdir=str(tmp_path)))
    )

    assert result.exit_code == 0, result.stderr
    assert result.stdout.strip() == text
    # A UTF-8 file that 5.1 creates starts with a byte order mark.
    for name, lines in {"redirected.md": 1, "appended.md": 2, "set.md": 1}.items():
        assert (tmp_path / name).read_text(encoding="utf-8-sig").splitlines() == [text] * lines


@pytest.mark.asyncio
async def test_restricted_subprocess_timeout() -> None:
    backend = RestrictedSubprocessBackend()
    result = await backend.exec(ExecRequest(command="sleep 5", limits=ResourceLimits(timeout_s=1)))
    assert result.timed_out
    assert result.exit_code == 124


@pytest.mark.asyncio
async def test_restricted_subprocess_caps_output_while_draining_streams() -> None:
    backend = RestrictedSubprocessBackend()
    result = await backend.exec(
        ExecRequest.of_argv(
            [sys.executable, "-X", "utf8", "-c", "print('x' * 50_000, end='')"],
            limits=ResourceLimits(timeout_s=10, max_output_chars=1_000),
        )
    )

    assert result.ok
    assert result.stdout.startswith("x")
    assert result.stdout.endswith("x")
    assert "chars truncated" in result.stdout
    assert len(result.stdout) < 1_500


@pytest.mark.asyncio
async def test_restricted_subprocess_utf8_multibyte_char_truncation() -> None:
    backend = RestrictedSubprocessBackend()
    exact = await backend.exec(
        ExecRequest.of_argv(
            [sys.executable, "-X", "utf8", "-c", "print('中' * 100, end='')"],
            limits=ResourceLimits(timeout_s=10, max_output_chars=100),
        )
    )
    assert exact.ok
    assert exact.stdout == "中" * 100
    assert "\ufffd" not in exact.stdout

    overflow = await backend.exec(
        ExecRequest.of_argv(
            [sys.executable, "-X", "utf8", "-c", "print('中' * 150, end='')"],
            limits=ResourceLimits(timeout_s=10, max_output_chars=100),
        )
    )
    assert overflow.ok
    assert overflow.stdout == "中" * 50 + "\n\n... (50 chars truncated) ...\n\n" + "中" * 50
    assert "\ufffd" not in overflow.stdout

    emoji = await backend.exec(
        ExecRequest.of_argv(
            [sys.executable, "-X", "utf8", "-c", "print('🚀' * 50, end='')"],
            limits=ResourceLimits(timeout_s=10, max_output_chars=21),
        )
    )
    assert emoji.ok
    assert emoji.stdout == "🚀" * 10 + "\n\n... (29 chars truncated) ...\n\n" + "🚀" * 11
    assert "\ufffd" not in emoji.stdout


@pytest.mark.parametrize("chunk_size", [1, 2, 3, 7, 64])
def test_bounded_text_capture_utf8_chunk_boundaries_and_edge_budgets(chunk_size: int) -> None:
    payload = ("头部" + "中文测试内容" * 15 + "🚀🎉🔥" * 15 + "尾部").encode("utf-8")
    capture = _BoundedTextCapture(40)
    for start in range(0, len(payload), chunk_size):
        capture.feed(payload[start : start + chunk_size])
    result = capture.finalize()
    full = payload.decode("utf-8")
    assert result == f"{full[:20]}\n\n... ({len(full) - 40:,} chars truncated) ...\n\n{full[-20:]}"
    assert "\ufffd" not in result

    tiny = _BoundedTextCapture(1)
    tiny.feed(b"abcdef")
    assert tiny.finalize() == "\n\n... (5 chars truncated) ...\n\nf"

    trailing_incomplete = _BoundedTextCapture(100)
    trailing_incomplete.feed(b"ok\xe2\x82")
    assert trailing_incomplete.finalize() == _decode_process_output(b"ok\xe2\x82")


@pytest.mark.parametrize(
    "chunks",
    [[b"\xca\xbe\xc0\xfd"], [b"\xca\xbe", b"\xc0\xfd"], [b"\xca", b"\xbe", b"\xc0", b"\xfd"]],
)
def test_bounded_text_capture_windows_gbk_fallback_is_chunk_invariant(
    monkeypatch: pytest.MonkeyPatch,
    chunks: list[bytes],
) -> None:
    monkeypatch.setattr("deeptutor.services.sandbox.backends.sys.platform", "win32")
    monkeypatch.setattr(
        "deeptutor.services.sandbox.backends.locale.getpreferredencoding",
        lambda _do_setlocale=False: "gbk",
    )
    capture = _BoundedTextCapture(100)
    for chunk in chunks:
        capture.feed(chunk)
    assert capture.finalize() == "示例"


def test_bounded_text_capture_windows_gbk_truncation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("deeptutor.services.sandbox.backends.sys.platform", "win32")
    monkeypatch.setattr(
        "deeptutor.services.sandbox.backends.locale.getpreferredencoding",
        lambda _do_setlocale=False: "gbk",
    )
    payload = ("示例" * 80).encode("gbk")
    capture = _BoundedTextCapture(20)
    for start in range(0, len(payload), 3):
        capture.feed(payload[start : start + 3])
    result = capture.finalize()
    assert result == "示例" * 5 + "\n\n... (140 chars truncated) ...\n\n" + "示例" * 5
    assert "\ufffd" not in result


@pytest.mark.asyncio
async def test_capture_limited_preserves_nonpositive_limit_and_bounds_memory() -> None:
    reader_zero = asyncio.StreamReader()
    reader_zero.feed_data(b"hello world" * 100)
    reader_zero.feed_eof()
    assert await _capture_limited(reader_zero, 0) == ""

    class _ChunkedStream:
        def __init__(self, total_chunks: int) -> None:
            self._remaining = total_chunks
            self._head_sent = False
            self._tail_sent = False
            self._chunk = ("中" * 16_384).encode("utf-8")

        async def read(self, _n: int = -1) -> bytes:
            if not self._head_sent:
                self._head_sent = True
                return "头部标记".encode()
            if self._remaining > 0:
                self._remaining -= 1
                return self._chunk
            if not self._tail_sent:
                self._tail_sent = True
                return "尾部标记".encode()
            return b""

    tracemalloc.start()
    try:
        output = await _capture_limited(_ChunkedStream(160), 1_000)  # type: ignore[arg-type]
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert output.startswith("头部标记")
    assert output.endswith("尾部标记")
    assert "chars truncated" in output
    assert "\ufffd" not in output
    assert peak < 2 * 1024 * 1024


@pytest.mark.asyncio
async def test_restricted_subprocess_timeout_preserves_partial_output() -> None:
    backend = RestrictedSubprocessBackend()
    script = (
        "import sys, time; "
        "print('PARTIAL_OUT', flush=True); "
        "print('PARTIAL_ERR', file=sys.stderr, flush=True); "
        "time.sleep(10)"
    )
    started = time.monotonic()
    result = await backend.exec(
        ExecRequest.of_argv(
            [sys.executable, "-c", script],
            limits=ResourceLimits(timeout_s=1, max_output_chars=500),
        )
    )
    elapsed = time.monotonic() - started

    assert result.timed_out
    assert result.exit_code == 124
    assert elapsed < 4.5
    assert "PARTIAL_OUT" in result.stdout
    assert "PARTIAL_ERR" in result.stderr


@pytest.mark.asyncio
async def test_restricted_subprocess_timeout_flood_stays_bounded_and_fast() -> None:
    backend = RestrictedSubprocessBackend()
    script = (
        "import sys\n"
        "o = b'A' * 16384\n"
        "e = b'B' * 16384\n"
        "while True:\n"
        "    sys.stdout.buffer.write(o); sys.stdout.buffer.flush()\n"
        "    sys.stderr.buffer.write(e); sys.stderr.buffer.flush()\n"
    )
    started = time.monotonic()
    result = await backend.exec(
        ExecRequest.of_argv(
            [sys.executable, "-c", script],
            limits=ResourceLimits(timeout_s=1, max_output_chars=200),
        )
    )
    elapsed = time.monotonic() - started

    assert result.timed_out
    assert result.exit_code == 124
    assert elapsed < 4.5
    assert "A" in result.stdout
    assert "B" in result.stderr
    assert len(result.stdout) < 400
    assert len(result.stderr) < 400


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX setsid")
async def test_restricted_subprocess_timeout_does_not_hang_on_setsid_pipe_holder(
    tmp_path: Path,
) -> None:
    pidfile = tmp_path / "setsid.pid"
    parent = (
        "import subprocess, sys, time; from pathlib import Path; "
        "print('BEFORE_SETSID', flush=True); "
        "p = subprocess.Popen("
        "[sys.executable, '-c', 'import time; time.sleep(20)'], "
        "start_new_session=True); "
        f"Path({str(pidfile)!r}).write_text(str(p.pid)); "
        "time.sleep(20)"
    )
    backend = RestrictedSubprocessBackend()
    escaped_pid: int | None = None
    try:
        started = time.monotonic()
        result = await backend.exec(
            ExecRequest.of_argv(
                [sys.executable, "-c", parent],
                limits=ResourceLimits(timeout_s=1, max_output_chars=500),
            )
        )
        elapsed = time.monotonic() - started
        assert result.timed_out
        assert result.exit_code == 124
        assert elapsed < 4.5
        assert "BEFORE_SETSID" in result.stdout
        if pidfile.exists():
            escaped_pid = int(pidfile.read_text().strip())
    finally:
        if escaped_pid is not None:
            try:
                os.kill(escaped_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.asyncio
async def test_communicate_propagates_reader_exception_without_waiting_for_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    terminated = False

    class _FailingStream:
        async def read(self, _n: int = -1) -> bytes:
            raise RuntimeError("stream read failed")

    class _SlowProcess:
        def __init__(self) -> None:
            self.pid = 999_999
            self.returncode: int | None = None
            self.stdout = _FailingStream()
            self.stderr = None

        async def wait(self) -> int:
            await asyncio.sleep(10)
            self.returncode = 0
            return 0

    async def _fake_terminate(proc: _SlowProcess) -> None:
        nonlocal terminated
        terminated = True
        proc.returncode = -9

    monkeypatch.setattr(
        "deeptutor.services.sandbox.backends._terminate_process_tree", _fake_terminate
    )

    started = time.monotonic()
    with pytest.raises(RuntimeError, match="stream read failed"):
        await _communicate(_SlowProcess(), timeout_s=10, max_output_chars=100)  # type: ignore[arg-type]
    elapsed = time.monotonic() - started

    assert terminated is True
    assert elapsed < 2.0


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
async def test_restricted_subprocess_timeout_kills_descendants(tmp_path) -> None:
    pid_file = tmp_path / "background.pid"
    command = f"sleep 30 & echo $! > {shlex.quote(str(pid_file))}; sleep 30"
    backend = RestrictedSubprocessBackend()

    result = await backend.exec(ExecRequest(command=command, limits=ResourceLimits(timeout_s=1)))

    assert result.timed_out
    assert result.exit_code == 124
    child_pid = int(pid_file.read_text().strip())
    for _ in range(40):
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.05)
    else:
        pytest.fail("sandbox timeout left a descendant process running")


@pytest.mark.asyncio
async def test_service_disabled_when_no_backend() -> None:
    svc = SandboxService(SandboxSettings(runner_url="", allow_subprocess=False))
    # Force the "no backend" branch deterministically.
    svc._backend = None
    assert await svc.isolation_level() is IsolationLevel.OFF
    result = await svc.run(ExecRequest(command="echo hi"), user_id="u1")
    assert not result.ok
    assert result.error


@pytest.mark.asyncio
async def test_service_runs_with_subprocess() -> None:
    svc = SandboxService(SandboxSettings(allow_subprocess=True))
    svc._backend = RestrictedSubprocessBackend()
    result = await svc.run(ExecRequest(command="echo sandboxed"), user_id="u1")
    assert "sandboxed" in result.stdout


_LOOPBACK_STDERR = "bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted\n"


@pytest.mark.asyncio
async def test_bwrap_health_treats_loopback_denial_as_unhealthy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bwrap probe that exits 1 with empty ``error`` is not healthy (#1516)."""
    backend = BwrapBackend()
    monkeypatch.setattr(
        "deeptutor.services.sandbox.backends.shutil.which",
        lambda _name: "/usr/bin/bwrap",
    )

    async def fake_exec(_request: ExecRequest) -> ExecResult:
        return ExecResult(stderr=_LOOPBACK_STDERR, exit_code=1)

    monkeypatch.setattr(backend, "exec", fake_exec)

    healthy, detail = await backend.health()
    assert healthy is False
    assert "RTM_NEWADDR" in detail
    assert "Operation not permitted" in detail


@pytest.mark.asyncio
async def test_service_falls_back_to_subprocess_when_bwrap_unhealthy() -> None:
    """``sandbox_allow_subprocess`` must recover partner/file exec when bwrap cannot run."""
    svc = SandboxService(SandboxSettings(allow_subprocess=True))

    class UnhealthyBwrap(BwrapBackend):
        async def health(self) -> tuple[bool, str]:
            return False, _LOOPBACK_STDERR.strip()

    svc._backend = UnhealthyBwrap()

    assert await svc.isolation_level() is IsolationLevel.APPLICATION
    assert isinstance(svc._backend, RestrictedSubprocessBackend)
    result = await svc.run(ExecRequest(command="echo recovered"), user_id="u1")
    assert "recovered" in result.stdout


@pytest.mark.asyncio
async def test_service_surfaces_bwrap_failure_when_subprocess_disallowed() -> None:
    svc = SandboxService(SandboxSettings(allow_subprocess=False))

    class UnhealthyBwrap(BwrapBackend):
        async def health(self) -> tuple[bool, str]:
            return False, _LOOPBACK_STDERR.strip()

    svc._backend = UnhealthyBwrap()

    assert await svc.isolation_level() is IsolationLevel.OFF
    assert isinstance(svc._backend, UnhealthyBwrap)
    result = await svc.run(ExecRequest(command="echo hi"), user_id="u1")
    assert not result.ok
    assert "RTM_NEWADDR" in result.error


@pytest.mark.asyncio
async def test_service_does_not_fallback_from_unhealthy_runner() -> None:
    """A down runner sidecar must not start executing untrusted shell in-process."""
    svc = SandboxService(SandboxSettings(allow_subprocess=True))

    class UnhealthyRunner(RunnerSidecarBackend):
        async def health(self) -> tuple[bool, str]:
            return False, "runner unreachable"

    svc._backend = UnhealthyRunner("http://sandbox-runner:8900")

    assert await svc.isolation_level() is IsolationLevel.OFF
    assert isinstance(svc._backend, UnhealthyRunner)


@pytest.mark.asyncio
async def test_quota_rate_limit() -> None:
    quota = UserExecQuota(max_concurrent=5, max_per_minute=2)
    async with await quota.acquire("u1"):
        pass
    async with await quota.acquire("u1"):
        pass
    with pytest.raises(QuotaExceeded):
        await quota.acquire("u1")
    # a different user is unaffected
    async with await quota.acquire("u2"):
        pass


@pytest.mark.asyncio
async def test_quota_concurrency_limit() -> None:
    quota = UserExecQuota(max_concurrent=1, max_per_minute=100)
    lease = await quota.acquire("u1")
    with pytest.raises(QuotaExceeded):
        await quota.acquire("u1")
    await lease.__aexit__(None, None, None)
    # slot freed
    async with await quota.acquire("u1"):
        pass


def test_exec_result_render_truncates() -> None:
    result = ExecResult(stdout="x" * 1000, exit_code=0)
    rendered = result.render(max_chars=100)
    assert "truncated" in rendered
    assert len(rendered) < 400


def test_exec_result_render_error() -> None:
    assert "boom" in ExecResult(error="boom").render(100)


def test_runner_server_validates_request_shape() -> None:
    from deeptutor.services.sandbox.runner import server

    assert "command" in server.execute({})["error"]
    assert "workdir" in server.execute({"command": "true", "workdir": 123})["error"]
    assert "env" in server.execute({"command": "true", "env": ["bad"]})["error"]
    assert "mounts" in server.execute({"command": "true", "mounts": {"bad": True}})["error"]
    assert "limits" in server.execute({"command": "true", "limits": ["bad"]})["error"]


def test_runner_server_executes_and_truncates_output() -> None:
    from deeptutor.services.sandbox.runner import server

    result = server.execute(
        {
            "command": "python -c \"print('x' * 200)\"",
            "limits": {"timeout_s": 5, "max_output_chars": 40},
        }
    )

    assert result["exit_code"] == 0
    assert result["error"] == ""
    assert "truncated" in result["stdout"]
    assert len(result["stdout"]) < 120


def test_runner_server_rejects_workdir_outside_allowed_roots(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.sandbox.runner import server

    allowed = tmp_path / "workspace"
    allowed.mkdir()
    monkeypatch.setattr(server, "_ALLOWED_WORKDIR_ROOTS", [str(allowed)])

    outside = server.execute({"command": "true", "workdir": str(tmp_path / "elsewhere")})
    assert "outside the shared workspace roots" in outside["error"]

    # Symlinks that point out of the allowed tree must not slip through.
    sneaky = allowed / "link"
    sneaky.symlink_to(tmp_path)
    via_link = server.execute({"command": "true", "workdir": str(sneaky)})
    assert "outside the shared workspace roots" in via_link["error"]

    inside = server.execute(
        {"command": "true", "workdir": str(allowed), "limits": {"timeout_s": 5}}
    )
    assert inside["error"] == ""
    assert inside["exit_code"] == 0
