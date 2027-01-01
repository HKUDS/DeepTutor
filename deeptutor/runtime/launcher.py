"""Local Web launcher for the installed DeepTutor app."""

from __future__ import annotations

import atexit
from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

from deeptutor.runtime.banner import labels_for, print_banner, resolve_language
from deeptutor.runtime.home import (
    DEEPTUTOR_HOME_ENV,
    PACKAGE_ROOT,
    get_runtime_home,
    validate_runtime_home,
)
from deeptutor.runtime.memory_probe import SUPERVISOR_PID_ENV
from deeptutor.runtime.process import is_process_alive
from deeptutor.services.app_update import LAUNCHER_PID_ENV
from deeptutor.utils.console_encoding import relax_console_encoding as _relax_console_encoding

BACKEND_READY_TIMEOUT_ENV = "DEEPTUTOR_BACKEND_READY_TIMEOUT"
FRONTEND_READY_TIMEOUT_ENV = "DEEPTUTOR_FRONTEND_READY_TIMEOUT"

logger = logging.getLogger(__name__)


def _ready_timeout(env_name: str, default: int) -> int:
    """Seconds to wait for a child to answer, overridable per deployment.

    The wait has to end somewhere, but where is a property of the machine, not
    of the product: on ARM boards and on workspaces with data to migrate the
    backend has been seen reaching ``Application startup complete`` at 78s,
    and a fixed 60 killed it mid-initialisation and let systemd restart it
    into the same wall (#1435).
    """
    raw = str(os.environ.get(env_name, "")).strip()
    if not raw:
        return default
    try:
        seconds = int(raw)
    except ValueError:
        return default
    return seconds if seconds > 0 else default


BACKEND_READY_TIMEOUT = _ready_timeout(BACKEND_READY_TIMEOUT_ENV, 60)
FRONTEND_READY_TIMEOUT = _ready_timeout(FRONTEND_READY_TIMEOUT_ENV, 120)
FRONTEND_REUSE_PROBE_TIMEOUT = 2
# Windows has no SIGKILL. Falling back to SIGTERM there would make the
# graceful round indistinguishable from the forced one: every taskkill would
# carry /F, and _kill_port_listeners would escalate from SIGTERM to SIGTERM.
# SIGBREAK exists only on Windows and is never delivered directly — the
# taskkill branch reads it as "append /F".
KILL_SIGNAL: int = getattr(signal, "SIGKILL", getattr(signal, "SIGBREAK", signal.SIGTERM))
SHUTDOWN_GRACE_SECONDS = 3.0
SHUTDOWN_REAP_SECONDS = 1.0
WEB_CACHE_DIR = Path("data") / "user" / "runtime" / "web"
SOURCE_PRODUCTION_DIST_DIR = ".next-deeptutor"
SOURCE_BUILD_MARKER = ".deeptutor-build.json"
SOURCE_BUILD_EXCLUDED_DIRS = {
    "node_modules",
    "dist",
    "playwright-report",
    "test-results",
    "coverage",
}
LOOPBACK_HOSTS = ("127.0.0.1", "::1")
DETACHED_WORKER_ENV = "DEEPTUTOR_DETACHED_WORKER"
DETACHED_TOKEN_ENV = "DEEPTUTOR_DETACHED_TOKEN"
DETACHED_RUNTIME_DIR = Path("data") / "user" / "runtime"

#: Health checks only ever target loopback URLs, but plain ``urlopen`` still
#: routes them through a configured proxy (``http_proxy`` env var or system
#: proxy settings). A dead or strict proxy then makes every probe fail and the
#: supervisor kills a healthy service. Build one proxy-free opener and reuse
#: it for all local health checks.
_LOOPBACK_OPENER = urlrequest.build_opener(urlrequest.ProxyHandler({}))


def _apply_single_user_allocator_env(env: dict[str, str]) -> None:
    """Reduce glibc arena fragmentation without overriding operator tuning."""

    env.setdefault("MALLOC_ARENA_MAX", "2")
    env.setdefault("MALLOC_TRIM_THRESHOLD_", "131072")


# Mutable holder so module-level helpers can format messages in the active
# UI language without threading the labels through every function.
_ACTIVE_LABELS: dict[str, str] = labels_for("en")


def _t(key: str, **kwargs: object) -> str:
    template = _ACTIVE_LABELS.get(key) or labels_for("en").get(key, key)
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError):
        return template


@dataclass(slots=True)
class ManagedProcess:
    name: str
    process: subprocess.Popen[str]
    pgid: int | None


@dataclass(frozen=True, slots=True)
class FrontendRuntime:
    kind: str
    command: list[str]
    cwd: Path


@dataclass(frozen=True, slots=True)
class ExistingFrontendRuntime:
    url: str
    port: int
    pid: int | None
    lock_path: Path


@dataclass(frozen=True, slots=True)
class DetachedLauncherPaths:
    state: Path
    stop: Path
    log: Path


def _log(message: str) -> None:
    print(message, flush=True)


def _reset_runtime_singletons() -> None:
    """Compatibility entry point for runtime-home selection."""
    from deeptutor.runtime.cache_reset import reset_runtime_singletons

    reset_runtime_singletons()


def _get_pgid(pid: int | None) -> int | None:
    if pid is None or not hasattr(os, "getpgid"):
        return None
    try:
        return os.getpgid(pid)
    except OSError:
        return None


def _is_pid_alive(pid: int | None) -> bool:
    return is_process_alive(pid)


def _detached_launcher_paths(runtime_home: Path) -> DetachedLauncherPaths:
    root = runtime_home / DETACHED_RUNTIME_DIR
    return DetachedLauncherPaths(
        state=root / "launcher.json",
        stop=root / "launcher.stop",
        log=root / "launcher.log",
    )


def _read_detached_state(paths: DetachedLauncherPaths) -> dict[str, Any] | None:
    try:
        payload = json.loads(paths.state.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _write_detached_state(paths: DetachedLauncherPaths, payload: dict[str, Any]) -> None:
    from deeptutor.services.file_io import atomic_write_json

    paths.state.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(paths.state, payload)


def _detached_stop_requested(paths: DetachedLauncherPaths, token: str) -> bool:
    try:
        return paths.stop.read_text(encoding="utf-8").strip() == token
    except OSError:
        return False


def _clear_detached_runtime(paths: DetachedLauncherPaths, token: str) -> None:
    state = _read_detached_state(paths)
    if state is not None and state.get("token") == token:
        paths.state.unlink(missing_ok=True)
    if _detached_stop_requested(paths, token):
        paths.stop.unlink(missing_ok=True)


def _no_window_kwargs() -> dict[str, Any]:
    """``Popen`` keywords that keep Windows from allocating a console window.

    The detached worker runs with ``DETACHED_PROCESS``, i.e. with no console of
    its own, so every console program it starts — taskkill, netstat, tasklist,
    npm, the node dev server — makes Windows create a brand-new one: empty
    windows flash on the desktop, and closing the one that ends up hosting node
    delivered CTRL_C_EXIT to it, which the launcher read as "my frontend
    exited" and answered by stopping the backend as well (#1501).

    Stdout and stderr handles are inherited independently of console
    allocation, so a foreground launch still prints exactly as before. Off
    Windows there is nothing to suppress and this is empty.
    """
    if os.name != "nt":
        return {}
    return {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]


def _send_tree_signal(pid: int | None, pgid: int | None, sig: signal.Signals | int) -> None:
    if pid is None:
        return
    if os.name == "nt":
        cmd = ["taskkill", "/PID", str(pid), "/T"]
        if sig == KILL_SIGNAL:
            cmd.append("/F")
        completed = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=SHUTDOWN_REAP_SECONDS,
            **_no_window_kwargs(),
        )
        # Exit code 128 is taskkill's "process not found": the tree is
        # already gone, which is what the caller wanted anyway.
        if completed.returncode not in (0, 128):
            raise RuntimeError(f"taskkill {pid} failed with exit code {completed.returncode}")
        return
    if pgid is not None and hasattr(os, "killpg"):
        os.killpg(pgid, sig)
    else:
        os.kill(pid, sig)


