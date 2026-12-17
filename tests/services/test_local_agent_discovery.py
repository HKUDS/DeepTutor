"""Test discovery without reading a machine's actual CLI configuration."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import sys

import pytest

from deeptutor.services.local_agents import codex
from deeptutor.services.local_agents import discovery as agents

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in tuple(os.environ):
        if key.startswith(("CLAUDE_", "ANTHROPIC_", "AGY_", "GEMINI_", "GOOGLE_")):
            monkeypatch.delenv(key)
    monkeypatch.setattr(agents, "resolve_cli", lambda name: None)


def installed(monkeypatch, *names):
    monkeypatch.setattr(agents, "resolve_cli", lambda name: name if name in names else None)


async def test_absent_and_no_implicit_acp(monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_ACP_COMMAND", "other-program")
    installed(monkeypatch, "other-program", "acp", "agent", "magpie-claude")
    assert await agents.discover() == []


async def test_codex_probe_and_manual_refresh(monkeypatch):
    installed(monkeypatch, "codex")
    statuses = iter(("login_required", "ready", "quota_exhausted"))

    async def probe(executable):
        assert executable == "codex"
        status = next(statuses)
        if status == "ready":
            return dict(status=status, models=[{"id": "test", "name": "test"}], binding="codex_cli")
        return {"status": status}

    monkeypatch.setattr(codex, "probe", probe)
    (first,) = await agents.discover()
    assert first["login_command"] == "codex login"
    (second,) = await agents.discover()
    assert second["binding"] == "codex_cli"
    assert second["models"][0]["id"] == "test"
    assert set(second["capabilities"]) == {
        "installation",
        "authentication",
        "subscription",
        "models",
        "inference",
        "tools",
        "streaming",
        "usage",
        "reauthentication",
    }
    (last,) = await agents.discover()
    assert last["status"] == "quota_exhausted"
    assert "models" not in last


@pytest.mark.parametrize(
    "code,fields,status",
    [
        (0, {}, "signed_in"),
        (1, {"loggedIn": False, "authMethod": "none"}, "login_required"),
        (0, {"loginExpiresAt": "2020-01-01T00:00:00Z"}, "login_required"),
        (0, {"loginExpiresAt": "bad"}, "unavailable"),
        (0, {"authMethod": "api_key_helper"}, "custom"),
        (0, {"authMethod": "oauth_token"}, "custom"),
        (0, {"authMethod": "third_party"}, "custom"),
        (0, {"authMethod": "api_key"}, "custom"),
        (0, {"apiProvider": "gateway"}, "custom"),
        (0, {"configDirectory": "other-profile"}, "custom"),
        (0, {"authMethod": "unknown"}, "installed"),
        (0, {"loggedIn": "yes"}, "installed"),
        (1, {}, "installed"),
    ],
)
async def test_claude_cli_only_reports_checked_state(monkeypatch, code, fields, status):
    installed(monkeypatch, "claude")
    data = {
        "email": "private@example.invalid",
        "configDirectory": str(Path.home() / ".claude"),
        "loggedIn": True,
        "authMethod": "claude.ai",
        "apiProvider": "firstParty",
        **fields,
    }

    async def read(executable, cwd, *args):
        assert executable == "claude" and Path(cwd).is_dir() and Path(cwd) != Path.cwd()
        return {
            ("--version",): (0, "2.1.300 (Claude Code) private@example.invalid"),
            ("auth", "status", "--help"): (0, "Usage: claude auth status --json"),
            ("auth", "status", "--json"): (code, json.dumps(data)),
        }[args]

    monkeypatch.setattr(agents, "_read", read)
    (item,) = await agents.discover()
    assert item["version"] == "2.1.300"
    assert item["status"] == status
    assert "inference" not in item["capabilities"]
    assert "private" not in str(item) and "configDirectory" not in str(item)
    assert "other-profile" not in str(item)
    assert ("login_command" in item) == (status == "login_required")


@pytest.mark.parametrize(
    "env", ["CLAUDE_CONFIG_DIR", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN"]
)
async def test_claude_override_never_checks_a_different_profile(monkeypatch, env):
    installed(monkeypatch, "claude")
    monkeypatch.setenv(env, "custom-value")

    async def read(executable, cwd, *args):
        assert args == ("--version",)
        return 0, "2.1.300"

    monkeypatch.setattr(agents, "_read", read)
    (item,) = await agents.discover()
    assert item["status"] == "custom" and "custom-value" not in str(item)


@pytest.mark.parametrize(
    "help_text,options,expected,code",
    [
        ("models", "", "installed", 0),
        ("login", "--no-browser", "installed", 0),
        ("login", "--status-file", "installed", 0),
        ("  login   Sign in", "--status", "signed_in", 0),
        ("login", "--status", "login_required", 1),
        ("login", "--status", "unavailable", 2),
    ],
)
async def test_antigravity_never_starts_login(monkeypatch, help_text, options, expected, code):
    installed(monkeypatch, "agy")
    calls = []

    async def read(executable, cwd, *args):
        calls.append(args)
        return {
            ("--version",): (0, "1.2.3"),
            ("--help",): (0, help_text),
            ("login", "--help"): (0, options),
            ("login", "--status"): (code, "private"),
        }[args]

    monkeypatch.setattr(agents, "_read", read)
    (item,) = await agents.discover()
    assert item["status"] == expected and "private" not in str(item)
    assert (("login", "--status") in calls) == (options == "--status")
    assert ("login",) not in calls


async def test_antigravity_override_is_not_a_subscription(monkeypatch):
    installed(monkeypatch, "agy")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "1")

    async def read(executable, cwd, *args):
        assert args == ("--version",)
        return 0, "2.1.300"

    monkeypatch.setattr(agents, "_read", read)
    (item,) = await agents.discover()
    assert item["status"] == "custom"


async def test_version_only_never_requests_models_or_auth(monkeypatch):
    names = {
        "gemini",
        "copilot",
        "kimi",
        "opencode",
        "cursor-agent",
        "qwen",
        "grok",
        "codebuddy",
        "mimo",
        "hermes",
        "openclaw",
        "dsh",
        "pi",
    }
    installed(monkeypatch, *names)
    calls = []

    async def read(executable, cwd, *args):
        calls.append((executable, args))
        if args == ("--help",):
            return 0, "--profile --list-models --output-format"
        return 0, "tool v2.4.5-beta"

    monkeypatch.setattr(agents, "_read", read)
    result = await agents.discover()
    assert len(result) == len(names)
    assert all(row["status"] == "installed" for row in result)
    assert all(row["capabilities"] == ["installation"] for row in result)
    assert {name for name, args in calls if args == ("--version",)} == names - {"mimo"}
    assert all(name != "mimo" and args in (("--version",), ("--help",)) for name, args in calls)


async def test_unrelated_short_executables_are_ignored(monkeypatch):
    installed(monkeypatch, "dsh", "pi", "grok")

    async def read(executable, cwd, *args):
        return 0, "an unrelated program"

    monkeypatch.setattr(agents, "_read", read)
    assert await agents.discover() == []


async def test_isolated_failures_and_concurrent_scans(monkeypatch):
    installed(monkeypatch, "gemini", "opencode", "copilot", "kimi", "claude", "openclaw")
    monkeypatch.setattr(agents, "_AGENTS", tuple(replace(a, timeout=0.3) for a in agents._AGENTS))
    active = peak = calls = 0

    async def read(executable, cwd, *args):
        nonlocal active, peak, calls
        active += 1
        peak = max(peak, active)
        calls += 1
        try:
            await asyncio.sleep(0.01)
            if executable == "gemini":
                await asyncio.Event().wait()
            if executable == "opencode":
                raise OSError("private-value")
            if executable == "copilot":
                return 2, "private-value"
            if args[-1] == "--help":
                return 0, "auth status --json"
            if args[-1] == "--json":
                return 0, "invalid json private-value"
            return 0, "unrecognized private-value"
        finally:
            active -= 1

    monkeypatch.setattr(agents, "_read", read)
    first, second = await asyncio.gather(agents.discover(), agents.discover())
    assert first == second and len(first) == 6 and calls == 8
    assert 1 < peak <= agents._MAX_PARALLEL and not active
    assert {row["id"] for row in first if row["status"] == "unavailable"} == {
        "gemini",
        "opencode",
        "github_copilot",
        "claude_code",
    }
    assert "private-value" not in str(first)


async def test_scan_deadline_includes_queue(monkeypatch):
    installed(monkeypatch, "gemini", "copilot", "kimi", "opencode", "openclaw")
    monkeypatch.setattr(agents, "_SCAN_SECONDS", 0.2)

    async def read(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr(agents, "_read", read)
    result = await asyncio.wait_for(agents.discover(), timeout=2)
    assert len(result) <= agents._MAX_PARALLEL
    assert all(row["status"] == "unavailable" for row in result)


async def test_reader_bounds_output_and_closes_stdin(tmp_path):
    async def read(script):
        return await agents._read(sys.executable, str(tmp_path), "-c", script)

    code, text = await asyncio.wait_for(read("import sys;print(len(sys.stdin.read()))"), 5)
    assert (code, text.strip()) == (0, "0")
    with pytest.raises(ValueError, match="Oversized"):
        await asyncio.wait_for(read(f"print('x' * {agents._MAX_OUTPUT})"), 5)
