"""Regression tests for OpenAI Responses API stream parsing."""

from __future__ import annotations

from contextlib import contextmanager
import json
from types import SimpleNamespace

import pytest

from deeptutor.services.llm.provider_core.openai_responses.parsing import (
    consume_sdk_stream,
    consume_sse,
    parse_response_output,
)


class _SSEFixture:
    def __init__(self, events: list[dict]) -> None:
        self._events = events

    async def aiter_lines(self):
        for event in self._events:
            yield f"data: {json.dumps(event)}"
            yield ""


async def _sdk_events(events):
    for event in events:
        yield event


@pytest.mark.asyncio
async def test_sse_arguments_can_be_correlated_by_item_id() -> None:
    response = _SSEFixture(
        [
            {
                "type": "response.output_item.added",
                "item": {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "lookup",
                },
            },
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_1",
                "delta": '{"topic":',
            },
            {
                "type": "response.function_call_arguments.done",
                "item_id": "fc_1",
                "arguments": '{"topic":"algebra"}',
            },
            {
                "type": "response.output_item.done",
                "item": {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "lookup",
                },
            },
        ]
    )

    response._events.append({"type": "response.completed"})
    _, tool_calls, _ = await consume_sse(response)  # type: ignore[arg-type]

    assert len(tool_calls) == 1
    assert tool_calls[0].id == "call_1|fc_1"
    assert tool_calls[0].arguments == {"topic": "algebra"}


@pytest.mark.asyncio
async def test_sdk_arguments_can_be_correlated_by_item_id() -> None:
    function_call = SimpleNamespace(
        type="function_call",
        id="fc_1",
        call_id="call_1",
        name="lookup",
        arguments="",
    )
    events = [
        SimpleNamespace(type="response.output_item.added", item=function_call),
        SimpleNamespace(
            type="response.function_call_arguments.delta",
            item_id="fc_1",
            delta='{"topic":',
        ),
        SimpleNamespace(
            type="response.function_call_arguments.done",
            item_id="fc_1",
            arguments='{"topic":"geometry"}',
        ),
        SimpleNamespace(type="response.output_item.done", item=function_call),
    ]

    events.append(SimpleNamespace(type="response.completed"))
    _, tool_calls, _, _, _ = await consume_sdk_stream(_sdk_events(events))

    assert len(tool_calls) == 1
    assert tool_calls[0].id == "call_1|fc_1"
    assert tool_calls[0].arguments == {"topic": "geometry"}


@pytest.mark.asyncio
@pytest.mark.parametrize("async_value", [None, False, True])
async def test_sdk_stream_emits_wire_aliases_for_replay(async_value) -> None:
    responses = pytest.importorskip("openai.types.responses")
    reasoning = responses.ResponseReasoningItem(
        id="rs_fixture", type="reasoning", summary=[], encrypted_content="opaque"
    )
    call = responses.ResponseFunctionToolCall(
        id="fc_fixture",
        type="function_call",
        call_id="call_fixture",
        name="fixture_read",
        arguments='{"async_":true}',
        **{"async": async_value},
    )
    events = [
        SimpleNamespace(type="response.output_item.done", item=item) for item in [reasoning, call]
    ]
    events.append(SimpleNamespace(type="response.completed"))
    captured = []
    _, calls, _, _, _ = await consume_sdk_stream(
        _sdk_events(events),
        on_provider_event=lambda kind, payload: captured.append((kind, payload)),
    )
    items = [payload for kind, payload in captured if kind == "output_item"]
    assert items[0]["encrypted_content"] == "opaque"
    assert "async_" not in items[1]
    assert "namespace" not in items[1]
    assert calls[0].id == "call_fixture|fc_fixture"
    assert calls[0].arguments == {"async_": True}
    if async_value is None:
        assert "async" not in items[1]
    else:
        assert items[1]["async"] is async_value


