"""Sandbox runner sidecar HTTP server (standard-library only).

This process runs *inside* the dedicated ``sandbox-runner`` container and is the
only place where untrusted shell commands are actually executed. The main app
never runs them itself; it submits work here over HTTP
(:class:`deeptutor.services.sandbox.backends.RunnerSidecarBackend`).

Design constraints:
  * No third-party deps (no FastAPI/Flask): the runner image must stay tiny and
    free of heavy frameworks. We use :mod:`http.server` directly.
  * Defence in depth: the container already drops privileges (non-root
    ``runner`` user, ``cap_drop: ALL``, ``no-new-privileges``, read-only rootfs
    — see ``Dockerfile.runner`` / ``docker-compose.yml``). On top of that we
    apply per-command resource limits via :func:`resource.setrlimit`.

Wire contract (must match ``RunnerSidecarBackend``):

  ``GET  /health`` -> 200, any body, means alive.
  ``POST /exec``   -> request/response JSON described by the dataclasses in
                      :mod:`deeptutor.services.sandbox.spec`. Request::

      {
        "command": "str",                 # shell string; used when argv is absent
        "argv": ["str", ...],             # optional; when present, run WITHOUT a shell
        "workdir": "str | null",          # path inside the container
        "env": {"K": "V"},
        "mounts": [{"host_path": "...",     # informational only (see below)
                    "sandbox_path": "...",
                    "read_only": true}],
        "limits": {"timeout_s": 30, "memory_mb": 512,
                   "cpu_seconds": 30, "max_output_chars": 10000}
      }

  Response::

      {"stdout": "...", "stderr": "...", "exit_code": 0,
       "timed_out": false, "error": ""}

  ``error`` is non-empty *only* when the runner itself failed (bad JSON,
  spawn error, ...), never merely because the command exited non-zero.

Argv note:
  The app sends ``command`` and ``argv`` together and they describe the same
  execution (``command == shlex.join(argv)``). ``argv`` wins here, so a caller
  that assembles arguments from model output runs with no shell in the path and
  shell metacharacters cannot matter. A runner image predating this field simply
  ignores it and runs the shell string, which is why both are sent — during a
  rolling deploy either image may be the one serving the request.

Mounts note:
  This server does **not** perform any mounting. Compose maps the selected
  content workspace to ``/workspace`` in both services, read-only here except
  for the nested ``/workspace/outputs`` bind. We only validate the request's
  ``mounts`` shape; ``workdir`` must also remain below the configured writable
  root (``DEEPTUTOR_RUNNER_ALLOWED_WORKDIRS``).
"""

from __future__ import annotations

import codecs
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from typing import Any

try:
    import resource
except ImportError:  # pragma: no cover - non-POSIX platforms (e.g. Windows)
    resource = None  # type: ignore[assignment]

# Port to listen on inside the container; overridable for local testing.
DEFAULT_PORT = 8900

# Hard cap on the request body we are willing to read, to avoid a hostile or
# buggy caller exhausting memory before we even parse the command.
_MAX_REQUEST_BYTES = 4 * 1024 * 1024

# Fallback ceilings used when the caller omits a limit (mirrors
# ResourceLimits defaults in spec.py).
_DEFAULT_TIMEOUT_S = 30
_DEFAULT_MEMORY_MB = 512
_DEFAULT_CPU_SECONDS = 30
_DEFAULT_MAX_OUTPUT_CHARS = 10_000

# Defensive per-stream capture ceiling so an extreme max_output_chars request
# cannot force unbounded buffering in the runner process.
_MAX_CAPTURE_CHARS = 1_048_576

# Fixed read chunk size for streaming pipe drain (bounds per-iteration work
# and guarantees fairness between stdout and stderr).
_PIPE_READ_CHUNK_BYTES = 64 * 1024

# Total shared cleanup budget after a timeout or unexpected runner error, and
# the short residual drain slice after SIGKILL to collect buffered output.
_CLEANUP_TIMEOUT_S = 2.0
_DRAIN_AFTER_KILL_S = 0.2

