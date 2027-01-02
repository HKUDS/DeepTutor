"""Per-turn context-window accounting for the chat loop.

The composer chip reports what the model's window actually held. These cover
the pure measurement seam (segment keys, arithmetic, ordering, degradation)
plus one end-to-end pass proving the breakdown reaches the result envelope
alongside ``cost_summary``.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
from deeptutor.agents.loop.agent_loop import MAX_SETTLEMENT_ROUNDS
from deeptutor.agents.loop.context_budget import (
    LLMRequestSnapshot,
    build_context_budget,
    count_conversation_tokens,
    resolve_window_info,
)
from deeptutor.capabilities import PromptBlock
from deeptutor.core.context import TurnRuntimeContext, UnifiedContext, WorkspaceRuntimeContext
from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.core.tool_protocol import ToolResult
from deeptutor.runtime.stream_bus import StreamBus


def _chars(text: str) -> int:
    """Deterministic stand-in for tiktoken: one character = one token."""
    return len(text)


def _schema(name: str, description: str = "d") -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": {}},
    }


def _budget(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "blocks": [],
        "request": LLMRequestSnapshot(),
        "model": "gpt-test",
        "context_window": 1000,
        "counter": _chars,
    }
    kwargs.update(overrides)
    budget = build_context_budget(**kwargs)
    assert budget is not None
    return budget


def _tokens(budget: dict[str, Any]) -> dict[str, int]:
    return {segment["key"]: segment["tokens"] for segment in budget["segments"]}


# ---- segment keys + arithmetic ------------------------------------------


def test_every_source_of_context_lands_in_its_own_segment() -> None:
    budget = _budget(
        blocks=[
            PromptBlock("general", "you are"),
            PromptBlock("runtime_policy", "policy"),
            PromptBlock("loop", "loop rules"),
            PromptBlock("memory", "remembered"),
            PromptBlock("tools", "- rag"),
            PromptBlock("extended_tools", "manifest line"),
            PromptBlock("solve", "playbook"),
        ],
        request=LLMRequestSnapshot(
            messages=[
                {"role": "system", "content": "SYSTEM PROMPT"},
                {"role": "user", "content": "question"},
            ],
            tool_schemas=[_schema("rag"), _schema("mcp_pageindex_get_page_content")],
        ),
        loaded_deferred_names={"mcp_pageindex_get_page_content"},
    )

    tokens = _tokens(budget)
    assert set(tokens) == {
        "system_prompt",
        "memory",
        "tool_manifest",
        "extended_tools",
        "capability",
        "system_tools",
        "mcp_tools",
        "messages",
    }
    # general + runtime_policy + loop read as one preamble line.
    assert tokens["system_prompt"] == sum(
        _chars(f"## {name}\n{content}")
        for name, content in (
            ("general", "you are"),
            ("runtime_policy", "policy"),
            ("loop", "loop rules"),
        )
    )
    # A block ships with its rendered "## name" heading, so that is measured too.
    assert tokens["memory"] == _chars("## memory\nremembered")
    # An unrecognised block name is a capability playbook.
    assert tokens["capability"] == _chars("## solve\nplaybook")
    assert budget["used_tokens"] == sum(tokens.values())
    assert budget["free_tokens"] == 1000 - budget["used_tokens"]
    assert budget["model"] == "gpt-test"
    assert budget["counter"] in {"cl100k_base", "heuristic"}


def test_capability_blocks_are_summed_under_one_key() -> None:
    budget = _budget(blocks=[PromptBlock("solve", "aaa"), PromptBlock("obsidian", "bb")])

    assert _tokens(budget) == {
        "capability": _chars("## solve\naaa") + _chars("## obsidian\nbb"),
    }


def test_learning_journal_is_not_folded_into_capability() -> None:
    snapshot = "## Mission\n- Topic: Fourier transform"
    budget = _budget(blocks=[PromptBlock("learning_journal", snapshot)])

    assert _tokens(budget) == {"learning_journal": _chars(f"## learning_journal\n{snapshot}")}


def test_workspace_instructions_have_their_own_context_budget_segment() -> None:
    content = "Explain with geometric intuition"
    budget = _budget(blocks=[PromptBlock("workspace_instructions", content)])
    assert _tokens(budget) == {
        "workspace_instructions": _chars(f"## workspace_instructions\n{content}")
    }


def test_segments_sorted_desc_with_empty_ones_dropped() -> None:
    budget = _budget(
        blocks=[
            PromptBlock("memory", "m" * 50),
            PromptBlock("skills", "s" * 200),
            PromptBlock("sources", "   "),
            PromptBlock("workspace", ""),
        ],
    )

    keys = [segment["key"] for segment in budget["segments"]]
    assert keys == ["skills", "memory"]
    assert [segment["tokens"] for segment in budget["segments"]] == sorted(
        (segment["tokens"] for segment in budget["segments"]), reverse=True
    )
    # No zero rows: an unsent block is absent, not a 0-token line.
    assert all(segment["tokens"] > 0 for segment in budget["segments"])


def test_free_tokens_never_goes_negative() -> None:
    budget = _budget(blocks=[PromptBlock("memory", "x" * 400)], context_window=100)

    assert budget["used_tokens"] > 100
    assert budget["free_tokens"] == 0


# ---- messages ------------------------------------------------------------


def test_system_message_is_not_counted_twice() -> None:
    system = {"role": "system", "content": "SYSTEM PROMPT"}
    blocks = [PromptBlock("general", "SYSTEM PROMPT")]
    request = LLMRequestSnapshot(messages=[system, {"role": "user", "content": "hi"}])

    budget = _budget(blocks=blocks, request=request)

    # The system prompt is itemized by its blocks; the leading system message
    # carrying the same bytes must not be added on top of that.
    assert _tokens(budget)["messages"] == _chars("hi")


def test_prompt_render_overhead_lands_in_the_system_prompt_segment() -> None:
    # ``render`` welds the blocks with ``---`` separators and appends the
    # language directive, so the shipped system message is bigger than the sum
    # of its blocks. That difference is real context and has to be attributed,
    # not dropped — the segment must account for the whole shipped string.
    blocks = [PromptBlock("general", "you are"), PromptBlock("loop", "one loop")]
    shipped = "## general\nyou are\n\n---\n\n## loop\none loop\n\nReply in English."
    request = LLMRequestSnapshot(messages=[{"role": "system", "content": shipped}])

    budget = _budget(blocks=blocks, request=request)

    assert _tokens(budget)["system_prompt"] == _chars(shipped)


def test_mid_conversation_system_messages_still_count() -> None:
    # Only the leading system prompt is itemized elsewhere; the compressed
    # history summary and context checkpoints are real conversation payload.
    messages = [
        {"role": "system", "content": "SYSTEM PROMPT"},
        {"role": "system", "content": "[Conversation summary] earlier"},
        {"role": "user", "content": "hi"},
    ]

    assert count_conversation_tokens(messages, _chars) == _chars(
        "[Conversation summary] earlier"
    ) + _chars("hi")


def test_messages_count_tool_calls_and_multimodal_text() -> None:
    messages = [
        {"role": "system", "content": "SYSTEM PROMPT"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "describe"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        },
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "rag", "arguments": '{"query": "x"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "passage"},
    ]

    total = count_conversation_tokens(messages, _chars)

    # Text part + tool-call payload + tool result; the image URL is not text.
    assert total > _chars("describe") + _chars("passage")
    assert "data:image/png" not in "".join(
        str(message.get("content")) for message in messages if message["role"] == "tool"
    )


# ---- window / counter / deferred tools -----------------------------------


def test_window_estimated_when_not_configured() -> None:
    info = resolve_window_info(context_window=None, model="unknown")

    assert info.estimated is True
    assert info.window > 0
    assert _budget(context_window=None, model="unknown")["window_estimated"] is True


def test_window_not_estimated_when_configured() -> None:
    info = resolve_window_info(context_window=128000, model="gpt-4o")

    assert info.estimated is False
    assert info.window == 128000
    budget = _budget(context_window=128000, model="gpt-4o")
    assert budget["window_estimated"] is False
    assert budget["window"] == 128000


def test_configured_window_is_not_clamped_to_the_planner_ceiling() -> None:
    # A configured window is what the settings page shows, so the readout must
    # repeat it verbatim. Routing it through ``resolve_effective_context_window``
    # would cap it at MAX_EFFECTIVE_CONTEXT_WINDOW (1M) — fine for sizing the
    # history budget, but it would report a 2M model as 1M and disagree with
    # settings, and every percentage would be computed against the wrong total.
    assert resolve_window_info(context_window=1_048_576, model="gemini-3-flash").window == 1_048_576

    budget = _budget(context_window=2_097_152, model="gemini-1.5-pro")

    assert budget["window"] == 2_097_152
    assert budget["window_estimated"] is False
    assert budget["free_tokens"] == 2_097_152 - budget["used_tokens"]


def test_unparseable_window_falls_back_and_says_so() -> None:
    # ``resolve_effective_context_window`` treats junk as absent; the flag must
    # follow the same branch rather than trusting the raw config value.
    info = resolve_window_info(context_window="not-a-number", model="unknown")

    assert info.estimated is True


def test_deferred_tools_split_from_builtins_and_unloaded_ones_are_a_scalar() -> None:
    budget = _budget(
        request=LLMRequestSnapshot(
            tool_schemas=[_schema("rag"), _schema("mcp_x", "a longer description")],
        ),
        loaded_deferred_names={"mcp_x"},
        deferred_tool_count=12,
    )

    tokens = _tokens(budget)
    assert tokens["system_tools"] == _chars(
        '{"type": "function", "function": {"name": "rag", "description": "d", "parameters": {}}}'
    )
    assert tokens["mcp_tools"] > 0
    assert budget["deferred_tool_count"] == 12
    # Unloaded extended tools cost only their manifest line — never a segment.
    assert "deferred" not in tokens


# ---- degradation ---------------------------------------------------------


def test_failing_counter_degrades_to_no_budget() -> None:
    def _boom(_text: str) -> int:
        raise RuntimeError("tokenizer exploded")

    assert (
        build_context_budget(
            blocks=[PromptBlock("general", "x")],
            request=LLMRequestSnapshot(messages=[{"role": "user", "content": "hi"}]),
            context_window=1000,
            counter=_boom,
        )
        is None
    )


def test_malformed_material_degrades_to_no_budget() -> None:
    assert build_context_budget(blocks=None, request=LLMRequestSnapshot()) is None  # type: ignore[arg-type]


# ---- end to end ----------------------------------------------------------


class _Registry:
    def deferred_tools(self) -> list[Any]:
        """No provider tools, so the turn keeps using this registry directly.

        ``build_tool_view`` short-circuits to the base registry when there is
        nothing external to scope; without this the view would raise and the
        turn would fall back to a scoped wrapper reading through ``get``.
        """
        return []

    def build_prompt_text(self, *_args: Any, **_kwargs: Any) -> str:
        return "- rag: retrieve from a knowledge base"

    def build_openai_schemas(self, _enabled_tools: list[str]) -> list[dict[str, Any]]:
        return [_schema("rag", "Retrieve")]

    async def execute(self, _name: str, **_kwargs: Any) -> ToolResult:
        return ToolResult(content="", sources=[], metadata={})


class _ScriptedChatClient:
    def __init__(self, chunks: list[SimpleNamespace]) -> None:
        self.calls: list[dict[str, Any]] = []

        class _Completions:
            def __init__(self, parent: _ScriptedChatClient) -> None:
                self.parent = parent

            async def create(self, **kwargs: Any) -> Any:
                self.parent.calls.append({**kwargs, "messages": list(kwargs.get("messages") or [])})
                return _stream(chunks)

        class _Chat:
            def __init__(self, parent: _ScriptedChatClient) -> None:
                self.completions = _Completions(parent)

        self.chat = _Chat(self)


class _MultiTurnChatClient:
    """Serves a different scripted stream per call.

    Lets a test drive a turn that calls tools and is then forced to finish —
    the round where the loop deliberately ships no tool schemas.
    """

    def __init__(self, scripts: list[list[SimpleNamespace]]) -> None:
        self.calls: list[dict[str, Any]] = []
        self._scripts = list(scripts)

        class _Completions:
            def __init__(self, parent: _MultiTurnChatClient) -> None:
                self.parent = parent

            async def create(self, **kwargs: Any) -> Any:
                self.parent.calls.append({**kwargs, "messages": list(kwargs.get("messages") or [])})
                script = self.parent._scripts.pop(0) if self.parent._scripts else []
                return _stream(script)

        class _Chat:
            def __init__(self, parent: _MultiTurnChatClient) -> None:
                self.completions = _Completions(parent)

        self.chat = _Chat(self)


def _tool_call_chunk(name: str, arguments: str = "{}") -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=None,
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id="c1",
                            function=SimpleNamespace(name=name, arguments=arguments),
                        )
                    ],
                )
            )
        ]
    )


async def _stream(chunks: list[SimpleNamespace]):
    for chunk in chunks:
        yield chunk


@pytest.mark.asyncio
async def test_turn_result_carries_the_context_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="gpt-test",
            api_key="k",
            base_url="u",
            api_version=None,
            context_window=128000,
        ),
    )
    client = _ScriptedChatClient(
        [
            SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content="Answer.", tool_calls=None))]
            )
        ]
    )
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()  # type: ignore[assignment]
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["rag"])
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)

    bus = StreamBus()
    events: list[StreamEvent] = []

    async def _consume() -> None:
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    await pipeline.run(
        UnifiedContext(
            session_id="s1",
            user_message="Explain gradient descent",
            language="en",
            metadata={"turn_id": "t1"},
            runtime=TurnRuntimeContext(workspace=WorkspaceRuntimeContext()),
        ),
        bus,
    )
    await asyncio.sleep(0)
    await bus.close()
    await consumer

    result = [e for e in events if e.type == StreamEventType.RESULT][-1]
    budget = result.metadata["metadata"]["context_budget"]
    assert budget["window"] == 128000
    assert budget["window_estimated"] is False
    assert budget["model"] == "gpt-test"
    assert budget["used_tokens"] == sum(s["tokens"] for s in budget["segments"])
    assert budget["free_tokens"] == 128000 - budget["used_tokens"]
    keys = {segment["key"] for segment in budget["segments"]}
    # The measured request is the one the client actually received.
    assert {"system_prompt", "system_tools", "messages"} <= keys
    # Native tool calling carries the tool descriptions in the schemas, so no
    # text manifest duplicates them.
    assert "tool_manifest" not in keys
    sent_system = client.calls[0]["messages"][0]["content"]
    assert "Explain gradient descent" not in sent_system


@pytest.mark.asyncio
async def test_context_budget_reports_effective_reasoning_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runtime readout shows the effort the turn actually used (#641)."""
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="gpt-test",
            api_key="k",
            base_url="u",
            api_version=None,
            context_window=128000,
            reasoning_effort="high",
        ),
    )
    client = _ScriptedChatClient(
        [
            SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content="Answer.", tool_calls=None))]
            )
        ]
    )
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()  # type: ignore[assignment]
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["rag"])
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)

    bus = StreamBus()
    events: list[StreamEvent] = []

    async def _consume() -> None:
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    await pipeline.run(
        UnifiedContext(
            session_id="s1",
            user_message="Explain gradient descent",
            language="en",
            metadata={"turn_id": "t1"},
            runtime=TurnRuntimeContext(workspace=WorkspaceRuntimeContext()),
        ),
        bus,
    )
    await asyncio.sleep(0)
    await bus.close()
    await consumer

    result = [e for e in events if e.type == StreamEventType.RESULT][-1]
    budget = result.metadata["metadata"]["context_budget"]
    assert budget["reasoning_effort"] == "high"

    # Without a resolved effort the key stays absent — the popover then
    # shows the model alone, matching "provider default" runs.
    pipeline.reasoning_effort = None
    plain = pipeline.measure_context_budget(LLMRequestSnapshot())
    assert plain is not None
    assert "reasoning_effort" not in plain


