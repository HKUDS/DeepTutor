"""Tests for the offline-first models.dev catalog resolver, recommender, and refresh API."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
import httpx
import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.llm.capabilities import (
    supports_response_format,
    supports_tools,
    supports_vision,
)
from deeptutor.services.llm.context_window import known_context_window
from deeptutor.services.llm.models_dev_catalog import (
    ModelsDevRefreshError,
    distill_models_dev_payload,
    get_models_dev_catalog_status,
    lookup_catalog_context_window,
    lookup_catalog_model,
    recommend_model_ids,
    recommended_models_for_binding,
    refresh_models_dev_catalog,
    reset_models_dev_catalog,
)


@pytest.fixture(autouse=True)
def _restore_catalog_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "deeptutor.services.llm.models_dev_catalog.get_shared_cache_root", lambda: tmp_path
    )
    reset_models_dev_catalog()
    yield
    reset_models_dev_catalog()


def test_bundled_catalog_loads_with_expected_scale() -> None:
    status = get_models_dev_catalog_status()
    assert status["source"] == "bundled"
    assert status["provider_count"] >= 200
    assert status["model_count"] >= 5000
    assert status["snapshot_date"]
    assert status["last_error"] is None


def test_publisher_first_resolution_beats_conflicting_resellers() -> None:
    # xAI publishes grok-4.6 at 500k while Azure lists a 200k deployment cap.
    assert lookup_catalog_context_window("grok-4.6") == 500_000
    assert lookup_catalog_context_window("grok-4.6", binding="xai") == 500_000
    assert lookup_catalog_context_window("grok-4.6", binding="azure_openai") == 200_000

    # Moonshot's own catalog does not advertise kimi-latest as vision-capable,
    # even though third-party aggregators alias it. Single-vendor and local
    # bindings must not leak cross-publisher consensus capacities either.
    assert lookup_catalog_model("kimi-latest", binding="moonshot") is None
    assert lookup_catalog_context_window("kimi-latest", binding="moonshot") is None
    assert lookup_catalog_context_window("kimi-latest", binding="ollama") is None
    assert lookup_catalog_context_window("kimi-latest", binding="openrouter") == 1_048_576
    assert supports_vision("moonshot", "kimi-latest") is False

    # Multimodal Gemma 4 resolves vision consistently on first-party and gateway
    # bindings while keeping json_object response_format and older Gemma fail-closed.
    assert supports_vision("google", "gemma-4-31b-it") is True
    assert supports_vision("gemini", "gemma-4-31b-it") is True
    assert supports_vision("openrouter", "google/gemma-4-31b-it") is True
    assert supports_response_format("google", "gemma-4-31b-it") is False
    assert supports_vision("google", "gemma-2-9b") is False
    assert supports_vision("lm_studio", "gemma-4-31b-it") is False

    # Newly published multimodal releases resolve vision and tools from models.dev.
    assert supports_vision("minimax", "MiniMax-M4-Highspeed") is True
    assert supports_tools("minimax", "MiniMax-M4-Highspeed") is True
    assert supports_vision("siliconflow", "Qwen/Qwen3.8-27B") is True
    assert known_context_window("Qwen/Qwen3.8-27B") == 262_144
    assert known_context_window("deepseek-chat") == 128_000
    assert known_context_window("deepseek-reasoner") == 128_000


def test_recommend_model_ids_filters_non_chat_and_deduplicates_families() -> None:
    discovered = [
        {"id": "BAAI/bge-m3", "services": ["embedding"]},
        {"id": "BAAI/bge-reranker-v2-m3", "services": []},
        {"id": "black-forest-labs/FLUX.1-schnell", "services": ["imagegen"]},
        {"id": "Qwen/Qwen3.5-9B", "services": ["llm"]},
        {"id": "Qwen/Qwen3.8-27B", "services": ["llm"]},
        {"id": "deepseek-ai/DeepSeek-V4.1-Flash", "services": ["llm"]},
        {"id": "zai-org/GLM-5.3-Flash", "services": ["llm"]},
    ]
    top = recommend_model_ids(
        discovered,
        binding="siliconflow",
        base_url="https://api.siliconflow.cn/v1",
        limit=3,
    )
    assert len(top) == 3
    assert "deepseek-ai/DeepSeek-V4.1-Flash" in top
    assert "zai-org/GLM-5.3-Flash" in top
    # Qwen3.8-27B beats the older/smaller Qwen3.5-9B within the Qwen family.
    assert "Qwen/Qwen3.8-27B" in top
    assert "Qwen/Qwen3.5-9B" not in top


def test_recommend_model_ids_returns_empty_for_unrecognized_local_listings() -> None:
    assert recommend_model_ids([{"id": "local:latest"}], binding="ollama") == []
    assert recommended_models_for_binding("ollama") == []
    assert recommended_models_for_binding("openai_codex") == []
    assert len(recommended_models_for_binding("openai")) == 3
    assert all(
        "-healthcare" not in model_id for model_id in recommended_models_for_binding("openai")
    )

    # DashScope must pick native flagship Qwen families, never 2024 qwen-doc-turbo.
    dashscope_top = recommended_models_for_binding("dashscope")
    assert len(dashscope_top) == 3
    assert "qwen-doc-turbo" not in dashscope_top
    assert all(model_id.lower().startswith("qwen") for model_id in dashscope_top)
    assert "qwen4-max" in dashscope_top

    # Azure OpenAI must prioritize OpenAI models ahead of Azure AI Foundry Claude models.
    azure_top = recommended_models_for_binding("azure_openai")
    assert len(azure_top) == 3
    assert all(not model_id.lower().startswith("claude") for model_id in azure_top)
    assert any(model_id.lower().startswith("gpt-") for model_id in azure_top)


@pytest.mark.asyncio
async def test_online_refresh_atomically_swaps_in_memory_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_payload: dict[str, Any] = {
        "openai": {
            "id": "openai",
            "name": "OpenAI",
            "api": "https://api.openai.com/v1",
            "models": {
                "gpt-9-omni": {
                    "id": "gpt-9-omni",
                    "name": "GPT-9 Omni",
                    "family": "gpt-omni",
                    "tool_call": True,
                    "structured_output": True,
                    "reasoning": True,
                    "modalities": {"input": ["text", "image"], "output": ["text"]},
                    "limit": {"context": 2_000_000, "output": 128_000},
                    "cost": {"output": 15.0},
                    "release_date": "2027-01-15",
                }
            },
        }
    }

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return raw_payload

    class FakeAsyncClient:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        async def __aenter__(self) -> FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def get(self, url: str) -> FakeResponse:
            assert url == "https://models.dev/api.json"
            return FakeResponse()

    monkeypatch.setattr(
        "deeptutor.services.llm.models_dev_catalog.httpx.AsyncClient", FakeAsyncClient
    )
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)

    refreshed = await settings_router.refresh_model_catalog_online()
    assert refreshed.source == "remote"
    assert refreshed.provider_count == 1
    assert refreshed.model_count == 1
    assert refreshed.fetched_at is not None
    assert known_context_window("gpt-9-omni") == 2_000_000
    assert supports_vision("openai", "gpt-9-omni") is True
    assert recommended_models_for_binding("openai") == ["gpt-9-omni"]


@pytest.mark.asyncio
async def test_online_refresh_failure_preserves_existing_catalog_and_surfaces_502(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = get_models_dev_catalog_status()

    class FailingAsyncClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> FailingAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def get(self, url: str) -> Any:
            raise httpx.ConnectTimeout("timeout")

    monkeypatch.setattr(
        "deeptutor.services.llm.models_dev_catalog.httpx.AsyncClient", FailingAsyncClient
    )
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)

    with pytest.raises(HTTPException) as exc_info:
        await settings_router.refresh_model_catalog_online()
    assert exc_info.value.status_code == 502

    after = get_models_dev_catalog_status()
    assert after["source"] == before["source"]
    assert after["model_count"] == before["model_count"]
    assert after["last_error"] == "Timed out while fetching models.dev catalog."


@pytest.mark.asyncio
async def test_model_catalog_routes_enforce_admin_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        settings_router,
        "get_current_user",
        lambda: SimpleNamespace(id="u1", is_admin=False),
    )
    with pytest.raises(HTTPException) as status_exc:
        await settings_router.get_model_catalog_status()
    assert status_exc.value.status_code == 403

    with pytest.raises(HTTPException) as refresh_exc:
        await settings_router.refresh_model_catalog_online()
    assert refresh_exc.value.status_code == 403


def test_distill_rejects_empty_payload() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        distill_models_dev_payload({})
    with pytest.raises(ValueError, match="zero usable"):
        distill_models_dev_payload({"empty": {"models": {}}})
    assert issubclass(ModelsDevRefreshError, RuntimeError)


def test_known_context_window_respects_binding() -> None:
    # The same model ID has different deployment capacities per publisher.
    assert known_context_window("grok-4.6") == 500_000
    assert known_context_window("grok-4.6", binding="xai") == 500_000
    assert known_context_window("grok-4.6", binding="azure_openai") == 200_000


@pytest.mark.asyncio
async def test_online_refresh_ignores_non_finite_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.llm import models_dev_catalog

    raw_payload: dict[str, Any] = {
        "openai": {
            "id": "openai",
            "name": "OpenAI",
            "api": "https://api.openai.com/v1",
            "models": {
                "gpt-9-omni": {
                    "id": "gpt-9-omni",
                    "name": "GPT-9 Omni",
                    "limit": {"context": float("inf"), "output": float("inf")},
                    "cost": {"output": float("inf")},
                }
            },
        }
    }

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return raw_payload

    class FakeAsyncClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def get(self, url: str) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(
        "deeptutor.services.llm.models_dev_catalog.httpx.AsyncClient", FakeAsyncClient
    )
    updated = await refresh_models_dev_catalog()
    assert updated["source"] == "remote"
    assert updated["last_error"] is None
    assert models_dev_catalog.lookup_catalog_model("gpt-9-omni").context_window is None


@pytest.mark.asyncio
async def test_online_refresh_is_shared_across_workers_via_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.llm import models_dev_catalog

    raw_payload: dict[str, Any] = {
        "openai": {
            "id": "openai",
            "name": "OpenAI",
            "api": "https://api.openai.com/v1",
            "models": {
                "gpt-9-omni": {
                    "id": "gpt-9-omni",
                    "name": "GPT-9 Omni",
                    "limit": {"context": 2_000_000, "output": 128_000},
                }
            },
        }
    }

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return raw_payload

    class FakeAsyncClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def get(self, url: str) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(
        "deeptutor.services.llm.models_dev_catalog.httpx.AsyncClient", FakeAsyncClient
    )
    await refresh_models_dev_catalog()
    assert models_dev_catalog.refreshed_catalog_cache_path().is_file()

    # A second worker process starts with an empty in-memory index and must
    # pick up the refreshed snapshot written by the first one.
    models_dev_catalog._active_index = None
    status = models_dev_catalog.get_models_dev_catalog_status()
    assert status["source"] == "remote"
    assert status["model_count"] == 1
    assert known_context_window("gpt-9-omni", binding="openai") == 2_000_000


def test_warm_worker_observes_refresh_and_recovers_from_broken_cache() -> None:
    from deeptutor.services.llm import models_dev_catalog as catalog

    assert get_models_dev_catalog_status()["source"] == "bundled"
    snapshot = distill_models_dev_payload(
        {
            "demo": {
                "id": "demo",
                "name": "Demo",
                "models": {
                    "demo-only": {"id": "demo-only", "name": "Demo", "limit": {"context": 98304}}
                },
            }
        },
        snapshot_date="2026-12-01",
    )
    catalog._write_cached_snapshot(snapshot)
    assert lookup_catalog_context_window("demo-only") == 98304
    catalog.refreshed_catalog_cache_path().write_text("{", encoding="utf-8")
    assert get_models_dev_catalog_status()["source"] == "bundled"
    assert lookup_catalog_context_window("demo-only") is None
