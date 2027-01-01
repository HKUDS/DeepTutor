"""Regression: zero retry delays must keep the configured retry count."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from deeptutor.services.llm.factory import _build_retry_delays
from deeptutor.services.llm.provider_core.base import LLMProvider, LLMResponse


class _FlakyProvider(LLMProvider):
    """Fails with a retryable HTTP 503 until ``failures`` attempts are exhausted."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0
        self.generation = SimpleNamespace(max_tokens=64, temperature=0.0, reasoning_effort=None)

    def get_default_model(self) -> str:
        return "demo-model"

    async def chat(self, **kwargs):  # noqa: ANN003 - mirrors the base signature
        self.calls += 1
        if self.calls <= self.failures:
            return LLMResponse(content="Error: HTTP 503 service unavailable", finish_reason="error")
        return LLMResponse(content="ok", finish_reason="stop")


@pytest.mark.asyncio
async def test_zero_retry_delay_still_runs_max_retries(monkeypatch) -> None:
    """``retry_delay=0`` asks for immediate retries, not zero retries."""
    sleeps: list[float] = []

    async def record_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(asyncio, "sleep", record_sleep)
    provider = _FlakyProvider(failures=2)
    delays = _build_retry_delays(max_retries=2, retry_delay=0.0, exponential_backoff=False)

    response = await provider.chat_with_retry(
        messages=[{"role": "user", "content": "hi"}],
        retry_delays=delays,
    )

    assert response.finish_reason == "stop"
    assert provider.calls == 3
    assert sleeps == [0.0, 0.0]


@pytest.mark.asyncio
async def test_partial_zero_delays_keep_positions() -> None:
    """``(0.0, 0.25)`` is two retries (immediate, then 0.25s), not one."""
    provider = _FlakyProvider(failures=5)
    seen: list[tuple[int, int, float]] = []

    async def observe(*, attempt: int, total: int, delay: float, detail: str) -> None:
        seen.append((attempt, total, delay))

    provider.retry_observer = observe

    response = await provider.chat_with_retry(
        messages=[{"role": "user", "content": "hi"}],
        retry_delays=(0.0, 0.25),
    )

    assert response.finish_reason == "error"
    assert provider.calls == 3
    assert [(a, t) for a, t, _ in seen] == [(1, 3), (2, 3)]
    assert [d for _, _, d in seen] == [0.0, 0.25]


@pytest.mark.asyncio
async def test_empty_schedule_still_disables_retries() -> None:
    """``max_retries=0`` (an empty delay schedule) still makes a single attempt."""
    provider = _FlakyProvider(failures=2)
    delays = _build_retry_delays(max_retries=0, retry_delay=0.0, exponential_backoff=False)

    response = await provider.chat_with_retry(
        messages=[{"role": "user", "content": "hi"}],
        retry_delays=delays,
    )

    assert response.finish_reason == "error"
    assert provider.calls == 1
