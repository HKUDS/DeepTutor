"""Tests for the subagent driver layer: command building, event parsing,
the streaming-subprocess primitive, and settings.

Event parsing is exercised by feeding crafted CLI events straight into each
backend's handler — no real ``claude`` / ``codex`` process is spawned, so the
suite is fast and deterministic. The one live subprocess test drives ``python``
to prove the streaming primitive surfaces stdout/stderr in order with an exit.
"""

from __future__ import annotations

import os
import sys
from typing import Any

import httpx
import pytest

from deeptutor.services.subagent import process as process_mod
from deeptutor.services.subagent.claude_code import ClaudeCodeBackend
from deeptutor.services.subagent.codex import CodexBackend
from deeptutor.services.subagent.config import (
    CONSULT_BUDGET_MAX,
    DEFAULT_CONSULT_BUDGET,
    BackendConfig,
    SubagentSettings,
    settings_from_dict,
)
from deeptutor.services.subagent.process import resolve_cli_command, stream_process_lines
from deeptutor.services.subagent.types import ConsultResult

# ---- command building --------------------------------------------------------


def test_claude_command_build_fresh_and_resume() -> None:
    backend = ClaudeCodeBackend()
    cfg = BackendConfig(permission_mode="acceptEdits", extra_args=["--foo"])
    fresh = backend._build_command("hi", session_id=None, config=cfg)
    assert fresh[:3] == ["claude", "-p", "hi"]
    assert "--output-format" in fresh and "stream-json" in fresh and "--verbose" in fresh
    assert "--permission-mode" in fresh and "acceptEdits" in fresh
    assert "--resume" not in fresh
    assert fresh[-1] == "--foo"

    resumed = backend._build_command("again", session_id="sess-1", config=cfg)
    assert "--resume" in resumed and "sess-1" in resumed


def test_codex_command_build_sandbox_and_resume() -> None:
    backend = CodexBackend()
    cfg = BackendConfig(sandbox="workspace-write")
    fresh = backend._build_command("hi", session_id=None, config=cfg)
    assert fresh[:2] == ["codex", "exec"]
    assert "resume" not in fresh
    assert "--json" in fresh and "--skip-git-repo-check" in fresh
    assert "-c" in fresh and 'sandbox_mode="workspace-write"' in fresh
    assert fresh[-1] == "hi"  # prompt is the trailing positional

    resumed = backend._build_command("again", session_id="abc", config=cfg)
    assert resumed[1:3] == ["exec", "resume"] and "abc" in resumed


def test_claude_command_applies_model_effort_system_prompt() -> None:
    backend = ClaudeCodeBackend()
    cfg = BackendConfig(model="opus", effort="high", system_prompt="consulted by DeepTutor")
    cmd = backend._build_command("hi", session_id=None, config=cfg)
    assert "--model" in cmd and "opus" in cmd
    assert "--effort" in cmd and "high" in cmd
    assert "--append-system-prompt" in cmd and "consulted by DeepTutor" in cmd


def test_codex_command_applies_model_effort_network_ephemeral() -> None:
    backend = CodexBackend()
    cfg = BackendConfig(
        model="gpt-5-codex",
        effort="high",
        network_access=True,
        ephemeral=True,
        approval="never",
        sandbox="workspace-write",
    )
    fresh = backend._build_command("hi", session_id=None, config=cfg)
    assert "-m" in fresh and "gpt-5-codex" in fresh
    assert 'model_reasoning_effort="high"' in fresh
    assert 'approval_policy="never"' in fresh
    assert "sandbox_workspace_write.network_access=true" in fresh
    assert "--ephemeral" in fresh
    # --ephemeral is a fresh-only flag — resuming an existing session omits it.
    resumed = backend._build_command("hi", session_id="s1", config=cfg)
    assert "--ephemeral" not in resumed


def test_codex_command_bypass_uses_real_flag() -> None:
    backend = CodexBackend()
    cmd = backend._build_command("hi", session_id=None, config=BackendConfig(sandbox="bypass"))
    assert "--dangerously-bypass-approvals-and-sandbox" in cmd
    assert "-c" not in cmd  # bypass replaces the sandbox_mode override


def test_claude_command_forwards_images_via_read() -> None:
    # CC's -p has no image flag, so we point its Read tool at the files and grant
    # their directory with --add-dir.
    backend = ClaudeCodeBackend()
    imgs = ["/tmp/dt-x/00_a.png", "/tmp/dt-x/01_b.png"]
    cmd = backend._build_command("look", session_id=None, config=BackendConfig(), images=imgs)
    prompt = cmd[2]
    assert "Read tool" in prompt
    assert "/tmp/dt-x/00_a.png" in prompt and "/tmp/dt-x/01_b.png" in prompt
    assert "--add-dir" in cmd and "/tmp/dt-x" in cmd


def test_codex_command_attaches_images_with_repeated_flag() -> None:
    # Repeated -i (not the variadic form) so the trailing prompt is never swallowed.
    backend = CodexBackend()
    imgs = ["/tmp/dt-y/00_a.png", "/tmp/dt-y/01_b.png"]
    cmd = backend._build_command("look", session_id=None, config=BackendConfig(), images=imgs)
    assert cmd.count("-i") == 2
    assert cmd[cmd.index("-i") + 1] == "/tmp/dt-y/00_a.png"
    assert cmd[-1] == "look"  # prompt stays the trailing positional


# ---- Hermes Agent / OpenClaw / DeepSeek Harness -----------------------------


def test_hermes_command_builds_quiet_resumable_run() -> None:
    from deeptutor.services.subagent.hermes import HermesBackend

    backend = HermesBackend()
    fresh = backend._build_command(
        "inspect",
        session_id=None,
        config=BackendConfig(
            model="openrouter/anthropic/claude-sonnet-4",
            effort="high",
            system_prompt="Be concise",
            auto_approve=True,
            extra_args=["--toolsets", "terminal"],
        ),
        images=["/tmp/screenshot.png"],
    )
    assert fresh[:3] == ["hermes", "chat", "--quiet"]
    assert "--yolo" in fresh
    assert fresh[fresh.index("--model") + 1] == "openrouter/anthropic/claude-sonnet-4"
    assert fresh[fresh.index("--reasoning") + 1] == "high"
    assert fresh[fresh.index("--image") + 1] == "/tmp/screenshot.png"
    assert fresh[-2:] == ["--query", "Be concise\n\ninspect"]

    resumed = backend._build_command(
        "again",
        session_id="hermes-session-1",
        config=BackendConfig(system_prompt="Do not repeat"),
    )
    assert resumed[resumed.index("--resume") + 1] == "hermes-session-1"
    assert resumed[-1] == "again"


@pytest.mark.asyncio
async def test_hermes_consult_captures_answer_and_session(monkeypatch) -> None:
    from deeptutor.services.subagent import hermes as hermes_mod

    async def fake_stream(cmd, *, cwd=None):
        assert cmd[:3] == ["hermes", "chat", "--quiet"]
        assert cwd == "/repo"
        yield "stdout", "First line"
        yield "stdout", "second line"
        yield "stderr", "session_id: hs-42"
        yield "exit", "0"

    monkeypatch.setattr(hermes_mod, "stream_process_lines", fake_stream)
    events = []

    async def on_event(event):
        events.append(event)

    result = await hermes_mod.HermesBackend().consult("q", on_event=on_event, cwd="/repo")
    assert result.success is True
    assert result.session_id == "hs-42"
    assert result.final_text == "First line\nsecond line"
    assert events[-1].meta["merge_id"] == "hermes:final"


def test_openclaw_command_owns_stable_session_key() -> None:
    from deeptutor.services.subagent.openclaw import OpenClawBackend

    cmd = OpenClawBackend()._build_command(
        "inspect",
        session_id="deeptutor-abc",
        fresh_session=True,
        config=BackendConfig(
            model="openai/gpt-5.6-sol",
            effort="high",
            system_prompt="Be concise",
            extra_args=["--local"],
        ),
    )
    assert cmd[:2] == ["openclaw", "agent"]
    assert cmd[cmd.index("--session-key") + 1] == "deeptutor-abc"
    assert cmd[cmd.index("--timeout") + 1] == "0"
    assert cmd[cmd.index("--thinking") + 1] == "high"
    assert "--local" in cmd
    assert cmd[-2:] == ["--message", "Be concise\n\ninspect"]


@pytest.mark.asyncio
async def test_openclaw_consult_parses_gateway_json(monkeypatch) -> None:
    from deeptutor.services.subagent import openclaw as openclaw_mod

    async def fake_stream(cmd, *, cwd=None):
        assert "--json" in cmd and "--session-key" in cmd
        yield "stderr", "Gateway connected"
        yield "stdout", '{"status":"ok","result":{"payloads":[{"text":"Done."}]}}'
        yield "exit", "0"

    monkeypatch.setattr(openclaw_mod, "stream_process_lines", fake_stream)
    events = []

    async def on_event(event):
        events.append(event)

    result = await openclaw_mod.OpenClawBackend().consult("q", on_event=on_event)
    assert result.success is True
    assert result.session_id.startswith("deeptutor-")
    assert result.final_text == "Done."
    assert [event.kind for event in events] == ["log", "text"]


@pytest.mark.asyncio
async def test_deepseek_headless_fallback_streams_reasoning(monkeypatch) -> None:
    from deeptutor.services.subagent import deepseek_harness as dsh_mod

    async def fake_stream(cmd, *, cwd=None):
        assert cmd[:3] == ["dsh", "--profile", "headless"]
        yield "stderr", "dsh: reasoning:"
        yield "stderr", "check the files"
        yield "stdout", "Implemented."
        yield "exit", "0"

    monkeypatch.setattr(dsh_mod, "_sdk_available", lambda: False)
    monkeypatch.setattr(dsh_mod, "stream_process_lines", fake_stream)
    events = []

    async def on_event(event):
        events.append(event)

    result = await dsh_mod.DeepSeekHarnessBackend().consult("q", on_event=on_event)
    assert result.success is True
    assert result.session_id is None  # headless makes no false resume promise
    assert result.final_text == "Implemented."
    assert [event.kind for event in events] == ["reasoning", "text"]


