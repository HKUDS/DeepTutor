"""A refused thinking signature is dropped and the request sent once more."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider

REFUSAL = (
    "{'type': 'error', 'error': {'type': 'invalid_request_error', 'message': "
    "'messages.3.content.0: Invalid `signature` in `thinking` block. The block is "
    "bound to a different conversation. Remove the block, or set "
    '`thinking.block_binding.prefix_mismatch_behavior` to "drop_block". Content that '
    "preceded this block when it was created is missing from this request, starting "
    "at `messages.2.content.1`.'}}"
)


class _Refused(Exception):
    def __init__(self, body: str) -> None:
        super().__init__(body)
        self.body = body


def _answer() -> SimpleNamespace:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text="Done")],
        stop_reason="end_turn",
        usage=None,
    )


def _thinking(tag: str) -> dict[str, str]:
    return {"type": "thinking", "thinking": tag, "signature": f"sig-{tag}"}


def _history() -> list[dict[str, Any]]:
    """Two tool rounds; the packet between them was rewritten after round two."""
    return [
        {"role": "user", "content": "that plan sounds good"},
        {
            "role": "assistant",
            "content": "Switching mode.",
            "thinking_blocks": [_thinking("one")],
            "tool_calls": [
                {"id": "call_1", "function": {"name": "mastery_mode", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "switched"},
        {
            "role": "assistant",
            "content": None,
            "thinking_blocks": [
                _thinking("two"),
                {"type": "redacted_thinking", "data": "b3BhcXVl"},
            ],
            "tool_calls": [{"id": "call_2", "function": {"name": "load_tools", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "call_2", "content": "loaded"},
    ]


def _block_types(request: dict[str, Any]) -> list[list[str]]:
    return [
        [block["type"] for block in message["content"]]
        for message in request["messages"]
        if message["role"] == "assistant"
    ]


class _Messages:
    def __init__(self, failures: list[Exception]) -> None:
        self.failures = failures
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> SimpleNamespace:
        self.requests.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        return _answer()

    def stream(self, **kwargs: Any) -> "_Stream":
        self.requests.append(kwargs)
        return _Stream(self.failures.pop(0) if self.failures else None)


class _Stream:
    def __init__(self, failure: Exception | None) -> None:
        self.failure = failure

    async def __aenter__(self) -> "_Stream":
        if self.failure is not None:
            raise self.failure
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    def __aiter__(self) -> "_Stream":
        self.events = iter(
            [
                SimpleNamespace(
                    type="content_block_delta",
                    delta=SimpleNamespace(type="text_delta", text="Done"),
                ),
                SimpleNamespace(type="message_stop", message=_answer()),
            ]
        )
        return self

    async def __anext__(self) -> SimpleNamespace:
        try:
            return next(self.events)
        except StopIteration:
            raise StopAsyncIteration from None


def _provider(failures: list[Exception]) -> tuple[AnthropicProvider, _Messages]:
    provider = AnthropicProvider(api_key="test-key")
    messages = _Messages(failures)
    provider._client = SimpleNamespace(messages=messages)
    return provider, messages


@pytest.mark.asyncio
async def test_refused_signature_is_dropped_from_the_named_message_on() -> None:
    provider, client = _provider([_Refused(REFUSAL)])

    response = await provider.chat(_history(), reasoning_effort="high")

    assert response.content == "Done"
    assert response.finish_reason == "stop"
    first, second = client.requests
    assert _block_types(first) == [
        ["thinking", "text", "tool_use"],
        ["thinking", "redacted_thinking", "tool_use"],
    ]
    # messages.1 came before the rewritten content, so its block still verifies.
    assert _block_types(second) == [["thinking", "text", "tool_use"], ["tool_use"]]
    assert [m["role"] for m in second["messages"]] == [m["role"] for m in first["messages"]]


@pytest.mark.asyncio
async def test_streaming_retries_before_anything_reaches_the_caller() -> None:
    provider, client = _provider([_Refused(REFUSAL)])
    seen: list[str] = []

    async def on_content(text: str) -> None:
        seen.append(text)

    response = await provider.chat_stream(
        _history(), reasoning_effort="high", on_content_delta=on_content
    )

    assert response.content == "Done"
    assert seen == ["Done"]
    assert _block_types(client.requests[1]) == [["thinking", "text", "tool_use"], ["tool_use"]]


@pytest.mark.asyncio
async def test_a_second_refusal_is_reported_not_retried_again() -> None:
    provider, client = _provider([_Refused(REFUSAL), _Refused(REFUSAL)])

    response = await provider.chat(_history(), reasoning_effort="high")

    assert response.finish_reason == "error"
    assert "Invalid `signature`" in (response.content or "")
    assert len(client.requests) == 2


@pytest.mark.asyncio
async def test_other_errors_are_not_retried() -> None:
    provider, client = _provider([_Refused("{'error': {'message': 'overloaded'}}")])

    response = await provider.chat(_history(), reasoning_effort="high")

    assert response.finish_reason == "error"
    assert len(client.requests) == 1


def test_a_turn_left_with_nothing_keeps_a_placeholder() -> None:
    request = {
        "messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": [_thinking("only")]},
        ]
    }
    refusal = _Refused(REFUSAL.replace("messages.3", "messages.1"))

    retry = AnthropicProvider._without_rejected_thinking(request, refusal)

    assert retry is not None
    assert retry["messages"][1]["content"] == [{"type": "text", "text": "(empty)"}]
    assert request["messages"][1]["content"] == [_thinking("only")]


@pytest.mark.asyncio
async def test_signature_failure_after_stream_open_does_not_replay() -> None:
    provider, client = _provider([])
    seen = []

    async def on_content(text: str) -> None:
        seen.append(text)
        raise _Refused(REFUSAL)

    response = await provider.chat_stream(
        _history(), reasoning_effort="high", on_content_delta=on_content
    )
    assert response.finish_reason == "error"
    assert seen == ["Done"]
    assert len(client.requests) == 1
