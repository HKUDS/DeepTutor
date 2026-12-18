"""Discover local CLIs without shell startup and own their bidirectional processes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, nullcontext, suppress
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from deeptutor.runtime.process import kill_process_tree
from deeptutor.services.subagent.process import scrubbed_parent_env

# Keep CLI identities and networking, never inherit provider API keys, endpoints
# or code injection variables (e.g. NODE_OPTIONS) during automatic discovery.
_PARENT_KEYS = frozenset(
    "HOME USER USERNAME USERPROFILE APPDATA LOCALAPPDATA PROGRAMDATA PROGRAMFILES "
    "SYSTEMROOT WINDIR TEMP TMP TMPDIR PATHEXT LANG LC_ALL LC_CTYPE "
    "XDG_CONFIG_HOME XDG_DATA_HOME XDG_CACHE_HOME CODEX_HOME CLAUDE_CONFIG_DIR "
    "HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY SSL_CERT_FILE SSL_CERT_DIR "
    "NODE_EXTRA_CA_CERTS".split()
)


def _node_default(root: Path, *, fnm: bool) -> tuple[int, ...]:
    """A default can rank installed versions, never add a search path."""
    with suppress(OSError, RuntimeError):
        if fnm:
            target = (root / "aliases/default").resolve(strict=True)
            if target.name == "installation":
                target = target.parent
            if target.parent == root / "node-versions":
                version = re.fullmatch(r"v([0-9]+)\.([0-9]+)\.([0-9]+)", target.name)
                if version:
                    return tuple(map(int, version.groups()))
        else:
            alias = root / "alias/default"
            # Accept numeric nvm pins only. Never follow a link or evaluate
            # a chain of aliases, scripts, or arbitrary paths from this file.
            if alias.resolve(strict=True) == alias and alias.is_file() and _trusted(alias):
                with alias.open("rb") as source:
                    pin = source.read(64)
                if len(pin) < 64 and re.fullmatch(rb"v?[0-9]+(?:\.[0-9]+){0,2}", pin.strip()):
                    return tuple(map(int, pin.strip().removeprefix(b"v").split(b".")))
    return ()


def _node_install_dirs(root: Path, *, fnm: bool) -> Iterator[Path]:
    # Finder may not supply a PATH entry for the active version. Prefer a
    # local default, then newer installations in numeric order.
    with suppress(OSError, RuntimeError):
        root = root.resolve(strict=True)
        versions = root / ("node-versions" if fnm else "versions/node")
        if root.drive.startswith("\\\\") or versions.resolve(strict=True) != versions:
            return
        default = _node_default(root, fnm=fnm)
        installs = []
        for path in versions.glob("v*/installation" if fnm else "v*/bin"):
            version = re.fullmatch(r"v([0-9]+)\.([0-9]+)\.([0-9]+)", path.parent.name)
            if version:
                number = tuple(map(int, version.groups()))
                installs.append((number[: len(default)] == default, number, path))
        for _, _, path in sorted(installs, reverse=True):
            folder = path / "bin" if fnm and os.name != "nt" else path
            with suppress(OSError, RuntimeError):
                if folder.resolve(strict=True) == folder:
                    yield folder


def _install_dirs() -> Iterator[Path]:
    home = Path.home()
    yield from (Path(entry.strip('"')) for entry in os.get_exec_path())
    yield home / ".local/bin"
    yield Path(os.environ.get("VOLTA_HOME", home / ".volta")) / "bin"
    yield home / ".bun/bin"
    yield home / ".opencode/bin"
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        yield Path(os.environ.get("APPDATA", home / "AppData/Roaming")) / "npm"
        yield local / "npm"
        yield local / "Volta/bin"
        yield local / "Programs/nodejs"
        yield Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "nodejs"
        yield Path(os.environ.get("NVM_SYMLINK", ""))
        fnm = local / "fnm"
    else:
        yield Path("/opt/homebrew/bin")
        yield Path("/usr/local/bin")
        yield Path("/usr/bin")
        yield Path("/bin")
        yield home / ".npm-global/bin"
        nvm = Path(os.environ.get("NVM_DIR", home / ".nvm"))
        if nvm.is_absolute():
            yield from _node_install_dirs(nvm, fnm=False)
        fnm = home / (
            "Library/Application Support/fnm" if sys.platform == "darwin" else ".local/share/fnm"
        )
    fnm = Path(os.environ.get("FNM_DIR", fnm))
    if fnm.is_absolute() and not fnm.drive.startswith("\\\\"):
        yield from _node_install_dirs(fnm, fnm=True)


def _in_workspace(path: Path) -> bool:
    cwd = Path.cwd().resolve()
    # GUI launches can start in / or the user's home directory. Keep their
    # installed programs discoverable while never searching cwd itself.
    return path == cwd or (
        path.is_relative_to(cwd) and not Path.home().resolve().is_relative_to(cwd)
    )


def _trusted(path: Path) -> bool:
    if os.name == "nt":
        # ACLs are not represented by st_mode on Windows. Exclude shares,
        # the public profile and the temp root, even if present on PATH.
        public = os.environ.get("PUBLIC")
        return not (
            path.drive.startswith("\\\\")
            or (public and path.is_relative_to(public))
            or str(path).casefold() in {os.getenv(k, "").casefold() for k in ("TEMP", "TMP")}
        )
    info = path.stat()
    return info.st_uid in (0, os.getuid()) and not info.st_mode & stat.S_IWOTH


def _safe_dirs() -> Iterator[Path]:
    # shutil.which on Windows can prepend cwd even with an explicit PATH.
    # Apply the same rule to the PATH used by shebangs and npm's node shim.
    seen: set[Path] = set()
    for folder in _install_dirs():
        if (
            not folder.is_absolute()
            or folder in seen
            or folder.drive.startswith("\\\\")
            or os.pathsep in str(folder)
        ):
            continue
        seen.add(folder)
        with suppress(OSError, RuntimeError):
            actual = folder.resolve()
            if _in_workspace(folder) or _in_workspace(actual):
                continue
            if actual.is_dir() and _trusted(actual):
                yield folder


def resolve_cli(name: str) -> str | None:
    """Resolve a registry command name. Never guess a shell or run an alias."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        return None
    suffixes = [""]
    if os.name == "nt":
        pathext = os.environ.get("PATHEXT") or ".EXE;.CMD;.BAT"
        suffixes = [s for s in pathext.lower().split(";") if s in {".exe", ".cmd", ".bat"}]
    for folder in _safe_dirs():
        for suffix in suffixes:
            candidate = folder / (name + suffix)
            with suppress(OSError, RuntimeError):
                if not candidate.is_file() or not os.access(candidate, os.X_OK):
                    continue
                target = candidate.resolve()
                if (
                    not _in_workspace(target.parent)
                    and _trusted(target.parent)
                    and _trusted(target)
                ):
                    return str(candidate)
    return None