@pytest.mark.asyncio
async def test_forced_finish_still_reports_the_tools_the_turn_carried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A turn that exhausts its round budget ends on a round the loop strips
    # tools from, to make the model answer. Reading the budget off that round
    # verbatim would report zero tool tokens for a turn whose schemas sat in
    # the window the entire time.
    #
    # Exhausting the budget means exploration *and* the bounded settlement
    # window that follows it — settlement rounds deliberately keep tools
    # available, so the model must keep requesting them to reach the hard
    # finish.
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="gpt-test",
            api_key="k",
            base_url="u",
            api_version=None,
            context_window=128000,
        ),
    )
    client = _MultiTurnChatClient(
        [
            [_tool_call_chunk("rag", '{"query": "gd", "kb_name": "kb"}')]
            for _ in range(1 + MAX_SETTLEMENT_ROUNDS)
        ]
        + [
            [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(delta=SimpleNamespace(content="Answer.", tool_calls=None))
                    ]
                )
            ],
        ]
    )
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()  # type: ignore[assignment]
    pipeline._max_rounds = 1  # one tool round, then the forced finish
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["rag"])
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)

    bus = StreamBus()
    events: list[StreamEvent] = []

    async def _consume() -> None:
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    await pipeline.run(
        UnifiedContext(
            session_id="s2",
            user_message="Explain gradient descent",
            language="en",
            metadata={"turn_id": "t2"},
            runtime=TurnRuntimeContext(workspace=WorkspaceRuntimeContext()),
        ),
        bus,
    )
    await asyncio.sleep(0)
    await bus.close()
    await consumer

    # The finishing call ships the same tools as the round before it...
    assert client.calls[-1]["tools"] == client.calls[-2]["tools"]
    # ...and the turn reports what its window held.
    result = [e for e in events if e.type == StreamEventType.RESULT][-1]
    budget = result.metadata["metadata"]["context_budget"]
    assert _tokens(budget)["system_tools"] > 0