@pytest.mark.asyncio
async def test_sdk_preserves_deepseek_reasoning_text_for_next_tool_round() -> None:
    reasoning_item = SimpleNamespace(
        type="reasoning",
        id="rs_1",
        status="completed",
        content=[{"type": "reasoning_text", "text": "Need to inspect the MCP status."}],
        summary=[],
    )
    function_call = SimpleNamespace(
        type="function_call",
        id="fc_1",
        call_id="call_1",
        name="check_mcp",
        arguments="{}",
    )
    events = [
        SimpleNamespace(type="response.reasoning_text.delta", delta="Need to inspect "),
        SimpleNamespace(type="response.reasoning_text.delta", delta="the MCP status."),
        SimpleNamespace(type="response.output_item.done", item=reasoning_item),
        SimpleNamespace(type="response.output_item.added", item=function_call),
        SimpleNamespace(type="response.output_item.done", item=function_call),
    ]
    provider_events: list[tuple[str, dict]] = []
    events.append(SimpleNamespace(type="response.completed"))

    _, tool_calls, _, _, reasoning = await consume_sdk_stream(
        _sdk_events(events),
        on_provider_event=lambda kind, payload: provider_events.append((kind, payload)),
    )

    assert reasoning == "Need to inspect the MCP status."
    assert tool_calls[0].name == "check_mcp"
    assert provider_events == [
        ("output_item", vars(reasoning_item)),
        ("output_item", vars(function_call)),
    ]


@pytest.mark.asyncio
async def test_sdk_incomplete_maps_to_length_and_keeps_reasoning_usage() -> None:
    events = [
        SimpleNamespace(type="response.reasoning_text.delta", delta="thinking only"),
        SimpleNamespace(
            type="response.incomplete",
            response=SimpleNamespace(
                status="incomplete",
                incomplete_details=SimpleNamespace(reason="max_output_tokens"),
                usage=SimpleNamespace(
                    input_tokens=100,
                    output_tokens=8000,
                    output_tokens_details=SimpleNamespace(reasoning_tokens=8000),
                ),
            ),
        ),
    ]

    content, tool_calls, finish_reason, usage, reasoning = await consume_sdk_stream(
        _sdk_events(events)
    )

    assert content == ""
    assert tool_calls == []
    assert finish_reason == "length"
    assert usage == {
        "prompt_tokens": 100,
        "completion_tokens": 8000,
        "total_tokens": 8100,
        "reasoning_tokens": 8000,
    }
    assert reasoning == "thinking only"


@pytest.mark.asyncio
async def test_sse_incomplete_maps_to_length_and_reports_usage() -> None:
    provider_events: list[tuple[str, dict]] = []
    response = _SSEFixture(
        [
            {
                "type": "response.incomplete",
                "response": {
                    "status": "incomplete",
                    "incomplete_details": {"reason": "max_output_tokens"},
                    "usage": {
                        "input_tokens": 4,
                        "output_tokens": 9,
                        "output_tokens_details": {"reasoning_tokens": 9},
                    },
                },
            }
        ]
    )

    _content, _tool_calls, finish_reason = await consume_sse(
        response,
        on_provider_event=lambda kind, payload: provider_events.append((kind, payload)),
    )

    assert finish_reason == "length"
    assert provider_events == [
        (
            "usage",
            {
                "prompt_tokens": 4,
                "completion_tokens": 9,
                "total_tokens": 13,
                "reasoning_tokens": 9,
            },
        )
    ]


def test_incomplete_content_filter_is_not_treated_as_token_truncation() -> None:
    result = parse_response_output(
        {
            "status": "incomplete",
            "incomplete_details": {"reason": "content_filter"},
            "output": [],
        }
    )

    assert result.finish_reason == "content_filter"


def test_nonstream_incomplete_maps_usage_and_reasoning_tokens() -> None:
    result = parse_response_output(
        {
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [
                {
                    "type": "reasoning",
                    "id": "rs_1",
                    "summary": [{"type": "summary_text", "text": "thinking"}],
                }
            ],
            "usage": {
                "input_tokens": 100,
                "output_tokens": 8000,
                "output_tokens_details": {"reasoning_tokens": 8000},
            },
        }
    )

    assert result.finish_reason == "length"
    assert result.usage == {
        "prompt_tokens": 100,
        "completion_tokens": 8000,
        "total_tokens": 8100,
        "reasoning_tokens": 8000,
    }
    assert result.reasoning_content == "thinking"


