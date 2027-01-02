"""
Sandbox backends: one class per isolation mechanism.

* :class:`RunnerSidecarBackend` — submits the command to a separate runner
  container over HTTP (SYSTEM isolation). The deployment answer for Docker:
  the main app stays least-privileged and never executes untrusted shell.
* :class:`BwrapBackend` — wraps the command in ``bwrap`` mount namespaces on
  Linux bare-metal (SYSTEM isolation).
* :class:`RestrictedSubprocessBackend` — a plain subprocess with cleaned env
  and path-confined cwd (APPLICATION isolation). Degraded fallback for local
  dev (e.g. macOS); admin-opt-in only because it does not OS-isolate.

Every backend is constructed from :class:`SandboxSettings` and reports the
isolation level it actually provides via :attr:`level`.
"""

from __future__ import annotations

import asyncio
import codecs
from collections import deque
from contextlib import suppress
import locale
import os
from pathlib import Path
import shutil
import signal
import sys

import httpx

from deeptutor.services.sandbox.spec import (
    ExecRequest,
    ExecResult,
    IsolationLevel,
)
from deeptutor.utils.process import no_window_kwargs


class SandboxBackend:
    """Abstract execution backend."""

    level: IsolationLevel = IsolationLevel.OFF

    async def exec(self, request: ExecRequest) -> ExecResult:
        raise NotImplementedError

    async def health(self) -> tuple[bool, str]:
        """Return ``(available, detail)`` — whether the backend can run now."""
        return True, ""


def _active_python_prefix(*, inherit: bool) -> tuple[Path | None, bool]:
    """Return DeepTutor's Python prefix, including a base Conda environment.

    ``sys.prefix != sys.base_prefix`` detects venv/uv environments but is false
    for Conda.  In that case the interpreter still lives below ``sys.prefix``
    and its ``bin``/``Scripts`` directory must lead PATH; otherwise a model can
    run system ``python3`` with a different ``pip`` and install incompatible
    binary wheels.  The boolean reports whether a separate base-Python runtime
    may also need mounting (the uv/venv case).
    """
    if not inherit:
        return None, False
    prefix = Path(sys.prefix).resolve()
    uses_external_runtime = sys.prefix != sys.base_prefix
    if not uses_external_runtime:
        executable = Path(sys.executable).resolve()
        try:
            executable.relative_to(prefix)
        except ValueError:
            return None, False
    bin_dir = prefix / ("Scripts" if sys.platform == "win32" else "bin")
    return (prefix, uses_external_runtime) if bin_dir.is_dir() else (None, False)