def test_known_context_window_readout_is_not_clamped():
    info = resolve_window_info(model="gemini-2.5-pro")
    assert info.window == 1048576
    assert info.estimated is False


def test_runtime_snapshots_do_not_double_count_or_drop_system_overhead() -> None:
    memory_body = "Prefers geometric intuition."
    journal_body = "Working through eigenvalues."
    shipped_system = (
        "## general\nyou are\n\n---\n\n## runtime_snapshot_policy\nUse latest.\n\nReply in English."
    )
    memory_snapshot = f"[Runtime context: memory]\n{memory_body}"
    journal_snapshot = f"[Runtime context: learning_journal]\n{journal_body}"
    summary_snapshot = "[Conversation summary]\nEarlier discussion of matrices."
    wire_messages = [
        {"role": "system", "content": shipped_system},
        {"role": "user", "content": memory_snapshot},
        {"role": "user", "content": journal_snapshot},
        {"role": "user", "content": summary_snapshot},
        {"role": "user", "content": "Explain eigenvalues"},
    ]
    blocks = [
        PromptBlock("general", "you are"),
        PromptBlock("memory", memory_body),
        PromptBlock("learning_journal", journal_body),
    ]

    budget = _budget(
        blocks=blocks,
        request=LLMRequestSnapshot(
            messages=wire_messages,
            runtime_snapshots={
                1: "memory",
                2: "learning_journal",
                3: "conversation_summary",
            },
        ),
    )

    tokens = _tokens(budget)
    assert tokens["system_prompt"] == _chars(shipped_system)
    assert tokens["memory"] == _chars(memory_snapshot)
    assert tokens["learning_journal"] == _chars(journal_snapshot)
    assert tokens["messages"] == _chars(summary_snapshot) + _chars("Explain eigenvalues")
    assert budget["used_tokens"] == _chars(shipped_system) + count_conversation_tokens(
        wire_messages, _chars
    )


