"""Stream a child process's stdout/stderr line-by-line as it runs.

The single low-level primitive the subagent backends share: spawn a command and
yield every stdout and stderr line the moment it arrives — so a long, multi-step
agent run surfaces live in the sidebar instead of all at once at the end — then
guarantee the process is torn down when the consumer stops early or the turn is
cancelled.

There is deliberately **no timeout** on the wait: per the product contract,
DeepTutor waits unconditionally for the subagent's own logic to finish; only the
subagent exiting (cleanly or with an error) ends the stream. Cancellation (the
user aborting the turn) propagates as ``CancelledError`` and the ``finally``
block terminates the child so no orphaned agent process is left behind.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
import contextlib
import json
import logging
import os
from pathlib import Path
import shutil
import signal
from typing import Any

from deeptutor.runtime.process import no_window_kwargs

logger = logging.getLogger(__name__)

# Host-internal environment prefixes and exact names that must never leak to
# third-party CLI subagent child processes unless explicitly supplied via `env`.
_SENSITIVE_ENV_PREFIXES: tuple[str, ...] = (
    "DEEPTUTOR_",
    "POSTGRES",
    "MYSQL_",
    "REDIS_",
    "POCKETBASE",
    "JWT_SECRET",
    "AUTH_SECRET",
    "SESSION_SECRET",
    "COOKIE_SECRET",
    "AWS_SECRET",
    "FEISHU_",
    "LARK_",
    "STRIPE_",
    "SUPABASE_SERVICE_ROLE",
)
_SENSITIVE_ENV_EXACT: frozenset[str] = frozenset(
    {
        "DATABASE_URL",
        "DB_PASSWORD",
        "SECRET_KEY",
    }
)
_ALLOWED_ROOTS_ENV = "DEEPTUTOR_SUBAGENT_ALLOWED_ROOTS"


class SubagentBoundaryError(PermissionError):
    """Raised when a subagent `cwd` escapes the authorized directory boundary."""


def scrubbed_parent_env(
    extra_env: Mapping[str, str] | None = None,
    *,
    passthrough_keys: Iterable[str] | None = None,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a sanitized child environment without leaking host application secrets.

    Preserves OS, locale, proxy, TLS certificate, and external CLI runtime variables
    from ``base_env`` (defaulting to ``os.environ``), strips host-internal secrets
    such as ``DEEPTUTOR_*``, database credentials, and server tokens, and overlays
    caller-supplied ``extra_env`` last so explicit overrides always win.
    """
    source = os.environ if base_env is None else base_env
    passthrough = {str(key).upper() for key in (passthrough_keys or ())}
    cleaned: dict[str, str] = {}
    for key, value in source.items():
        upper = key.upper()
        if upper in passthrough:
            cleaned[key] = value
            continue
        if upper in _SENSITIVE_ENV_EXACT or any(
            upper.startswith(prefix) for prefix in _SENSITIVE_ENV_PREFIXES
        ):
            continue
        cleaned[key] = value
    if extra_env:
        cleaned.update(extra_env)
    return cleaned


def _resolve_allowed_roots(
    allowed_roots: Sequence[str | os.PathLike[str]] | None,
) -> list[Path]:
    raw_items: list[str | os.PathLike[str]] = []
    if allowed_roots is not None:
        raw_items.extend(allowed_roots)
    else:
        env_raw = os.environ.get(_ALLOWED_ROOTS_ENV, "").strip()
        if env_raw:
            raw_items.extend(chunk for chunk in env_raw.split(os.pathsep) if chunk.strip())
    roots: list[Path] = []
    for item in raw_items:
        try:
            roots.append(Path(item).expanduser().resolve())
        except OSError:
            continue
    return roots


def validate_subagent_cwd(
    cwd: str | None,
    *,
    allowed_roots: Sequence[str | os.PathLike[str]] | None = None,
) -> str | None:
    """Validate ``cwd`` against optional authorized directory boundaries.

    Resolves symlinks before containment checks so a symlink inside an allowed root
    cannot escape to unauthorized host paths. When no boundary roots are configured,
    returns ``cwd`` unchanged.
    """
    if not cwd:
        return None
    roots = _resolve_allowed_roots(allowed_roots)
    if not roots:
        return cwd
    candidate = Path(cwd).expanduser().resolve()
    for root in roots:
        if candidate == root or root in candidate.parents:
            return str(candidate)
    raise SubagentBoundaryError(
        f"Subagent working directory {str(candidate)!r} is outside the authorized roots."
    )


# Well-known user-local CLI install dirs. Daemon/service environments
# (launchd LaunchAgents, systemd user units) typically inherit a PATH without
# them, so a CLI the user installed there reports as not installed (#4200).
_USER_BIN_DIRS: tuple[str, ...] = (
    ".local/bin",
    ".opencode/bin",
    ".grok/bin",
    ".bun/bin",
    ".cargo/bin",
)