# Generous file-descriptor ceiling: high enough for normal tooling (git, build
# steps), low enough to bound a runaway fd leak.
_RLIMIT_NOFILE = 4096

# POSIX-only: setrlimit / preexec_fn are not available on Windows. The runner
# always ships in a Linux container, but guard so the module stays importable
# (e.g. for syntax checks / unit tests) on any platform.
_POSIX = os.name == "posix"


def _truncate_head_tail(text: str, max_chars: int) -> str:
    """Cap *text* to *max_chars*, keeping the head and tail (eliding the middle).

    Matches the head+tail style used by ``ExecResult.render`` so the most
    useful context (start of output and final error lines) survives.
    """
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    prefix_len = max_chars // 2
    suffix_len = max_chars - prefix_len
    dropped = len(text) - max_chars
    prefix = text[:prefix_len] if prefix_len > 0 else ""
    suffix = text[-suffix_len:] if suffix_len > 0 else ""
    return prefix + f"\n\n... ({dropped:,} chars truncated) ...\n\n" + suffix


class _BoundedTextCapture:
    """Incrementally decode and bound one process stream in O(limit + chunk) memory.

    Uses standard-library incremental UTF-8 decoding (``errors="replace"``) and
    universal newline translation so the result matches ``_truncate_head_tail``
    on the full decoded stream without buffering unbounded output.
    """

    def __init__(self, max_chars: int, *, thread_safe: bool = False) -> None:
        effective = min(max_chars, _MAX_CAPTURE_CHARS) if max_chars > 0 else _MAX_CAPTURE_CHARS
        self._limit = effective
        self._prefix_len = effective // 2
        self._suffix_len = effective - self._prefix_len
        self._utf8_decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._newline_decoder = io.IncrementalNewlineDecoder(None, translate=True)
        self._lock: threading.Lock | None = threading.Lock() if thread_safe else None

        self._total_chars = 0
        self._overflowed = False
        self._head_parts: list[str] = []
        self._head_len = 0
        self._prefix = ""
        self._tail_chunks: deque[str] = deque()
        self._tail_len = 0
        self._finalized = False

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        if self._lock is not None:
            with self._lock:
                self._feed_unlocked(chunk)
        else:
            self._feed_unlocked(chunk)

    def _feed_unlocked(self, chunk: bytes) -> None:
        if self._finalized:
            return
        decoded = self._utf8_decoder.decode(chunk, final=False)
        if not decoded:
            return
        text = self._newline_decoder.decode(decoded, final=False)
        if text:
            self._append_text(text)

    def _append_text(self, text: str) -> None:
        self._total_chars += len(text)
        if not self._overflowed:
            if self._head_len + len(text) <= self._limit:
                self._head_parts.append(text)
                self._head_len += len(text)
                return
            combined = "".join(self._head_parts) + text
            self._head_parts.clear()
            self._head_len = 0
            self._overflowed = True
            self._prefix = combined[: self._prefix_len] if self._prefix_len > 0 else ""
            if self._suffix_len > 0:
                tail_init = combined[-self._suffix_len :]
                self._tail_chunks.append(tail_init)
                self._tail_len = len(tail_init)
            return

        if self._suffix_len <= 0:
            return
        if len(text) >= self._suffix_len:
            self._tail_chunks.clear()
            tail_slice = text[-self._suffix_len :]
            self._tail_chunks.append(tail_slice)
            self._tail_len = len(tail_slice)
            return
        self._tail_chunks.append(text)
        self._tail_len += len(text)
        while self._tail_chunks and self._tail_len - len(self._tail_chunks[0]) >= self._suffix_len:
            self._tail_len -= len(self._tail_chunks.popleft())

    def finalize(self) -> str:
        if self._lock is not None:
            with self._lock:
                return self._finalize_unlocked()
        return self._finalize_unlocked()

    def _finalize_unlocked(self) -> str:
        if not self._finalized:
            self._finalized = True
            trailing_utf8 = self._utf8_decoder.decode(b"", final=True)
            trailing_text = self._newline_decoder.decode(trailing_utf8, final=True)
            if trailing_text:
                self._append_text(trailing_text)
        if not self._overflowed:
            return "".join(self._head_parts)
        suffix = "".join(self._tail_chunks)[-self._suffix_len :] if self._suffix_len > 0 else ""
        dropped = self._total_chars - len(self._prefix) - len(suffix)
        return f"{self._prefix}\n\n... ({dropped:,} chars truncated) ...\n\n{suffix}"


