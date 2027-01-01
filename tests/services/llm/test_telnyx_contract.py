"""Exercise the Telnyx chat catalog-to-HTTP path without provider calls.

https://developers.telnyx.com/api-reference/openai-chat/create-a-chat-completion-openai-compatible
"""

from __future__ import annotations

import importlib
import json
from typing import Any

import pytest

from deeptutor.runtime.agentic.client import LLMClientConfig, _build_openai_client
from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import LLMAPIError
from deeptutor.services.llm.factory import complete_with_config, stream

URL = "https://api.telnyx.com/v2/ai/openai/chat/completions"
MODEL = "zai-org/GLM-5.3-Flash"
KEY = "test-telnyx-key"


@pytest.fixture
def telnyx(monkeypatch):
    """Answer the SDK's requests at its transport, keeping its real wire format."""
    # Supported SDK releases use either httpx or httpx2.
    base = importlib.import_module("openai._base_client")
    http = getattr(base, "httpx2", None) or base.httpx
    requests: list[Any] = []
    replies: list[tuple[int, str, str]] = []

    async def respond(self, request):
        await request.aread()
        requests.append(request)
        status, content_type, body = replies.pop(0)
        return http.Response(status, headers={"content-type": content_type}, content=body.encode())

    monkeypatch.setattr(http.AsyncHTTPTransport, "handle_async_request", respond)
    return requests, replies


def resolved_config() -> LLMConfig:
    """Resolve a saved Telnyx profile that leaves the base URL blank."""
    profile = {
        "id": "p",
        "binding": "telnyx",
        "base_url": "",
        "api_key": KEY,
        "models": [{"id": "m", "model": MODEL}],
    }
    resolved = resolve_llm_runtime_config(
        catalog={
            "version": 1,
            "services": {
                "llm": {"active_profile_id": "p", "active_model_id": "m", "profiles": [profile]}
            },
        }
    )
    assert resolved.provider_name == "telnyx"
    assert resolved.provider_mode == "gateway"
    return LLMConfig(
        model=resolved.model,
        api_key=resolved.api_key,
        base_url=resolved.base_url,
        effective_url=resolved.effective_url,
        binding=resolved.binding,
        provider_name=resolved.provider_name,
        provider_mode=resolved.provider_mode,
        wire_api=resolved.wire_api,
        api_format=resolved.api_format,
    )


def sse(*deltas: dict[str, Any], finish: str = "stop") -> tuple[int, str, str]:
    choices = [{"index": 0, "delta": delta, "finish_reason": None} for delta in deltas]
    choices.append({"index": 0, "delta": {}, "finish_reason": finish})
    head = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": MODEL}
    events = [f"data: {json.dumps({**head, 'choices': [choice]})}\n\n" for choice in choices]
    return 200, "text/event-stream", "".join(events) + "data: [DONE]\n\n"


def sent(request) -> dict[str, Any]:
    assert request.method == "POST"
    assert str(request.url) == URL
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    # The organization prefix is part of a Telnyx model ID.
    assert body["model"] == MODEL
    return body


@pytest.mark.asyncio
async def test_completion_posts_the_prompt_and_reads_the_answer(telnyx) -> None:
    requests, replies = telnyx
    message = {"role": "assistant", "content": "2x", "reasoning_content": "Power rule."}
    completion = {
        "id": "c",
        "object": "chat.completion",
        "created": 1,
        "model": MODEL,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }
    replies.append((200, "application/json", json.dumps(completion)))

    answer = await complete_with_config(
        resolved_config(),
        prompt="Derivative of x^2?",
        system_prompt="Be brief.",
        temperature=0.2,
        max_tokens=64,
        max_retries=0,
    )

    assert answer == "2x"
    [request] = requests
    body = sent(request)
    assert body["messages"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "Derivative of x^2?"},
    ]
    assert body["temperature"] == 0.2
    assert body["max_tokens"] == 64
    assert not body.get("stream")


@pytest.mark.asyncio
async def test_stream_yields_the_answer_in_order(telnyx) -> None:
    requests, replies = telnyx
    replies.append(sse({"role": "assistant", "content": "The answer "}, {"content": "is 2x."}))

    # No base URL: the registry default must supply it.
    chunks = [
        chunk
        async for chunk in stream(
            "Derivative of x^2?", model=MODEL, api_key=KEY, binding="telnyx", max_retries=0
        )
    ]

    assert "".join(chunks) == "The answer is 2x."
    [request] = requests
    assert sent(request)["stream"] is True


@pytest.mark.asyncio
async def test_streamed_tool_call_is_sent_and_reassembled(telnyx) -> None:
    requests, replies = telnyx
    replies.append(
        sse(
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "search_notes", "arguments": ""},
                    }
                ],
            },
            {"tool_calls": [{"index": 0, "function": {"arguments": '{"query":'}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": '"chain rule"}'}}]},
            finish="tool_calls",
        )
    )
    config = resolved_config()
    tools = [
        {
            "type": "function",
            "function": {
                "name": "search_notes",
                "description": "Search the student's notes",
                "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
            },
        }
    ]
    client = _build_openai_client(
        LLMClientConfig(
            binding=config.binding,
            model=config.model,
            api_key=config.api_key,
            base_url=config.effective_url,
        ),
        disable_ssl_verify=False,
    )

    async with client:
        events = await client.chat.completions.create(
            model=config.model,
            messages=[{"role": "user", "content": "Find the chain rule"}],
            tools=tools,
            tool_choice="auto",
            stream=True,
        )
        choices = [event.choices[0] async for event in events]

    calls = [call for choice in choices for call in choice.delta.tool_calls or []]
    assert (calls[0].id, calls[0].function.name) == ("call_1", "search_notes")
    arguments = "".join(call.function.arguments or "" for call in calls)
    assert json.loads(arguments) == {"query": "chain rule"}
    assert choices[-1].finish_reason == "tool_calls"
    [request] = requests
    body = sent(request)
    assert body["tools"] == tools
    assert body["tool_choice"] == "auto"
    assert body["stream"] is True


@pytest.mark.asyncio
async def test_rejected_key_reports_the_telnyx_error(telnyx) -> None:
    requests, replies = telnyx
    error = {"errors": [{"code": "10009", "title": "Authentication failed"}]}
    replies.append((401, "application/json", json.dumps(error)))

    with pytest.raises(LLMAPIError, match="Authentication failed"):
        await complete_with_config(resolved_config(), prompt="Hello", max_retries=0)

    assert len(requests) == 1
