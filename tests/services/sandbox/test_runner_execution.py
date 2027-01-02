"""Behavioral tests for sandbox runner bounded capture and process-group cleanup."""

from __future__ import annotations

import codecs
import io
import os
from pathlib import Path
import selectors
import shlex
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deeptutor.services.sandbox.runner import server as runner_server


def _capture_in_chunks(data: bytes, chunk_size: int, max_chars: int) -> str:
    capture = runner_server._BoundedTextCapture(max_chars)
    for start in range(0, len(data), chunk_size):
        capture.feed(data[start : start + chunk_size])
    return capture.finalize()


def _full_universal_decode(data: bytes) -> str:
    utf8 = codecs.getincrementaldecoder("utf-8")(errors="replace")
    nl = io.IncrementalNewlineDecoder(None, translate=True)
    return nl.decode(utf8.decode(data, final=True), final=True)


def _pid_is_running(pid: int) -> bool:
    """Return True if *pid* exists and is not a zombie."""
    proc_stat = Path(f"/proc/{pid}/stat")
    if proc_stat.exists():
        try:
            content = proc_stat.read_text(encoding="utf-8", errors="replace")
            state = content.rsplit(")", 1)[1].strip().split()[0]
            return state != "Z"
        except (OSError, IndexError):
            pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_until_not_running(pid: int, timeout_s: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _pid_is_running(pid):
            return True
        time.sleep(0.05)
    return not _pid_is_running(pid)


def _force_kill_pid(pid: int) -> None:
    for sig in (signal.SIGKILL,):
        try:
            os.kill(pid, sig)
        except OSError:
            pass


# ── _BoundedTextCapture equivalence & edge cases ──────────────────────────


@pytest.mark.parametrize("max_chars", [1, 2, 3, 40, 101])
@pytest.mark.parametrize("chunk_size", [1, 2, 3, 7, 64, 1024])
@pytest.mark.parametrize(
    "payload",
    [
        b"a" * 101,
        b"a" * 102,
        ("hello world\r\n" + "中文测试内容" * 30 + "🚀🎉🔥💡" * 35 + "\r").encode("utf-8"),
        b"prefix\r\n" + b"x" * 250 + b"\xff\xfe" + b"tail\r",
        b"start-" + b"0123456789" * 20 + b"\xe2\x82",  # trailing incomplete UTF-8
    ],
)
def test_bounded_text_capture_matches_full_truncation(
    payload: bytes,
    chunk_size: int,
    max_chars: int,
) -> None:
    expected = runner_server._truncate_head_tail(_full_universal_decode(payload), max_chars)
    actual = _capture_in_chunks(payload, chunk_size, max_chars)
    assert actual == expected


def test_truncate_head_tail_edge_budgets() -> None:
    assert runner_server._truncate_head_tail("abcdef", 1) == (
        "\n\n... (5 chars truncated) ...\n\n" + "f"
    )
    assert runner_server._truncate_head_tail("abcdef", 2) == (
        "a\n\n... (4 chars truncated) ...\n\nf"
    )
    assert runner_server._truncate_head_tail("abcdef", 3) == (
        "a\n\n... (3 chars truncated) ...\n\nef"
    )
    assert runner_server._truncate_head_tail("abc", 3) == "abc"


def test_bounded_text_capture_universal_newlines_and_final_flush() -> None:
    # Split CRLF across chunk boundary + standalone CR + trailing CR + incomplete UTF-8
    capture = runner_server._BoundedTextCapture(100)
    capture.feed(b"line1\r")
    capture.feed(b"\nline2\rline3")
    capture.feed(b"\xe2\x82")  # incomplete 3-byte UTF-8 sequence
    assert capture.finalize() == "line1\nline2\nline3\ufffd"

    trailing_cr = runner_server._BoundedTextCapture(100)
    trailing_cr.feed(b"abc\r")
    assert trailing_cr.finalize() == "abc\n"


def test_bounded_text_capture_enforces_hard_ceiling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_server, "_MAX_CAPTURE_CHARS", 120)
    result = runner_server.execute(
        {
            "command": "unused",
            "argv": [sys.executable, "-c", "print('a' * 500, end='')"],
            "limits": {"timeout_s": 5, "max_output_chars": 10_000_000},
        }
    )
    assert result["error"] == ""
    assert result["exit_code"] == 0
    assert "380 chars truncated" in result["stdout"]
    assert result["stdout"].startswith("a" * 60)
    assert result["stdout"].endswith("a" * 60)


