"""Detached executor for a launcher-managed DeepTutor update."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess  # nosec B404 - commands are fixed and validated below
import sys
import time
from typing import Callable

from deeptutor.runtime.launcher import BACKEND_READY_TIMEOUT, FRONTEND_READY_TIMEOUT
from deeptutor.runtime.process import is_process_alive
from deeptutor.services.app_update import UpdateJob, UpdateJobStore
from deeptutor.utils.process import no_window_kwargs


def build_update_command(target_version: str) -> list[str]:
    """Return the only package mutation the worker is allowed to execute."""

    # Round-trip through the job validator instead of accepting arbitrary text.
    validated = UpdateJob.from_dict(
        {
            "schema_version": 1,
            "id": "validation",
            "status": "pending",
            "current_version": target_version,
            "target_version": target_version,
            "created_at": "validation",
        }
    ).target_version
    from deeptutor.modules.catalog import installed_distributions

    # 1.7 split features into separately versioned distributions. Upgrading
    # core alone leaves every installed module pinned to the old version, so
    # the restarted app cannot import its own server/web modules (#2330).
    specs = [f"deeptutor=={validated}"]
    specs.extend(f"{name}=={validated}" for name in installed_distributions())
    return [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-input",
        "--disable-pip-version-check",
        "--upgrade",
        *specs,
    ]


def build_restart_command(job: UpdateJob) -> tuple[list[str], Path]:
    if not job.restart_home or not job.restart_argv:
        raise ValueError("Update job is missing restart information")
    home = Path(job.restart_home).resolve()
    # UpdateJob.from_dict already restricts restart_argv to
    # `start --home <same-home> [--dev]`; preserve that exact trusted vector.
    return [sys.executable, "-m", "deeptutor_cli.main", *job.restart_argv], home


def _pid_is_alive(pid: int) -> bool:
    return is_process_alive(pid)


def wait_for_process_exit(pid: int, *, timeout: float = 60.0) -> None:
    if pid <= 0 or pid == os.getpid():
        raise ValueError("Invalid launcher process")
    deadline = time.monotonic() + timeout
    while _pid_is_alive(pid):
        if time.monotonic() >= deadline:
            raise TimeoutError("Launcher did not exit before the update timeout")
        time.sleep(0.05)


def _run_logged(command: list[str], *, cwd: Path, log_path: Path) -> int:
    with log_path.open("a", encoding="utf-8") as log:
        completed = subprocess.run(  # nosec B603
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
            shell=False,
            env={**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
            **no_window_kwargs(),
        )
    return completed.returncode


def _launch_restart(job: UpdateJob, *, log_path: Path) -> subprocess.Popen[bytes]:
    command, home = build_restart_command(job)
    env = os.environ.copy()
    env["PYTHONSAFEPATH"] = "1"
    kwargs: dict[str, object] = {
        "cwd": str(home),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stderr": subprocess.STDOUT,
        "close_fds": True,
        "shell": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
        )
    else:
        kwargs["start_new_session"] = True
    with log_path.open("a", encoding="utf-8") as log:
        return subprocess.Popen(  # type: ignore[arg-type,call-overload] # nosec B603
            command, stdout=log, **kwargs
        )


# The launcher owns readiness and marks this job succeeded only after both
# services pass its probes. A live process alone is not successful startup.
RESTART_STARTUP_GRACE_SECONDS = float(BACKEND_READY_TIMEOUT + FRONTEND_READY_TIMEOUT + 30)


def _wait_for_launcher_start(
    process: subprocess.Popen[bytes], store: UpdateJobStore, job_id: str
) -> None:
    deadline = time.monotonic() + RESTART_STARTUP_GRACE_SECONDS
    while True:
        current = store.load()
        if current.id != job_id:
            raise RuntimeError("Update job changed while waiting for restart readiness")
        if current.status == "succeeded":
            return
        if current.status == "failed":
            raise RuntimeError(current.error or "Restarted launcher failed readiness checks")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(
                "Restart readiness was not confirmed before the timeout; inspect the launcher log before retrying"
            )
        try:
            exit_code = process.wait(timeout=min(0.2, remaining))
        except subprocess.TimeoutExpired:
            continue
        raise RuntimeError(f"Restarted launcher exited with status {exit_code}")


def _log_aborted_recovery(
    store: UpdateJobStore, *, original: Exception, load_error: Exception
) -> None:
    """Leave a durable record when recovery cannot even read the job state."""

    message = (
        "update worker: recovery aborted; update state could not be loaded "
        f"({type(load_error).__name__}: {load_error}). "
        f"Original failure: {type(original).__name__}: {original}. "
        "The job state was left untouched; inspect it before restarting DeepTutor.\n"
    )
    try:
        with store.log_path.open("a", encoding="utf-8") as log:
            log.write(message)
    except OSError:
        # The launcher redirects worker stderr into this same log file; if the
        # file itself is unreachable there is nowhere durable left to report.
        print(message, file=sys.stderr)


def run_update_worker(
    *,
    store_root: Path,
    parent_pid: int,
    wait_for_parent: Callable[[int], None] = wait_for_process_exit,
    command_runner: Callable[[list[str], Path, Path], int] | None = None,
    restart_launcher: Callable[[UpdateJob, Path], subprocess.Popen[bytes] | None] | None = None,
) -> int:
    """Install the target, then restore the application on either outcome."""

    store = UpdateJobStore(store_root)
    restart_attempted = False
    try:
        job = store.load()
        if job.status != "handoff":
            raise RuntimeError("Update job is not awaiting the worker")
        wait_for_parent(parent_pid)
        job = store.mark_running(job.id)
        runner = command_runner or (
            lambda command, cwd, log_path: _run_logged(command, cwd=cwd, log_path=log_path)
        )
        exit_code = runner(
            build_update_command(job.target_version), Path(job.restart_home or "."), store.log_path
        )
        if exit_code != 0:
            raise RuntimeError(f"pip exited with status {exit_code}")
        job = store.mark_restarting(job.id)
        restart_attempted = True
        launched = (
            restart_launcher or (lambda value, path: _launch_restart(value, log_path=path))
        )(
            job,
            store.log_path,
        )
        if launched is not None:
            _wait_for_launcher_start(launched, store, job.id)
        return 0
    except Exception as exc:
        try:
            current = store.load()
        except Exception as load_error:
            # Corrupt or unreadable state: both mark_failed and the trusted
            # restart vector come from it, so record why and skip this round
            # instead of exiting silently.
            _log_aborted_recovery(store, original=exc, load_error=load_error)
            return 1
        try:
            if current.id != job.id:
                return 1
            if current.status not in {"succeeded", "failed"}:
                current = store.mark_failed(current.id, str(exc) or type(exc).__name__)
            # A launcher that already failed to start will fail again; leave
            # the durable error instead of spawning another broken process.
            if not restart_attempted and current.restart_home and current.restart_argv:
                (restart_launcher or (lambda value, path: _launch_restart(value, log_path=path)))(
                    current,
                    store.log_path,
                )
        except Exception:
            pass
        return 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply a managed DeepTutor update")
    parser.add_argument("--store-root", type=Path, required=True)
    parser.add_argument("--parent-pid", type=int, required=True)
    args = parser.parse_args()
    raise SystemExit(run_update_worker(store_root=args.store_root, parent_pid=args.parent_pid))


if __name__ == "__main__":
    main()