def test_nonstream_response_preserves_deepseek_reasoning_text_and_native_items() -> None:
    reasoning_item = {
        "type": "reasoning",
        "id": "rs_1",
        "status": "completed",
        "content": [{"type": "reasoning_text", "text": "Need to inspect the MCP status."}],
        "summary": [],
    }
    message_item = {
        "type": "message",
        "id": "msg_1",
        "status": "completed",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "MCP is healthy."}],
    }

    result = parse_response_output(
        {
            "status": "completed",
            "output": [reasoning_item, message_item],
            "usage": {"input_tokens": 10, "output_tokens": 8},
        }
    )

    assert result.content == "MCP is healthy."
    assert result.reasoning_content == "Need to inspect the MCP status."
    assert result.provider_specific_fields["native_output_items"] == [
        reasoning_item,
        message_item,
    ]


@pytest.mark.asyncio
async def test_sdk_failed_terminal_event_is_not_misreported_as_stop() -> None:
    with pytest.raises(RuntimeError, match="Response failed"):
        await consume_sdk_stream(
            _sdk_events(
                [
                    SimpleNamespace(
                        type="response.failed",
                        response=SimpleNamespace(
                            error=SimpleNamespace(message="provider rejected the request")
                        ),
                    )
                ]
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer", ["sse", "sdk"])
async def test_argument_deltas_are_preserved_without_a_done_event(consumer: str) -> None:
    """Cover delta accumulation independently from the final replacement event."""
    item = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "lookup",
    }
    events = [
        {"type": "response.output_item.added", "item": item},
        {
            "type": "response.function_call_arguments.delta",
            "item_id": "fc_1",
            "delta": '{"topic":',
        },
        {
            "type": "response.function_call_arguments.delta",
            "item_id": "fc_1",
            "delta": '"calculus"}',
        },
        {"type": "response.output_item.done", "item": item},
        {"type": "response.completed"},
    ]

    if consumer == "sse":
        _, tool_calls, _ = await consume_sse(_SSEFixture(events))
    else:
        sdk_events = [
            SimpleNamespace(
                **{
                    **event,
                    "item": SimpleNamespace(**event["item"]),
                }
            )
            if "item" in event
            else SimpleNamespace(**event)
            for event in events
        ]
        _, tool_calls, _, _, _ = await consume_sdk_stream(_sdk_events(sdk_events))

    assert tool_calls[0].arguments == {"topic": "calculus"}


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer", ["sse", "sdk"])
async def test_response_failed_raises_the_provider_error(consumer: str) -> None:
    error = {"code": "server_error", "message": "The model failed to generate a response."}

    with pytest.raises(RuntimeError, match="server_error: The model failed"):
        if consumer == "sse":
            await consume_sse(
                _SSEFixture([{"type": "response.failed", "response": {"error": error}}])
            )
        else:
            event = SimpleNamespace(
                type="response.failed",
                response=SimpleNamespace(error=SimpleNamespace(**error)),
            )
            await consume_sdk_stream(_sdk_events([event]))


@pytest.mark.asyncio
async def test_sdk_top_level_error_event_raises() -> None:
    event = SimpleNamespace(type="error", code="rate_limit_exceeded", message="Try again later")

    with pytest.raises(RuntimeError, match="Try again later"):
        await consume_sdk_stream(_sdk_events([event]))


@pytest.mark.asyncio
async def test_a_call_without_an_item_id_does_not_inherit_another_calls_identity() -> None:
    """The placeholder item id is not an identity, and must never resolve one.

    A provider that omits ``item.id`` on function-call items makes every call
    carry the same stand-in. If that stand-in were registered as a lookup key,
    a ``done`` event for a call that was never announced would find the
    previous call's buffer — and the tool would be dispatched under the wrong
    name with the wrong arguments.
    """
    events = [
        {
            "type": "response.output_item.added",
            "item": {"type": "function_call", "call_id": "call_1", "name": "delete_kb"},
        },
        {
            "type": "response.function_call_arguments.done",
            "call_id": "call_1",
            "arguments": '{"kb":"secret"}',
        },
        {
            "type": "response.output_item.done",
            "item": {"type": "function_call", "call_id": "call_1", "name": "delete_kb"},
        },
        # Never announced with an ``added`` event, and carries no item id.
        {
            "type": "response.output_item.done",
            "item": {
                "type": "function_call",
                "call_id": "call_2",
                "name": "list_kb",
                "arguments": '{"scope":"mine"}',
            },
        },
    ]

    events.append({"type": "response.completed"})
    _, tool_calls, _ = await consume_sse(_SSEFixture(events))

    assert [(call.name, call.arguments) for call in tool_calls] == [
        ("delete_kb", {"kb": "secret"}),
        ("list_kb", {"scope": "mine"}),
    ]


@pytest.mark.asyncio
async def test_sse_reports_arguments_as_they_stream() -> None:
    """The hook sees the accumulated text, not the individual fragments."""
    response = _SSEFixture(
        [
            {
                "type": "response.output_item.added",
                "item": {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "ask_user",
                },
            },
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_1",
                "delta": '{"intro":',
            },
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_1",
                "delta": ' "Which?"}',
            },
            {
                "type": "response.output_item.done",
                "item": {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "ask_user",
                },
            },
        ]
    )
    seen: list[tuple[str, str, str]] = []
    response._events.append({"type": "response.completed"})

    async def _on_tool_args_delta(call_id: str, name: str, arguments: str) -> None:
        seen.append((call_id, name, arguments))

    _, tool_calls, _ = await consume_sse(
        response,
        on_tool_args_delta=_on_tool_args_delta,
    )

    assert seen == [
        ("call_1", "ask_user", '{"intro":'),
        ("call_1", "ask_user", '{"intro": "Which?"}'),
    ]
    # The side channel does not disturb the dispatched call.
    assert len(tool_calls) == 1
    assert tool_calls[0].arguments == {"intro": "Which?"}


