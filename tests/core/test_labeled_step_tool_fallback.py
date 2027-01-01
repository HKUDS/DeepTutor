from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
from openai import AsyncOpenAI
import pytest

from deeptutor.core.stream import StreamEventType
from deeptutor.runtime.agentic.labeled_step import run_labeled_step
from deeptutor.runtime.stream_bus import StreamBus


def _chunk(content: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content=content, tool_calls=None),
                finish_reason=None,
            )
        ],
        usage=None,
    )


async def _async_stream(chunks: list[SimpleNamespace]):
    for chunk in chunks:
        yield chunk


class _ToolRejectingClient:
    def __init__(self, chunks: list[SimpleNamespace]) -> None:
        self.calls: list[dict[str, Any]] = []
        self._chunks = chunks

        class _Completions:
            def __init__(self, parent: _ToolRejectingClient) -> None:
                self.parent = parent

            async def create(self, **kwargs: Any):
                self.parent.calls.append(dict(kwargs))
                if kwargs.get("tools"):
                    raise RuntimeError("Provider error: tools is not supported for this model")
                return _async_stream(self.parent._chunks)

        class _Chat:
            def __init__(self, parent: _ToolRejectingClient) -> None:
                self.completions = _Completions(parent)

        self.chat = _Chat(self)


async def _collect_events(bus: StreamBus, fn) -> tuple[list[Any], Any]:
    events: list[Any] = []

    async def _consume() -> None:
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    try:
        result = await fn()
    finally:
        await bus.close()
        await consumer
    return events, result


@pytest.mark.asyncio
async def test_labeled_step_retries_without_tools_on_provider_schema_error() -> None:
    client = _ToolRejectingClient([_chunk("``FINISH``\nOK")])
    bus = StreamBus()

    async def _run():
        return await run_labeled_step(
            client=client,
            model="deepseek-v4-flash",
            messages=[{"role": "user", "content": "hi"}],
            completion_kwargs={},
            tool_schemas=[
                {
                    "type": "function",
                    "function": {
                        "name": "ask_user",
                        "description": "ask",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ],
            allowed_labels=("FINISH", "TOOL", "THINK", "PAUSE"),
            final_labels=frozenset({"FINISH"}),
            tool_label="TOOL",
            stream=bus,
            source="chat",
            stage="responding",
            iter_meta={"label": "Reasoning", "trace_id": "iter-1"},
        )

    events, result = await _collect_events(bus, _run)

    assert result.label == "FINISH"
    assert result.text == "OK"
    assert client.calls[0]["tools"]
    assert "tools" not in client.calls[1]
    warnings = [
        event
        for event in events
        if event.type == StreamEventType.PROGRESS
        and (event.metadata or {}).get("trace_kind") == "warning"
    ]
    assert warnings


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "completion_kwargs",
    [{}, {"reasoning_effort": "low"}, {"extra_body": {"reasoning_effort": "low", "other": 1}}],
)
async def test_labeled_step_disables_default_reasoning_without_dropping_tools(
    completion_kwargs: dict[str, Any],
) -> None:
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        if payload.get("reasoning_effort") != "none":
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": "On this model, function tools conflict with the default "
                        "'reasoning_effort' in Chat Completions. To disable reasoning in Chat, "
                        "set 'reasoning_effort' to 'none'. For reasoning across tool turns, "
                        "check whether /v1/responses supports your model and settings.",
                        "type": "invalid_request_error",
                    },
                },
            )
        chunk = {
            "id": "chatcmpl-test",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "gpt-6.1-terra",
            "choices": [
                {"index": 0, "delta": {"content": "``FINISH``\nOK"}, "finish_reason": "stop"}
            ],
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
        )

    bus = StreamBus()
    tool_schemas = [
        {
            "type": "function",
            "function": {
                "name": "ask_user",
                "description": "ask",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]

    async with AsyncOpenAI(
        api_key="test-key",
        base_url="https://example.invalid/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        max_retries=0,
    ) as client:

        async def run():
            return await run_labeled_step(
                client=client,
                model="gpt-6.1-terra",
                messages=[{"role": "user", "content": "hi"}],
                completion_kwargs=completion_kwargs,
                tool_schemas=tool_schemas,
                allowed_labels=("FINISH", "TOOL", "THINK", "PAUSE"),
                final_labels=frozenset({"FINISH"}),
                tool_label="TOOL",
                stream=bus,
                source="chat",
                stage="responding",
                iter_meta={"label": "Reasoning", "trace_id": "iter-1"},
            )

        _, result = await _collect_events(bus, run)

    assert result.label == "FINISH"
    assert result.text == "OK"
    assert len(requests) == 2
    assert requests[1] == {**requests[0], "reasoning_effort": "none"}
    assert requests[1]["tools"] == tool_schemas


@pytest.mark.asyncio
async def test_labeled_step_keeps_tools_when_native_stream_rejects_effort() -> None:
    from deeptutor.runtime.agentic.client import _ProviderOpenAIAdapter
    from deeptutor.services.llm.provider_core.base import LLMResponse

    seen = []
    tools = [{"type": "function", "function": {"name": "search"}}]

    class Provider:
        async def chat_stream(self, **kwargs):
            seen.append((kwargs["reasoning_effort"], kwargs["tools"]))
            if len(seen) == 1:
                raise ValueError("reasoning_effort is not supported with tools")
            return LLMResponse(content="``FINISH``\nOK")

    result = await run_labeled_step(
        client=_ProviderOpenAIAdapter(Provider(), "high"),
        model="claude-opus-4-6",
        messages=[{"role": "user", "content": "hi"}],
        completion_kwargs={},
        tool_schemas=tools,
        allowed_labels=("FINISH", "TOOL"),
        final_labels=frozenset({"FINISH"}),
        tool_label="TOOL",
        stream=StreamBus(),
        source="research",
        stage="responding",
        iter_meta={},
    )
    assert seen == [("high", tools), ("", tools)]
    assert result.text == "OK"
