"""The local CLI stream through DeepTutor's real services and agentic adapters."""

import asyncio
from contextlib import nullcontext
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.agents.loop import agent_loop
from deeptutor.runtime.agentic.client import _ProviderOpenAIAdapter
from deeptutor.services.llm import factory, failover
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import (
    LLMAuthenticationError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    ProviderContextWindowError,
)
from deeptutor.services.llm.provider_core import codex_cli_provider as adapter
from deeptutor.services.llm.provider_core.base import LLMResponse
from deeptutor.services.local_agents import codex

from .test_codex_cli_provider import MESSAGES, TOOLS, Server


@pytest.fixture
def server(tmp_path, monkeypatch):
    stub = Server(tmp_path)
    monkeypatch.setattr(codex, "launch_cli", stub.launch)
    monkeypatch.setattr(adapter, "resolve_cli", lambda name: "codex")
    monkeypatch.setattr(adapter, "local_agents_enabled", lambda: True)
    monkeypatch.setattr(failover, "REGISTRY", failover.ProviderHealthRegistry())
    return stub


@pytest.mark.parametrize("ensure_ascii", [True, False])
def test_answer_handles_every_escape_and_chunk_boundary(ensure_ascii):
    text = '中文 🧑‍🎓 𐍈\n"\\\b\f\r\t\u0000\\u1234/'
    raw = json.dumps({"answer": text, "calls": []}, ensure_ascii=ensure_ascii).replace("/", r"\/")
    for size in range(1, len(raw) + 1):
        decoder = adapter._AnswerStream()
        parts = [decoder.feed(raw[i : i + size]) for i in range(0, len(raw), size)]
        assert b"".join(part.encode() for part in parts) == text.encode()


def test_long_answer_does_not_reparse_its_prefix_or_tool_payload(monkeypatch):
    loads = json.loads
    processed = 0

    def count_chars(value):
        nonlocal processed
        processed += len(value)
        return loads(value)

    monkeypatch.setattr(adapter.json, "loads", count_chars)
    decoder = adapter._AnswerStream()
    assert decoder.feed('{"answer":"') == ""
    for _ in range(10_000):
        assert decoder.feed("a") == "a"
    assert decoder.feed('","calls":[') == ""
    for _ in range(1_000):
        assert decoder.feed("hidden") == ""
    assert processed < 40_000


@pytest.mark.asyncio
@pytest.mark.parametrize("reordered", [True, False])
async def test_completion_supplies_only_missing_answer_tail(server, reordered):
    provider = adapter.CodexCLIProvider(await server.select())
    payload = {"answer": "Part 🧪", "calls": []}
    if reordered:
        payload = {"calls": [], "answer": "Part 🧪"}
    raw = json.dumps(payload)
    server.event("item/agentMessage/delta", itemId="m", delta=raw[: raw.index(r"\u") + 4])
    server.event("item/completed", item={"type": "agentMessage", "id": "m", "text": raw})
    server.event("turn/completed", turn={"status": "completed", "id": "turn"})
    output = AsyncMock()
    reply = await provider.chat_stream(MESSAGES, TOOLS, on_content_delta=output)
    assert reply.content == "Part 🧪" == "".join(c.args[0] for c in output.await_args_list)
    assert output.await_count == (1 if reordered else 2)


@pytest.mark.asyncio
async def test_native_question_request_is_interrupted_not_dispatched(server):
    client = _ProviderOpenAIAdapter(adapter.CodexCLIProvider(await server.select()))
    server.events.append(
        {
            "id": 19,
            "method": "item/tool/requestUserInput",
            "params": {
                "threadId": "thread",
                "turnId": "turn",
                "itemId": "question",
                "questions": [{"id": "private", "question": "private question"}],
            },
        }
    )
    stream = await client.chat.completions.create(messages=MESSAGES, tools=TOOLS, stream=True)
    chunks = []
    with pytest.raises(LLMProviderError) as caught:
        async for chunk in stream:
            chunks.append(chunk)
    assert not chunks and "private" not in str(caught.value)
    assert server.requests[-1] == ("turn/interrupt", {"threadId": "thread", "turnId": "turn"})


@pytest.mark.asyncio
@pytest.mark.parametrize("reasoning", [True, False])
async def test_active_private_stream_keeps_the_agent_loop_alive(server, monkeypatch, reasoning):
    client = _ProviderOpenAIAdapter(adapter.CodexCLIProvider(await server.select()))
    read = codex.CodexSession.read

    async def spaced_read(session):
        frame = await read(session)
        if "method" in frame:
            await asyncio.sleep(0.015)
        return frame

    # The complete private sequence exceeds the idle budget, but no gap does.
    monkeypatch.setattr(codex.CodexSession, "read", spaced_read)
    monkeypatch.setattr(agent_loop, "get_stream_idle_timeout_seconds", lambda: 0.18)
    monkeypatch.setattr(adapter, "get_stream_idle_timeout_seconds", lambda: 0.18)
    if reasoning:
        for _ in range(16):
            server.event("item/reasoning/summaryTextDelta", itemId="r", delta="private")
        server.event("item/agentMessage/delta", itemId="m", delta='{"answer":"ok","calls":[]}')
    else:
        raw = json.dumps(
            {"answer": "", "calls": [{"name": "ask_user", "arguments": '{"q":"private"}'}]}
        )
        for i in range(0, len(raw), 5):
            server.event("item/agentMessage/delta", itemId="m", delta=raw[i : i + 5])
    server.event("turn/completed", turn={"status": "completed", "id": "turn"})
    stream = await client.chat.completions.create(messages=MESSAGES, tools=TOOLS, stream=True)
    try:
        chunks = [c async for c in agent_loop._bounded_stream_chunks(stream)]
    finally:
        await stream.close()
    deltas = [c.choices[0].delta for c in chunks]
    assert all(not getattr(d, "reasoning_content", None) for d in deltas)
    assert "".join(d.content or "" for d in deltas) == ("ok" if reasoning else "")
    assert sum(bool(d.tool_calls) for d in deltas) == (0 if reasoning else 1)
    assert "turn/interrupt" not in dict(server.requests)


