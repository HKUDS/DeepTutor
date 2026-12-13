"""The Anthropic Messages stream needs an explicit terminal event."""

import json

import httpx
import pytest

from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider

anthropic = pytest.importorskip("anthropic")


@pytest.mark.asyncio
@pytest.mark.parametrize("with_callback", [False, True])
@pytest.mark.parametrize("end_at", ["text", "stop_reason", "message_stop"])
async def test_anthropic_stream_completion_requires_message_stop(
    monkeypatch, with_callback, end_at
):
    # The Anthropic SDK changed its transport package in 2.x.
    if issubclass(anthropic.DefaultAsyncHttpxClient, httpx.AsyncClient):
        transport = httpx
    else:
        import httpx2 as transport

    events = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-4-6",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 5, "output_tokens": 0},
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}},
    ]
    if end_at != "text":
        events.extend(
            [
                {"type": "content_block_stop", "index": 0},
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": 1},
                },
            ]
        )
    if end_at == "message_stop":
        events.append({"type": "message_stop"})

    class Body(transport.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            for event in events:
                yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()

        async def aclose(self):
            self.closed = True

    body = Body()
    calls = []

    async def send(request):
        calls.append(request.url.path)
        return transport.Response(200, headers={"content-type": "text/event-stream"}, stream=body)

    deltas = []

    async def emit(text):
        deltas.append(text)

    async with anthropic.AsyncAnthropic(
        api_key="fixture",
        base_url="https://anthropic.test",
        http_client=transport.AsyncClient(transport=transport.MockTransport(send)),
        max_retries=0,
    ) as client:
        monkeypatch.setattr(anthropic, "AsyncAnthropic", lambda **kwargs: client)
        provider = AnthropicProvider(api_key="fixture", default_model="claude-sonnet-4-6")
        result = await provider.chat_stream_with_retry(
            messages=[{"role": "user", "content": "Hello"}],
            on_content_delta=emit if with_callback else None,
            retry_delays=(0.001,),
        )
        assert calls == ["/v1/messages"]
        assert body.closed
        assert deltas == (["Hi"] if with_callback else [])
        if end_at == "message_stop":
            assert result.finish_reason == "stop"
            assert result.content == "Hi"
            assert result.usage["total_tokens"] == 6
        else:
            assert result.finish_reason == "error"
            assert "message_stop" in result.content