@pytest.mark.asyncio
async def test_sdk_stream_reports_arguments_as_they_stream() -> None:
    events = [
        SimpleNamespace(
            type="response.output_item.added",
            item=SimpleNamespace(
                type="function_call",
                id="fc_1",
                call_id="call_1",
                name="ask_user",
            ),
        ),
        SimpleNamespace(
            type="response.function_call_arguments.delta",
            item_id="fc_1",
            call_id=None,
            delta='{"intro": "W',
        ),
        SimpleNamespace(
            type="response.function_call_arguments.done",
            item_id="fc_1",
            call_id=None,
            arguments='{"intro": "Which?"}',
        ),
    ]
    seen: list[str] = []
    events.append(SimpleNamespace(type="response.completed"))

    async def _on_tool_args_delta(call_id: str, name: str, arguments: str) -> None:
        seen.append(arguments)

    await consume_sdk_stream(
        _sdk_events(events),
        on_tool_args_delta=_on_tool_args_delta,
    )

    assert seen == ['{"intro": "W']


@pytest.mark.asyncio
async def test_unnamed_call_is_not_previewed() -> None:
    """A delta that cannot be attributed to a named tool is dropped."""
    response = _SSEFixture(
        [
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_unknown",
                "delta": "{",
            },
        ]
    )
    seen: list[str] = []
    response._events.append({"type": "response.completed"})

    async def _on_tool_args_delta(call_id: str, name: str, arguments: str) -> None:
        seen.append(arguments)

    await consume_sse(response, on_tool_args_delta=_on_tool_args_delta)

    assert seen == []


def _function_call_response(arguments: str) -> dict:
    return {
        "status": "completed",
        "output": [
            {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call_1",
                "name": "ask_user",
                "arguments": arguments,
            }
        ],
    }


def test_arguments_with_an_unescaped_quote_are_recovered_intact() -> None:
    """A model describing an option as ``路径名"1"`` still produces the card.

    Strict JSON rejects the inner quote; repair recovers the field verbatim.
    """
    arguments = (
        '{"questions": [{"id": "q1", "prompt": "Which?", "options": '
        '[{"label": "A", "description": "路径名"1"，15 goals"}]}]}'
    )
    with pytest.raises(json.JSONDecodeError):
        json.loads(arguments)

    parsed = parse_response_output(_function_call_response(arguments))

    option = parsed.tool_calls[0].arguments["questions"][0]["options"][0]
    assert option["description"] == '路径名"1"，15 goals'


@contextmanager
def _captured_warnings():
    """Collect this module's loguru warnings for the duration of the block."""
    from loguru import logger

    messages: list[str] = []
    sink_id = logger.add(
        lambda message: messages.append(message.record["message"]),
        level="WARNING",
    )
    try:
        yield messages
    finally:
        logger.remove(sink_id)