# ── Dual-stream & timeout execution behavior ──────────────────────────────


def test_runner_concurrent_stdout_and_stderr_large_output() -> None:
    # Write 2 MiB to BOTH stdout and stderr in interleaved chunks (well above 64 KiB pipe buffer).
    script = (
        "import sys; "
        "chunk_o = 'O' * 32768; chunk_e = 'E' * 32768; "
        "sys.stdout.write('HEAD_OUT\\n'); sys.stderr.write('HEAD_ERR\\n'); "
        "[ (sys.stdout.write(chunk_o), sys.stderr.write(chunk_e)) for _ in range(64) ]; "
        "sys.stdout.write('\\nTAIL_OUT'); sys.stderr.write('\\nTAIL_ERR')"
    )
    result = runner_server.execute(
        {
            "command": "unused",
            "argv": [sys.executable, "-c", script],
            "limits": {"timeout_s": 15, "max_output_chars": 1_000},
        }
    )
    assert result["error"] == ""
    assert result["timed_out"] is False
    assert result["exit_code"] == 0
    assert result["stdout"].startswith("HEAD_OUT\n")
    assert result["stdout"].endswith("\nTAIL_OUT")
    assert "chars truncated" in result["stdout"]
    assert result["stderr"].startswith("HEAD_ERR\n")
    assert result["stderr"].endswith("\nTAIL_ERR")
    assert "chars truncated" in result["stderr"]


def test_runner_dual_stream_continuous_flood_times_out_fairly() -> None:
    script = (
        "import sys\n"
        "o = b'A' * 16384\n"
        "e = b'B' * 16384\n"
        "while True:\n"
        "    sys.stdout.buffer.write(o); sys.stdout.buffer.flush()\n"
        "    sys.stderr.buffer.write(e); sys.stderr.buffer.flush()\n"
    )
    started = time.monotonic()
    result = runner_server.execute(
        {
            "command": "unused",
            "argv": [sys.executable, "-c", script],
            "limits": {"timeout_s": 1, "max_output_chars": 200},
        }
    )
    elapsed = time.monotonic() - started
    assert result["timed_out"] is True
    assert result["exit_code"] == 124
    assert result["error"] == ""
    assert elapsed < 4.5
    assert "A" in result["stdout"]
    assert "B" in result["stderr"]


def test_runner_timeout_preserves_partial_output() -> None:
    script = (
        "import sys, time; "
        "print('PARTIAL_OUT', flush=True); "
        "print('PARTIAL_ERR', file=sys.stderr, flush=True); "
        "time.sleep(10)"
    )
    result = runner_server.execute(
        {
            "command": "unused",
            "argv": [sys.executable, "-c", script],
            "limits": {"timeout_s": 1, "max_output_chars": 500},
        }
    )
    assert result["timed_out"] is True
    assert result["exit_code"] == 124
    assert result["error"] == ""
    assert "PARTIAL_OUT" in result["stdout"]
    assert "PARTIAL_ERR" in result["stderr"]


def test_runner_nonzero_exit_and_exit_124_not_marked_timed_out() -> None:
    res = runner_server.execute(
        {
            "command": "unused",
            "argv": [sys.executable, "-c", "import sys; print('bye'); sys.exit(124)"],
            "limits": {"timeout_s": 5},
        }
    )
    assert res["error"] == ""
    assert res["timed_out"] is False
    assert res["exit_code"] == 124
    assert res["stdout"].strip() == "bye"


