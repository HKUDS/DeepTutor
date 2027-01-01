"""Cross-platform cleanup for subprocess trees owned by DeepTutor."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from typing import TypedDict


def kill_process_tree(pid: int) -> None:
    """Kill an owned child (started in a new POSIX session) and its helpers.

    Callers still reap their process/streams before releasing runtime leases.
    Windows Process.kill() alone leaves build and renderer children running.
    """
    if sys.platform != "win32":
        for attempt in range(5):
            try:
                os.killpg(pid, signal.SIGKILL)
                return
            except ProcessLookupError:
                return
            except PermissionError:
                # macOS can briefly report EPERM (even for signal 0) while
                # reaping a group. Retry only briefly; persistent permission
                # failures must still reach the caller, never imply cleanup.
                if attempt == 4:
                    raise
                time.sleep(0.01)
        return
    # Fixed Windows utility and argument list; no shell or caller-supplied executable.
    result = subprocess.run(  # nosec B607
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode not in (0, 128):
        raise RuntimeError(f"Could not terminate process tree {pid}: {result.returncode}")


class _WindowOptions(TypedDict, total=False):
    creationflags: int


def no_window_kwargs() -> _WindowOptions:
    """Return ``Popen`` keywords that keep a Windows console child windowless.

    The launcher starts the backend and frontend with ``CREATE_NO_WINDOW``, so
    they own no console. Every console program they spawn (PowerShell, ffmpeg,
    Manim, a CLI agent, ...) allocates a new visible console window unless the
    child is also created with ``CREATE_NO_WINDOW``. Spread these keywords into
    ``subprocess.Popen``/``run`` and ``asyncio.create_subprocess_exec`` calls
    to keep those helper processes off the desktop.

    Empty on non-Windows platforms, where there is no console window to
    suppress.
    """

    if sys.platform != "win32":
        return {}
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return {"creationflags": flag} if flag else {}
