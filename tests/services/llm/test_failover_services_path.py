"""Services path fails over through the factory (#2693 P2 integration)."""

from __future__ import annotations

import contextlib

import pytest

from deeptutor.services.llm import factory, failover
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.exceptions import LLMAPIError, LLMRateLimitError
from deeptutor.services.llm.provider_core.base import LLMResponse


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
async def test_stream_falls_back_when_the_primary_returns_an_error(monkeypatch) -> None:
    providers = {
        "m1": _ErrorResponseProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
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