def test_deepseek_sdk_notification_mapping() -> None:
    from types import SimpleNamespace

    from deeptutor.services.subagent.deepseek_harness import _sdk_notification_events

    state = {"text": {}, "reasoning": {}}

    def notification(event):
        return SimpleNamespace(
            method="session.event",
            payload={"sessionId": "s1", "event": event},
        )

    text = _sdk_notification_events(
        notification(
            {
                "type": "assistant/chunk",
                "data": {"step": 1, "chunk": {"type": "text-delta", "text": "Hi"}},
            }
        ),
        state,
    )
    reasoning = _sdk_notification_events(
        notification(
            {
                "type": "assistant/chunk",
                "data": {
                    "step": 1,
                    "chunk": {"type": "reasoning-delta", "text": "Plan"},
                },
            }
        ),
        state,
    )
    tool = _sdk_notification_events(
        notification(
            {
                "type": "tool/call",
                "data": {"step": 1, "name": "bash", "arguments": '{"cmd":"pwd"}'},
            }
        ),
        state,
    )
    assert text[0].kind == "text" and text[0].text == "Hi"
    assert reasoning[0].kind == "reasoning" and reasoning[0].text == "Plan"
    assert tool[0].kind == "tool" and tool[0].text.startswith("bash(")


@pytest.mark.asyncio
async def test_deepseek_sdk_consult_streams_and_resumes(monkeypatch, tmp_path) -> None:
    from types import ModuleType, SimpleNamespace

    from deeptutor.services.subagent.deepseek_harness import DeepSeekHarnessBackend

    calls = []

    class FakeHarness:
        def __init__(self, **kwargs):
            calls.append({"kwargs": kwargs})

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def run(self, prompt, *, session_id, on_notification):
            calls[-1].update({"prompt": prompt, "session_id": session_id})
            on_notification(
                SimpleNamespace(
                    method="session.event",
                    payload={
                        "event": {
                            "type": "assistant/chunk",
                            "data": {
                                "step": 1,
                                "chunk": {"type": "text-delta", "text": "SDK answer"},
                            },
                        }
                    },
                )
            )
            return SimpleNamespace(
                session_id=session_id,
                final_response="SDK answer",
                finish_reason="completed",
            )

    fake_module = ModuleType("deepseek_harness")
    fake_module.DeepSeekHarness = FakeHarness
    monkeypatch.setitem(sys.modules, "deepseek_harness", fake_module)
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    events = []

    async def on_event(event):
        events.append(event)

    result = await DeepSeekHarnessBackend()._consult_sdk(
        "again",
        on_event=on_event,
        cwd=str(tmp_path),
        session_id="deepseek-session-7",
        config=BackendConfig(model="deepseek-v4", effort="high"),
        images=None,
    )
    assert result.success is True
    assert result.session_id == "deepseek-session-7"
    assert result.final_text == "SDK answer"
    assert [event.kind for event in events] == ["text"]
    assert calls[0]["session_id"] == "deepseek-session-7"
    assert calls[0]["kwargs"]["model"] == "deepseek-v4"
    assert calls[0]["kwargs"]["reasoning_effort"] == "high"


# ---- Claude Code event parsing -----------------------------------------------


async def _drive(backend, events):
    """Feed crafted events through a backend handler, collecting emitted events."""
    result = ConsultResult()
    emitted: list[tuple[str, str]] = []

    async def emit(kind, text, raw, meta=None):
        emitted.append((kind, text))

    if isinstance(backend, ClaudeCodeBackend):
        assistant_text: list[str] = []
        stream: dict = {"msg_id": "", "blocks": {}}
        for ev in events:
            await backend._handle_event(ev, result, assistant_text, stream, emit)
        if not result.final_text and assistant_text:
            result.final_text = "\n".join(assistant_text)
    else:
        for ev in events:
            await backend._handle_event(ev, result, emit)
    return result, emitted


@pytest.mark.asyncio
async def test_claude_event_parsing_captures_session_text_and_tools() -> None:
    backend = ClaudeCodeBackend()
    events = [
        {"type": "system", "subtype": "init", "session_id": "s1", "model": "opus"},
        {
            "type": "assistant",
            "session_id": "s1",
            "message": {
                "content": [
                    {"type": "text", "text": "Looking into it."},
                    {"type": "tool_use", "name": "Read", "input": {"file": "a.py"}},
                ]
            },
        },
        {
            "type": "user",
            "message": {"content": [{"type": "tool_result", "content": "file body"}]},
        },
        # The final answer arrives as an assistant text block …
        {
            "type": "assistant",
            "session_id": "s1",
            "message": {"content": [{"type": "text", "text": "Final answer."}]},
        },
        # … and the result event mirrors it (we don't re-emit — no duplicate row).
        {"type": "result", "subtype": "success", "result": "Final answer.", "session_id": "s1"},
    ]
    result, emitted = await _drive(backend, events)
    assert result.session_id == "s1"
    assert result.final_text == "Final answer."
    kinds = [k for k, _ in emitted]
    assert "text" in kinds and "tool" in kinds and "tool_result" in kinds
    # The answer text is emitted exactly once (as the assistant block, not again
    # as a separate result event).
    assert [t for k, t in emitted if t == "Final answer."] == ["Final answer."]


@pytest.mark.asyncio
async def test_claude_falls_back_to_assistant_text_without_result() -> None:
    backend = ClaudeCodeBackend()
    events = [
        {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": "Partial thought."}]},
        },
    ]
    result, _ = await _drive(backend, events)
    assert result.final_text == "Partial thought."


@pytest.mark.asyncio
async def test_claude_partial_messages_stream_cumulative_text() -> None:
    # --include-partial-messages emits stream_event deltas; we accumulate them
    # into cumulative text under one merge id, and the complete assistant block
    # finalizes the same row (no duplicate). The frontend keeps the latest.
    backend = ClaudeCodeBackend()
    captured: list[tuple[str, str, str]] = []

    async def emit(kind, text, raw, meta=None):
        captured.append((kind, text, (meta or {}).get("merge_id", "")))

    result = ConsultResult()
    assistant_text: list[str] = []
    stream: dict = {"msg_id": "", "blocks": {}}
    events = [
        {"type": "stream_event", "event": {"type": "message_start", "message": {"id": "msg_1"}}},
        {
            "type": "stream_event",
            "event": {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        },
        {
            "type": "stream_event",
            "event": {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Hel"},
            },
        },
        {
            "type": "stream_event",
            "event": {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "lo"},
            },
        },
        {
            "type": "assistant",
            "message": {"id": "msg_1", "content": [{"type": "text", "text": "Hello"}]},
        },
    ]
    for ev in events:
        await backend._handle_event(ev, result, assistant_text, stream, emit)

    texts = [(t, mid) for k, t, mid in captured if k == "text"]
    assert texts == [
        ("Hel", "txt:msg_1:0"),
        ("Hello", "txt:msg_1:0"),
        ("Hello", "txt:msg_1:0"),
    ]


@pytest.mark.asyncio
async def test_claude_result_without_assistant_text_is_surfaced() -> None:
    # Degenerate run: the answer arrives only in the result event (no assistant
    # text block streamed) — surface it so the user still sees an answer.
    backend = ClaudeCodeBackend()
    result, emitted = await _drive(
        backend, [{"type": "result", "subtype": "success", "result": "Only here."}]
    )
    assert result.final_text == "Only here."
    assert ("text", "Only here.") in emitted


# ---- Codex event parsing -----------------------------------------------------


@pytest.mark.asyncio
async def test_codex_event_parsing_thread_items_and_final() -> None:
    backend = CodexBackend()
    events = [
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "turn.started"},
        {"type": "item.started", "item": {"type": "command_execution", "command": "ls"}},
        {
            "type": "item.completed",
            "item": {
                "type": "command_execution",
                "command": "ls",
                "exit_code": 0,
                "output": "a\nb",
            },
        },
        {"type": "item.completed", "item": {"type": "agent_message", "text": "All done."}},
        {"type": "turn.completed", "usage": {}},
    ]
    result, emitted = await _drive(backend, events)
    assert result.session_id == "t1"
    assert result.final_text == "All done."
    kinds = [k for k, _ in emitted]
    # The answer renders as the terminal text of the run (not a separate result).
    assert "tool" in kinds and "tool_result" in kinds and "text" in kinds


@pytest.mark.asyncio
async def test_codex_web_search_start_and_finish_share_merge_id() -> None:
    # web_search streams a start placeholder then a filled finish; both carry
    # the SAME merge id so the UI collapses them into one evolving row (rather
    # than two lines, one empty). command_execution is unaffected (two rows).
    backend = CodexBackend()
    captured: list[tuple[str, str]] = []

    async def emit(kind, text, raw, meta=None):
        captured.append((text, (meta or {}).get("merge_id", "")))

    result = ConsultResult()
    for ev in (
        {"type": "item.started", "item": {"id": "ws_1", "type": "web_search", "query": ""}},
        {
            "type": "item.completed",
            "item": {"id": "ws_1", "type": "web_search", "query": "agentic RAG"},
        },
    ):
        await backend._handle_event(ev, result, emit)

    web = [(t, mid) for t, mid in captured if "web search" in t]
    assert [t for t, _ in web] == ["web search", "web search · agentic RAG"]
    assert {mid for _, mid in web} == {"ws_1"}  # both phases share the merge id


@pytest.mark.asyncio
async def test_codex_non_web_items_render_once_on_completion() -> None:
    # agent_message has no meaningful start line → renders once, on completion.
    backend = CodexBackend()
    events = [
        {"type": "item.started", "item": {"id": "m1", "type": "agent_message", "text": ""}},
        {"type": "item.completed", "item": {"id": "m1", "type": "agent_message", "text": "done"}},
    ]
    result, emitted = await _drive(backend, events)
    assert [t for _k, t in emitted] == ["done"]