@pytest.mark.asyncio
async def test_idle_stream_interrupts_and_never_replays_after_output(server, monkeypatch):
    model = await server.select()
    monkeypatch.setattr(adapter, "get_stream_idle_timeout_seconds", lambda: 0.03)
    server.event("item/agentMessage/delta", itemId="m", delta="visible")
    server.event("item/reasoning/summaryTextDelta", itemId="r", turnId="other", delta="private")
    monkeypatch.setattr(factory, "chain_configured", lambda: False)
    chunks = []
    with pytest.raises(LLMTimeoutError) as caught:
        async for chunk in factory.stream(
            "test", binding="codex_cli", model=model, api_key="", retry_delay=0.001
        ):
            chunks.append(chunk)
    assert chunks == ["visible"] and caught.value.partial_response
    assert [m for m, _ in server.requests].count("turn/start") == 1
    assert "turn/interrupt" in dict(server.requests)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        ({"codexErrorInfo": "usageLimitExceeded"}, "quota_exhausted"),
        ({"codexErrorInfo": "rateLimitExceeded"}, "quota_exhausted"),
        ({"codexErrorInfo": "unauthorized", "message": "quota"}, "login_required"),
        ({"codexErrorInfo": "contextWindowExceeded", "message": "401"}, "context"),
        ({"codexErrorInfo": {"httpConnectionFailed": {"httpStatusCode": 429}}}, "quota_exhausted"),
        ({"code": 401}, "login_required"),
        ({"message": "request 142913 failed", "additionalDetails": "401"}, "unavailable"),
        ({"codexErrorInfo": "badRequest", "message": "429"}, "unavailable"),
    ],
)
def test_rpc_error_uses_protocol_status_before_diagnostics(error, status):
    assert codex.CodexError.from_rpc(error).status == status


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("usageLimit", LLMRateLimitError),
        ("unauthorized", LLMAuthenticationError),
        ("contextWindowExceeded", ProviderContextWindowError),
    ],
)
async def test_error_classification_survives_redaction_in_both_facades(server, code, kind):
    model = await server.select()
    server.event("error", error={"message": f"{code} private"})
    config = LLMConfig(model=model, api_key="", binding="codex_cli", provider_name="codex_cli")
    with pytest.raises(kind) as caught:
        await factory.complete_with_config(config, "test")
    assert "private" not in str(caught.value)
    client = _ProviderOpenAIAdapter(adapter.CodexCLIProvider(model))
    with pytest.raises(kind) as caught:
        await client.chat.completions.create(messages=MESSAGES, stream=False)
    assert "private" not in str(caught.value)
    server.events.insert(
        0,
        {
            "method": "item/agentMessage/delta",
            "params": {"threadId": "thread", "turnId": "turn", "itemId": "m", "delta": "visible"},
        },
    )
    stream = await client.chat.completions.create(messages=MESSAGES, stream=True)
    with pytest.raises(kind) as caught:
        async for _ in stream:
            pass
    assert caught.value.partial_response and not failover.is_switchable(caught.value)
    assert "private" not in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("partial", [False, True])
async def test_services_switch_only_before_output(server, monkeypatch, partial):
    model = await server.select()
    if partial:
        server.event("item/agentMessage/delta", itemId="m", delta="started")
    server.event("error", error={"message": "usageLimit private"})
    primary = LLMConfig(model=model, binding="codex_cli", provider_name="codex_cli", api_key="")
    backup = LLMConfig(model="backup", api_key="")
    fallback = SimpleNamespace(chat_stream_with_retry=AsyncMock(return_value=LLMResponse("backup")))
    monkeypatch.setattr(factory, "chain_configured", lambda: True)
    monkeypatch.setattr(
        factory,
        "chain_from_config",
        lambda config: [
            failover.Candidate("local", "primary", primary),
            failover.Candidate("remote", "alternative", backup),
        ],
    )
    monkeypatch.setattr(
        factory,
        "acquire_runtime_provider",
        lambda config: nullcontext(
            adapter.CodexCLIProvider(model) if config is primary else fallback
        ),
    )
    stream = factory.stream("test", model=model, binding="codex_cli", api_key="")
    if partial:
        assert await anext(stream) == "started"
        with pytest.raises(LLMRateLimitError) as caught:
            await anext(stream)
        assert caught.value.partial_response
        fallback.chat_stream_with_retry.assert_not_awaited()
    else:
        assert [chunk async for chunk in stream] == ["backup"]
        fallback.chat_stream_with_retry.assert_awaited_once()
    assert [m for m, _ in server.requests].count("turn/start") == 1