class RunnerSidecarBackend(SandboxBackend):
    """Delegate execution to the runner sidecar over HTTP."""

    level = IsolationLevel.SYSTEM

    def __init__(self, base_url: str, *, connect_timeout_s: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._connect_timeout_s = connect_timeout_s

    async def _exec_with_health(self, request: ExecRequest) -> tuple[ExecResult, bool]:
        """Run *request* and report whether a transport/5xx failure occurred."""
        payload = {
            # Both spellings travel. A runner that understands ``argv`` prefers
            # it and runs without a shell; an older image ignores the unknown
            # field and executes the equivalent shell string. That keeps a
            # rolling deploy correct in either order, with no version handshake.
            "command": request.command,
            "argv": list(request.argv),
            "workdir": request.workdir,
            "env": request.env,
            "mounts": [
                {
                    "host_path": m.host_path,
                    "sandbox_path": m.sandbox_path,
                    "read_only": m.read_only,
                }
                for m in request.mounts
            ],
            "limits": {
                "timeout_s": request.limits.timeout_s,
                "memory_mb": request.limits.memory_mb,
                "cpu_seconds": request.limits.cpu_seconds,
                "max_output_chars": request.limits.max_output_chars,
            },
        }
        # Allow the HTTP call to outlast the command's own timeout a little so
        # the runner can report a clean timeout result instead of us aborting.
        http_timeout = httpx.Timeout(
            request.limits.timeout_s + 15,
            connect=self._connect_timeout_s,
        )
        try:
            async with httpx.AsyncClient(timeout=http_timeout) as client:
                resp = await client.post(f"{self._base_url}/exec", json=payload)
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPStatusError as exc:
            if 500 <= exc.response.status_code < 600:
                return (
                    ExecResult(error=f"runner unavailable: {type(exc).__name__}: {exc}"),
                    True,
                )
            return (
                ExecResult(error=f"runner request error: {type(exc).__name__}: {exc}"),
                False,
            )
        except httpx.TransportError as exc:
            return (
                ExecResult(error=f"runner unavailable: {type(exc).__name__}: {exc}"),
                True,
            )
        except httpx.HTTPError as exc:
            return (
                ExecResult(error=f"runner request error: {type(exc).__name__}: {exc}"),
                False,
            )
        return (
            ExecResult(
                stdout=str(data.get("stdout", "")),
                stderr=str(data.get("stderr", "")),
                exit_code=int(data.get("exit_code", 0)),
                timed_out=bool(data.get("timed_out", False)),
                error=str(data.get("error", "")),
            ),
            False,
        )

    async def exec(self, request: ExecRequest) -> ExecResult:
        result, _ = await self._exec_with_health(request)
        return result

    async def health(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=self._connect_timeout_s) as client:
                resp = await client.get(f"{self._base_url}/health")
                resp.raise_for_status()
            return True, "runner reachable"
        except httpx.HTTPError as exc:
            return False, f"runner unreachable: {type(exc).__name__}"


class BwrapBackend(SandboxBackend):
    """Bubblewrap mount-namespace isolation (Linux only)."""

    level = IsolationLevel.SYSTEM

    _RO_SYSTEM_DIRS = ("/usr", "/usr/local", "/bin", "/lib", "/lib64", "/etc", "/sbin")
    _DEFAULT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

    def __init__(
        self,
        bwrap_path: str = "bwrap",
        *,
        venv_path: str | Path | None = None,
        inherit_virtualenv: bool = True,
    ) -> None:
        self._bwrap = bwrap_path
        detected_prefix, uses_external_runtime = _active_python_prefix(inherit=inherit_virtualenv)
        if venv_path is not None:
            candidate = Path(venv_path).resolve()
            uses_external_runtime = False
        elif detected_prefix is not None:
            candidate = detected_prefix
        else:
            candidate = None
        self._venv_path = candidate if candidate is not None and candidate.is_dir() else None
        self._python_runtime_mounts = (
            self._detect_python_runtime_mounts()
            if self._venv_path and uses_external_runtime
            else ()
        )

    @classmethod
    def _detect_python_runtime_mounts(cls) -> tuple[tuple[Path, Path], ...]:
        """Return narrowly scoped base-Python mounts needed by managed venvs."""
        candidates: list[tuple[Path, Path]] = []
        for prefix in {sys.base_prefix, sys.base_exec_prefix}:
            path = Path(prefix)
            candidates.append((path.resolve(), path.absolute()))

        base_executable = Path(getattr(sys, "_base_executable", sys.executable))
        runtime_root = base_executable.parent.parent
        candidates.append((runtime_root.resolve(), runtime_root.absolute()))

        system_roots = tuple(Path(path).resolve() for path in cls._RO_SYSTEM_DIRS)
        home = Path.home().resolve()
        mounts: list[tuple[Path, Path]] = []
        for source, destination in candidates:
            if not source.is_dir() or source == Path("/") or source == home:
                continue
            if len(source.parts) < 3:
                continue
            if any(destination == root or root in destination.parents for root in system_roots):
                continue
            binding = (source, destination)
            if binding not in mounts:
                mounts.append(binding)
        return tuple(mounts)

    def _build_argv(self, request: ExecRequest) -> list[str]:
        argv = [
            self._bwrap,
            "--die-with-parent",
            "--unshare-all",
            "--new-session",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",  # nosec B108 — path inside the bwrap mount namespace, not the host
        ]
        for system_dir in self._RO_SYSTEM_DIRS:
            if Path(system_dir).exists():
                argv += ["--ro-bind", system_dir, system_dir]
        for mount in request.mounts:
            flag = "--ro-bind" if mount.read_only else "--bind"
            argv += [flag, mount.host_path, mount.sandbox_path]
        # uv-managed venvs can link their interpreter to a versioned runtime
        # outside /usr. Mount only those concrete runtime roots, never their
        # shared manager/home parent. Both the resolved and alias destinations
        # may be needed because venv shebangs preserve the alias path.
        for source, destination in self._python_runtime_mounts:
            argv += ["--ro-bind", str(source), str(destination)]
        # Mount only the environment itself, never its workspace or home-dir
        # parent. Keeping the original absolute path preserves venv shebangs
        # and direct sys.executable argv while the later mount order ensures a
        # writable request mount cannot make the environment writable.
        if self._venv_path is not None and self._venv_path.is_dir():
            venv = str(self._venv_path)
            argv += ["--ro-bind", venv, venv]
        if request.workdir:
            argv += ["--chdir", request.workdir]
        env = dict(request.env)
        if self._venv_path is not None and self._venv_path.is_dir():
            venv = str(self._venv_path)
            venv_bin = str(self._venv_path / "bin")
            base_path = env.get("PATH") or os.environ.get("PATH") or self._DEFAULT_PATH
            path_entries = [part for part in base_path.split(os.pathsep) if part != venv_bin]
            env["PATH"] = os.pathsep.join([venv_bin, *path_entries])
            # The mounted environment is authoritative. A model-supplied env
            # must not redirect Python tooling to an unmounted host path.
            env["VIRTUAL_ENV"] = venv
        for key, value in env.items():
            argv += ["--setenv", key, value]
        if request.argv:
            # No shell in between: bwrap execs the vector directly.
            argv += ["--", *request.argv]
        else:
            argv += ["/bin/sh", "-c", request.command]
        return argv

    async def exec(self, request: ExecRequest) -> ExecResult:
        argv = self._build_argv(request)
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=sys.platform != "win32",
                **no_window_kwargs(),
            )
        except FileNotFoundError:
            return ExecResult(error="bwrap not found on host")
        return await _communicate(
            process,
            request.limits.timeout_s,
            request.limits.max_output_chars,
        )

    async def health(self) -> tuple[bool, str]:
        if shutil.which(self._bwrap) is None:
            return False, "bwrap not installed"
        # bwrap needs unprivileged user namespaces; a default-seccomp Docker
        # container blocks them, so confirm a trivial sandbox actually runs.
        # A non-zero exit with empty ``error`` still means the sandbox cannot
        # run (Ubuntu 24.04 loopback RTM_NEWADDR denial is the usual case).
        probe = ExecRequest(command="true")
        result = await self.exec(probe)
        if result.error or result.exit_code != 0 or result.timed_out:
            detail = (
                result.error
                or (result.stderr.strip() if result.stderr else "")
                or f"bwrap probe exited with code {result.exit_code}"
            )
            return False, detail
        return True, "bwrap functional"