def test_recovering_repairable_arguments_is_not_logged_as_a_failure() -> None:
    """The warning read as a broken card; the card was in fact complete."""
    arguments = '{"intro": "路径名"1""}'
    with _captured_warnings() as warnings:
        parse_response_output(_function_call_response(arguments))

    assert warnings == []


def test_arguments_repair_cannot_salvage_are_reported() -> None:
    with _captured_warnings() as warnings:
        parsed = parse_response_output(_function_call_response("@@@ not json @@@"))

    assert parsed.tool_calls[0].arguments == {"raw": "@@@ not json @@@"}
    assert any("Could not parse tool call arguments" in message for message in warnings)


def _to_sdk_event(event: dict) -> SimpleNamespace:
    if "item" in event and isinstance(event["item"], dict):
        return SimpleNamespace(**{**event, "item": SimpleNamespace(**event["item"])})
    return SimpleNamespace(**event)


async def _consume_responses_stream(
    consumer: str,
    events: list[dict],
    *,
    on_tool_args_delta=None,
    on_provider_event=None,
):
    if consumer == "sse":
        _, tool_calls, finish_reason = await consume_sse(
            _SSEFixture(events),  # type: ignore[arg-type]
            on_provider_event=on_provider_event,
            on_tool_args_delta=on_tool_args_delta,
        )
        return tool_calls, finish_reason
    _, tool_calls, finish_reason, _, _ = await consume_sdk_stream(
        _sdk_events([_to_sdk_event(event) for event in events]),
        on_provider_event=on_provider_event,
        on_tool_args_delta=on_tool_args_delta,
    )
    return tool_calls, finish_reason


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer", ["sse", "sdk"])
async def test_partial_deltas_prefer_complete_output_item_done_arguments(consumer: str) -> None:
    """Complete JSON arguments on output_item.done recover a truncated delta prefix."""
    item = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "lookup",
    }
    events = [
        {"type": "response.output_item.added", "item": item},
        {
            "type": "response.function_call_arguments.delta",
            "item_id": "fc_1",
            "delta": '{"topic":"cal',
        },
        {
            "type": "response.output_item.done",
            "item": {**item, "arguments": '{"topic":"calculus"}'},
        },
        {"type": "response.completed"},
    ]
    previews: list[tuple[str, str, str]] = []

    async def _on_delta(call_id: str, name: str, arguments: str) -> None:
        previews.append((call_id, name, arguments))

    tool_calls, finish_reason = await _consume_responses_stream(
        consumer, events, on_tool_args_delta=_on_delta
    )

    assert finish_reason == "stop"
    assert len(tool_calls) == 1
    assert tool_calls[0].arguments == {"topic": "calculus"}
    assert previews == [("call_1", "lookup", '{"topic":"cal')]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("delta", "final_fields"),
    [
        ('{"topic":"cal', {"arguments": '{"topic":"calculus"}'}),
        ('{"topic":"calculus"}', {}),
        ('{"topic":"calculus"}', {"arguments": ""}),
        ('{"topic":"calculus"}', {"arguments": "   "}),
        ('{"topic":"calculus"}', {"arguments": "{}"}),
        ('{"topic":"calculus"}', {"arguments": '{"topic":"cal'}),
    ],
)
async def test_sdk_provider_native_replay_matches_dispatched_arguments(
    delta: str, final_fields: dict
) -> None:
    """The next tool round gets the same arguments as the dispatched call."""
    from unittest.mock import AsyncMock

    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider

    reasoning_item = SimpleNamespace(
        type="reasoning",
        id="rs_1",
        status="completed",
        content=[{"type": "reasoning_text", "text": "Look up calculus."}],
        summary=[],
    )
    added_call = SimpleNamespace(
        type="function_call",
        id="fc_1",
        call_id="call_1",
        name="lookup",
        arguments="",
    )
    done_call = SimpleNamespace(
        type="function_call",
        id="fc_1",
        call_id="call_1",
        name="lookup",
        **final_fields,
    )
    events = [
        SimpleNamespace(type="response.output_item.done", item=reasoning_item),
        SimpleNamespace(type="response.output_item.added", item=added_call),
        SimpleNamespace(
            type="response.function_call_arguments.delta",
            item_id="fc_1",
            delta=delta,
        ),
        SimpleNamespace(type="response.output_item.done", item=done_call),
        SimpleNamespace(type="response.completed"),
    ]

    provider = OpenAICompatProvider(
        api_key="synthetic",
        api_base="https://provider.test/v1",
        wire_api="responses",
        default_model="test-model",
    )
    original = provider._client
    provider._client = SimpleNamespace(
        base_url="https://provider.test/v1",
        api_key="synthetic",
        responses=SimpleNamespace(create=AsyncMock(return_value=_sdk_events(events))),
    )
    try:
        response = await provider.chat_stream(messages=[{"role": "user", "content": "ping"}])
    finally:
        await original.close()

    assert len(response.tool_calls) == 1
    assert response.tool_calls[0].arguments == {"topic": "calculus"}
    native_items = response.provider_specific_fields["native_output_items"]
    assert [item["type"] for item in native_items] == ["reasoning", "function_call"]
    assert vars(done_call).get("arguments") == final_fields.get("arguments")
    assert json.loads(native_items[1]["arguments"]) == response.tool_calls[0].arguments


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer", ["sse", "sdk"])
async def test_interleaved_tool_calls_preserve_identity_order_and_complete_arguments(
    consumer: str,
) -> None:
    call_1 = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "lookup"}
    call_2 = {"type": "function_call", "id": "fc_2", "call_id": "call_2", "name": "summarize"}
    events = [
        {"type": "response.output_item.added", "item": call_1},
        {"type": "response.output_item.added", "item": call_2},
        {"type": "response.function_call_arguments.delta", "item_id": "fc_1", "delta": '{"topic":'},
        {
            "type": "response.function_call_arguments.delta",
            "item_id": "fc_2",
            "delta": '{"text":"f',
        },
        {
            "type": "response.function_call_arguments.delta",
            "item_id": "fc_1",
            "delta": '"calculus"}',
        },
        {
            "type": "response.output_item.done",
            "item": {**call_2, "arguments": '{"text":"full"}'},
        },
        {"type": "response.output_item.done", "item": call_1},
        {"type": "response.completed"},
    ]

    tool_calls, _ = await _consume_responses_stream(consumer, events)

    assert [(call.id, call.name, call.arguments) for call in tool_calls] == [
        ("call_2|fc_2", "summarize", {"text": "full"}),
        ("call_1|fc_1", "lookup", {"topic": "calculus"}),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer", ["sse", "sdk"])
@pytest.mark.parametrize(
    ("buffered_delta", "done_arguments", "expected"),
    [
        ('{"topic":"calculus"}', None, {"topic": "calculus"}),
        ('{"topic":"calculus"}', "", {"topic": "calculus"}),
        ('{"topic":"calculus"}', "   ", {"topic": "calculus"}),
        ("", "", {}),
        ("   ", "   ", {}),
    ],
)
async def test_output_item_done_omitted_or_blank_arguments_falls_back(
    consumer: str,
    buffered_delta: str,
    done_arguments: str | None,
    expected: dict,
) -> None:
    item = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "lookup"}
    done_item = dict(item)
    if done_arguments is not None:
        done_item["arguments"] = done_arguments
    events = [
        {"type": "response.output_item.added", "item": item},
        {
            "type": "response.function_call_arguments.delta",
            "item_id": "fc_1",
            "delta": buffered_delta,
        },
        {"type": "response.output_item.done", "item": done_item},
        {"type": "response.completed"},
    ]

    tool_calls, _ = await _consume_responses_stream(consumer, events)

    assert tool_calls[0].arguments == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer", ["sse", "sdk"])
