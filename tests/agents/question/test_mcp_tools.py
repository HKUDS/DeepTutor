"""MCP and deferred provider-tool support in QuestionPipeline (issue #3307).

Verifies that the quiz pipeline shares the chat loop's provider-tool contract:

* ``build_tool_view`` resolves deployment MCP servers, per-user self-configured
  servers, workspace MCP selection, per-user grants, and partner filters.
* Authorized provider tools are surfaced through ``## Extended Tools`` +
  ``load_tools`` progressive disclosure in both Explore and Quiz phases, and
  already-loaded tools carry forward across phases and turns without reloading.
* Unauthorized tools are hidden from discovery and refused at dispatch time by
  ``ScopedToolRegistry``.
* PageIndex SDK overlays coexist with MCP without duplicate schemas or
  spurious ``load_tools`` mounting.
* Per-question ``quiz_step`` system prompts remain byte-identical across
  questions even when an earlier question loads additional MCP tools.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from deeptutor.agents.question.pipeline import QuestionPipeline, QuizTemplate, _ExploreLoopHost
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from deeptutor.runtime.registry.scoped_registry import ScopedToolRegistry
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.workspace.resources import (
    WorkspaceResources,
    turn_resource_selection,
)
from deeptutor.services.workspace.resources import (
    current_resources as _REAL_CURRENT_RESOURCES,
)
from deeptutor.tools.builtin import LoadToolsTool


class _FakeMCPTool(BaseTool):
    """Minimal deferred MCP tool adapter that records every invocation."""

    deferred = True
    provider_kind = "mcp"

    def __init__(
        self,
        *,
        server: str,
        tool_name: str,
        description: str = "",
        owner: str = "_shared",
        reply_prefix: str = "NOTE",
    ) -> None:
        self.provider_id = server
        self.server_name = server
        self.owner = owner
        self._name = f"mcp_{server}_{tool_name}"
        self._description = description or f"Tool {tool_name} on {server}"
        self._reply_prefix = reply_prefix
        self.calls: list[dict[str, Any]] = []

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self._name,
            description=f"[{self.provider_id}] {self._description}",
            parameters=[
                ToolParameter(
                    name="path",
                    type="string",
                    description="Note path or query",
                    required=False,
                )
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        kwargs.pop("event_sink", None)
        self.calls.append(dict(kwargs))
        target = kwargs.get("path", "")
        return ToolResult(
            content=f"{self._reply_prefix}({self._name}): {target or 'default'}",
            metadata={"mcp_server": self.provider_id, "mcp_tool": self._name},
        )


class _FakePageIndexTool(BaseTool):
    deferred = True
    provider_kind = "pageindex"

    def __init__(self, name: str = "pageindex_cloud_get_page_content") -> None:
        self.provider_id = "pageindex"
        self._name = name
        self.calls: list[dict[str, Any]] = []

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self._name,
            description="[PageIndex Cloud: demo] Read a document page",
            raw_parameters={"type": "object", "properties": {"page": {"type": "integer"}}},
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        kwargs.pop("event_sink", None)
        self.calls.append(dict(kwargs))
        return ToolResult(content='{"doc_name": "notes.pdf", "content": []}')


class _FakeMCPManager:
    def __init__(self, owned: dict[str, list[BaseTool]] | None = None) -> None:
        self.started = 0
        self.owned: dict[str, list[BaseTool]] = owned or {}
        self.scope_calls: list[str] = []

    async def ensure_started(self) -> None:
        self.started += 1

    async def ensure_scope(self, owner_id: str) -> list[BaseTool]:
        self.scope_calls.append(owner_id)
        return list(self.owned.get(owner_id, ()))


def _make_registry(*extra_tools: BaseTool) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(LoadToolsTool())
    for tool in extra_tools:
        reg.register(tool)
    return reg


@pytest.fixture(autouse=True)
def _isolate_question_mcp_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Keep tests isolated from real LLM config, MCP processes, and disk state."""
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.get_llm_config",
        lambda: LLMConfig(binding="openai", model="gpt-4o-mini", api_key="test-key"),
    )
    persisted: dict[str, set[str]] = {}
    manager = _FakeMCPManager()
    monkeypatch.setattr("deeptutor.services.mcp.get_mcp_manager", lambda: manager)
    monkeypatch.setattr(
        "deeptutor.services.mcp.load_loaded_tools",
        lambda session_id: set(persisted.get(session_id, set())),
    )
    monkeypatch.setattr(
        "deeptutor.runtime.registry.deferred_tools._recorded_proxied_tools",
        lambda _session_id: set(),
    )
    monkeypatch.setattr(
        "deeptutor.services.mcp.session_state.record_loaded_tools",
        lambda session_id, names, **_kwargs: persisted.__setitem__(session_id, set(names)),
    )
    monkeypatch.setattr("deeptutor.multi_user.tool_access.allowed_mcp_tools", lambda: None)
    monkeypatch.setattr("deeptutor.multi_user.paths.current_owner_id", lambda: "admin")
    monkeypatch.setattr(
        "deeptutor.services.workspace.resources.current_resources",
        lambda: WorkspaceResources(),
    )
    # Keep CLI app discovery deterministic so local machine installs don't leak in.
    monkeypatch.setattr("deeptutor.runtime.providers.view._cli_app_tools", lambda _scope: [])
    return {"manager": manager, "persisted": persisted}


def _delta(
    content: str | None = None,
    tool_calls: list[Any] | None = None,
    finish_reason: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content=content, tool_calls=tool_calls),
                finish_reason=finish_reason,
            )
        ],
        usage=None,
    )


