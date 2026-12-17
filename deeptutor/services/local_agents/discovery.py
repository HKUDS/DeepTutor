"""Read-only discovery for trusted local installations, separate from model activation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from deeptutor.services.local_agents.process import launch_cli, resolve_cli
from deeptutor.services.singleflight_cache import AsyncSingleFlightTTLCache
from deeptutor.services.subagent.registry import get_backend

_MAX_PARALLEL = 3
_PROBE_SECONDS = 8
_SCAN_SECONDS = 15
_MAX_OUTPUT = 64 * 1024
_VERSION = re.compile(r"(?<![\w.])v?(\d{1,4}\.\d{1,4}\.\d{1,6})(?![\w.])")
_Row = dict[str, Any]
_Inspect = Callable[[str, str], Awaitable[_Row]]


async def _read(executable: str, cwd: str, *args: str) -> tuple[int, str]:
    """Bound even a broken CLI's output. Never forward its banner or errors."""
    async with launch_cli(
        executable, *args, cwd=cwd, include_stderr=args[-1] in ("--help", "--version")
    ) as child:
        assert child.stdin and child.stdout
        child.stdin.close()
        try:
            await child.stdout.readexactly(_MAX_OUTPUT + 1)
        except asyncio.IncompleteReadError as end:
            return await child.wait(), end.partial.decode("utf-8", "replace")
        raise ValueError("Oversized CLI response")


async def _codex(executable: str, cwd: str) -> _Row:
    from deeptutor.services.local_agents.codex import probe

    return await probe(executable)