@pytest.mark.asyncio
async def test_codex_item_updated_streams_cumulative_answer() -> None:
    # "*.updated" frames carry the answer's growing text; we stream the running
    # text under the item id, and ".completed" finalizes the same merged row.
    backend = CodexBackend()
    captured: list[tuple[str, str, str]] = []

    async def emit(kind, text, raw, meta=None):
        captured.append((kind, text, (meta or {}).get("merge_id", "")))

    result = ConsultResult()
    events = [
        {"type": "item.started", "item": {"id": "m1", "type": "agent_message", "text": ""}},
        {"type": "item.updated", "item": {"id": "m1", "type": "agent_message", "text": "The ans"}},
        {
            "type": "item.updated",
            "item": {"id": "m1", "type": "agent_message", "text": "The answer"},
        },
        {
            "type": "item.completed",
            "item": {"id": "m1", "type": "agent_message", "text": "The answer is 42"},
        },
    ]
    for ev in events:
        await backend._handle_event(ev, result, emit)

    texts = [(t, mid) for k, t, mid in captured if k == "text"]
    assert texts == [
        ("The ans", "m1"),
        ("The answer", "m1"),
        ("The answer is 42", "m1"),
    ]
    assert result.final_text == "The answer is 42"


@pytest.mark.asyncio
async def test_codex_turn_failed_marks_error() -> None:
    backend = CodexBackend()
    result, emitted = await _drive(backend, [{"type": "turn.failed", "message": "boom"}])
    assert result.success is False and result.error == "boom"
    assert ("error", "boom") in emitted


# ---- streaming subprocess primitive ------------------------------------------


@pytest.mark.asyncio
async def test_stream_process_lines_interleaves_and_reports_exit() -> None:
    script = "import sys; print('out1'); print('err1', file=sys.stderr); print('out2')"
    seen: list[tuple[str, str]] = []
    async for channel, line in stream_process_lines([sys.executable, "-c", script]):
        seen.append((channel, line))
    assert ("stdout", "out1") in seen
    assert ("stdout", "out2") in seen
    assert ("stderr", "err1") in seen
    assert seen[-1] == ("exit", "0")


@pytest.mark.asyncio
async def test_stream_process_lines_reports_nonzero_exit() -> None:
    seen = [
        item
        async for item in stream_process_lines([sys.executable, "-c", "import sys; sys.exit(3)"])
    ]
    assert seen[-1] == ("exit", "3")


# ---- command resolution (Windows .cmd shim fix, issue #759) -------------------


def test_resolve_cli_command_passes_empty_through() -> None:
    assert resolve_cli_command([]) == []


def test_resolve_cli_command_returns_absolute_path_unchanged() -> None:
    # An absolute path that exists (sys.executable) resolves back to itself,
    # so the live-subprocess tests above are unaffected by the resolve step.
    resolved = resolve_cli_command([sys.executable, "--version"])
    assert resolved[0] == sys.executable
    assert resolved[1] == "--version"


def test_resolve_cli_command_resolves_bare_name_to_full_path(monkeypatch) -> None:
    # On Windows, a bare npm-installed CLI name resolves only via PATHEXT to a
    # ``.cmd`` shim; shutil.which is what honors PATHEXT, so we monkeypatch it
    # to stand in for "the shim was found on PATH".
    monkeypatch.setattr(process_mod.shutil, "which", lambda name, path=None: r"C:\npm\claude.cmd")
    resolved = resolve_cli_command(["claude", "--version"])
    assert resolved == [r"C:\npm\claude.cmd", "--version"]


def test_resolve_cli_command_falls_back_when_unresolvable(monkeypatch) -> None:
    # Nothing on PATH matches → return the command unchanged so the OS spawn
    # (and its FileNotFoundError) behaves exactly as before the fix.
    monkeypatch.setattr(process_mod.shutil, "which", lambda name, path=None: None)
    resolved = resolve_cli_command(["nonexistent-cli", "--version"])
    assert resolved == ["nonexistent-cli", "--version"]


def test_resolve_cli_command_honors_caller_supplied_path(monkeypatch) -> None:
    # stream_process_lines / _spawn pass the child env's PATH so a custom PATH
    # is honored during resolution rather than only the parent process's PATH.
    seen: dict[str, str | None] = {}

    def fake_which(name: str, path: str | None = None) -> None:
        seen["path"] = path
        return None

    monkeypatch.setattr(process_mod.shutil, "which", fake_which)
    resolve_cli_command(["claude"], path="/custom/bin")
    assert seen["path"] == "/custom/bin"


# ---- command resolution (user-local bin dirs, issue #4200) --------------------


def test_user_bin_search_path_lists_only_existing_dirs(monkeypatch) -> None:
    monkeypatch.setattr(
        process_mod.os.path,
        "expanduser",
        lambda p: p.replace("~", "/home/u", 1).replace("\\", "/"),
    )
    monkeypatch.setattr(
        process_mod.os.path,
        "isdir",
        lambda p: p in {"/home/u/.local/bin", "/home/u/.cargo/bin"},
    )
    assert process_mod._user_bin_search_path() == os.pathsep.join(
        ["/home/u/.local/bin", "/home/u/.cargo/bin"]
    )


def test_user_bin_search_path_none_when_no_dirs_exist(monkeypatch) -> None:
    monkeypatch.setattr(process_mod.os.path, "isdir", lambda p: False)
    assert process_mod._user_bin_search_path() is None


def test_with_user_bin_path_appends_existing_dirs_without_duplicates(monkeypatch) -> None:
    monkeypatch.setattr(
        process_mod,
        "_user_bin_search_path",
        lambda: os.pathsep.join(["/home/u/.local/bin", "/home/u/.cargo/bin"]),
    )
    existing = os.pathsep.join(["/usr/bin", "/home/u/.local/bin"])
    assert process_mod.with_user_bin_path(existing) == os.pathsep.join(
        ["/usr/bin", "/home/u/.local/bin", "/home/u/.cargo/bin"]
    )
    assert process_mod.with_user_bin_path(None) is None


def test_with_user_bin_path_unchanged_when_no_dirs_exist(monkeypatch) -> None:
    monkeypatch.setattr(process_mod, "_user_bin_search_path", lambda: None)
    assert process_mod.with_user_bin_path("/usr/bin") == "/usr/bin"


def test_env_with_user_bins_extends_child_path(monkeypatch) -> None:
    monkeypatch.setattr(process_mod, "_user_bin_search_path", lambda: "/home/u/.local/bin")
    env = process_mod.env_with_user_bins({"PATH": "/usr/bin", "HOME": "/home/u"})
    assert env["PATH"] == os.pathsep.join(["/usr/bin", "/home/u/.local/bin"])
    assert env["HOME"] == "/home/u"


def test_resolve_cli_command_searches_only_the_given_path(monkeypatch) -> None:
    # Resolution must not silently search outside the caller's PATH: the spawn
    # env's PATH is the same (user-bin-augmented) value (#4200).
    calls: list[str | None] = []

    def fake_which(name: str, path: str | None = None) -> None:
        calls.append(path)
        return None

    monkeypatch.setattr(process_mod.shutil, "which", fake_which)
    monkeypatch.setattr(process_mod, "_user_bin_search_path", lambda: "/home/u/.local/bin")

    assert resolve_cli_command(["claude"], path="/custom/bin") == ["claude"]
    assert calls == ["/custom/bin"]


