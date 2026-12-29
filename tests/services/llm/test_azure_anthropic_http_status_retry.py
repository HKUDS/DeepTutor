"""Azure and Anthropic retries must follow the HTTP status, not the wording of the error body."""

from __future__ import annotations

from contextlib import asynccontextmanager
import json

import httpx
import openai
import pytest

from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider
from deeptutor.services.llm.provider_core.azure_openai_provider import AzureOpenAIProvider

anthropic = pytest.importorskip("anthropic")

_MESSAGES = [{"role": "user", "content": "ping"}]
_CLOUDFLARE_502 = (
    "<html>\r\n<head><title>502 Bad Gateway</title></head>\r\n<body>\r\n"
    "<center><h1>502 Bad Gateway</h1></center>\r\n<hr><center>cloudflare</center>\r\n"
    "</body>\r\n</html>\r\n"
)


def _error_json(message: str) -> str:
    return json.dumps({"error": {"message": message, "type": "api_error"}})


@asynccontextmanager
async def _failing_provider(name: str, status: int, body: str, content_type: str = "text/html"):
    """Yield the provider and the requests it sends to an endpoint that always answers ``body``."""
    # The Anthropic SDK changed its transport package in 2.x.
    if name == "azure" or issubclass(anthropic.DefaultAsyncHttpxClient, httpx.AsyncClient):
        transport = httpx
    else:
        import httpx2 as transport

    calls: list[str] = []

    async def handler(request):
        calls.append(request.url.path)
        return transport.Response(status, headers={"content-type": content_type}, text=body)

    if name == "azure":
        provider = AzureOpenAIProvider(api_key="fixture", api_base="https://azure.test")
        sdk = openai.AsyncOpenAI
    else:
        provider = AnthropicProvider(api_key="fixture")
        sdk = anthropic.AsyncAnthropic
    await provider.aclose()
    async with sdk(
        api_key="fixture",
        base_url="https://provider.test",
        http_client=transport.AsyncClient(transport=transport.MockTransport(handler)),
        max_retries=0,
    ) as client:
        provider._client = client
        yield provider, calls


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["azure", "anthropic"])
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    ("status", "body", "expected_calls"),
    [
        (400, _error_json("invalid timeout parameter"), 1),
        (429, _error_json("slow down"), 2),
        (502, _CLOUDFLARE_502, 2),
        (503, _error_json("busy"), 2),
        (503, "", 2),
        (522, "Connection timed out", 2),
        (524, "A timeout occurred", 2),
        (529, _error_json("Overloaded"), 2),
    ],
)
async def test_http_status_decides_retry(
    name: str, streaming: bool, status: int, body: str, expected_calls: int
) -> None:
    async with _failing_provider(name, status, body) as (provider, calls):
        call = provider.chat_stream_with_retry if streaming else provider.chat_with_retry
        response = await call(messages=_MESSAGES, retry_delays=(0.001,))

    assert response.finish_reason == "error"
    assert provider._status_code_from_message(response.content) == status
    assert len(calls) == expected_calls


@pytest.mark.asyncio
async def test_anthropic_error_event_in_open_stream_still_retries() -> None:
    error = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    event = f"event: error\ndata: {json.dumps(error)}\n\n"

    async with _failing_provider("anthropic", 200, event, "text/event-stream") as (provider, calls):
        response = await provider.chat_stream_with_retry(messages=_MESSAGES, retry_delays=(0.001,))

    assert response.finish_reason == "error"
    assert response.content == f"Error: {error}"
    assert len(calls) == 2
