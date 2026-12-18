"""Local logins use the same catalog through quick setup and full settings."""

from copy import deepcopy

from fastapi import HTTPException
import pytest

from deeptutor.api.routers import settings
from deeptutor.services.config.model_catalog import ModelCatalogService
from deeptutor.services.config.settings_draft import SettingsDraftService
from deeptutor.services.model_selection.llm import list_llm_options

pytestmark = pytest.mark.asyncio
REF = {"profile_id": "local", "model_id": "model"}


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    store = ModelCatalogService(tmp_path / "models.json")
    drafts = SettingsDraftService(tmp_path / "draft.json")
    monkeypatch.setattr(settings, "get_model_catalog_service", lambda: store)
    monkeypatch.setattr(settings, "get_settings_draft_service", lambda: drafts)
    saved = store.load()
    saved["services"]["llm"]["profiles"] = [
        {"id": "primary", "models": [{"id": "model", "model": "primary"}]},
        {
            "id": "local",
            "binding": "codex_cli",
            "models": [
                {
                    "id": "model",
                    "model": "codex-cli/account/example",
                    "name": "My tutor",
                    "context_window": "64000",
                    "codex_supported_reasoning_levels": ["low"],
                    "capabilities": {"vision": False, "tools": False},
                }
            ],
        },
    ]
    store.save(saved)
    return store, drafts


@pytest.mark.parametrize("route", ["apply", "catalog", "service"])
@pytest.mark.parametrize("reference", ["fallback", "task"])
async def test_removing_a_referenced_model_keeps_settings_and_draft(catalog, route, reference):
    store, drafts = catalog
    saved = store.load()
    if reference == "fallback":
        saved["services"]["llm"]["fallbacks"] = [REF]
    else:
        saved["services"]["task"]["overrides"] = {
            "session_title": {"mode": "reference", "selection": REF}
        }
    store.save(saved)
    pending = deepcopy(saved)
    llm = pending["services"]["llm"]
    llm["profiles"].pop()
    drafts.save({"catalog": pending})
    with pytest.raises(HTTPException) as exc:
        if route == "apply":
            await settings.apply_catalog()
        elif route == "catalog":
            await settings.update_catalog(settings.CatalogPayload(catalog=pending))
        else:
            await settings.apply_catalog_service(
                settings.CatalogServicePayload(service="llm", config=llm)
            )
    assert exc.value.status_code == 400
    assert reference in exc.value.detail
    assert store.load() == saved
    assert drafts.load()["catalog"] == pending


async def test_removing_the_reference_in_the_same_draft_allows_deletion(catalog):
    store, drafts = catalog
    saved = store.load()
    unknown = {"profile_id": "manually-configured", "model_id": "other"}
    saved["services"]["llm"]["fallbacks"] = [REF, unknown]
    store.save(saved)
    saved["services"]["llm"]["profiles"].pop()
    saved["services"]["llm"]["fallbacks"].remove(REF)
    drafts.save({"catalog": saved})
    await settings.apply_catalog()
    llm = store.load()["services"]["llm"]
    assert [profile["id"] for profile in llm["profiles"]] == ["primary"]
    assert llm["fallbacks"] == [unknown]


async def test_refresh_updates_model_options_without_switching_the_default(catalog):
    store, _ = catalog
    saved = store.load()
    saved["services"]["llm"]["fallbacks"] = [REF]
    store.save(saved)
    model = saved["services"]["llm"]["profiles"][1]["models"][0]
    patch = {
        "id": model["id"],
        "model": model["model"],
        "codex_supported_reasoning_levels": ["low", "high"],
        "codex_cli_vision": True,
        "capabilities": {**model["capabilities"], "vision": True},
    }
    await settings.apply_registry_edit(
        settings.RegistryEditPayload(kind="model", service="llm", model=patch, **REF)
    )
    live = store.load()
    assert live["services"]["llm"]["profiles"][1]["models"] == [{**model, **patch}]
    assert live["services"]["llm"]["fallbacks"] == [REF]
    options = list_llm_options(live)
    assert options["active"]["profile_id"] == "primary"
    assert options["options"][1]["supports_vision"] is True
    assert options["options"][1]["supported_reasoning_efforts"] == ["low", "high"]


async def test_refresh_cannot_rebind_the_model_to_another_workspace(catalog):
    store, _ = catalog
    saved = store.load()
    patch = {"id": "model", "model": "codex-cli/other/example", "codex_cli_vision": True}
    with pytest.raises(HTTPException) as exc:
        await settings.apply_registry_edit(
            settings.RegistryEditPayload(kind="model", service="llm", model=patch, **REF)
        )
    assert exc.value.status_code == 400
    assert store.load() == saved