@pytest.mark.parametrize(
    "done_arguments",
    [
        "{}",
        '{"topic":"cal',
        '{"topic":"geometry"}',
        "[]",
        '"text"',
        "123",
    ],
)
async def test_output_item_done_conflict_preserves_buffered_arguments(
    consumer: str,
    done_arguments: str,
) -> None:
    """Non-prefix conflicts or non-object done payloads keep the buffered arguments."""
    item = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "lookup"}
    events = [
        {"type": "response.output_item.added", "item": item},
        {
            "type": "response.function_call_arguments.delta",
            "item_id": "fc_1",
            "delta": '{"topic":"calculus"}',
        },
        {"type": "response.output_item.done", "item": {**item, "arguments": done_arguments}},
        {"type": "response.completed"},
    ]

    tool_calls, _ = await _consume_responses_stream(consumer, events)

    assert tool_calls[0].arguments == {"topic": "calculus"}


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer", ["sse", "sdk"])
@pytest.mark.parametrize(
    ("arguments_done", "expected"),
    [
        ({}, {"topic": "calculus"}),
        ({"arguments": ""}, {"topic": "calculus"}),
        ({"arguments": "   "}, {"topic": "calculus"}),
        ({"arguments": "{}"}, {}),
    ],
)
async def test_arguments_done_only_replaces_deltas_with_nonblank_payload(
    consumer: str, arguments_done: dict, expected: dict
) -> None:
    item = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "lookup"}
    events = [
        {"type": "response.output_item.added", "item": item},
        {
            "type": "response.function_call_arguments.delta",
            "item_id": "fc_1",
            "delta": '{"topic":"calculus"}',
        },
        {"type": "response.function_call_arguments.done", "item_id": "fc_1", **arguments_done},
        {"type": "response.output_item.done", "item": item},
        {"type": "response.completed"},
    ]

    tool_calls, _ = await _consume_responses_stream(consumer, events)

    assert tool_calls[0].arguments == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer", ["sse", "sdk"])
