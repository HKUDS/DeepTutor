"""Managed ``opencode serve`` instances — one live server per (CLI, workdir).

The opencode family (opencode and its fork MiMo-Code) exposes its best
streaming through a local HTTP server: ``<cli> serve`` + an SSE ``/event``
firehose with true token-level ``message.part.delta`` events — richer than the
part-granular ``run --format json`` subprocess mode. This module owns those
server processes so the backend can treat "a reachable server" as a primitive:

* One server per (CLI command, working directory), spawned lazily on first
  consult and **reused across consults and turns** — resumed sessions hit a
  warm server instead of paying a cold start each question.
* Loopback only, with a random per-spawn password passed via the CLI's server
  env vars, so another local user can't drive the agent through our port.
* Reaped after an idle TTL (checked on each acquire), terminated atexit, and
  respawned transparently if the process died in between.

Sessions live on the CLI's own disk storage (keyed by the workdir), so a
respawned server still resumes them — the server is a stateless doorway.
"""

from __future__ import annotations

import asyncio
import atexit
from dataclasses import dataclass, field
import logging
import os
import secrets
import socket
import subprocess
import time

import httpx

from deeptutor.runtime.process import no_window_kwargs
from deeptutor.services.subagent.process import env_with_user_bins, resolve_cli_command
from deeptutor.utils.process import kill_process_tree

logger = logging.getLogger(__name__)

# How long a server may sit unused before the next acquire() reaps it.
_IDLE_TTL_SECONDS = 15 * 60
# How long we wait for a fresh spawn to start answering HTTP.
_READY_TIMEOUT_SECONDS = 30.0
_READY_POLL_SECONDS = 0.3
_TERMINATE_GRACE_SECONDS = 5.0


class IncompatibleSessionAPI(RuntimeError):
    """The server responded, but does not expose the expected session API."""

    def __init__(self, detail: str, *, env_prefix: str, detail_zh: str = "") -> None:
        if env_prefix == "OPENCODE":
            detail += (
                ". DeepTutor requires the OpenCode 1.x HTTP session API. "
                "OpenCode 2.x's Web UI uses a different API. "
                "Switch to a compatible OpenCode 1.x executable on PATH and restart DeepTutor.\n"
                f"{detail_zh}DeepTutor 需要 OpenCode 1.x 的 HTTP 会话接口。"
                "OpenCode 2.x 的网页界面使用的是另一套接口。"
                "请将 PATH 中的 opencode 换成兼容的 1.x 可执行文件，再重启 DeepTutor。"
            )
        else:
            detail += ". Use a compatible CLI version that exposes the HTTP session API."
        super().__init__(detail)


@dataclass(slots=True)
class ServerHandle:
    """One live ``<cli> serve`` process and how to talk to it."""

    base_url: str
    username: str
    password: str
    process: asyncio.subprocess.Process
    last_used: float = field(default_factory=time.monotonic)
    windows_shim: bool = False

    @property
    def alive(self) -> bool:
        return self.process.returncode is None

    def touch(self) -> None:
        self.last_used = time.monotonic()

    @property
    def auth(self) -> tuple[str, str]:
        return (self.username, self.password)


_servers: dict[tuple[str, str], ServerHandle] = {}
_lock = asyncio.Lock()


async def acquire_server(
    cli_command: str,
    *,
    cwd: str,
    env_prefix: str,
    username: str,
) -> ServerHandle:
    """A reachable server for this CLI + workdir — reused, or spawned fresh.

    ``env_prefix`` names the CLI's server env-var family (``OPENCODE`` /
    ``MIMOCODE``); ``username`` is the basic-auth user the CLI expects.
    """
    key = (cli_command, cwd or "")
    async with _lock:
        _reap_stale(except_key=key)
        handle = _servers.get(key)
        if handle is not None and handle.alive:
            handle.touch()
            return handle
        if handle is not None:  # died in between — clean up before respawn
            _terminate_sync(handle)
            _servers.pop(key, None)
        handle = await _spawn(cli_command, cwd=cwd, env_prefix=env_prefix, username=username)
        _servers[key] = handle
        return handle


