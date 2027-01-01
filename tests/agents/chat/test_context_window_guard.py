from __future__ import annotations

import copy
import dataclasses
import json
import logging
from typing import Any

import pytest

from deeptutor.agents.loop.pipeline import CONTEXT_WINDOW_GUARD_RATIO, AgenticLoopPipeline
from deeptutor.agents.loop.request_plan import ContextOverflow
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.session import context_builder, token_encoding
from deeptutor.services.session.context_builder import _count_model_context_tokens, count_tokens

WINDOW = 8192
BUDGET = int(WINDOW * CONTEXT_WINDOW_GUARD_RATIO)


@pytest.fixture(autouse=True)
def offline_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    # Size fixtures and plan requests with the same counter, even during cache warmup.
    monkeypatch.setattr(context_builder, "get_local_encoding", lambda: None)
    monkeypatch.setattr(token_encoding, "model_encoding", lambda model: None)


def _text(tokens: int) -> str:
    """Prose that costs about ``tokens`` under the counter the guard uses."""
    unit = "alpha beta gamma delta "
    per_unit = count_tokens(unit * 100) / 100  # repeated units merge tokens at the seams
    return unit * max(1, round(tokens / per_unit))


def _pipeline() -> AgenticLoopPipeline:
    pipeline = AgenticLoopPipeline(language="en")
    pipeline.llm_config = dataclasses.replace(pipeline.llm_config, context_window=WINDOW)
    return pipeline


def _exec_round(index: int, *, arguments_tokens: int, result_tokens: int) -> list[dict[str, Any]]:
    call_id = f"call-{index}"
    arguments = json.dumps({"command": _text(arguments_tokens)})
    return [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": "exec", "arguments": arguments},
                }
            ],
        },
        {"role": "tool", "tool_call_id": call_id, "content": _text(result_tokens)},
    ]


@pytest.mark.asyncio
async def test_guard_counts_tool_call_arguments_and_trims_oldest_results_first() -> None:
    pipeline = _pipeline()
    messages: list[dict[str, Any]] = [{"role": "user", "content": "Plot the projectile ranges."}]
    for index in range(3):
        messages += _exec_round(index, arguments_tokens=1400, result_tokens=2000)
    arguments_before = [msg["tool_calls"] for msg in messages if msg["role"] == "assistant"]

    recent = copy.deepcopy(messages[-2:])
    plan = await pipeline._guard_context_window(messages, StreamBus())
    assert plan.folded == 2 and plan.shortened == 0
    assert messages[-2:] == recent
    assert messages[-2]["tool_calls"] == arguments_before[-1]
    assert [msg["role"] for msg in messages] == ["user", "user", "user", "assistant", "tool"]
    assert all("task progress" in msg["content"] for msg in messages[1:3])
    assert plan.input_tokens + plan.reserved_output_tokens <= BUDGET


@pytest.mark.asyncio
async def test_guard_counts_the_tool_schemas_the_request_carries() -> None:
    pipeline = _pipeline()
    messages: list[dict[str, Any]] = [{"role": "user", "content": "Summarise the figures."}]
    for index in range(2):
        messages += _exec_round(index, arguments_tokens=10, result_tokens=1500)
    schemas = [
        {
            "type": "function",
            "function": {
                "name": f"tool_{index}",
                "description": _text(1000),
                "parameters": {"type": "object", "properties": {}},
            },
        }
        for index in range(6)
    ]

    plan = await pipeline._guard_context_window(messages, StreamBus(), tool_schemas=schemas)
    assert plan.folded == 1 and plan.shortened == 1
    assert messages[-1]["content"].startswith("[Tool output excerpt]")
    assert plan.input_tokens + plan.reserved_output_tokens <= BUDGET
    fitted = pipeline._estimate_messages_tokens(messages) + _count_model_context_tokens(schemas)
    assert fitted <= BUDGET


def test_estimate_counts_tool_call_arguments_like_history_planning() -> None:
    messages = _exec_round(0, arguments_tokens=1500, result_tokens=20)
    arguments = messages[0]["tool_calls"][0]["function"]["arguments"]

    estimate = AgenticLoopPipeline._estimate_messages_tokens(messages)

    assert estimate >= count_tokens(arguments)
    assert estimate == sum(_count_model_context_tokens(msg) for msg in messages)


@pytest.mark.asyncio
async def test_guard_rejects_when_nothing_is_left_to_trim() -> None:
    pipeline = _pipeline()
    messages = [{"role": "user", "content": _text(BUDGET + 1000)}]
    before = copy.deepcopy(messages)
    with pytest.raises(ContextOverflow):
        await pipeline._guard_context_window(messages, StreamBus())
    assert messages == before


@pytest.mark.asyncio
async def test_guard_leaves_a_request_that_fits_alone(caplog) -> None:
    pipeline = _pipeline()
    messages: list[dict[str, Any]] = [{"role": "user", "content": "Hi"}]
    messages += _exec_round(0, arguments_tokens=50, result_tokens=50)
    before = copy.deepcopy(messages)
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="deeptutor.agents.loop.pipeline"):
        await pipeline._guard_context_window(messages, StreamBus())

    assert messages == before
    assert not caplog.records