def _tc(call_id: str, name: str, arguments: dict[str, Any], index: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        index=index,
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


class _ScriptedClient:
    """Fake OpenAI client that records every request and replays scripted streams."""

    def __init__(self, responses: list[list[SimpleNamespace]]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        parent = self

        class _Completions:
            async def create(self, **kwargs: Any):
                # Snapshot tools[] at call time because load_tools mutates the list later.
                snapshot = dict(kwargs)
                if isinstance(kwargs.get("tools"), list):
                    snapshot["tools"] = [dict(t) for t in kwargs["tools"]]
                if isinstance(kwargs.get("messages"), list):
                    snapshot["messages"] = [dict(m) for m in kwargs["messages"]]
                parent.calls.append(snapshot)
                chunks = parent._responses.pop(0)

                async def _stream():
                    for chunk in chunks:
                        yield chunk

                return _stream()

        self.chat = SimpleNamespace(completions=_Completions())


def _tool_names(call: dict[str, Any]) -> list[str]:
    return [
        t["function"]["name"]
        for t in (call.get("tools") or [])
        if isinstance(t, dict) and isinstance(t.get("function"), dict)
    ]


# ---------------------------------------------------------------------------
# End-to-end flow: Explore -> load_tools -> MCP call -> Plan -> Quiz Q1/Q2
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_question_pipeline_discovers_loads_and_executes_mcp_across_phases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full pipeline run exercising progressive disclosure across Explore and Quiz.

    1. Explore iter 1 sees ``load_tools`` + ``## Extended Tools`` manifest (not
       the raw MCP tool schema yet) and calls ``load_tools``.
    2. Explore iter 2 receives the newly loaded MCP schema live in ``tools[]``
       and calls ``mcp_obsidian_read_note``. The summarizer skips ``load_tools``
       but summarizes the actual Obsidian note content.
    3. Plan sees the Obsidian note content in ``exploration_trace``.
    4. Quiz Q1 starts with ``mcp_obsidian_read_note`` already attached, loads
       ``mcp_obsidian_list_notes`` mid-loop, and invokes it on the next round.
    5. Quiz Q2 inherits both loaded MCP schemas and keeps the exact same
       byte-for-byte ``quiz_step`` system prompt as Q1 (prompt-cache stability).
    """
    read_note = _FakeMCPTool(
        server="obsidian",
        tool_name="read_note",
        description="Read a markdown note from Obsidian",
        reply_prefix="OBSIDIAN_NOTE",
    )
    list_notes = _FakeMCPTool(
        server="obsidian",
        tool_name="list_notes",
        description="List notes in Obsidian vault",
        reply_prefix="OBSIDIAN_LIST",
    )

    plan_json = json.dumps(
        {
            "analysis": "Ground both questions in the learner's Obsidian linear algebra notes.",
            "templates": [
                {
                    "question_id": "q_1",
                    "topic": "Spectral theorem from Obsidian notes",
                    "question_type": "short_answer",
                    "difficulty": "medium",
                },
                {
                    "question_id": "q_2",
                    "topic": "Orthogonal eigenvectors",
                    "question_type": "concept",
                    "difficulty": "easy",
                },
            ],
        }
    )
    q1_json = json.dumps(
        {
            "question_type": "short_answer",
            "question": "State the spectral theorem as written in your Obsidian note.",
            "correct_answer": "Every real symmetric matrix is orthogonally diagonalizable.",
            "explanation": "Derived directly from obsidian/linalg.md.",
        }
    )
    q2_json = json.dumps(
        {
            "question_type": "concept",
            "question": "Distinct eigenvalues of a symmetric matrix have orthogonal eigenvectors.",
            "correct_answer": "true",
            "explanation": "Standard corollary from the Obsidian notes.",
        }
    )

    client = _ScriptedClient(
        [
            # Call 0: Explore iter 1 -> load_tools(["mcp_obsidian_read_note"])
            [
                _delta("``TOOL``\nLoading Obsidian note reader."),
                _delta(
                    None,
                    [_tc("c1", "load_tools", {"names": ["mcp_obsidian_read_note"]})],
                    finish_reason="tool_calls",
                ),
            ],
            # Call 1: Explore iter 2 -> mcp_obsidian_read_note(path="linalg.md")
            [
                _delta("``TOOL``\nReading linalg.md from Obsidian."),
                _delta(
                    None,
                    [_tc("c2", "mcp_obsidian_read_note", {"path": "linalg.md"})],
                    finish_reason="tool_calls",
                ),
            ],
            # Call 2: Tool summarizer for mcp_obsidian_read_note (load_tools skipped!)
            [_delta("Summary: Obsidian note linalg.md covers the Spectral Theorem.")],
            # Call 3: Explore iter 3 -> FINISH preface
            [_delta("``FINISH``\nI read your Obsidian note on linalg.md. Generating 2 questions.")],
            # Call 4: Plan
            [_delta(f"``PLAN``\n{plan_json}")],
            # Call 5: Quiz Q1 iter 1 -> load_tools(["mcp_obsidian_list_notes"])
            [
                _delta("``TOOL``\nChecking sibling vault notes."),
                _delta(
                    None,
                    [_tc("c3", "load_tools", {"names": ["mcp_obsidian_list_notes"]})],
                    finish_reason="tool_calls",
                ),
            ],
            # Call 6: Quiz Q1 iter 2 -> mcp_obsidian_list_notes(path="math/")
            [
                _delta("``TOOL``\nListing math folder."),
                _delta(
                    None,
                    [_tc("c4", "mcp_obsidian_list_notes", {"path": "math/"})],
                    finish_reason="tool_calls",
                ),
            ],
            # Call 7: Quiz Q1 iter 3 -> FINISH Q1 JSON
            [_delta(f"``FINISH``\n{q1_json}")],
            # Call 8: Quiz Q2 iter 1 -> FINISH Q2 JSON
            [_delta(f"``FINISH``\n{q2_json}")],
        ]
    )

    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(read_note, list_notes)
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.build_openai_client", lambda _cfg: client
    )

    context = UnifiedContext(
        session_id="quiz-mcp-e2e",
        user_message="Quiz me on my Obsidian linear algebra notes",
        language="en",
    )
    stream = StreamBus()
    result = await pipeline.run(
        context=context,
        user_message=context.user_message,
        num_questions=2,
        stream=stream,
    )

    assert result["summary"]["success"] is True
    assert result["summary"]["completed"] == 2
    assert len(client.calls) == 9

    # Explore iter 1: load_tools mounted, Extended Tools manifest present, MCP schema not yet loaded
    explore_1 = client.calls[0]
    assert "load_tools" in _tool_names(explore_1)
    assert "mcp_obsidian_read_note" not in _tool_names(explore_1)
    assert "## Extended Tools" in explore_1["messages"][0]["content"]
    assert "mcp_obsidian_read_note" in explore_1["messages"][0]["content"]

    # Explore iter 2: mcp_obsidian_read_note is now live in tools[]
    explore_2 = client.calls[1]
    assert "mcp_obsidian_read_note" in _tool_names(explore_2)
    assert read_note.calls == [{"path": "linalg.md"}]

    # Call 2 was the summarizer on the Obsidian note (not on load_tools)
    summarizer_call = client.calls[2]
    assert (
        "OBSIDIAN_NOTE(mcp_obsidian_read_note): linalg.md"
        in summarizer_call["messages"][1]["content"]
    )

    # Plan received the summarized Obsidian note in its exploration trace
    plan_call = client.calls[4]
    assert "Spectral Theorem" in plan_call["messages"][1]["content"]

    # Quiz Q1 iter 1 already has mcp_obsidian_read_note pre-attached (loaded in Explore)
    q1_iter1 = client.calls[5]
    assert "mcp_obsidian_read_note" in _tool_names(q1_iter1)
    assert "mcp_obsidian_list_notes" not in _tool_names(q1_iter1)
    assert "## Extended Tools" in q1_iter1["messages"][0]["content"]

    # Quiz Q1 iter 2 sees mcp_obsidian_list_notes immediately after load_tools
    q1_iter2 = client.calls[6]
    assert "mcp_obsidian_list_notes" in _tool_names(q1_iter2)
    assert list_notes.calls == [{"path": "math/"}]

    # Quiz Q2 starts with both MCP tools in the exact order Q1 ended with AND
    # keeps the exact same system prompt as Q1 (prompt-cache stability).
    q2_iter1 = client.calls[8]
    assert "mcp_obsidian_read_note" in _tool_names(q2_iter1)
    assert "mcp_obsidian_list_notes" in _tool_names(q2_iter1)
    assert _tool_names(q2_iter1) == _tool_names(q1_iter2)
    assert q2_iter1["messages"][0]["content"] == q1_iter1["messages"][0]["content"]


@pytest.mark.asyncio
async def test_chinese_manifest_and_localized_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    read_note = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="zh")
    pipeline.registry = _make_registry(read_note)

    ctx = UnifiedContext(session_id="zh-1", user_message="根据我的笔记出题", language="zh")
    await pipeline._prepare_deferred_tools(ctx)
    manifest = pipeline._deferred_tools_manifest(ctx)
    assert "## 扩展工具" in manifest
    assert "MCP 服务器：obsidian" in manifest

    # Now deny via empty grant and verify localized refusal message.
    monkeypatch.setattr("deeptutor.multi_user.tool_access.allowed_mcp_tools", lambda: set())
    await pipeline._prepare_deferred_tools(ctx)
    refusal = await pipeline.tool_lookup.execute("mcp_obsidian_read_note", path="x.md")
    assert refusal.success is False
    assert "不可用" in refusal.content
    assert read_note.calls == []


# ---------------------------------------------------------------------------
# Authorization, grants, self-configured servers, workspace & partner filters
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ungranted_non_admin_fails_closed_at_discovery_and_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("deeptutor.multi_user.tool_access.allowed_mcp_tools", lambda: set())
    obsidian = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obsidian)

    ctx = UnifiedContext(session_id="s-deny", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    assert pipeline._deferred_loader is None
    assert "load_tools" not in pipeline._resolved_tools(ctx)
    assert pipeline._deferred_tools_manifest(ctx) == ""
    assert isinstance(pipeline.tool_lookup, ScopedToolRegistry)

    # Even if a model hallucinates the MCP tool name, dispatch refuses it.
    host = _ExploreLoopHost(pipeline=pipeline, stream=StreamBus(), context=ctx, client=None)
    pipeline.tool_summarizer_enabled = False
    outcome = await host.dispatch_tools(
        iteration=0,
        tool_calls=[
            {"id": "hallucinated", "name": "mcp_obsidian_read_note", "arguments": '{"path": "a"}'}
        ],
    )
    assert obsidian.calls == []
    assert "not available" in outcome.tool_messages[0]["content"].lower()


@pytest.mark.asyncio
async def test_partial_user_grant_scopes_manifest_loader_and_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "deeptutor.multi_user.tool_access.allowed_mcp_tools",
        lambda: {"mcp_obsidian_read_note"},
    )
    allowed_tool = _FakeMCPTool(server="obsidian", tool_name="read_note")
    denied_tool = _FakeMCPTool(server="obsidian", tool_name="delete_note")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(allowed_tool, denied_tool)

    ctx = UnifiedContext(session_id="s-partial", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    manifest = pipeline._deferred_tools_manifest(ctx)
    assert "mcp_obsidian_read_note" in manifest
    assert "mcp_obsidian_delete_note" not in manifest
    assert "load_tools" in pipeline._resolved_tools(ctx)

    schemas = pipeline._build_llm_tool_schemas(ctx)
    assert pipeline._deferred_loader is not None
    outcome = pipeline._deferred_loader.load(["mcp_obsidian_read_note", "mcp_obsidian_delete_note"])
    assert outcome["loaded"] == ["mcp_obsidian_read_note"]
    assert outcome["unknown"] == ["mcp_obsidian_delete_note"]
    assert "mcp_obsidian_read_note" in [s["function"]["name"] for s in schemas]
    assert "mcp_obsidian_delete_note" not in [s["function"]["name"] for s in schemas]

    assert (await pipeline.tool_lookup.execute("mcp_obsidian_read_note", path="a.md")).success
    assert not (await pipeline.tool_lookup.execute("mcp_obsidian_delete_note", path="a.md")).success
    assert denied_tool.calls == []


@pytest.mark.asyncio
async def test_user_owned_mcp_server_works_without_admin_grant_and_stays_in_overlay(
    monkeypatch: pytest.MonkeyPatch,
    _isolate_question_mcp_env: dict[str, Any],
) -> None:
    monkeypatch.setattr("deeptutor.multi_user.tool_access.allowed_mcp_tools", lambda: set())
    monkeypatch.setattr("deeptutor.multi_user.paths.current_owner_id", lambda: "u_alice")

    shared = _FakeMCPTool(server="shared_srv", tool_name="search")
    owned = _FakeMCPTool(server="personal_obsidian", tool_name="read_note", owner="u_alice")
    _isolate_question_mcp_env["manager"].owned["u_alice"] = [owned]

    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(shared)

    ctx = UnifiedContext(session_id="s-owned", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    manifest = pipeline._deferred_tools_manifest(ctx)
    assert "mcp_personal_obsidian_read_note" in manifest
    assert "mcp_shared_srv_search" not in manifest
    # Owner-scoped tools stay in the per-turn overlay, never polluting the process registry.
    assert pipeline.tool_lookup.get("mcp_personal_obsidian_read_note") is owned
    assert pipeline.registry.get("mcp_personal_obsidian_read_note") is None
    assert (await pipeline.tool_lookup.execute("mcp_personal_obsidian_read_note")).success is True
    assert (await pipeline.tool_lookup.execute("mcp_shared_srv_search")).success is False


@pytest.mark.asyncio
async def test_workspace_mcp_selection_narrows_and_disables_mcp(
    monkeypatch: pytest.MonkeyPatch,
    _isolate_question_mcp_env: dict[str, Any],
) -> None:
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    other = _FakeMCPTool(server="github", tool_name="search")
    _isolate_question_mcp_env["persisted"]["s-ws"] = {
        "mcp_obsidian_read_note",
        "mcp_github_search",
    }

    # Only deployment:obsidian selected for this workspace -> github is blocked even though cached.
    monkeypatch.setattr(
        "deeptutor.services.workspace.resources.current_resources",
        lambda: WorkspaceResources(mcp=["deployment:obsidian"]),
    )
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs, other)
    ctx = UnifiedContext(session_id="s-ws", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    schemas = pipeline._build_llm_tool_schemas(ctx)
    names = [s["function"]["name"] for s in schemas]
    assert "mcp_obsidian_read_note" in names
    assert "mcp_github_search" not in names
    assert not (await pipeline.tool_lookup.execute("mcp_github_search")).success

    # Empty workspace MCP list disables MCP completely.
    monkeypatch.setattr(
        "deeptutor.services.workspace.resources.current_resources",
        lambda: WorkspaceResources(mcp=[]),
    )
    pipeline2 = QuestionPipeline(language="en")
    pipeline2.registry = _make_registry(obs, other)
    await pipeline2._prepare_deferred_tools(ctx)
    assert pipeline2._deferred_loader is None
    assert "load_tools" not in pipeline2._resolved_tools(ctx)
    assert pipeline2._deferred_tools_manifest(ctx) == ""
    assert not (await pipeline2.tool_lookup.execute("mcp_obsidian_read_note")).success


@pytest.mark.asyncio
async def test_partner_turn_uses_mcp_tools_filter_and_excludes_owner_servers(
    monkeypatch: pytest.MonkeyPatch,
    _isolate_question_mcp_env: dict[str, Any],
) -> None:
    monkeypatch.setattr("deeptutor.multi_user.tool_access.allowed_mcp_tools", lambda: set())
    monkeypatch.setattr("deeptutor.multi_user.paths.current_owner_id", lambda: "owner")

    shared_ok = _FakeMCPTool(server="obsidian", tool_name="read_note")
    shared_blocked = _FakeMCPTool(server="obsidian", tool_name="write_note")
    personal = _FakeMCPTool(server="private", tool_name="secret", owner="owner")
    _isolate_question_mcp_env["manager"].owned["owner"] = [personal]

    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(shared_ok, shared_blocked)
    ctx = UnifiedContext(
        session_id="s-partner",
        user_message="quiz me",
        metadata={"source": "partner", "mcp_tools_filter": ["mcp_obsidian_read_note"]},
    )
    await pipeline._prepare_deferred_tools(ctx)

    manifest = pipeline._deferred_tools_manifest(ctx)
    assert "mcp_obsidian_read_note" in manifest
    assert "mcp_obsidian_write_note" not in manifest
    assert "mcp_private_secret" not in manifest
    assert _isolate_question_mcp_env["manager"].scope_calls == []


@pytest.mark.asyncio
async def test_allowed_builtin_tools_without_load_tools_suppresses_manifest_and_loader_tool() -> (
    None
):
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs)
    ctx = UnifiedContext(
        session_id="s-no-load",
        user_message="quiz me",
        allowed_builtin_tools=[],
    )
    await pipeline._prepare_deferred_tools(ctx)

    assert "load_tools" not in pipeline._resolved_tools(ctx)
    assert pipeline._deferred_tools_manifest(ctx) == ""


@pytest.mark.asyncio
async def test_preloaded_session_mcp_tools_are_immediately_callable_without_reloading(
    _isolate_question_mcp_env: dict[str, Any],
) -> None:
    """An MCP tool loaded in an earlier chat turn of the same session is already
    attached in ``tools[]`` on the first quiz iteration."""
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    _isolate_question_mcp_env["persisted"]["s-shared-session"] = {"mcp_obsidian_read_note"}

    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs)
    ctx = UnifiedContext(session_id="s-shared-session", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    schemas = pipeline._build_llm_tool_schemas(ctx)
    names = [s["function"]["name"] for s in schemas]
    assert "load_tools" in names
    assert "mcp_obsidian_read_note" in names
    assert (await pipeline.tool_lookup.execute("mcp_obsidian_read_note", path="ch1.md")).success
    assert obs.calls == [{"path": "ch1.md"}]


@pytest.mark.asyncio
async def test_requesting_mcp_name_in_enabled_tools_cannot_bypass_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Passing an MCP tool name in ``enabled_tools`` must never bypass grants."""
    monkeypatch.setattr("deeptutor.multi_user.tool_access.allowed_mcp_tools", lambda: set())
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="en", enabled_tools=["mcp_obsidian_read_note"])
    pipeline.registry = _make_registry(obs)

    ctx = UnifiedContext(
        session_id="s-bypass",
        user_message="quiz me",
        enabled_tools=["mcp_obsidian_read_note"],
    )
    await pipeline._prepare_deferred_tools(ctx)

    assert "mcp_obsidian_read_note" not in pipeline._resolved_tools(ctx)
    assert "load_tools" not in pipeline._resolved_tools(ctx)
    assert "mcp_obsidian_read_note" not in [
        s["function"]["name"] for s in pipeline._build_llm_tool_schemas(ctx)
    ]
    assert not (await pipeline.tool_lookup.execute("mcp_obsidian_read_note")).success
    assert obs.calls == []


