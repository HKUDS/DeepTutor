"""Contract tests for ``DispatchOutcome.tool_call_statuses``."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.core.tool_protocol import ToolDefinition, ToolParameter, ToolResult
from deeptutor.runtime.agentic.tool_call_stream import ToolCallAccumulator
from deeptutor.runtime.agentic.tool_dispatch import (
    MAX_PARALLEL_TOOL_CALLS,
    dispatch_tool_calls,
)
from deeptutor.runtime.stream_bus import StreamBus


class _Tool:
    def __init__(self, name: str, handler: Any) -> None:
        self.name = name
        self._handler = handler

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=f"Test {self.name}",
            parameters=[
                ToolParameter(name="query", type="string", description="q", required=True),
            ],
        )


class _Registry:
    def __init__(self, tools: dict[str, _Tool]) -> None:
        self._tools = tools

    def get(self, name: str) -> _Tool | None:
        return self._tools.get(name)

    async def execute(self, name: str, event_sink: Any = None, **kwargs: Any) -> ToolResult:
        return await self._tools[name]._handler(**kwargs)


@pytest.mark.asyncio
async def test_dispatch_populates_all_five_tool_call_statuses() -> None:
    async def _handler(**kwargs: Any) -> ToolResult:
        q = kwargs.get("query", "")
        if q == "fail":
            return ToolResult(success=False, content="backend 503")
        if q == "raise":
            raise RuntimeError("boom")
        if q == "empty":
            return ToolResult(success=True, content="")
        return ToolResult(success=True, content=f"ok:{q}")

    registry = _Registry({"web_search": _Tool("web_search", _handler)})
    calls = [
        {"id": "c-ok", "name": "web_search", "arguments": json.dumps({"query": "alpha"})},
        {"id": "c-dup", "name": "web_search", "arguments": json.dumps({"query": "alpha"})},
        {"id": "c-fail", "name": "web_search", "arguments": json.dumps({"query": "fail"})},
        {"id": "c-raise", "name": "web_search", "arguments": json.dumps({"query": "raise"})},
        {"id": "c-missing", "name": "web_search", "arguments": json.dumps({})},
        {"id": "c-empty", "name": "web_search", "arguments": json.dumps({"query": "empty"})},
    ]
    # Add extra calls to exceed MAX_PARALLEL_TOOL_CALLS
    for idx in range(MAX_PARALLEL_TOOL_CALLS - len(calls) + 1):
        calls.append(
            {
                "id": f"c-extra-{idx}",
                "name": "web_search",
                "arguments": json.dumps({"query": f"extra-{idx}"}),
            }
        )

    outcome = await dispatch_tool_calls(
        tool_calls=calls,
        context=UnifiedContext(session_id="s1", user_message="hi"),
        stream=StreamBus(),
        source="deep_research",
        stage="researching",
        iteration_index=0,
        registry=registry,
        empty_tool_result_message="Tool returned no result.",
    )

    assert outcome.tool_call_statuses["c-ok"] == "ok"
    assert outcome.tool_call_statuses["c-dup"] == "duplicate"
    assert outcome.tool_call_statuses["c-fail"] == "error"
    assert outcome.tool_call_statuses["c-raise"] == "error"
    assert outcome.tool_call_statuses["c-missing"] == "error"
    assert outcome.tool_call_statuses["c-empty"] == "empty_content"
    skipped_id = calls[-1]["id"]
    assert outcome.tool_call_statuses[skipped_id] == "skipped"

    # Every returned tool message has a status and carries no internal status field.
    assert len(outcome.tool_messages) == len(calls)
    for msg in outcome.tool_messages:
        assert msg["tool_call_id"] in outcome.tool_call_statuses
        assert set(msg.keys()) == {"role", "tool_call_id", "name", "content"}


@pytest.mark.asyncio
async def test_dispatch_status_reflects_retry_recovery_and_exhaustion() -> None:
    attempts = {"flaky": 0, "always_slow": 0}

    async def _handler(**kwargs: Any) -> ToolResult:
        q = kwargs.get("query", "")
        if q == "flaky":
            attempts["flaky"] += 1
            if attempts["flaky"] == 1:
                raise ConnectionError("transient")
            return ToolResult(success=True, content="recovered")
        attempts["always_slow"] += 1
        await asyncio.sleep(0.05)
        return ToolResult(success=True, content="too late")

    registry = _Registry({"web_search": _Tool("web_search", _handler)})
    outcome = await dispatch_tool_calls(
        tool_calls=[
            {"id": "c-flaky", "name": "web_search", "arguments": json.dumps({"query": "flaky"})},
            {"id": "c-slow", "name": "web_search", "arguments": json.dumps({"query": "slow"})},
        ],
        context=UnifiedContext(session_id="s1", user_message="hi"),
        stream=StreamBus(),
        source="deep_research",
        stage="researching",
        iteration_index=0,
        registry=registry,
        tool_timeout=0.01,
        tool_max_retries=1,
    )

    assert outcome.tool_call_statuses == {"c-flaky": "ok", "c-slow": "error"}
    assert attempts["flaky"] == 2
    assert attempts["always_slow"] == 2


@pytest.mark.asyncio
async def test_dispatch_duplicate_detection_is_key_order_insensitive() -> None:
    calls_seen = 0

    async def _handler(**kwargs: Any) -> ToolResult:
        nonlocal calls_seen
        calls_seen += 1
        return ToolResult(success=True, content="ok")

    registry = _Registry({"web_search": _Tool("web_search", _handler)})
    outcome = await dispatch_tool_calls(
        tool_calls=[
            {"id": "c1", "name": "web_search", "arguments": '{"query": "rag", "limit": 5}'},
            {"id": "c2", "name": "web_search", "arguments": '{"limit": 5, "query": "rag"}'},
        ],
        context=UnifiedContext(session_id="s1", user_message="hi"),
        stream=StreamBus(),
        source="deep_research",
        stage="researching",
        iteration_index=0,
        registry=registry,
    )

    assert calls_seen == 1
    assert outcome.tool_call_statuses == {"c1": "ok", "c2": "duplicate"}


@pytest.mark.asyncio
async def test_dispatch_preserves_public_result_and_empty_error_priority() -> None:
    async def _handler(**kwargs: Any) -> ToolResult:
        q = kwargs.get("query", "")
        if q == "fail_empty":
            return ToolResult(success=False, content="")
        return ToolResult(
            success=True,
            content="private model content",
            sources=[{"title": "private-src"}],
            metadata={"secret": "internal"},
            public_result={
                "content": "public content",
                "sources": [{"title": "public-src"}],
                "metadata": {"safe": True},
            },
        )

    registry = _Registry({"web_search": _Tool("web_search", _handler)})
    bus = StreamBus()
    outcome = await dispatch_tool_calls(
        tool_calls=[
            {"id": "c-fe", "name": "web_search", "arguments": json.dumps({"query": "fail_empty"})},
            {"id": "c-pub", "name": "web_search", "arguments": json.dumps({"query": "pub"})},
        ],
        context=UnifiedContext(session_id="s1", user_message="hi"),
        stream=bus,
        source="deep_research",
        stage="researching",
        iteration_index=0,
        registry=registry,
        empty_tool_result_message="Tool returned no result.",
    )
    await bus.close()
    events = [ev async for ev in bus.subscribe()]
    pub_events = [
        ev
        for ev in events
        if ev.type == StreamEventType.TOOL_RESULT and ev.metadata.get("tool_call_id") == "c-pub"
    ]
    assert len(pub_events) == 1
    assert pub_events[0].content == "public content"
    assert pub_events[0].metadata.get("tool_metadata") == {"safe": True}
    assert outcome.sources == [{"title": "public-src"}]

    assert outcome.tool_call_statuses == {"c-fe": "error", "c-pub": "ok"}
    pub_msg = next(m for m in outcome.tool_messages if m["tool_call_id"] == "c-pub")
    assert pub_msg["content"] == "private model content"


@pytest.mark.asyncio
async def test_dispatch_marks_colliding_blank_and_skipped_conflict_ids_ambiguous() -> None:
    async def _handler(**kwargs: Any) -> ToolResult:
        q = kwargs.get("query", "")
        if q == "bad":
            return ToolResult(success=False, content="FAILED", metadata={"k": "bad"})
        return ToolResult(success=True, content=f"ok:{q}", metadata={"k": q})

    registry = _Registry({"web_search": _Tool("web_search", _handler)})

    # 1. Exact duplicate ID (fail then ok) + whitespace collision through real ToolCallAccumulator
    acc = ToolCallAccumulator()
    acc.feed(
        SimpleNamespace(
            index=0,
            id=" id ",
            function=SimpleNamespace(name="web_search", arguments='{"query": "bad"}'),
        )
    )
    acc.feed(
        SimpleNamespace(
            index=1,
            id="id",
            function=SimpleNamespace(name="web_search", arguments='{"query": "good"}'),
        )
    )
    acc.feed(
        SimpleNamespace(
            index=2,
            id=" y ",
            function=SimpleNamespace(name="web_search", arguments='{"query": "solo"}'),
        )
    )
    accumulated = acc.collected()

    outcome_acc = await dispatch_tool_calls(
        tool_calls=accumulated,
        context=UnifiedContext(session_id="s1", user_message="hi"),
        stream=StreamBus(),
        source="deep_research",
        stage="researching",
        iteration_index=0,
        registry=registry,
    )
    assert outcome_acc.tool_call_statuses[" id "] == "ambiguous"
    assert outcome_acc.tool_call_statuses["id"] == "ambiguous"
    assert outcome_acc.tool_call_statuses[" y "] == "ok"
    assert " id " not in outcome_acc.tool_metadata_by_id
    assert "id" not in outcome_acc.tool_metadata_by_id
    assert outcome_acc.tool_metadata_by_id[" y "] == {"k": "solo"}

    # 2. Exact duplicate ID + blank ID
    outcome_dup = await dispatch_tool_calls(
        tool_calls=[
            {"id": "same", "name": "web_search", "arguments": json.dumps({"query": "bad"})},
            {"id": "same", "name": "web_search", "arguments": json.dumps({"query": "good"})},
            {"id": "   ", "name": "web_search", "arguments": json.dumps({"query": "blank"})},
        ],
        context=UnifiedContext(session_id="s1", user_message="hi"),
        stream=StreamBus(),
        source="deep_research",
        stage="researching",
        iteration_index=0,
        registry=registry,
    )
    assert outcome_dup.tool_call_statuses["same"] == "ambiguous"
    assert outcome_dup.tool_call_statuses["   "] == "ambiguous"
    assert "same" not in outcome_dup.tool_metadata_by_id

    # 3. Executed call + skipped (>15) call sharing the same ID
    cap_calls = [
        {"id": f"c-{i}", "name": "web_search", "arguments": json.dumps({"query": f"q-{i}"})}
        for i in range(MAX_PARALLEL_TOOL_CALLS)
    ]
    cap_calls.append(
        {"id": "c-0", "name": "web_search", "arguments": json.dumps({"query": "overflow"})}
    )
    outcome_cap = await dispatch_tool_calls(
        tool_calls=cap_calls,
        context=UnifiedContext(session_id="s1", user_message="hi"),
        stream=StreamBus(),
        source="deep_research",
        stage="researching",
        iteration_index=0,
        registry=registry,
    )
    assert outcome_cap.tool_call_statuses["c-0"] == "ambiguous"
    assert outcome_cap.tool_call_statuses["c-1"] == "ok"
