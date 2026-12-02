"""Tool loops must send gateway cache breakpoints like the chat loop (#3087).

The research, question and page-index loops run through ``run_labeled_step``
and call the SDK client directly, so they never reach the provider code that
adds ``cache_control``. An ``anthropic/`` model on OpenRouter then cached
nothing on any round of these loops.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.runtime.agentic.labeled_step import run_labeled_step
from deeptutor.runtime.agentic.prompt_caching import apply_gateway_prompt_caching
from deeptutor.runtime.stream_bus import StreamBus

_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "search",
            "parameters": {"type": "object", "properties": {}},
        },
    }
]


def _finish_chunk() -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content="FINISH\nDone.", tool_calls=None),
                finish_reason="stop",
            )
        ],
        usage=None,
    )


async def _async_stream(chunks: list[SimpleNamespace]):
    for chunk in chunks:
        yield chunk


class _RecordingClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        parent = self

        class _Completions:
            async def create(self, **kwargs: Any):
                parent.calls.append(kwargs)
                return _async_stream([_finish_chunk()])

        self.chat = SimpleNamespace(completions=_Completions())


def _conversation() -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": "You are a researcher."},
        {"role": "user", "content": "Find the boiling point of water."},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "web_search", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "100 C at sea level."},
    ]


async def _run_step(client: _RecordingClient, *, model: str, binding: str, messages):
    bus = StreamBus()

    async def _consume() -> None:
        async for _ in bus.subscribe():
            pass

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    try:
        return await run_labeled_step(
            client=client,
            model=model,
            messages=messages,
            completion_kwargs={},
            tool_schemas=_TOOLS,
            allowed_labels=("FINISH", "TOOL", "THINK"),
            final_labels=frozenset({"FINISH"}),
            tool_label="TOOL",
            stream=bus,
            source="research",
            stage="researching",
            iter_meta={"label": "Round 2", "trace_id": "iter-2"},
            binding=binding,
        )
    finally:
        await bus.close()
        await consumer


def _marked(messages: list[dict[str, Any]]) -> list[int]:
    return [
        index
        for index, message in enumerate(messages)
        if isinstance(message.get("content"), list)
        and any(isinstance(b, dict) and "cache_control" in b for b in message["content"])
    ]


@pytest.mark.asyncio
async def test_gateway_claude_round_carries_cache_breakpoints() -> None:
    client = _RecordingClient()
    messages = _conversation()
    original = copy.deepcopy(messages)

    await _run_step(
        client, model="anthropic/claude-sonnet-4.5", binding="openrouter", messages=messages
    )

    sent = client.calls[0]
    # The system prompt and the latest round (the tool result) are marked, so
    # the next round can read everything before it from the cache.
    assert _marked(sent["messages"]) == [0, len(messages) - 1]
    assert sent["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    # The caller's conversation is reused for the next round and stays clean.
    assert messages == original
    assert "cache_control" not in _TOOLS[-1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "binding"),
    [
        # Not an Anthropic model: OpenRouter caches it automatically.
        ("google/gemini-2.5-flash", "openrouter"),
        # Native binding: the Anthropic adapter adds its own breakpoints.
        ("claude-sonnet-4-5", "anthropic"),
        # A binding without prompt caching.
        ("deepseek-v4-flash", "deepseek"),
    ],
)
async def test_other_bindings_get_no_breakpoints(model: str, binding: str) -> None:
    client = _RecordingClient()

    await _run_step(client, model=model, binding=binding, messages=_conversation())

    sent = client.calls[0]
    assert _marked(sent["messages"]) == []
    assert all("cache_control" not in tool for tool in sent["tools"])


def test_helper_ignores_missing_binding() -> None:
    kwargs = {"model": "anthropic/claude-sonnet-4.5", "messages": _conversation()}

    apply_gateway_prompt_caching(kwargs, None)

    assert _marked(kwargs["messages"]) == []