class RestrictedSubprocessBackend(SandboxBackend):
    """Plain subprocess with a scrubbed env and confined cwd (no OS isolation)."""

    level = IsolationLevel.APPLICATION

    # USERPROFILE/TEMP/TMP are the Windows HOME/TMPDIR: without them Path.home()
    # raises, "~" stays unexpanded, and temp files land in C:\Windows\Temp.
    # SYSTEMROOT without SYSTEMDRIVE makes a Python installed from the
    # Microsoft Store drop a "%SystemDrive%" folder into the workdir.
    _SAFE_ENV_KEYS = (
        *("PATH", "PATHEXT", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMDRIVE", "SYSTEMROOT"),
        *("USERPROFILE", "TEMP", "TMP"),
    )

    def __init__(
        self,
        *,
        venv_path: str | Path | None = None,
        inherit_virtualenv: bool = True,
    ) -> None:
        """Keep model-authored ``python`` and ``pip`` on one interpreter.

        Desktop installs run DeepTutor from a virtual environment but can
        inherit a host ``PATH`` whose first Python belongs to MSYS, Conda, or a
        system install.  Prepending the environment that launched DeepTutor
        prevents a bare ``pip install`` followed by ``python -c`` from silently
        targeting two different environments.
        """
        if venv_path is not None:
            candidate = Path(venv_path).resolve()
        elif inherit_virtualenv:
            candidate, _uses_external_runtime = _active_python_prefix(inherit=True)
        else:
            candidate = None
        self._venv_path = candidate if candidate is not None and candidate.is_dir() else None

    def _build_env(self, request_env: dict[str, str]) -> dict[str, str]:
        env = {key: os.environ[key] for key in self._SAFE_ENV_KEYS if key in os.environ}
        env.update(request_env)
        if self._venv_path is None:
            return env

        venv = str(self._venv_path)
        venv_bin = str(self._venv_path / ("Scripts" if sys.platform == "win32" else "bin"))
        base_path = env.get("PATH") or ""
        normalized_venv_bin = os.path.normcase(os.path.normpath(venv_bin))
        path_entries = [
            entry
            for entry in base_path.split(os.pathsep)
            if entry and os.path.normcase(os.path.normpath(entry)) != normalized_venv_bin
        ]
        env["PATH"] = os.pathsep.join([venv_bin, *path_entries])
        env["VIRTUAL_ENV"] = venv
        return env

    @staticmethod
    def _powershell_executable() -> str:
        """Return the PowerShell executable available on PATH.

        Prefer ``pwsh`` (PowerShell 7+) when present: it defaults to UTF-8 and
        is the version still receiving updates. The commands we generate are
        written for Windows PowerShell 5.1 syntax, which 7 also accepts, so
        either host works.
        """
        return (
            shutil.which("pwsh")
            or shutil.which("powershell.exe")
            or shutil.which("powershell")
            or "powershell.exe"
        )

    @staticmethod
    def _powershell_command(command: str) -> str:
        # PowerShell 5 defaults to the active console code page.  Force UTF-8
        # before running model-authored commands so Chinese output survives the
        # byte-oriented asyncio pipe consistently.
        #
        # Files need it as well: PowerShell 5 reads and writes them in the ANSI
        # code page, and ``>`` writes UTF-16, while everything else in the
        # workspace is UTF-8.  PowerShell 7 already defaults to UTF-8.
        return (
            "$OutputEncoding = [Console]::OutputEncoding = "
            "[System.Text.UTF8Encoding]::new($false); "
            "if ($PSVersionTable.PSVersion.Major -lt 6) "
            "{ $PSDefaultParameterValues['*:Encoding'] = 'utf8' }; " + command
        )

    async def exec(self, request: ExecRequest) -> ExecResult:
        env = self._build_env(request.env)
        cwd = request.workdir or None
        try:
            if request.argv:
                process = await asyncio.create_subprocess_exec(
                    *request.argv,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=cwd,
                    env=env,
                    start_new_session=sys.platform != "win32",
                    **no_window_kwargs(),
                )
            elif sys.platform == "win32":
                process = await asyncio.create_subprocess_exec(
                    self._powershell_executable(),
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    self._powershell_command(request.command),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=cwd,
                    env=env,
                    start_new_session=sys.platform != "win32",
                    **no_window_kwargs(),
                )
            else:
                process = await asyncio.create_subprocess_shell(
                    request.command,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=cwd,
                    env=env,
                    start_new_session=sys.platform != "win32",
                    **no_window_kwargs(),
                )
        except Exception as exc:
            return ExecResult(error=f"{type(exc).__name__}: {exc}")
        return await _communicate(
            process,
            request.limits.timeout_s,
            request.limits.max_output_chars,
        )


_PIPE_READ_CHUNK_BYTES = 64 * 1024
_DRAIN_AFTER_KILL_S = 0.2
_WAIT_AFTER_KILL_S = 5.0


class _BoundedCharAccumulator:
    """Retain bounded head and tail characters in O(limit + chunk) memory."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._prefix_len = limit // 2
        self._suffix_len = limit - self._prefix_len
        self._total_chars = 0
        self._overflowed = False
        self._head_parts: list[str] = []
        self._head_len = 0
        self._prefix = ""
        self._tail_chunks: deque[str] = deque()
        self._tail_len = 0

    def append(self, text: str) -> None:
        if not text:
            return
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

    def render(self) -> str:
        if not self._overflowed:
            return "".join(self._head_parts)
        suffix = "".join(self._tail_chunks)[-self._suffix_len :] if self._suffix_len > 0 else ""
        dropped = self._total_chars - len(self._prefix) - len(suffix)
        return f"{self._prefix}\n\n... ({dropped:,} chars truncated) ...\n\n{suffix}"


def _windows_fallback_encodings() -> tuple[str, ...]:
    seen: set[str] = {"utf-8", "cp65001"}
    encodings: list[str] = []
    for candidate in (locale.getpreferredencoding(False), "mbcs"):
        if not candidate:
            continue
        try:
            canonical = codecs.lookup(candidate).name
        except LookupError:
            continue
        if canonical in seen:
            continue
        seen.add(canonical)
        encodings.append(candidate)
    return tuple(encodings)


class _BoundedTextCapture:
    """Incrementally decode and bound one process stream in O(limit + chunk) memory."""

    def __init__(self, max_chars: int) -> None:
        self._disabled = max_chars <= 0
        self._finalized = False
        self._result = ""
        self._utf8_decoder: codecs.IncrementalDecoder | None = None
        self._utf8_strict = False
        self._utf8_acc: _BoundedCharAccumulator | None = None
        self._fallbacks: list[tuple[codecs.IncrementalDecoder, _BoundedCharAccumulator]] = []
        if self._disabled:
            return

        self._utf8_acc = _BoundedCharAccumulator(max_chars)
        if sys.platform == "win32":
            self._utf8_strict = True
            self._utf8_decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
            for encoding in _windows_fallback_encodings():
                try:
                    decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
                except LookupError:
                    continue
                self._fallbacks.append((decoder, _BoundedCharAccumulator(max_chars)))
        else:
            self._utf8_decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def _decode_utf8(self, chunk: bytes, *, final: bool) -> str:
        decoder = self._utf8_decoder
        if decoder is None:
            return ""
        if not self._utf8_strict:
            return decoder.decode(chunk, final=final)
        pending = decoder.getstate()[0]
        try:
            return decoder.decode(chunk, final=final)
        except UnicodeDecodeError:
            self._utf8_strict = False
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            self._utf8_decoder = decoder
            return decoder.decode(pending + chunk, final=final)

    def feed(self, chunk: bytes) -> None:
        if self._disabled or self._finalized or not chunk or self._utf8_acc is None:
            return
        self._utf8_acc.append(self._decode_utf8(chunk, final=False))
        if self._fallbacks:
            alive: list[tuple[codecs.IncrementalDecoder, _BoundedCharAccumulator]] = []
            for decoder, acc in self._fallbacks:
                try:
                    decoded = decoder.decode(chunk, final=False)
                except UnicodeDecodeError:
                    continue
                acc.append(decoded)
                alive.append((decoder, acc))
            self._fallbacks = alive

    def finalize(self) -> str:
        if self._finalized:
            return self._result
        self._finalized = True
        if self._disabled or self._utf8_acc is None:
            self._result = ""
            return self._result

        self._utf8_acc.append(self._decode_utf8(b"", final=True))
        if self._utf8_strict:
            self._result = self._utf8_acc.render()
        else:
            winner: str | None = None
            for decoder, acc in self._fallbacks:
                try:
                    trailing = decoder.decode(b"", final=True)
                except UnicodeDecodeError:
                    continue
                acc.append(trailing)
                winner = acc.render()
                break
            self._result = winner if winner is not None else self._utf8_acc.render()

        self._utf8_decoder = None
        self._utf8_acc = None
        self._fallbacks.clear()
        return self._result


async def _capture_limited(
    stream: asyncio.StreamReader | None,
    max_chars: int,
    *,
    capture: _BoundedTextCapture | None = None,
) -> str:
    """Drain a process stream while retaining bounded head and tail characters."""
    target = capture if capture is not None else _BoundedTextCapture(max_chars)
    if stream is None:
        return target.finalize()
    while True:
        chunk = await stream.read(_PIPE_READ_CHUNK_BYTES)
        if not chunk:
            break
        target.feed(chunk)
    return target.finalize()


async def _terminate_process_tree(process: asyncio.subprocess.Process) -> None:
    # A leader can exit while its descendants keep stdout/stderr open.
    # Its POSIX group must still be terminated on timeout or cancellation.
    if sys.platform != "win32":
        killed_group = False
        try:
            os.killpg(process.pid, signal.SIGKILL)
            killed_group = True
        except (ProcessLookupError, PermissionError):
            pass
        if not killed_group and process.returncode is None:
            process.kill()
        return

    if process.returncode is not None:
        return

    # ``Process.kill`` only terminates powershell.exe; taskkill's /T flag also
    # tears down python/compiler children started by it.
    try:
        killer = await asyncio.create_subprocess_exec(
            "taskkill",
            "/PID",
            str(process.pid),
            "/T",
            "/F",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            **no_window_kwargs(),
        )
        try:
            await asyncio.wait_for(killer.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            with suppress(ProcessLookupError, OSError):
                killer.kill()
            with suppress(asyncio.TimeoutError, OSError):
                await asyncio.wait_for(killer.wait(), timeout=1.0)
        if killer.returncode != 0 and process.returncode is None:
            with suppress(ProcessLookupError, OSError):
                process.kill()
    except OSError:
        # Extremely unusual (PATH corruption / stripped-down host), but still
        # return a timeout result instead of masking it.
        with suppress(ProcessLookupError, OSError):
            process.kill()


def _close_pipe_transports(
    process: asyncio.subprocess.Process,
    fds: tuple[int, ...] = (1, 2),
) -> None:
    transport = getattr(process, "_transport", None)
    if transport is None:
        return
    for fd in fds:
        with suppress(Exception):
            pipe = transport.get_pipe_transport(fd)
            if pipe is not None:
                pipe.close()


async def _communicate(
    process: asyncio.subprocess.Process,
    timeout_s: int,
    max_output_chars: int,
) -> ExecResult:
    stdout_capture = _BoundedTextCapture(max_output_chars)
    stderr_capture = _BoundedTextCapture(max_output_chars)
    stdout_task = asyncio.create_task(
        _capture_limited(process.stdout, max_output_chars, capture=stdout_capture)
    )
    stderr_task = asyncio.create_task(
        _capture_limited(process.stderr, max_output_chars, capture=stderr_capture)
    )
    wait_task = asyncio.create_task(process.wait())
    all_tasks = (wait_task, stdout_task, stderr_task)
    terminated = False

    async def _cancel_and_cleanup() -> None:
        nonlocal terminated
        for task in all_tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*all_tasks, return_exceptions=True)
        if not terminated:
            await _terminate_process_tree(process)
            terminated = True
        _close_pipe_transports(process)
        if process.returncode is None:
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(process.wait(), timeout=_WAIT_AFTER_KILL_S)

    try:
        done, pending = await asyncio.wait(
            all_tasks,
            timeout=timeout_s,
            return_when=asyncio.FIRST_EXCEPTION,
        )
        failed_task = next(
            (task for task in done if not task.cancelled() and task.exception() is not None),
            None,
        )
        if failed_task is not None:
            failed_task.result()

        if not pending:
            return ExecResult(
                stdout=stdout_capture.finalize(),
                stderr=stderr_capture.finalize(),
                exit_code=process.returncode if process.returncode is not None else 0,
            )

        await _terminate_process_tree(process)
        terminated = True

        # Drain residual pipe output briefly and close any pipe still held open
        # by an escaped descendant *before* awaiting wait_task: asyncio's
        # Process.wait() does not resolve until every pipe transport disconnects.
        drain_tasks = [task for task in (stdout_task, stderr_task) if not task.done()]
        if drain_tasks:
            _, still_draining = await asyncio.wait(drain_tasks, timeout=_DRAIN_AFTER_KILL_S)
            if still_draining:
                for task in still_draining:
                    task.cancel()
                await asyncio.gather(*still_draining, return_exceptions=True)
                fds_to_close = tuple(
                    fd
                    for fd, task in ((1, stdout_task), (2, stderr_task))
                    if task in still_draining
                )
                _close_pipe_transports(process, fds_to_close)

        if not wait_task.done():
            _, still_waiting = await asyncio.wait({wait_task}, timeout=_WAIT_AFTER_KILL_S)
            if still_waiting:
                wait_task.cancel()
                await asyncio.gather(wait_task, return_exceptions=True)

        for completed_task in all_tasks:
            if completed_task.done() and not completed_task.cancelled():
                with suppress(Exception):
                    completed_task.exception()

        return ExecResult(
            stdout=stdout_capture.finalize(),
            stderr=stderr_capture.finalize(),
            exit_code=124,
            timed_out=True,
        )
    except BaseException:
        await _cancel_and_cleanup()
        raise


def _decode_process_output(data: bytes | None) -> str:
    """Decode native-process output without turning Windows errors into mojibake."""
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if sys.platform == "win32":
        for encoding in (locale.getpreferredencoding(False), "mbcs"):
            try:
                return data.decode(encoding)
            except (LookupError, UnicodeDecodeError):
                continue
    return data.decode("utf-8", errors="replace")


__all__ = [
    "BwrapBackend",
    "RestrictedSubprocessBackend",
    "RunnerSidecarBackend",
    "SandboxBackend",
]