def _user_bin_search_path() -> str | None:
    """PATH-style string of the well-known user-local bin dirs that exist."""
    dirs = [
        expanded
        for rel in _USER_BIN_DIRS
        if os.path.isdir(expanded := os.path.expanduser(os.path.join("~", rel)))
    ]
    return os.pathsep.join(dirs) or None


def with_user_bin_path(path: str | None) -> str | None:
    """Return ``path`` with the existing well-known user bin dirs appended.

    Used to build the child environment's PATH (#4200): a background service
    PATH (launchd, systemd) usually drops the user-local bin dirs, and a CLI
    found there may be a shim whose ``#!/usr/bin/env <interpreter>`` resolves
    from the same directory. Resolution and spawn must see the same PATH.
    """
    extra = _user_bin_search_path()
    if not extra or not path:
        return path
    parts = [part for part in path.split(os.pathsep) if part]
    seen = {os.path.normcase(os.path.normpath(part)) for part in parts}
    for directory in extra.split(os.pathsep):
        key = os.path.normcase(os.path.normpath(directory))
        if key not in seen:
            parts.append(directory)
            seen.add(key)
    return os.pathsep.join(parts)


def env_with_user_bins(env: dict[str, str]) -> dict[str, str]:
    """Extend ``env["PATH"]`` with the existing user-local bin dirs (#4200)."""
    path = env.get("PATH")
    if path:
        env["PATH"] = with_user_bin_path(path) or path
    return env


def resolve_cli_command(cmd: Sequence[str], *, path: str | None = None) -> list[str]:
    """Resolve ``cmd[0]`` to a full path via PATH/PATHEXT before spawning.

    On Windows, ``asyncio.create_subprocess_exec`` (and the underlying
    ``CreateProcess``) only appends ``.exe`` when resolving a bare command
    name, so CLIs installed by npm ship as ``.cmd``/``.bat``/``.ps1`` shims
    (e.g. ``claude``/``codex``) are invisible and the spawn raises
    ``FileNotFoundError`` — the backend then reports "not installed" even
    though the CLI is on PATH. ``shutil.which`` honors ``PATHEXT`` (and a
    caller-supplied PATH) and returns the shim's full path, so the spawn
    finds it.

    There is no hidden fallback outside ``path``: spawn sites extend the
    child environment's PATH with the user-local bin dirs via
    ``env_with_user_bins`` and resolve against that same PATH, so
    resolution and spawn always agree on which PATH is authoritative (#4200).

    Returns the command unchanged when ``cmd`` is empty, when ``cmd[0]`` is
    already an absolute path (resolved back to itself), or when nothing
    matches — in that last case the OS spawn behaves exactly as before,
    preserving the existing ``FileNotFoundError`` semantics callers handle.
    """
    if not cmd:
        return list(cmd)
    resolved = shutil.which(cmd[0], path=path)
    if resolved:
        return [resolved, *list(cmd[1:])]
    return list(cmd)


# (channel, text) where channel is "stdout", "stderr", or "exit" (the final
# item, whose text is the integer return code as a string).
ProcessLine = tuple[str, str]

_TERMINATE_GRACE_SECONDS = 5.0


async def stream_process_lines(
    cmd: Sequence[str],
    *,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    allowed_roots: Sequence[str | os.PathLike[str]] | None = None,
) -> AsyncIterator[ProcessLine]:
    """Yield ``(channel, line)`` for each stdout/stderr line until the process exits.

    The final item is always ``("exit", "<returncode>")`` so callers can tell a
    clean finish from an early break. stdout and stderr are interleaved in
    arrival order via a shared queue.
    """
    full_env = env_with_user_bins(scrubbed_parent_env(env))
    validated_cwd = validate_subagent_cwd(cwd, allowed_roots=allowed_roots)
    resolved_cmd = resolve_cli_command(cmd, path=full_env.get("PATH"))
    spawn_kwargs: dict[str, Any] = {
        "cwd": validated_cwd or None,
        "env": full_env,
        "stdin": asyncio.subprocess.DEVNULL,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
        **no_window_kwargs(),
    }
    if os.name == "posix":
        spawn_kwargs["start_new_session"] = True
    process = await asyncio.create_subprocess_exec(*resolved_cmd, **spawn_kwargs)

    queue: asyncio.Queue[ProcessLine | None] = asyncio.Queue()

    async def _pump(stream: asyncio.StreamReader | None, channel: str) -> None:
        if stream is None:
            await queue.put(None)
            return
        try:
            pending = bytearray()
            while True:
                # JSONL backends can emit whole answers or tool results in one
                # frame, exceeding StreamReader.readline's default 64 KiB limit.
                raw = await stream.read(65536)
                if not raw:
                    break
                pending.extend(raw)
                while (boundary := pending.find(b"\n")) != -1:
                    line = bytes(pending[:boundary])
                    del pending[: boundary + 1]
                    await queue.put((channel, line.decode("utf-8", "replace").rstrip("\r\n")))
            if pending:
                await queue.put((channel, pending.decode("utf-8", "replace").rstrip("\r\n")))
        except Exception:  # pragma: no cover - defensive: a broken pipe must not hang the queue
            logger.debug("subagent %s pump failed", channel, exc_info=True)
        finally:
            await queue.put(None)  # sentinel: this channel is drained

    readers = [
        asyncio.create_task(_pump(process.stdout, "stdout")),
        asyncio.create_task(_pump(process.stderr, "stderr")),
    ]
    drained = 0
    try:
        while drained < len(readers):
            item = await queue.get()
            if item is None:
                drained += 1
                continue
            yield item
        returncode = await process.wait()
        yield "exit", str(returncode)
    finally:
        for task in readers:
            task.cancel()
        with contextlib.suppress(Exception):
            await asyncio.gather(*readers, return_exceptions=True)
        await _terminate(process)