@pytest.mark.asyncio
async def test_stream_process_lines_spawns_with_user_bins_in_path(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_exec(*cmd, **kwargs):
        captured["env"] = kwargs["env"]
        raise FileNotFoundError("stop")

    monkeypatch.setattr(process_mod.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(process_mod, "_user_bin_search_path", lambda: "/home/u/.local/bin")

    with pytest.raises(FileNotFoundError):
        async for _ in process_mod.stream_process_lines(["mycli"], env={"PATH": "/custom/bin"}):
            pass

    assert captured["env"]["PATH"] == os.pathsep.join(["/custom/bin", "/home/u/.local/bin"])


@pytest.mark.asyncio
async def test_probe_version_spawns_with_user_bins_in_path(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_exec(*cmd, **kwargs):
        captured["env"] = kwargs["env"]
        raise FileNotFoundError("stop")

    monkeypatch.setattr(process_mod.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(process_mod, "_user_bin_search_path", lambda: "/home/u/.local/bin")
    monkeypatch.setattr(process_mod, "scrubbed_parent_env", lambda *a, **k: {"PATH": "/usr/bin"})

    ok, text = await process_mod.probe_version(["mycli", "--version"])
    assert ok is False
    assert text == "not installed"
    assert captured["env"]["PATH"] == os.pathsep.join(["/usr/bin", "/home/u/.local/bin"])


@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "posix", reason="POSIX shebang interpreter lookup")
async def test_cli_shim_runs_when_interpreter_only_lives_in_user_bin_dir(
    tmp_path, monkeypatch
) -> None:
    # The shim resolves from the user-local bin dir and its
    # ``#!/usr/bin/env <interpreter>`` interpreter lives only there too, so the
    # child PATH must include that directory for the spawn to succeed (#4200).
    bin_dir = tmp_path / "user-bin"
    bin_dir.mkdir()
    interpreter = bin_dir / "shim-interpreter"
    interpreter.write_text("#!/bin/sh\necho interpreter-ok\n")
    interpreter.chmod(0o755)
    shim = bin_dir / "mycli"
    shim.write_text("#!/usr/bin/env shim-interpreter\n")
    shim.chmod(0o755)
    monkeypatch.setattr(process_mod, "_user_bin_search_path", lambda: str(bin_dir))

    seen = [
        (channel, line)
        async for channel, line in process_mod.stream_process_lines(
            ["mycli"], env={"PATH": os.pathsep.join(["/usr/bin", "/bin"])}
        )
    ]
    assert ("stdout", "interpreter-ok") in seen
    assert seen[-1] == ("exit", "0")


# ---- settings ----------------------------------------------------------------


def test_settings_from_dict_clamps_budget_and_reads_backends() -> None:
    s = settings_from_dict(
        {
            "consult_budget": 999,
            "backends": {"codex": {"sandbox": "read-only", "enabled": False}},
        }
    )
    assert s.consult_budget == CONSULT_BUDGET_MAX
    assert s.backend("codex").sandbox == "read-only"
    assert s.backend("codex").enabled is False
    # Unknown backend → defaults.
    assert s.backend("claude_code").permission_mode == BackendConfig().permission_mode


def test_settings_defaults() -> None:
    assert SubagentSettings().consult_budget == DEFAULT_CONSULT_BUDGET
    assert settings_from_dict({}).consult_budget == DEFAULT_CONSULT_BUDGET


# ---- image forwarding (materialization) --------------------------------------


def test_materialize_images_writes_only_resolvable_images(tmp_path) -> None:
    import base64 as _b64
    from pathlib import Path

    from deeptutor.core.context import Attachment
    from deeptutor.services.subagent.images import materialize_images

    atts = [
        Attachment(
            type="image", base64=_b64.b64encode(b"\x89PNGdata").decode(), mime_type="image/png"
        ),
        Attachment(
            type="image",
            base64="data:image/jpeg;base64," + _b64.b64encode(b"JPEGdata").decode(),
            filename="shot.jpg",
        ),
        Attachment(type="file", base64=_b64.b64encode(b"x").decode()),  # not an image
        Attachment(type="image", url="https://example.com/remote.png"),  # external, unresolvable
    ]
    paths = materialize_images(atts, tmp_path)

    assert len(paths) == 2  # the two inline images only
    assert paths[0].endswith(".png") and paths[1].endswith(".jpg")
    assert Path(paths[0]).read_bytes() == b"\x89PNGdata"
    assert Path(paths[1]).read_bytes() == b"JPEGdata"


# ---- Claude Code /model scraping (live model sync) ---------------------------

# A faithful render of the ``/model`` picker (as pyte produces it: real columns,
# a ❯ cursor, a ✔ on the active row, wrapped description continuation lines).
_CLAUDE_MODEL_SCREEN = """\
  Select model
  Switch between Claude models. Your pick becomes the default for new
  sessions. For other/previous model names, specify with --model.
    1. Default (recommended)  Opus 4.8 with 1M context · Best for everyday,
                              complex tasks
  ❯ 2. Opus ✔                 Opus 4.8 with 1M context · Best for everyday,
                              complex tasks
    3. Sonnet                 Sonnet 4.6 · Efficient for routine tasks
    4. Sonnet (1M context)    Sonnet 4.6 with 1M context · Draws from usage
                              credits · $3/$15 per Mtok
    5. Haiku                  Haiku 4.5 · Fastest for quick answers
    6. Fable (disabled)       Claude Fable 5 is currently unavailable. Learn
                              more: https://www.anthropic.com/news/fable
  ◉ xHigh effort ←/→ to adjust
  Enter to set as default · s to use this session only · Esc to cancel
"""


def test_parse_claude_model_screen() -> None:
    from deeptutor.services.subagent.claude_models import _parse_model_screen

    models = _parse_model_screen(_CLAUDE_MODEL_SCREEN)
    # Default (recommended) → CLI default (skipped); Fable (disabled) → skipped.
    # Sonnet's 1M variant maps to the [1m] alias.
    assert models == [
        {"slug": "opus", "display_name": "Opus 4.8 with 1M context"},
        {"slug": "sonnet", "display_name": "Sonnet 4.6"},
        {"slug": "sonnet[1m]", "display_name": "Sonnet 4.6 with 1M context"},
        {"slug": "haiku", "display_name": "Haiku 4.5"},
    ]


def test_claude_models_cache_roundtrip(monkeypatch, tmp_path) -> None:
    from deeptutor.services.subagent import claude_models as cm

    monkeypatch.setattr(cm, "_cache_path", lambda: tmp_path / "claude_models_cache.json")
    assert cm.load_cached_claude_models() == ([], "")

    cm._write_cache([{"slug": "opus", "display_name": "Opus 4.8"}], "2026-06-17T00:00:00Z")
    models, fetched = cm.load_cached_claude_models()
    assert models == [{"slug": "opus", "display_name": "Opus 4.8"}]
    assert fetched == "2026-06-17T00:00:00Z"


@pytest.mark.asyncio
async def test_claude_options_prefers_synced_cache(monkeypatch) -> None:
    """When a /model sync has cached a catalog, _claude_options uses it over the
    curated fallback."""
    from deeptutor.services.subagent import claude_models as cm
    from deeptutor.services.subagent import models as models_mod

    monkeypatch.setattr(
        cm,
        "load_cached_claude_catalog",
        lambda: (
            [{"slug": "opus", "display_name": "Opus 4.8 (synced)"}],
            "2026-06-17T00:00:00Z",
            "sdk",
        ),
    )

    async def fake_probe(cmd):
        return True, "claude x.y"

    monkeypatch.setattr(models_mod, "probe_version", fake_probe)

    opts = await models_mod._claude_options()
    assert [m.slug for m in opts.models] == ["opus"]
    assert opts.models[0].display_name == "Opus 4.8 (synced)"
    assert opts.synced_at == "2026-06-17T00:00:00Z"
    assert opts.catalog_source == "sdk"


# ---- persistent session registry (cross-turn continuity) ---------------------


def test_session_registry_roundtrip(monkeypatch, tmp_path) -> None:
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    key = sess.session_key("chat1", "agentX")
    assert sess.get_session(key) is None

    sess.remember_session(key, "sid-9", kind="codex", cwd="/p")
    sess.remember_session("chat1::other", "sid-2")
    assert sess.get_session(key) == "sid-9"

    # Disconnecting agentX drops only its sessions.
    sess.forget_connection("agentX")
    assert sess.get_session(key) is None
    assert sess.get_session("chat1::other") == "sid-2"

    # Empty session id is a no-op (never persisted).
    sess.remember_session("chat1::agentZ", "")
    assert sess.get_session("chat1::agentZ") is None


def test_connection_generation_guards_stale_writes_and_connection_id(monkeypatch, tmp_path) -> None:
    import threading

    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")

    # Even with an empty registry, forget_connection advances the generation.
    gen0 = sess.connection_generation("agentA")
    sess.forget_connection("agentA")
    gen1 = sess.connection_generation("agentA")
    assert gen1 == gen0 + 1

    # Stale write with pre-disconnect generation is rejected (including chat ids with '::').
    nested_key = sess.session_key("chat::nested", "agentA")
    assert (
        sess.remember_session(
            nested_key,
            "sid-stale",
            kind="claude_code",
            connection="agentA",
            expected_generation=gen0,
            connection_id="conn-old",
        )
        is False
    )
    assert sess.get_session(nested_key) is None

    # rpartition fallback also extracts canonical connection when 'connection' is omitted.
    assert sess.remember_session(nested_key, "sid-stale2", expected_generation=gen0) is False
    assert sess.get_session(nested_key) is None

    # Current generation succeeds and stamps connection_id; mismatched connection_id is ignored.
    assert (
        sess.remember_session(
            nested_key,
            "sid-live",
            kind="claude_code",
            connection="agentA",
            expected_generation=gen1,
            connection_id="conn-new",
        )
        is True
    )
    assert sess.get_session(nested_key, expected_connection_id="conn-new") == "sid-live"
    assert sess.get_session(nested_key, expected_connection_id="conn-other") is None
    # Legacy ID-less connection ("") must NOT resume a stamped entry from another incarnation.
    assert sess.get_session_for_connection(nested_key, "") is None
    assert sess.get_session(nested_key) == "sid-live"

    # Unicode NFC/NFD normalization matches the same connection lifecycle.
    nfd = "Cafe\u0301"
    nfc = "Caf\u00e9"
    cafe_gen = sess.connection_generation(nfd)
    assert cafe_gen == sess.connection_generation(nfc)
    sess.forget_connection(nfc)
    assert sess.connection_generation(nfd) == cafe_gen + 1

    # Multi-user _path() isolation: forgetting user B does not affect user A.
    user_a_path = tmp_path / "user-a" / "sessions.json"
    user_b_path = tmp_path / "user-b" / "sessions.json"
    monkeypatch.setattr(sess, "_path", lambda: user_a_path)
    gen_a = sess.connection_generation("shared")
    monkeypatch.setattr(sess, "_path", lambda: user_b_path)
    sess.forget_connection("shared")
    monkeypatch.setattr(sess, "_path", lambda: user_a_path)
    assert sess.connection_generation("shared") == gen_a

    # Deterministic thread-safety check: _registry_lock serializes remember_session vs forget_connection.
    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "threaded.json")
    t_key = sess.session_key("chat-t", "bot")
    gen_t = sess.connection_generation("bot")
    sess.remember_session(t_key, "sid-initial", connection="bot", expected_generation=gen_t)

    contender_waiting = threading.Event()
    raw_lock = threading.Lock()

    class _SignalingThreadLock:
        def __enter__(self):
            if not raw_lock.acquire(blocking=False):
                contender_waiting.set()
                raw_lock.acquire()
            return self

        def __exit__(self, *exc):
            raw_lock.release()
            return False

    monkeypatch.setattr(sess, "_registry_lock", _SignalingThreadLock())

    load_entered = threading.Event()
    allow_load_finish = threading.Event()
    orig_load = sess._load

    def gated_load():
        if not load_entered.is_set():
            load_entered.set()
            assert allow_load_finish.wait(timeout=2.0)
        return orig_load()

    monkeypatch.setattr(sess, "_load", gated_load)
    forget_done = threading.Event()

    def run_forget():
        sess.forget_connection("bot")
        forget_done.set()

    writer_result: list[bool] = []

    def run_writer():
        writer_result.append(
            sess.remember_session(t_key, "sid-raced", connection="bot", expected_generation=gen_t)
        )

    tw = threading.Thread(target=run_writer)
    tf = threading.Thread(target=run_forget)
    tw.start()
    assert load_entered.wait(timeout=2.0)
    tf.start()
    # Deterministically prove forget_connection reached _registry_lock and blocked on contention.
    assert contender_waiting.wait(timeout=2.0)
    assert not forget_done.is_set()
    allow_load_finish.set()
    tw.join(timeout=2.0)
    tf.join(timeout=2.0)
    assert writer_result == [True]
    assert forget_done.is_set()
    # Because forget_connection ran atomically after writer, the entry is gone, not resurrected.
    assert sess.get_session(t_key) is None

    # Generation still increments even if _save raises OSError during forget_connection.
    monkeypatch.setattr(sess, "_load", orig_load)
    sess.remember_session(t_key, "sid-before-err")
    gen_before_err = sess.connection_generation("bot")
    monkeypatch.setattr(sess, "_save", lambda _data: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        sess.forget_connection("bot")
    assert sess.connection_generation("bot") == gen_before_err + 1


def test_session_registry_atomic_save_preserves_format_and_existing_file_on_error(
    monkeypatch, tmp_path
) -> None:
    import json

    from deeptutor.services import file_io
    from deeptutor.services.subagent import sessions as sess

    store_path = tmp_path / "nested" / "subagent_sessions.json"
    monkeypatch.setattr(sess, "_path", lambda: store_path)

    key = sess.session_key("chat-utf8", "代理-中文")
    assert sess.remember_session(key, "sid-1", kind="codex", cwd="/tmp/资料") is True
    assert sess.get_session(key) == "sid-1"

    raw = store_path.read_text(encoding="utf-8")
    assert raw == (
        json.dumps(
            {key: {"session_id": "sid-1", "kind": "codex", "cwd": "/tmp/资料"}},
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    assert [p.name for p in store_path.parent.iterdir()] == ["subagent_sessions.json"]

    def failing_dump(_payload, handle, *_args, **_kwargs):
        handle.write('{"partial":')
        handle.flush()
        raise OSError("simulated mid-write crash")

    with monkeypatch.context() as mp:
        mp.setattr(file_io.json, "dump", failing_dump)
        with pytest.raises(OSError, match="simulated mid-write crash"):
            sess.remember_session(sess.session_key("chat-utf8", "agent-next"), "sid-2")

    assert store_path.read_text(encoding="utf-8") == raw
    assert sess.get_session(key) == "sid-1"
    assert sess.get_session(sess.session_key("chat-utf8", "agent-next")) is None
    assert [p.name for p in store_path.parent.iterdir()] == ["subagent_sessions.json"]

    def failing_replace(_src, _dst, **_kwargs):
        raise OSError("simulated replace failure")

    with monkeypatch.context() as mp:
        mp.setattr(file_io, "atomic_replace", failing_replace)
        with pytest.raises(OSError, match="simulated replace failure"):
            sess.forget_connection("代理-中文")

    assert store_path.read_text(encoding="utf-8") == raw
    assert sess.get_session(key) == "sid-1"
    assert [p.name for p in store_path.parent.iterdir()] == ["subagent_sessions.json"]


# ---- backend options (models.py, the /settings sync source) ------------------


@pytest.mark.asyncio
async def test_list_backend_options_reads_codex_cache(monkeypatch, tmp_path) -> None:
    """Codex options come from the live models_cache.json + config.toml default;
    Claude Code falls back to its aliases and allows a free-text model."""
    import json

    from deeptutor.services.subagent import models as models_mod

    home = tmp_path / "codex"
    home.mkdir()
    (home / "models_cache.json").write_text(
        json.dumps(
            {
                "fetched_at": "2026-06-17T00:00:00Z",
                "models": [
                    {
                        "slug": "gpt-5.5",
                        "display_name": "GPT-5.5",
                        "default_reasoning_level": "medium",
                        "supported_reasoning_levels": [
                            {"effort": "low"},
                            {"effort": "medium"},
                            {"effort": "high"},
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (home / "config.toml").write_text('model = "gpt-5.5"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))

    async def fake_probe(cmd):  # never spawn a real CLI in tests
        return True, f"{cmd[0]} x.y"

    monkeypatch.setattr(models_mod, "probe_version", fake_probe)

    options = {o.kind: o for o in await models_mod.list_backend_options()}

    codex = options["codex"]
    assert codex.default_model == "gpt-5.5"
    assert codex.synced_at == "2026-06-17T00:00:00Z"
    assert codex.models[0].slug == "gpt-5.5"
    assert codex.models[0].default_effort == "medium"
    assert codex.models[0].efforts == ["low", "medium", "high"]

    claude = options["claude_code"]
    assert claude.allow_custom_model is True
    assert {m.slug for m in claude.models} >= {"opus", "sonnet", "haiku"}
    assert "high" in claude.efforts

    assert options["hermes"].allow_custom_model is True
    assert "ultra" in options["hermes"].efforts
    assert "xhigh" in options["openclaw"].efforts
    assert "max" in options["deepseek_harness"].efforts


@pytest.mark.asyncio
async def test_codex_options_tolerate_missing_cache(monkeypatch, tmp_path) -> None:
    """No models_cache.json → empty model list, still allows a custom model."""
    from deeptutor.services.subagent import models as models_mod

    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "empty-codex"))

    async def fake_probe(cmd):
        return False, "codex CLI not found on PATH"

    monkeypatch.setattr(models_mod, "probe_version", fake_probe)

    options = {o.kind: o for o in await models_mod.list_backend_options()}
    codex = options["codex"]
    assert codex.available is False
    assert codex.models == []
    assert codex.allow_custom_model is True


# ---- registry: partner backend is registered but not a local CLI -------------


def test_registry_excludes_direct_partner_consultations() -> None:
    from deeptutor.services.subagent import PARTNER_BACKEND_KIND, get_backend, list_backend_kinds

    assert PARTNER_BACKEND_KIND not in list_backend_kinds()
    assert get_backend(PARTNER_BACKEND_KIND) is None
    assert get_backend("claude_code").local_cli is True


@pytest.mark.asyncio
async def test_detect_all_excludes_partner_backend() -> None:
    from deeptutor.services.subagent import detect_all

    kinds = {d.kind for d in await detect_all()}
    assert "partner" not in kinds
    assert kinds <= {
        "claude_code",
        "codex",
        "grok",
        "antigravity",
        "kimi",
        "mcode",
        "opencode",
        "mimo",
        "hermes",
        "openclaw",
        "deepseek_harness",
        "hermes_remote",
        "acp",
    }


# ---- partner backend: drive a partner as a subagent --------------------------


class _FakePartnerInstance:
    def __init__(self, running: bool = True) -> None:
        self.running = running


class _FakePartnerManager:
    """Stands in for the partner manager: records calls, scripts a reply/trace."""

    def __init__(
        self, *, exists: bool = True, running: bool = True, reply: str = "Hi from partner."
    ) -> None:
        self._partners = {}
        self._exists = exists
        self._running = running
        self._reply = reply
        self.started: list[str] = []
        self.sent: list[dict] = []
        self._trace: list = []

    def owner_id(self, partner_id: str) -> str:
        # These partners are admin-created, so the access check falls through
        # to the grant rather than short-circuiting on ownership.
        return ""

    def script_trace(self, events: list) -> None:
        self._trace = events

    def partner_exists(self, pid: str) -> bool:
        return self._exists

    def get_partner(self, pid: str):
        return _FakePartnerInstance(self._running) if self._running else None

    async def start_partner(self, pid: str):
        self.started.append(pid)
        self._running = True
        return _FakePartnerInstance(True)

    def subscribe_web_turn(self, pid, session_key):
        return None

    def start_web_turn(self, pid, session_key, content, media=None):
        import asyncio

        from deeptutor.services.partners.manager import LiveTurn, PartnerManager

        turn = LiveTurn(user_content=content)
        turn.task = asyncio.create_task(
            PartnerManager._drive_web_turn(self, pid, session_key, content, media or [], turn)
        )
        self.live = turn
        return turn

    async def send_message(self, pid, content, *, session_key, media=None, on_event=None):
        self.sent.append(
            {"pid": pid, "content": content, "session_key": session_key, "media": media or []}
        )
        if on_event is not None:
            for ev in self._trace:
                await on_event(ev)
        return self._reply


def _patch_manager(monkeypatch, manager) -> None:
    import deeptutor.services.partners as partners_pkg

    monkeypatch.setattr(partners_pkg, "get_partner_manager", lambda: manager)


@pytest.mark.asyncio
async def test_partner_consult_mints_session_key_and_returns_reply(monkeypatch) -> None:
    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.services.subagent.partner import PartnerBackend

    manager = _FakePartnerManager(reply="The answer.")
    manager.script_trace(
        [
            StreamEvent(type=StreamEventType.THINKING, content="thinking…"),
            StreamEvent(
                type=StreamEventType.TOOL_CALL,
                content="web_search",
                metadata={"call_id": "c1", "args": {"q": "x"}},
            ),
            StreamEvent(
                type=StreamEventType.CONTENT, content="The answer.", metadata={"call_id": "c2"}
            ),
            StreamEvent(type=StreamEventType.DONE),  # bookkeeping → dropped
        ]
    )
    _patch_manager(monkeypatch, manager)

    emitted: list[tuple[str, str]] = []
    identities = []

    async def on_event(ev):
        emitted.append((ev.kind, ev.text))
        if ev.meta.get("partner_session_key"):
            identities.append(ev.meta)

    result = await PartnerBackend().consult("hello", on_event=on_event, partner_id="paul")

    assert result.success is True
    assert result.final_text == "The answer."
    # First consult mints a fresh, colon-free partner session key …
    assert result.session_id.startswith("dt-")
    # … and send_message used exactly that key.
    assert manager.sent[0]["session_key"] == result.session_id
    assert manager.sent[0]["pid"] == "paul"
    # The substantive trace is forwarded; the DONE marker is dropped.
    kinds = [k for k, _ in emitted]
    assert "reasoning" in kinds and "tool" in kinds and "text" in kinds
    assert result.event_count == 3
    assert identities == [{"partner_id": "paul", "partner_session_key": result.session_id}]
    assert manager.live.done
    assert not manager.live.subscribers


@pytest.mark.asyncio
async def test_partner_consult_resumes_given_session(monkeypatch) -> None:
    from deeptutor.services.subagent.partner import PartnerBackend

    manager = _FakePartnerManager()
    _patch_manager(monkeypatch, manager)

    async def on_event(ev):
        pass

    result = await PartnerBackend().consult(
        "again", on_event=on_event, partner_id="paul", session_id="dt-abc123"
    )
    # A remembered key is reused verbatim — the partner session continues.
    assert result.session_id == "dt-abc123"
    assert manager.sent[0]["session_key"] == "dt-abc123"


@pytest.mark.asyncio
async def test_partner_consult_starts_partner_when_idle(monkeypatch) -> None:
    from deeptutor.services.subagent.partner import PartnerBackend

    manager = _FakePartnerManager(running=False)
    _patch_manager(monkeypatch, manager)

    async def on_event(ev):
        pass

    await PartnerBackend().consult("q", on_event=on_event, partner_id="paul")
    assert manager.started == ["paul"]  # brought online before messaging


@pytest.mark.asyncio
async def test_partner_consult_requires_partner_id() -> None:
    from deeptutor.services.subagent.partner import PartnerBackend

    async def on_event(ev):
        pass

    result = await PartnerBackend().consult("q", on_event=on_event)
    assert result.success is False
    assert "partner" in result.error.lower()


@pytest.mark.asyncio
async def test_partner_consult_unknown_partner(monkeypatch) -> None:
    from deeptutor.services.subagent.partner import PartnerBackend

    manager = _FakePartnerManager(exists=False)
    _patch_manager(monkeypatch, manager)

    async def on_event(ev):
        pass

    result = await PartnerBackend().consult("q", on_event=on_event, partner_id="ghost")
    assert result.success is False
    assert manager.sent == []  # never messaged a non-existent partner


@pytest.mark.asyncio
async def test_partner_consult_rechecks_revoked_grant(monkeypatch, tmp_path) -> None:
    from deeptutor.multi_user.models import CurrentUser, UserScope
    import deeptutor.multi_user.partner_access as partner_access
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.subagent.partner import PartnerBackend

    manager = _FakePartnerManager()
    _patch_manager(monkeypatch, manager)
    monkeypatch.setattr(partner_access, "load_grant", lambda uid: {"partners": []})
    user = CurrentUser(
        "u_alice",
        "alice",
        "user",
        UserScope("user", "u_alice", (tmp_path / "u_alice").resolve()),
    )

    async def on_event(ev):
        pass

    with user_context(user):
        result = await PartnerBackend().consult("q", on_event=on_event, partner_id="paul")

    assert result.success is False
    assert "not assigned" in result.error
    assert manager.started == []
    assert manager.sent == []


@pytest.mark.asyncio
async def test_partner_consult_empty_reply_is_unsuccessful(monkeypatch) -> None:
    from deeptutor.services.subagent.partner import PartnerBackend

    manager = _FakePartnerManager(reply="")
    _patch_manager(monkeypatch, manager)

    async def on_event(ev):
        pass

    result = await PartnerBackend().consult("q", on_event=on_event, partner_id="paul")
    assert result.success is False
    assert result.final_text == ""


def _partner_trace_state() -> dict[str, dict[str, str]]:
    return {"text": {}, "reason": {}, "pending_tools": {}}


def test_partner_event_mapping_covers_channels() -> None:
    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.services.subagent.partner import _to_subagent_events

    def kinds(etype, **kw):
        return [
            e.kind
            for e in _to_subagent_events(StreamEvent(type=etype, **kw), _partner_trace_state())
        ]

    assert kinds(StreamEventType.CONTENT, content="hi") == ["text"]
    assert kinds(StreamEventType.THINKING, content="plan") == ["reasoning"]
    # A tool call without a call_id can't be paired -> emitted immediately.
    assert kinds(StreamEventType.TOOL_CALL, content="rag") == ["tool"]
    # A tool result with no buffered call -> just the result row.
    assert kinds(StreamEventType.TOOL_RESULT, content="rows") == ["tool_result"]
    assert kinds(StreamEventType.ERROR, content="boom") == ["error"]
    # Status / bookkeeping markers are dropped (the tool rows already carry the
    # substance - keeping the trace clean like the CLI backends).
    assert kinds(StreamEventType.PROGRESS, content="step 1") == []
    assert kinds(StreamEventType.RESULT, content="final") == []
    assert kinds(StreamEventType.DONE) == []
    # Only a truly-empty CONTENT delta is dropped; whitespace is preserved so
    # streamed spacing survives the accumulation.
    assert kinds(StreamEventType.CONTENT, content="") == []
    assert kinds(StreamEventType.CONTENT, content=" ") == ["text"]


def test_partner_tool_call_pairs_with_its_result_adjacently() -> None:
    # The loop dispatches tools in parallel - both TOOL_CALL events, then both
    # TOOL_RESULT events - sharing a call_id per tool. Each call is buffered and
    # re-emitted right before its own result, so the trace reads as adjacent
    # call -> result pairs (never two calls then two results).
    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.services.subagent.partner import _to_subagent_events

    st = _partner_trace_state()
    a = _to_subagent_events(
        StreamEvent(
            type=StreamEventType.TOOL_CALL,
            content="partner_search",
            metadata={"call_id": "c1", "args": {"query": "Agentic RAG"}},
        ),
        st,
    )
    b = _to_subagent_events(
        StreamEvent(
            type=StreamEventType.TOOL_CALL,
            content="read_skill",
            metadata={"call_id": "c2", "args": {"name": "x"}},
        ),
        st,
    )
    assert a == [] and b == []  # both deferred until their results

    r1 = _to_subagent_events(
        StreamEvent(type=StreamEventType.TOOL_RESULT, content="hits", metadata={"call_id": "c1"}),
        st,
    )
    assert [e.kind for e in r1] == ["tool", "tool_result"]
    assert "partner_search" in r1[0].text and "Agentic RAG" in r1[0].text
    assert r1[1].text == "hits"

    r2 = _to_subagent_events(
        StreamEvent(type=StreamEventType.TOOL_RESULT, content="body", metadata={"call_id": "c2"}),
        st,
    )
    assert [e.kind for e in r2] == ["tool", "tool_result"]
    assert "read_skill" in r2[0].text
    # No shared merge_id - each call and result is its own row.
    assert not any(e.meta.get("merge_id") for e in r1 + r2)


def test_partner_content_accumulates_cumulatively() -> None:
    # Incremental CONTENT deltas accumulate into a growing full-text row under a
    # stable merge_id - so the streamed answer never gets wiped by a new chunk.
    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.services.subagent.partner import _to_subagent_events

    st = _partner_trace_state()
    a = _to_subagent_events(
        StreamEvent(type=StreamEventType.CONTENT, content="The ", metadata={"call_id": "f1"}), st
    )
    b = _to_subagent_events(
        StreamEvent(type=StreamEventType.CONTENT, content="answer", metadata={"call_id": "f1"}), st
    )
    assert a[0].text == "The " and b[0].text == "The answer"
    assert a[0].meta["merge_id"] == b[0].meta["merge_id"] == "text:f1"


# ---- Kimi CLI: command building + line parsing --------------------------------


def test_kimi_command_build_session_yolo_and_thinking() -> None:
    from deeptutor.services.subagent.kimi import KimiBackend

    backend = KimiBackend()
    cmd = backend._build_command(
        "hi",
        session_id="u-1",
        fresh_session=True,
        config=BackendConfig(system_prompt="sp", model="kimi-k2", thinking=False),
    )
    assert cmd[:4] == ["kimi", "--print", "--output-format", "stream-json"]
    assert cmd[cmd.index("--session") + 1] == "u-1"
    assert "--yolo" in cmd and "--no-thinking" in cmd
    assert cmd[cmd.index("--model") + 1] == "kimi-k2"
    assert cmd[-2:] == ["--prompt", "sp\n\nhi"]  # instruction prefixed on fresh session

    resumed = backend._build_command(
        "again",
        session_id="u-1",
        fresh_session=False,
        config=BackendConfig(system_prompt="sp", auto_approve=False),
    )
    assert resumed[-1] == "again" and "--yolo" not in resumed
    assert "--thinking" in resumed


@pytest.mark.asyncio
async def test_kimi_consult_mints_session_id_upfront() -> None:
    """A fresh consult pre-generates the session id (never parsed from output)."""
    import uuid as uuid_mod

    from deeptutor.services.subagent.kimi import KimiBackend

    backend = KimiBackend()

    captured: dict = {}

    def fake_build(question, *, session_id, fresh_session, config):
        captured["sid"] = session_id
        captured["fresh"] = fresh_session
        return [sys.executable, "-c", "pass"]  # exits 0 with no output

    backend._build_command = fake_build  # type: ignore[method-assign]

    async def on_event(event):
        pass

    result = await backend.consult("q", on_event=on_event)
    assert captured["fresh"] is True
    assert result.session_id == captured["sid"]
    assert uuid_mod.UUID(result.session_id)  # a well-formed UUID


@pytest.mark.asyncio
async def test_kimi_line_parsing_roles_parts_and_tools() -> None:
    from deeptutor.services.subagent.kimi import KimiBackend

    backend = KimiBackend()
    events = [
        # content as a plain string (single text part shorthand)
        {"role": "assistant", "content": "Working on it."},
        # content as a part array with thinking + a tool call
        {
            "role": "assistant",
            "content": [{"type": "think", "think": "planning"}],
            "tool_calls": [
                {
                    "type": "function",
                    "id": "t1",
                    "function": {"name": "shell", "arguments": '{"command": "ls -la"}'},
                }
            ],
        },
        {"role": "tool", "content": "<system>OK</system>", "tool_call_id": "t1"},
        {"role": "assistant", "content": [{"type": "text", "text": "The answer."}]},
        # role-less service lines
        {"id": "n1", "category": "task", "title": "background", "body": "done", "severity": "info"},
        {"content": "# plan", "file_path": "/tmp/plan.md"},
    ]
    result, emitted = await _drive(backend, events)

    kinds = [k for k, _ in emitted]
    assert kinds == ["text", "reasoning", "tool", "tool_result", "text", "log", "log"]
    assert ("tool", "shell(ls -la)") in emitted  # JSON-string arguments are decoded
    assert result.final_text == "The answer."  # the latest assistant text wins


@pytest.mark.asyncio
async def test_kimi_echoed_user_lines_are_dropped() -> None:
    from deeptutor.services.subagent.kimi import KimiBackend

    _, emitted = await _drive(KimiBackend(), [{"role": "user", "content": "echo"}])
    assert emitted == []


# ---- MiniMax Code (mcode): command building + stream-json parsing -------------


def test_mcode_command_build_permission_model_effort_and_session() -> None:
    from deeptutor.services.subagent.mcode import McodeBackend

    backend = McodeBackend()
    fresh = backend._build_command(
        "hi",
        session_id=None,
        config=BackendConfig(
            system_prompt="sp",
            model="minimax/MiniMax-M3.1-Flash",
            effort="low",
            auto_approve=True,
            forward_images=True,
        ),
        images=["/tmp/a.png"],
    )
    assert fresh[:4] == ["mcode", "exec", "--output-format", "stream-json"]
    assert "--session" not in fresh
    assert fresh[fresh.index("--permission") + 1] == "full"
    assert fresh[fresh.index("--model") + 1] == "minimax/MiniMax-M3.1-Flash"
    assert fresh[fresh.index("--effort") + 1] == "low"
    assert fresh[fresh.index("--append-system-prompt") + 1] == "sp"
    assert fresh[fresh.index("--file") + 1] == "/tmp/a.png"
    assert fresh[-1] == "hi"

    resumed = backend._build_command(
        "again",
        session_id="mvs_abc",
        config=BackendConfig(system_prompt="sp", auto_approve=False),
    )
    assert resumed[resumed.index("--session") + 1] == "mvs_abc"
    assert resumed[resumed.index("--permission") + 1] == "off"
    assert "--append-system-prompt" not in resumed
    assert resumed[-1] == "again"


@pytest.mark.asyncio
async def test_mcode_stream_json_session_text_reasoning_and_tools() -> None:
    from deeptutor.services.subagent.mcode import McodeBackend

    backend = McodeBackend()
    result = ConsultResult()
    emitted: list[tuple[str, str]] = []
    seen: set[str] = set()
    tools: set[str] = set()

    async def emit(kind, text, raw, meta=None):
        emitted.append((kind, text))

    events = [
        {
            "type": "exec.started",
            "sessionId": "mvs_1",
            "runId": "r1",
            "turnId": "t1",
        },
        {
            "type": "item.started",
            "sessionId": "mvs_1",
            "item": {
                "id": "msg-1",
                "type": "agent_message",
                "contentDelta": "Hel",
            },
        },
        {
            "type": "item.completed",
            "sessionId": "mvs_1",
            "item": {"id": "msg-1", "type": "agent_message", "content": "Hello"},
        },
        {
            "type": "item.completed",
            "sessionId": "mvs_1",
            "item": {"id": "think-1", "type": "reasoning", "content": "plan"},
        },
        {
            "type": "item.updated",
            "sessionId": "mvs_1",
            "item": {
                "id": "call-1",
                "type": "tool_call",
                "toolCall": {
                    "id": "call-1",
                    "name": "bash",
                    "input": {"command": "ls -la"},
                },
            },
        },
        {
            "type": "item.completed",
            "sessionId": "mvs_1",
            "item": {
                "id": "call-1",
                "type": "tool_call",
                "toolCall": {
                    "id": "call-1",
                    "name": "bash",
                    "input": {"command": "ls -la"},
                    "output": {"content": [{"type": "text", "text": "note.txt"}]},
                },
            },
        },
        {
            "type": "exec.completed",
            "sessionId": "mvs_1",
            "result": {
                "status": "succeeded",
                "output": "Hello",
            },
        },
    ]
    for event in events:
        await backend._handle_event(event, result, emit, seen, tools)

    assert result.session_id == "mvs_1"
    assert result.final_text == "Hello"
    assert ("text", "Hel") in emitted
    assert ("reasoning", "plan") in emitted
    assert ("tool", "bash(ls -la)") in emitted
    assert ("tool_result", "note.txt") in emitted
    # completed agent_message must not re-emit when deltas already streamed
    assert [t for k, t in emitted if k == "text"] == ["Hel"]


@pytest.mark.asyncio
async def test_mcode_exec_failure_status_marks_error() -> None:
    from deeptutor.services.subagent.mcode import McodeBackend

    backend = McodeBackend()
    result = ConsultResult()
    emitted: list[tuple[str, str]] = []

    async def emit(kind, text, raw, meta=None):
        emitted.append((kind, text))

    await backend._handle_event(
        {
            "type": "exec.completed",
            "sessionId": "mvs_2",
            "result": {"status": "limit_exceeded", "output": ""},
        },
        result,
        emit,
        set(),
        set(),
    )
    assert result.success is False
    assert any(k == "error" for k, _ in emitted)


# ---- opencode family: bus event mapping + prompt body -------------------------


async def _drive_opencode(events, *, auto_approve=True):
    from deeptutor.services.subagent.opencode_family import OpencodeBackend

    backend = OpencodeBackend()
    state: dict = {"parts": {}, "kinds": {}, "error": ""}
    emitted: list[tuple[str, str, dict]] = []

    async def emit(kind, text, raw, meta=None):
        emitted.append((kind, text, meta or {}))

    config = BackendConfig(auto_approve=auto_approve)
    for ev in events:
        await backend._handle_bus_event(ev, "ses_1", state, emit, None, config)
    return state, emitted


@pytest.mark.asyncio
async def test_opencode_deltas_type_out_and_updated_finalizes() -> None:
    events = [
        # the part is created empty, then token deltas grow it
        {
            "type": "message.part.updated",
            "properties": {"part": {"id": "p1", "sessionID": "ses_1", "type": "text", "text": ""}},
        },
        {
            "type": "message.part.delta",
            "properties": {
                "sessionID": "ses_1",
                "messageID": "m1",
                "partID": "p1",
                "field": "text",
                "delta": "Hel",
            },
        },
        {
            "type": "message.part.delta",
            "properties": {
                "sessionID": "ses_1",
                "messageID": "m1",
                "partID": "p1",
                "field": "text",
                "delta": "lo.",
            },
        },
        # the completed part carries the authoritative cumulative text
        {
            "type": "message.part.updated",
            "properties": {
                "part": {
                    "id": "p1",
                    "sessionID": "ses_1",
                    "type": "text",
                    "text": "Hello.",
                    "time": {"start": 1, "end": 2},
                },
            },
        },
    ]
    state, emitted = await _drive_opencode(events)
    texts = [(t, m.get("merge_id")) for k, t, m in emitted if k == "text"]
    assert texts == [("Hel", "txt:p1"), ("Hello.", "txt:p1"), ("Hello.", "txt:p1")]
    assert state["parts"]["p1"] == "Hello."


@pytest.mark.asyncio
async def test_opencode_reasoning_deltas_use_reasoning_channel() -> None:
    events = [
        {
            "type": "message.part.updated",
            "properties": {
                "part": {"id": "r1", "sessionID": "ses_1", "type": "reasoning", "text": ""}
            },
        },
        {
            "type": "message.part.delta",
            "properties": {
                "sessionID": "ses_1",
                "messageID": "m1",
                "partID": "r1",
                "field": "text",
                "delta": "hmm",
            },
        },
    ]
    _, emitted = await _drive_opencode(events)
    assert [(k, t, m.get("merge_id")) for k, t, m in emitted] == [("reasoning", "hmm", "rsn:r1")]


@pytest.mark.asyncio
async def test_opencode_tool_lifecycle_running_completed_error() -> None:
    def tool_event(status, **extra):
        return {
            "type": "message.part.updated",
            "properties": {
                "part": {
                    "id": "tp1",
                    "sessionID": "ses_1",
                    "type": "tool",
                    "callID": "c1",
                    "tool": "bash",
                    "state": {"status": status, **extra},
                }
            },
        }

    _, emitted = await _drive_opencode(
        [
            tool_event("pending", input={"command": "ls"}),
            tool_event("running", input={"command": "ls"}),
            tool_event("completed", input={"command": "ls"}, output="a.py", title="List files"),
            tool_event("error", input={"command": "rm"}, error="denied"),
        ]
    )
    assert [(k, t) for k, t, _ in emitted] == [
        ("tool", "bash(ls)"),  # pending is silent; running opens the row
        ("tool", "List files(ls)"),  # completion finalizes the same row (same merge id)
        ("tool_result", "a.py"),
        ("tool_result", "denied"),
    ]
    tool_merges = [m.get("merge_id") for k, _, m in emitted if k == "tool"]
    assert tool_merges == ["tool:tp1", "tool:tp1"]


@pytest.mark.asyncio
async def test_opencode_permission_asked_is_answered_and_logged() -> None:
    ask = {
        "type": "permission.asked",
        "properties": {"id": "perm1", "sessionID": "ses_1", "title": "Run bash"},
    }
    _, approved = await _drive_opencode([ask], auto_approve=True)
    assert approved[0][0] == "log" and "auto-approved" in approved[0][1]

    _, rejected = await _drive_opencode([ask], auto_approve=False)
    assert "rejected" in rejected[0][1]


@pytest.mark.asyncio
async def test_opencode_session_error_and_foreign_session_filtering() -> None:
    events = [
        # another session's traffic must not leak into this consult's trace
        {
            "type": "message.part.updated",
            "properties": {
                "part": {"id": "x", "sessionID": "ses_OTHER", "type": "text", "text": "hi"}
            },
        },
        {
            "type": "session.error",
            "properties": {
                "sessionID": "ses_1",
                "error": {"name": "ProviderError", "data": {"message": "boom"}},
            },
        },
    ]
    state, emitted = await _drive_opencode(events)
    assert [(k, t) for k, t, _ in emitted] == [("error", "boom")]
    assert state["error"] == "boom"


def test_opencode_prompt_body_model_variant_system_and_images(tmp_path) -> None:
    from deeptutor.services.subagent.opencode_family import OpencodeBackend

    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG fake")
    backend = OpencodeBackend()
    body = backend._prompt_body(
        "q",
        config=BackendConfig(model="anthropic/claude-x", effort="high", system_prompt="sys"),
        images=[str(img)],
        fresh_session=True,
    )
    assert body["model"] == {"providerID": "anthropic", "modelID": "claude-x"}
    assert body["variant"] == "high"
    assert body["system"] == "sys"
    assert body["parts"][0] == {"type": "text", "text": "q"}
    file_part = body["parts"][1]
    assert file_part["type"] == "file" and file_part["mime"] == "image/png"
    assert file_part["url"].startswith("data:image/png;base64,")

    resumed = backend._prompt_body(
        "q2", config=BackendConfig(system_prompt="sys"), images=None, fresh_session=False
    )
    assert "system" not in resumed and "model" not in resumed


def test_opencode_final_text_skips_synthetic_parts() -> None:
    from deeptutor.services.subagent.opencode_family import _text_from_parts

    parts = [
        {"type": "text", "text": "real answer"},
        {"type": "text", "text": "injected", "synthetic": True},
        {"type": "tool", "text": "not text"},
    ]
    assert _text_from_parts(parts) == "real answer"


# ---- opencode family: managed server registry ---------------------------------


class _FakeServerProc:
    def __init__(self):
        self.pid = 12345
        self.returncode: int | None = None
        self.terminated = False
        self.waited = False

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.returncode = -9

    async def wait(self):
        self.waited = True
        return self.returncode


@pytest.fixture
def mock_opencode_server(monkeypatch):
    from deeptutor.services.subagent import opencode_server as srv

    proc = _FakeServerProc()
    async_client = httpx.AsyncClient

    async def spawn(*args, **kwargs):
        return proc

    def install(handler):
        def make_client(**kwargs):
            return async_client(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(srv.asyncio, "create_subprocess_exec", spawn)
        monkeypatch.setattr(srv, "_servers", {})
        monkeypatch.setattr(httpx, "AsyncClient", make_client)
        return proc

    return install


_OPENCODE_DOC = {"openapi": "3.1.1", "paths": {"/session": {"post": {}}}}


@pytest.mark.asyncio
async def test_mimo_creates_session_with_control_only_openapi_doc(mock_opencode_server) -> None:
    from deeptutor.services.subagent import opencode_server as srv
    from deeptutor.services.subagent.opencode_family import MimoBackend

    requests = []

    def respond(request):
        route = (request.method, request.url.path)
        requests.append(route)
        if route == ("GET", "/doc"):
            return httpx.Response(200, json={"openapi": "3.1.1", "paths": {"/log": {"post": {}}}})
        if route == ("POST", "/session"):
            return httpx.Response(200, json={"id": "mimo-session"})
        if route == ("GET", "/event"):
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"})
        if route == ("POST", "/session/mimo-session/message"):
            return httpx.Response(200, json={"parts": [{"type": "text", "text": "answer"}]})
        pytest.fail(f"Unexpected MiMo request: {route}")

    async def on_event(event):
        pass

    proc = mock_opencode_server(respond)
    try:
        result = await MimoBackend().consult("question", on_event=on_event)
        assert result.success, result.error
        assert result.session_id == "mimo-session"
        assert result.final_text == "answer"
        assert requests == [
            ("GET", "/doc"),
            ("POST", "/session"),
            ("GET", "/event"),
            ("POST", "/session/mimo-session/message"),
        ]
        assert not proc.terminated
    finally:
        await srv.shutdown_servers()


@pytest.mark.asyncio
async def test_opencode_readiness_retries_until_session_api_is_ready(
    mock_opencode_server, monkeypatch
) -> None:
    from deeptutor.services.subagent import opencode_server as srv

    probes = 0

    def respond(request):
        nonlocal probes
        assert request.url.path == "/doc"
        probes += 1
        if probes == 1:
            raise httpx.ConnectError("connection refused", request=request)
        if probes == 2:
            return httpx.Response(503, headers={"Content-Type": "text/html"})
        return httpx.Response(200, json=_OPENCODE_DOC)

    proc = mock_opencode_server(respond)
    monkeypatch.setattr(srv, "_READY_POLL_SECONDS", 0)
    try:
        handle = await srv.acquire_server("opencode", cwd="", env_prefix="OPENCODE", username="u")
        assert handle.process is proc
        assert handle.alive
        assert probes == 3
    finally:
        await srv.shutdown_servers()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("document", "reason"),
    [
        (httpx.Response(200, headers={"Content-Type": "text/html"}, text="<html>"), "Web UI"),
        (httpx.Response(200, json={"version": "2.4.4"}), "OpenAPI"),
        (httpx.Response(200, json={"openapi": "3.1.1", "paths": {}}), "POST /session"),
        (
            httpx.Response(200, headers={"Content-Type": "application/json"}, text="{"),
            "OpenAPI",
        ),
        (httpx.Response(401, json=_OPENCODE_DOC), "401"),
    ],
)
async def test_opencode_rejects_invalid_doc_and_reaps_the_child(
    mock_opencode_server, document, reason
) -> None:
    from deeptutor.services.subagent import opencode_server as srv
    from deeptutor.services.subagent.opencode_family import OpencodeBackend

    requests = []
    events = []

    def respond(request):
        requests.append((request.method, request.url.path))
        return document

    async def on_event(event):
        events.append(event)

    proc = mock_opencode_server(respond)
    try:
        result = await OpencodeBackend().consult("question", on_event=on_event)
        assert not result.success
        assert reason in result.error
        assert events[0].text == result.error
        if reason == "Web UI":
            assert "OpenCode 2.x" in result.error
            assert "OpenCode 1.x executable" in result.error
            assert "可执行文件" in result.error
        assert requests == [("GET", "/doc")]
        assert proc.terminated and proc.waited
        assert not srv._servers
    finally:
        await srv.shutdown_servers()


@pytest.mark.asyncio
async def test_opencode_session_405_explains_how_to_switch_versions(mock_opencode_server) -> None:
    from deeptutor.services.subagent import opencode_server as srv
    from deeptutor.services.subagent.opencode_family import OpencodeBackend

    requests = []
    events = []

    def respond(request):
        requests.append((request.method, request.url.path))
        if request.url.path == "/doc":
            return httpx.Response(200, json=_OPENCODE_DOC)
        return httpx.Response(405)

    async def on_event(event):
        events.append(event)

    mock_opencode_server(respond)
    try:
        result = await OpencodeBackend().consult("question", on_event=on_event)
        assert not result.success
        assert "POST /session returned HTTP 405" in result.error
        assert "OpenCode 2.x" in result.error
        assert "OpenCode 1.x executable" in result.error
        assert "可执行文件" in result.error
        assert events[0].text == result.error
        assert requests == [("GET", "/doc"), ("POST", "/session")]
    finally:
        await srv.shutdown_servers()


def test_server_registry_reaps_idle_and_dead_handles() -> None:
    from deeptutor.services.subagent import opencode_server as srv

    fresh_proc, stale_proc, dead_proc = _FakeServerProc(), _FakeServerProc(), _FakeServerProc()
    dead_proc.returncode = 1
    fresh = srv.ServerHandle(base_url="http://x", username="u", password="p", process=fresh_proc)
    stale = srv.ServerHandle(base_url="http://y", username="u", password="p", process=stale_proc)
    stale.last_used -= srv._IDLE_TTL_SECONDS + 1
    dead = srv.ServerHandle(base_url="http://z", username="u", password="p", process=dead_proc)

    srv._servers.clear()
    srv._servers[("cli", "a")] = fresh
    srv._servers[("cli", "b")] = stale
    srv._servers[("cli", "c")] = dead
    try:
        srv._reap_stale()
        assert set(srv._servers) == {("cli", "a")}
        assert stale_proc.terminated is True
        assert fresh_proc.terminated is False
    finally:
        srv._servers.clear()


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "win32", reason="Windows command-file shim")
async def test_opencode_reaps_windows_shim_and_child(mock_opencode_server, monkeypatch) -> None:
    from deeptutor.services.subagent import opencode_server as srv

    proc = mock_opencode_server(
        lambda request: httpx.Response(200, headers={"Content-Type": "text/html"})
    )
    killed = []

    def kill_tree(pid):
        killed.append(pid)
        proc.kill()

    monkeypatch.setattr(srv, "resolve_cli_command", lambda *args, **kwargs: ["opencode.CMD"])
    monkeypatch.setattr(srv, "kill_process_tree", kill_tree)
    with pytest.raises(srv.IncompatibleSessionAPI, match="Web UI"):
        await srv.acquire_server("opencode", cwd="", env_prefix="OPENCODE", username="u")
    assert killed == [proc.pid]
    assert proc.waited
    assert not srv._servers


def test_server_cleanup_skips_windows_shim_that_already_exited(monkeypatch) -> None:
    from deeptutor.services.subagent import opencode_server as srv

    proc = _FakeServerProc()
    proc.returncode = 1
    handle = srv.ServerHandle(
        base_url="http://x", username="u", password="p", process=proc, windows_shim=True
    )

    def kill_tree(pid):
        pytest.fail(f"Attempted to kill process tree for exited shim {pid}")

    monkeypatch.setattr(srv, "kill_process_tree", kill_tree)
    srv._terminate_sync(handle)
    assert not proc.terminated
    assert proc.returncode == 1


def test_server_cleanup_falls_back_to_terminating_shim_on_tree_failure(monkeypatch, caplog) -> None:
    from deeptutor.services.subagent import opencode_server as srv

    proc = _FakeServerProc()
    handle = srv.ServerHandle(
        base_url="http://x", username="u", password="p", process=proc, windows_shim=True
    )

    def kill_tree(pid):
        assert pid == proc.pid
        raise OSError("taskkill failed")

    monkeypatch.setattr(srv, "kill_process_tree", kill_tree)
    srv._terminate_sync(handle)
    assert proc.terminated
    assert "Could not terminate the server process tree" in caplog.text


@pytest.mark.asyncio
async def test_server_registry_shutdown_terminates_everything() -> None:
    from deeptutor.services.subagent import opencode_server as srv

    proc = _FakeServerProc()
    srv._servers.clear()
    srv._servers[("cli", "a")] = srv.ServerHandle(
        base_url="http://x", username="u", password="p", process=proc
    )
    await srv.shutdown_servers()
    assert srv._servers == {}
    assert proc.terminated is True


@pytest.mark.asyncio
async def test_native_partner_consult_stop_and_parent_cancellation(monkeypatch):
    import asyncio

    from deeptutor.services.subagent.partner import PartnerBackend

    manager = _FakePartnerManager()
    entered = asyncio.Event()

    async def slow(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    manager.send_message = slow
    _patch_manager(monkeypatch, manager)

    async def on_event(event):
        pass

    task = asyncio.create_task(
        PartnerBackend().consult("question", partner_id="paul", on_event=on_event)
    )
    await entered.wait()
    # Native Stop cancels the same turn the consultation is awaiting.
    manager.live.task.cancel()
    result = await asyncio.wait_for(task, 1)
    assert not result.success
    assert "stopped" in result.error.lower()
    assert not manager.live.subscribers

    entered.clear()
    task = asyncio.create_task(
        PartnerBackend().consult("again", partner_id="paul", on_event=on_event)
    )
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert manager.live.task.cancelled()
    assert not manager.live.subscribers