async def _spawn(cli_command: str, *, cwd: str, env_prefix: str, username: str) -> ServerHandle:
    port = _free_port()
    password = secrets.token_urlsafe(16)
    env = env_with_user_bins(
        {
            **os.environ,
            f"{env_prefix}_SERVER_PASSWORD": password,
            f"{env_prefix}_SERVER_USERNAME": username,
        }
    )
    cli = resolve_cli_command([cli_command], path=env.get("PATH"))[0]
    process = await asyncio.create_subprocess_exec(
        cli,
        "serve",
        "--port",
        str(port),
        "--hostname",
        "127.0.0.1",
        cwd=cwd or None,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        **no_window_kwargs(),
    )
    handle = ServerHandle(
        base_url=f"http://127.0.0.1:{port}",
        username=username,
        password=password,
        process=process,
        windows_shim=os.name == "nt" and cli.lower().endswith((".cmd", ".bat")),
    )
    try:
        await _wait_ready(handle, env_prefix=env_prefix)
    except (Exception, asyncio.CancelledError):
        _terminate_sync(handle)
        await _wait_for_exit(handle)
        raise
    logger.info("%s serve started on %s (cwd=%s)", cli_command, handle.base_url, cwd or ".")
    return handle


async def _wait_ready(handle: ServerHandle, *, env_prefix: str) -> None:
    """Poll through startup until the server returns a compatible OpenAPI document."""
    deadline = time.monotonic() + _READY_TIMEOUT_SECONDS
    async with httpx.AsyncClient(base_url=handle.base_url, auth=handle.auth) as client:
        while True:
            if not handle.alive:
                raise RuntimeError(
                    f"server exited during startup (code {handle.process.returncode})"
                )
            try:
                response = await client.get("/doc", timeout=2.0)
            except httpx.RequestError:
                pass
            else:
                if response.status_code != httpx.codes.SERVICE_UNAVAILABLE:
                    response.raise_for_status()
                    _check_session_doc(response, env_prefix=env_prefix)
                    return
            if time.monotonic() >= deadline:
                raise RuntimeError("server did not become ready in time")
            await asyncio.sleep(_READY_POLL_SECONDS)


def _check_session_doc(response: httpx.Response, *, env_prefix: str) -> None:
    media_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    if media_type == "text/html":
        raise IncompatibleSessionAPI(
            "GET /doc returned a Web UI (HTML)",
            env_prefix=env_prefix,
            detail_zh="GET /doc 返回了网页。",
        )
    if media_type != "application/json":
        raise IncompatibleSessionAPI("GET /doc did not return OpenAPI JSON", env_prefix=env_prefix)
    try:
        doc = response.json()
    except ValueError as exc:
        raise IncompatibleSessionAPI(
            "GET /doc returned invalid OpenAPI JSON", env_prefix=env_prefix
        ) from exc
    version = doc.get("openapi") if isinstance(doc, dict) else None
    if not isinstance(version, str) or not version.startswith("3."):
        raise IncompatibleSessionAPI("GET /doc is not an OpenAPI 3 document", env_prefix=env_prefix)
    # MiMo Code's /doc covers control routes. Sessions are mounted separately.
    if env_prefix != "OPENCODE":
        return
    paths = doc.get("paths")
    session = paths.get("/session") if isinstance(paths, dict) else None
    if not isinstance(session, dict) or not isinstance(session.get("post"), dict):
        raise IncompatibleSessionAPI(
            "GET /doc does not expose POST /session", env_prefix=env_prefix
        )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _reap_stale(*, except_key: tuple[str, str] | None = None) -> None:
    """Terminate servers idle past the TTL (called under the lock)."""
    now = time.monotonic()
    for key, handle in list(_servers.items()):
        if key == except_key:
            continue
        if not handle.alive or now - handle.last_used > _IDLE_TTL_SECONDS:
            _terminate_sync(handle)
            _servers.pop(key, None)


def _terminate_sync(handle: ServerHandle) -> None:
    if not handle.alive:
        return
    if handle.windows_shim:
        # Terminate the executable behind cmd.exe as well as the shim itself.
        try:
            kill_process_tree(handle.process.pid)
            return
        except (OSError, RuntimeError, subprocess.SubprocessError):
            logger.warning("Could not terminate the server process tree", exc_info=True)
    try:
        handle.process.terminate()
    except ProcessLookupError:
        pass


async def _wait_for_exit(handle: ServerHandle) -> None:
    try:
        await asyncio.wait_for(handle.process.wait(), timeout=_TERMINATE_GRACE_SECONDS)
    except TimeoutError:
        try:
            handle.process.kill()
        except ProcessLookupError:
            pass
        await handle.process.wait()


async def shutdown_servers() -> None:
    """Terminate every managed server and wait briefly (tests, app shutdown)."""
    async with _lock:
        handles = list(_servers.values())
        _servers.clear()
    for handle in handles:
        _terminate_sync(handle)
    for handle in handles:
        await _wait_for_exit(handle)


@atexit.register
def _atexit_cleanup() -> None:  # pragma: no cover - process teardown
    for handle in _servers.values():
        _terminate_sync(handle)
    _servers.clear()


__all__ = ["IncompatibleSessionAPI", "ServerHandle", "acquire_server", "shutdown_servers"]
