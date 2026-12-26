"""Regression tests for HTTP status preservation in OpenAICompatProvider retries."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import openai
import pytest

from deeptutor.services.llm.exceptions import LLMOperationPaused
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider

_MESSAGES = [{"role": "user", "content": "ping"}]
_BASE_URL = "https://provider.test/v1"
_CHAT_OK_JSON = {
    "id": "chatcmpl_1",
    "object": "chat.completion",
    "model": "m1",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "hello"},
            "finish_reason": "stop",
        }
    ],
}
_CHAT_SSE_OK = (
    'data: {"id":"chatcmpl_1","object":"chat.completion.chunk","model":"m1",'
    '"choices":[{"index":0,"delta":{"role":"assistant","content":"hello"},"finish_reason":null}]}\n\n'
    'data: {"id":"chatcmpl_1","object":"chat.completion.chunk","model":"m1",'
    '"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
    "data: [DONE]\n\n"
)


@asynccontextmanager
async def _provider_with_transport(
    handler: Callable[[httpx.Request], Awaitable[httpx.Response]],
    *,
    wire_api: str = "chat_completions",
    api_key: str | None = None,
):
    provider = OpenAICompatProvider(
        api_key=api_key,
        api_base=_BASE_URL,
        default_model="m1",
        wire_api=wire_api,
        configure_env=False,
    )
    await provider.aclose()
    async with openai.AsyncOpenAI(
        api_key=api_key or "fixture",
        base_url=_BASE_URL,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        max_retries=0,
    ) as client:
        provider._client = client
        yield provider


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    ("status", "message", "expected_calls"),
    [
        (400, "invalid timeout parameter", 1),
        (400, "invalid parameter", 1),
        (400, "upstream HTTP 503", 1),
        (503, "upstream HTTP 400", 2),
        (408, "request cancelled", 2),
        (429, "slow down", 2),
        (500, "busy", 2),
        (502, "bad gateway", 2),
        (503, "busy", 2),
        (504, "busy", 2),
        (522, "busy", 2),
        (524, "busy", 2),
        (529, "Overloaded", 2),
    ],
)
async def test_chat_completions_http_status_retry_matrix(
    streaming: bool,
    status: int,
    message: str,
    expected_calls: int,
) -> None:
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(status, json={"error": {"message": message, "type": "api_error"}})

    async with _provider_with_transport(handler) as provider:
        if streaming:
            response = await provider.chat_stream_with_retry(
                messages=_MESSAGES, retry_delays=(0.001,)
            )
        else:
            response = await provider.chat_with_retry(messages=_MESSAGES, retry_delays=(0.001,))

    assert response.finish_reason == "error"
    assert response.content is not None
    assert response.content.startswith(f"Error: HTTP {status}: ")
    assert f"HTTP {status}" in response.content
    assert message in response.content
    assert provider._status_code_from_message(response.content) == status
    assert len(calls) == expected_calls


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_http_503_empty_body_retries_and_preserves_status(streaming: bool) -> None:
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(503, text="")

    async with _provider_with_transport(handler) as provider:
        if streaming:
            response = await provider.chat_stream_with_retry(
                messages=_MESSAGES, retry_delays=(0.001,)
            )
        else:
            response = await provider.chat_with_retry(messages=_MESSAGES, retry_delays=(0.001,))

    assert response.finish_reason == "error"
    assert response.content is not None
    assert response.content.startswith("Error calling LLM: HTTP 503: ")
    assert provider._status_code_from_message(response.content) == 503
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_http_503_then_200_recovers(streaming: bool) -> None:
    calls: list[str] = []
    emitted: list[str] = []

    async def on_content_delta(text: str) -> None:
        emitted.append(text)

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if len(calls) == 1:
            return httpx.Response(503, json={"error": {"message": "busy", "type": "api_error"}})
        if streaming:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text=_CHAT_SSE_OK,
            )
        return httpx.Response(200, json=_CHAT_OK_JSON)

    async with _provider_with_transport(handler) as provider:
        if streaming:
            response = await provider.chat_stream_with_retry(
                messages=_MESSAGES,
                on_content_delta=on_content_delta,
                retry_delays=(0.001,),
            )
        else:
            response = await provider.chat_with_retry(messages=_MESSAGES, retry_delays=(0.001,))

    assert len(calls) == 2
    assert response.finish_reason == "stop"
    assert response.content == "hello"
    if streaming:
        assert emitted == ["hello"]


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda req: httpx.ReadTimeout("read timed out", request=req),
        lambda req: httpx.ConnectError("connection reset", request=req),
    ],
)
async def test_chat_completions_transport_errors_still_retry(
    streaming: bool,
    exc_factory: Callable[[httpx.Request], Exception],
) -> None:
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise exc_factory(request)

    async with _provider_with_transport(handler) as provider:
        if streaming:
            response = await provider.chat_stream_with_retry(
                messages=_MESSAGES, retry_delays=(0.001,)
            )
        else:
            response = await provider.chat_with_retry(messages=_MESSAGES, retry_delays=(0.001,))

    assert response.finish_reason == "error"
    assert response.content is not None
    assert response.content.startswith("Error calling LLM: ")
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_stream_callback_http_503_does_not_replay_emitted_output() -> None:
    calls: list[str] = []
    emitted: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_CHAT_SSE_OK,
        )

    async def on_content_delta(text: str) -> None:
        emitted.append(text)
        if len(emitted) == 1:
            httpx.Response(
                503,
                text="busy",
                request=httpx.Request("POST", "https://callback.test"),
            ).raise_for_status()

    async with _provider_with_transport(handler) as provider:
        response = await provider.chat_stream_with_retry(
            messages=_MESSAGES,
            on_content_delta=on_content_delta,
            retry_delays=(0.001,),
        )

    assert len(calls) == 1
    assert emitted == ["hello"]
    assert response.finish_reason == "error"
    assert response.content == "Error: busy"


@pytest.mark.asyncio
async def test_stream_callback_sdk_status_error_does_not_replay_emitted_output() -> None:
    calls: list[str] = []
    emitted: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_CHAT_SSE_OK,
        )

    async def on_content_delta(text: str) -> None:
        emitted.append(text)
        if len(emitted) == 1:
            callback_response = httpx.Response(
                503,
                text="busy",
                request=httpx.Request("POST", "https://callback.test"),
            )
            raise openai.InternalServerError(
                "server error",
                response=callback_response,
                body="busy",
            )

    async with _provider_with_transport(handler) as provider:
        response = await provider.chat_stream_with_retry(
            messages=_MESSAGES,
            on_content_delta=on_content_delta,
            retry_delays=(0.001,),
        )

    assert len(calls) == 1
    assert emitted == ["hello"]
    assert response.finish_reason == "error"
    assert response.content == "Error: busy"


@pytest.mark.asyncio
async def test_single_key_pool_429_combines_key_rotation_and_provider_retry() -> None:
    http_calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        http_calls.append(request.url.path)
        return httpx.Response(429, json={"error": {"message": "slow down", "type": "api_error"}})

    async with _provider_with_transport(handler, api_key="fixture") as provider:
        wrapped_chat = AsyncMock(wraps=provider.chat)
        provider.chat = wrapped_chat  # type: ignore[method-assign]
        response = await provider.chat_with_retry(messages=_MESSAGES, retry_delays=(0.001,))

    assert response.finish_reason == "error"
    assert response.content is not None
    assert response.content.startswith("Error: HTTP 429: ")
    assert provider._status_code_from_message(response.content) == 429
    assert wrapped_chat.await_count == 2
    assert len(http_calls) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    ("status", "message", "expected_calls"),
    [
        (400, "invalid timeout parameter", 1),
        (503, "busy", 2),
    ],
)
async def test_responses_api_http_status_retry(
    streaming: bool,
    status: int,
    message: str,
    expected_calls: int,
) -> None:
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(status, json={"error": {"message": message, "type": "api_error"}})

    async with _provider_with_transport(handler, wire_api="responses") as provider:
        if streaming:
            response = await provider.chat_stream_with_retry(
                messages=_MESSAGES, retry_delays=(0.001,)
            )
        else:
            response = await provider.chat_with_retry(messages=_MESSAGES, retry_delays=(0.001,))

    assert calls == ["/v1/responses"] * expected_calls
    assert response.finish_reason == "error"
    assert response.content is not None
    assert response.content.startswith(f"Error: HTTP {status}: ")
    assert message in response.content
    assert provider._status_code_from_message(response.content) == status


@pytest.mark.asyncio
async def test_responses_stream_create_connection_error_keeps_operation_paused() -> None:
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise httpx.ConnectError("connection reset", request=request)

    async with _provider_with_transport(handler, wire_api="responses") as provider:
        with pytest.raises(LLMOperationPaused):
            await provider.chat_stream_with_retry(messages=_MESSAGES, retry_delays=(0.001,))

    assert calls == ["/v1/responses"]


def test_handle_error_preserves_plain_exception_format_and_truncates_long_body() -> None:
    plain = OpenAICompatProvider._handle_error(RuntimeError("plain boom"))
    assert plain.finish_reason == "error"
    assert plain.content == "Error calling LLM: plain boom"

    long_body = "x" * 700
    response = httpx.Response(
        503,
        text=long_body,
        request=httpx.Request("POST", f"{_BASE_URL}/chat/completions"),
    )
    api_err = openai.InternalServerError("server error", response=response, body=long_body)
    formatted = OpenAICompatProvider._handle_error(api_err)
    assert formatted.finish_reason == "error"
    assert formatted.content == f"Error: HTTP 503: {'x' * 500}"
    assert OpenAICompatProvider._status_code_from_message(formatted.content) == 503