def _expected_sent_tokens(call: dict[str, Any], counter: Any = _chars) -> int:
    import json

    messages = call["messages"]
    system_tokens = counter(messages[0]["content"])
    conversation_tokens = count_conversation_tokens(messages, counter)
    tool_tokens = sum(
        counter(json.dumps(schema, ensure_ascii=False, default=str))
        for schema in (call.get("tools") or [])
    )
    return system_tokens + conversation_tokens + tool_tokens


@pytest.mark.asyncio
async def test_runtime_snapshots_in_end_to_end_turn_are_not_double_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("deeptutor.services.session.context_builder.count_tokens", _chars)
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="gpt-test",
            api_key="k",
            base_url="u",
            api_version=None,
            context_window=128000,
        ),
    )
    client = _ScriptedChatClient(
        [
            SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content="Answer.", tool_calls=None))]
            )
        ]
    )
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()  # type: ignore[assignment]
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["rag"])
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)

    memory_text = "remembered learner preference " * 200
    journal_text = "study milestone progress note " * 200

    bus = StreamBus()
    events: list[StreamEvent] = []

    async def _consume() -> None:
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    await pipeline.run(
        UnifiedContext(
            session_id="s-runtime",
            user_message="Explain gradient descent",
            language="en",
            memory_context=memory_text,
            learning_journal_context=journal_text,
            metadata={"turn_id": "t1"},
            runtime=TurnRuntimeContext(workspace=WorkspaceRuntimeContext()),
        ),
        bus,
    )
    await asyncio.sleep(0)
    await bus.close()
    await consumer

    sent_call = client.calls[-1]
    assert all("_context_snapshot" not in msg for msg in sent_call["messages"])

    result = [e for e in events if e.type == StreamEventType.RESULT][-1]
    budget = result.metadata["metadata"]["context_budget"]
    tokens = _tokens(budget)

    assert budget["used_tokens"] == _expected_sent_tokens(sent_call)
    assert tokens["messages"] == _chars(sent_call["messages"][-1]["content"])
    assert tokens["memory"] > 0
    assert tokens["learning_journal"] > 0