async def _claude(executable: str, cwd: str) -> _Row:
    # Never guess between custom launchers, config directories or credentials
    # removed from the probe's environment. Do not inspect any settings files.
    if any(
        value
        and key.startswith(
            ("ANTHROPIC_", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_", "CLAUDE_CODE_USE_")
        )
        for key, value in os.environ.items()
    ):
        return {"status": "custom"}
    code, help_text = await _read(executable, cwd, "auth", "status", "--help")
    if code or "auth status" not in help_text or "--json" not in help_text:
        return {}
    code, output = await _read(executable, cwd, "auth", "status", "--json")
    data = json.loads(output)
    if not isinstance(data, dict):
        return {}
    directory = data.get("configDirectory")
    method = data.get("authMethod")
    if (
        (directory and Path(directory) != Path.home() / ".claude")
        or data.get("apiProvider") not in (None, "firstParty")
        or method in {"oauth_token", "api_key", "api_key_helper", "third_party"}
    ):
        return {"status": "custom"}
    if code == 1 and data.get("loggedIn") is False and method == "none":
        return {"status": "login_required"}
    if code == 0 and data.get("loggedIn") is True and method == "claude.ai":
        expires = data.get("loginExpiresAt")
        if expires and datetime.fromisoformat(expires) <= datetime.now(timezone.utc):
            return {"status": "login_required"}
        return {"status": "signed_in"}
    return {}


async def _antigravity(executable: str, cwd: str) -> _Row:
    # The child runs without API keys or credential overrides. A status check
    # in that environment may select a different Google identity.
    if any(
        os.getenv(key)
        for key in (
            "AGY_ADC_AUTH",
            "GEMINI_API_KEY",
            "GOOGLE_API_KEY",
            "GOOGLE_GEMINI_BASE_URL",
            "GOOGLE_APPLICATION_CREDENTIALS",
            "GOOGLE_GENAI_USE_ENTERPRISE",
            "GOOGLE_GENAI_USE_VERTEXAI",
        )
    ):
        return {"status": "custom"}
    # Earlier agy versions lack the login subcommand or its read-only flag.
    # Never risk starting a sign-in flow on those installations.
    code, commands = await _read(executable, cwd, "--help")
    if code or not re.search(r"^\s*login(?:\s|$)", commands, re.MULTILINE):
        return {}
    code, options = await _read(executable, cwd, "login", "--help")
    if code or not re.search(r"(?<!\S)--status(?!\S)", options):
        return {}
    code, _ = await _read(executable, cwd, "login", "--status")
    return {"status": {0: "signed_in", 1: "login_required"}.get(code, "unavailable")}


@dataclass(frozen=True)
class _Agent:
    kind: str
    name: str
    command: str
    inspect: _Inspect | None = None
    login: str | None = None
    capabilities: tuple[str, ...] = ()
    # Short, ambiguous executable names also belong to unrelated programs.
    help_marker: str = ""
    version: bool = True
    timeout: float = _PROBE_SECONDS


def _backend(kind: str, **options: Any) -> _Agent:
    backend = get_backend(kind)
    assert backend and backend.local_cli and backend.cli_command
    return _Agent(kind, backend.display_name, backend.cli_command, **options)


# Explicit allowlist. A newly registered subagent (including a remote or an
# arbitrary user-configured ACP command) must never start automatically.
_AGENTS = (
    _backend(
        "codex",
        inspect=_codex,
        login="codex login",
        capabilities=("subscription", "models", "inference", "tools", "streaming", "usage"),
        version=False,  # supplied by the app-server handshake
        timeout=12,  # allow for a cold Windows launch plus the optional quota check
    ),
    _backend("claude_code", inspect=_claude, login="claude auth login"),
    _backend("antigravity", inspect=_antigravity, login="agy login"),
    _Agent("gemini", "Gemini CLI", "gemini"),
    _Agent("github_copilot", "GitHub Copilot CLI", "copilot"),
    _backend("opencode"),
    _backend("kimi"),
    _Agent("cursor_agent", "Cursor Agent CLI", "cursor-agent"),
    _backend("grok", help_marker="--output-format"),
    _Agent("qwen", "Qwen Code", "qwen"),
    _Agent("codebuddy", "CodeBuddy", "codebuddy"),
    _backend("mimo", version=False),  # even --version can migrate the local database
    _backend("hermes"),
    _backend("openclaw"),
    _backend("deepseek_harness", help_marker="--profile"),
    _Agent("pi", "Pi Coding Agent", "pi", help_marker="--list-models"),
)


async def _detect(agent: _Agent, slots: asyncio.Semaphore, deadline: float) -> _Row | None:
    row: _Row | None = None
    try:
        async with asyncio.timeout_at(deadline), slots, asyncio.timeout(agent.timeout):
            executable = await asyncio.to_thread(resolve_cli, agent.command)
            if not executable:
                return None
            capabilities = ["installation"]
            if agent.inspect:
                capabilities += ["authentication", *agent.capabilities, "reauthentication"]
            row = dict(
                id=agent.kind, name=agent.name, status="installed", capabilities=capabilities
            )
            with tempfile.TemporaryDirectory(prefix="dt-local-probe-") as cwd:
                if agent.help_marker:
                    code, usage = await _read(executable, cwd, "--help")
                    if code or agent.help_marker not in usage:
                        return None
                if agent.version:
                    code, banner = await _read(executable, cwd, "--version")
                    if code:
                        return {**row, "status": "unavailable"}
                    if match := _VERSION.search(banner.strip().split("\n", 1)[0]):
                        row["version"] = match[1]
                if agent.inspect:
                    row.update(await agent.inspect(executable, cwd))
                if row["status"] == "login_required":
                    row["login_command"] = agent.login
    except Exception:
        # A broken or slow CLI must not interrupt the other probes. Exception
        # strings may include command paths, email addresses or credentials.
        if row:
            row["status"] = "unavailable"
    return row


async def _scan() -> list[_Row]:
    deadline = asyncio.get_running_loop().time() + _SCAN_SECONDS
    slots = asyncio.Semaphore(_MAX_PARALLEL)
    rows = await asyncio.gather(*(_detect(agent, slots, deadline) for agent in _AGENTS))
    return [row for row in rows if row]


# Coalesce simultaneous tabs on this API worker. Never cache account metadata
# or reuse a previous response when the user explicitly refreshes.
_scans = AsyncSingleFlightTTLCache[asyncio.AbstractEventLoop, list[_Row]](
    limit=1, ttl_seconds=1, value_timestamp=lambda _: 0
)


async def discover() -> list[_Row]:
    return await _scans.get_or_create(asyncio.get_running_loop(), _scan, cache_when=lambda _: False)