def _terminate_process_group(
    proc: subprocess.Popen[bytes],
    *,
    remaining_s: float = _CLEANUP_TIMEOUT_S,
) -> None:
    """Terminate the child and any descendants still in its process group."""
    if _POSIX:
        if hasattr(os, "killpg") and hasattr(signal, "SIGKILL"):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
                return
            except (ProcessLookupError, PermissionError):
                pass
        if proc.poll() is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        return

    if proc.poll() is not None:
        return
    kill_timeout = max(0.0, remaining_s)
    taskkill = shutil.which("taskkill")
    if kill_timeout > 0 and taskkill:
        try:
            completed = subprocess.run(  # nosec B603
                [taskkill, "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=kill_timeout,
                check=False,
            )
            if completed.returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _close_quietly(resource_obj: Any) -> None:
    if resource_obj is None:
        return
    try:
        resource_obj.close()
    except Exception:  # noqa: BLE001 - best-effort resource cleanup
        pass


def _unregister_and_close(selector: selectors.BaseSelector, stream: Any) -> None:
    try:
        selector.unregister(stream)
    except Exception:  # noqa: BLE001 - stream may already be unregistered
        pass
    _close_quietly(stream)


def _run_managed_process_posix(
    cmd_or_argv: str | list[str],
    *,
    use_shell: bool,
    cwd: str | None,
    env: dict[str, str],
    preexec_fn: Any,
    timeout_s: int,
    max_output_chars: int,
) -> dict[str, Any]:
    """Run a child in its own POSIX session with bounded non-blocking pipe drain."""
    if not hasattr(os, "set_blocking"):
        raise OSError("The POSIX runner requires os.set_blocking for non-blocking pipes")

    stdout_capture = _BoundedTextCapture(max_output_chars)
    stderr_capture = _BoundedTextCapture(max_output_chars)

    # The runner exists to execute shell commands inside the isolated container.
    proc = subprocess.Popen(  # noqa: S602  # nosec B602
        cmd_or_argv,
        shell=use_shell,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        start_new_session=True,
        preexec_fn=preexec_fn,
    )

    selector: selectors.BaseSelector | None = None
    timed_out = False
    cleanup_started = False
    cleanup_deadline: float | None = None

    def _get_cleanup_deadline() -> float:
        nonlocal cleanup_deadline
        if cleanup_deadline is None:
            cleanup_deadline = time.monotonic() + _CLEANUP_TIMEOUT_S
        return cleanup_deadline

    def _drain_once(active_selector: selectors.BaseSelector, select_timeout: float) -> bool:
        events = active_selector.select(timeout=max(0.0, select_timeout))
        if not events:
            return False
        for key, _ in events:
            try:
                chunk = os.read(key.fd, _PIPE_READ_CHUNK_BYTES)
            except BlockingIOError:
                continue
            if not chunk:
                _unregister_and_close(active_selector, key.fileobj)
            else:
                key.data.feed(chunk)
        return True

    try:
        deadline = time.monotonic() + timeout_s
        selector = selectors.DefaultSelector()
        for stream, capture in ((proc.stdout, stdout_capture), (proc.stderr, stderr_capture)):
            if stream is not None:
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, data=capture)

        # Phase 1: Drain both pipes until EOF or deadline. Deliberately do NOT
        # call proc.poll() here so the session leader stays unreaped while its
        # PGID may still need os.killpg().
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            _drain_once(selector, remaining)

        # Phase 2: Both pipes reached EOF before deadline; wait for leader exit.
        if not timed_out:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
            else:
                try:
                    proc.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    timed_out = True

        # Phase 3: Unified timeout cleanup under one shared cleanup_deadline.
        if timed_out:
            cleanup_started = True
            c_deadline = _get_cleanup_deadline()
            try:
                _terminate_process_group(
                    proc,
                    remaining_s=max(0.0, c_deadline - time.monotonic()),
                )
            except Exception as exc:  # noqa: BLE001 - never overwrite timed_out=True
                sys.stderr.write(f"runner: cleanup warning for timed-out child {proc.pid}: {exc}\n")
            try:
                drain_deadline = min(c_deadline, time.monotonic() + _DRAIN_AFTER_KILL_S)
                while selector.get_map():
                    drain_rem = drain_deadline - time.monotonic()
                    if drain_rem <= 0:
                        break
                    if not _drain_once(selector, drain_rem):
                        break
            except Exception as exc:  # noqa: BLE001 - never overwrite timed_out=True
                sys.stderr.write(f"runner: cleanup warning for timed-out child {proc.pid}: {exc}\n")
            finally:
                for key in list(selector.get_map().values()):
                    _unregister_and_close(selector, key.fileobj)
                wait_rem = max(0.0, c_deadline - time.monotonic())
                try:
                    proc.wait(timeout=wait_rem)
                except subprocess.TimeoutExpired:
                    sys.stderr.write(
                        f"runner: timed-out child {proc.pid} did not exit within cleanup budget\n"
                    )
                except Exception as exc:  # noqa: BLE001 - never overwrite timed_out=True
                    sys.stderr.write(
                        f"runner: cleanup warning for timed-out child {proc.pid}: {exc}\n"
                    )
    finally:
        if not cleanup_started and proc.returncode is None:
            c_deadline = _get_cleanup_deadline()
            try:
                _terminate_process_group(
                    proc,
                    remaining_s=max(0.0, c_deadline - time.monotonic()),
                )
            except Exception:  # noqa: BLE001 - preserve original exception
                pass
            wait_rem = max(0.0, c_deadline - time.monotonic())
            try:
                proc.wait(timeout=wait_rem)
            except (subprocess.TimeoutExpired, OSError):
                pass
        if selector is not None:
            for key in list(selector.get_map().values()):
                _unregister_and_close(selector, key.fileobj)
            _close_quietly(selector)
        _close_quietly(proc.stdout)
        _close_quietly(proc.stderr)

    if timed_out:
        return {
            "stdout": stdout_capture.finalize(),
            "stderr": stderr_capture.finalize(),
            "exit_code": 124,  # conventional "timed out" exit status
            "timed_out": True,
            "error": "",
        }
    return {
        "stdout": stdout_capture.finalize(),
        "stderr": stderr_capture.finalize(),
        "exit_code": proc.returncode if proc.returncode is not None else 0,
        "timed_out": False,
        "error": "",
    }