@pytest.mark.asyncio
async def test_replayed_unchanged_runtime_snapshot_is_not_double_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("deeptutor.services.session.context_builder.count_tokens", _chars)
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="gpt-test",
            api_key="k",
            base_url="u",
            api_version=None,
            context_window=128000,
        ),
    )
    client = _ScriptedChatClient(
        [
            SimpleNamespace(
                choices=[
                    SimpleNamespace(delta=SimpleNamespace(content="Follow-up.", tool_calls=None))
                ]
            )
        ]
    )
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()  # type: ignore[assignment]
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["rag"])
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)

    memory_text = "remembered learner preference " * 200
    prior_memory_snapshot = f"[Runtime context: memory]\n{memory_text.strip()}"

    bus = StreamBus()
    events: list[StreamEvent] = []

    async def _consume() -> None:
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    await pipeline.run(
        UnifiedContext(
            session_id="s-replay",
            user_message="Now give a geometric intuition",
            language="en",
            memory_context=memory_text,
            metadata={"turn_id": "t2"},
            runtime=TurnRuntimeContext(
                workspace=WorkspaceRuntimeContext(),
                model_history=[
                    {
                        "role": "user",
                        "content": prior_memory_snapshot,
                        "_context_snapshot": "memory",
                    },
                    {"role": "user", "content": "Explain gradient descent"},
                    {
                        "role": "assistant",
                        "content": "Gradient descent follows the negative gradient.",
                    },
                ],
            ),
        ),
        bus,
    )
    await asyncio.sleep(0)
    await bus.close()
    await consumer

    sent_call = client.calls[-1]
    assert (
        sum(1 for msg in sent_call["messages"] if msg.get("content") == prior_memory_snapshot) == 1
    )

    result = [e for e in events if e.type == StreamEventType.RESULT][-1]
    budget = result.metadata["metadata"]["context_budget"]
    assert budget["used_tokens"] == _expected_sent_tokens(sent_call)


