"""Services path fails over through the factory (#2693 P2 integration)."""

from __future__ import annotations

from collections.abc import Callable
import contextlib
from dataclasses import replace
import json
from typing import Any

import httpx
import openai
import pytest

from deeptutor.services.llm import capabilities, factory, failover
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import (
    LLMAPIError,
    LLMError,
    LLMProviderTransportError,
    LLMRateLimitError,
)
from deeptutor.services.llm.provider_core.base import LLMResponse
from deeptutor.services.llm.provider_core.openai_codex_provider import OpenAICodexProvider
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.provider_registry import find_by_name
from tests.services.llm.test_factory_provider_exec import (
    _STALL_RESPONSE,
    _patch_retry_sleep,
    _ScriptedStreamProvider,
)


def _config(model: str) -> LLMConfig:
    return LLMConfig(model=model, api_key="sk-test", base_url="http://127.0.0.1:9/v1")


class _Provider:
    """Fails on the primary, answers on the backup."""

    def __init__(self, *, fail: bool) -> None:
        self.fail = fail
        self.calls = 0

    async def chat_with_retry(self, **kwargs):  # noqa: ANN003
        self.calls += 1
        if self.fail:
            raise LLMRateLimitError("429")
        return LLMResponse(content="answer from backup", finish_reason="stop")

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _reset_registry():
    failover.REGISTRY.reset()
    yield
    failover.REGISTRY.reset()


@pytest.mark.asyncio
async def test_complete_falls_back_to_the_declared_candidate(monkeypatch) -> None:
    primary = failover.Candidate("primary", "m1", _config("m1"))
    backup = failover.Candidate("backup", "m2", _config("m2"))
    providers = {"m1": _Provider(fail=True), "m2": _Provider(fail=False)}

    # The factory imported these names at module scope, so patch its namespace.
    monkeypatch.setattr(factory, "chain_configured", lambda: True)
    # The factory builds the chain from the caller's resolved config plus the
    # catalog's declared fallbacks; stand that in with the two fakes.
    monkeypatch.setattr(
        factory,
        "chain_from_config",
        lambda config, owner_id="anonymous": [primary, backup],
    )

    # The factory resolves a provider per candidate; hand out the matching fake.
    def _acquire(config):
        return contextlib.nullcontext(providers[config.model])

    monkeypatch.setattr(factory, "acquire_runtime_provider", _acquire)

    answer = await factory.complete("hello", model="m1")

    assert answer == "answer from backup" or answer.content == "answer from backup"
    assert providers["m1"].calls == 1
    assert providers["m2"].calls == 1
    # Cooling lasts, so the next call starts on the backup without touching m1.
    answer = await factory.complete("again", model="m1")
    assert providers["m1"].calls == 1
    assert providers["m2"].calls == 2


class _ErrorResponseProvider:
    """Fails the way the real providers do: by *returning* an error response.

    ``OpenAICompatProvider`` / ``AnthropicProvider`` catch SDK exceptions and
    return ``finish_reason="error"`` once ``chat_with_retry`` gives up; they do
    not raise. Failover must still move to the next candidate.
    """

    def __init__(self, *, error: str | None) -> None:
        self.error = error
        self.calls = 0

    def _response(self) -> LLMResponse:
        self.calls += 1
        if self.error is not None:
            return LLMResponse(content=self.error, finish_reason="error")
        return LLMResponse(content="answer from backup", finish_reason="stop")

    async def chat_with_retry(self, **kwargs):  # noqa: ANN003
        return self._response()

    async def chat_stream_with_retry(self, **kwargs):  # noqa: ANN003
        response = self._response()
        if response.finish_reason != "error":
            await kwargs["on_content_delta"](response.content)
        return response

    async def aclose(self) -> None:
        return None