def test_runner_missing_argv_executable_returns_runner_error() -> None:
    res = runner_server.execute(
        {
            "command": "nonexistent-binary-for-deeptutor-test",
            "argv": ["/definitely/missing/deeptutor-runner-binary"],
            "limits": {"timeout_s": 5},
        }
    )
    assert res["error"]
    assert res["timed_out"] is False
    assert res["exit_code"] == 0


# ── POSIX process-group cleanup & extreme lifecycle scenarios ─────────────


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_runner_timeout_kills_shell_descendants(tmp_path: Path) -> None:
    pidfile = tmp_path / "bg.pid"
    cmd = f"sleep 20 & echo $! > {shlex.quote(str(pidfile))}; sleep 20"
    child_pid: int | None = None
    try:
        res = runner_server.execute({"command": cmd, "limits": {"timeout_s": 1}})
        assert res["timed_out"] is True
        assert res["exit_code"] == 124
        child_pid = int(pidfile.read_text().strip())
        assert _wait_until_not_running(child_pid), "shell background descendant survived timeout"
    finally:
        if child_pid is not None:
            _force_kill_pid(child_pid)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_runner_timeout_kills_argv_grandchildren(tmp_path: Path) -> None:
    pidfile = tmp_path / "grandchild.pid"
    parent = (
        "import subprocess, sys, time; from pathlib import Path; "
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)']); "
        f"Path({str(pidfile)!r}).write_text(str(p.pid)); "
        "time.sleep(20)"
    )
    grandchild_pid: int | None = None
    try:
        res = runner_server.execute(
            {
                "command": "unused",
                "argv": [sys.executable, "-c", parent],
                "limits": {"timeout_s": 1},
            }
        )
        assert res["timed_out"] is True
        assert res["exit_code"] == 124
        grandchild_pid = int(pidfile.read_text().strip())
        assert _wait_until_not_running(grandchild_pid), "argv grandchild survived timeout"
    finally:
        if grandchild_pid is not None:
            _force_kill_pid(grandchild_pid)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_runner_parent_exits_while_same_group_child_holds_pipe(tmp_path: Path) -> None:
    pidfile = tmp_path / "holder.pid"
    parent = (
        "import subprocess, sys; from pathlib import Path; "
        "p = subprocess.Popen([sys.executable, '-c', 'import time; print(\"HOLD\", flush=True); time.sleep(20)']); "
        f"Path({str(pidfile)!r}).write_text(str(p.pid)); "
        "sys.exit(0)"
    )
    holder_pid: int | None = None
    try:
        started = time.monotonic()
        res = runner_server.execute(
            {
                "command": "unused",
                "argv": [sys.executable, "-c", parent],
                "limits": {"timeout_s": 1},
            }
        )
        elapsed = time.monotonic() - started
        assert res["timed_out"] is True
        assert res["exit_code"] == 124
        assert "HOLD" in res["stdout"]
        assert elapsed < 4.5
        holder_pid = int(pidfile.read_text().strip())
        assert _wait_until_not_running(holder_pid), "pipe-holding descendant survived timeout"
    finally:
        if holder_pid is not None:
            _force_kill_pid(holder_pid)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_runner_pipes_eof_early_while_process_keeps_sleeping(tmp_path: Path) -> None:
    pidfile = tmp_path / "sleeper.pid"
    script = (
        "import os, time; from pathlib import Path; "
        f"Path({str(pidfile)!r}).write_text(str(os.getpid())); "
        "os.close(1); os.close(2); "
        "time.sleep(20)"
    )
    pid: int | None = None
    try:
        started = time.monotonic()
        res = runner_server.execute(
            {
                "command": "unused",
                "argv": [sys.executable, "-c", script],
                "limits": {"timeout_s": 1},
            }
        )
        elapsed = time.monotonic() - started
        assert res["timed_out"] is True
        assert res["exit_code"] == 124
        assert elapsed < 4.5
        pid = int(pidfile.read_text().strip())
        assert _wait_until_not_running(pid), "process survived after early pipe EOF timeout"
    finally:
        if pid is not None:
            _force_kill_pid(pid)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX setsid")