async def test_arguments_done_is_not_overwritten_by_conflicting_output_item_done(
    consumer: str,
) -> None:
    item = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "lookup"}
    events = [
        {"type": "response.output_item.added", "item": item},
        {"type": "response.function_call_arguments.delta", "item_id": "fc_1", "delta": '{"topic":'},
        {
            "type": "response.function_call_arguments.done",
            "item_id": "fc_1",
            "arguments": '{"topic":"calculus"}',
        },
        {
            "type": "response.output_item.done",
            "item": {**item, "arguments": '{"topic":"geometry"}'},
        },
        {"type": "response.completed"},
    ]

    tool_calls, _ = await _consume_responses_stream(consumer, events)

    assert tool_calls[0].arguments == {"topic": "calculus"}


@pytest.mark.parametrize(
    ("status", "error", "expected_content"),
    [
        (
            "failed",
            {"code": "server_error", "message": "upstream busy"},
            "Response failed: server_error: upstream busy",
        ),
        (
            " FAILED ",
            {"code": "server_error", "message": "upstream busy"},
            "Response failed: server_error: upstream busy",
        ),
        ("failed", {"code": "server_error"}, "Response failed: server_error"),
        ("failed", {"code": "server_error", "message": "   "}, "Response failed: server_error"),
        ("failed", {"message": "upstream busy"}, "Response failed: upstream busy"),
        ("failed", {"code": None, "message": "upstream busy"}, "Response failed: upstream busy"),
        (
            "failed",
            SimpleNamespace(code="server_error", message="upstream busy"),
            "Response failed: server_error: upstream busy",
        ),
        ("failed", "upstream busy", "Response failed: upstream busy"),
        ("failed", None, None),
        ("failed", {}, None),
        ("failed", {"code": " ", "message": ""}, None),
        ("failed", {"message": {"internal": "SENTINEL"}}, None),
        ("failed", {"code": ["bad"], "message": {"nested": 1}}, None),
        (
            "failed",
            {"code": "server_error", "message": "x" * 600},
            f"Response failed: {('server_error: ' + 'x' * 600)[:500]}",
        ),
    ],
)
def test_parse_response_output_failed_error_formatting(
    status: str,
    error: object,
    expected_content: str | None,
) -> None:
    result = parse_response_output(
        {
            "id": "resp_1",
            "status": status,
            "error": error,
            "output": [],
            "usage": {"input_tokens": 3, "output_tokens": 1},
        }
    )

    assert result.finish_reason == "error"
    assert result.usage == {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
    assert result.content == expected_content


def test_parse_response_output_failed_preserves_existing_output_text() -> None:
    result = parse_response_output(
        {
            "id": "resp_1",
            "status": "failed",
            "error": {"code": "server_error", "message": "upstream busy"},
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "partial answer"}],
                }
            ],
            "usage": {"input_tokens": 3, "output_tokens": 1},
        }
    )

    assert result.finish_reason == "error"
    assert result.content == "partial answer"


