"""Tests for provider-backed execution in llm.factory."""

from __future__ import annotations

from contextlib import nullcontext
from typing import Any

import pytest

from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import LLMAPIError
from deeptutor.services.llm.factory import complete, complete_with_config, stream
from deeptutor.services.llm.provider_core.base import LLMResponse
from deeptutor.services.llm.types import StreamOutcome


class _FakeProvider:
    def __init__(
        self,
        *,
        complete_response: LLMResponse | None = None,
        stream_response: LLMResponse | None = None,
        stream_chunk: str = "chunk",
        reasoning_chunk: str = "",
    ) -> None:
        self.complete_kwargs: dict[str, Any] = {}
        self.stream_kwargs: dict[str, Any] = {}
        self.complete_response = complete_response or LLMResponse(content="ok")
        self.stream_response = stream_response or LLMResponse(content=stream_chunk)
        self.stream_chunk = stream_chunk
        self.reasoning_chunk = reasoning_chunk
        self.closed = 0

    async def aclose(self) -> None:
        self.closed += 1

    async def chat_with_retry(self, **kwargs: Any) -> LLMResponse:
        self.complete_kwargs = kwargs
        return self.complete_response

    async def chat_stream_with_retry(self, **kwargs: Any) -> LLMResponse:
        self.stream_kwargs = kwargs
        on_reasoning_delta = kwargs.get("on_reasoning_delta")
        if on_reasoning_delta is not None and self.reasoning_chunk:
            await on_reasoning_delta(self.reasoning_chunk)
        on_content_delta = kwargs.get("on_content_delta")
        if on_content_delta is not None:
            await on_content_delta(self.stream_chunk)
        return self.stream_response


def _make_cfg(**overrides: Any) -> LLMConfig:
    defaults = dict(
        model="gpt-4o-mini",
        api_key="test-key",
        base_url="https://api.example.com/v1",
        effective_url="https://api.example.com/v1",
        binding="openai",
        provider_name="openai",
        provider_mode="standard",
        extra_headers={},
    )
    defaults.update(overrides)
    return LLMConfig(**defaults)


@pytest.mark.asyncio
async def test_complete_merges_config_and_caller_extra_headers(monkeypatch) -> None:
    cfg = _make_cfg(extra_headers={"X-Config": "from-config"})
    provider = _FakeProvider()
    captured_config: dict[str, Any] = {}

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)

    def _fake_acquire_runtime_provider(config: LLMConfig):
        captured_config["config"] = config
        return nullcontext(provider)

    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider", _fake_acquire_runtime_provider
    )

    result = await complete("hello", extra_headers={"X-Caller": "from-caller"})

    assert result == "ok"
    merged = captured_config["config"].extra_headers
    assert merged == {"X-Config": "from-config", "X-Caller": "from-caller"}


@pytest.mark.asyncio
async def test_complete_honors_explicit_image_fallback_override(monkeypatch) -> None:
    cfg = _make_cfg(model="unknown-model", binding="custom", provider_name="custom")
    provider = _FakeProvider()

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    assert await complete("hello", allow_image_fallback=False) == "ok"
    assert provider.complete_kwargs["allow_image_fallback"] is False


@pytest.mark.asyncio
async def test_stream_merges_config_and_caller_extra_headers(monkeypatch) -> None:
    cfg = _make_cfg(extra_headers={"X-Config": "cfg"})
    provider = _FakeProvider(stream_chunk="A")
    captured_config: dict[str, Any] = {}

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)

    def _fake_acquire_runtime_provider(config: LLMConfig):
        captured_config["config"] = config
        return nullcontext(provider)

    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider", _fake_acquire_runtime_provider
    )

    chunks = []
    outcome = StreamOutcome()
    async for chunk in stream("hello", extra_headers={"X-Caller": "clr"}, outcome=outcome):
        chunks.append(chunk)

    assert chunks == ["A"]
    assert outcome.output_chars == 1 and outcome.reasoning_chars == 0
    merged = captured_config["config"].extra_headers
    assert merged == {"X-Config": "cfg", "X-Caller": "clr"}


@pytest.mark.asyncio
async def test_explicit_call_inherits_matching_profile_headers_and_reasoning(
    monkeypatch,
) -> None:
    cfg = _make_cfg(
        extra_headers={"User-Agent": "DeepTutor-Test"},
        reasoning_effort="minimal",
    )
    provider = _FakeProvider()
    captured_config: dict[str, LLMConfig] = {}

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)

    def _fake_acquire_runtime_provider(config: LLMConfig):
        captured_config["config"] = config
        return nullcontext(provider)

    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider", _fake_acquire_runtime_provider
    )

    result = await complete(
        "hello",
        model=cfg.model,
        api_key=cfg.api_key,
        base_url=cfg.base_url,
        binding=cfg.binding,
    )

    assert result == "ok"
    assert captured_config["config"].extra_headers == {"User-Agent": "DeepTutor-Test"}
    assert captured_config["config"].reasoning_effort == "minimal"
    assert provider.complete_kwargs["reasoning_effort"] == "minimal"


@pytest.mark.asyncio
async def test_complete_with_config_never_resolves_or_merges_global_config(monkeypatch) -> None:
    snapshot = _make_cfg(extra_headers={}, reasoning_effort=None)
    provider = _FakeProvider()
    captured_config: dict[str, LLMConfig] = {}

    def _unexpected_resolver(**_kwargs: Any):
        raise AssertionError("explicit config path must not resolve global config")

    def _fake_build_isolated_provider(config: LLMConfig):
        captured_config["config"] = config
        return provider

    monkeypatch.setattr("deeptutor.services.llm.factory._resolve_call_config", _unexpected_resolver)
    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", _unexpected_resolver)
    monkeypatch.setattr("deeptutor.services.llm.factory._resolve_provider_spec", lambda **_: None)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.build_isolated_provider",
        _fake_build_isolated_provider,
    )

    assert await complete_with_config(snapshot, "hello") == "ok"
    assert captured_config["config"] is snapshot
    assert captured_config["config"].extra_headers == {}
    assert provider.complete_kwargs["reasoning_effort"] is None
    assert provider.closed == 1


