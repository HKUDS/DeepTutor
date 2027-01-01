"""Agent budgets persist independently of model choices and diagnostic metadata."""

from copy import deepcopy

from fastapi import HTTPException
import pytest

from deeptutor.api.routers.capabilities_settings import put_capabilities_settings
from deeptutor.services.config import capabilities_settings as settings
from deeptutor.services.config import loader, test_runner
from deeptutor.services.config.catalog_windows import persist_diagnostic_window
from deeptutor.services.config.context_window_detection import ContextWindowDetectionResult
from deeptutor.services.config.model_catalog import ModelCatalogService
from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config
from deeptutor.services.llm import config as llm_config
from deeptutor.services.model_selection.llm import list_llm_options
from deeptutor.services.model_selection.runtime import llm_config_from_resolved
from deeptutor.utils.config_manager import ConfigManager


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    ConfigManager.reset_for_tests()
    ConfigManager(project_root=tmp_path)
    monkeypatch.setattr(loader, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(settings, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(llm_config, "_LLM_CONFIG_CACHE", None)
    yield
    ConfigManager.reset_for_tests()


@pytest.fixture
def store(tmp_path):
    service = ModelCatalogService(tmp_path / "catalog.json")
    catalog = service.load()
    catalog["services"]["llm"] = {
        "active_profile_id": "p",
        "active_model_id": "a",
        "profiles": [
            {
                "id": "p",
                "name": "private",
                "base_url": "https://example.invalid/v1",
                "binding": "custom",
                "api_key": "test-only",
                "models": [
                    {"id": "a", "model": "private-v1"},
                    {"id": "b", "model": "private-v2"},
                ],
            }
        ],
    }
    service.save(catalog)
    return service


def models(catalog):
    return catalog["services"]["llm"]["profiles"][0]["models"]


def test_default_cache_tracks_both_settings_files_and_retains_scoped_turns(store, monkeypatch):
    monkeypatch.setattr(llm_config, "get_model_catalog_service", lambda: store)
    monkeypatch.setattr(
        llm_config,
        "resolve_llm_runtime_config",
        lambda: resolve_llm_runtime_config(store.load(), service=store),
    )
    original = llm_config.get_llm_config()
    assert llm_config.get_llm_config() is original
    token = llm_config.set_scoped_llm_config(original)
    try:
        # A write by another API worker has no way to clear this process's cache.
        settings._write_agents_yaml({"capabilities": {"chat": {"context_window": 50000}}})
        assert llm_config.get_llm_config() is original
    finally:
        llm_config.reset_scoped_llm_config(token)
    assert llm_config.get_llm_config().context_window == 50000
    tested = store.load()
    detection = ContextWindowDetectionResult(4096, "metadata", "provider", "2026-01-01")
    assert persist_diagnostic_window(store, tested, detection)
    assert llm_config.get_llm_config().context_window == 4096
    changed = store.load()
    changed["services"]["llm"]["profiles"][0]["api_key"] = "new-account"
    store.save(changed)
    assert llm_config.get_llm_config().context_window == 50000


def test_global_settings_update_cached_runtime_without_changing_models(store, monkeypatch):
    before = store.load()
    monkeypatch.setattr(
        llm_config,
        "resolve_llm_runtime_config",
        lambda: resolve_llm_runtime_config(store.load(), service=store),
    )
    assert settings.capabilities_settings_dict()["chat"]["context_window"] == 131072
    assert llm_config.get_llm_config().context_window == 131072
    result = settings.save_capabilities_settings({"chat": {"context_window": 240000}})
    assert result["chat"]["context_window"] == 240000
    assert llm_config.get_llm_config().context_window == 240000
    settings.save_capabilities_settings({"chat": {"max_rounds": 9}})
    assert loader.get_chat_params()["context_window"] == 240000
    assert store.load() == before
    for model_id in ("a", "b"):
        selected = resolve_llm_runtime_config(
            before, service=store, llm_selection={"profile_id": "p", "model_id": model_id}
        )
        config = llm_config_from_resolved(selected)
        assert (config.context_window, config.context_window_source) == (240000, "global")


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [True, None, "", "1e4", 1.5, 0, -1, 1000001])
async def test_invalid_agent_window_rejected_before_any_write(value):
    with pytest.raises(HTTPException) as exc:
        await put_capabilities_settings({"chat": {"context_window": value, "max_rounds": 1}})
    assert exc.value.status_code == 422
    assert not settings._agents_yaml_path().exists()


@pytest.mark.parametrize(
    "model, fields, expected",
    [
        ("private", {}, (200000, "global")),
        (
            "gpt-5-private",
            {"context_window": 16384, "context_window_source": "default"},
            (200000, "global"),
        ),
        ("private", {"context_window_tokens": 8192}, (200000, "global")),
        (
            "private",
            {"context_window": "64000", "context_window_source": "manual"},
            (200000, "global"),
        ),
        ("gpt-4", {"context_window": 300000}, (8192, "known_model")),
        (
            "gpt-4",
            {"context_window": 300000, "context_window_source": "metadata"},
            (8192, "known_model"),
        ),
        ("openai/gpt-4o-mini", {}, (128000, "known_model")),
        (
            "private",
            {"context_window": 4096, "context_window_source": "metadata"},
            (4096, "metadata"),
        ),
        (
            "private",
            {"context_window": 1000000, "context_window_source": "metadata"},
            (200000, "global"),
        ),
    ],
)
def test_runtime_and_selector_share_the_same_budget(store, model, fields, expected):
    settings.save_capabilities_settings({"chat": {"context_window": 200000}})
    catalog = store.load()
    models(catalog)[0].update(model=model, **fields)
    row = list_llm_options(catalog)["options"][0]
    config = llm_config_from_resolved(resolve_llm_runtime_config(catalog, service=store))
    assert (config.context_window, config.context_window_source) == expected
    assert (row["effective_context_window"], row["context_window_source"]) == expected
    assert row["output_target"] == min(8000, expected[0] // 2)
    if model == "openai/gpt-4o-mini":
        assert row["known_output_limit"] == 16384


def test_discovery_metadata_follows_the_deployment_not_the_record_id(store):
    catalog = store.load()
    profile = catalog["services"]["llm"]["profiles"][0]
    catalog["connections"] = [
        {
            "id": "new",
            "name": "new",
            "provider": "custom",
            "api_key": "first",
            "base_url": "https://example.invalid/v1",
            "discovery": {
                "status": "connected",
                "checked_at": "2026-01-01",
                "models": [
                    {"id": "private-v1", "context_window": 64000},
                    {"id": "private-v2", "context_window": 32000},
                ],
            },
        }
    ]
    profile["connection_id"] = "new"
    catalog = store.save(catalog)
    assert [m["context_window"] for m in models(catalog)] == ["64000", "32000"]
    models(catalog)[0]["model"] = "private-v2"
    catalog = store.save(catalog)
    assert models(catalog)[0]["context_window"] == "32000"
    models(catalog)[0]["model"] = "private-other"
    catalog = store.save(catalog)
    assert "context_window" not in models(catalog)[0]
    catalog["connections"][0]["api_key"] = "second"
    catalog = store.save(catalog)
    assert "context_window" not in models(catalog)[1]
    assert "discovery" not in catalog["connections"][0]


def test_saved_listing_cannot_be_reused_after_changing_an_unused_connection(store):
    catalog = store.load()
    catalog["connections"] = [
        {
            "id": "new",
            "name": "unused",
            "provider": "custom",
            "api_key": "first",
            "base_url": "https://example.invalid/v1",
            "discovery": {
                "status": "connected",
                "models": [{"id": "private-v1", "context_window": 4096}],
            },
        }
    ]
    catalog = store.save(catalog)
    catalog["connections"][0]["api_key"] = "second"
    catalog = store.save(catalog)
    assert "discovery" not in catalog["connections"][0]
    catalog["services"]["llm"]["profiles"][0]["connection_id"] = "new"
    assert "context_window" not in models(store.save(catalog))[0]


def test_probe_only_updates_unchanged_deployment_after_success(store, monkeypatch):
    runner = test_runner.ConfigTestRunner()
    monkeypatch.setattr(test_runner, "get_model_catalog_service", lambda: store)
    tested = store.load()
    tested["services"]["llm"]["active_model_id"] = "b"
    models(tested)[0]["name"] = "Unsaved"
    result = ContextWindowDetectionResult(32000, "metadata", "provider", "2026-01-01")

    async def detect(*args):
        return result

    monkeypatch.setattr(runner, "_test_llm", detect)
    run = test_runner.TestRun(id="probe", service="llm", persist_results=False)
    runner._run_sync(run, tested)
    assert run.events[-1]["context_window_saved"] is True
    live = store.load()
    assert live["services"]["llm"]["active_model_id"] == "a"
    first, second = models(live)
    assert first.get("name") != "Unsaved"
    assert "context_window" not in first
    assert second["context_window"] == "32000"
    assert second["context_window_source"] == "metadata"
    assert second["context_window_detected_at"] == result.detected_at
    assert not persist_diagnostic_window(store, tested, result)  # obsolete snapshot
    stale = deepcopy(live)
    stale["services"]["llm"]["profiles"][0]["base_url"] = "https://changed.invalid"
    assert not persist_diagnostic_window(store, stale, result)
    assert not persist_diagnostic_window(
        store, live, ContextWindowDetectionResult(8192, "default", "", "")
    )
    assert store.load() == live
