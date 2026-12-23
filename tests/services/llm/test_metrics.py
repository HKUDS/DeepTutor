import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from deeptutor.services.llm import metrics
from deeptutor.services.llm.provider_core.base import LLMResponse
from deeptutor.services.llm.usage_frame import usage_breakdown


def test_provider_cache_dialects():
    assert usage_breakdown(
        {
            "input_tokens": 10,
            "output_tokens": 5,
            "cache_read_input_tokens": 70,
            "cache_creation_input_tokens": 20,
        }
    ) == {
        "prompt_tokens": 100,
        "completion_tokens": 5,
        "total_tokens": 105,
        "cache_read_input_tokens": 70,
        "cache_creation_input_tokens": 20,
    }
    for payload in (
        {
            "prompt_tokens": 100,
            "completion_tokens": 5,
            "prompt_tokens_details": {"cached_tokens": 70},
        },
        {"input_tokens": 100, "output_tokens": 5, "input_tokens_details": NS(cached_tokens=70)},
        {"prompt_tokens": 100, "completion_tokens": 5, "prompt_cache_hit_tokens": 70},
    ):
        result = usage_breakdown(payload)
        assert result["cache_read_input_tokens"] == 70
        assert result["prompt_tokens"] == 100
    assert "cache_read_input_tokens" not in usage_breakdown({"prompt_tokens": 100})
    assert (
        usage_breakdown({"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 0}})[
            "cache_read_input_tokens"
        ]
        == 0
    )


@pytest.mark.parametrize(
    "payload",
    [
        {
            "prompt_tokens": 12000,
            "completion_tokens": 30,
            "prompt_tokens_details": {"cached_tokens": 4000, "cache_write_tokens": 7000},
        },
        NS(
            input_tokens=12000,
            output_tokens=30,
            input_tokens_details=NS(cached_tokens=4000, cache_write_tokens=7000),
        ),
    ],
)
def test_nested_cache_writes_are_included_in_reported_input(payload):
    assert usage_breakdown(payload) == {
        "prompt_tokens": 12000,
        "completion_tokens": 30,
        "total_tokens": 12030,
        "cache_read_input_tokens": 4000,
        "cache_creation_input_tokens": 7000,
    }


def test_reported_zero_cache_writes_are_distinct_from_missing():
    usage = {"prompt_tokens": 100, "cache_read_input_tokens": 60}
    assert "cache_creation_input_tokens" not in usage_breakdown(usage)
    usage["prompt_tokens_details"] = {"cache_write_tokens": 0}
    assert usage_breakdown(usage)["cache_creation_input_tokens"] == 0


@pytest.mark.asyncio
async def test_stream_records_once_and_ignores_usage_trailer_for_generation(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(metrics.time, "perf_counter", lambda: now[0])
    collector = metrics.TurnUsage()
    token = metrics.current_usage.set(collector)
    frame = {
        "prompt_tokens": 100,
        "completion_tokens": 40,
        "prompt_tokens_details": {"cached_tokens": 75},
    }

    async def chunks():
        now[0] = 2
        yield NS(choices=[NS(delta=NS(content="hello"))], usage=None)
        now[0] = 4
        yield NS(choices=[NS(delta=NS(content="world"))], usage=frame)
        now[0] = 8
        yield NS(choices=[], usage=frame)

    async def create(**kwargs):
        return chunks()

    client = NS(chat=NS(completions=NS(create=create)))
    metrics.instrument_client(client, model="m", provider="p")
    try:
        stream = await client.chat.completions.create(stream=True)
        async for _ in stream:
            pass
        await stream.close()
    finally:
        metrics.current_usage.reset(token)
    summary = collector.summary()
    assert summary["total_calls"] == 1
    assert summary["ttft_seconds"] == 2
    assert summary["tokens_per_second"] == 20
    assert summary["cache_hit_rate"] == 0.75
    assert summary["duration_seconds"] == 8


@pytest.mark.asyncio
async def test_collectors_are_isolated_and_nested_instrumentation_does_not_duplicate():
    async def turn(model):
        collector = metrics.TurnUsage()
        token = metrics.current_usage.set(collector)

        async def provider(**kwargs):
            await asyncio.sleep(0)
            return NS(usage={"prompt_tokens": 100, "completion_tokens": 10}, finish_reason="stop")

        async def create(**kwargs):
            return await metrics.measure_provider_call(provider, model=model)

        client = NS(chat=NS(completions=NS(create=create)))
        metrics.instrument_client(client, model=model)
        try:
            await client.chat.completions.create()
        finally:
            metrics.current_usage.reset(token)
        return collector.summary()

    a, b = await asyncio.gather(turn("a"), turn("b"))
    assert a["total_calls"] == b["total_calls"] == 1
    assert a["call_details"][0]["model"] == "a"
    assert b["call_details"][0]["model"] == "b"
    assert a["cache_hit_rate"] is None


def test_cache_rate_is_token_weighted_and_missing_reports_are_not_zero():
    collector = metrics.TurnUsage()
    token = metrics.current_usage.set(collector)
    try:
        for count, read in ((100, 80), (900, 90), (500, None)):
            frame = {"prompt_tokens": count, "completion_tokens": 10}
            if read is not None:
                frame["cache_read_input_tokens"] = read
            metrics.CallMeasurement().finish(NS(usage=frame))
    finally:
        metrics.current_usage.reset(token)
    summary = collector.summary()
    assert summary["cache_hit_rate"] == 0.17
    assert summary["cache_reported_calls"] == 2
    assert summary["ttft_seconds"] is None
    assert summary["tokens_per_second"] is None


def test_cache_only_anthropic_usage_and_malformed_counts():
    assert (
        usage_breakdown({"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 100})[
            "total_tokens"
        ]
        == 100
    )
    assert usage_breakdown({"prompt_tokens": float("inf")}) == {}


class _HeldOpenStream:
    """Yields ``chunks`` then stays open, like a gateway that delays EOF."""

    def __init__(self, chunks, *, eof=False):
        self.chunks, self.eof, self.closed = chunks, eof, False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for chunk in self.chunks:
            yield chunk
        if not self.eof:
            await asyncio.sleep(3600)

    async def close(self):
        self.closed = True


_USAGE = {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}


def _terminal(reason="stop"):
    return NS(choices=[NS(delta=NS(content="answer"), finish_reason=reason)], usage=None)


async def _measure(chunks, *, reads, eof=False):
    collector = metrics.TurnUsage()
    token = metrics.current_usage.set(collector)
    upstream = _HeldOpenStream(chunks, eof=eof)
    try:
        stream = metrics.MeasuredStream(upstream, metrics.CallMeasurement(model="m"))
        iterator = stream.__aiter__()
        if reads is None:
            async for _ in stream:
                pass
        else:
            for _ in range(reads):
                await iterator.__anext__()
        await stream.close()
    finally:
        metrics.current_usage.reset(token)
    assert upstream.closed
    assert len(collector.calls) == 1
    return collector.calls[0]


@pytest.mark.asyncio
async def test_stream_read_to_eof_is_completed():
    call = await _measure([_terminal(), NS(choices=[], usage=_USAGE)], reads=None, eof=True)
    assert call["status"] == "completed"
    assert call["estimated"] is False
    assert call["completion_tokens"] == 3


@pytest.mark.asyncio
async def test_stream_closed_after_finish_reason_and_usage_is_completed():
    call = await _measure([_terminal(), NS(choices=[], usage=_USAGE)], reads=2)
    assert call["status"] == "completed"
    assert call["estimated"] is False
    assert call["prompt_tokens"] == 10
    assert call["completion_tokens"] == 3


@pytest.mark.asyncio
async def test_stream_cancelled_while_waiting_for_usage_trailer_is_completed():
    # labeled_step waits a bounded time for the usage trailer with wait_for,
    # which cancels the pending read when the trailer never comes.
    collector = metrics.TurnUsage()
    token = metrics.current_usage.set(collector)
    upstream = _HeldOpenStream([_terminal()])
    try:
        stream = metrics.MeasuredStream(upstream, metrics.CallMeasurement(model="m"))
        iterator = stream.__aiter__()
        await iterator.__anext__()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(iterator.__anext__(), timeout=0.01)
        await stream.close()
    finally:
        metrics.current_usage.reset(token)
    assert [c["status"] for c in collector.calls] == ["completed"]


@pytest.mark.asyncio
async def test_stream_closed_before_finish_reason_is_interrupted():
    partial = NS(choices=[NS(delta=NS(content="ans"), finish_reason=None)], usage=None)
    call = await _measure([partial, _terminal()], reads=1)
    assert call["status"] == "interrupted"


@pytest.mark.asyncio
async def test_stream_closed_after_error_finish_reason_is_failed():
    call = await _measure([_terminal("error")], reads=1)
    assert call["status"] == "failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["failed", "reported", "partial", "success"])
async def test_error_completion_token_estimation_modes(mode):
    collector = metrics.TurnUsage()
    token = metrics.current_usage.set(collector)

    async def send(**kwargs):
        if mode == "partial":
            await kwargs["on_content_delta"]("1234567")
        if mode == "success":
            return LLMResponse("1234567")
        return LLMResponse(
            "Error: " + "x" * 343,
            finish_reason="error",
            usage={"prompt_tokens": 7, "completion_tokens": 3} if mode == "reported" else {},
        )

    try:
        await metrics.measure_provider_call(
            send,
            model="m1",
            messages=[{"role": "user", "content": "ping"}],
            on_content_delta=AsyncMock(),
        )
    finally:
        metrics.current_usage.reset(token)

    summary = collector.summary()
    call = summary["call_details"][0]
    assert call["status"] == ("completed" if mode == "success" else "failed")
    assert call["estimated"] is (mode != "reported")
    expected = {"failed": 0, "reported": 3, "partial": 2, "success": 2}[mode]
    assert call["completion_tokens"] == summary["completion_tokens"] == expected
    assert call["total_tokens"] == call["prompt_tokens"] + expected


def test_completed_sdk_choices_fallback_estimates_content_and_reasoning():
    collector = metrics.TurnUsage()
    token = metrics.current_usage.set(collector)
    try:
        response = NS(choices=[NS(message=NS(content="1234", reasoning_content="567"))])
        metrics.CallMeasurement(model="m1").finish(response)
    finally:
        metrics.current_usage.reset(token)

    call = collector.summary()["call_details"][0]
    assert call["status"] == "completed"
    assert call["estimated"] is True
    assert call["completion_tokens"] == 2