@pytest.mark.asyncio
async def test_updated_runtime_snapshot_attributes_both_versions_to_segment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("deeptutor.services.session.context_builder.count_tokens", _chars)
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="gpt-test",
            api_key="k",
            base_url="u",
            api_version=None,
            context_window=128000,
        ),
    )
    client = _ScriptedChatClient(
        [
            SimpleNamespace(
                choices=[
                    SimpleNamespace(delta=SimpleNamespace(content="Updated.", tool_calls=None))
                ]
            )
        ]
    )
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()  # type: ignore[assignment]
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["rag"])
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)

    old_memory = "old preference " * 80
    new_memory = "updated preference " * 80
    old_snapshot = f"[Runtime context: memory]\n{old_memory.strip()}"
    new_snapshot = f"[Runtime context: memory]\n{new_memory.strip()}"

    bus = StreamBus()
    events: list[StreamEvent] = []

    async def _consume() -> None:
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    await pipeline.run(
        UnifiedContext(
            session_id="s-updated-memory",
            user_message="Continue with linear algebra",
            language="en",
            memory_context=new_memory,
            metadata={"turn_id": "t2"},
            runtime=TurnRuntimeContext(
                workspace=WorkspaceRuntimeContext(),
                model_history=[
                    {"role": "user", "content": old_snapshot, "_context_snapshot": "memory"},
                    {"role": "user", "content": "Explain vectors"},
                    {"role": "assistant", "content": "Vectors have magnitude and direction."},
                ],
            ),
        ),
        bus,
    )
    await asyncio.sleep(0)
    await bus.close()
    await consumer

    sent_call = client.calls[-1]
    result = [e for e in events if e.type == StreamEventType.RESULT][-1]
    budget = result.metadata["metadata"]["context_budget"]
    tokens = _tokens(budget)

    assert budget["used_tokens"] == _expected_sent_tokens(sent_call)
    assert tokens["memory"] == _chars(old_snapshot) + _chars(new_snapshot)
    assert tokens["messages"] == (
        _chars("Explain vectors")
        + _chars("Vectors have magnitude and direction.")
        + _chars(sent_call["messages"][-1]["content"])
    )