def _install_chain(monkeypatch, providers) -> tuple[failover.Candidate, failover.Candidate]:
    primary = failover.Candidate("primary", "m1", _config("m1"))
    backup = failover.Candidate("backup", "m2", _config("m2"))
    monkeypatch.setattr(factory, "chain_configured", lambda: True)
    monkeypatch.setattr(
        factory,
        "chain_from_config",
        lambda config, owner_id="anonymous": [primary, backup],
    )
    monkeypatch.setattr(
        factory,
        "acquire_runtime_provider",
        lambda config: contextlib.nullcontext(providers[config.model]),
    )
    return primary, backup


# Failure texts as the real providers return them after their own retries.
_SWITCHABLE_ERROR_TEXTS = [
    # OpenAI-compatible 429: the SDK body, without the status code.
    "Error: {'message': 'Rate limit reached for gpt-4o', 'type': 'requests'}",
    # A 503 surfaced through str(exc) by an SDK without a body.
    "Error calling LLM: Error code: 503 - upstream temporarily unavailable",
    "Error: HTTP 520: unknown upstream response",
    "Error: HTTP 524: origin did not respond",
    "Error: HTTP 529: overloaded",
    # Connection failures and the provider's own stream-stall guard.
    "Error calling LLM: Connection error.",
    "Error calling LLM: Request timed out.",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("error_text", _SWITCHABLE_ERROR_TEXTS)
async def test_complete_falls_back_when_the_primary_returns_an_error(
    monkeypatch, error_text: str
) -> None:
    providers = {
        "m1": _ErrorResponseProvider(error=error_text),
        "m2": _ErrorResponseProvider(error=None),
    }
    primary, _backup = _install_chain(monkeypatch, providers)

    answer = await factory.complete("hello", model="m1")

    assert answer == "answer from backup"
    assert providers["m1"].calls == 1
    assert providers["m2"].calls == 1
    assert failover.REGISTRY.state_for(failover.current_owner(), primary) == "cooling"


@pytest.mark.asyncio
@pytest.mark.parametrize("error_text", _SWITCHABLE_ERROR_TEXTS)
async def test_stream_falls_back_when_the_primary_returns_an_error(
    monkeypatch, error_text: str
) -> None:
    providers = {
        "m1": _ErrorResponseProvider(error=error_text),
        "m2": _ErrorResponseProvider(error=None),
    }
    primary, _backup = _install_chain(monkeypatch, providers)

    chunks = [chunk async for chunk in factory.stream("hello", model="m1")]

    assert "".join(chunks) == "answer from backup"
    assert providers["m2"].calls == 1
    assert failover.REGISTRY.state_for(failover.current_owner(), primary) == "cooling"


@pytest.mark.asyncio
async def test_a_request_error_is_not_retried_on_the_fallback(monkeypatch) -> None:
    """A malformed request fails the same way everywhere; surface it."""
    providers = {
        "m1": _ErrorResponseProvider(
            error="Error: {'message': \"Invalid value for 'temperature'\", 'type': 'invalid_request_error'}"
        ),
        "m2": _ErrorResponseProvider(error=None),
    }
    primary, _backup = _install_chain(monkeypatch, providers)

    with pytest.raises(LLMAPIError, match="temperature"):
        await factory.complete("hello", model="m1")

    assert providers["m2"].calls == 0
    assert failover.REGISTRY.state_for(failover.current_owner(), primary) == "closed"


@pytest.mark.asyncio
async def test_partial_stream_error_reaches_reader_without_splicing(monkeypatch):
    primary = _ErrorResponseProvider(error=_SWITCHABLE_ERROR_TEXTS[0])
    backup = _ErrorResponseProvider(error=None)

    async def interrupted(**kwargs):
        await kwargs["on_content_delta"]("partial answer")
        return primary._response()

    monkeypatch.setattr(primary, "chat_stream_with_retry", interrupted)
    _install_chain(monkeypatch, {"m1": primary, "m2": backup})
    chunks = []
    from deeptutor.services.llm.exceptions import LLMError

    with pytest.raises(LLMError) as exc:
        async for chunk in factory.stream("hello", model="m1"):
            chunks.append(chunk)
    assert chunks == ["partial answer"]
    assert exc.value.partial_response
    assert backup.calls == 0


def _codex_primary(monkeypatch, failure: Callable[[], Exception], *, delta: str | None = None):
    """A real Codex provider whose request raises ``failure()`` before returning.

    ``chat_with_retry`` turns the raise into ``finish_reason="error"``; only the
    request itself is stubbed, so the retry wrapper and factory run unchanged.
    """
    provider = OpenAICodexProvider()
    calls: list[int] = []

    async def _call_codex(  # noqa: ANN003
        messages, tools, model, reasoning_effort, tool_choice, on_content_delta=None, **kwargs
    ):
        calls.append(1)
        if delta is not None and on_content_delta is not None:
            await on_content_delta(delta)
        raise failure()

    monkeypatch.setattr(provider, "_call_codex", _call_codex)
    return provider, calls


def _codex_transport_error() -> Exception:
    return LLMProviderTransportError("Codex transport request failed.")


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_codex_transport_error_without_retries_falls_back(monkeypatch, streaming) -> None:
    """#3341 follow-up: the transport category must survive the error response."""
    primary_provider, calls = _codex_primary(monkeypatch, _codex_transport_error)
    backup = _ErrorResponseProvider(error=None)
    primary, _backup = _install_chain(monkeypatch, {"m1": primary_provider, "m2": backup})

    assert await _run_factory(streaming, model="m1", max_retries=0) == "answer from backup"
    assert len(calls) == 1
    assert backup.calls == 1
    assert failover.REGISTRY.state_for(failover.current_owner(), primary) == "cooling"


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_transport_error_still_falls_back_after_retries_are_exhausted(
    monkeypatch, streaming
) -> None:
    # A bare socket reset is retried by the wrapper, and its text carries no
    # marker the factory could re-derive the category from.
    sleeps = _patch_retry_sleep(monkeypatch)
    primary_provider, calls = _codex_primary(
        monkeypatch, lambda: ConnectionResetError("peer reset")
    )
    backup = _ErrorResponseProvider(error=None)
    primary, _backup = _install_chain(monkeypatch, {"m1": primary_provider, "m2": backup})

    assert await _run_factory(streaming, model="m1", max_retries=1) == "answer from backup"
    assert len(calls) == 2
    assert len(sleeps) == 1
    assert backup.calls == 1
    assert failover.REGISTRY.state_for(failover.current_owner(), primary) == "cooling"


@pytest.mark.asyncio
async def test_codex_transport_error_after_partial_output_does_not_switch(monkeypatch) -> None:
    primary_provider, _calls = _codex_primary(
        monkeypatch, _codex_transport_error, delta="partial answer"
    )
    backup = _ErrorResponseProvider(error=None)
    _install_chain(monkeypatch, {"m1": primary_provider, "m2": backup})

    chunks = []
    with pytest.raises(LLMError) as exc:
        async for chunk in factory.stream("hello", model="m1", max_retries=0):
            chunks.append(chunk)
    assert chunks == ["partial answer"]
    assert exc.value.partial_response
    assert backup.calls == 0


class _InvalidRequestError(Exception):
    status_code = 400


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_codex_non_transport_error_is_not_switched(monkeypatch, streaming) -> None:
    primary_provider, calls = _codex_primary(
        monkeypatch, lambda: _InvalidRequestError("invalid temperature")
    )
    backup = _ErrorResponseProvider(error=None)
    primary, _backup = _install_chain(monkeypatch, {"m1": primary_provider, "m2": backup})

    with pytest.raises(LLMAPIError, match="invalid temperature"):
        await _run_factory(streaming, model="m1", max_retries=0)
    assert len(calls) == 1
    assert backup.calls == 0
    assert failover.REGISTRY.state_for(failover.current_owner(), primary) == "closed"


def _bound_config(
    binding: str,
    model: str,
    *,
    api_format: str = "auto",
    wire_api: str = "chat_completions",
) -> LLMConfig:
    return LLMConfig(
        model=model,
        api_key="sk-test",
        binding=binding,
        provider_name=binding,
        base_url="https://provider.test/v1",
        effective_url="https://provider.test/v1",
        api_format=api_format,
        wire_api=wire_api,
    )


class _CapturingProvider:
    """Records kwargs seen by each candidate attempt across complete/stream."""

    def __init__(self, *, error: str | None = None, answer: str = "ok") -> None:
        self.error = error
        self.answer = answer
        self.seen_kwargs: list[dict[str, Any]] = []

    def _next_response(self, kwargs: dict[str, Any]) -> LLMResponse:
        self.seen_kwargs.append(dict(kwargs))
        if self.error is not None:
            return LLMResponse(content=self.error, finish_reason="error")
        return LLMResponse(content=self.answer, finish_reason="stop")

    async def chat_with_retry(self, **kwargs):  # noqa: ANN003
        return self._next_response(kwargs)

    async def chat_stream_with_retry(self, **kwargs):  # noqa: ANN003
        response = self._next_response(kwargs)
        if response.finish_reason != "error":
            await kwargs["on_content_delta"](response.content)
        return response

    async def aclose(self) -> None:
        return None


def _install_custom_chain(
    monkeypatch,
    configs: list[LLMConfig],
    providers: dict[tuple[str, str], Any],
) -> list[failover.Candidate]:
    candidates = [
        failover.Candidate(f"cand-{idx}", f"{cfg.binding}:{cfg.model}", cfg)
        for idx, cfg in enumerate(configs)
    ]
    monkeypatch.setattr(factory, "get_llm_config", lambda: configs[0])
    monkeypatch.setattr(factory, "chain_configured", lambda: True)
    monkeypatch.setattr(
        factory,
        "chain_from_config",
        lambda config, owner_id="anonymous": [
            replace(candidates[0], config=config),
            *candidates[1:],
        ],
    )
    monkeypatch.setattr(
        factory,
        "acquire_runtime_provider",
        lambda cfg: contextlib.nullcontext(providers[(cfg.binding, cfg.model)]),
    )
    return candidates


async def _run_factory(streaming: bool, **kwargs: Any) -> str:
    if streaming:
        return "".join([chunk async for chunk in factory.stream("ping", **kwargs)])
    return await factory.complete("ping", **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
async def test_response_format_filtered_per_failover_candidate(
    monkeypatch, streaming: bool, reverse: bool
) -> None:
    first = _bound_config("openai", "gpt-4o")
    second = _bound_config("deepseek", "deepseek-reasoner")
    if reverse:
        first, second = second, first
    providers = {
        (first.binding, first.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
        (second.binding, second.model): _CapturingProvider(error=None),
    }
    _install_custom_chain(monkeypatch, [first, second], providers)

    tools = [{"type": "function", "function": {"name": "ping", "parameters": {}}}]
    result = await _run_factory(
        streaming,
        response_format={"type": "json_object"},
        tools=tools,
        temperature=0.2,
        max_retries=0,
    )

    assert result == "ok"
    gpt_kwargs = providers[("openai", "gpt-4o")].seen_kwargs[0]
    ds_kwargs = providers[("deepseek", "deepseek-reasoner")].seen_kwargs[0]
    assert gpt_kwargs.get("response_format") == {"type": "json_object"}
    assert "response_format" not in ds_kwargs
    assert gpt_kwargs["tools"] == tools and ds_kwargs["tools"] == tools
    assert gpt_kwargs["temperature"] == 0.2 and ds_kwargs["temperature"] == 0.2


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_response_format_preserved_when_primary_is_cooling(
    monkeypatch, streaming: bool
) -> None:
    primary = _bound_config("deepseek", "deepseek-reasoner")
    backup = _bound_config("openai", "gpt-4o")
    providers = {
        (primary.binding, primary.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
        (backup.binding, backup.model): _CapturingProvider(error=None),
    }
    _install_custom_chain(monkeypatch, [primary, backup], providers)

    fmt = {"type": "json_object"}
    assert await _run_factory(streaming, response_format=fmt, max_retries=0) == "ok"
    # Second request skips the cooling primary and goes straight to the backup.
    assert await _run_factory(streaming, response_format=fmt, max_retries=0) == "ok"

    assert len(providers[(primary.binding, primary.model)].seen_kwargs) == 1
    backup_calls = providers[(backup.binding, backup.model)].seen_kwargs
    assert len(backup_calls) == 2
    assert all(call.get("response_format") == fmt for call in backup_calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse", [False, True])
async def test_response_format_uses_candidate_binding_for_same_model_name(
    monkeypatch, reverse: bool
) -> None:
    model = "claude-3-5-sonnet-20241022"
    proxy = _bound_config("openai", model, api_format="openai_chat")
    native = _bound_config("anthropic", model, api_format="anthropic")
    first, second = (native, proxy) if reverse else (proxy, native)
    providers = {
        (first.binding, first.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
        (second.binding, second.model): _CapturingProvider(error=None),
    }
    _install_custom_chain(monkeypatch, [first, second], providers)

    result = await factory.complete(
        "ping",
        response_format={"type": "json_object"},
        max_retries=0,
    )

    assert result == "ok"
    assert providers[("openai", model)].seen_kwargs[0].get("response_format") == {
        "type": "json_object"
    }
    assert "response_format" not in providers[("anthropic", model)].seen_kwargs[0]


@pytest.mark.asyncio
async def test_response_format_three_candidate_chain_and_omitted_case(monkeypatch) -> None:
    c1 = _bound_config("openai", "gpt-4o")
    c2 = _bound_config("deepseek", "deepseek-reasoner")
    c3 = _bound_config("openai", "gpt-4o-mini")
    providers = {
        (c1.binding, c1.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
        (c2.binding, c2.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[1]),
        (c3.binding, c3.model): _CapturingProvider(error=None),
    }
    _install_custom_chain(monkeypatch, [c1, c2, c3], providers)

    schema_fmt = {
        "type": "json_schema",
        "json_schema": {"name": "quiz", "schema": {"type": "object"}},
    }
    assert await factory.complete("ping", response_format=schema_fmt, max_retries=0) == "ok"
    assert providers[(c1.binding, c1.model)].seen_kwargs[0].get("response_format") == schema_fmt
    assert "response_format" not in providers[(c2.binding, c2.model)].seen_kwargs[0]
    assert providers[(c3.binding, c3.model)].seen_kwargs[0].get("response_format") == schema_fmt

    # Calling without response_format never synthesizes one on any candidate.
    failover.REGISTRY.reset()
    assert await factory.complete("ping", max_retries=0) == "ok"
    for cfg in (c1, c2, c3):
        assert "response_format" not in providers[(cfg.binding, cfg.model)].seen_kwargs[-1]


@pytest.mark.asyncio
async def test_response_format_respects_runtime_disable_on_backup(monkeypatch) -> None:
    monkeypatch.setattr(capabilities, "_RUNTIME_DISABLED_RESPONSE_FORMAT", set())
    capabilities.disable_response_format_at_runtime("openai", "gpt-4o-mini")

    primary = _bound_config("openai", "gpt-4o")
    backup = _bound_config("openai", "gpt-4o-mini")
    providers = {
        (primary.binding, primary.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
        (backup.binding, backup.model): _CapturingProvider(error=None),
    }
    _install_custom_chain(monkeypatch, [primary, backup], providers)

    assert (
        await factory.complete("ping", response_format={"type": "json_object"}, max_retries=0)
        == "ok"
    )
    assert providers[(primary.binding, primary.model)].seen_kwargs[0].get("response_format") == {
        "type": "json_object"
    }
    assert "response_format" not in providers[(backup.binding, backup.model)].seen_kwargs[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse", [False, True])
async def test_failover_response_format_wire_payload(monkeypatch, reverse: bool) -> None:
    first = _bound_config("openai", "gpt-4o", wire_api="chat_completions")
    second = _bound_config("deepseek", "deepseek-reasoner", wire_api="chat_completions")
    if reverse:
        first, second = second, first

    seen_has_format: dict[str, list[bool]] = {}

    async def _send(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model = body["model"]
        seen_has_format.setdefault(model, []).append("response_format" in body)
        if model == first.model:
            return httpx.Response(503, json={"error": {"message": "HTTP 503"}})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "model": model,
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    providers: dict[tuple[str, str], OpenAICompatProvider] = {}
    async with openai.AsyncOpenAI(
        api_key="sk-test",
        base_url="https://provider.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_send)),
        max_retries=0,
    ) as client:
        for cfg in (first, second):
            provider = OpenAICompatProvider(
                api_key="sk-test",
                api_base=cfg.base_url,
                default_model=cfg.model,
                provider_name=cfg.binding,
                spec=find_by_name(cfg.binding),
                wire_api="chat_completions",
                configure_env=False,
            )
            await provider.aclose()
            provider._client = client
            providers[(cfg.binding, cfg.model)] = provider

        _install_custom_chain(monkeypatch, [first, second], providers)
        result = await factory.complete(
            "ping",
            response_format={"type": "json_object"},
            max_retries=0,
        )

    assert result == "ok"
    assert set(seen_has_format) == {"gpt-4o", "deepseek-reasoner"}
    assert all(seen_has_format["gpt-4o"])
    assert not any(seen_has_format["deepseek-reasoner"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("delta_kind", "delta_text", "expected_chunks"),
    [
        ("content", "Hel", ["Hel"]),
        ("reasoning", "plan", ["<think>", "plan"]),
    ],
)
async def test_stream_failover_does_not_retry_primary_or_switch_after_partial_output(
    monkeypatch,
    delta_kind: str,
    delta_text: str,
    expected_chunks: list[str],
) -> None:
    sleeps = _patch_retry_sleep(monkeypatch)
    primary = _ScriptedStreamProvider(
        [
            ([(delta_kind, delta_text)], _STALL_RESPONSE),
            ([("content", "Hello")], LLMResponse(content="Hello", finish_reason="stop")),
        ],
        default_model="m1",
    )
    backup = _ScriptedStreamProvider(
        [([("content", "from backup")], LLMResponse(content="from backup", finish_reason="stop"))],
        default_model="m2",
    )
    _install_chain(monkeypatch, {"m1": primary, "m2": backup})

    chunks: list[str] = []
    with pytest.raises(LLMError) as exc:
        async for chunk in factory.stream("hello", model="m1", max_retries=1, retry_delay=0.5):
            chunks.append(chunk)

    assert chunks == expected_chunks
    assert exc.value.partial_response is True
    assert primary.calls == 1
    assert backup.calls == 0
    assert sleeps == []


@pytest.mark.asyncio
async def test_stream_failover_retries_primary_once_then_switches_before_output(
    monkeypatch,
) -> None:
    sleeps = _patch_retry_sleep(monkeypatch)
    primary = _ScriptedStreamProvider([([], _STALL_RESPONSE)], default_model="m1")
    backup = _ScriptedStreamProvider(
        [
            (
                [("content", "Hello from backup")],
                LLMResponse(content="Hello from backup", finish_reason="stop"),
            )
        ],
        default_model="m2",
    )
    _install_chain(monkeypatch, {"m1": primary, "m2": backup})

    chunks = [
        chunk async for chunk in factory.stream("hello", model="m1", max_retries=2, retry_delay=0.5)
    ]

    assert "".join(chunks) == "Hello from backup"
    assert primary.calls == 2
    assert backup.calls == 1
    assert sleeps == [0.5]


@pytest.mark.asyncio
async def test_codex_exhausted_transport_error_stays_switchable_before_output(
    monkeypatch,
) -> None:
    from unittest.mock import patch

    from deeptutor.services.llm.exceptions import LLMProviderTransportError
    from deeptutor.services.llm.provider_core.openai_codex_provider import OpenAICodexProvider

    provider = OpenAICodexProvider()
    error = LLMProviderTransportError("Codex transport request failed.")
    with patch.object(provider, "chat", side_effect=error):
        result = await provider.chat_with_retry(
            messages=[{"role": "user", "content": "ping"}], retry_delays=()
        )

    assert result.finish_reason == "error"
    assert result.provider_specific_fields == {"error_category": "transport"}

    with pytest.raises(LLMProviderTransportError) as exc_info:
        factory._raise_for_error_response(result, provider, "openai_codex")
    assert failover.is_switchable(exc_info.value) is True

    with pytest.raises(LLMProviderTransportError) as partial_info:
        factory._raise_for_error_response(result, provider, "openai_codex", partial=True)
    assert failover.is_switchable(partial_info.value) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status_code,expected_type,expected_switchable",
    [
        (401, "LLMAuthenticationError", True),
        (429, "LLMRateLimitError", True),
        (503, "LLMAPIError", True),
    ],
)
async def test_codex_http_error_preserves_status_code_for_failover(
    monkeypatch,
    status_code: int,
    expected_type: str,
    expected_switchable: bool,
) -> None:
    from unittest.mock import AsyncMock, patch

    from deeptutor.services.llm.provider_core.openai_codex_provider import (
        CodexHTTPError,
        OpenAICodexProvider,
    )

    provider = OpenAICodexProvider()
    fake_token = type("Tok", (), {"access_token": "tok", "account_id": "acc", "generation": 1})()
    fake_service = type(
        "Svc",
        (),
        {
            "inference_guard": staticmethod(contextlib.nullcontext),
            "validate_runtime_profile": lambda self, *a, **k: None,
            "get_token": AsyncMock(return_value=fake_token),
            "recover_after_unauthorized": AsyncMock(),
        },
    )()
    with (
        patch(
            "deeptutor.services.llm.provider_core.openai_codex_provider.get_codex_oauth_service",
            return_value=fake_service,
        ),
        patch(
            "deeptutor.services.llm.provider_core.openai_codex_provider._request_codex",
            side_effect=CodexHTTPError(status_code, f"Codex returned HTTP {status_code}."),
        ),
    ):
        result = await provider.chat_with_retry(
            messages=[{"role": "user", "content": "ping"}], retry_delays=()
        )

    assert result.finish_reason == "error"
    assert result.provider_specific_fields == {"status_code": status_code}

    with pytest.raises(LLMError) as exc_info:
        factory._raise_for_error_response(result, provider, "openai_codex")
    assert type(exc_info.value).__name__ == expected_type
    assert failover.is_switchable(exc_info.value) is expected_switchable


def test_agent_loop_preserves_transport_category_from_error_response() -> None:
    from deeptutor.runtime.agentic.client import _ProviderOpenAIStream
    from deeptutor.services.llm.exceptions import LLMProviderTransportError

    adapter = _ProviderOpenAIStream.__new__(_ProviderOpenAIStream)
    adapter._provider = object()
    adapter._emitted_content = False
    response = LLMResponse(
        content="Error calling LLM: Codex transport request failed.",
        finish_reason="error",
        provider_specific_fields={"error_category": "transport"},
    )
    with pytest.raises(LLMProviderTransportError) as exc_info:
        adapter._raise_for_error_response(response)
    assert exc_info.value.partial_response is False

    adapter._emitted_content = True
    with pytest.raises(LLMProviderTransportError) as partial_info:
        adapter._raise_for_error_response(response)
    assert partial_info.value.partial_response is True


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_codex_auth_failure_disables_primary_before_output(monkeypatch, streaming) -> None:
    class Unauthorized(Exception):
        status_code = 401

    provider, calls = _codex_primary(monkeypatch, lambda: Unauthorized("invalid credentials"))
    backup = _ErrorResponseProvider(error=None)
    primary, _ = _install_chain(monkeypatch, {"m1": provider, "m2": backup})
    assert await _run_factory(streaming, model="m1", max_retries=0) == "answer from backup"
    assert len(calls) == backup.calls == 1
    assert failover.REGISTRY.state_for(failover.current_owner(), primary) == "disabled"