def _windows_command(executable: str, args: tuple[str, ...]) -> list[str]:
    if Path(executable).suffix.lower() == ".exe":
        return [executable, *args]
    # Windows runs batch files via cmd even for shell=False. Disable AutoRun
    # explicitly and accept fixed CLI flags only. User input belongs on stdin.
    if (
        Path(executable).suffix.lower() not in {".cmd", ".bat"}
        or not re.fullmatch(r"[\w: \\./@+'~-]+", executable)
        or any(not re.fullmatch(r"[a-zA-Z0-9_./:=,@{}\[\]-]+", arg) for arg in args)
    ):
        raise ValueError("Unsafe CLI shim or argument")
    cmd = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
    return [str(cmd), "/d", "/v:off", "/c", "call", executable, *args]


@contextmanager
def _windows_job(pid: int) -> Iterator[None]:
    """Own the tree before the shim starts, even if the shim exits first."""
    import ctypes
    from ctypes import wintypes

    import psutil

    kernel = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = kernel.CreateJobObjectW.restype = wintypes.HANDLE
    job = wintypes.HANDLE(kernel.CreateJobObjectW(None, None))
    if not job:
        raise OSError("Cannot create CLI job")
    try:
        # PROCESS_TERMINATE | PROCESS_SET_QUOTA for AssignProcessToJobObject.
        handle = wintypes.HANDLE(kernel.OpenProcess(0x0001 | 0x0100, False, pid))
        try:
            if not handle or not kernel.AssignProcessToJobObject(job, handle):
                raise OSError("Cannot assign CLI to job")
        finally:
            if handle:
                kernel.CloseHandle(handle)
        psutil.Process(pid).resume()
        yield
    finally:
        try:
            if not kernel.TerminateJobObject(job, 1):
                raise OSError("Cannot terminate CLI job")
        finally:
            kernel.CloseHandle(job)


@asynccontextmanager
async def launch_cli(
    executable: str,
    *args: str,
    cwd: str,
    env: dict[str, str] | None = None,
    include_stderr: bool = False,
) -> AsyncIterator[asyncio.subprocess.Process]:
    """Open a fixed command in an isolated directory. Callers bound protocol I/O."""
    if not Path(executable).is_absolute():
        raise ValueError("Expected an absolute executable path")
    if env is None:
        env = {k: v for k, v in os.environ.items() if k.upper() in _PARENT_KEYS}
    child_env = scrubbed_parent_env(base_env=env)
    search_dirs = await asyncio.to_thread(lambda: list(_safe_dirs()))
    child_env["PATH"] = os.pathsep.join(
        dict.fromkeys([str(Path(executable).parent), *map(str, search_dirs)])
    )
    windows = os.name == "nt"
    command = _windows_command(executable, args) if windows else [executable, *args]
    flags = 0
    if windows:
        child_env["PATHEXT"] = ".EXE;.CMD;.BAT"
        child_env["NoDefaultCurrentDirectoryInExePath"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | 0x0004  # CREATE_SUSPENDED
    spawn = asyncio.create_task(
        asyncio.create_subprocess_exec(
            *command,
            cwd=cwd,
            env=child_env,
            start_new_session=not windows,
            creationflags=flags,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT if include_stderr else asyncio.subprocess.DEVNULL,
            limit=4 * 1024 * 1024,
        )
    )
    try:
        process = await asyncio.shield(spawn)
        with _windows_job(process.pid) if windows else nullcontext():
            try:
                yield process
            finally:
                if process.stdin:
                    process.stdin.close()
                if process.returncode is None:
                    with suppress(TimeoutError):
                        await asyncio.wait_for(process.wait(), timeout=0.25)
    finally:
        # Cancellation can arrive between CreateProcess and installing the
        # pipe transports. Always recover the handle and reap the owned tree.
        process = await spawn
        if windows:
            with suppress(ProcessLookupError):
                if process.returncode is None:
                    process.kill()
        else:
            await asyncio.to_thread(kill_process_tree, process.pid)
        with suppress(TimeoutError, BrokenPipeError, ConnectionResetError):
            await asyncio.wait_for(process.communicate(), timeout=2)