@pytest.mark.asyncio
async def test_complete_with_config_rejects_identity_overrides() -> None:
    snapshot = _make_cfg()

    with pytest.raises(TypeError, match="reasoning_effort"):
        await complete_with_config(snapshot, "hello", reasoning_effort="high")


@pytest.mark.asyncio
@pytest.mark.parametrize("stalled", [False, True])
async def test_stream_does_not_replay_reasoning_as_final_content(monkeypatch, stalled) -> None:
    cfg = _make_cfg()
    provider = _FakeProvider(
        stream_chunk="",
        reasoning_chunk="scratchpad",
        stream_response=LLMResponse(
            content="Error calling LLM: stream stalled for more than 90 seconds"
            if stalled
            else "scratchpad",
            finish_reason="error" if stalled else "stop",
            reasoning_content="scratchpad",
        ),
    )

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    chunks = []
    outcome = StreamOutcome()
    async for chunk in stream("hello", outcome=outcome):
        chunks.append(chunk)

    assert chunks == ["<think>", "scratchpad", "</think>"]
    assert outcome.model == cfg.model
    assert outcome.reasoning_chars == len("scratchpad")
    assert outcome.output_chars == 0
    assert outcome.stream_stalled is stalled


@pytest.mark.asyncio
async def test_complete_does_not_return_duplicated_reasoning_as_content(monkeypatch) -> None:
    cfg = _make_cfg()
    provider = _FakeProvider(
        complete_response=LLMResponse(
            content="Let me draft ~320 words.",
            reasoning_content="Let me draft ~320 words.",
        )
    )

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    assert await complete("hello") == ""


@pytest.mark.asyncio
async def test_complete_injects_openai_image_parts(monkeypatch) -> None:
    cfg = _make_cfg(model="gpt-4o-mini", binding="openai", provider_name="openai")
    provider = _FakeProvider()

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    result = await complete(
        "ignored",
        messages=[{"role": "user", "content": "hi"}],
        image_data="abc123",
    )

    assert result == "ok"
    content = provider.complete_kwargs["messages"][0]["content"]
    assert isinstance(content, list)
    assert content[0]["type"] == "text"
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,abc123")


@pytest.mark.asyncio
async def test_complete_injects_anthropic_image_parts(monkeypatch) -> None:
    cfg = _make_cfg(
        model="claude-sonnet-4-20250514",
        binding="anthropic",
        provider_name="anthropic",
    )
    provider = _FakeProvider()

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    result = await complete(
        "ignored",
        messages=[{"role": "user", "content": "hi"}],
        image_data="abc123",
    )

    assert result == "ok"
    content = provider.complete_kwargs["messages"][0]["content"]
    assert isinstance(content, list)
    assert content[1]["type"] == "image"
    assert content[1]["source"]["type"] == "base64"


@pytest.mark.asyncio
async def test_complete_injects_custom_anthropic_image_parts(monkeypatch) -> None:
    cfg = _make_cfg(
        model="claude-sonnet-4-20250514",
        binding="custom_anthropic",
        provider_name="custom_anthropic",
    )
    provider = _FakeProvider()

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    result = await complete(
        "ignored",
        messages=[{"role": "user", "content": "hi"}],
        image_data="abc123",
    )

    assert result == "ok"
    content = provider.complete_kwargs["messages"][0]["content"]
    assert isinstance(content, list)
    assert content[1]["type"] == "image"
    assert content[1]["source"]["type"] == "base64"


@pytest.mark.asyncio
async def test_complete_strips_unsupported_response_format(monkeypatch) -> None:
    cfg = _make_cfg(
        model="deepseek-reasoner",
        binding="deepseek",
        provider_name="deepseek",
    )
    provider = _FakeProvider()

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    result = await complete(
        "hello",
        response_format={"type": "json_object"},
    )

    assert result == "ok"
    assert "response_format" not in provider.complete_kwargs


@pytest.mark.asyncio
async def test_complete_passes_retry_delays(monkeypatch) -> None:
    cfg = _make_cfg()
    provider = _FakeProvider()

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    await complete("hello", max_retries=3, retry_delay=0.5, exponential_backoff=True)

    assert provider.complete_kwargs["retry_delays"] == (0.5, 1.0, 2.0)


@pytest.mark.asyncio
async def test_stream_raises_when_provider_reports_error_before_any_output(monkeypatch) -> None:
    """An error-shaped response must surface as an exception, not as answer text."""
    cfg = _make_cfg()
    provider = _FakeProvider(
        stream_chunk="",
        stream_response=LLMResponse(content="Error calling LLM: boom", finish_reason="error"),
    )

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    chunks = []
    with pytest.raises(LLMAPIError, match="boom"):
        async for chunk in stream("hello"):
            chunks.append(chunk)

    assert chunks == []


@pytest.mark.asyncio
async def test_stream_keeps_delivered_output_when_provider_reports_error_late(
    monkeypatch,
) -> None:
    """Text already streamed stays the answer; a late error neither replays nor crashes."""
    cfg = _make_cfg()
    provider = _FakeProvider(
        stream_chunk="Hello",
        stream_response=LLMResponse(content="Error calling LLM: boom", finish_reason="error"),
    )

    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _config: nullcontext(provider),
    )

    chunks = []
    async for chunk in stream("hello"):
        chunks.append(chunk)

    assert chunks == ["Hello"]