def _signal_target(
    pid: int | None,
    pgid: int | None,
    sig: signal.Signals | int,
    *,
    target: str,
) -> None:
    """Deliver ``sig`` to a process tree, logging failures instead of
    swallowing them.

    A target that is already gone (ESRCH on POSIX, taskkill's "process not
    found" on Windows) has reached the intended end state, so it is not a
    delivery failure. Any other failure is logged with its cause; the
    caller's escalation ladder is unchanged.
    """
    try:
        _send_tree_signal(pid, pgid, sig)
    except ProcessLookupError:
        return
    except Exception:
        logger.warning(
            "failed to send %s to %s",
            getattr(sig, "name", sig),
            target,
            exc_info=True,
        )


def _group_alive(proc: ManagedProcess) -> bool:
    """A group can outlive its leader (npm and worker launchers do this)."""
    if proc.pgid is None or not hasattr(os, "killpg"):
        return False
    try:
        os.killpg(proc.pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate_all(
    processes: list[ManagedProcess], *, force: threading.Event | None = None
) -> None:
    """Stop owned trees together, with one grace period and bounded reaping.

    Capture descendants before signalling their parents: tool subprocesses can
    have their own sessions and become reparented as soon as the backend exits.
    psutil's Process objects guard against PID reuse when signalling them.
    Reused frontends are deliberately absent from ``processes``.
    """
    import psutil

    descendants: dict[int, psutil.Process] = {}
    parents: list[psutil.Process] = []

    def remember_children(parent: psutil.Process) -> None:
        try:
            for child in parent.children(recursive=True):
                descendants.setdefault(child.pid, child)
        except psutil.NoSuchProcess:
            pass
        except psutil.Error:
            logger.warning("Could not enumerate children of pid=%s", parent.pid, exc_info=True)

    def child_alive(child: psutil.Process) -> bool:
        try:
            return child.is_running() and child.status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False
        except psutil.AccessDenied:
            # Still attempt termination; signal failures are logged below.
            return True

    active = []
    for proc in processes:
        running = proc.process.poll() is None
        if running:
            try:
                parent = psutil.Process(proc.process.pid)
                parents.append(parent)
                remember_children(parent)
            except psutil.NoSuchProcess:
                pass
            except psutil.Error:
                logger.warning("Could not inspect %s", proc.name, exc_info=True)
        if running or _group_alive(proc):
            active.append(proc)
            if not running and hasattr(os, "getpgid"):
                # Recover same-group children even when the launcher has
                # already reaped npm or another short-lived parent.
                for child in psutil.process_iter():
                    try:
                        if os.getpgid(child.pid) == proc.pgid:
                            descendants.setdefault(child.pid, child)
                            remember_children(child)
                    except (ProcessLookupError, PermissionError):
                        continue
            _log(_t("start.stopping", name=proc.name, pid=proc.process.pid))

    def signal_trees(sig: signal.Signals | int) -> None:
        for proc in active:
            _signal_target(
                proc.process.pid,
                proc.pgid,
                sig,
                target=f"{proc.name} (pid={proc.process.pid})",
            )
        for child in descendants.values():
            try:
                child.send_signal(sig)
            except psutil.NoSuchProcess:
                pass
            except psutil.Error:
                logger.warning("Could not signal child pid=%s", child.pid, exc_info=True)

    def pending() -> bool:
        for parent in parents:
            if parent.is_running():
                remember_children(parent)
        # poll() also reaps direct children after SIGKILL.
        roots_alive = any([proc.process.poll() is None for proc in active])
        children_alive = False
        for child in list(descendants.values()):
            if child_alive(child):
                children_alive = True
                remember_children(child)
        return roots_alive or children_alive

    if not active and not descendants:
        return
    wake = force if force is not None else threading.Event()
    signal_trees(signal.SIGTERM)
    deadline = time.monotonic() + SHUTDOWN_GRACE_SECONDS
    while pending() and not wake.is_set() and time.monotonic() < deadline:
        wake.wait(min(0.05, max(0.0, deadline - time.monotonic())))
    if pending() or any(_group_alive(proc) for proc in active):
        signal_trees(KILL_SIGNAL)
        # One shared deadline, rather than a timeout for each child.
        deadline = time.monotonic() + SHUTDOWN_REAP_SECONDS
        for proc in active:
            try:
                proc.process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                logger.warning(
                    "Process did not exit after kill: %s (pid=%s)", proc.name, proc.process.pid
                )
        remaining = [child for child in descendants.values() if child_alive(child)]
        _, alive = psutil.wait_procs(remaining, timeout=max(0.0, deadline - time.monotonic()))
        if alive:
            logger.warning("Child processes did not exit after kill: %s", [p.pid for p in alive])


def _terminate(proc: ManagedProcess | None) -> None:
    if proc is not None:
        _terminate_all([proc])


def _stream_output(prefix: str, process: subprocess.Popen[str]) -> None:
    assert process.stdout is not None
    for line in process.stdout:
        print(f"  {prefix:<8} {line.rstrip()}", flush=True)


def _spawn(command: list[str], *, cwd: Path, env: dict[str, str], name: str) -> ManagedProcess:
    kwargs: dict[str, object] = {
        "cwd": str(cwd),
        "env": env,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "bufsize": 1,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            | subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        )
    else:
        kwargs["start_new_session"] = True
    process = subprocess.Popen(command, **kwargs)  # type: ignore[arg-type,call-overload]
    thread = threading.Thread(target=_stream_output, args=(name, process), daemon=True)
    thread.start()
    return ManagedProcess(name=name, process=process, pgid=_get_pgid(process.pid))


def _host_accepts_connection(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def _port_accepts_connection(port: int) -> bool:
    return any(_host_accepts_connection(host, port) for host in LOOPBACK_HOSTS)


def _port_listeners(port: int) -> list[tuple[int, str]]:
    """Best-effort list of ``(pid, command)`` for processes listening on ``port``."""
    if os.name == "nt":
        return _port_listeners_windows(port)
    lsof = shutil.which("lsof")
    if not lsof:
        return []
    try:
        completed = subprocess.run(
            [lsof, "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp"],
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3,
        )
    except Exception:
        return []
    pids: list[int] = []
    for line in (completed.stdout or "").splitlines():
        if not line.startswith("p"):
            continue
        try:
            pid = int(line[1:])
        except ValueError:
            continue
        if pid not in pids:
            pids.append(pid)
    return [(pid, _process_command(pid) or "?") for pid in pids]


def _port_listeners_windows(port: int) -> list[tuple[int, str]]:
    netstat = shutil.which("netstat")
    if not netstat:
        return []
    try:
        completed = subprocess.run(
            [netstat, "-ano", "-p", "tcp"],
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            **_no_window_kwargs(),
        )
    except Exception:
        return []
    pids: list[int] = []
    for line in (completed.stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP" or parts[3].upper() != "LISTENING":
            continue
        if not parts[1].endswith(f":{port}"):
            continue
        try:
            pid = int(parts[4])
        except ValueError:
            continue
        if pid not in pids:
            pids.append(pid)
    tasklist = shutil.which("tasklist")
    listeners: list[tuple[int, str]] = []
    for pid in pids:
        name = ""
        if tasklist:
            try:
                result = subprocess.run(
                    [tasklist, "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                    check=False,
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=3,
                    **_no_window_kwargs(),
                )
                first = (result.stdout or "").strip().splitlines()[:1]
                if first and first[0].startswith('"'):
                    name = first[0].split('","')[0].strip('"')
            except Exception:
                name = ""
        listeners.append((pid, name or "?"))
    return listeners


def _suggest_free_port(preferred: int, taken: set[int]) -> int:
    for candidate in range(preferred, min(preferred + 200, 65536)):
        if candidate not in taken and not _port_accepts_connection(candidate):
            return candidate
    return preferred


def _prompt_port(label: str, *, default: int, taken: set[int]) -> int:
    while True:
        try:
            raw = input(f"{label} [{default}]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            raise SystemExit(130) from None
        value = raw or str(default)
        try:
            port = int(value)
        except ValueError:
            port = -1
        if 1 <= port <= 65535 and port not in taken and not _port_accepts_connection(port):
            return port
        _log(_t("start.port_invalid", value=value))


def _prompt_conflict_choice() -> str:
    _log("")
    _log(f"  [1] {_t('start.port_option_change')}")
    _log(f"  [2] {_t('start.port_option_kill')}")
    while True:
        try:
            raw = input(f"{_t('init.choice')} [1/2]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            raise SystemExit(130) from None
        if raw in {"1", "2"}:
            return raw
        _log(_t("init.choice_invalid"))


def _persist_ports(settings_dir: Path, backend_port: int, frontend_port: int) -> Path:
    from deeptutor.services.config.runtime_settings import RuntimeSettingsService

    service = RuntimeSettingsService.get_instance(settings_dir)
    system = service.load_system(include_process_overrides=False)
    system["backend_port"] = backend_port
    system["frontend_port"] = frontend_port
    service.save_system(system)
    return service.path_for("system")


def _prompt_new_ports(
    *,
    backend_port: int,
    frontend_port: int,
    check_frontend: bool,
    settings_dir: Path,
) -> tuple[int, int]:
    backend_occupied = _port_accepts_connection(backend_port)
    new_backend = _prompt_port(
        _t("init.backend_port"),
        default=_suggest_free_port(backend_port + 1, {frontend_port})
        if backend_occupied
        else backend_port,
        taken={frontend_port} if check_frontend else set(),
    )
    new_frontend = frontend_port
    if check_frontend:
        frontend_occupied = _port_accepts_connection(frontend_port)
        new_frontend = _prompt_port(
            _t("init.frontend_port"),
            default=_suggest_free_port(frontend_port + 1, {new_backend})
            if frontend_occupied
            else frontend_port,
            taken={new_backend},
        )
    path = _persist_ports(settings_dir, new_backend, new_frontend)
    _log(_t("start.port_saved", path=path))
    return new_backend, new_frontend


def _kill_port_listeners(
    listeners: dict[int, list[tuple[int, str]]],
    *,
    listener_guard: Callable[[int, int], bool] | None = None,
) -> None:
    """Signal every port listener with the SIGTERM -> SIGKILL ladder.

    One unreachable listener does not stop the others from being signalled,
    and each failed delivery leaves a warning in the log instead of a silent
    zombie.
    """
    for port, entries in listeners.items():
        for pid, command in entries:
            if listener_guard is not None and not listener_guard(port, pid):
                continue
            _log(_t("start.port_killing", pid=pid, command=command))
            target = f"port {port} listener (pid={pid})"
            _signal_target(pid, None, signal.SIGTERM, target=target)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and _port_accepts_connection(port):
            time.sleep(0.2)
        if _port_accepts_connection(port):
            for pid, _command in entries:
                if listener_guard is not None and not listener_guard(port, pid):
                    continue
                target = f"port {port} listener (pid={pid})"
                _signal_target(pid, None, KILL_SIGNAL, target=target)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and _port_accepts_connection(port):
                time.sleep(0.2)
        if _port_accepts_connection(port):
            pids = ", ".join(str(pid) for pid, _command in entries) or "?"
            _log(_t("start.port_kill_failed", port=port, pid=pids))
        else:
            _log(_t("start.port_freed", port=port))


def _owned_orphan_started_at(
    pid: int, *, role: str, runtime_home: Path, frontend_cwd: Path | None
) -> float | None:
    """Identify this deployment's abandoned listener without trusting its title.

    #1795: an unattended restart may reclaim only a launcher-owned child whose
    supervisor is gone. Unknown metadata, another home, or a live supervisor
    must preserve the existing port-conflict failure.
    """
    import psutil

    try:
        process = psutil.Process(pid)
        env = process.environ()
        home = env.get(DEEPTUTOR_HOME_ENV)
        if not home or Path(home).resolve() != runtime_home.resolve():
            return None
        supervisor = int(env.get(LAUNCHER_PID_ENV) or env.get(SUPERVISOR_PID_ENV) or "0")
        if supervisor <= 0 or _is_pid_alive(supervisor):
            return None
        if role == "start.backend":
            # Framework Python on macOS runs Python.app after entering through
            # the sys.executable launcher. Compare actual process executables
            # on both sides so that our own backend is not mistaken for a
            # foreign interpreter.
            interpreter = Path(psutil.Process().exe()).resolve()
            # Multiprocess uvicorn workers have spawn command lines; their
            # parent carries the exact application command and interpreter.
            for candidate in [process, *process.parents()]:
                if candidate.pid <= 1:
                    break
                args = candidate.cmdline()
                if any(
                    args[i : i + 3] == ["-m", "uvicorn", "deeptutor.api.main:app"]
                    for i in range(len(args) - 2)
                ):
                    if (
                        Path(candidate.exe()).resolve() == interpreter
                        and Path(candidate.cwd()).resolve() == runtime_home.resolve()
                    ):
                        return process.create_time()
        elif frontend_cwd is not None:
            cwd = Path(process.cwd()).resolve()
            args = process.cmdline()
            if cwd != frontend_cwd.resolve() or Path(process.exe()).stem.lower() != "node":
                return None
            if any(arg.startswith("next-server (") for arg in args) or any(
                Path(arg).name == "server.js" and (cwd / arg).resolve() == cwd / "server.js"
                for arg in args
            ):
                return process.create_time()
    except (psutil.Error, OSError, ValueError):
        return None
    return None


def _resolve_port_conflicts(
    *,
    backend_port: int,
    frontend_port: int,
    check_frontend: bool,
    settings_dir: Path,
    runtime_home: Path | None = None,
    frontend_cwd: Path | None = None,
) -> tuple[int, int]:
    """Return free ``(backend_port, frontend_port)``, resolving conflicts interactively.

    Without a TTY, reclaim verified orphaned children of this deployment once;
    unknown or foreign listeners retain the historical port-conflict failure.
    """
    reclaimed = False
    while True:
        roles = [("start.backend", backend_port)]
        if check_frontend:
            roles.append(("start.frontend", frontend_port))
        occupied = [(key, port) for key, port in roles if _port_accepts_connection(port)]
        if not occupied:
            return backend_port, frontend_port

        listeners = {port: _port_listeners(port) for _key, port in occupied}
        _log(_t("start.port_conflict_title"))
        for key, port in occupied:
            _log(_t("start.port_conflict_line", role=_t(key), port=port))
            entries = listeners[port]
            if not entries:
                _log(_t("start.port_conflict_unknown_proc"))
            for pid, command in entries:
                _log(_t("start.port_conflict_proc", pid=pid, command=command))

        if sys.stdin is None or not sys.stdin.isatty():
            if not reclaimed and runtime_home is not None:
                roles_by_port = {port: key for key, port in occupied}
                identities = {
                    (port, pid): _owned_orphan_started_at(
                        pid,
                        role=roles_by_port[port],
                        runtime_home=runtime_home,
                        frontend_cwd=frontend_cwd,
                    )
                    for port, entries in listeners.items()
                    for pid, _command in entries
                }
                if (
                    all(listeners.values())
                    and identities
                    and all(started is not None for started in identities.values())
                ):

                    def still_owned(port: int, pid: int) -> bool:
                        return (
                            _owned_orphan_started_at(
                                pid,
                                role=roles_by_port[port],
                                runtime_home=runtime_home,
                                frontend_cwd=frontend_cwd,
                            )
                            == identities[(port, pid)]
                        )

                    _kill_port_listeners(listeners, listener_guard=still_owned)
                    reclaimed = True
                    continue
            joined = ", ".join(str(port) for _key, port in occupied)
            raise SystemExit(_t("start.port_in_use", ports=joined))

        if _prompt_conflict_choice() == "1":
            backend_port, frontend_port = _prompt_new_ports(
                backend_port=backend_port,
                frontend_port=frontend_port,
                check_frontend=check_frontend,
                settings_dir=settings_dir,
            )
        else:
            _kill_port_listeners(listeners)


def _wait_for_http(
    *,
    name: str,
    url: str,
    process: ManagedProcess | None,
    timeout: int,
    env_name: str,
    should_stop: Callable[[], bool],
) -> None:
    _log(_t("start.waiting_for", name=name, url=url))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if should_stop():
            return
        if process is not None and process.process.poll() is not None:
            raise RuntimeError(_t("start.exited", name=name, code=process.process.returncode))
        try:
            with _LOOPBACK_OPENER.open(url, timeout=1):  # noqa: S310  # nosec B310 - loopback health-check URL constructed by caller
                _log(_t("start.ready", name=name))
                return
        except (urlerror.URLError, TimeoutError, OSError):
            time.sleep(0.5)
    raise RuntimeError(_t("start.not_ready", name=name, timeout=timeout, env=env_name))


def _http_ready(url: str, *, timeout: float) -> bool:
    try:
        with _LOOPBACK_OPENER.open(url, timeout=timeout):  # noqa: S310  # nosec B310 - loopback health check
            return True
    except (urlerror.URLError, TimeoutError, OSError):
        return False


def _packaged_web_dir() -> Path | None:
    try:
        import deeptutor_web
    except ImportError:
        return None
    path = Path(deeptutor_web.__file__).resolve().parent
    return path if (path / "server.js").exists() else None


def _copy_packaged_web_if_needed(
    packaged: Path,
    *,
    home: Path,
    api_base: str,
    auth_enabled: bool,
) -> Path:
    """Copy packaged Next.js standalone files into a writable runtime cache.

    Next public variables are inlined at build time, so placeholders must be
    replaced before ``server.js`` starts. The installed package may live in a
    read-only site-packages directory; the cache keeps mutation local to the
    active workspace.
    """

    cache = home / WEB_CACHE_DIR
    marker = cache / ".deeptutor-web-runtime.json"
    source_server = packaged / "server.js"
    marker_payload = {
        "source": str(packaged),
        "source_mtime_ns": source_server.stat().st_mtime_ns,
        "api_base": api_base,
        "auth_enabled": bool(auth_enabled),
    }
    if (cache / "server.js").exists():
        try:
            if json.loads(marker.read_text(encoding="utf-8")) == marker_payload:
                return cache
        except Exception:
            pass

    if cache.exists():
        shutil.rmtree(cache)
    shutil.copytree(packaged, cache)
    _patch_packaged_web_placeholders(
        cache,
        api_base=api_base,
        auth_enabled="true" if auth_enabled else "false",
    )
    marker.write_text(json.dumps(marker_payload, indent=2), encoding="utf-8")
    return cache


def _patch_packaged_web_placeholders(
    web_dir: Path,
    *,
    api_base: str,
    auth_enabled: str,
) -> None:
    replacements = {
        "__NEXT_PUBLIC_API_BASE_PLACEHOLDER__": api_base,
        "__NEXT_PUBLIC_AUTH_ENABLED_PLACEHOLDER__": auth_enabled,
    }
    roots = [web_dir / ".next", web_dir / "server.js"]
    for root in roots:
        paths = [root] if root.is_file() else root.rglob("*") if root.exists() else []
        for path in paths:
            if not path.is_file() or path.suffix not in {".js", ".json", ".html", ".txt"}:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            updated = text
            for placeholder, value in replacements.items():
                updated = updated.replace(placeholder, value)
            if updated != text:
                path.write_text(updated, encoding="utf-8")


def _source_web_dir(home: Path) -> Path | None:
    candidates = [home / "web", PACKAGE_ROOT / "web"]
    for path in candidates:
        if (path / "package.json").exists():
            return path
    return None


def _ensure_web_dependencies(source: Path, npm: str) -> None:
    """Install ``web/node_modules`` on a source checkout that has none.

    ``pip install -e ".[cli]"`` never touches npm, so a fresh clone would hand
    the dev server a missing ``next`` binary and die on Node's MODULE_NOT_FOUND
    (#709). Prefer ``npm ci`` — reproducible and faster — and fall back to
    ``npm install`` when the checkout has no lockfile. Output is left on the
    terminal so a failing install explains itself. No-op once installed, which
    keeps it cheap on the launcher's repeated resolve path.
    """
    if (source / "node_modules").exists():
        return
    action = "ci" if (source / "package-lock.json").exists() else "install"
    _log(f"web/node_modules not found — running `npm {action}` in {source} ...")
    result = subprocess.run([npm, action], cwd=source, **_no_window_kwargs())
    if result.returncode != 0:
        raise SystemExit(
            f"`npm {action}` failed (exit {result.returncode}). "
            "Fix the error above, then retry `deeptutor start`."
        )


def _source_production_env(*, api_base: str, auth_enabled: bool) -> dict[str, str]:
    """Environment shared by the source production build and server."""

    env = os.environ.copy()
    env["DEEPTUTOR_NEXT_DIST_DIR"] = SOURCE_PRODUCTION_DIST_DIR
    env["NEXT_PUBLIC_API_BASE"] = api_base
    env["NEXT_PUBLIC_AUTH_ENABLED"] = "true" if auth_enabled else "false"
    return env


def _source_build_fingerprint(source: Path, env: dict[str, str]) -> str:
    """Hash source inputs and build-time public settings for build reuse."""

    digest = hashlib.sha256()
    for key in (
        "DEEPTUTOR_NEXT_DIST_DIR",
        "NEXT_PUBLIC_API_BASE",
        "NEXT_PUBLIC_AUTH_ENABLED",
    ):
        digest.update(key.encode("utf-8"))
        digest.update(b"\0")
        digest.update(env.get(key, "").encode("utf-8"))
        digest.update(b"\0")

    version_file = PACKAGE_ROOT / "deeptutor" / "__version__.py"
    candidates: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in SOURCE_BUILD_EXCLUDED_DIRS and not name.startswith(".next")
        )
        root = Path(dirpath)
        candidates.extend(root / name for name in sorted(filenames))
    if version_file.is_file():
        candidates.append(version_file)

    for path in candidates:
        relative = (
            path.relative_to(source).as_posix()
            if path.is_relative_to(source)
            else f"../deeptutor/{path.name}"
        )
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def _ensure_source_production_build(
    source: Path,
    npm: str,
    *,
    api_base: str,
    auth_enabled: bool,
) -> None:
    """Build source installs once, then reuse them until an input changes.

    Long-running ``deeptutor start`` processes must not use ``next dev``: its
    compiler and HMR caches are development machinery, and a v1.5.7 deployment
    grew past 14 GB before V8 aborted.  A dedicated dist directory lets an
    explicit ``--dev`` server keep using ``.next`` without either mode erasing
    the other's output.
    """

    env = _source_production_env(api_base=api_base, auth_enabled=auth_enabled)
    dist = source / SOURCE_PRODUCTION_DIST_DIR
    marker = dist / SOURCE_BUILD_MARKER
    payload = {"fingerprint": _source_build_fingerprint(source, env)}
    if (dist / "BUILD_ID").is_file() and (dist / "standalone" / "server.js").is_file():
        try:
            if json.loads(marker.read_text(encoding="utf-8")) == payload:
                _prepare_source_standalone(source)
                return
        except Exception:
            pass

    _log(f"Building the source frontend for production in {source} ...")
    # Next rewrites these source-controlled files to point at whichever dist
    # directory was built most recently. Preserve the developer's versions so
    # a production launch neither dirties the checkout nor breaks the next
    # explicit ``--dev`` typecheck.
    generated_config = [source / "next-env.d.ts", source / "tsconfig.json"]
    snapshots = {path: path.read_bytes() if path.is_file() else None for path in generated_config}
    try:
        result = subprocess.run([npm, "run", "build"], cwd=source, env=env, **_no_window_kwargs())
    finally:
        for path, original in snapshots.items():
            if original is None:
                path.unlink(missing_ok=True)
            elif not path.is_file() or path.read_bytes() != original:
                path.write_bytes(original)
    if result.returncode != 0:
        raise SystemExit(
            f"`npm run build` failed (exit {result.returncode}). "
            "Fix the error above, then retry `deeptutor start`."
        )
    if not (dist / "BUILD_ID").is_file():
        raise SystemExit(f"`npm run build` completed without creating {dist / 'BUILD_ID'}.")
    _prepare_source_standalone(source)
    marker.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _prepare_source_standalone(source: Path) -> Path:
    """Add static/public assets omitted from Next's standalone directory."""

    dist = source / SOURCE_PRODUCTION_DIST_DIR
    standalone = dist / "standalone"
    if not (standalone / "server.js").is_file():
        raise SystemExit(
            f"`npm run build` did not create the standalone server at {standalone / 'server.js'}."
        )
    static = dist / "static"
    if static.is_dir():
        shutil.copytree(
            static,
            standalone / SOURCE_PRODUCTION_DIST_DIR / "static",
            dirs_exist_ok=True,
        )
    public = source / "public"
    if public.is_dir():
        shutil.copytree(public, standalone / "public", dirs_exist_ok=True)
    return standalone


def _resolve_frontend(
    home: Path,
    frontend_port: int,
    *,
    api_base: str,
    auth_enabled: bool,
    dev: bool = False,
) -> FrontendRuntime:
    packaged = _packaged_web_dir()
    node = shutil.which("node")
    if packaged is not None:
        if not node:
            raise SystemExit("Node.js 20+ is required to run the packaged DeepTutor Web app.")
        runtime_web = _copy_packaged_web_if_needed(
            packaged,
            home=home,
            api_base=api_base,
            auth_enabled=auth_enabled,
        )
        return FrontendRuntime("packaged", [node, str(runtime_web / "server.js")], runtime_web)

    source = _source_web_dir(home)
    if source is not None:
        npm = shutil.which("npm")
        if not npm:
            raise SystemExit(
                "npm not found. Source installs require Node.js/npm and `cd web && npm install`."
            )
        _ensure_web_dependencies(source, npm)
        if not dev:
            if not node:
                raise SystemExit("Node.js 20+ is required to run the source production build.")
            _ensure_source_production_build(
                source,
                npm,
                api_base=api_base,
                auth_enabled=auth_enabled,
            )
            standalone = source / SOURCE_PRODUCTION_DIST_DIR / "standalone"
            return FrontendRuntime(
                "source-production",
                [node, str(standalone / "server.js")],
                standalone,
            )
        return FrontendRuntime(
            "source", [npm, "run", "dev", "--", "--port", str(frontend_port)], source
        )

    raise SystemExit(
        "DeepTutor Web assets are not installed. Install the full app with `pip install -U deeptutor`, "
        "or run from a source checkout that contains `web/`."
    )


def _coerce_pid(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | str):
        return None
    try:
        pid = int(value)
    except (TypeError, ValueError):
        return None
    return pid if pid > 0 else None


def _coerce_port(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | str):
        return None
    try:
        port = int(value)
    except (TypeError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def _local_app_url(value: object, port: int) -> str:
    fallback = f"http://localhost:{port}"
    if not isinstance(value, str) or not value.strip():
        return fallback
    raw = value.strip().rstrip("/")
    try:
        parsed = urlparse.urlparse(raw)
    except ValueError:
        return fallback
    if parsed.scheme not in {"http", "https"}:
        return fallback
    if parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        return fallback
    if parsed.port != port:
        return fallback
    return raw


def _detect_existing_source_frontend(frontend: FrontendRuntime) -> ExistingFrontendRuntime | None:
    """Return an already-running Next dev server for this source checkout."""

    if frontend.kind != "source":
        return None

    lock_candidates = [
        frontend.cwd / ".next" / "dev" / "lock",
        frontend.cwd / ".next" / "lock",
    ]
    for lock_path in lock_candidates:
        try:
            payload = json.loads(lock_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        port = _coerce_port(payload.get("port"))
        if port is None:
            continue
        pid = _coerce_pid(payload.get("pid"))
        if not _is_pid_alive(pid) and not _port_accepts_connection(port):
            continue
        return ExistingFrontendRuntime(
            url=_local_app_url(payload.get("appUrl"), port),
            port=port,
            pid=pid,
            lock_path=lock_path,
        )
    return None


def _process_command(pid: int | None) -> str:
    if pid is None or os.name == "nt":
        return ""
    ps = shutil.which("ps")
    if not ps:
        return ""
    try:
        completed = subprocess.run(
            [ps, "-p", str(pid), "-o", "command="],
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
        )
    except Exception:
        return ""
    return (completed.stdout or "").strip()


def _looks_like_next_process(pid: int | None) -> bool:
    command = _process_command(pid).lower()
    return bool(
        command
        and ("next-server" in command or "next/dist/bin/next" in command or " next dev" in command)
    )


def _stop_unhealthy_source_frontend(frontend: ExistingFrontendRuntime) -> bool:
    """Stop a locked Next dev server only when the lock points at Next itself."""

    if frontend.pid is None:
        return False
    if not _is_pid_alive(frontend.pid):
        try:
            frontend.lock_path.unlink(missing_ok=True)
        except OSError:
            pass
        return True
    if not _looks_like_next_process(frontend.pid):
        return False

    pgid = _get_pgid(frontend.pid)
    try:
        _send_tree_signal(frontend.pid, pgid, signal.SIGTERM)
    except Exception:
        return False

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and _is_pid_alive(frontend.pid):
        time.sleep(0.2)

    if _is_pid_alive(frontend.pid):
        try:
            _send_tree_signal(frontend.pid, pgid, KILL_SIGNAL)
        except Exception:
            return False
        time.sleep(0.5)

    try:
        frontend.lock_path.unlink(missing_ok=True)
    except OSError:
        pass
    return not _http_ready(frontend.url, timeout=0.5)


def _install_signal_handlers(
    request_shutdown: Callable[[str | None], None],
    *,
    ignore_sigint: bool = False,
) -> None:
    def _handler(signum: int, _frame) -> None:
        try:
            signal_name = signal.Signals(signum).name
        except ValueError:
            signal_name = str(signum)
        request_shutdown(signal_name)

    if ignore_sigint:
        try:
            signal.signal(signal.SIGINT, signal.SIG_IGN)
        except (OSError, ValueError):
            pass

    sig_names = (
        ("SIGTERM", "SIGHUP", "SIGBREAK")
        if ignore_sigint
        else (
            "SIGINT",
            "SIGTERM",
            "SIGHUP",
            "SIGBREAK",
        )
    )
    for sig_name in sig_names:
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _handler)
        except (OSError, ValueError):
            continue


def _open_frontend_in_browser(url: str) -> None:
    """Best-effort browser launch; the printed URL remains the fallback."""

    try:
        import webbrowser

        webbrowser.open(url)
    except Exception:
        return


def _detached_process_alive(state: dict[str, Any] | None) -> bool:
    """A recycled PID cannot own an earlier launcher's state file."""
    if not state:
        return False
    pid = _coerce_pid(state.get("pid"))
    if pid is None or not _is_pid_alive(pid):
        return False
    started = state.get("started_at")
    if isinstance(started, bool) or not isinstance(started, (int, float)) or started <= 0:
        return True  # Legacy state only recorded a PID.

    import psutil

    try:
        return psutil.Process(pid).create_time() <= started + 1
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


def _launch_detached(
    runtime_home: Path,
    *,
    dev: bool,
    open_browser: bool,
) -> None:
    """Start a launcher outside the caller's console process group."""

    paths = _detached_launcher_paths(runtime_home)
    existing = _read_detached_state(paths)
    existing_pid = _coerce_pid(existing.get("pid")) if existing is not None else None
    if _detached_process_alive(existing):
        _log(_t("start.detached_already_running", pid=existing_pid, log=paths.log))
        return

    paths.state.unlink(missing_ok=True)
    paths.stop.unlink(missing_ok=True)
    paths.state.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(16)
    command = [
        sys.executable,
        "-m",
        "deeptutor_cli.main",
        "start",
        "--home",
        str(runtime_home.resolve()),
    ]
    if dev:
        command.append("--dev")
    if not open_browser:
        command.append("--no-browser")

    env = os.environ.copy()
    env[DEEPTUTOR_HOME_ENV] = str(runtime_home.resolve())
    env[DETACHED_WORKER_ENV] = "1"
    env[DETACHED_TOKEN_ENV] = token
    env["PYTHONSAFEPATH"] = "1"
    kwargs: dict[str, Any] = {
        "cwd": str(runtime_home),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stderr": subprocess.STDOUT,
        "close_fds": True,
        "shell": False,
    }
    if sys.platform == "win32":
        # A venv redirector's interpreter child must inherit a hidden console;
        # DETACHED_PROCESS lets that child allocate a visible console (#2421).
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            | subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        )
    else:
        kwargs["start_new_session"] = True

    with paths.log.open("a", encoding="utf-8") as log:
        process = subprocess.Popen(command, stdout=log, **kwargs)  # nosec B603

    _write_detached_state(
        paths,
        {
            "version": 1,
            "token": token,
            "pid": process.pid,
            "status": "starting",
            "home": str(runtime_home.resolve()),
            "log": str(paths.log.resolve()),
            "dev": dev,
            "started_at": time.time(),
        },
    )
    _log(_t("start.detached_started", pid=process.pid))
    _log(_t("start.detached_log", path=paths.log))
    _log(_t("start.detached_stop_hint", home=runtime_home.resolve()))


def _mark_detached_ready(
    paths: DetachedLauncherPaths,
    *,
    token: str,
    frontend_url: str,
    backend_port: int,
    frontend_port: int,
) -> None:
    state = _read_detached_state(paths)
    if state is None or state.get("token") != token:
        return
    state.update(
        {
            "status": "ready",
            "frontend_url": frontend_url,
            "backend_port": backend_port,
            "frontend_port": frontend_port,
            "ready_at": time.time(),
        }
    )
    _write_detached_state(paths, state)


def stop(home: str | Path | None = None, *, timeout: float = 15) -> bool:
    """Request a graceful stop from a detached DeepTutor launcher."""

    runtime_home = get_runtime_home(home)
    try:
        validate_runtime_home(runtime_home)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    global _ACTIVE_LABELS
    _ACTIVE_LABELS = labels_for(resolve_language())
    paths = _detached_launcher_paths(runtime_home)
    state = _read_detached_state(paths)
    token = str(state.get("token") or "") if state is not None else ""
    pid = _coerce_pid(state.get("pid")) if state is not None else None
    if not token or not _detached_process_alive(state):
        paths.state.unlink(missing_ok=True)
        paths.stop.unlink(missing_ok=True)
        _log(_t("stop.not_running"))
        return False

    paths.stop.parent.mkdir(parents=True, exist_ok=True)
    paths.stop.write_text(token, encoding="utf-8")
    _log(_t("stop.requested", pid=pid))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = _read_detached_state(paths)
        if current is None or current.get("token") != token or not _detached_process_alive(current):
            _clear_detached_runtime(paths, token)
            _log(_t("stop.complete"))
            return True
        time.sleep(0.1)
    raise SystemExit(_t("stop.timeout", pid=pid, log=paths.log))


def _handoff_pending_update(
    runtime_home: Path,
    *,
    restart_argv: list[str],
    parent_pid: int | None = None,
    worker_launcher: Callable[[Path], None] | None = None,
) -> bool:
    """Hand a pending Web update to a detached worker before shutdown."""

    from deeptutor.services.app_update import (
        SYSTEMD_UPDATE_REASON,
        UpdateJobStore,
        launch_update_worker,
        running_under_systemd_service,
        update_store_root,
    )

    store = UpdateJobStore(update_store_root(runtime_home))
    try:
        job = store.load()
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return False
    if job.status != "pending":
        return False
    # A pending job from an older backend can reach this launcher despite the
    # API guard. Keep the service alive: setsid does not leave its cgroup.
    if running_under_systemd_service():
        try:
            store.mark_failed(job.id, SYSTEMD_UPDATE_REASON)
        except Exception as exc:
            _log(f"Could not record rejected systemd update: {exc}")
        return False
    try:
        store.prepare_handoff(
            job.id,
            home=runtime_home,
            restart_argv=restart_argv,
        )
        if worker_launcher is not None:
            worker_launcher(store.root)
        else:
            launch_update_worker(store.root, parent_pid=parent_pid or os.getpid())
    except Exception as exc:
        try:
            store.mark_failed(job.id, f"Launcher handoff failed: {exc}")
        except Exception as mark_exc:
            _log(
                f"Launcher handoff failed for update {job.id}: {exc} "
                f"(could not record failure: {mark_exc})"
            )
        return False
    return True


def _complete_restarted_update(runtime_home: Path) -> bool:
    """Mark an update successful only after both managed servers are ready."""

    from deeptutor.services.app_update import UpdateJobStore, update_store_root

    store = UpdateJobStore(update_store_root(runtime_home))
    try:
        job = store.load()
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return False
    if job.status != "restarting" or job.restart_home != str(runtime_home.resolve()):
        return False
    store.mark_succeeded(job.id)
    return True


def _fail_restarted_update(runtime_home: Path, error: str) -> bool:
    """Record a restart that will not reach readiness, so clients stop waiting.

    Without this, a launcher that exits before ``_complete_restarted_update``
    leaves the job in ``restarting`` while nothing listens (see #2330).
    """

    from deeptutor.services.app_update import UpdateJobStore, update_store_root

    store = UpdateJobStore(update_store_root(runtime_home))
    try:
        job = store.load()
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return False
    if job.status != "restarting" or job.restart_home != str(runtime_home.resolve()):
        return False
    store.mark_failed(job.id, error)
    return True


def start(
    home: str | Path | None = None,
    *,
    dev: bool = False,
    detach: bool = False,
    open_browser: bool = True,
) -> None:
    _relax_console_encoding()
    runtime_home = get_runtime_home(home)
    try:
        validate_runtime_home(runtime_home)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    runtime_home.mkdir(parents=True, exist_ok=True)

    global _ACTIVE_LABELS
    language = resolve_language()
    _ACTIVE_LABELS = labels_for(language)
    if detach:
        _launch_detached(runtime_home, dev=dev, open_browser=open_browser)
        return

    detached_token = os.getenv(DETACHED_TOKEN_ENV, "").strip()
    detached_worker = os.getenv(DETACHED_WORKER_ENV) == "1" and bool(detached_token)
    detached_paths = _detached_launcher_paths(runtime_home) if detached_worker else None
    restart_argv = ["start", "--home", str(runtime_home.resolve())]
    if dev:
        restart_argv.append("--dev")
    os.environ[DEEPTUTOR_HOME_ENV] = str(runtime_home)
    _reset_runtime_singletons()

    from deeptutor.services.config import (
        HTTP_KEEP_ALIVE_TIMEOUT,
        SETTINGS_DERIVED_ENV_KEYS,
        ensure_runtime_settings_files,
        export_runtime_settings_to_env,
        get_runtime_settings_service,
        get_ws_max_size,
        load_auth_settings,
        load_launch_settings,
        load_system_settings,
    )
    from deeptutor.services.setup import init_user_directories

    init_user_directories(runtime_home)
    ensure_runtime_settings_files()
    settings = load_launch_settings(runtime_home)
    backend_workers = max(1, int(load_system_settings().get("backend_workers") or 1))
    runtime_env = export_runtime_settings_to_env(overwrite=True)
    auth_enabled = bool(load_auth_settings()["enabled"])

    backend_port = settings.backend_port
    frontend_port = settings.frontend_port
    backend_url = f"http://127.0.0.1:{backend_port}"
    api_base = (
        runtime_env.get("NEXT_PUBLIC_API_BASE_EXTERNAL")
        or runtime_env.get("NEXT_PUBLIC_API_BASE")
        or backend_url
    )
    frontend = _resolve_frontend(
        runtime_home,
        frontend_port,
        api_base=api_base,
        auth_enabled=auth_enabled,
        dev=dev,
    )
    existing_frontend = _detect_existing_source_frontend(frontend)
    if existing_frontend is not None and not _http_ready(
        existing_frontend.url, timeout=FRONTEND_REUSE_PROBE_TIMEOUT
    ):
        pid = existing_frontend.pid if existing_frontend.pid is not None else "unknown"
        _log(_t("start.restarting_frontend", url=existing_frontend.url, pid=pid))
        if not _stop_unhealthy_source_frontend(existing_frontend):
            raise SystemExit(
                _t("start.frontend_restart_failed", url=existing_frontend.url, pid=pid)
            )
        existing_frontend = None
    if existing_frontend is not None:
        frontend_port = existing_frontend.port

    resolved_backend, resolved_frontend = _resolve_port_conflicts(
        backend_port=backend_port,
        frontend_port=frontend_port,
        check_frontend=existing_frontend is None,
        settings_dir=settings.settings_dir,
        runtime_home=runtime_home,
        frontend_cwd=frontend.cwd,
    )
    if (resolved_backend, resolved_frontend) != (backend_port, frontend_port):
        backend_port, frontend_port = resolved_backend, resolved_frontend
        runtime_env = export_runtime_settings_to_env(overwrite=True)
        backend_url = f"http://127.0.0.1:{backend_port}"
        api_base = (
            runtime_env.get("NEXT_PUBLIC_API_BASE_EXTERNAL")
            or runtime_env.get("NEXT_PUBLIC_API_BASE")
            or backend_url
        )
        frontend = _resolve_frontend(
            runtime_home,
            frontend_port,
            api_base=api_base,
            auth_enabled=auth_enabled,
            dev=dev,
        )

    frontend_url = (
        existing_frontend.url
        if existing_frontend is not None
        else f"http://localhost:{frontend_port}"
    )

    print_banner(language=language, mode_key="start.mode")
    _log(f"{_t('start.backend'):<10} {backend_url}")
    if api_base != backend_url:
        _log(f"{_t('start.browser_api'):<10} {api_base}")
    _log(f"{_t('start.frontend'):<10} {frontend_url}")
    _log(f"{_t('start.workspace'):<10} {runtime_home}")
    _log(f"{_t('start.frontend_runtime')}: {frontend.kind}")
    _log(_t("start.press_ctrl_c"))

    common_env = os.environ.copy()
    common_env.update(runtime_env)
    common_env[DEEPTUTOR_HOME_ENV] = str(runtime_home)
    common_env["BACKEND_PORT"] = str(backend_port)
    common_env["FRONTEND_PORT"] = str(frontend_port)
    common_env["PORT"] = str(frontend_port)
    common_env["HOSTNAME"] = "0.0.0.0"
    common_env["NEXT_PUBLIC_API_BASE"] = api_base
    common_env["NEXT_PUBLIC_AUTH_ENABLED"] = "true" if auth_enabled else "false"
    # The Next.js middleware (web/proxy.ts) runs in the frontend's Node runtime
    # and reads these at request time to forward /api/* and /ws/* to the backend
    # and to gate the login redirect. The browser uses relative paths, so the
    # frontend server reaches the backend on the IPv4 loopback at the resolved port —
    # use backend_url (not api_base, which may be an external browser URL).
    common_env["DEEPTUTOR_API_BASE_URL"] = backend_url
    common_env["DEEPTUTOR_AUTH_ENABLED"] = "true" if auth_enabled else "false"
    common_env["PYTHONUNBUFFERED"] = "1"
    common_env["PYTHONIOENCODING"] = "utf-8:replace"
    common_env["PYTHONSAFEPATH"] = "1"
    # Anchor for deeptutor.runtime.memory_probe: the backend and the frontend
    # are siblings under this process, so only the supervisor's pid identifies
    # the tree that is "DeepTutor". Without it the probe can only measure the
    # backend itself.
    common_env[SUPERVISOR_PID_ENV] = str(os.getpid())
    common_env[LAUNCHER_PID_ENV] = str(os.getpid())
    common_env.pop(DETACHED_WORKER_ENV, None)
    common_env.pop(DETACHED_TOKEN_ENV, None)
    _apply_single_user_allocator_env(common_env)
    # ``DEEPTUTOR_NEXT_DIST_DIR`` is a build-only override.  In particular it
    # must not leak into the backend: commands launched by agent tools inherit
    # the backend environment, and an ordinary ``npm run build`` would then
    # clean the live ``.next-deeptutor`` tree out from under the standalone
    # server.  The generated server.js already embeds its distDir in
    # ``__NEXT_PRIVATE_STANDALONE_CONFIG``, so neither long-running child needs
    # this variable after the build has completed.
    common_env.pop("DEEPTUTOR_NEXT_DIST_DIR", None)
    # Name the variables the children should read as "the launcher rendered this
    # out of the settings files", so the backend does not mistake our own export
    # for a deployment override and answer forever with the value it started with
    # — that is how the update-check toggle wrote system.json while the live API
    # kept reporting the old state (#1536). A key we then overwrote with a
    # resolved value (a port moved after a conflict, the browser-facing API base)
    # is deliberately left off: there the environment is the newer truth.
    derived_keys = get_runtime_settings_service().settings_derived_keys()
    common_env[SETTINGS_DERIVED_ENV_KEYS] = ",".join(
        sorted(key for key in derived_keys if common_env.get(key) == runtime_env.get(key))
    )

    backend_cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "deeptutor.api.main:app",
        # Uvicorn adds its app-dir to sys.path even with PYTHONSAFEPATH=1.
        # The runtime home may contain stale source files after an upgrade;
        # import the backend from the same installation as this launcher.
        "--app-dir",
        str(PACKAGE_ROOT),
        "--host",
        "0.0.0.0",
        "--port",
        str(backend_port),
        "--log-level",
        "info",
        # Disable uvicorn's per-request access log. The selective_access_log
        # middleware (deeptutor/api/main.py) surfaces only non-200s, so routine
        # 200 polling (/settings, /tools, /knowledge-bases, ...) stays out of the
        # logs — matching run_server.py's access_log=False.
        "--no-access-log",
        # Do not replace the backend peer with client-controlled XFF values.
        "--no-proxy-headers",
        # Chat attachments ride the unified WS as base64 in one JSON message;
        # uvicorn's default 16MB frame cap would sever the socket on uploads
        # allowed by the configured policy. Derived from system.json — raising
        # the attachment limits therefore takes a restart to fully apply.
        "--ws-max-size",
        str(get_ws_max_size()),
        # Outlast the frontend proxy's idle socket pool. web/proxy.ts forwards
        # over Node's http.globalAgent, which reaps idle sockets on its own 5s
        # timer — the same value as uvicorn's default, so both ends raced to
        # close the same socket and a FIN landing on a reuse surfaced as
        # ECONNRESET ("Failed to proxy ... socket hang up" -> 500).
        "--timeout-keep-alive",
        str(HTTP_KEEP_ALIVE_TIMEOUT),
        "--timeout-graceful-shutdown",
        "1",
        "--workers",
        str(backend_workers),
    ]

    processes: list[ManagedProcess] = []
    backend: ManagedProcess | None = None
    web: ManagedProcess | None = None
    shutdown_requested = False
    shutdown_wake = threading.Event()
    force_shutdown = threading.Event()
    cleanup_started = False
    exit_code = 0

    def request_shutdown(signal_name: str | None = None) -> None:
        nonlocal shutdown_requested
        if shutdown_requested:
            force_shutdown.set()
            return
        shutdown_requested = True
        shutdown_wake.set()
        if signal_name:
            _log(_t("start.received_signal", signal=signal_name))

    def should_stop() -> bool:
        if (
            not shutdown_requested
            and detached_paths is not None
            and _detached_stop_requested(detached_paths, detached_token)
        ):
            request_shutdown("STOP")
        return shutdown_requested

    def cleanup() -> None:
        nonlocal cleanup_started
        if cleanup_started:
            return
        cleanup_started = True
        _terminate_all(processes, force=force_shutdown)
        if detached_paths is not None:
            _clear_detached_runtime(detached_paths, detached_token)

    _install_signal_handlers(
        request_shutdown,
        ignore_sigint=detached_worker and sys.platform == "win32",
    )
    atexit.register(cleanup)

    try:
        _log(_t("start.starting_backend"))
        backend = _spawn(backend_cmd, cwd=runtime_home, env=common_env, name="backend")
        processes.append(backend)
        _wait_for_http(
            name=_t("start.backend"),
            url=f"http://127.0.0.1:{backend_port}/",
            process=backend,
            timeout=BACKEND_READY_TIMEOUT,
            env_name=BACKEND_READY_TIMEOUT_ENV,
            should_stop=should_stop,
        )
        if should_stop():
            return

        if existing_frontend is not None:
            pid = existing_frontend.pid if existing_frontend.pid is not None else "unknown"
            _log(_t("start.reusing_frontend", url=frontend_url, pid=pid))
            _wait_for_http(
                name=_t("start.frontend"),
                url=frontend_url,
                process=None,
                timeout=FRONTEND_READY_TIMEOUT,
                env_name=FRONTEND_READY_TIMEOUT_ENV,
                should_stop=should_stop,
            )
        else:
            _log(_t("start.starting_frontend"))
            web = _spawn(frontend.command, cwd=frontend.cwd, env=common_env, name="frontend")
            processes.append(web)
            _wait_for_http(
                name=_t("start.frontend"),
                url=f"http://127.0.0.1:{frontend_port}/",
                process=web,
                timeout=FRONTEND_READY_TIMEOUT,
                env_name=FRONTEND_READY_TIMEOUT_ENV,
                should_stop=should_stop,
            )
        if should_stop():
            return
        _complete_restarted_update(runtime_home)
        if detached_paths is not None:
            _mark_detached_ready(
                detached_paths,
                token=detached_token,
                frontend_url=frontend_url,
                backend_port=backend_port,
                frontend_port=frontend_port,
            )
        _log(_t("start.open_in_browser", url=frontend_url))
        if open_browser:
            _open_frontend_in_browser(frontend_url)

        while not should_stop():
            if _handoff_pending_update(runtime_home, restart_argv=restart_argv):
                shutdown_requested = True
                break
            for proc in processes:
                if proc.process.poll() is not None:
                    _log(_t("start.exited", name=proc.name, code=proc.process.returncode))
                    exit_code = 1
                    shutdown_requested = True
                    break
            shutdown_wake.wait(1)
    except KeyboardInterrupt:
        request_shutdown("SIGINT")
    except Exception as exc:
        _fail_restarted_update(runtime_home, f"Restart failed: {exc}")
        raise
    finally:
        cleanup()
        # A clean stop before readiness is still an incomplete update; leave a
        # durable failure instead of a job that polls forever.
        _fail_restarted_update(
            runtime_home,
            "DeepTutor stopped before the update restart completed.",
        )

    if exit_code:
        raise SystemExit(exit_code)


__all__ = ["start", "stop"]