def _run_managed_process_threaded(
    cmd_or_argv: str | list[str],
    *,
    use_shell: bool,
    cwd: str | None,
    env: dict[str, str],
    timeout_s: int,
    max_output_chars: int,
) -> dict[str, Any]:
    """Non-POSIX fallback (Windows CI/dev) using unbuffered pipes + reader threads."""
    stdout_capture = _BoundedTextCapture(max_output_chars, thread_safe=True)
    stderr_capture = _BoundedTextCapture(max_output_chars, thread_safe=True)

    # The runner exists to execute shell commands inside the isolated container.
    proc = subprocess.Popen(  # noqa: S602  # nosec B602
        cmd_or_argv,
        shell=use_shell,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
        text=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    def _reader(stream: Any, capture: _BoundedTextCapture) -> None:
        try:
            while True:
                chunk = stream.read(_PIPE_READ_CHUNK_BYTES)
                if not chunk:
                    break
                capture.feed(chunk)
        except (OSError, ValueError):
            pass
        finally:
            _close_quietly(stream)

    threads: list[threading.Thread] = []
    timed_out = False
    cleanup_started = False
    cleanup_deadline: float | None = None

    def _get_cleanup_deadline() -> float:
        nonlocal cleanup_deadline
        if cleanup_deadline is None:
            cleanup_deadline = time.monotonic() + _CLEANUP_TIMEOUT_S
        return cleanup_deadline

    try:
        deadline = time.monotonic() + timeout_s
        for stream, capture in ((proc.stdout, stdout_capture), (proc.stderr, stderr_capture)):
            if stream is not None:
                thread = threading.Thread(target=_reader, args=(stream, capture), daemon=True)
                thread.start()
                threads.append(thread)

        try:
            proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            timed_out = True

        if not timed_out:
            for thread in threads:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if thread.is_alive():
                        timed_out = True
                    break
                thread.join(timeout=remaining)
                if thread.is_alive():
                    timed_out = True
                    break

        if timed_out:
            cleanup_started = True
            c_deadline = _get_cleanup_deadline()
            try:
                _terminate_process_group(
                    proc,
                    remaining_s=max(0.0, c_deadline - time.monotonic()),
                )
            except Exception as exc:  # noqa: BLE001 - never overwrite timed_out=True
                sys.stderr.write(f"runner: cleanup warning for timed-out child {proc.pid}: {exc}\n")
            try:
                proc.wait(timeout=max(0.0, c_deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                sys.stderr.write(
                    f"runner: timed-out child {proc.pid} did not exit within cleanup budget\n"
                )
            except Exception as exc:  # noqa: BLE001 - never overwrite timed_out=True
                sys.stderr.write(f"runner: cleanup warning for timed-out child {proc.pid}: {exc}\n")
            for thread in threads:
                try:
                    thread.join(timeout=max(0.0, c_deadline - time.monotonic()))
                except Exception as exc:  # noqa: BLE001 - never overwrite timed_out=True
                    sys.stderr.write(
                        f"runner: cleanup warning for timed-out child {proc.pid}: {exc}\n"
                    )
    finally:
        if not cleanup_started and proc.returncode is None:
            c_deadline = _get_cleanup_deadline()
            try:
                _terminate_process_group(
                    proc,
                    remaining_s=max(0.0, c_deadline - time.monotonic()),
                )
            except Exception:  # noqa: BLE001 - preserve original exception
                pass
            try:
                proc.wait(timeout=max(0.0, c_deadline - time.monotonic()))
            except (subprocess.TimeoutExpired, OSError):
                pass
            for thread in threads:
                thread.join(timeout=max(0.0, c_deadline - time.monotonic()))
        _close_quietly(proc.stdout)
        _close_quietly(proc.stderr)

    if timed_out:
        return {
            "stdout": stdout_capture.finalize(),
            "stderr": stderr_capture.finalize(),
            "exit_code": 124,
            "timed_out": True,
            "error": "",
        }
    return {
        "stdout": stdout_capture.finalize(),
        "stderr": stderr_capture.finalize(),
        "exit_code": proc.returncode if proc.returncode is not None else 0,
        "timed_out": False,
        "error": "",
    }


def _run_managed_process(
    cmd_or_argv: str | list[str],
    *,
    use_shell: bool,
    cwd: str | None,
    env: dict[str, str],
    preexec_fn: Any,
    timeout_s: int,
    max_output_chars: int,
) -> dict[str, Any]:
    if _POSIX:
        return _run_managed_process_posix(
            cmd_or_argv,
            use_shell=use_shell,
            cwd=cwd,
            env=env,
            preexec_fn=preexec_fn,
            timeout_s=timeout_s,
            max_output_chars=max_output_chars,
        )
    return _run_managed_process_threaded(
        cmd_or_argv,
        use_shell=use_shell,
        cwd=cwd,
        env=env,
        timeout_s=timeout_s,
        max_output_chars=max_output_chars,
    )


def _build_preexec_fn(memory_mb: int, cpu_seconds: int):
    """Return a ``preexec_fn`` that applies rlimits in the forked child (POSIX).

    The closure runs after ``fork`` and before ``exec`` in the child process,
    so the limits apply to the command and everything it spawns. Returns
    ``None`` on non-POSIX platforms (no rlimit support there).

    Notes on portability:
      * ``RLIMIT_AS`` (address space) is the most portable memory cap but it
        bounds *virtual* memory, not RSS. Some runtimes (notably the JVM, and
        occasionally glibc/threaded allocators) reserve large virtual ranges
        and may fail under a tight ``RLIMIT_AS`` even with low real usage. The
        compose ``mem_limit`` (cgroup-enforced RSS) is the authoritative
        backstop; this rlimit is a cheap secondary guard.
      * ``RLIMIT_CPU`` counts CPU seconds, not wall-clock; wall-clock is
        enforced separately via ``subprocess`` ``timeout``.
    """
    if not _POSIX:
        return None

    def _apply() -> None:
        # Address space (bytes). Cap virtual memory as a secondary guard.
        if memory_mb > 0 and resource is not None:
            mem_bytes = memory_mb * 1024 * 1024
            try:
                resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))  # type: ignore[attr-defined]
            except (ValueError, OSError):
                pass
        # CPU time (seconds). SIGXCPU/SIGKILL the child if it burns this much CPU.
        if cpu_seconds > 0 and resource is not None:
            try:
                resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))  # type: ignore[attr-defined]
            except (ValueError, OSError):
                pass
        # Open file descriptors.
        if resource is not None:
            try:
                resource.setrlimit(resource.RLIMIT_NOFILE, (_RLIMIT_NOFILE, _RLIMIT_NOFILE))  # type: ignore[attr-defined]
            except (ValueError, OSError):
                pass

    return _apply