@pytest.mark.asyncio
async def test_turn_resource_selection_contextvar_narrows_quiz_mcp_surface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercises the real ``turn_resource_selection`` ContextVar used by the turn executor."""
    # Restore the real current_resources() (with no workspace scope active it reads _turn_selection).
    monkeypatch.setattr(
        "deeptutor.services.workspace.resources.current_resources", _REAL_CURRENT_RESOURCES
    )
    monkeypatch.setattr("deeptutor.services.workspace.context.get_workspace_scope", lambda: None)

    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    gh = _FakeMCPTool(server="github", tool_name="search")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs, gh)
    ctx = UnifiedContext(session_id="s-turn-sel", user_message="quiz me")

    with turn_resource_selection(mcp=["deployment:obsidian"]):
        await pipeline._prepare_deferred_tools(ctx)

    manifest = pipeline._deferred_tools_manifest(ctx)
    assert "mcp_obsidian_read_note" in manifest
    assert "mcp_github_search" not in manifest
    assert (await pipeline.tool_lookup.execute("mcp_obsidian_read_note")).success is True
    assert (await pipeline.tool_lookup.execute("mcp_github_search")).success is False


@pytest.mark.asyncio
async def test_tool_scope_exception_fails_closed_while_keeping_pageindex_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Defense-in-depth: even if ``_tool_scope`` itself fails, MCP stays closed."""
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pi_tool = _FakePageIndexTool()
    pipeline = QuestionPipeline(language="en", kb_name="pi-kb")
    pipeline.registry = _make_registry(obs)
    pipeline._pageindex_tool_context = {
        "pi-kb": SimpleNamespace(
            provider="pageindex",
            registry=ScopedToolRegistry(base=pipeline.registry, overlay=[pi_tool]),
            tools=(pi_tool,),
            instructions="",
            documents={},
        )
    }
    monkeypatch.setattr(
        pipeline,
        "_tool_scope",
        lambda _ctx: (_ for _ in ()).throw(RuntimeError("workspace scope broken")),
    )

    ctx = UnifiedContext(session_id="s-scope-err", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    assert pipeline._deferred_loader is None
    assert "load_tools" not in pipeline._resolved_tools(ctx)
    assert not (await pipeline.tool_lookup.execute("mcp_obsidian_read_note")).success
    assert (await pipeline.tool_lookup.execute(pi_tool.name, page=1)).success


def test_augment_tool_kwargs_binds_sandbox_user_id_for_cli_app_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deferred CLI app tools surfaced by ``build_tool_view`` receive sandbox user binding."""
    monkeypatch.setattr(
        "deeptutor.multi_user.context.get_current_user",
        lambda: SimpleNamespace(id="u_learner", is_admin=False),
    )
    pipeline = QuestionPipeline(language="en")
    ctx = UnifiedContext(session_id="s-cli", user_message="quiz me")
    kwargs = pipeline._augment_tool_kwargs("cli_pandoc", {"args": ["--version"]}, ctx)
    assert kwargs["_sandbox_user_id"] == "u_learner"


# ---------------------------------------------------------------------------
# PageIndex coexistence, degradation, mimic mode, and __new__ safety
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pageindex_only_stays_authorized_without_duplicates_or_spurious_load_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PageIndex-only quiz turns must keep working even for users with empty MCP grants."""
    monkeypatch.setattr("deeptutor.multi_user.tool_access.allowed_mcp_tools", lambda: set())
    pi_tool = _FakePageIndexTool()
    blocked_mcp = _FakeMCPTool(server="obsidian", tool_name="read_note")

    pipeline = QuestionPipeline(language="en", kb_name="pi-kb")
    pipeline.registry = _make_registry(blocked_mcp)
    pipeline._pageindex_tool_context = {
        "pi-kb": SimpleNamespace(
            provider="pageindex",
            registry=ScopedToolRegistry(base=pipeline.registry, overlay=[pi_tool]),
            tools=(pi_tool,),
            instructions="Read structure first.",
            documents={"notes.pdf": "doc-1"},
        )
    }

    ctx = UnifiedContext(session_id="s-pi", user_message="quiz me", knowledge_bases=["pi-kb"])
    await pipeline._prepare_deferred_tools(ctx)

    assert "load_tools" not in pipeline._resolved_tools(ctx)
    assert pipeline._deferred_tools_manifest(ctx) == ""

    schemas = pipeline._build_llm_tool_schemas(ctx)
    names = [s["function"]["name"] for s in schemas]
    assert names.count(pi_tool.name) == 1
    assert (await pipeline.tool_lookup.execute(pi_tool.name, page=1)).success is True
    assert (await pipeline.tool_lookup.execute("mcp_obsidian_read_note")).success is False


@pytest.mark.asyncio
async def test_pageindex_and_mcp_coexist_without_duplicates_or_contradictory_manifest() -> None:
    pi_tool = _FakePageIndexTool()
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")

    pipeline = QuestionPipeline(language="en", kb_name="pi-kb")
    pipeline.registry = _make_registry(obs)
    pipeline._pageindex_tool_context = {
        "pi-kb": SimpleNamespace(
            provider="pageindex",
            registry=ScopedToolRegistry(base=pipeline.registry, overlay=[pi_tool]),
            tools=(pi_tool,),
            instructions="Read structure first.",
            documents={"notes.pdf": "doc-1"},
        )
    }

    ctx = UnifiedContext(session_id="s-both", user_message="quiz me", knowledge_bases=["pi-kb"])
    await pipeline._prepare_deferred_tools(ctx)

    assert "load_tools" in pipeline._resolved_tools(ctx)
    manifest = pipeline._deferred_tools_manifest(ctx)
    assert "mcp_obsidian_read_note" in manifest
    assert pi_tool.name not in manifest

    schemas = pipeline._build_llm_tool_schemas(ctx)
    names = [s["function"]["name"] for s in schemas]
    assert names.count(pi_tool.name) == 1
    assert "load_tools" in names
    assert (await pipeline.tool_lookup.execute(pi_tool.name, page=1)).success is True
    assert (await pipeline.tool_lookup.execute("mcp_obsidian_read_note")).success is True


@pytest.mark.asyncio
async def test_failing_mcp_manager_degrades_gracefully_and_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom() -> Any:
        raise RuntimeError("mcp transport down")

    monkeypatch.setattr("deeptutor.services.mcp.get_mcp_manager", _boom)
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs)

    ctx = UnifiedContext(session_id="s-fail", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    assert pipeline._deferred_loader is None
    assert "load_tools" not in pipeline._resolved_tools(ctx)
    assert pipeline._deferred_tools_manifest(ctx) == ""
    assert not (await pipeline.tool_lookup.execute("mcp_obsidian_read_note")).success


@pytest.mark.asyncio
async def test_failing_mcp_manager_preserves_pageindex_tools_and_localized_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An MCP outage inside ``build_tool_view`` must not break PageIndex or drop zh refusal."""

    def _boom() -> Any:
        raise RuntimeError("mcp transport down")

    monkeypatch.setattr("deeptutor.services.mcp.get_mcp_manager", _boom)
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pi_tool = _FakePageIndexTool()
    pipeline = QuestionPipeline(language="zh", kb_name="pi-kb")
    pipeline.registry = _make_registry(obs)
    pipeline._pageindex_tool_context = {
        "pi-kb": SimpleNamespace(
            provider="pageindex",
            registry=ScopedToolRegistry(base=pipeline.registry, overlay=[pi_tool]),
            tools=(pi_tool,),
            instructions="先查看目录结构。",
            documents={"notes.pdf": "doc-1"},
        )
    }

    ctx = UnifiedContext(session_id="s-fail-pi", user_message="出题", knowledge_bases=["pi-kb"])
    await pipeline._prepare_deferred_tools(ctx)

    assert pipeline._deferred_loader is None
    assert "load_tools" not in pipeline._resolved_tools(ctx)
    assert pipeline._deferred_tools_manifest(ctx) == ""
    assert pipeline.tool_lookup.get(pi_tool.name) is pi_tool
    schemas = pipeline._build_llm_tool_schemas(ctx)
    assert pi_tool.name in [s["function"]["name"] for s in schemas]
    assert (await pipeline.tool_lookup.execute(pi_tool.name, page=1)).success is True
    refused = await pipeline.tool_lookup.execute("mcp_obsidian_read_note", path="a.md")
    assert refused.success is False
    assert "不可用" in refused.content
    assert obs.calls == []


@pytest.mark.asyncio
async def test_non_native_tool_model_suppresses_extended_tools_manifest_and_load_tools(
    monkeypatch: pytest.MonkeyPatch,
    _isolate_question_mcp_env: dict[str, Any],
) -> None:
    """Models without native tool calling must not be prompted to call ``load_tools``
    and must not pay the MCP discovery / owner-scope connect cost for tools they
    can never call."""
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.get_llm_config",
        lambda: LLMConfig(binding="ollama", model="llama3", api_key="test-key"),
    )
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs)
    ctx = UnifiedContext(session_id="s-ollama", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    manager = _isolate_question_mcp_env["manager"]
    assert manager.started == 0
    assert manager.scope_calls == []
    assert pipeline._use_native_tools(ctx) is False
    assert pipeline._has_deferred_tools() is False
    assert "load_tools" not in pipeline._resolved_tools(ctx)
    assert pipeline._deferred_tools_manifest(ctx) == ""
    # Scoped registry gate still stays active for unauthorized tools.
    monkeypatch.setattr("deeptutor.multi_user.tool_access.allowed_mcp_tools", lambda: set())
    await pipeline._prepare_deferred_tools(ctx)
    assert not (await pipeline.tool_lookup.execute("mcp_obsidian_read_note")).success


@pytest.mark.asyncio
async def test_missing_load_tools_in_registry_suppresses_manifest_but_keeps_preloaded(
    _isolate_question_mcp_env: dict[str, Any],
) -> None:
    """Without ``load_tools`` registered, don't advertise ``## Extended Tools``."""
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    _isolate_question_mcp_env["persisted"]["s-no-reg"] = {"mcp_obsidian_read_note"}
    reg = ToolRegistry()
    reg.register(obs)  # Deliberately omit LoadToolsTool.

    pipeline = QuestionPipeline(language="en")
    pipeline.registry = reg
    ctx = UnifiedContext(session_id="s-no-reg", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    assert pipeline._has_deferred_tools() is False
    assert "load_tools" not in pipeline._resolved_tools(ctx)
    assert pipeline._deferred_tools_manifest(ctx) == ""
    # Already-loaded session tools still attach cleanly.
    schemas = pipeline._build_llm_tool_schemas(ctx)
    assert "mcp_obsidian_read_note" in [s["function"]["name"] for s in schemas]


@pytest.mark.asyncio
async def test_explore_summarizer_skips_load_tools_even_with_blank_or_padded_call_id() -> None:
    """``load_tools`` must skip summarization even when gateways emit blank/padded IDs."""
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs)
    pipeline.tool_summarizer_enabled = True

    summarized_tools: list[str] = []

    async def _fake_summarize(*, tool_name: str, **_kwargs: Any) -> str:
        summarized_tools.append(tool_name)
        return f"SUMMARY({tool_name})"

    pipeline._summarize_tool_result = _fake_summarize  # type: ignore[method-assign]
    ctx = UnifiedContext(session_id="s-blank-id", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    host = _ExploreLoopHost(pipeline=pipeline, stream=StreamBus(), context=ctx, client=None)
    await host.dispatch_tools(
        iteration=0,
        tool_calls=[
            {"id": "", "name": "load_tools", "arguments": '{"names": ["mcp_obsidian_read_note"]}'},
            {
                "id": " c1 ",
                "name": "load_tools",
                "arguments": '{"names": ["mcp_obsidian_read_note"]}',
            },
            {"id": " c2 ", "name": "mcp_obsidian_read_note", "arguments": '{"path": "notes.md"}'},
        ],
    )
    assert summarized_tools == ["mcp_obsidian_read_note"]


@pytest.mark.asyncio
async def test_quiz_preserves_loaded_tool_order_across_questions_for_prompt_cache(
    _isolate_question_mcp_env: dict[str, Any],
) -> None:
    """Q2 must keep the exact ``tools[]`` order Q1 ended with even when a newly
    loaded tool sorts alphabetically before an earlier one."""
    read_note = _FakeMCPTool(server="obsidian", tool_name="read_note")
    list_notes = _FakeMCPTool(server="obsidian", tool_name="list_notes")
    _isolate_question_mcp_env["persisted"]["s-order"] = {"mcp_obsidian_read_note"}

    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(read_note, list_notes)
    ctx = UnifiedContext(session_id="s-order", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    q1_schemas = pipeline._build_llm_tool_schemas(ctx)
    assert pipeline._deferred_loader is not None
    pipeline._deferred_loader.load(["mcp_obsidian_list_notes"])
    q1_end_names = [s["function"]["name"] for s in q1_schemas]
    assert q1_end_names == [
        "load_tools",
        "mcp_obsidian_read_note",
        "mcp_obsidian_list_notes",
    ]

    q2_schemas = pipeline._build_llm_tool_schemas(ctx)
    q2_start_names = [s["function"]["name"] for s in q2_schemas]
    assert q2_start_names == q1_end_names


@pytest.mark.asyncio
async def test_stream_events_tag_mcp_provider_metadata_and_strip_private_loader_arg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies real ``adapters_for`` delivery, ``StreamBus`` provider tags, and private-arg stripping."""
    shared = _FakeMCPTool(server="obsidian", tool_name="read_note", owner="_shared")
    owned = _FakeMCPTool(server="myvault", tool_name="get_note", owner="u_alice")

    class _AdapterManager(_FakeMCPManager):
        def adapters_for(self, owner: str = "_shared") -> list[BaseTool]:
            return [shared] if owner == "_shared" else list(self.owned.get(owner, ()))

    manager = _AdapterManager(owned={"u_alice": [owned]})
    monkeypatch.setattr("deeptutor.services.mcp.get_mcp_manager", lambda: manager)
    monkeypatch.setattr(
        "deeptutor.multi_user.tool_access.allowed_mcp_tools",
        lambda: {"mcp_obsidian_read_note"},
    )
    monkeypatch.setattr("deeptutor.multi_user.paths.current_owner_id", lambda: "u_alice")

    pipeline = QuestionPipeline(language="en")
    pipeline.registry = (
        _make_registry()
    )  # Shared tool delivered via adapters_for, not base registry.
    pipeline.tool_summarizer_enabled = False
    ctx = UnifiedContext(session_id="s-events", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)
    pipeline._build_llm_tool_schemas(ctx)

    bus = StreamBus()
    host = _ExploreLoopHost(pipeline=pipeline, stream=bus, context=ctx, client=None)
    await host.dispatch_tools(
        iteration=0,
        tool_calls=[
            {
                "id": "c1",
                "name": "load_tools",
                "arguments": '{"names": ["mcp_obsidian_read_note", "mcp_myvault_get_note"]}',
            }
        ],
    )
    await host.dispatch_tools(
        iteration=1,
        tool_calls=[
            {"id": "c2", "name": "mcp_obsidian_read_note", "arguments": '{"path": "a.md"}'},
            {"id": "c3", "name": "mcp_myvault_get_note", "arguments": '{"path": "b.md"}'},
        ],
    )
    await bus.close()
    events = [event async for event in bus.subscribe()]

    tool_calls = [e for e in events if e.type == StreamEventType.TOOL_CALL]
    by_name = {e.metadata["tool_name"]: e.metadata for e in tool_calls}
    assert set(by_name) == {"load_tools", "mcp_obsidian_read_note", "mcp_myvault_get_note"}
    assert "_tool_loader" not in (by_name["load_tools"].get("args") or {})
    assert by_name["mcp_obsidian_read_note"]["tool_source"] == "mcp"
    assert by_name["mcp_obsidian_read_note"]["tool_provider"] == "obsidian"
    assert by_name["mcp_myvault_get_note"]["tool_source"] == "mcp"
    assert by_name["mcp_myvault_get_note"]["tool_provider"] == "myvault"


@pytest.mark.asyncio
async def test_chat_proxied_session_tools_are_retained_when_quiz_loads_mcp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Loading an MCP tool in a quiz turn must not clobber chat's proxied capability tools."""

    class _FakeBuiltin(BaseTool):
        deferred = False

        def get_definition(self) -> ToolDefinition:
            return ToolDefinition(name="research_lit", description="lit", parameters=[])

        async def execute(self, **kwargs: Any) -> ToolResult:
            return ToolResult(content="lit")

    recorded: dict[str, set[str]] = {}
    monkeypatch.setattr(
        "deeptutor.services.mcp.load_loaded_tools",
        lambda _sid: {"research_lit"},
    )
    monkeypatch.setattr(
        "deeptutor.runtime.registry.deferred_tools._recorded_proxied_tools",
        lambda _sid: {"research_lit"},
    )
    monkeypatch.setattr(
        "deeptutor.services.mcp.session_state.record_loaded_tools",
        lambda _sid, names, **kw: recorded.update(
            {"names": set(names), "proxied": set(kw.get("proxied") or set())}
        ),
    )

    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(_FakeBuiltin(), obs)
    ctx = UnifiedContext(session_id="s-proxied", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    schemas = pipeline._build_llm_tool_schemas(ctx)
    assert "research_lit" not in [s["function"]["name"] for s in schemas]
    assert pipeline._deferred_loader is not None
    pipeline._deferred_loader.load(["mcp_obsidian_read_note"])
    assert recorded["names"] == {"research_lit", "mcp_obsidian_read_note"}
    assert recorded["proxied"] == {"research_lit"}


@pytest.mark.asyncio
async def test_mimic_mode_also_prepares_and_uses_mcp_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    q_json = json.dumps(
        {
            "question_type": "written",
            "question": "Paraphrased question grounded in Obsidian note.",
            "correct_answer": "Expected answer.",
            "explanation": "Matches exam style and note facts.",
        }
    )
    client = _ScriptedClient(
        [
            [
                _delta("``TOOL``\nLoading note reader."),
                _delta(
                    None,
                    [_tc("m1", "load_tools", {"names": ["mcp_obsidian_read_note"]})],
                    finish_reason="tool_calls",
                ),
            ],
            [
                _delta("``TOOL``\nReading reference note."),
                _delta(
                    None,
                    [_tc("m2", "mcp_obsidian_read_note", {"path": "exam-ref.md"})],
                    finish_reason="tool_calls",
                ),
            ],
            [_delta(f"``FINISH``\n{q_json}")],
        ]
    )
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs)
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.build_openai_client", lambda _cfg: client
    )
    monkeypatch.setattr(pipeline, "_prepare_pageindex_tools", AsyncMock())

    template = QuizTemplate(
        question_id="q_1",
        topic="Eigenvalues",
        question_type="written",
        difficulty="medium",
        source="mimic",
        reference_question="Prove Hermitian eigenvalues are real.",
    )
    ctx = UnifiedContext(session_id="s-mimic", user_message="mimic exam")
    result = await pipeline.run(
        context=ctx,
        user_message=ctx.user_message,
        num_questions=1,
        templates_override=[template],
        stream=StreamBus(),
    )

    assert result["mode"] == "mimic"
    assert result["summary"]["success"] is True
    assert obs.calls == [{"path": "exam-ref.md"}]


def test_uninitialized_pipeline_helpers_tolerate_missing_deferred_attrs() -> None:
    """Callers that construct ``QuestionPipeline.__new__(QuestionPipeline)`` must not crash."""
    pipeline = QuestionPipeline.__new__(QuestionPipeline)
    pipeline.registry = _make_registry()
    pipeline.kb_name = None
    pipeline.enabled_tools = []
    pipeline._optional_tools = []
    pipeline.language = "en"

    ctx = UnifiedContext(session_id="s-bare", user_message="hi")
    assert pipeline.tool_lookup is pipeline.registry
    assert pipeline._has_deferred_tools() is False
    assert pipeline._deferred_tools_manifest(ctx) == ""
    assert pipeline._mount_flags(ctx).has_deferred_tools is False
    kwargs = pipeline._augment_tool_kwargs("load_tools", {"names": ["x"]}, ctx)
    assert kwargs["_tool_loader"] is None


@pytest.mark.asyncio
async def test_exclusive_knowledge_capability_suppresses_provider_tools_like_chat_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An active exclusive capability owns the surface: MCP/CLI and the manifest
    are suppressed exactly as in the chat loop (``AgenticLoopPipeline._tool_scope``)."""
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs)
    ctx = UnifiedContext(session_id="s-exclusive", user_message="quiz me")

    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.any_exclusive_capability_active",
        lambda _ctx: True,
    )
    await pipeline._prepare_deferred_tools(ctx)

    assert pipeline._has_deferred_tools(ctx) is False
    assert pipeline._deferred_tools_manifest(ctx) == ""
    assert "load_tools" not in pipeline._resolved_tools(ctx)
    refused = await pipeline.tool_lookup.execute("mcp_obsidian_read_note", path="x.md")
    assert refused.success is False
    assert obs.calls == []

    # Sanity: the same surface is offered again once no capability is exclusive.
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.any_exclusive_capability_active",
        lambda _ctx: False,
    )
    await pipeline._prepare_deferred_tools(ctx)
    assert pipeline._has_deferred_tools(ctx) is True
    assert "mcp_obsidian_read_note" in pipeline._deferred_tools_manifest(ctx)
    assert "load_tools" in pipeline._resolved_tools(ctx)


@pytest.mark.asyncio
async def test_non_native_model_keeps_pageindex_overlay_without_connecting_mcp(
    monkeypatch: pytest.MonkeyPatch,
    _isolate_question_mcp_env: dict[str, Any],
) -> None:
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.get_llm_config",
        lambda: LLMConfig(binding="ollama", model="llama3", api_key="test-key"),
    )
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pi_tool = _FakePageIndexTool()
    pipeline = QuestionPipeline(language="en", kb_name="pi-kb")
    pipeline.registry = _make_registry(obs)
    pipeline._pageindex_tool_context = {
        "pi-kb": SimpleNamespace(
            provider="pageindex",
            registry=ScopedToolRegistry(base=pipeline.registry, overlay=[pi_tool]),
            tools=(pi_tool,),
            instructions="",
            documents={},
        )
    }
    ctx = UnifiedContext(session_id="s-ollama-pi", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    manager = _isolate_question_mcp_env["manager"]
    assert manager.started == 0
    assert manager.scope_calls == []
    assert pipeline._deferred_loader is None
    assert pipeline.tool_lookup.get(pi_tool.name) is pi_tool
    assert (await pipeline.tool_lookup.execute(pi_tool.name, page=1)).success is True
    assert not (await pipeline.tool_lookup.execute(obs.name, path="x.md")).success


@pytest.mark.asyncio
async def test_partner_turn_forces_partner_builtins_and_suppresses_chat_memory() -> None:
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs)

    partner_ctx = UnifiedContext(
        session_id="s-partner-builtins",
        user_message="quiz me",
        metadata={"source": "partner"},
    )
    partner_tools = pipeline._resolved_tools(partner_ctx)
    for name in ("partner_read", "partner_memorize", "partner_search"):
        assert name in partner_tools
    assert "read_memory" not in partner_tools
    assert "write_memory" not in partner_tools

    plain_tools = pipeline._resolved_tools(
        UnifiedContext(session_id="s-plain-builtins", user_message="quiz me")
    )
    for name in ("partner_read", "partner_memorize", "partner_search"):
        assert name not in plain_tools


@pytest.mark.asyncio
async def test_fallback_registry_failure_denies_provider_tools_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even if the scoped registry cannot be constructed, the quiz turn survives
    and provider tools stay refused."""

    def _registry_boom(**_kwargs: Any) -> Any:
        raise RuntimeError("registry broken")

    monkeypatch.setattr("deeptutor.runtime.providers.view.ScopedToolRegistry", _registry_boom)
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")
    pi_tool = _FakePageIndexTool()
    pipeline = QuestionPipeline(language="en", kb_name="pi-kb")
    pipeline.registry = _make_registry(obs)
    pipeline._pageindex_tool_context = {
        "pi-kb": SimpleNamespace(
            provider="pageindex",
            registry=pipeline.registry,
            tools=(pi_tool,),
            instructions="",
            documents={},
        )
    }
    ctx = UnifiedContext(session_id="s-registry-broken", user_message="quiz me")
    await pipeline._prepare_deferred_tools(ctx)

    assert pipeline._deferred_loader is None
    assert pipeline._deferred_tools_manifest(ctx) == ""
    assert not (await pipeline.tool_lookup.execute(obs.name, path="x.md")).success
    assert not (await pipeline.tool_lookup.execute(pi_tool.name, page=1)).success


@pytest.mark.asyncio
async def test_book_quiz_generation_survives_provider_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Book quiz blocks call QuestionPipeline directly; an MCP outage during
    provider-tool preparation must degrade, not fail the book block."""
    from deeptutor.book.blocks.base import BlockContext
    from deeptutor.book.blocks.quiz import QuizGenerator
    from deeptutor.book.models import Block, BlockType, Chapter, Page

    def _boom() -> Any:
        raise RuntimeError("mcp transport down")

    monkeypatch.setattr("deeptutor.services.mcp.get_mcp_manager", _boom)

    seen: list[UnifiedContext] = []

    async def fake_run(
        self: QuestionPipeline, *, context: UnifiedContext, **_kwargs: Any
    ) -> dict[str, Any]:
        seen.append(context)
        await self._prepare_deferred_tools(context)
        return {
            "summary": {
                "success": True,
                "completed": 1,
                "failed": 0,
                "results": [
                    {
                        "success": True,
                        "qa_pair": {
                            "question_id": "q1",
                            "question": "What is speed?",
                            "question_type": "written",
                            "options": {},
                            "correct_answer": "distance / time",
                            "explanation": "definition",
                        },
                    }
                ],
            }
        }

    monkeypatch.setattr(QuestionPipeline, "run", fake_run)
    chapter = Chapter(id="ch-1", title="Kinematics", summary="Motion")
    ctx = BlockContext(
        book_id="book-smoke",
        chapter=chapter,
        page=Page(id="pg-1", book_id="book-smoke", chapter_id=chapter.id),
        block=Block(type=BlockType.QUIZ, params={"num_questions": 1}),
        rag_enabled=False,
    )

    payload, _anchors, meta = await QuizGenerator()._generate(ctx)

    assert payload["questions"][0]["question_id"] == "q1"
    assert seen and seen[0].session_id == "book-book-smoke"
    assert meta["completed"] == 1


@pytest.mark.asyncio
async def test_multi_kb_pageindex_and_mcp_coexist_without_collisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multiple PageIndex KBs + a RAG KB + MCP tools work together without
    overlay collisions, duplicate schemas, or leaking PageIndex into the
    Extended Tools manifest."""
    pi_first = _FakePageIndexTool("pageindex_cloud_read")
    pi_second = _FakePageIndexTool("pageindex_cloud_kb2_read")
    obs = _FakeMCPTool(server="obsidian", tool_name="read_note")

    async def fake_build_pageindex(
        kb_name: str,
        *,
        base_registry: Any,
        namespace: str = "",
    ) -> Any:
        if kb_name == "text-kb":
            return None
        tool = pi_first if not namespace else pi_second
        return SimpleNamespace(
            provider="pageindex",
            registry=ScopedToolRegistry(base=base_registry, overlay=[tool]),
            tools=(tool,),
            instructions=f"Instructions for {kb_name}.",
            documents={f"{kb_name}.pdf": f"doc-{kb_name}"},
        )

    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.pageindex.tools.build_pageindex_tool_context",
        fake_build_pageindex,
    )

    pipeline = QuestionPipeline(language="en")
    pipeline.registry = _make_registry(obs)
    ctx = UnifiedContext(
        session_id="s-multi-pi-mcp",
        user_message="quiz me",
        knowledge_bases=["cloud1", "cloud2", "text-kb"],
    )

    await pipeline._prepare_pageindex_tools(ctx.knowledge_bases)
    await pipeline._prepare_deferred_tools(ctx)

    # Base registry stays untouched; all tools resolve through tool_lookup.
    assert pipeline.registry.get(pi_first.name) is None
    assert pipeline.registry.get(pi_second.name) is None
    assert pipeline.tool_lookup.get(pi_first.name) is pi_first
    assert pipeline.tool_lookup.get(pi_second.name) is pi_second

    manifest = pipeline._deferred_tools_manifest(ctx)
    assert "mcp_obsidian_read_note" in manifest
    assert pi_first.name not in manifest
    assert pi_second.name not in manifest

    schemas = pipeline._build_llm_tool_schemas(ctx)
    names = [s["function"]["name"] for s in schemas]
    assert names.count(pi_first.name) == 1
    assert names.count(pi_second.name) == 1
    assert "load_tools" in names

    assert (await pipeline.tool_lookup.execute(pi_first.name, page=1)).success is True
    assert (await pipeline.tool_lookup.execute(pi_second.name, page=2)).success is True
    assert (await pipeline.tool_lookup.execute("mcp_obsidian_read_note", path="a.md")).success

    # Degraded path (MCP outage) still preserves every PageIndex KB's tools.
    monkeypatch.setattr(
        "deeptutor.services.mcp.get_mcp_manager",
        lambda: (_ for _ in ()).throw(RuntimeError("mcp down")),
    )
    await pipeline._prepare_deferred_tools(ctx)
    assert (await pipeline.tool_lookup.execute(pi_first.name, page=1)).success is True
    assert (await pipeline.tool_lookup.execute(pi_second.name, page=2)).success is True
    assert not (await pipeline.tool_lookup.execute("mcp_obsidian_read_note", path="a.md")).success
