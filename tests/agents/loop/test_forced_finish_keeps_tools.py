"""The chat loop's forced finish keeps the turn's tools, and never runs them.

Prompt caches key on tools, then system, then messages. Every earlier round
of the turn sent the loop's tool schemas, so a forced-finish request without
them starts with different bytes and re-sends the whole history uncached
(``tool_choice="none"`` measured the same on DeepSeek). The round keeps the
tools and ``tool_choice="auto"``; a tool call it returns anyway is not
dispatched, gets one repair round, then the turn ends with the fallback.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
from deeptutor.agents.loop import agent_loop as agent_loop_mod
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from tests.agents.chat.test_agent_loop import (  # noqa: F401  (autouse fixture)
    _isolated_runtime,
    _llm_chunk,
    _Registry,
    _result,
    _run,
    _ScriptedChatClient,
)

_SEARCH = {"id": "call-0", "name": "web_search", "arguments": json.dumps({"query": "q0"})}
_DSML_SEARCH = (
    '<｜DSML｜invoke name="web_search">'
    '<｜DSML｜parameter name="query" string="true">again'
    "</｜DSML｜parameter></｜DSML｜invoke>"
)


def _forced_finish_pipeline(
    monkeypatch: pytest.MonkeyPatch, client: _ScriptedChatClient
) -> tuple[AgenticChatPipeline, _Registry]:
    """One exploration round, no settlement: the second call is the forced finish."""
    registry = _Registry()
    pipeline = AgenticChatPipeline(language="en")
    pipeline.registry = registry
    pipeline._max_rounds = 1
    monkeypatch.setattr(agent_loop_mod, "MAX_SETTLEMENT_ROUNDS", 0)
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["web_search"])
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)
    return pipeline, registry


def _context() -> UnifiedContext:
    return UnifiedContext(session_id="s1", user_message="Research", enabled_tools=["web_search"])


def _assert_every_tool_call_answered(messages: list[dict[str, Any]]) -> None:
    answered = {m.get("tool_call_id") for m in messages if m.get("role") == "tool"}
    for message in messages:
        for call in message.get("tool_calls") or []:
            assert call["id"] in answered
        state = message.get("_provider_response_state") or {}
        for item in state.get("responses_output_items") or []:
            assert item.get("type") != "function_call"


@pytest.mark.asyncio
async def test_forced_finish_sends_the_same_tools_as_the_previous_round(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _ScriptedChatClient(
        [[_llm_chunk(tool_calls=[_SEARCH])], [_llm_chunk(content="Final answer.")]]
    )
    pipeline, registry = _forced_finish_pipeline(monkeypatch, client)
    context = _context()

    events = await _run(pipeline, context)

    assert client.call_count == 2
    exploring, finish = client.calls
    assert exploring["tools"]
    assert finish["tools"] == exploring["tools"]
    assert finish["tool_choice"] == "auto"
    assert "Stop calling tools" in str(finish["messages"][-1]["content"])
    assert len(registry.executed) == 1
    result = _result(events)
    assert result.metadata["response"] == "Final answer."
    assert result.metadata["completed"] is True
    # The persisted turn records the tools its last request carried (the
    # summarizer replays them for cache identity), and the context budget
    # still counts them.
    assert context.runtime.model_turn["tools"] == finish["tools"]
    budget = result.metadata["metadata"]["context_budget"]
    segments = {segment["key"]: segment["tokens"] for segment in budget["segments"]}
    assert segments["system_tools"] > 0


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", ["native", "native_responses", "dsml", "ask_user"])
async def test_forced_finish_tool_call_is_not_run_and_gets_one_repair_round(
    monkeypatch: pytest.MonkeyPatch, shape: str
) -> None:
    if shape == "dsml":
        stray = _llm_chunk(content=_DSML_SEARCH)
    elif shape == "ask_user":
        stray = _llm_chunk(
            tool_calls=[
                {
                    "id": "call-ask",
                    "name": "ask_user",
                    "arguments": json.dumps({"questions": [{"id": "q", "prompt": "More?"}]}),
                }
            ]
        )
    else:
        call = {"id": "call-1", "name": "web_search", "arguments": '{"query": "again"}'}
        fields = None
        if shape == "native_responses":
            fields = {
                "native_output_items": [
                    {"type": "reasoning", "id": "rs_1", "summary": []},
                    {
                        "type": "function_call",
                        "call_id": "call-1",
                        "name": "web_search",
                        "arguments": '{"query": "again"}',
                    },
                ]
            }
        stray = _llm_chunk(tool_calls=[call], provider_specific_fields=fields)
    client = _ScriptedChatClient(
        [
            [_llm_chunk(tool_calls=[_SEARCH])],
            [stray],
            [_llm_chunk(content="Answer from what I have.")],
        ]
    )
    pipeline, registry = _forced_finish_pipeline(monkeypatch, client)
    context = _context()

    events = await _run(pipeline, context)

    assert client.call_count == 3
    assert [entry["kwargs"]["query"] for entry in registry.executed] == ["q0"]
    assert client.calls[2]["tools"] == client.calls[1]["tools"] == client.calls[0]["tools"]
    repair_messages = client.calls[2]["messages"]
    skipped, repair = repair_messages[-2:]
    assert skipped["role"] == "assistant"
    assert "tool_calls" not in skipped
    assert skipped["content"] == "(Tool call not run: the turn must finish now.)"
    assert repair["role"] == "user"
    assert "not run" in repair["content"]
    _assert_every_tool_call_answered(repair_messages)
    assert not any(
        e.metadata.get("trace_kind") == "ask_user_draft"
        for e in events
        if e.type == StreamEventType.PROGRESS
    )
    result = _result(events)
    assert result.metadata["response"] == "Answer from what I have."
    assert result.metadata["completed"] is True
    # One forced finish is one loop round, repair included.
    assert result.metadata["rounds"] == 2
    _assert_every_tool_call_answered(context.runtime.model_turn["messages"])


@pytest.mark.asyncio
async def test_forced_finish_that_keeps_calling_tools_ends_with_the_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stray = [
        _llm_chunk(
            content="Let me check once more.",
            tool_calls=[{"id": f"call-{i}", "name": "web_search", "arguments": '{"query": "x"}'}],
        )
        for i in (1, 2)
    ]
    client = _ScriptedChatClient([[_llm_chunk(tool_calls=[_SEARCH])], [stray[0]], [stray[1]]])
    pipeline, registry = _forced_finish_pipeline(monkeypatch, client)
    context = _context()

    events = await _run(pipeline, context)

    assert client.call_count == 1 + agent_loop_mod.MAX_FORCED_FINISH_ATTEMPTS
    assert len(registry.executed) == 1
    # The round's own text is kept; only the call is withheld.
    assert client.calls[2]["messages"][-2] == {
        "role": "assistant",
        "content": "Let me check once more.",
    }
    result = _result(events)
    assert result.metadata["response"].startswith("I could not produce a useful response")
    assert result.metadata["completed"] is True
    assert result.metadata["rounds"] == 2
    _assert_every_tool_call_answered(context.runtime.model_turn["messages"])