# Workdirs must stay inside the workspace's writable outputs tree (defence in
# depth: the app only sends turn-output paths; anything else means a bug or a
# forged request). Colon-separated, overridable per deployment.
_ALLOWED_WORKDIR_ROOTS = [
    root
    for root in os.environ.get(
        "DEEPTUTOR_RUNNER_ALLOWED_WORKDIRS",
        "/workspace/outputs",
    ).split(":")
    if root
]


def _workdir_violation(workdir: str) -> str:
    """Return a rejection reason, or '' when *workdir* is acceptable."""
    resolved = os.path.realpath(workdir)
    for root in _ALLOWED_WORKDIR_ROOTS:
        root_real = os.path.realpath(root)
        if resolved == root_real or resolved.startswith(root_real + os.sep):
            return ""
    return (
        f"workdir {workdir!r} is outside the shared workspace roots "
        f"({':'.join(_ALLOWED_WORKDIR_ROOTS)}); refusing to execute"
    )


def execute(payload: dict[str, Any]) -> dict[str, Any]:
    """Run one command described by *payload* and return the response dict.

    Never raises for command-level failures (those land in ``exit_code`` /
    ``stderr``); only the runner's own failures populate ``error``.
    """
    command = payload.get("command")
    if not isinstance(command, str) or not command:
        return _error_result("missing or empty 'command'")

    raw_argv = payload.get("argv") or []
    if not isinstance(raw_argv, list):
        return _error_result("'argv' must be a list of strings")
    if any(not isinstance(item, str) for item in raw_argv):
        return _error_result("'argv' must be a list of strings")
    argv: list[str] = list(raw_argv)

    workdir = payload.get("workdir") or None
    if workdir is not None and not isinstance(workdir, str):
        return _error_result("'workdir' must be a string or null")
    if workdir is not None:
        reason = _workdir_violation(workdir)
        if reason:
            return _error_result(reason)

    # Build the child environment. The caller's env fully replaces ours except
    # for PATH, which we always provide so basic tooling resolves even if the
    # caller sends an empty env.
    raw_env = payload.get("env") or {}
    if not isinstance(raw_env, dict):
        return _error_result("'env' must be an object")
    env: dict[str, str] = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")}
    for key, value in raw_env.items():
        env[str(key)] = str(value)

    # Mounts are informational here — the compose volume layout does the real
    # work (see module docstring). We only validate the shape so a malformed
    # request fails loudly rather than silently.
    mounts = payload.get("mounts") or []
    if not isinstance(mounts, list):
        return _error_result("'mounts' must be a list")

    limits = payload.get("limits") or {}
    if not isinstance(limits, dict):
        return _error_result("'limits' must be an object")
    timeout_s = _int(limits.get("timeout_s"), _DEFAULT_TIMEOUT_S)
    memory_mb = _int(limits.get("memory_mb"), _DEFAULT_MEMORY_MB)
    cpu_seconds = _int(limits.get("cpu_seconds"), _DEFAULT_CPU_SECONDS)
    max_output_chars = _int(limits.get("max_output_chars"), _DEFAULT_MAX_OUTPUT_CHARS)

    preexec_fn = _build_preexec_fn(memory_mb, cpu_seconds)

    try:
        return _run_managed_process(
            argv or command,
            # An argv request is exec'd directly; only the shell-string form gets
            # a shell. See the "Argv note" in the module docstring.
            use_shell=not argv,
            cwd=workdir,
            env=env,
            preexec_fn=preexec_fn,  # POSIX-only; None elsewhere
            timeout_s=timeout_s,
            max_output_chars=max_output_chars,
        )
    except (OSError, ValueError) as exc:
        # Spawn or executor I/O failure — a runner-level problem.
        return _error_result(f"{type(exc).__name__}: {exc}")


