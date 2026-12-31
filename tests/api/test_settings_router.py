from __future__ import annotations

import contextlib
from copy import deepcopy
import json
from types import SimpleNamespace
from typing import Any

from pydantic import ValidationError
import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.codex_auth.contracts import CodexAuthError
from deeptutor.services.config.provider_runtime import (
    ResolvedEmbeddingConfig,
    ResolvedLLMConfig,
)
from deeptutor.services.config.runtime_settings import RuntimeSettingsService
from deeptutor.services.embedding import client as embedding_client_module
from deeptutor.services.embedding import config as embedding_config_module
from deeptutor.services.llm import client as llm_client_module
from deeptutor.services.llm import config as llm_config_module
from deeptutor.services.settings import interface_settings


def test_load_ui_settings_migrates_legacy_language_to_response_language(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    settings_file = tmp_path / "interface.json"
    settings_file.write_text('{"theme": "snow", "language": "zh"}', encoding="utf-8")
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)

    settings = settings_router.load_ui_settings()

    assert settings["language"] == "zh"
    assert settings["response_language"] == "zh"


def test_both_readers_of_interface_json_agree_on_a_legacy_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The router and the service must read the same file the same way.

    ``interface.json`` has two readers: ``interface_settings.get_ui_settings``
    (used by the turn path) and the router's ``load_ui_settings`` (which layers
    the API's superset of defaults on top). They resolve the language pair
    through one shared helper precisely so a legacy file can't mean different
    things depending on which one asked.
    """
    from deeptutor.services.settings import interface_settings

    settings_file = tmp_path / "interface.json"
    settings_file.write_text('{"theme": "dark", "language": "zh"}', encoding="utf-8")
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)

    from_router = settings_router.load_ui_settings()
    from_service = interface_settings.get_ui_settings()

    for field in ("language", "response_language"):
        assert from_router[field] == from_service[field] == "zh"


@pytest.mark.asyncio
async def test_ui_languages_are_persisted_independently(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(theme="snow", language="en", response_language="zh")
    )

    assert response["language"] == "en"
    assert response["response_language"] == "zh"


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["fr", "uk", "pl", "pt", "vi", "ja", "tr", "ko", "es"])
async def test_ui_settings_persist_supported_languages_independently(
    monkeypatch: pytest.MonkeyPatch, tmp_path, language: str
) -> None:
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(theme="snow", language=language, response_language="en")
    )

    assert response["language"] == language
    assert response["response_language"] == "en"
    persisted = settings_router.load_ui_settings()
    assert persisted["language"] == language
    assert persisted["response_language"] == "en"
    assert (await settings_router.get_ui_settings())["language"] == language
    assert settings_router.LanguageUpdate(language=language).language == language


def test_ui_settings_update_rejects_unsupported_language() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        settings_router.UISettingsUpdate(language="xx")
    with pytest.raises(ValidationError):
        settings_router.UISettingsUpdate(response_language="xx")


@pytest.mark.asyncio
async def test_ui_accepts_extended_response_languages(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(language="en", response_language="ja")
    )
    assert response["response_language"] == "ja"

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(response_language="pt")
    )
    assert response["response_language"] == "pt"

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(response_language="ms")
    )
    assert response["response_language"] == "ms"
    assert settings_router.load_ui_settings()["response_language"] == "ms"

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(response_language="vi")
    )
    assert response["response_language"] == "vi"
    assert settings_router.load_ui_settings()["response_language"] == "vi"

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(response_language="hi")
    )
    assert response["response_language"] == "hi"
    assert settings_router.load_ui_settings()["response_language"] == "hi"

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(response_language="fa")
    )
    assert response["response_language"] == "fa"
    assert settings_router.load_ui_settings()["response_language"] == "fa"


@pytest.mark.asyncio
async def test_changing_ui_language_to_vietnamese_keeps_an_existing_response_preference(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)

    await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(language="en", response_language="ja")
    )
    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(language="vi")
    )

    assert response["language"] == "vi"
    assert response["response_language"] == "ja"

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(response_language="vi")
    )
    assert response["language"] == "vi"
    assert response["response_language"] == "vi"

    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(language="en")
    )
    assert response["language"] == "en"
    assert response["response_language"] == "vi"


class _FakeEmbeddingAdapter:
    def __init__(self, config: dict[str, Any]):
        self.config = config

    async def embed(self, request):
        return type("EmbeddingResponse", (), {"embeddings": [[] for _ in request.texts]})()


class _FakeCatalogService:
    def __init__(self, catalog: dict[str, Any]):
        self._catalog = deepcopy(catalog)

    def save(self, catalog: dict[str, Any]) -> dict[str, Any]:
        self._catalog = deepcopy(catalog)
        return deepcopy(self._catalog)

    def load(self) -> dict[str, Any]:
        return deepcopy(self._catalog)

    def apply(self, catalog: dict[str, Any]) -> dict[str, Any]:
        current = self.save(catalog)
        return {
            "catalog_path": "memory://model_catalog.json",
            "services": list(current["services"]),
        }


class _FakeCodexOAuthService:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def start_login(self) -> dict[str, Any]:
        self.calls.append("start")
        return {
            "operation_id": "operation-1",
            "authorize_url": "https://auth.openai.com/oauth/authorize?state=opaque",
            "expires_in": 300,
        }

    def public_status(self) -> dict[str, Any]:
        self.calls.append("status")
        return {
            "connection": "connected",
            "operation_id": None,
            "operation_state": None,
            "model_count": 1,
            "catalog_source": "live",
            "catalog_fetched_at": 1_000,
            "active_model": "gpt-5.6-sol",
            "activated": False,
            "error_code": None,
        }

    async def cancel_login(self) -> dict[str, Any]:
        self.calls.append("cancel")
        return self.public_status()

    async def logout(self) -> dict[str, Any]:
        self.calls.append("logout")
        return self.public_status()

    async def refresh_models(self) -> dict[str, Any]:
        self.calls.append("refresh")
        return self.public_status()


def _build_catalog(
    *,
    llm_model: str,
    llm_base_url: str,
    llm_api_key: str,
    embedding_model: str,
    embedding_base_url: str,
    embedding_api_key: str,
) -> dict[str, Any]:
    return {
        "version": 1,
        "services": {
            "llm": {
                "active_profile_id": "llm-profile-default",
                "active_model_id": "llm-model-default",
                "profiles": [
                    {
                        "id": "llm-profile-default",
                        "name": "Default LLM Endpoint",
                        "binding": "openai",
                        "base_url": llm_base_url,
                        "api_key": llm_api_key,
                        "api_version": "",
                        "extra_headers": {},
                        "models": [
                            {
                                "id": "llm-model-default",
                                "name": llm_model,
                                "model": llm_model,
                            }
                        ],
                    }
                ],
            },
            "embedding": {
                "active_profile_id": "embedding-profile-default",
                "active_model_id": "embedding-model-default",
                "profiles": [
                    {
                        "id": "embedding-profile-default",
                        "name": "Default Embedding Endpoint",
                        "binding": "openai",
                        "base_url": embedding_base_url,
                        "api_key": embedding_api_key,
                        "api_version": "",
                        "extra_headers": {},
                        "models": [
                            {
                                "id": "embedding-model-default",
                                "name": embedding_model,
                                "model": embedding_model,
                                "dimension": "1536",
                            }
                        ],
                    }
                ],
            },
            "search": {
                "active_profile_id": None,
                "profiles": [],
            },
        },
    }


def _managed_codex_profile(
    supported: list[str],
    reasoning_effort: str | None = None,
    *,
    account_binding: str | None = "account-binding",
) -> dict[str, Any]:
    model = {
        "id": "llm-model-openai-codex-sol",
        "name": "GPT 5.6 Sol",
        "model": "gpt-5.6-sol",
        "context_window": "128000",
        "context_window_source": "metadata",
        "codex_supported_reasoning_levels": supported,
    }
    if reasoning_effort is not None:
        model["reasoning_effort"] = reasoning_effort
    profile = {
        "id": "llm-profile-openai-codex-managed",
        "name": "OpenAI Codex",
        "binding": "openai_codex",
        "base_url": "https://chatgpt.com/backend-api",
        "api_key": "",
        "managed_by": "openai_codex_oauth",
        "read_only": True,
        "models": [model],
    }
    if account_binding is not None:
        profile["codex_account_binding"] = account_binding
    return profile


def _patch_runtime(
    monkeypatch: pytest.MonkeyPatch,
    service: _FakeCatalogService,
) -> None:
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)
    monkeypatch.setattr(
        embedding_client_module,
        "_resolve_adapter_class",
        lambda _binding: _FakeEmbeddingAdapter,
    )

    def _resolve_llm_runtime_config() -> ResolvedLLMConfig:
        catalog = service.load()
        profile = catalog["services"]["llm"]["profiles"][0]
        model = profile["models"][0]
        return ResolvedLLMConfig(
            model=model["model"],
            provider_name=profile["binding"],
            provider_mode="standard",
            binding_hint=profile["binding"],
            binding=profile["binding"],
            api_key=profile["api_key"],
            base_url=profile["base_url"],
            effective_url=profile["base_url"],
            api_version=None,
            extra_headers={},
            reasoning_effort=None,
        )

    def _resolve_embedding_runtime_config() -> ResolvedEmbeddingConfig:
        catalog = service.load()
        profile = catalog["services"]["embedding"]["profiles"][0]
        model = profile["models"][0]
        return ResolvedEmbeddingConfig(
            model=model["model"],
            provider_name=profile["binding"],
            provider_mode="standard",
            binding_hint=profile["binding"],
            binding=profile["binding"],
            api_key=profile["api_key"],
            base_url=profile["base_url"],
            effective_url=profile["base_url"],
            api_version=None,
            extra_headers={},
            dimension=int(model["dimension"]),
            request_timeout=60,
            batch_size=10,
        )

    monkeypatch.setattr(
        llm_config_module,
        "resolve_llm_runtime_config",
        _resolve_llm_runtime_config,
    )
    monkeypatch.setattr(
        embedding_config_module,
        "resolve_embedding_runtime_config",
        _resolve_embedding_runtime_config,
    )


@pytest.mark.asyncio
async def test_network_settings_roundtrip_normalizes_cors_origins(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    service.save_system({"backend_port": 8001, "frontend_port": 3782})
    service.save_auth({"enabled": True, "cookie_secure": True})
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)

    payload = settings_router.NetworkSettingsUpdate(
        backend_port=8101,
        frontend_port=3882,
        public_api_base="https://api.example.com/deeptutor",
        cors_origins=["app.example.com; https://learn.example.com/path"],
    )

    response = await settings_router.update_network_settings(payload)

    assert response["settings"]["backend_port"] == 8101
    assert response["settings"]["public_api_base"] == "https://api.example.com/deeptutor"
    assert response["settings"]["cors_origins"] == [
        "http://app.example.com",
        "https://learn.example.com",
    ]
    assert response["effective"]["cors_mode"] == "explicit"
    assert response["auth"]["cross_site_cookie_ready"] is True


@pytest.mark.asyncio
async def test_web_fetch_settings_roundtrip_and_validation(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from fastapi import HTTPException

    from deeptutor.services.config.provider_runtime import FETCH_PROVIDERS

    service = RuntimeSettingsService(
        tmp_path / "settings", process_env={"DEEPTUTOR_FETCH_BACKEND": "deepseek"}
    )
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)

    initial = await settings_router.get_web_fetch_settings()
    # The dropdown mirrors the backend FETCH_PROVIDERS table, and the env
    # override shows up as effective without being the stored choice.
    assert [choice["value"] for choice in initial["choices"]] == list(FETCH_PROVIDERS)
    assert initial["settings"]["backend"] == "local"
    assert initial["effective"]["backend"] == "deepseek"

    response = await settings_router.update_web_fetch_settings(
        settings_router.WebFetchSettingsUpdate(backend="DeepSeek")
    )
    assert response["settings"]["backend"] == "deepseek"
    assert response["effective"]["backend"] == "deepseek"
    # The write loads without process overrides, so the deployment env value
    # is never baked into system.json as if the operator had chosen it.
    assert service.load_system(include_process_overrides=False)["web_fetch_backend"] == ("deepseek")

    with pytest.raises(HTTPException) as excinfo:
        await settings_router.update_web_fetch_settings(
            settings_router.WebFetchSettingsUpdate(backend="tarball")
        )
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_chat_attachment_settings_roundtrip(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    service.save_system({"backend_port": 8001, "frontend_port": 3782})
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)

    initial = await settings_router.get_chat_attachment_settings()
    assert initial["settings"]["max_file_mb"] == 20
    assert initial["effective"]["max_file_bytes"] == 20 * 1024 * 1024

    payload = settings_router.ChatAttachmentSettingsUpdate(
        max_file_mb=100,
        max_total_mb=200,
        max_chars_per_doc=400_000,
        max_chars_total=300_000,
    )
    response = await settings_router.update_chat_attachment_settings(payload)

    assert response["settings"]["max_file_mb"] == 100
    assert response["settings"]["max_total_mb"] == 200
    assert response["effective"]["max_total_bytes"] == 200 * 1024 * 1024
    # WS frame ceiling covers the base64-inflated total.
    assert response["effective"]["ws_max_size"] > (200 * 1024 * 1024 * 4) // 3
    # Other system.json keys survive the partial update.
    stored = service.load_system(include_process_overrides=False)
    assert stored["backend_port"] == 8001
    assert stored["chat_attachment_max_chars_per_doc"] == 400_000


@pytest.mark.asyncio
async def test_chat_starter_settings_keep_ask_hint_when_omitted(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from deeptutor.services.settings import starter_settings

    monkeypatch.setattr(
        starter_settings,
        "get_path_service",
        lambda: SimpleNamespace(get_settings_file=lambda name: tmp_path / f"{name}.json"),
    )

    initial = await settings_router.get_chat_starter_settings()
    assert initial["settings"]["ask_hint_enabled"] is True

    turned_off = await settings_router.update_chat_starter_settings(
        settings_router.ChatStarterSettingsUpdate(trace_count=20, ask_hint_enabled=False)
    )
    assert turned_off["settings"]["ask_hint_enabled"] is False

    # A client that predates the switch only sends trace_count.
    legacy = await settings_router.update_chat_starter_settings(
        settings_router.ChatStarterSettingsUpdate(trace_count=30)
    )
    assert legacy["settings"] == {"version": 1, "trace_count": 30, "ask_hint_enabled": False}


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "model_version"), [("cloud", "vlm"), ("local", "hybrid-engine")])
async def test_mineru_settings_roundtrip_redacts_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path, mode: str, model_version: str
) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)

    payload = settings_router.MinerUSettingsUpdate(
        mode=mode,
        api_base_url="https://mineru.net/",
        api_token="secret-token",
        model_version=model_version,
    )
    response = await settings_router.update_mineru_settings(payload)

    # The raw token never leaves the backend; only a boolean flag does.
    assert response["api_token_set"] is True
    assert "api_token" not in response["settings"]
    assert response["settings"]["mode"] == mode
    assert response["settings"]["api_base_url"] == "https://mineru.net"
    assert response["settings"]["model_version"] == model_version
    assert response["backend_options"]["local"] == ["pipeline", "vlm-engine", "hybrid-engine"]
    # Persisted on disk under the canonical key.
    assert service.load_mineru()["api_token"] == "secret-token"
    assert service.load_mineru()["model_version"] == model_version


def test_mineru_cloud_rejects_hybrid_backend() -> None:
    with pytest.raises(ValidationError, match="cloud mode supports: pipeline, vlm"):
        settings_router.MinerUSettingsUpdate(mode="cloud", model_version="hybrid")


@pytest.mark.asyncio
async def test_mineru_settings_accept_token_array(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)

    response = await settings_router.update_mineru_settings(
        settings_router.MinerUSettingsUpdate(
            mode="cloud",
            api_token=[" token-a ", "token-b"],
        )
    )

    assert response["api_token_set"] is True
    assert "api_token" not in response["settings"]
    assert service.load_mineru()["api_token"] == ["token-a", "token-b"]


@pytest.mark.asyncio
async def test_mineru_token_tristate_keep_then_clear(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)
    service.save_mineru({"mode": "cloud", "api_token": "keep-me"})

    # api_token=None → keep the stored token.
    await settings_router.update_mineru_settings(
        settings_router.MinerUSettingsUpdate(mode="cloud", api_token=None)
    )
    assert service.load_mineru()["api_token"] == "keep-me"

    # api_token="" → explicitly clear it.
    await settings_router.update_mineru_settings(
        settings_router.MinerUSettingsUpdate(mode="cloud", api_token="")
    )
    assert service.load_mineru()["api_token"] == ""


@pytest.mark.asyncio
async def test_mineru_test_connection_reports_missing_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)

    result = await settings_router.test_mineru_connection(
        settings_router.MinerUSettingsUpdate(mode="cloud", api_token="")
    )
    assert result["ok"] is False
    assert "token" in result["message"].lower()


@pytest.mark.asyncio
async def test_mineru_payload_includes_local_cli_probe(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from deeptutor.services.parsing.engines.mineru import backend as mineru_backend

    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)
    monkeypatch.setattr(
        mineru_backend,
        "local_cli_probe",
        lambda *a: {"found": True, "command": "mineru", "path": "/env/bin/mineru"},
    )

    payload = await settings_router.get_mineru_settings()
    assert payload["local_cli"] == {
        "found": True,
        "command": "mineru",
        "path": "/env/bin/mineru",
    }


@pytest.mark.asyncio
async def test_mineru_test_connection_local_mode(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    from deeptutor.services.parsing.engines.mineru import backend as mineru_backend

    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)
    cli = tmp_path / "mineru"
    cli.touch(mode=0o700)

    # CLI present → ok with version detail.
    monkeypatch.setattr(
        mineru_backend,
        "local_cli_probe",
        lambda *a: {"found": True, "command": "mineru", "path": str(cli)},
    )
    monkeypatch.setattr(mineru_backend, "local_cli_version", lambda cmd: "mineru, version 3.4.5")
    result = await settings_router.test_mineru_connection(
        settings_router.MinerUSettingsUpdate(mode="local")
    )
    assert result["ok"] is True
    assert "3.4.5" in result["message"]
    assert result["supported_backends"] == ["pipeline", "vlm-engine", "hybrid-engine"]

    for version in ("2.5.0", "4.0.0"):
        mineru_backend._cached_cli_version.cache_clear()
        monkeypatch.setattr(
            mineru_backend, "local_cli_version", lambda cmd, v=version: f"mineru, version {v}"
        )
        result = await settings_router.test_mineru_connection(
            settings_router.MinerUSettingsUpdate(mode="local")
        )
        assert result["ok"] is True
        assert 'uv pip install -U "mineru[all]>=3.4.5,<4"' in result["message"]
        assert result["supported_backends"] == ["hybrid-engine"]
        incompatible = await settings_router.test_mineru_connection(
            settings_router.MinerUSettingsUpdate(mode="local", model_version="vlm-engine")
        )
        assert incompatible["ok"] is False
        assert incompatible["supported_backends"] == ["hybrid-engine"]
        unsupported_options = await settings_router.test_mineru_connection(
            settings_router.MinerUSettingsUpdate(mode="local", is_ocr=True)
        )
        assert unsupported_options["ok"] is False
        assert "cannot apply the selected parsing options" in unsupported_options["message"]

    mineru_backend._cached_cli_version.cache_clear()
    monkeypatch.setattr(mineru_backend, "local_cli_version", lambda _cmd: "mineru, version 3.4.4")
    previous_pipeline = await settings_router.test_mineru_connection(
        settings_router.MinerUSettingsUpdate(mode="local", model_version="pipeline")
    )
    assert previous_pipeline["ok"] is True
    assert previous_pipeline["supported_backends"] == ["pipeline", "hybrid-engine"]

    # CLI absent → actionable failure message.
    monkeypatch.setattr(
        mineru_backend, "local_cli_probe", lambda *a: {"found": False, "command": "", "path": ""}
    )
    result = await settings_router.test_mineru_connection(
        settings_router.MinerUSettingsUpdate(mode="local")
    )
    assert result["ok"] is False
    assert "not found" in result["message"].lower()

    # Bad configured path → message points at the path, not at PATH install.
    monkeypatch.setattr(
        mineru_backend,
        "local_cli_probe",
        lambda *a: {"found": False, "command": "", "path": "/bad/mineru", "source": "configured"},
    )
    result = await settings_router.test_mineru_connection(
        settings_router.MinerUSettingsUpdate(mode="local", local_cli_path="/bad/mineru")
    )
    assert result["ok"] is False
    assert "/bad/mineru" in result["message"]


@pytest.mark.asyncio
async def test_mineru_models_download_start_requires_downloader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.parsing.engines.mineru import models as mineru_models

    monkeypatch.setattr(
        mineru_models, "resolve_models_downloader", lambda p: {"found": False, "path": ""}
    )
    result = await settings_router.start_mineru_models_download(
        settings_router.MinerUModelDownloadPayload()
    )
    assert result["ok"] is False
    assert "not found" in result["message"].lower()

    # Configured CLI without a sibling downloader → message names the path.
    monkeypatch.setattr(
        mineru_models,
        "resolve_models_downloader",
        lambda p: {"found": False, "path": "/env/bin/mineru-models-download"},
    )
    result = await settings_router.start_mineru_models_download(
        settings_router.MinerUModelDownloadPayload(local_cli_path="/env/bin/mineru")
    )
    assert result["ok"] is False
    assert "/env/bin/mineru-models-download" in result["message"]


@pytest.mark.asyncio
async def test_mineru_models_download_start_and_status_passthrough(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.parsing.engines.mineru import models as mineru_models

    calls: dict[str, object] = {}

    class _FakeManager:
        def start(self, **kwargs):
            calls.update(kwargs)
            return {"ok": True, "message": ""}

        def status(self, cursor=0):
            return {"state": "running", "lines": ["l1"], "next_cursor": 1, "message": ""}

        def cancel(self):
            return {"ok": True, "message": ""}

    monkeypatch.setattr(
        mineru_models,
        "resolve_models_downloader",
        lambda p: {"found": True, "path": "/env/bin/mineru-models-download"},
    )
    monkeypatch.setattr(mineru_models, "get_model_download_manager", lambda: _FakeManager())

    result = await settings_router.start_mineru_models_download(
        settings_router.MinerUModelDownloadPayload(
            model_type="all", source="modelscope", endpoint="https://hf-mirror.com"
        )
    )
    assert result["ok"] is True
    assert calls["downloader"] == "/env/bin/mineru-models-download"
    assert calls["model_type"] == "all"
    assert calls["source"] == "modelscope"

    status = await settings_router.mineru_models_download_status(cursor=0)
    assert status["lines"] == ["l1"]
    cancel = await settings_router.cancel_mineru_models_download()
    assert cancel["ok"] is True


def test_embedding_provider_choices_use_full_endpoint_urls() -> None:
    embedding = {item["value"]: item for item in settings_router._provider_choices()["embedding"]}

    assert embedding["openrouter"]["base_url"] == "https://openrouter.ai/api/v1/embeddings"
    assert embedding["ollama"]["base_url"] == "http://localhost:11434/api/embed"
    assert embedding["openai"]["base_url"] == "https://api.openai.com/v1/embeddings"
    assert "custom_openai_sdk" not in embedding


def test_media_and_voice_provider_choices_include_dashscope() -> None:
    choices = settings_router._provider_choices()
    services = ("tts", "stt", "imagegen", "videogen")
    dashscope = {
        service: {item["value"]: item for item in choices[service]}["dashscope"]
        for service in services
    }

    assert set(dashscope) == set(services)
    assert all(item["label"] == "Aliyun DashScope" for item in dashscope.values())
    assert all(
        item["base_url"] == "https://dashscope.aliyuncs.com/api/v1" for item in dashscope.values()
    )
    assert dashscope["tts"]["default_model"] == "qwen3-tts-flash"
    # A Qwen voice belongs to its model, so the default model brings one that fits it.
    assert dashscope["tts"]["default_voice"] == "Cherry"
    assert dashscope["stt"]["default_model"] == "paraformer-realtime-v2"
    assert dashscope["imagegen"]["default_model"] == "qwen-image-3.0"
    assert dashscope["videogen"]["default_model"] == "wan3.0-video"


def test_llm_provider_choices_include_atlascloud() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["atlascloud"]["label"] == "Atlas Cloud"
    assert llm["atlascloud"]["base_url"] == "https://api.atlascloud.ai/v1"


def test_llm_provider_choices_include_modelgo() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["modelgo"]["label"] == "ModelGo"
    assert llm["modelgo"]["base_url"] == "https://api.modelgo.ai/v1"
    assert llm["modelgo"]["base_urls"]["anthropic"] == "https://api.modelgo.ai"


def test_llm_provider_choices_include_modelflare() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["modelflare"]["label"] == "Modelflare"
    assert llm["modelflare"]["base_url"] == "https://modelflare.dev/v1"
    assert llm["modelflare"]["base_urls"]["anthropic"] == "https://modelflare.dev"


def test_llm_provider_choices_include_unifically() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["unifically"]["label"] == "Unifically"
    assert llm["unifically"]["base_url"] == "https://api.unifically.com/v1"


def test_llm_provider_choices_include_cheaperinference() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["cheaperinference"]["label"] == "Cheaper Inference"
    assert llm["cheaperinference"]["base_url"] == "https://api.cheaperinference.com/v1"


def test_llm_provider_choices_include_api_route() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["api_route"]["label"] == "API Route"
    assert llm["api_route"]["base_url"] == "https://global.api-route.com/v1"


def test_llm_provider_choices_include_requesty() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["requesty"]["label"] == "Requesty"
    assert llm["requesty"]["base_url"] == "https://router.requesty.ai/v1"


def test_llm_provider_choices_include_futureinfra() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["futureinfra"]["label"] == "FutureInfra"
    assert llm["futureinfra"]["base_url"] == "https://futureinfra.ai/v1/ai"


def test_llm_provider_choices_include_y_api() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["y_api"]["label"] == "Y-API"
    assert llm["y_api"]["base_url"] == "https://api.y-api.bestvirtualgoods.com/v1"


def test_llm_provider_choices_include_onomeo() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["onomeo"]["label"] == "onomeo"
    assert llm["onomeo"]["base_url"] == "https://onomeo.com/v1"


def test_llm_provider_choices_include_fluence() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["fluence"]["label"] == "Fluence"
    assert llm["fluence"]["base_url"] == "https://api.fluence.cloud/v1"


def test_llm_provider_choices_include_runcrate() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["runcrate"]["label"] == "Runcrate"
    assert llm["runcrate"]["base_url"] == "https://api.runcrate.ai/v1"


def test_llm_provider_choices_include_llmtr() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["llmtr"]["label"] == "LLMTR"
    assert llm["llmtr"]["base_url"] == "https://llmtr.com/v1"


def test_llm_provider_choices_include_novita() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["novita"]["label"] == "Novita AI"
    assert llm["novita"]["base_url"] == "https://api.novita.ai/openai"


def test_llm_provider_choices_include_edenai() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["edenai"]["label"] == "Eden AI"
    assert llm["edenai"]["base_url"] == "https://api.edenai.run/v3"


@pytest.mark.asyncio
async def test_get_llm_options_returns_redacted_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    catalog = _build_catalog(
        llm_model="gpt-4o-mini",
        llm_base_url="https://llm.example/v1",
        llm_api_key="secret-key",
        embedding_model="text-embedding-3-small",
        embedding_base_url="https://emb.example/v1/embeddings",
        embedding_api_key="emb-key",
    )
    # A catalog declaration must win over the provider table: gpt-4o-mini is
    # vision-capable by default, so only a declared False can reach the API.
    catalog["services"]["llm"]["profiles"][0]["models"][0]["capabilities"] = {"vision": False}
    service = _FakeCatalogService(catalog)
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)

    response = await settings_router.get_llm_options()

    assert response["active"] == {
        "profile_id": "llm-profile-default",
        "model_id": "llm-model-default",
    }
    assert response["options"][0]["model"] == "gpt-4o-mini"
    # The Document Parsing model dropdown filters on this field (#2037).
    assert response["options"][0]["supports_vision"] is False
    assert "api_key" not in response["options"][0]
    assert "base_url" not in response["options"][0]


@pytest.mark.asyncio
async def test_get_settings_never_returns_catalog_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    catalog = _build_catalog(
        llm_model="gpt-4o-mini",
        llm_base_url="https://llm.example/v1",
        llm_api_key="secret-key",
        embedding_model="text-embedding-3-small",
        embedding_base_url="https://emb.example/v1/embeddings",
        embedding_api_key="emb-key",
    )
    catalog["services"]["llm"]["profiles"][0]["extra_headers"] = {"Authorization": "Bearer secret"}
    service = _FakeCatalogService(catalog)
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)

    response = await settings_router.get_settings()

    llm_profile = response["catalog"]["services"]["llm"]["profiles"][0]
    embedding_profile = response["catalog"]["services"]["embedding"]["profiles"][0]
    assert llm_profile["api_key"] == settings_router.CATALOG_SECRET_MASK
    assert llm_profile["extra_headers"]["Authorization"] == settings_router.CATALOG_SECRET_MASK
    assert embedding_profile["api_key"] == settings_router.CATALOG_SECRET_MASK
    assert "secret-key" not in json.dumps(response)
    assert "emb-key" not in json.dumps(response)


@pytest.fixture(autouse=True)
def _reset_runtime_state() -> None:
    llm_config_module.clear_llm_config_cache()
    llm_client_module.reset_llm_client()
    embedding_client_module.reset_embedding_client()
    yield
    llm_config_module.clear_llm_config_cache()
    llm_client_module.reset_llm_client()
    embedding_client_module.reset_embedding_client()


@pytest.mark.asyncio
async def test_update_catalog_invalidates_runtime_caches(monkeypatch: pytest.MonkeyPatch) -> None:
    initial_catalog = _build_catalog(
        llm_model="gpt-old",
        llm_base_url="https://old-llm.example/v1",
        llm_api_key="old-llm-key",
        embedding_model="text-embedding-old",
        embedding_base_url="https://old-embedding.example/v1/embeddings",
        embedding_api_key="old-embedding-key",
    )
    updated_catalog = _build_catalog(
        llm_model="gpt-new",
        llm_base_url="https://new-llm.example/v1",
        llm_api_key="new-llm-key",
        embedding_model="text-embedding-new",
        embedding_base_url="https://new-embedding.example/v1/embeddings",
        embedding_api_key="new-embedding-key",
    )
    service = _FakeCatalogService(initial_catalog)
    _patch_runtime(monkeypatch, service)

    old_llm_config = llm_config_module.get_llm_config()
    old_llm_client = llm_client_module.get_llm_client()
    old_embedding_client = embedding_client_module.get_embedding_client()

    response = await settings_router.update_catalog(
        settings_router.CatalogPayload(catalog=updated_catalog)
    )

    new_llm_config = llm_config_module.get_llm_config()
    new_llm_client = llm_client_module.get_llm_client()
    new_embedding_client = embedding_client_module.get_embedding_client()

    assert response == {"catalog": settings_router.redact_catalog_secrets(updated_catalog)}
    assert service.load() == updated_catalog
    assert old_llm_config.model == "gpt-old"
    assert new_llm_config.model == "gpt-new"
    assert new_llm_config.base_url == "https://new-llm.example/v1"
    assert new_llm_config is not old_llm_config
    assert new_llm_client is not old_llm_client
    assert new_llm_client.config.model == "gpt-new"
    assert new_embedding_client is not old_embedding_client
    assert new_embedding_client.config.model == "text-embedding-new"
    assert new_embedding_client.config.base_url == "https://new-embedding.example/v1/embeddings"


@pytest.mark.asyncio
async def test_apply_catalog_invalidates_runtime_caches(monkeypatch: pytest.MonkeyPatch) -> None:
    initial_catalog = _build_catalog(
        llm_model="gpt-before-apply",
        llm_base_url="https://before-apply-llm.example/v1",
        llm_api_key="before-apply-llm-key",
        embedding_model="text-embedding-before-apply",
        embedding_base_url="https://before-apply-embedding.example/v1/embeddings",
        embedding_api_key="before-apply-embedding-key",
    )
    applied_catalog = _build_catalog(
        llm_model="gpt-after-apply",
        llm_base_url="https://after-apply-llm.example/v1",
        llm_api_key="after-apply-llm-key",
        embedding_model="text-embedding-after-apply",
        embedding_base_url="https://after-apply-embedding.example/v1/embeddings",
        embedding_api_key="after-apply-embedding-key",
    )
    service = _FakeCatalogService(initial_catalog)
    _patch_runtime(monkeypatch, service)

    llm_config_module.get_llm_config()
    old_llm_client = llm_client_module.get_llm_client()
    old_embedding_client = embedding_client_module.get_embedding_client()

    response = await settings_router.apply_catalog(
        settings_router.CatalogPayload(catalog=applied_catalog)
    )

    new_llm_config = llm_config_module.get_llm_config()
    new_llm_client = llm_client_module.get_llm_client()
    new_embedding_client = embedding_client_module.get_embedding_client()

    assert response["catalog"] == settings_router.redact_catalog_secrets(applied_catalog)
    assert service.load() == applied_catalog
    assert response["runtime"]["catalog_path"]
    assert new_llm_config.model == "gpt-after-apply"
    assert new_llm_client is not old_llm_client
    assert new_llm_client.config.base_url == "https://after-apply-llm.example/v1"
    assert new_embedding_client is not old_embedding_client
    assert new_embedding_client.config.model == "text-embedding-after-apply"


@pytest.mark.parametrize("endpoint", ["apply", "catalog"])
def test_denied_catalog_replace_retains_settings_draft_and_runtime(
    tmp_path, monkeypatch: pytest.MonkeyPatch, endpoint: str
) -> None:
    """#1984: a denied atomic save returns useful HTTP feedback without losing edits."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.services.config import model_catalog
    from deeptutor.services.config.settings_draft import SettingsDraftService

    service = model_catalog.ModelCatalogService(tmp_path / "model_catalog.json")
    current = service.save(
        _build_catalog(
            llm_model="gpt-test",
            llm_base_url="https://llm.example/v1",
            llm_api_key="test-key",
            embedding_model="embedding-test",
            embedding_base_url="https://embedding.example/v1",
            embedding_api_key="test-key",
        )
    )
    proposed = deepcopy(current)
    proposed["services"]["llm"]["profiles"][0]["name"] = "Unapplied change"
    draft = SettingsDraftService(tmp_path / "settings_draft.json")
    draft.save({"catalog": proposed})
    saved_bytes = service.path.read_bytes()
    saved_draft = draft.load()
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)
    monkeypatch.setattr(settings_router, "get_settings_draft_service", lambda: draft)
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)
    resets = []
    monkeypatch.setattr(llm_client_module, "reset_llm_client", lambda: resets.append("llm"))
    monkeypatch.setattr(
        embedding_client_module, "reset_embedding_client", lambda: resets.append("embedding")
    )
    original_replace = model_catalog.os.replace

    def denied_replace(source, target):
        if target == service.path:
            raise PermissionError(13, "Access denied: private diagnostic", str(target))
        return original_replace(source, target)

    monkeypatch.setattr(model_catalog.os, "replace", denied_replace)
    app = FastAPI()
    app.include_router(settings_router.router, prefix="/api/settings")
    client = TestClient(app, raise_server_exceptions=False)
    response = (
        client.post("/api/settings/apply")
        if endpoint == "apply"
        else client.put("/api/settings/catalog", json={"catalog": proposed})
    )

    assert response.status_code == 503
    assert "service account" in response.json()["detail"]
    assert "private diagnostic" not in response.text
    assert str(tmp_path) not in response.text
    assert service.path.read_bytes() == saved_bytes
    assert draft.load() == saved_draft
    assert resets == []
    assert not list(tmp_path.glob(".model_catalog.json.*.tmp"))

    # The retained draft remains applicable after the external denial is removed.
    monkeypatch.setattr(model_catalog.os, "replace", original_replace)
    assert client.post("/api/settings/apply").status_code == 200
    assert service.load()["services"]["llm"]["profiles"][0]["name"] == "Unapplied change"
    assert resets == ["llm", "embedding"]