def test_runner_setsid_descendant_holding_pipe_returns_bounded(tmp_path: Path) -> None:
    pidfile = tmp_path / "setsid.pid"
    parent = (
        "import subprocess, sys, time; from pathlib import Path; "
        "p = subprocess.Popen("
        "[sys.executable, '-c', 'import time; time.sleep(20)'], "
        "start_new_session=True); "
        f"Path({str(pidfile)!r}).write_text(str(p.pid)); "
        "time.sleep(20)"
    )
    escaped_pid: int | None = None
    try:
        started = time.monotonic()
        res = runner_server.execute(
            {
                "command": "unused",
                "argv": [sys.executable, "-c", parent],
                "limits": {"timeout_s": 1},
            }
        )
        elapsed = time.monotonic() - started
        assert res["timed_out"] is True
        assert res["exit_code"] == 124
        assert elapsed < 4.5
        if pidfile.exists():
            escaped_pid = int(pidfile.read_text().strip())
    finally:
        if escaped_pid is not None:
            _force_kill_pid(escaped_pid)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX selector path")
def test_runner_selector_midflight_error_cleans_child_and_fds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spawned_pids: list[int] = []
    real_popen = subprocess.Popen

    def _tracking_popen(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        proc = real_popen(*args, **kwargs)  # type: ignore[call-overload]
        spawned_pids.append(proc.pid)
        return proc

    class _BoomSelector(selectors.DefaultSelector):
        def register(self, fileobj: object, events: int, data: object = None):
            raise RuntimeError("injected selector failure")

    fd_dir = Path("/proc/self/fd")
    fds_before = len(list(fd_dir.iterdir())) if fd_dir.is_dir() else None

    monkeypatch.setattr(runner_server.subprocess, "Popen", _tracking_popen)
    monkeypatch.setattr(runner_server.selectors, "DefaultSelector", _BoomSelector)

    with pytest.raises(RuntimeError, match="injected selector failure"):
        runner_server._run_managed_process_posix(
            [sys.executable, "-c", "import time; time.sleep(20)"],
            use_shell=False,
            cwd=None,
            env={"PATH": os.environ.get("PATH", "")},
            preexec_fn=None,
            timeout_s=5,
            max_output_chars=100,
        )

    assert spawned_pids
    assert _wait_until_not_running(spawned_pids[0]), "child was not terminated on selector error"
    if fds_before is not None:
        fds_after = len(list(fd_dir.iterdir()))
        assert fds_after <= fds_before + 1


def test_runner_cleanup_deadline_exhausted_does_not_reopen_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When cleanup_deadline is exhausted, wait uses timeout=0 and never overwrites timed_out."""
    wait_timeouts: list[float] = []

    class _FakePipe:
        def __init__(self, fd: int) -> None:
            self._fd = fd
            self.closed = False

        def fileno(self) -> int:
            return self._fd

        def close(self) -> None:
            self.closed = True

    class _FakeProc:
        def __init__(self) -> None:
            self.pid = 999_999
            self.returncode: int | None = None
            self.stdout = _FakePipe(101)
            self.stderr = _FakePipe(102)

        def poll(self) -> int | None:
            return self.returncode

        def kill(self) -> None:
            return None

        def wait(self, timeout: float | None = None) -> int:
            wait_timeouts.append(-1.0 if timeout is None else timeout)
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout or 0.0)

    class _FakeSelector:
        def __init__(self) -> None:
            self._map: dict[int, object] = {}
            self.closed = False

        def register(self, fileobj: object, events: int, data: object = None) -> None:
            self._map[id(fileobj)] = type("Key", (), {"fileobj": fileobj, "data": data})()

        def unregister(self, fileobj: object) -> None:
            self._map.pop(id(fileobj), None)

        def get_map(self) -> dict[int, object]:
            return self._map

        def select(self, timeout: float | None = None) -> list[object]:
            return []

        def close(self) -> None:
            self.closed = True

    # Monotonic clock: start=0, phase1 check=2.0 (timeout!), cleanup_deadline=4.0,
    # then jump past cleanup_deadline to 10.0 to simulate exhausted budget.
    clock_values = iter([0.0, 2.0, 2.0, 10.0, 10.0, 10.0, 10.0, 10.0])
    fake_proc = _FakeProc()

    monkeypatch.setattr(runner_server.subprocess, "Popen", lambda *a, **kw: fake_proc)
    monkeypatch.setattr(runner_server.selectors, "DefaultSelector", _FakeSelector)
    # This simulated POSIX drain also runs on Windows 3.11, which lacks set_blocking.
    monkeypatch.setattr(runner_server.os, "set_blocking", lambda _fd, _flag: None, raising=False)
    monkeypatch.setattr(runner_server, "_terminate_process_group", lambda _p, **kw: None)
    monkeypatch.setattr(runner_server.time, "monotonic", lambda: next(clock_values, 10.0))

    res = runner_server._run_managed_process_posix(
        ["fake"],
        use_shell=False,
        cwd=None,
        env={},
        preexec_fn=None,
        timeout_s=1,
        max_output_chars=100,
    )

    assert res["timed_out"] is True
    assert res["exit_code"] == 124
    assert res["error"] == ""
    # Exactly one wait attempt with timeout=0.0; finally must NOT reopen a second wait window.
    assert wait_timeouts == [0.0]
    assert fake_proc.stdout.closed
    assert fake_proc.stderr.closed


def test_runner_repeated_runs_do_not_leak_fds_or_threads() -> None:
    fd_dir = Path("/proc/self/fd")
    fds_before = len(list(fd_dir.iterdir())) if fd_dir.is_dir() else None
    threads_before = threading.active_count()

    for idx in range(5):
        res = runner_server.execute(
            {
                "command": "unused",
                "argv": [sys.executable, "-c", f"print('run-{idx}')"],
                "limits": {"timeout_s": 5},
            }
        )
        assert res["exit_code"] == 0

    for _ in range(2):
        res = runner_server.execute(
            {
                "command": "unused",
                "argv": [sys.executable, "-c", "import time; time.sleep(10)"],
                "limits": {"timeout_s": 1},
            }
        )
        assert res["timed_out"] is True

    threads_after = threading.active_count()
    assert threads_after <= threads_before + 1
    if fds_before is not None:
        fds_after = len(list(fd_dir.iterdir()))
        assert fds_after <= fds_before + 2


def test_runner_threaded_fallback_handles_output_and_timeout() -> None:
    ok_res = runner_server._run_managed_process_threaded(
        [sys.executable, "-c", "import sys; print('x' * 500); print('y' * 500, file=sys.stderr)"],
        use_shell=False,
        cwd=None,
        env={"PATH": os.environ.get("PATH", "")},
        timeout_s=5,
        max_output_chars=40,
    )
    assert ok_res["error"] == ""
    assert ok_res["timed_out"] is False
    assert ok_res["exit_code"] == 0
    assert "chars truncated" in ok_res["stdout"]
    assert "chars truncated" in ok_res["stderr"]

    to_res = runner_server._run_managed_process_threaded(
        [sys.executable, "-c", "import time; print('BEFORE', flush=True); time.sleep(10)"],
        use_shell=False,
        cwd=None,
        env={"PATH": os.environ.get("PATH", "")},
        timeout_s=1,
        max_output_chars=100,
    )
    assert to_res["timed_out"] is True
    assert to_res["exit_code"] == 124
    assert "BEFORE" in to_res["stdout"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX selector residual drain path")
def test_runner_posix_timeout_residual_drain_error_still_reaps_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An OSError during post-timeout residual drain must not skip proc.wait() reaping."""
    spawned: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen
    real_terminate = runner_server._terminate_process_group
    kill_called = False

    def _tracking_popen(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        proc = real_popen(*args, **kwargs)  # type: ignore[call-overload]
        spawned.append(proc)
        return proc

    def _tracking_terminate(proc: subprocess.Popen[bytes], **kwargs: object) -> None:
        nonlocal kill_called
        kill_called = True
        real_terminate(proc, **kwargs)  # type: ignore[arg-type]

    class _FailAfterKillSelector(selectors.DefaultSelector):
        def select(self, timeout: float | None = None):
            if kill_called:
                raise OSError("injected residual drain failure")
            return super().select(timeout=timeout)

    monkeypatch.setattr(runner_server.subprocess, "Popen", _tracking_popen)
    monkeypatch.setattr(runner_server, "_terminate_process_group", _tracking_terminate)
    monkeypatch.setattr(runner_server.selectors, "DefaultSelector", _FailAfterKillSelector)

    res = runner_server._run_managed_process_posix(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        use_shell=False,
        cwd=None,
        env={"PATH": os.environ.get("PATH", "")},
        preexec_fn=None,
        timeout_s=1,
        max_output_chars=100,
    )

    assert kill_called is True
    assert res["timed_out"] is True
    assert res["exit_code"] == 124
    assert res["error"] == ""
    assert spawned and spawned[0].returncode is not None
    assert spawned[0].stdout is not None and spawned[0].stdout.closed
    assert spawned[0].stderr is not None and spawned[0].stderr.closed


@pytest.mark.parametrize("fail_on_call", [1, 2])
def test_runner_threaded_reader_start_failure_cleans_up_child_and_pipes(
    monkeypatch: pytest.MonkeyPatch,
    fail_on_call: int,
) -> None:
    """Thread.start() failure on the 1st or 2nd reader must still reap the child and close pipes."""
    spawned: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen
    real_start = threading.Thread.start
    start_calls = 0

    def _tracking_popen(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        proc = real_popen(*args, **kwargs)  # type: ignore[call-overload]
        spawned.append(proc)
        return proc

    def _failing_start(self: threading.Thread) -> None:
        nonlocal start_calls
        start_calls += 1
        if start_calls == fail_on_call:
            raise RuntimeError("can't start new thread")
        real_start(self)

    monkeypatch.setattr(runner_server.subprocess, "Popen", _tracking_popen)
    monkeypatch.setattr(runner_server.threading.Thread, "start", _failing_start)

    with pytest.raises(RuntimeError, match="can't start new thread"):
        runner_server._run_managed_process_threaded(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            use_shell=False,
            cwd=None,
            env={"PATH": os.environ.get("PATH", "")},
            timeout_s=5,
            max_output_chars=100,
        )

    assert spawned
    proc = spawned[0]
    assert proc.returncode is not None
    assert proc.stdout is not None and proc.stdout.closed
    assert proc.stderr is not None and proc.stderr.closed


def test_posix_runner_requires_nonblocking_pipes_before_spawn(monkeypatch) -> None:
    monkeypatch.setattr(runner_server, "_POSIX", True)
    monkeypatch.delattr(runner_server.os, "set_blocking", raising=False)
    spawn = Mock()
    monkeypatch.setattr(runner_server.subprocess, "Popen", spawn)

    result = runner_server.execute({"command": "fake", "argv": ["fake"]})

    assert "set_blocking" in result["error"]
    spawn.assert_not_called()


def test_posix_cleanup_without_killpg_still_kills_child(monkeypatch) -> None:
    proc = Mock(pid=123)
    proc.poll.return_value = None
    monkeypatch.setattr(runner_server, "_POSIX", True)
    monkeypatch.setattr(runner_server, "os", SimpleNamespace())

    runner_server._terminate_process_group(proc)

    proc.kill.assert_called_once_with()


def test_terminate_process_group_windows_falls_back_to_kill_on_nonzero_taskkill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-zero taskkill exit must fall back to proc.kill()."""
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        monkeypatch.setattr(runner_server, "_POSIX", False)
        monkeypatch.setattr(runner_server.shutil, "which", lambda _name: "/fake/taskkill")
        monkeypatch.setattr(
            runner_server.subprocess,
            "run",
            lambda *a, **kw: subprocess.CompletedProcess(args=a[0], returncode=1),
        )
        runner_server._terminate_process_group(proc, remaining_s=1.0)
        proc.wait(timeout=3.0)
        assert proc.returncode is not None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3.0)