def _int(value: Any, default: int) -> int:
    """Best-effort int coercion with a fallback (never raises)."""
    try:
        result = int(value)
    except (TypeError, ValueError):
        return default
    return result if result > 0 else default


def _error_result(message: str) -> dict[str, Any]:
    """Build a response where only the runner-level ``error`` field is set."""
    return {
        "stdout": "",
        "stderr": "",
        "exit_code": 0,
        "timed_out": False,
        "error": message,
    }


class _Handler(BaseHTTPRequestHandler):
    """Minimal request router for ``GET /health`` and ``POST /exec``."""

    # Quiet the default per-request stderr logging; keep it terse and on stdout
    # so container logs stay readable.
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        sys.stdout.write("runner: " + (format % args) + "\n")

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        if self.path.rstrip("/") == "/health" or self.path == "/":
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._send_json(404, _error_result("not found"))

    def do_POST(self) -> None:  # noqa: N802 - http.server naming
        if self.path.rstrip("/") != "/exec":
            self._send_json(404, _error_result("not found"))
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, _error_result("invalid Content-Length"))
            return
        if length > _MAX_REQUEST_BYTES:
            self._send_json(413, _error_result("request body too large"))
            return
        try:
            raw = self.rfile.read(length) if length > 0 else b""
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(payload, dict):
                raise ValueError("request body must be a JSON object")
        except (ValueError, UnicodeDecodeError) as exc:
            self._send_json(400, _error_result(f"invalid JSON: {exc}"))
            return

        try:
            result = execute(payload)
        except Exception as exc:  # noqa: BLE001 - last-resort guard
            # Any unexpected runner crash becomes a clean error response rather
            # than a dropped connection, so the client degrades gracefully.
            traceback.print_exc()
            result = _error_result(f"runner crashed: {type(exc).__name__}: {exc}")
        self._send_json(200, result)


def main() -> None:
    """Start the threaded HTTP server, binding 0.0.0.0:$RUNNER_PORT."""
    try:
        port = int(os.environ.get("RUNNER_PORT", "") or DEFAULT_PORT)
    except ValueError:
        port = DEFAULT_PORT
    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    sys.stdout.write(f"runner: listening on 0.0.0.0:{port}\n")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