@pytest.fixture
def damaged_catalog(tmp_path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A stored provider that a stray comma has put out of reach."""
    from deeptutor.services.config.model_catalog import ModelCatalogService
    from deeptutor.services.config.settings_draft import SettingsDraftService

    service = ModelCatalogService(tmp_path / "model_catalog.json")
    service.save(
        _build_catalog(
            llm_model="gpt-test",
            llm_base_url="https://llm.example/v1",
            llm_api_key="test-key",
            embedding_model="embedding-test",
            embedding_base_url="https://embedding.example/v1",
            embedding_api_key="test-key",
        )
    )
    intact = service.path.read_bytes()
    damaged = intact.replace(b'"gpt-test",', b'"gpt-test",,', 1)
    service.path.write_bytes(damaged)
    draft = SettingsDraftService(tmp_path / "settings_draft.json")
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)
    monkeypatch.setattr(settings_router, "get_settings_draft_service", lambda: draft)
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)
    return SimpleNamespace(path=service.path, intact=intact, damaged=damaged)


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["catalog", "apply", "draft", "preset"])
async def test_settings_page_cannot_replace_an_unreadable_catalog(
    damaged_catalog: SimpleNamespace, endpoint: str
) -> None:
    """The page shows the defaults then, so what it sends would drop the saved provider."""
    from deeptutor.core.errors import AccessError

    page = (await settings_router.get_catalog())["catalog"]
    assert page["services"]["llm"]["profiles"] == []
    requests = {
        "catalog": lambda: settings_router.update_catalog(
            settings_router.CatalogPayload(catalog=page)
        ),
        "apply": lambda: settings_router.apply_catalog(
            settings_router.CatalogPayload(catalog=page)
        ),
        "draft": lambda: settings_router.update_settings_draft(
            settings_router.SettingsDraftPayload(catalog=page)
        ),
        "preset": lambda: settings_router.stage_settings_preset(
            "university_study", settings_router.SettingsPresetDraftRequest(catalog=page)
        ),
    }
    with pytest.raises(AccessError) as refused:
        await requests[endpoint]()

    assert refused.value.status_code == 503
    assert "model_catalog.json" in refused.value.detail
    assert damaged_catalog.path.read_bytes() == damaged_catalog.damaged

    # Apply promotes a stored draft. One made from the defaults would undo the
    # repair, so none may be left behind.
    damaged_catalog.path.write_bytes(damaged_catalog.intact)
    await settings_router.apply_catalog()
    stored = json.loads(damaged_catalog.path.read_bytes())
    assert stored == json.loads(damaged_catalog.intact)


@pytest.mark.asyncio
async def test_unreadable_catalog_does_not_block_other_settings_drafts(
    damaged_catalog: SimpleNamespace,
) -> None:
    """Ordinary users stage their own preferences here and never send a catalog."""
    payload = settings_router.SettingsDraftPayload(extensions={"ui": {"theme": "dark"}})

    saved = await settings_router.update_settings_draft(payload)

    assert saved["draft"]["extensions"] == {"ui": {"theme": "dark"}}
    assert damaged_catalog.path.read_bytes() == damaged_catalog.damaged


@pytest.mark.asyncio
async def test_reapplying_an_unchanged_catalog_keeps_the_runtime_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An apply that changes nothing must not reset the shared clients.

    The clients are process-wide singletons; resetting them flips the client
    out from under any turn that is mid-call and hangs that turn in the
    provider retry ladder. A settings visit that re-applies the same
    configuration — the shape a cold-start first message keeps meeting
    (#1421) — has nothing to invalidate.
    """
    catalog = _build_catalog(
        llm_model="gpt-same",
        llm_base_url="https://same-llm.example/v1",
        llm_api_key="same-llm-key",
        embedding_model="text-embedding-same",
        embedding_base_url="https://same-embedding.example/v1/embeddings",
        embedding_api_key="same-embedding-key",
    )
    service = _FakeCatalogService(catalog)
    _patch_runtime(monkeypatch, service)

    llm_config_module.get_llm_config()
    old_llm_client = llm_client_module.get_llm_client()
    old_embedding_client = embedding_client_module.get_embedding_client()

    response = await settings_router.apply_catalog(settings_router.CatalogPayload(catalog=catalog))

    new_llm_client = llm_client_module.get_llm_client()
    new_embedding_client = embedding_client_module.get_embedding_client()

    assert response["catalog"] == settings_router.redact_catalog_secrets(catalog)
    assert new_llm_client is old_llm_client
    assert new_embedding_client is old_embedding_client
    assert new_llm_client.config.model == "gpt-same"


@pytest.mark.asyncio
async def test_re_saving_an_unchanged_catalog_keeps_the_runtime_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``PUT /catalog`` with the stored catalog skips the reset too."""
    catalog = _build_catalog(
        llm_model="gpt-put",
        llm_base_url="https://put-llm.example/v1",
        llm_api_key="put-llm-key",
        embedding_model="text-embedding-put",
        embedding_base_url="https://put-embedding.example/v1/embeddings",
        embedding_api_key="put-embedding-key",
    )
    service = _FakeCatalogService(catalog)
    _patch_runtime(monkeypatch, service)

    old_llm_client = llm_client_module.get_llm_client()
    old_embedding_client = embedding_client_module.get_embedding_client()

    response = await settings_router.update_catalog(settings_router.CatalogPayload(catalog=catalog))

    assert response == {"catalog": settings_router.redact_catalog_secrets(catalog)}
    assert llm_client_module.get_llm_client() is old_llm_client
    assert embedding_client_module.get_embedding_client() is old_embedding_client


@pytest.mark.asyncio
async def test_finishing_the_tour_without_edits_keeps_the_runtime_clients(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The tour is the cold start #1421 described, and it applies on exit.

    Completing it with nothing changed used to reset the shared clients while
    the learner's first message was already in flight.
    """
    catalog = _build_catalog(
        llm_model="gpt-tour",
        llm_base_url="https://tour-llm.example/v1",
        llm_api_key="tour-llm-key",
        embedding_model="text-embedding-tour",
        embedding_base_url="https://tour-embedding.example/v1/embeddings",
        embedding_api_key="tour-embedding-key",
    )
    service = _FakeCatalogService(catalog)
    _patch_runtime(monkeypatch, service)
    monkeypatch.setattr(settings_router, "_tour_cache_file", lambda: tmp_path / "tour.json")

    old_llm_client = llm_client_module.get_llm_client()
    old_embedding_client = embedding_client_module.get_embedding_client()

    await settings_router.complete_tour(None)

    assert llm_client_module.get_llm_client() is old_llm_client
    assert embedding_client_module.get_embedding_client() is old_embedding_client


@pytest.mark.asyncio
async def test_reapplying_one_unchanged_service_keeps_the_runtime_clients(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Applying a single service that already holds that value resets nothing."""
    catalog = _build_catalog(
        llm_model="gpt-service",
        llm_base_url="https://service-llm.example/v1",
        llm_api_key="service-llm-key",
        embedding_model="text-embedding-service",
        embedding_base_url="https://service-embedding.example/v1/embeddings",
        embedding_api_key="service-embedding-key",
    )
    from deeptutor.services.config.settings_draft import SettingsDraftService

    service = _FakeCatalogService(catalog)
    _patch_runtime(monkeypatch, service)
    draft_service = SettingsDraftService(tmp_path / "settings_draft.json")
    monkeypatch.setattr(settings_router, "get_settings_draft_service", lambda: draft_service)

    old_llm_client = llm_client_module.get_llm_client()
    old_embedding_client = embedding_client_module.get_embedding_client()

    await settings_router.apply_catalog_service(
        settings_router.CatalogServicePayload(service="llm", config=catalog["services"]["llm"])
    )

    assert llm_client_module.get_llm_client() is old_llm_client
    assert embedding_client_module.get_embedding_client() is old_embedding_client


@pytest.mark.asyncio
async def test_apply_catalog_service_only_promotes_the_selected_service_and_updates_saved_draft(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from deeptutor.services.config.settings_draft import SettingsDraftService

    live = _build_catalog(
        llm_model="gpt-live",
        llm_base_url="https://llm.example/v1",
        llm_api_key="llm-key",
        embedding_model="text-embedding-live",
        embedding_base_url="https://embedding.example/v1/embeddings",
        embedding_api_key="embedding-key",
    )
    live["services"]["stt"] = {
        "active_profile_id": "stt-profile",
        "active_model_id": "stt-model",
        "profiles": [
            {
                "id": "stt-profile",
                "name": "Live STT",
                "binding": "openai",
                "base_url": "https://old-stt.example/v1",
                "api_key": "old-stt-key",
                "api_version": "",
                "extra_headers": {},
                "models": [{"id": "stt-model", "name": "Whisper", "model": "whisper-1"}],
            }
        ],
    }
    draft = deepcopy(live)
    draft["services"]["stt"]["profiles"][0]["base_url"] = "https://new-stt.example/v1"
    draft["services"]["stt"]["profiles"][0]["api_key"] = "new-stt-key"
    draft["services"]["llm"]["profiles"][0]["name"] = "Unapplied LLM edit"

    catalog_service = _FakeCatalogService(live)
    draft_service = SettingsDraftService(tmp_path / "settings_draft.json")
    draft_service.save({"catalog": draft, "extensions": {"network": {"backend_port": 9000}}})
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: catalog_service)
    monkeypatch.setattr(settings_router, "get_settings_draft_service", lambda: draft_service)
    monkeypatch.setattr(settings_router, "_runtime_catalog_write", contextlib.nullcontext)

    response = await settings_router.apply_catalog_service(
        settings_router.CatalogServicePayload(service="stt", config=draft["services"]["stt"])
    )

    applied = catalog_service.load()
    assert applied["services"]["stt"]["profiles"][0]["base_url"] == ("https://new-stt.example/v1")
    assert applied["services"]["stt"]["profiles"][0]["api_key"] == "new-stt-key"
    assert applied["services"]["llm"]["profiles"][0]["name"] == ("Default LLM Endpoint")

    remaining_draft = draft_service.load()
    assert remaining_draft["catalog"]["services"]["stt"] == applied["services"]["stt"]
    assert remaining_draft["catalog"]["services"]["llm"]["profiles"][0]["name"] == (
        "Unapplied LLM edit"
    )
    assert remaining_draft["extensions"] == {"network": {"backend_port": 9000}}
    assert response["draft"] is not None
    assert response["catalog"]["services"]["stt"]["profiles"][0]["api_key"] == (
        settings_router.CATALOG_SECRET_MASK
    )


@pytest.mark.asyncio
async def test_update_catalog_restores_masked_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    current = _build_catalog(
        llm_model="gpt-4o-mini",
        llm_base_url="https://llm.example/v1",
        llm_api_key="stored-llm-key",
        embedding_model="text-embedding-3-small",
        embedding_base_url="https://emb.example/v1/embeddings",
        embedding_api_key="stored-embedding-key",
    )
    service = _FakeCatalogService(current)
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)
    monkeypatch.setattr(settings_router, "_runtime_catalog_write", contextlib.nullcontext)
    draft = settings_router.redact_catalog_secrets(current)
    draft["services"]["llm"]["profiles"][0]["name"] = "Renamed"

    response = await settings_router.update_catalog(settings_router.CatalogPayload(catalog=draft))

    saved = service.load()
    assert saved["services"]["llm"]["profiles"][0]["api_key"] == "stored-llm-key"
    assert saved["services"]["embedding"]["profiles"][0]["api_key"] == ("stored-embedding-key")
    assert response["catalog"]["services"]["llm"]["profiles"][0]["api_key"] == (
        settings_router.CATALOG_SECRET_MASK
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["save", "apply"])
@pytest.mark.parametrize(
    ("supported", "requested", "expected"),
    [
        (["medium"], "high", None),
        (["medium", "high"], "high", "high"),
        (["medium", "high"], None, None),
    ],
)
async def test_catalog_writes_preserve_current_managed_codex_metadata(
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    supported: list[str],
    requested: str | None,
    expected: str | None,
) -> None:
    current = _build_catalog(
        llm_model="gpt-standard",
        llm_base_url="https://llm.example/v1",
        llm_api_key="llm-key",
        embedding_model="text-embedding-current",
        embedding_base_url="https://embedding.example/v1/embeddings",
        embedding_api_key="",
    )
    managed_profile = _managed_codex_profile(
        supported,
        reasoning_effort="medium" if requested is None else None,
    )
    managed_model = managed_profile["models"][0]
    current["services"]["llm"]["profiles"].append(managed_profile)
    current["services"]["llm"]["active_profile_id"] = managed_profile["id"]
    current["services"]["llm"]["active_model_id"] = managed_model["id"]
    service = _FakeCatalogService(current)
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)
    monkeypatch.setattr(settings_router, "_runtime_catalog_write", contextlib.nullcontext)

    stale_draft = deepcopy(current)
    stale_draft["services"]["embedding"]["profiles"][0]["name"] = "Unsaved edit"
    stale_model = stale_draft["services"]["llm"]["profiles"][1]["models"][0]
    stale_model["context_window"] = "272000"
    stale_model["codex_supported_reasoning_levels"] = ["medium", "high", "xhigh"]
    if requested is not None:
        stale_model["reasoning_effort"] = requested
    else:
        stale_model.pop("reasoning_effort", None)
    payload = settings_router.CatalogPayload(catalog=stale_draft)

    if operation == "save":
        await settings_router.update_catalog(payload)
    else:
        await settings_router.apply_catalog(payload)

    stored = service.load()
    stored_model = stored["services"]["llm"]["profiles"][1]["models"][0]
    assert stored_model["context_window"] == "128000"
    assert stored_model["codex_supported_reasoning_levels"] == supported
    assert stored_model.get("reasoning_effort") == expected
    assert stored["services"]["embedding"]["profiles"][0]["name"] == "Unsaved edit"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["save", "apply"])
@pytest.mark.parametrize(
    ("current_binding", "proposed_binding"),
    [
        ("account-b-binding", "account-a-binding"),
        (None, None),
    ],
)
async def test_catalog_write_rejects_unbound_or_cross_account_codex_reasoning_changes(
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    current_binding: str | None,
    proposed_binding: str | None,
) -> None:
    current = _build_catalog(
        llm_model="gpt-standard",
        llm_base_url="https://llm.example/v1",
        llm_api_key="llm-key",
        embedding_model="text-embedding-current",
        embedding_base_url="https://embedding.example/v1/embeddings",
        embedding_api_key="",
    )
    current_profile = _managed_codex_profile(
        ["medium", "high"],
        reasoning_effort="medium",
        account_binding=current_binding,
    )
    current["services"]["llm"]["profiles"].append(current_profile)
    service = _FakeCatalogService(current)
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)
    monkeypatch.setattr(settings_router, "_runtime_catalog_write", contextlib.nullcontext)

    stale_draft = deepcopy(current)
    stale_profile = stale_draft["services"]["llm"]["profiles"][1]
    if proposed_binding is None:
        stale_profile.pop("codex_account_binding", None)
    else:
        stale_profile["codex_account_binding"] = proposed_binding
    stale_profile["models"][0]["reasoning_effort"] = "high"
    payload = settings_router.CatalogPayload(catalog=stale_draft)

    if operation == "save":
        await settings_router.update_catalog(payload)
    else:
        await settings_router.apply_catalog(payload)

    stored_profile = service.load()["services"]["llm"]["profiles"][1]
    assert stored_profile.get("codex_account_binding") == current_binding
    assert stored_profile["models"][0]["reasoning_effort"] == "medium"


@pytest.mark.asyncio
@pytest.mark.parametrize("current_has_managed", [True, False])
async def test_catalog_write_uses_current_managed_codex_profile_presence(
    monkeypatch: pytest.MonkeyPatch,
    current_has_managed: bool,
) -> None:
    base = _build_catalog(
        llm_model="gpt-standard",
        llm_base_url="https://llm.example/v1",
        llm_api_key="llm-key",
        embedding_model="text-embedding-current",
        embedding_base_url="https://embedding.example/v1/embeddings",
        embedding_api_key="",
    )
    current = deepcopy(base)
    stale_draft = deepcopy(base)
    managed_profile = _managed_codex_profile(["medium", "high"])
    if current_has_managed:
        current["services"]["llm"]["profiles"].append(managed_profile)
    else:
        stale_draft["services"]["llm"]["profiles"].append(managed_profile)
    service = _FakeCatalogService(current)
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)
    monkeypatch.setattr(settings_router, "_runtime_catalog_write", contextlib.nullcontext)

    await settings_router.update_catalog(settings_router.CatalogPayload(catalog=stale_draft))

    managed = [
        profile
        for profile in service.load()["services"]["llm"]["profiles"]
        if profile.get("managed_by") == "openai_codex_oauth"
    ]
    assert bool(managed) is current_has_managed


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["save", "apply"])
async def test_incomplete_catalog_write_preserves_the_current_managed_codex_profile(
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    current = _build_catalog(
        llm_model="gpt-standard",
        llm_base_url="https://llm.example/v1",
        llm_api_key="llm-key",
        embedding_model="text-embedding-current",
        embedding_base_url="https://embedding.example/v1/embeddings",
        embedding_api_key="",
    )
    managed_profile = _managed_codex_profile(
        ["medium", "high"],
        reasoning_effort="medium",
        account_binding="current-account-binding",
    )
    current["services"]["llm"]["profiles"].append(managed_profile)
    service = _FakeCatalogService(current)
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)
    monkeypatch.setattr(settings_router, "_runtime_catalog_write", contextlib.nullcontext)
    payload = settings_router.CatalogPayload(catalog={"version": 1})

    if operation == "save":
        await settings_router.update_catalog(payload)
    else:
        await settings_router.apply_catalog(payload)

    stored_profiles = service.load()["services"]["llm"]["profiles"]
    assert stored_profiles == [managed_profile]


@pytest.mark.asyncio
async def test_enabled_tools_roundtrip(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)

    # Default state — no file yet, so the loader emits the full toggleable set.
    assert set(settings_router.get_enabled_optional_tools()) == set(
        settings_router.USER_TOGGLEABLE_TOOL_NAMES
    )

    # PUT a partial set; unknown tool names get filtered out.
    update = settings_router.EnabledToolsUpdate(
        enabled_tools=["web_search", "reason", "not_a_real_tool"]
    )
    response = await settings_router.update_enabled_tools(update)
    assert response == {"enabled_optional_tools": ["web_search", "reason"]}
    assert settings_router.get_enabled_optional_tools() == ["web_search", "reason"]

    # Empty selection is a valid "all off" state.
    response = await settings_router.update_enabled_tools(
        settings_router.EnabledToolsUpdate(enabled_tools=[])
    )
    assert response == {"enabled_optional_tools": []}
    assert settings_router.get_enabled_optional_tools() == []


@pytest.mark.asyncio
async def test_complete_tour_invalidates_runtime_caches(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    initial_catalog = _build_catalog(
        llm_model="gpt-before-tour",
        llm_base_url="https://before-tour-llm.example/v1",
        llm_api_key="before-tour-llm-key",
        embedding_model="text-embedding-before-tour",
        embedding_base_url="https://before-tour-embedding.example/v1/embeddings",
        embedding_api_key="before-tour-embedding-key",
    )
    completed_catalog = _build_catalog(
        llm_model="gpt-after-tour",
        llm_base_url="https://after-tour-llm.example/v1",
        llm_api_key="after-tour-llm-key",
        embedding_model="text-embedding-after-tour",
        embedding_base_url="https://after-tour-embedding.example/v1/embeddings",
        embedding_api_key="after-tour-embedding-key",
    )
    service = _FakeCatalogService(initial_catalog)
    _patch_runtime(monkeypatch, service)

    tour_cache = tmp_path / ".tour_cache.json"
    tour_cache.write_text('{"status": "running"}', encoding="utf-8")
    monkeypatch.setattr(settings_router, "TOUR_CACHE", tour_cache)

    llm_config_module.get_llm_config()
    old_llm_client = llm_client_module.get_llm_client()
    old_embedding_client = embedding_client_module.get_embedding_client()

    response = await settings_router.complete_tour(
        settings_router.TourCompletePayload(catalog=completed_catalog)
    )

    new_llm_config = llm_config_module.get_llm_config()
    new_llm_client = llm_client_module.get_llm_client()
    new_embedding_client = embedding_client_module.get_embedding_client()
    cache = tour_cache.read_text(encoding="utf-8")

    assert response["runtime"]["catalog_path"]
    assert response["status"] == "completed"
    assert new_llm_config.model == "gpt-after-tour"
    assert new_llm_client is not old_llm_client
    assert new_embedding_client is not old_embedding_client
    assert '"status": "completed"' in cache


@pytest.mark.asyncio
async def test_fetch_models_returns_picker_options(monkeypatch: pytest.MonkeyPatch) -> None:
    import deeptutor.services.llm.factory as factory_module

    async def _fake_fetch(
        binding: str, base_url: str, api_key: str | None = None, api_format: str = "auto"
    ):
        assert binding == "openai"  # "OpenAI" is normalized to lowercase
        assert base_url == "https://api.example.com/v1"
        assert api_key == "sk-x"
        return ["gpt-4o", "gpt-4o-mini"]

    monkeypatch.setattr(factory_module, "fetch_models", _fake_fetch)

    response = await settings_router.fetch_models_from_provider(
        settings_router.FetchModelsPayload(
            binding="OpenAI", base_url="https://api.example.com/v1", api_key="sk-x"
        )
    )

    assert response == {
        "models": [
            {"id": "gpt-4o", "name": "gpt-4o"},
            {"id": "gpt-4o-mini", "name": "gpt-4o-mini"},
        ]
    }


@pytest.mark.asyncio
async def test_fetch_models_resolves_masked_key_server_side(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import deeptutor.services.llm.factory as factory_module

    catalog = _build_catalog(
        llm_model="gpt-4o-mini",
        llm_base_url="https://llm.example/v1",
        llm_api_key="stored-secret",
        embedding_model="text-embedding-3-small",
        embedding_base_url="https://emb.example/v1/embeddings",
        embedding_api_key="emb-key",
    )
    service = _FakeCatalogService(catalog)
    monkeypatch.setattr(settings_router, "get_model_catalog_service", lambda: service)

    async def _fake_fetch(
        binding: str, base_url: str, api_key: str | None = None, api_format: str = "auto"
    ):
        assert (binding, base_url, api_key) == (
            "openai",
            "https://llm.example/v1",
            "stored-secret",
        )
        return ["gpt-4o-mini"]

    monkeypatch.setattr(factory_module, "fetch_models", _fake_fetch)

    response = await settings_router.fetch_models_from_provider(
        settings_router.FetchModelsPayload(
            binding="openai",
            base_url="https://llm.example/v1",
            api_key=settings_router.CATALOG_SECRET_MASK,
            profile_id="llm-profile-default",
        )
    )

    assert response == {"models": [{"id": "gpt-4o-mini", "name": "gpt-4o-mini"}]}


@pytest.mark.asyncio
async def test_fetch_models_requires_base_url() -> None:
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        await settings_router.fetch_models_from_provider(
            settings_router.FetchModelsPayload(base_url="   ")
        )
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_fetch_models_allows_codebuddy_without_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import deeptutor.services.llm.provider_core.codebuddy_models as codebuddy_models_module

    async def _fake_fetch_with_source(api_key: str | None = None):
        assert api_key is None
        return ["hy3", "glm-5.2"], "cache"

    monkeypatch.setattr(
        codebuddy_models_module,
        "fetch_codebuddy_models_with_source",
        _fake_fetch_with_source,
    )

    response = await settings_router.fetch_models_from_provider(
        settings_router.FetchModelsPayload(binding="codebuddy")
    )

    assert response["models"] == [
        {"id": "hy3", "name": "hy3"},
        {"id": "glm-5.2", "name": "glm-5.2"},
    ]
    assert response["source"] == "cache"


@pytest.mark.asyncio
async def test_codebuddy_auth_routes_use_admin_scoped_service(monkeypatch) -> None:
    class FakeService:
        async def status(self):
            return {"connection": "connected"}

        async def start_login(self):
            return {"connection": "authorizing"}

        async def cancel_login(self):
            return {"connection": "disconnected"}

        async def logout(self):
            return {"connection": "disconnected", "user_label": None}

    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)
    monkeypatch.setattr(settings_router, "get_codebuddy_auth_service", lambda: FakeService())

    assert await settings_router.get_codebuddy_auth_status() == {"connection": "connected"}
    assert await settings_router.start_codebuddy_auth() == {"connection": "authorizing"}
    assert await settings_router.cancel_codebuddy_auth() == {"connection": "disconnected"}
    assert await settings_router.logout_codebuddy_auth() == {
        "connection": "disconnected",
        "user_label": None,
    }


@pytest.mark.asyncio
async def test_fetch_models_maps_provider_error_to_502(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    import deeptutor.services.llm.factory as factory_module

    async def _boom(binding: str, base_url: str, api_key: str | None = None):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(factory_module, "fetch_models", _boom)

    with pytest.raises(HTTPException) as exc_info:
        await settings_router.fetch_models_from_provider(
            settings_router.FetchModelsPayload(binding="custom", base_url="https://x/v1")
        )
    assert exc_info.value.status_code == 502


@pytest.mark.asyncio
async def test_update_ui_settings_preserves_theme_and_language_when_code_block_update_omits_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    # Given: stored appearance settings differ from the UI defaults.
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    settings_router.save_ui_settings(
        {
            **settings_router.DEFAULT_UI_SETTINGS,
            "theme": "dark",
            "language": "zh",
        }
    )

    # When: a code-block-only partial update arrives.
    response = await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(code_block_theme="dracula")
    )

    # Then: omitted appearance settings remain unchanged while the patch persists.
    persisted = settings_router.load_ui_settings()
    assert response["theme"] == "dark"
    assert response["language"] == "zh"
    assert persisted["code_block_theme"] == "dracula"


@pytest.mark.asyncio
async def test_get_ui_settings_returns_persisted_interface_preferences(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    settings_router.save_ui_settings(
        {
            **settings_router.DEFAULT_UI_SETTINGS,
            "theme": "dark",
            "language": "zh",
        }
    )

    response = await settings_router.get_ui_settings()

    assert response["theme"] == "dark"
    assert response["language"] == "zh"


def test_codex_provider_choice_is_advertised_as_oauth() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["openai_codex"] == {
        "value": "openai_codex",
        "label": "OpenAI Codex",
        "base_url": "https://chatgpt.com/backend-api",
        "auth_mode": "oauth",
        "requires_api_key": False,
        "supports_wire_api_selection": False,
        # OAuth fixes the protocol: nothing for a profile to choose.
        "api_formats": [],
        "default_api_format": "auto",
        "base_urls": {},
        "status": "supported",
    }
    # API-key providers keep the same shape, so the frontend never special-cases
    # a missing field.
    assert llm["openai"]["auth_mode"] == "api_key"


def test_provider_choices_advertise_wire_api_support_from_backend_metadata() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["custom"]["supports_wire_api_selection"] is True
    assert llm["openai"]["supports_wire_api_selection"] is True
    assert llm["azure_openai"]["supports_wire_api_selection"] is False
    assert llm["custom_anthropic"]["supports_wire_api_selection"] is False


@pytest.mark.asyncio
async def test_codex_oauth_status_is_reachable_by_an_ordinary_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Codex OAuth is personal, not administrative (#781).

    This route used to be administrator-gated, which left ordinary users with
    no path to Codex at all: an owner-bound profile is never grantable, so
    they could neither be given one nor sign in for themselves. Everything it
    touches — credential store, model catalog, callback route — resolves from
    owner scope, so it is the caller's own login either way. The full
    authorization contract, including the partner refusal that replaced the
    admin gate, lives in ``tests/api/test_codex_oauth_scope.py``.
    """
    fake = _FakeCodexOAuthService()
    monkeypatch.setattr(
        settings_router,
        "get_current_user",
        lambda: SimpleNamespace(id="u_alice", is_admin=False),
    )
    monkeypatch.setattr(
        settings_router,
        "get_codex_oauth_service",
        lambda: fake,
        raising=False,
    )

    assert await settings_router.get_openai_codex_oauth_status() == fake.public_status()


@pytest.mark.asyncio
async def test_codex_oauth_routes_return_only_public_service_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeCodexOAuthService()
    monkeypatch.setattr(
        settings_router,
        "get_current_user",
        lambda: SimpleNamespace(id="root", is_admin=True),
    )
    monkeypatch.setattr(
        settings_router,
        "get_codex_oauth_service",
        lambda: fake,
        raising=False,
    )

    started = await settings_router.start_openai_codex_oauth()
    status_payload = await settings_router.get_openai_codex_oauth_status()
    cancelled = await settings_router.cancel_openai_codex_oauth()
    refreshed = await settings_router.refresh_openai_codex_models()
    logged_out = await settings_router.logout_openai_codex_oauth()

    assert set(started) == {"operation_id", "authorize_url", "expires_in"}
    assert (
        "token"
        not in json.dumps([started, status_payload, cancelled, refreshed, logged_out]).lower()
    )
    assert fake.calls == [
        "start",
        "status",
        "cancel",
        "status",
        "refresh",
        "status",
        "logout",
        "status",
    ]


@pytest.mark.asyncio
async def test_codex_oauth_error_maps_to_sanitized_http_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException

    class FailingService:
        async def start_login(self) -> dict[str, Any]:
            raise CodexAuthError(
                "token_exchange_failed",
                "Codex sign-in could not be completed.",
                502,
            )

    monkeypatch.setattr(
        settings_router,
        "get_current_user",
        lambda: SimpleNamespace(id="root", is_admin=True),
    )
    monkeypatch.setattr(
        settings_router,
        "get_codex_oauth_service",
        lambda: FailingService(),
        raising=False,
    )

    with pytest.raises(HTTPException) as exc_info:
        await settings_router.start_openai_codex_oauth()

    assert exc_info.value.status_code == 502
    assert exc_info.value.detail == {
        "code": "token_exchange_failed",
        "message": "Codex sign-in could not be completed.",
    }


@pytest.mark.asyncio
async def test_update_ui_settings_persists_explicit_theme_and_language_defaults(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    # Given: stored appearance settings differ from the values being reset.
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    settings_router.save_ui_settings(
        {
            **settings_router.DEFAULT_UI_SETTINGS,
            "theme": "dark",
            "language": "zh",
        }
    )

    # When: the frontend explicitly provides a palette and language.
    await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(theme="snow", language="en")
    )

    # Then: explicit values persist instead of being mistaken for omitted fields.
    persisted = settings_router.load_ui_settings()
    assert persisted["theme"] == "snow"
    assert persisted["language"] == "en"


@pytest.mark.asyncio
async def test_ui_updates_accept_system_theme(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """System is a stored preference, not only a client-side fallback."""
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    settings_router.save_ui_settings({**settings_router.DEFAULT_UI_SETTINGS, "theme": "dark"})

    await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(theme="system", language="en")
    )
    assert settings_router.load_ui_settings()["theme"] == "system"

    await settings_router.update_theme(settings_router.ThemeUpdate(theme="glass"))
    await settings_router.update_theme(settings_router.ThemeUpdate(theme="system"))

    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert stored["theme"] == "system"


def test_get_ui_settings_is_public_without_auth(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Auth pages bootstrap the interface language *before* a session exists.

    Regression for #760: the app shell fetches GET /api/settings/ui on the
    /register and /login pages, which have no session. When the endpoint sat
    behind the ``_auth`` dependency it returned 401, the bootstrap silently
    bailed out, and the auth pages stayed English even with the persisted
    language set to zh. The read lives on ``public_router`` so it is reachable
    anonymously (it only exposes non-sensitive UI preferences).
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    settings_router.save_ui_settings(
        {
            **settings_router.DEFAULT_UI_SETTINGS,
            "theme": "dark",
            "language": "zh",
        }
    )

    app = FastAPI()
    app.include_router(settings_router.public_router, prefix="/api/settings")

    client = TestClient(app)
    response = client.get("/api/settings/ui")

    assert response.status_code == 200
    payload = response.json()
    assert payload["language"] == "zh"
    assert payload["theme"] == "dark"


def test_auth_disabled_settings_endpoint_does_not_expose_provider_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression for #857: local-admin mode is not a secret-viewing mode."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import auth as auth_router

    catalog = _build_catalog(
        llm_model="gpt-4o-mini",
        llm_base_url="https://llm.example/v1",
        llm_api_key="secret-key",
        embedding_model="text-embedding-3-small",
        embedding_base_url="https://emb.example/v1/embeddings",
        embedding_api_key="emb-key",
    )
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", False)
    monkeypatch.setattr(
        settings_router,
        "get_model_catalog_service",
        lambda: _FakeCatalogService(catalog),
    )

    app = FastAPI()
    app.include_router(
        settings_router.router,
        prefix="/api/settings",
        dependencies=[Depends(auth_router.require_auth)],
    )

    response = TestClient(app).get("/api/settings")

    assert response.status_code == 200
    serialized = response.text
    assert "secret-key" not in serialized
    assert "emb-key" not in serialized
    assert settings_router.CATALOG_SECRET_MASK in serialized


def test_public_ui_read_omits_deployment_configuration(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The anonymous read must not enumerate what the deployment turned on.

    ``ui`` also carries sidebar_nav_order, enabled_optional_tools and
    chat_response_timeout. Those describe the deployment rather than the
    visitor, so the pre-session projection stops at theme + language and the
    rest stays behind auth on GET /settings.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    settings_router.save_ui_settings(
        {
            **settings_router.DEFAULT_UI_SETTINGS,
            "language": "zh",
            "enabled_optional_tools": ["rag", "web_search"],
            "chat_response_timeout": 900,
        }
    )

    app = FastAPI()
    app.include_router(settings_router.public_router, prefix="/api/settings")

    payload = TestClient(app).get("/api/settings/ui").json()

    assert set(payload) == set(settings_router.PRESESSION_UI_FIELDS)
    assert "enabled_optional_tools" not in payload
    assert "chat_response_timeout" not in payload
    assert "sidebar_nav_order" not in payload


def test_get_ui_settings_not_registered_on_gated_router() -> None:
    """The public read is not duplicated on the auth-gated settings router.

    The write (PUT /ui) stays auth-gated; only the anonymous read moved to
    ``public_router``.
    """
    gated_methods = {
        method
        for route in settings_router.router.routes
        for method in (getattr(route, "methods", None) or ())
        if getattr(route, "path", "") == "/ui"
    }
    assert "GET" not in gated_methods, f"GET /ui must not be on the gated router: {gated_methods}"
    assert "PUT" in gated_methods


def test_ui_writes_are_atomic_and_serialised(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Both writers of interface.json must share one lock and one atomic replace.

    The router and the setup capability write the same file. While each opened
    it directly, twelve concurrent writes left two fields on disk — a lock only
    one side takes is not a lock, and a plain ``open(..., "w")`` can also leave
    a truncated file behind a crash.
    """
    import threading

    from deeptutor.services.settings import interface_settings

    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)

    def via_router(index: int) -> None:
        for _ in range(20):
            settings_router.patch_ui_settings(**{f"router_{index}": index})

    def via_capability(index: int) -> None:
        for _ in range(20):
            interface_settings.set_ui_setting(f"cap_{index}", index)

    threads = [threading.Thread(target=via_router, args=(i,)) for i in range(6)]
    threads += [threading.Thread(target=via_capability, args=(i,)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert {f"router_{i}" for i in range(6)} <= set(stored)
    assert {f"cap_{i}" for i in range(6)} <= set(stored)


@pytest.mark.asyncio
async def test_ui_endpoints_do_not_freeze_defaults_into_the_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Changing one preference must not persist every current default alongside it.

    ``load_ui_settings`` returns a defaults-merged view; the endpoints used to
    save that view straight back, so the first time anyone changed their theme
    the file gained an explicit copy of every default as it stood that day —
    and that user silently stopped following later changes to any of them.
    """
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)

    await settings_router.update_theme(settings_router.ThemeUpdate(theme="dark"))

    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert stored == {"theme": "dark"}, f"only the changed field belongs on disk: {stored}"
    # The read path still reports the full picture.
    assert settings_router.load_ui_settings()["language"] == "en"


@pytest.mark.asyncio
async def test_voice_math_speak_persists_without_freezing_defaults(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)

    response = await settings_router.update_voice_math_speak(
        settings_router.VoiceMathSpeakUpdate(voice_math_speak=False)
    )

    assert response == {"voice_math_speak": False}
    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert stored == {"voice_math_speak": False}
    loaded = settings_router.load_ui_settings()
    assert loaded["voice_math_speak"] is False
    assert loaded["voice_autoplay"] is False


@pytest.mark.asyncio
async def test_mastery_question_bank_sync_defaults_and_persists_independently(
    monkeypatch, tmp_path
):
    settings_file = tmp_path / "interface.json"
    settings_file.write_text('{"language": "zh"}', encoding="utf-8")
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)
    assert (await settings_router.get_mastery_settings()).mastery_question_bank_sync is True
    disabled = await settings_router.update_mastery_settings(
        settings_router.MasteryQuestionBankSettings(mastery_question_bank_sync=False)
    )
    assert disabled.mastery_question_bank_sync is False
    await settings_router.update_ui_settings(settings_router.UISettingsUpdate(theme="dark"))
    await settings_router.update_mastery_settings(settings_router.MasteryQuestionBankSettings())
    assert not interface_settings.get_mastery_question_bank_sync()
    assert json.loads(settings_file.read_text(encoding="utf-8")) == {
        "language": "zh",
        "mastery_question_bank_sync": False,
        "theme": "dark",
    }
    assert "mastery_question_bank_sync" not in await settings_router.get_ui_settings()


@pytest.mark.parametrize("value", [None, 0, "false", {}])
def test_mastery_question_bank_sync_rejects_non_boolean_values(value):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        settings_router.MasteryQuestionBankSettings(mastery_question_bank_sync=value)


@pytest.mark.asyncio
async def test_default_persona_persists_clears_and_stays_out_of_public_ui(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """#3623: the account default persona for new chats is a personal UI
    preference in interface.json — persisted alone, clearable back to
    Default (""), and never part of the pre-session public /ui payload."""
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(
        settings_router,
        "visible_persona_exists",
        lambda name: name == "teacher",
    )

    assert settings_router.load_ui_settings()["default_persona"] == ""

    response = await settings_router.update_default_persona(
        settings_router.DefaultPersonaUpdate(default_persona="teacher")
    )
    assert response == {"default_persona": "teacher"}
    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert stored == {"default_persona": "teacher"}
    assert settings_router.load_ui_settings()["default_persona"] == "teacher"
    assert "default_persona" not in await settings_router.get_ui_settings()

    response = await settings_router.update_default_persona(
        settings_router.DefaultPersonaUpdate(default_persona="")
    )
    assert response == {"default_persona": ""}
    assert settings_router.load_ui_settings()["default_persona"] == ""


@pytest.mark.asyncio
async def test_default_persona_rejects_unknown_persona(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A default pointing at a persona that does not exist (any more) must
    not be persisted; the previous value survives the rejected write."""
    from fastapi import HTTPException

    settings_file = tmp_path / "interface.json"
    settings_file.write_text('{"default_persona": "teacher"}', encoding="utf-8")
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(settings_router, "visible_persona_exists", lambda name: False)

    with pytest.raises(HTTPException) as excinfo:
        await settings_router.update_default_persona(
            settings_router.DefaultPersonaUpdate(default_persona="ghost")
        )
    assert excinfo.value.status_code == 404
    assert settings_router.load_ui_settings()["default_persona"] == "teacher"


def test_default_persona_read_sanitizes_stored_junk(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Hand-edited interface.json values normalize instead of leaking into
    the turn path: non-strings and invalid slugs read as Default ("")."""
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)

    for raw, expected in [(123, ""), (None, ""), ("Not A Slug!", ""), (" Teacher ", "teacher")]:
        settings_file.write_text(json.dumps({"default_persona": raw}), encoding="utf-8")
        assert settings_router.load_ui_settings()["default_persona"] == expected
        assert interface_settings.get_default_persona() == expected


def test_llm_provider_choices_include_opper() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["opper"]["label"] == "Opper"
    assert llm["opper"]["base_url"] == "https://api.opper.ai/v3/compat"


@pytest.mark.parametrize("value", [None, True, 100.0, "150", 80, 200, {}, []])
def test_learning_font_scale_rejects_invalid_values(value):
    """Only integer percentages from the supported set may be written."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        settings_router.UISettingsUpdate(content_font_scale=value)


@pytest.mark.parametrize("value", [None, 1.5, "wide", True, {}])
def test_learning_line_spacing_rejects_invalid_values(value):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        settings_router.UISettingsUpdate(content_line_spacing=value)


@pytest.mark.asyncio
async def test_learning_display_partial_updates_preserve_legacy_and_unrelated_fields(
    monkeypatch, tmp_path
):
    """Old clients and parked drafts must not reset newer display preferences."""
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)
    settings_file.write_text(json.dumps({"language": "zh", "unrelated": {"keep": True}}))
    assert (await settings_router.get_display_settings()).model_dump() == {
        "content_font_scale": 100,
        "content_line_spacing": "normal",
    }
    await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(
            content_font_scale=150,
            content_line_spacing="relaxed",
        )
    )
    await settings_router.update_ui_settings(settings_router.UISettingsUpdate(theme="system"))
    await settings_router.update_ui_settings(
        settings_router.UISettingsUpdate(content_line_spacing="compact")
    )
    saved = json.loads(settings_file.read_text())
    assert saved["unrelated"] == {"keep": True}
    assert saved["content_font_scale"] == 150
    assert saved["content_line_spacing"] == "compact"
    assert saved["language"] == "zh"
    assert interface_settings.get_ui_settings()["content_font_scale"] == 150
    public = await settings_router.get_ui_settings()
    assert set(public) == {"theme", "language", "response_language"}


@pytest.mark.parametrize(
    "saved",
    [
        {},
        {"content_font_scale": "150", "content_line_spacing": "bad"},
        {"content_font_scale": True, "content_line_spacing": None},
        {"content_font_scale": 999, "content_line_spacing": []},
    ],
)
def test_both_display_readers_default_malformed_or_legacy_settings(monkeypatch, tmp_path, saved):
    settings_file = tmp_path / "interface.json"
    settings_file.write_text(json.dumps(saved))
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)
    for settings in (settings_router.load_ui_settings(), interface_settings.get_ui_settings()):
        assert settings["content_font_scale"] == 100
        assert settings["content_line_spacing"] == "normal"


def test_display_read_is_not_on_public_settings_router():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(settings_router.public_router, prefix="/api/settings")
    assert TestClient(app).get("/api/settings/display").status_code == 404


def test_display_read_requires_auth_and_returns_only_display_fields(monkeypatch, tmp_path):
    """Mount through the real authentication and learner-surface dependency."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import auth as auth_router

    settings_file = tmp_path / "interface.json"
    settings_file.write_text(
        json.dumps({"content_font_scale": 125, "sidebar_description": "private"})
    )
    monkeypatch.setattr(settings_router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", True)
    app = FastAPI()
    app.include_router(
        settings_router.router,
        prefix="/api/settings",
        dependencies=[Depends(auth_router.require_learning_surface)],
    )
    client = TestClient(app)
    assert client.get("/api/settings/display").status_code == 401
    assert (
        client.get(
            "/api/settings/display", headers={"Authorization": "Bearer invalid-display-token"}
        ).status_code
        == 401
    )
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", False)
    response = client.get("/api/settings/display")
    assert response.status_code == 200
    assert response.json() == {"content_font_scale": 125, "content_line_spacing": "normal"}


def test_llm_provider_choices_include_cloudgpu() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["cloudgpu"]["label"] == "CloudGPU"
    assert llm["cloudgpu"]["base_url"] == "https://cloudgpu.app/v1"


def test_llm_provider_choices_include_sidehop() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["sidehop"]["label"] == "Sidehop"
    assert llm["sidehop"]["base_url"] == "https://api.sidehop.com/v1"


def test_llm_provider_choices_include_standardcompute() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["standardcompute"]["label"] == "Standard Compute"
    assert llm["standardcompute"]["base_url"] == "https://api.stdcmpt.com/v1"


def test_llm_provider_choices_include_quicksilverpro() -> None:
    llm = {item["value"]: item for item in settings_router._provider_choices()["llm"]}

    assert llm["quicksilverpro"]["label"] == "QuickSilver Pro"
    assert llm["quicksilverpro"]["base_url"] == "https://api.quicksilverpro.io/v1"