def _signal_process_tree(process: asyncio.subprocess.Process, sig: int) -> None:
    """Signal the isolated POSIX process group when available, else the child itself."""
    if os.name == "posix" and process.pid and hasattr(os, "killpg"):
        try:
            os.killpg(process.pid, sig)
            return
        except (ProcessLookupError, PermissionError, OSError):
            pass
    with contextlib.suppress(ProcessLookupError, OSError):
        if sig == getattr(signal, "SIGKILL", -1):
            process.kill()
        else:
            process.terminate()


async def _terminate(process: asyncio.subprocess.Process) -> None:
    """Best-effort teardown: terminate process group, wait briefly, then force-kill."""
    if process.returncode is not None:
        return
    _signal_process_tree(process, getattr(signal, "SIGTERM", 15))
    try:
        await asyncio.wait_for(process.wait(), timeout=_TERMINATE_GRACE_SECONDS)
        return
    except (TimeoutError, asyncio.TimeoutError):
        pass
    except ProcessLookupError:  # pragma: no cover
        return
    _signal_process_tree(process, getattr(signal, "SIGKILL", 9))
    with contextlib.suppress(Exception):
        await process.wait()


def not_found_detail(probe_text: str, fallback: str) -> str:
    """What to show a reader when a CLI probe failed.

    :func:`probe_version` reports a bare ``"not installed"`` for a missing
    binary, which repeats what the status chip already says and crowds out the
    backend's own guidance — every caller writing ``version or "<cli> not found
    on PATH"`` was in fact unreachable for the common case. Real probe output (a
    version banner, a permission error) is more informative and still wins.
    """
    text = (probe_text or "").strip()
    return fallback if text in ("", "not installed") else text


async def probe_version(cmd: Sequence[str], *, timeout: float = 8.0) -> tuple[bool, str]:
    """Run a fast ``--version``-style probe; return ``(ok, stdout-or-error)``.

    Used by backend ``detect`` to answer "is this CLI installed here?" without
    the no-timeout consult semantics — a probe that hangs is a failed probe.
    """
    try:
        full_env = env_with_user_bins(scrubbed_parent_env())
        resolved_cmd = resolve_cli_command(cmd, path=full_env.get("PATH"))
        spawn_kwargs: dict[str, Any] = {
            "env": full_env,
            "stdin": asyncio.subprocess.DEVNULL,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.STDOUT,
            **no_window_kwargs(),
        }
        if os.name == "posix":
            spawn_kwargs["start_new_session"] = True
        process = await asyncio.create_subprocess_exec(*resolved_cmd, **spawn_kwargs)
    except FileNotFoundError:
        return False, "not installed"
    except Exception as exc:  # pragma: no cover - defensive
        return False, str(exc)
    try:
        out, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except (TimeoutError, asyncio.TimeoutError):
        await _terminate(process)
        return False, "probe timed out"
    text = (out or b"").decode("utf-8", "replace").strip()
    return process.returncode == 0, text


#: How much of one event field reaches the trace. Four CLI backends render
#: the same kind of line, so they bound it the same way.
MAX_FIELD_CHARS = 4000


def truncate_field(text: str) -> str:
    """Trim one trace field to :data:`MAX_FIELD_CHARS`, marking the cut."""
    text = text.strip()
    if len(text) > MAX_FIELD_CHARS:
        return text[:MAX_FIELD_CHARS].rstrip() + " …"
    return text


def compact_field(obj: Any) -> str:
    """Render an arbitrary event value as one bounded, single-line string."""
    try:
        text = json.dumps(obj, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(obj)
    return truncate_field(text)


__all__ = [
    "MAX_FIELD_CHARS",
    "ProcessLine",
    "SubagentBoundaryError",
    "compact_field",
    "env_with_user_bins",
    "not_found_detail",
    "probe_version",
    "resolve_cli_command",
    "scrubbed_parent_env",
    "stream_process_lines",
    "truncate_field",
    "validate_subagent_cwd",
    "with_user_bin_path",
]
