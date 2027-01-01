from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from deeptutor.services.config.runtime_settings import RuntimeSettingsService
from deeptutor.services.llm import stream_timeout
from deeptutor.services.llm.provider_core import (
    anthropic_provider,
    azure_openai_provider,
    openai_compat_provider,
)


@pytest.fixture
def settings(monkeypatch, tmp_path):
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(stream_timeout, "get_runtime_settings_service", lambda: service)
    return service


def test_default_and_call_time_settings(settings):
    assert stream_timeout.get_stream_idle_timeout_seconds() == 90
    settings.save_system({"llm_stream_idle_timeout_seconds": 240})
    assert stream_timeout.get_stream_idle_timeout_seconds() == 240
    settings.save_system({"llm_stream_idle_timeout_seconds": 360})
    assert stream_timeout.get_stream_idle_timeout_seconds() == 360


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1, 30), (9999, 1800), ("300", 300), ("invalid", 90), ("", 90), (None, 90)],
)
def test_normalization(settings, value, expected):
    settings.save_system({"llm_stream_idle_timeout_seconds": value})
    assert stream_timeout.get_stream_idle_timeout_seconds() == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("480", 480), ("1", 30), ("9999", 1800), ("invalid", 90), ("", 240)],
)
def test_environment_override(settings, value, expected):
    settings.save_system({"llm_stream_idle_timeout_seconds": 240})
    settings.process_env["DEEPTUTOR_STREAM_IDLE_TIMEOUT_SECONDS"] = value
    assert stream_timeout.get_stream_idle_timeout_seconds() == expected
    assert (
        settings.load_system(include_process_overrides=False)["llm_stream_idle_timeout_seconds"]
        == 240
    )


def test_rendered_environment_does_not_pin_setting(settings):
    settings.save_system({"llm_stream_idle_timeout_seconds": 240})
    assert settings.render_environment()["DEEPTUTOR_STREAM_IDLE_TIMEOUT_SECONDS"] == "240"
    settings.export_environment()
    settings.save_system({"llm_stream_idle_timeout_seconds": 360})
    assert stream_timeout.get_stream_idle_timeout_seconds() == 360


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module", "provider_class"),
    [
        (openai_compat_provider, openai_compat_provider.OpenAICompatProvider),
        (azure_openai_provider, azure_openai_provider.AzureOpenAIProvider),
        (anthropic_provider, anthropic_provider.AnthropicProvider),
    ],
)
async def test_providers_bound_reads_with_resolved_timeout(monkeypatch, module, provider_class):
    provider = object.__new__(provider_class)
    monkeypatch.setattr(provider, "_build_kwargs", lambda *a, **kw: {}, raising=False)
    monkeypatch.setattr(provider, "_build_body", lambda *a, **kw: {}, raising=False)
    monkeypatch.setattr(provider, "_should_use_responses_api", lambda *a: False, raising=False)
    provider._spec = None
    stream = AsyncMock()
    stream.__aiter__ = lambda self: self
    stream.__anext__ = AsyncMock(side_effect=StopAsyncIteration)
    stream.__aenter__.return_value = stream
    provider._client = SimpleNamespace(
        responses=SimpleNamespace(create=AsyncMock(return_value=stream)),
        chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=stream))),
        messages=SimpleNamespace(stream=lambda **kw: stream),
    )
    provider._create_with_key_rotation = AsyncMock(return_value=stream)
    seen = []

    async def stalled_read(awaitable, timeout):
        seen.append(timeout)
        awaitable.close()
        raise asyncio.TimeoutError

    monkeypatch.setattr(module.asyncio, "wait_for", stalled_read)
    monkeypatch.setattr(module, "get_stream_idle_timeout_seconds", lambda: 345)
    response = await provider.chat_stream(
        messages=[{"role": "user", "content": "Hello"}],
        on_content_delta=AsyncMock(),
    )
    assert seen == [345]
    assert response.finish_reason == "error"
    assert "345 seconds" in response.content


@pytest.mark.asyncio
async def test_guarded_responses_honors_idle_timeout_above_progress_deadline(monkeypatch):
    from deeptutor.services.llm.provider_core import response_recovery

    observed_timeouts: list[float] = []

    async def fake_bounded(awaitable, seconds):
        observed_timeouts.append(seconds)
        return await awaitable

    class _OneEventStream:
        def __init__(self) -> None:
            self._done = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self._done:
                raise StopAsyncIteration
            self._done = True
            return SimpleNamespace(
                type="response.completed",
                sequence_number=0,
                response=SimpleNamespace(id="resp_1", status="completed"),
            )

    class _Progress:
        def __init__(self) -> None:
            self._last_output = response_recovery.time.monotonic()

        def note_output(self) -> None:
            self._last_output = response_recovery.time.monotonic()

        def note_event(self, _kind) -> None:
            pass

        def report_if_silent(self, _seconds: float) -> None:
            pass

    monkeypatch.setattr(response_recovery, "bounded", fake_bounded)
    events = [
        event
        async for event in response_recovery.guarded_responses(
            _OneEventStream(), progress=_Progress(), idle_s=600
        )
    ]
    assert len(events) == 1
    assert observed_timeouts[0] == pytest.approx(600.0, abs=1.0)


def test_http_timeouts_default_to_one_limit_and_follow_saved_ones(settings):
    assert stream_timeout.get_http_timeout() == httpx.Timeout(60.0, read=90.0)
    settings.save_system(
        {
            "llm_connect_timeout_seconds": 10,
            "llm_write_timeout_seconds": 20,
            "llm_pool_timeout_seconds": 30,
            "llm_stream_idle_timeout_seconds": 300,
        }
    )
    assert stream_timeout.get_http_timeout() == httpx.Timeout(
        10.0, read=300.0, write=20.0, pool=30.0
    )


@pytest.mark.parametrize(
    ("key", "part", "value", "expected"),
    [
        ("llm_connect_timeout_seconds", "connect", "5", 5.0),
        ("llm_connect_timeout_seconds", "connect", 1, 5.0),
        ("llm_write_timeout_seconds", "write", "9999", 300.0),
        ("llm_write_timeout_seconds", "write", 45, 45.0),
        ("llm_pool_timeout_seconds", "pool", "invalid", 60.0),
        ("llm_pool_timeout_seconds", "pool", None, 60.0),
    ],
)
def test_non_read_timeouts_are_clamped_to_their_range(settings, key, part, value, expected):
    settings.save_system({key: value})
    assert getattr(stream_timeout.get_http_timeout(), part) == expected


def test_non_read_timeouts_accept_a_deployment_override(settings):
    settings.save_system({"llm_connect_timeout_seconds": 10})
    settings.process_env.update(
        {
            "DEEPTUTOR_LLM_CONNECT_TIMEOUT_SECONDS": "15",
            "DEEPTUTOR_LLM_WRITE_TIMEOUT_SECONDS": "25",
            "DEEPTUTOR_LLM_POOL_TIMEOUT_SECONDS": "35",
        }
    )
    assert stream_timeout.get_http_timeout() == httpx.Timeout(
        15.0, read=90.0, write=25.0, pool=35.0
    )
    # The deployment's value is shown in Settings but never written over the saved one.
    stored = settings.load_system(include_process_overrides=False)
    assert [
        stored[key]
        for key in (
            "llm_connect_timeout_seconds",
            "llm_write_timeout_seconds",
            "llm_pool_timeout_seconds",
        )
    ] == [10, 60, 60]
