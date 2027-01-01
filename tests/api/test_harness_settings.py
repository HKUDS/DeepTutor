"""Waits, retries and result counts are set once and hold for every vendor."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.config import harness_limits, provider_runtime
from deeptutor.services.config.runtime_settings import (
    DEFAULT_SYSTEM_SETTINGS,
    HARNESS_LIMIT_RANGES,
    RuntimeSettingsService,
)

URL = "/api/settings/harness"


class _Catalogs:
    def __init__(self) -> None:
        self.catalog: dict = {"services": {"search": {"profiles": []}}}

    def load(self) -> dict:
        return self.catalog

    def get_active_profile(self, catalog: dict, service: str) -> dict | None:
        return next(iter(catalog["services"][service]["profiles"]), None)


@pytest.fixture
def catalogs() -> _Catalogs:
    return _Catalogs()


@pytest.fixture
def environment() -> dict[str, str]:
    return {}


@pytest.fixture
def client(tmp_path, monkeypatch, catalogs, environment) -> TestClient:
    service = RuntimeSettingsService(tmp_path, process_env=environment)
    for module in (settings_router, harness_limits):
        monkeypatch.setattr(module, "get_runtime_settings_service", lambda: service)
    for module in (settings_router, provider_runtime):
        monkeypatch.setattr(module, "get_model_catalog_service", lambda: catalogs)
    monkeypatch.setattr(provider_runtime, "load_config_with_main", lambda _name: {})
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)
    app = FastAPI()
    app.include_router(settings_router.router, prefix="/api/settings")
    return TestClient(app)


def test_every_limit_has_a_default_within_its_bounds(client) -> None:
    payload = client.get(URL).json()
    assert payload["locked"] == []
    assert set(payload["settings"]) == set(payload["bounds"]) == set(HARNESS_LIMIT_RANGES)
    for name, value in payload["settings"].items():
        low, high = payload["bounds"][name]
        assert low <= value <= high
        assert DEFAULT_SYSTEM_SETTINGS[name] in (None, value)


def test_a_saved_limit_applies_to_the_next_call_and_leaves_the_others(client) -> None:
    before = client.get(URL).json()["settings"]
    saved = client.put(URL, json={"llm_chat_max_retries": 0, "videogen_timeout_seconds": 1200})
    assert saved.json()["settings"] == {
        **before,
        "llm_chat_max_retries": 0,
        "videogen_timeout_seconds": 1200,
    }
    assert harness_limits.harness_limit("llm_chat_max_retries") == 0
    assert harness_limits.harness_limit("videogen_timeout_seconds") == 1200


@pytest.mark.parametrize(
    "body",
    [
        {"llm_chat_max_retries": 11},
        {"llm_task_max_retries": -1},
        {"imagegen_timeout_seconds": 5},
        {"web_search_max_results": 0},
        {"llm_connect_timeout_seconds": 4},
        {"llm_write_timeout_seconds": 301},
        {"llm_pool_timeout_seconds": 0},
        {"backend_port": 9000},
    ],
)
def test_values_outside_the_bounds_and_other_settings_are_refused(client, body) -> None:
    before = client.get(URL).json()
    assert client.put(URL, json=body).status_code == 422
    assert client.get(URL).json() == before


def test_a_limit_set_by_the_deployment_is_shown_as_locked(client, environment) -> None:
    environment["LLM_RETRY__MAX_RETRIES"] = "3"
    payload = client.get(URL).json()
    assert payload["settings"]["llm_task_max_retries"] == 3
    assert payload["locked"] == ["llm_task_max_retries"]
    # Saving the page must not write the deployment's value into the file.
    client.put(URL, json=payload["settings"])
    del environment["LLM_RETRY__MAX_RETRIES"]
    assert client.get(URL).json()["settings"]["llm_task_max_retries"] == 8


def test_the_request_timeouts_saved_here_reach_the_next_provider_call(client, monkeypatch) -> None:
    from deeptutor.services.llm import stream_timeout

    monkeypatch.setattr(
        stream_timeout, "get_runtime_settings_service", settings_router.get_runtime_settings_service
    )
    assert stream_timeout.get_http_timeout() == httpx.Timeout(60.0, read=90.0)

    client.put(
        URL,
        json={
            "llm_connect_timeout_seconds": 15,
            "llm_write_timeout_seconds": 25,
            "llm_pool_timeout_seconds": 35,
            "llm_stream_idle_timeout_seconds": 120,
        },
    )
    assert stream_timeout.get_http_timeout() == httpx.Timeout(
        15.0, read=120.0, write=25.0, pool=35.0
    )


def test_the_result_count_saved_with_an_engine_holds_until_one_is_chosen(client, catalogs) -> None:
    assert client.get(URL).json()["settings"]["web_search_max_results"] == 5
    catalogs.catalog["services"]["search"]["profiles"] = [{"max_results": "8"}]
    assert client.get(URL).json()["settings"]["web_search_max_results"] == 8

    client.put(URL, json={"web_search_max_results": 3})
    assert provider_runtime.resolve_search_max_results(catalogs.catalog) == 3


@pytest.mark.parametrize(
    ("service", "limit", "resolve"),
    [
        ("imagegen", "imagegen_timeout_seconds", provider_runtime.resolve_imagegen_runtime_config),
        ("videogen", "videogen_timeout_seconds", provider_runtime.resolve_videogen_runtime_config),
    ],
)
def test_media_waits_reach_the_adapters(monkeypatch, service, limit, resolve) -> None:
    monkeypatch.setattr(provider_runtime, "harness_limit", {limit: 777}.__getitem__)
    catalog = {
        "version": 1,
        "services": {
            service: {
                "active_profile_id": "p",
                "active_model_id": "m",
                "profiles": [
                    {
                        "id": "p",
                        "binding": "openai",
                        "api_key": "k",
                        "base_url": "",
                        "models": [{"id": "m", "model": "some-model"}],
                    }
                ],
            }
        },
    }
    config = resolve(catalog=catalog)
    assert config.poll_timeout == 777
    # Most image APIs answer the request itself; a video request only submits or polls.
    assert config.request_timeout == (777 if service == "imagegen" else 60)