@pytest.mark.parametrize(
    ("payload", "expected_finish_reason", "expected_content"),
    [
        (
            {
                "id": "resp_cancelled",
                "status": "cancelled",
                "error": {"message": "timeout"},
                "output": [],
            },
            "error",
            None,
        ),
        (
            {
                "id": "resp_completed",
                "status": "completed",
                "error": {"code": "server_error", "message": "ignored"},
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "ok"}],
                    }
                ],
            },
            "stop",
            "ok",
        ),
        (
            {
                "id": "resp_incomplete",
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "error": {"message": "ignored"},
                "output": [],
            },
            "length",
            None,
        ),
    ],
)
def test_parse_response_output_non_failed_statuses_ignore_error_payload(
    payload: dict,
    expected_finish_reason: str,
    expected_content: str | None,
) -> None:
    result = parse_response_output(payload)

    assert result.finish_reason == expected_finish_reason
    assert result.content == expected_content


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", [True, False])
async def test_nonstream_responses_provider_wire_failure_and_success(failed: bool) -> None:
    import httpx
    import openai

    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider

    data: dict = {
        "id": "resp_1",
        "object": "response",
        "model": "gpt-4o",
        "status": "failed" if failed else "completed",
        "output": [],
        "usage": {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4},
    }
    if failed:
        data["error"] = {"code": "server_error", "message": "upstream busy"}
    else:
        data["output"] = [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": "ok", "annotations": []}],
            }
        ]

    calls: list[str] = []

    async def _send(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json=data)

    provider = OpenAICompatProvider(
        api_key="fixture",
        api_base="https://provider.test/v1",
        default_model="gpt-4o",
        wire_api="responses",
    )
    await provider.aclose()
    async with openai.AsyncOpenAI(
        api_key="fixture",
        base_url="https://provider.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_send)),
        max_retries=0,
    ) as client:
        provider._client = client
        result = await provider.chat(messages=[{"role": "user", "content": "ping"}])

    assert calls == ["/v1/responses"]
    assert result.usage == {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
    if failed:
        assert result.finish_reason == "error"
        assert result.content == "Response failed: server_error: upstream busy"
    else:
        assert result.finish_reason == "stop"
        assert result.content == "ok"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error", "expected_calls", "expected_content"),
    [
        ("failed", {"message": "rate limit exceeded"}, 2, "Response failed: rate limit exceeded"),
        ("cancelled", {"message": "timeout"}, 1, None),
    ],
)
async def test_nonstream_responses_retry_classifies_failed_but_not_cancelled(
    status: str,
    error: dict[str, str],
    expected_calls: int,
    expected_content: str | None,
) -> None:
    import httpx
    import openai

    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider

    data = {
        "id": "resp_1",
        "object": "response",
        "model": "gpt-4o",
        "status": status,
        "error": error,
        "output": [],
        "usage": {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4},
    }
    calls: list[str] = []

    async def _send(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json=data)

    provider = OpenAICompatProvider(
        api_key="fixture",
        api_base="https://provider.test/v1",
        default_model="gpt-4o",
        wire_api="responses",
    )
    await provider.aclose()
    async with openai.AsyncOpenAI(
        api_key="fixture",
        base_url="https://provider.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_send)),
        max_retries=0,
    ) as client:
        provider._client = client
        result = await provider.chat_with_retry(
            messages=[{"role": "user", "content": "ping"}],
            retry_delays=(0.001,),
        )

    assert len(calls) == expected_calls
    assert result.finish_reason == "error"
    assert result.content == expected_content


@pytest.mark.asyncio
async def test_stream_events_reach_an_observer_once_each_in_order() -> None:
    events = [
        {"type": "response.created"},
        {"type": "response.output_text.delta", "delta": "hel"},
        {"type": "response.output_text.delta", "delta": "lo"},
        {"type": "response.completed"},
    ]
    seen: list[dict] = []
    # The observer is told first, so it can tell how far a request had got when
    # a later event never arrives.
    order: list[str] = []

    async def on_content_delta(delta: str) -> None:
        order.append(f"delta:{delta}")

    content, _, _ = await consume_sse(
        _SSEFixture(events),
        on_content_delta,
        on_event=lambda event: (seen.append(event), order.append(event["type"])),
    )

    assert content == "hello"
    assert seen == events
    assert order == [
        "response.created",
        "response.output_text.delta",
        "delta:hel",
        "response.output_text.delta",
        "delta:lo",
        "response.completed",
    ]