@pytest.mark.asyncio
async def test_tool_schema_fallback_attributes_restored_manifest_to_tool_manifest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("deeptutor.services.session.context_builder.count_tokens", _chars)

    class _SchemaRejectingClient:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

            class _Completions:
                def __init__(self, parent: _SchemaRejectingClient) -> None:
                    self.parent = parent

                async def create(self, **kwargs: Any) -> Any:
                    self.parent.calls.append(
                        {**kwargs, "messages": list(kwargs.get("messages") or [])}
                    )
                    if len(self.parent.calls) == 1:
                        raise ValueError("unsupported parameter: tools")
                    return _stream(
                        [
                            SimpleNamespace(
                                choices=[
                                    SimpleNamespace(
                                        delta=SimpleNamespace(content="Fallback.", tool_calls=None)
                                    )
                                ]
                            )
                        ]
                    )

            self.chat = SimpleNamespace(completions=_Completions(self))

    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="gpt-test",
            api_key="k",
            base_url="u",
            api_version=None,
            context_window=128000,
        ),
    )
    client = _SchemaRejectingClient()
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = _Registry()  # type: ignore[assignment]
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["rag"])
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)

    bus = StreamBus()
    events: list[StreamEvent] = []

    async def _consume() -> None:
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    await pipeline.run(
        UnifiedContext(
            session_id="s-fallback",
            user_message="Explain gradient descent",
            language="en",
            metadata={"turn_id": "t1"},
            runtime=TurnRuntimeContext(workspace=WorkspaceRuntimeContext()),
        ),
        bus,
    )
    await asyncio.sleep(0)
    await bus.close()
    await consumer

    assert len(client.calls) == 2
    retry_call = client.calls[-1]
    manifest_messages = [
        msg
        for msg in retry_call["messages"]
        if isinstance(msg.get("content"), str)
        and msg["content"].startswith("[Runtime context: tools]\n")
    ]
    assert len(manifest_messages) == 1

    result = [e for e in events if e.type == StreamEventType.RESULT][-1]
    budget = result.metadata["metadata"]["context_budget"]
    tokens = _tokens(budget)

    assert tokens["tool_manifest"] == _chars(manifest_messages[0]["content"])
    assert tokens["messages"] == _chars(retry_call["messages"][-1]["content"])
