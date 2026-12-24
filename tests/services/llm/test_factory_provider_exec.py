"""Tests for provider-backed execution in llm.factory."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.services.llm import failover
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import LLMAPIError
from deeptutor.services.llm.factory import complete, complete_with_config, stream
from deeptutor.services.llm.provider_core import base as provider_base
from deeptutor.services.llm.provider_core.base import LLMProvider, LLMResponse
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


class _ScriptedProvider(LLMProvider):
    """Real LLMProvider subclass that exercises _call_with_retry()."""

    def __init__(self, outcomes: list[LLMResponse | BaseException]) -> None:
        super().__init__()
        self._outcomes = list(outcomes)
        self.calls = 0
        self.closed = 0

    def get_default_model(self) -> str:
        return "gpt-4o-mini"

    async def aclose(self) -> None:
        self.closed += 1

    async def chat(self, **_kwargs: Any) -> LLMResponse:
        self.calls += 1
        outcome = self._outcomes[min(self.calls - 1, len(self._outcomes) - 1)]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _LocalAsyncioProxy:
    """Delegate asyncio lookups to stdlib while overriding only sleep."""

    def __init__(self, sleep_fn: Any) -> None:
        self.sleep = sleep_fn

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)


def _patch_retry_sleep(monkeypatch, sleep_fn: Any = None) -> list[float]:
    sleeps: list[float] = []

    async def _record_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(provider_base, "asyncio", _LocalAsyncioProxy(sleep_fn or _record_sleep))
    return sleeps


def _stub_global_fallback_chain(monkeypatch, *, enabled: bool) -> None:
    entries = [{"profile_id": "secondary", "model_id": "gpt-4o"}] if enabled else []
    catalog = {"services": {"llm": {"fallbacks": entries}}}
    monkeypatch.setattr(
        "deeptutor.services.config.get_model_catalog_service",
        lambda: SimpleNamespace(load=lambda: catalog),
    )


def _stub_isolated_call(
    monkeypatch,
    outcomes: list[LLMResponse | BaseException],
    *,
    chain_enabled: bool,
    sleep_fn: Any = None,
) -> tuple[_ScriptedProvider, list[float]]:
    provider = _ScriptedProvider(outcomes)
    _stub_global_fallback_chain(monkeypatch, enabled=chain_enabled)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.build_isolated_provider",
        lambda _cfg: provider,
    )
    sleeps = _patch_retry_sleep(monkeypatch, sleep_fn=sleep_fn)
    return provider, sleeps


@pytest.mark.asyncio
@pytest.mark.parametrize("chain_enabled", [False, True])
async def test_complete_with_config_preserves_retry_budget_regardless_of_global_chain(
    monkeypatch, chain_enabled: bool
) -> None:
    provider, sleeps = _stub_isolated_call(
        monkeypatch,
        [
            LLMResponse(content="HTTP 503 service unavailable", finish_reason="error"),
            LLMResponse(content="HTTP 503 service unavailable", finish_reason="error"),
            LLMResponse(content="ok"),
        ],
        chain_enabled=chain_enabled,
    )

    result = await complete_with_config(
        _make_cfg(),
        "hello",
        max_retries=2,
        retry_delay=0.5,
        exponential_backoff=True,
    )

    assert result == "ok"
    assert provider.calls == 3
    assert sleeps == [0.5, 1.0]
    assert provider.closed == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chain_enabled", "max_retries", "error_text"),
    [
        (False, 0, "HTTP 503 service unavailable"),
        (True, 0, "HTTP 503 service unavailable"),
        (True, 2, "HTTP 400: invalid parameter"),
    ],
)
async def test_complete_with_config_makes_single_attempt_without_retry(
    monkeypatch, chain_enabled: bool, max_retries: int, error_text: str
) -> None:
    provider, sleeps = _stub_isolated_call(
        monkeypatch,
        [LLMResponse(content=error_text, finish_reason="error")],
        chain_enabled=chain_enabled,
    )

    with pytest.raises(LLMAPIError):
        await complete_with_config(_make_cfg(), "hello", max_retries=max_retries, retry_delay=0.5)

    assert provider.calls == 1
    assert sleeps == []
    assert provider.closed == 1


@pytest.mark.asyncio
async def test_complete_with_config_closes_isolated_provider_on_cancellation(monkeypatch) -> None:
    async def _cancel_sleep(_delay: float) -> None:
        raise asyncio.CancelledError()

    provider, _ = _stub_isolated_call(
        monkeypatch,
        [LLMResponse(content="HTTP 503 service unavailable", finish_reason="error")],
        chain_enabled=True,
        sleep_fn=_cancel_sleep,
    )

    with pytest.raises(asyncio.CancelledError):
        await complete_with_config(_make_cfg(), "hello", max_retries=2, retry_delay=0.5)

    assert provider.calls == 1
    assert provider.closed == 1


@pytest.mark.asyncio
async def test_complete_still_caps_per_candidate_retries_when_failover_chain_configured(
    monkeypatch,
) -> None:
    failover.REGISTRY.reset()
    primary_cfg = _make_cfg(model="primary-model")
    fallback_cfg = _make_cfg(model="fallback-model")
    primary = _ScriptedProvider(
        [LLMResponse(content="HTTP 503 service unavailable", finish_reason="error")]
    )
    fallback = _ScriptedProvider([LLMResponse(content="from-fallback")])
    providers = {"primary-model": primary, "fallback-model": fallback}

    _stub_global_fallback_chain(monkeypatch, enabled=True)
    sleeps = _patch_retry_sleep(monkeypatch)
    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: primary_cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.chain_from_config",
        lambda _cfg: [
            failover.Candidate("primary", "p1", primary_cfg),
            failover.Candidate("fallback", "p2", fallback_cfg),
        ],
    )
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda cfg: nullcontext(providers[cfg.model]),
    )

    try:
        result = await complete(
            "hello",
            max_retries=3,
            retry_delay=0.5,
            exponential_backoff=True,
        )
    finally:
        failover.REGISTRY.reset()

    assert result == "from-fallback"
    assert primary.calls == 2
    assert fallback.calls == 1
    assert sleeps == [0.5]


class _ScriptedStreamProvider(LLMProvider):
    """Real LLMProvider subclass whose chat_stream() replays scripted deltas/outcomes."""

    def __init__(
        self,
        steps: list[tuple[list[tuple[str, str]], LLMResponse | BaseException]],
        *,
        default_model: str = "gpt-4o-mini",
    ) -> None:
        super().__init__()
        self._steps = list(steps)
        self._default_model = default_model
        self.calls = 0

    def get_default_model(self) -> str:
        return self._default_model

    async def chat(self, **_kwargs: Any) -> LLMResponse:
        raise AssertionError("chat_stream() should be used in streaming tests")

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        on_content_delta: Any = None,
        on_reasoning_delta: Any = None,
        **_kwargs: Any,
    ) -> LLMResponse:
        self.calls += 1
        deltas, outcome = self._steps[min(self.calls - 1, len(self._steps) - 1)]
        for kind, text in deltas:
            if kind == "content" and on_content_delta is not None:
                await on_content_delta(text)
            elif kind == "reasoning" and on_reasoning_delta is not None:
                await on_reasoning_delta(text)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _stub_stream_provider(monkeypatch, provider: LLMProvider) -> list[float]:
    cfg = _make_cfg()
    _stub_global_fallback_chain(monkeypatch, enabled=False)
    monkeypatch.setattr("deeptutor.services.llm.factory.get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "deeptutor.services.llm.factory.acquire_runtime_provider",
        lambda _cfg: nullcontext(provider),
    )
    return _patch_retry_sleep(monkeypatch)


_STALL_ERROR = "Error calling LLM: stream stalled for more than 90 seconds"
_STALL_RESPONSE = LLMResponse(content=_STALL_ERROR, finish_reason="error")
_OK_HELLO_STEP = ([("content", "Hello")], LLMResponse(content="Hello", finish_reason="stop"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "first_deltas",
        "first_outcome",
        "expected_calls",
        "expected_sleeps",
        "expected_chunks",
        "expected_finish",
        "expected_stalled",
        "expected_output_chars",
        "expected_reasoning_chars",
    ),
    [
        ([], _STALL_RESPONSE, 2, [0.5], ["Hello"], "stop", False, 5, 0),
        (
            [("reasoning", ""), ("content", "")],
            _STALL_RESPONSE,
            2,
            [0.5],
            ["Hello"],
            "stop",
            False,
            5,
            0,
        ),
        ([("content", "Hel")], _STALL_RESPONSE, 1, [], ["Hel"], "error", True, 3, 0),
        (
            [("content", "Hel")],
            ConnectionError("connection reset"),
            1,
            [],
            ["Hel"],
            "error",
            False,
            3,
            0,
        ),
        (
            [("reasoning", "plan")],
            _STALL_RESPONSE,
            1,
            [],
            ["<think>", "plan", "</think>"],
            "error",
            True,
            0,
            4,
        ),
    ],
    ids=[
        "pre_output_stall",
        "empty_deltas_stall",
        "partial_content_stall",
        "partial_content_transport_error",
        "partial_reasoning_stall",
    ],
)
async def test_stream_retry_guards_partial_output(
    monkeypatch,
    first_deltas: list[tuple[str, str]],
    first_outcome: LLMResponse | BaseException,
    expected_calls: int,
    expected_sleeps: list[float],
    expected_chunks: list[str],
    expected_finish: str,
    expected_stalled: bool,
    expected_output_chars: int,
    expected_reasoning_chars: int,
) -> None:
    provider = _ScriptedStreamProvider([(first_deltas, first_outcome), _OK_HELLO_STEP])
    observer_calls: list[dict[str, Any]] = []

    async def _observe(**info: Any) -> None:
        observer_calls.append(info)

    provider.retry_observer = _observe  # type: ignore[attr-defined]
    sleeps = _stub_stream_provider(monkeypatch, provider)

    outcome = StreamOutcome()
    chunks = [
        chunk async for chunk in stream("hello", max_retries=1, retry_delay=0.5, outcome=outcome)
    ]

    assert provider.calls == expected_calls
    assert sleeps == expected_sleeps
    assert len(observer_calls) == len(expected_sleeps)
    assert chunks == expected_chunks
    assert outcome.finish_reason == expected_finish
    assert outcome.stream_stalled is expected_stalled
    assert outcome.output_chars == expected_output_chars
    assert outcome.reasoning_chars == expected_reasoning_chars


@pytest.mark.asyncio
async def test_stream_skips_stage2_image_fallback_after_partial_output(monkeypatch) -> None:
    provider = _ScriptedStreamProvider(
        [
            (
                [("content", "Hel")],
                LLMResponse(content="HTTP 400: unsupported image payload", finish_reason="error"),
            ),
            _OK_HELLO_STEP,
        ]
    )
    sleeps = _stub_stream_provider(monkeypatch, provider)
    messages: list[dict[str, Any]] = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "describe"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
            ],
        }
    ]

    outcome = StreamOutcome()
    chunks = [
        chunk
        async for chunk in stream(
            "ignored",
            messages=messages,
            max_retries=1,
            retry_delay=0.5,
            allow_image_fallback=True,
            outcome=outcome,
        )
    ]

    assert provider.calls == 1
    assert sleeps == []
    assert chunks == ["Hel"]
    assert outcome.finish_reason == "error"
    assert any(part.get("type") == "image_url" for part in messages[0]["content"])


@pytest.mark.asyncio
@pytest.mark.parametrize("recovers", [True, False], ids=["recovers", "exhausted"])
async def test_default_chat_stream_skips_error_deltas(monkeypatch, recovers: bool) -> None:
    err = LLMResponse(content="HTTP 503 service unavailable", finish_reason="error")
    second = LLMResponse(content="Hello", finish_reason="stop") if recovers else err
    provider = _ScriptedProvider([err, second])
    sleeps = _stub_stream_provider(monkeypatch, provider)

    if recovers:
        outcome = StreamOutcome()
        chunks = [
            chunk
            async for chunk in stream("hello", max_retries=1, retry_delay=0.5, outcome=outcome)
        ]
        assert chunks == ["Hello"]
        assert outcome.finish_reason == "stop"
    else:
        chunks = []
        with pytest.raises(LLMAPIError, match="503"):
            async for chunk in stream("hello", max_retries=1, retry_delay=0.5):
                chunks.append(chunk)
        assert chunks == []

    assert provider.calls == 2
    assert sleeps == [0.5]


@pytest.mark.asyncio
async def test_chat_stream_with_retry_without_callbacks_preserves_transient_retry(
    monkeypatch,
) -> None:
    provider = _ScriptedStreamProvider(
        [([], _STALL_RESPONSE), ([], LLMResponse(content="ok", finish_reason="stop"))]
    )
    sleeps = _patch_retry_sleep(monkeypatch)

    response = await provider.chat_stream_with_retry(
        messages=[{"role": "user", "content": "ping"}],
        retry_delays=(0.5,),
    )

    assert response.content == "ok"
    assert response.finish_reason == "stop"
    assert provider.calls == 2
    assert sleeps == [0.5]
