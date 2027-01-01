"""Provider/model separation keeps existing catalog identities and runtime behavior."""

from contextlib import nullcontext
from copy import deepcopy

import pytest

from deeptutor.services.config.model_catalog import ModelCatalogService, redact_catalog_secrets
from deeptutor.services.config.provider_links import resolve_profile_provider
from deeptutor.services.config.provider_runtime import (
    resolve_embedding_runtime_config,
    resolve_llm_runtime_config,
    resolve_search_runtime_config,
)
from deeptutor.services.model_selection.llm import list_llm_options
from deeptutor.services.settings.registry_edit import merge_registry_edit


def fixture(tmp_path):
    store = ModelCatalogService(tmp_path / "catalog.json")
    catalog = store.load()
    for service in ("llm", "task", "embedding", "search", "tts", "stt", "imagegen", "videogen"):
        catalog["services"][service] = {
            "active_profile_id": service,
            "active_model_id": service + "-one",
            "profiles": [
                {
                    "id": service,
                    "name": "Old account",
                    "binding": "custom",
                    "provider": "tavily",
                    "base_url": "https://legacy.test/v1/embeddings"
                    if service == "embedding"
                    else "https://legacy.test/v1",
                    "api_key": "old-secret",
                    "extra_headers": {"X-Saved": "header-secret"},
                    "unknown_profile_setting": {"stay": True},
                    "models": []
                    if service == "search"
                    else [
                        {
                            "id": service + "-" + suffix,
                            "name": suffix,
                            "model": "existing-" + suffix,
                            "context_window": "64000",
                            "dimension": "768",
                            "voice": "saved-voice",
                            "duration": "7",
                            "unknown_model_setting": [1, 2],
                        }
                        for suffix in ("one", "two")
                    ],
                }
            ],
        }
    catalog["unknown_catalog_setting"] = {"keep": True}
    return store, store.save(catalog)


def provider_edit(**fields):
    return {
        "kind": "provider",
        "ref": {"connection_id": "account"},
        "fields": {
            "provider": "custom",
            "name": "New account",
            "base_url": "https://new.test/v1",
            "api_key": "new-secret",
            **fields,
        },
    }


def add_model(catalog, service="llm", ref=None):
    model = {
        "id": "new-model",
        "model": "new-model-id",
        "name": "My model",
        "provider_ref": ref or {"connection_id": "account", "binding": "custom"},
    }
    return merge_registry_edit(
        catalog, {"kind": "model", "service": service, "profile_id": "new-profile", "model": model}
    )


def test_legacy_roundtrip_and_provider_only_edit_keeps_all_models_defaults_and_secrets(tmp_path):
    store, catalog = fixture(tmp_path)
    before = deepcopy(catalog)
    patch = {
        "kind": "provider",
        "ref": {"service": "llm", "profile_id": "llm"},
        "fields": {"name": "Renamed account", "api_key": "***", "models": []},
    }
    after = store.save(merge_registry_edit(catalog, patch))
    before["services"]["llm"]["profiles"][0]["name"] = "Renamed account"
    assert after == before
    assert store.load() == before


def test_new_model_reuses_connection_and_later_key_changes_without_copying_secrets(tmp_path):
    store, current = fixture(tmp_path)
    catalog = add_model(merge_registry_edit(current, provider_edit()))
    catalog = merge_registry_edit(
        catalog,
        {"kind": "default", "service": "llm", "profile_id": "new-profile", "model_id": "new-model"},
    )
    catalog = store.save(catalog)
    assert catalog["services"]["llm"]["profiles"][-1]["api_key"] == ""
    assert resolve_llm_runtime_config(catalog, service=store).api_key == "new-secret"
    catalog = store.save(
        merge_registry_edit(catalog, provider_edit(api_key="rotated-key", api_format="anthropic"))
    )
    resolved = resolve_llm_runtime_config(catalog, service=store)
    assert resolved.api_key == "rotated-key"
    assert resolved.api_format == "anthropic"
    assert catalog["services"]["llm"]["profiles"][0] == current["services"]["llm"]["profiles"][0]
    options = list_llm_options(catalog)["options"]
    assert [(o["profile_id"], o["model_id"]) for o in options[:2]] == [
        ("llm", "llm-one"),
        ("llm", "llm-two"),
    ]
    assert options[-1]["model_name"] == "My model"
    assert options[-1]["profile_name"] == "New account"


@pytest.mark.parametrize("service", ["llm", "task"])
def test_minimax_model_references_follow_protocol_changes_without_rewriting_models(
    tmp_path, service
):
    store, current = fixture(tmp_path)
    catalog = merge_registry_edit(
        current, provider_edit(provider="minimax", base_url="", api_format="auto")
    )
    catalog = add_model(
        catalog,
        service=service,
        ref={
            "connection_id": "account",
            "binding": "minimax",
            "default_base_url": "https://api.minimax.io/v1",
        },
    )
    catalog = merge_registry_edit(
        catalog,
        {
            "kind": "default",
            "service": service,
            "profile_id": "new-profile",
            "model_id": "new-model",
        },
    )
    catalog = store.save(catalog)
    original_models = deepcopy(catalog["services"])
    assert (
        resolve_llm_runtime_config(catalog, service=store, service_name=service).effective_url
        == "https://api.minimax.io/v1"
    )
    catalog = store.save(
        merge_registry_edit(
            catalog,
            provider_edit(
                provider="minimax",
                base_url="",
                api_format="anthropic",
            ),
        )
    )
    resolved = resolve_llm_runtime_config(catalog, service=store, service_name=service)
    assert resolved.api_format == "anthropic"
    assert resolved.effective_url == "https://api.minimax.io/anthropic"
    assert catalog["services"] == original_models
    catalog = store.save(
        merge_registry_edit(
            catalog,
            provider_edit(
                provider="minimax",
                base_url="https://gateway.test/minimax",
                api_format="anthropic",
            ),
        )
    )
    assert (
        resolve_llm_runtime_config(catalog, service=store, service_name=service).effective_url
        == "https://gateway.test/minimax"
    )
    catalog = store.save(
        merge_registry_edit(
            catalog,
            provider_edit(
                provider="minimax",
                base_url="",
                api_format="openai_chat",
            ),
        )
    )
    resolved = resolve_llm_runtime_config(catalog, service=store, service_name=service)
    assert resolved.api_format == "openai_chat"
    assert resolved.effective_url == "https://api.minimax.io/v1"
    assert catalog["services"] == original_models


@pytest.mark.parametrize("linked_profile", [False, True], ids=["legacy", "linked"])
def test_switch_one_model_provider_without_touching_sibling_or_unknown_fields(
    tmp_path, linked_profile
):
    store, current = fixture(tmp_path)
    profile = current["services"]["llm"]["profiles"][0]
    profile["api_format"] = "openai_chat"
    if linked_profile:
        current = merge_registry_edit(
            current,
            {
                **provider_edit(base_url="https://legacy.test/v1", api_key="old-secret"),
                "ref": {"connection_id": "original"},
            },
        )
        current["services"]["llm"]["profiles"][0]["provider_ref"] = {
            "connection_id": "original",
            "binding": "custom",
        }
    catalog = merge_registry_edit(current, provider_edit(api_format="openai_responses"))
    original_profile = deepcopy(catalog["services"]["llm"]["profiles"][0])
    model = deepcopy(original_profile["models"][0])
    model["provider_ref"] = {"connection_id": "account", "binding": "custom"}
    catalog = store.save(
        merge_registry_edit(
            catalog, {"kind": "model", "service": "llm", "profile_id": "llm", "model": model}
        )
    )
    resolved = resolve_llm_runtime_config(store.load(), service=store)
    assert resolved.api_key == "new-secret"
    assert resolved.effective_url == "https://new.test/v1"
    assert resolved.api_format == "openai_responses"
    sibling = resolve_llm_runtime_config(
        catalog, service=store, llm_selection={"profile_id": "llm", "model_id": "llm-two"}
    )
    assert sibling.api_key == "old-secret"
    assert sibling.api_format == "openai_chat"
    assert catalog["services"]["llm"]["profiles"][0]["models"][1] == original_profile["models"][1]
    assert (
        catalog["services"]["llm"]["profiles"][0]["extra_headers"]
        == original_profile["extra_headers"]
    )
    assert (
        store.get_active_model(catalog, "llm")
        is catalog["services"]["llm"]["profiles"][0]["models"][0]
    )


def test_missing_source_rejected_and_referenced_source_cannot_be_removed(tmp_path):
    _, catalog = fixture(tmp_path)
    with pytest.raises(ValueError, match="no longer configured"):
        add_model(catalog)
    catalog = add_model(merge_registry_edit(catalog, provider_edit()))
    with pytest.raises(ValueError, match="used by models"):
        merge_registry_edit(
            catalog, {"kind": "provider", "ref": {"connection_id": "account"}, "delete": True}
        )
    with pytest.raises(ValueError, match="used by models"):
        merge_registry_edit(
            catalog,
            {"kind": "provider", "ref": {"service": "llm", "profile_id": "llm"}, "delete": True},
        )


def test_model_save_does_not_promote_parked_credentials_or_sibling_drafts(tmp_path):
    _, current = fixture(tmp_path)
    parked = deepcopy(current)
    parked["services"]["llm"]["profiles"][0]["api_key"] = "unsaved-provider-key"
    parked["services"]["llm"]["profiles"][0]["models"][1]["model"] = "unsaved-sibling"
    model = deepcopy(current["services"]["llm"]["profiles"][0]["models"][0])
    model["name"] = "Renamed model"
    live = merge_registry_edit(
        current,
        {"kind": "model", "service": "llm", "profile_id": "llm", "model": model},
        stored_draft=parked,
    )
    assert live["services"]["llm"]["profiles"][0]["api_key"] == "old-secret"
    assert (
        live["services"]["llm"]["profiles"][0]["models"][1]
        == current["services"]["llm"]["profiles"][0]["models"][1]
    )


@pytest.mark.asyncio
async def test_registry_api_preserves_sibling_drafts_extensions_and_secret_masks(
    tmp_path, monkeypatch
):
    from deeptutor.api.routers import settings as router
    from deeptutor.services.config.settings_draft import SettingsDraftService

    store, current = fixture(tmp_path)
    drafts = SettingsDraftService(tmp_path / "draft.json")
    parked = deepcopy(current)
    parked["services"]["llm"]["profiles"][0]["models"][1]["model"] = "unsaved-sibling"
    parked["services"]["llm"]["profiles"][0]["api_key"] = "unsaved-key"
    drafts.save({"catalog": parked, "extensions": {"appearance": {"keep": True}}})
    monkeypatch.setattr(router, "_require_settings_admin", lambda: None)
    monkeypatch.setattr(router, "get_model_catalog_service", lambda: store)
    monkeypatch.setattr(router, "get_settings_draft_service", lambda: drafts)
    monkeypatch.setattr(router, "_runtime_catalog_write", nullcontext)
    model = deepcopy(current["services"]["llm"]["profiles"][0]["models"][0])
    model["name"] = "Saved name"
    response = await router.apply_registry_edit(
        router.RegistryEditPayload(kind="model", service="llm", profile_id="llm", model=model)
    )
    assert response["catalog"]["services"]["llm"]["profiles"][0]["api_key"] == "***"
    assert store.load()["services"]["llm"]["profiles"][0]["api_key"] == "old-secret"
    assert (
        drafts.load()["catalog"]["services"]["llm"]["profiles"][0]["models"][1]["model"]
        == "unsaved-sibling"
    )
    assert drafts.load()["catalog"]["services"]["llm"]["profiles"][0]["api_key"] == "unsaved-key"
    assert drafts.load()["extensions"] == {"appearance": {"keep": True}}


def test_search_reference_preserves_source_and_uses_saved_credentials(tmp_path):
    store, catalog = fixture(tmp_path)
    result = merge_registry_edit(
        catalog,
        {
            "kind": "model",
            "service": "search",
            "profile_id": "new-search",
            "config": {
                "provider_ref": {"service": "search", "profile_id": "search", "binding": "tavily"},
                "display_name": "My search",
                "max_results": 3,
            },
        },
    )
    result = merge_registry_edit(
        result, {"kind": "default", "service": "search", "profile_id": "new-search"}
    )
    result = store.save(result)
    config = resolve_search_runtime_config(result, service=store)
    assert config.provider == "tavily"
    assert config.api_key == "old-secret"
    assert config.max_results == 3
    result = merge_registry_edit(
        result, {"kind": "model", "service": "search", "profile_id": "search", "delete": True}
    )
    assert result["services"]["search"]["profiles"][0]["provider_only"] is True
    assert resolve_search_runtime_config(result, service=store).api_key == "old-secret"


@pytest.mark.parametrize(
    "binding,base,expected",
    [
        ("custom", "https://example.test/v1", "https://example.test/v1/embeddings"),
        ("ollama", "http://localhost:11434/v1", "http://localhost:11434/api/embed"),
        ("cohere", "https://api.cohere.com/v2", "https://api.cohere.com/v2/embed"),
    ],
)
def test_new_embedding_reference_resolves_service_endpoint(tmp_path, binding, base, expected):
    store, catalog = fixture(tmp_path)
    catalog = merge_registry_edit(catalog, provider_edit(provider=binding, base_url=base))
    catalog = add_model(catalog, "embedding", {"connection_id": "account", "binding": binding})
    catalog = merge_registry_edit(
        catalog,
        {
            "kind": "default",
            "service": "embedding",
            "profile_id": "new-profile",
            "model_id": "new-model",
        },
    )
    assert resolve_embedding_runtime_config(catalog, service=store).base_url == expected


def test_empty_selected_key_never_borrows_another_account_key(tmp_path):
    store, catalog = fixture(tmp_path)
    catalog = add_model(merge_registry_edit(catalog, provider_edit(api_key="")))
    catalog = merge_registry_edit(
        catalog,
        {"kind": "default", "service": "llm", "profile_id": "new-profile", "model_id": "new-model"},
    )
    assert resolve_llm_runtime_config(catalog, service=store).api_key == ""


def test_owner_bound_accounts_cannot_be_copied_into_unmanaged_models(tmp_path):
    _, catalog = fixture(tmp_path)
    catalog["services"]["llm"]["profiles"][0]["owner_bound"] = True
    with pytest.raises(ValueError, match="sign-in"):
        add_model(catalog, ref={"service": "llm", "profile_id": "llm", "binding": "openai_codex"})


def test_task_choice_saves_only_assignment_and_preserves_models(tmp_path):
    _, catalog = fixture(tmp_path)
    before = deepcopy(catalog["services"]["task"]["profiles"])
    result = merge_registry_edit(
        catalog,
        {
            "kind": "task_choice",
            "task": {
                "mode": "reference",
                "selection": {"profile_id": "llm", "model_id": "llm-two"},
            },
        },
    )
    assert result["services"]["task"]["profiles"] == before
    assert result["services"]["task"]["selection"] == {"profile_id": "llm", "model_id": "llm-two"}
    with pytest.raises(ValueError):
        merge_registry_edit(
            catalog,
            {
                "kind": "task_choice",
                "task": {
                    "mode": "reference",
                    "selection": {"profile_id": "missing", "model_id": "missing"},
                },
            },
        )


def test_one_task_can_be_pinned_without_moving_the_global_choice(tmp_path):
    _, catalog = fixture(tmp_path)
    result = merge_registry_edit(
        catalog,
        {
            "kind": "task_choice",
            "task": {
                "task_kind": "session_title",
                "mode": "profiles",
                "active_profile_id": "task",
                "active_model_id": "task-two",
            },
        },
    )
    bucket = result["services"]["task"]
    assert bucket["overrides"] == {
        "session_title": {
            "mode": "profiles",
            "active_profile_id": "task",
            "active_model_id": "task-two",
        }
    }
    # The global choice is untouched — pinning one task is not choosing for all.
    assert bucket["active_model_id"] == "task-one"

    # Back to following the global model: the row disappears rather than becoming
    # a fourth stored mode.
    cleared = merge_registry_edit(
        result, {"kind": "task_choice", "task": {"task_kind": "session_title", "mode": "global"}}
    )
    assert "overrides" not in cleared["services"]["task"]

    with pytest.raises(ValueError, match="Unknown background task"):
        merge_registry_edit(
            catalog,
            {"kind": "task_choice", "task": {"task_kind": "not_a_task", "mode": "inherit"}},
        )
    with pytest.raises(ValueError):
        merge_registry_edit(
            catalog,
            {
                "kind": "task_choice",
                "task": {
                    "task_kind": "session_title",
                    "mode": "profiles",
                    "active_profile_id": "task",
                    "active_model_id": "missing",
                },
            },
        )


def test_capability_detection_uses_metadata_not_names():
    from deeptutor.services.settings.provider_probe import detect_capabilities

    assert detect_capabilities([{"id": "gpt-embedding-search-video"}]) == []
    assert detect_capabilities(
        [
            {
                "id": "image",
                "architecture": {"input_modalities": ["text"], "output_modalities": ["image"]},
            }
        ]
    ) == [
        {"category": "generation", "evidence": "metadata"},
        {"category": "imagegen", "evidence": "metadata"},
    ]
    assert detect_capabilities(
        [
            {"supportedGenerationMethods": ["embedContent"]},
            {"architecture": {"input_modalities": ["image"], "output_modalities": ["text"]}},
        ]
    ) == [
        {"category": "embedding", "evidence": "metadata"},
        {"category": "llm", "evidence": "metadata"},
    ]
    assert detect_capabilities([{"architecture": "invalid", "output_modalities": None}]) == []


def test_search_probe_uses_draft_credentials_and_cannot_fall_back(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from deeptutor.services.config.test_runner import ConfigTestRunner, TestRun
    from deeptutor.services.search import providers
    from deeptutor.services.search.types import WebSearchResponse

    _, catalog = fixture(tmp_path)
    catalog["services"]["search"]["profiles"][0]["api_key"] = "draft-key"
    received = []

    def get(name, **kwargs):
        received.append((name, kwargs))
        return SimpleNamespace(
            search=lambda *a, **k: WebSearchResponse(query="test", answer="found", provider=name)
        )

    monkeypatch.setattr(providers, "get_provider", get)
    ConfigTestRunner()._test_search(TestRun(id="search-test", service="search"), catalog)
    assert received[0][0] == "tavily"
    assert received[0][1]["api_key"] == "draft-key"
    catalog["services"]["search"]["profiles"][0]["api_key"] = ""
    with pytest.raises(ValueError, match="api_key"):
        ConfigTestRunner()._test_search(TestRun(id="search-test", service="search"), catalog)
    assert len(received) == 1


def test_clear_legacy_context_alias_and_preserve_key_pool_on_rename(tmp_path):
    store, catalog = fixture(tmp_path)
    profile = catalog["services"]["llm"]["profiles"][0]
    profile["api_key"] = ["key-one", "key-two"]
    profile["models"][0].pop("context_window")
    profile["models"][0]["context_window_tokens"] = 32000
    edit = {
        "kind": "provider",
        "ref": {"service": "llm", "profile_id": "llm"},
        "fields": {"name": "Account with key pool", "api_key": ["***", "***"]},
    }
    renamed = merge_registry_edit(catalog, edit)
    assert renamed["services"]["llm"]["profiles"][0]["api_key"] == ["key-one", "key-two"]
    model = deepcopy(profile["models"][0])
    model.pop("context_window_tokens")
    model.update(context_window="", context_window_source="default")
    result = merge_registry_edit(
        catalog, {"kind": "model", "service": "llm", "profile_id": "llm", "model": model}
    )
    assert resolve_llm_runtime_config(result, service=store).context_window is None


def test_managed_account_and_model_names_survive_catalog_refresh(tmp_path):
    from deeptutor.services.codex_auth.contracts import CatalogSnapshot, CodexModel
    from deeptutor.services.codex_auth.service import (
        CODEX_PROFILE_ID,
        reconcile_codex_catalog_update,
        sync_codex_catalog,
    )

    store, catalog = fixture(tmp_path)
    model = CodexModel(
        slug="test-model",
        display_name="Provider name",
        priority=1,
        visibility="list",
        default_reasoning_level="medium",
        supported_reasoning_levels=("medium", "high"),
        supports_reasoning_summary=True,
        supports_parallel_tool_calls=True,
        use_responses_lite=False,
        context_window=128000,
    )
    snapshot = CatalogSnapshot(
        models=(model,),
        source="live",
        fetched_at=1000,
        etag=None,
        generation=1,
        account_hash="account",
    )
    sync_codex_catalog(store, snapshot, account_id="account")
    current = store.load()
    proposed = deepcopy(current)
    profile = next(
        p for p in proposed["services"]["llm"]["profiles"] if p["id"] == CODEX_PROFILE_ID
    )
    profile["user_name"] = "My signed-in account"
    profile["models"][0]["user_name"] = "My model label"
    profile["models"][0]["context_window"] = "999999"
    saved = store.save(reconcile_codex_catalog_update(current, proposed))
    managed = next(p for p in saved["services"]["llm"]["profiles"] if p["id"] == CODEX_PROFILE_ID)
    assert managed["name"] == "My signed-in account"
    assert managed["models"][0]["name"] == "My model label"
    assert managed["models"][0]["context_window"] == "128000"
    sync_codex_catalog(store, snapshot, account_id="account")
    managed = next(
        p for p in store.load()["services"]["llm"]["profiles"] if p["id"] == CODEX_PROFILE_ID
    )
    assert managed["name"] == "My signed-in account"
    assert managed["models"][0]["name"] == "My model label"


@pytest.mark.parametrize("link", ["reference", "legacy_connection"])
def test_manual_service_adapter_and_url_survive_save_and_reach_runtime(tmp_path, link):
    store, catalog = fixture(tmp_path)
    overrides = {
        "tts": {"enabled": True, "binding": "minimax", "base_url": "https://speech.test/v1"}
    }
    catalog = merge_registry_edit(catalog, provider_edit(service_overrides=overrides))
    profile = catalog["services"]["tts"]["profiles"][0]
    if link == "reference":
        profile["provider_ref"] = {"connection_id": "account", "binding": "custom"}
    else:
        profile["connection_id"] = "account"
    saved = store.save(catalog)
    source = next(c for c in saved["connections"] if c["id"] == "account")
    assert source["service_overrides"] == overrides
    resolved = resolve_profile_provider(saved, "tts", saved["services"]["tts"]["profiles"][0])
    assert resolved["binding"] == "minimax"
    assert resolved["base_url"] == "https://speech.test/v1"
    assert resolved["api_key"] == "new-secret"


def test_manual_service_changes_do_not_rekey_or_remove_existing_models(tmp_path):
    store, catalog = fixture(tmp_path)
    before = deepcopy(catalog["services"])
    catalog = merge_registry_edit(
        catalog,
        {
            "kind": "provider",
            "ref": {"service": "llm", "profile_id": "llm"},
            "fields": {
                "service_overrides": {
                    "llm": {"enabled": False},
                    "tts": {"enabled": True, "binding": "custom"},
                }
            },
        },
    )
    saved = store.save(catalog)
    saved["services"]["llm"]["profiles"][0].pop("service_overrides")
    assert saved["services"] == before


# ── #2451 (profile side): an explicitly-set profile api_format must not be
# silently clobbered by the linked connection's value.


def _linked_profile_with_api_format(
    tmp_path, *, profile_format=None, connection_format=None, explicit_model_ref=False
):
    store, catalog = fixture(tmp_path)
    # merge_registry_edit is what materializes the "account" connection the
    # profile links to; without it saved["connections"] stays empty.
    catalog = merge_registry_edit(catalog, provider_edit())
    profile = catalog["services"]["llm"]["profiles"][0]
    profile["provider_ref"] = {"connection_id": "account", "binding": "custom"}
    if explicit_model_ref:
        profile["models"][0]["provider_ref"] = {
            **profile["provider_ref"],
            "default_base_url": "https://new.test/v1",
        }
    if profile_format is not None:
        profile["api_format"] = profile_format
    saved = store.save(catalog)
    source = next(c for c in saved["connections"] if c["id"] == "account")
    if connection_format is not None:
        source["api_format"] = connection_format
    saved = store.save(saved)
    profile = saved["services"]["llm"]["profiles"][0]
    return resolve_profile_provider(saved, "llm", profile, profile["models"][0])


@pytest.mark.parametrize("explicit_model_ref", [False, True], ids=["inherited", "same-provider"])
def test_profile_explicit_api_format_wins_over_connection(tmp_path, explicit_model_ref):
    resolved = _linked_profile_with_api_format(
        tmp_path,
        profile_format="openai_responses",
        connection_format="auto",
        explicit_model_ref=explicit_model_ref,
    )

    assert resolved["api_format"] == "openai_responses"


def test_profile_without_api_format_inherits_connection(tmp_path):
    resolved = _linked_profile_with_api_format(
        tmp_path, profile_format=None, connection_format="openai_responses"
    )

    assert resolved["api_format"] == "openai_responses"


def test_api_format_defaults_to_auto_when_unset(tmp_path):
    resolved = _linked_profile_with_api_format(
        tmp_path, profile_format=None, connection_format=None
    )

    assert resolved["api_format"] == "auto"


# ── #3155: a legacy connection_id-linked profile keeps its explicit
# protocol override across saves; only inheriting profiles mirror the
# connection's protocol.


def _connection_linked_profile(tmp_path, *, profile_format, connection_format):
    store, catalog = fixture(tmp_path)
    catalog = merge_registry_edit(catalog, provider_edit())
    profile = catalog["services"]["llm"]["profiles"][0]
    profile.pop("provider_ref", None)
    profile["connection_id"] = "account"
    profile["api_format"] = profile_format
    saved = store.save(catalog)
    source = next(c for c in saved["connections"] if c["id"] == "account")
    source["api_format"] = connection_format
    saved = store.save(saved)
    return saved["services"]["llm"]["profiles"][0]


def test_connection_mirror_keeps_explicit_profile_protocol(tmp_path):
    profile = _connection_linked_profile(
        tmp_path, profile_format="openai_responses", connection_format="auto"
    )

    assert profile["api_format"] == "openai_responses"
    assert profile["wire_api"] == "responses"


def test_connection_mirror_still_supplies_inherited_protocol(tmp_path):
    profile = _connection_linked_profile(
        tmp_path, profile_format="auto", connection_format="openai_responses"
    )

    assert profile["api_format"] == "openai_responses"
    assert profile["wire_api"] == "responses"


@pytest.mark.parametrize(
    ("provider", "source_service", "url", "override", "expected"),
    [
        # A chat address on the vendor's own host is never a search endpoint.
        ("deepseek", "llm", "https://api.deepseek.com", "", ""),
        ("deepseek", "llm", "https://api.deepseek.com/v1", "", ""),
        ("zhipu", "llm", "https://open.bigmodel.cn/api/coding/paas/v4", "", ""),
        ("qianfan", "llm", "https://qianfan.baidubce.com/v2", "", ""),
        # Gateways keep their address, so their key never reaches the vendor.
        ("deepseek", "llm", "https://gw.test/v1", "", "https://gw.test/v1"),
        # Addresses entered for search itself are used exactly as written.
        (
            "zhipu",
            "search",
            "https://open.bigmodel.cn/custom",
            "",
            "https://open.bigmodel.cn/custom",
        ),
        ("deepseek", "llm", "https://api.deepseek.com", "https://s.test/q", "https://s.test/q"),
    ],
)
def test_search_does_not_inherit_the_vendor_chat_url(
    provider, source_service, url, override, expected
):
    connection = {
        "id": "account",
        "provider": provider,
        "source_service": source_service,
        "api_key": "k",
        "base_url": url,
    }
    if override:
        connection["service_overrides"] = {
            "search": {"enabled": True, "binding": provider, "base_url": override}
        }
    profile = {"id": "s", "provider_ref": {"connection_id": "account", "binding": provider}}
    resolved = resolve_profile_provider({"connections": [connection]}, "search", profile)
    assert (resolved["provider"], resolved["api_key"], resolved["base_url"]) == (
        provider,
        "k",
        expected,
    )


def test_deleting_a_provider_with_its_models_leaves_nothing_pointing_at_them(tmp_path):
    _, catalog = fixture(tmp_path)
    catalog = merge_registry_edit(catalog, provider_edit())
    catalog = add_model(catalog)
    services = catalog["services"]
    shared = next(p for p in services["llm"]["profiles"] if p["id"] != "llm")
    pointer = {"profile_id": shared["id"], "model_id": "new-model"}
    services["llm"].update(
        active_profile_id=shared["id"],
        active_model_id="new-model",
        fallbacks=[pointer, {"profile_id": "llm", "model_id": "llm-two"}],
    )
    services["task"].update(
        mode="reference",
        selection=pointer,
        overrides={"title": {"mode": "reference", "selection": pointer}},
    )
    edit = {"kind": "provider", "ref": {"connection_id": "account"}, "delete": True}

    with pytest.raises(ValueError, match="used by models"):
        merge_registry_edit(catalog, edit)
    result = merge_registry_edit(catalog, {**edit, "cascade": True})

    assert result["connections"] == []
    assert [p["id"] for p in result["services"]["llm"]["profiles"]] == ["llm"]
    assert result["services"]["llm"]["active_profile_id"] == "llm"
    assert result["services"]["llm"]["fallbacks"] == [{"profile_id": "llm", "model_id": "llm-two"}]
    assert result["services"]["task"]["mode"] == "inherit"
    assert "selection" not in result["services"]["task"]
    assert "overrides" not in result["services"]["task"]


def test_deleting_a_key_keeps_models_that_use_another_provider(tmp_path):
    _, catalog = fixture(tmp_path)
    catalog = merge_registry_edit(catalog, provider_edit())
    ref = {"connection_id": "account", "binding": "custom"}
    catalog["services"]["embedding"]["profiles"][0]["models"][1]["provider_ref"] = ref

    result = merge_registry_edit(
        catalog,
        {
            "kind": "provider",
            "ref": {"service": "embedding", "profile_id": "embedding"},
            "delete": True,
            "cascade": True,
        },
    )

    profile = result["services"]["embedding"]["profiles"][0]
    assert [m["id"] for m in profile["models"]] == ["embedding-two"]
    assert "api_key" not in profile
    assert resolve_profile_provider(result, "embedding", profile, profile["models"][0])[
        "api_key"
    ] == ("new-secret")


def test_several_models_save_together_and_only_a_named_one_becomes_default(tmp_path):
    _, catalog = fixture(tmp_path)
    catalog = merge_registry_edit(catalog, provider_edit())
    ref = {"connection_id": "account", "binding": "custom"}
    edit = {
        "kind": "model",
        "service": "llm",
        "profile_id": "together",
        "models": [
            {"id": name, "model": name, "name": name, "provider_ref": ref} for name in ("a", "b")
        ],
    }

    kept = merge_registry_edit(catalog, edit)["services"]["llm"]
    switched = merge_registry_edit(catalog, {**edit, "default_id": "b"})["services"]["llm"]

    assert [m["id"] for m in kept["profiles"][-1]["models"]] == ["a", "b"]
    assert (kept["active_profile_id"], kept["active_model_id"]) == ("llm", "llm-one")
    assert (switched["active_profile_id"], switched["active_model_id"]) == ("together", "b")


def test_a_search_engine_can_be_added_and_made_default_in_one_save(tmp_path):
    _, catalog = fixture(tmp_path)
    catalog = merge_registry_edit(catalog, provider_edit(provider="bocha"))

    search = merge_registry_edit(
        catalog,
        {
            "kind": "model",
            "service": "search",
            "profile_id": "engine",
            "default_id": "engine",
            "config": {"provider_ref": {"connection_id": "account", "binding": "bocha"}},
        },
    )["services"]["search"]

    assert search["active_profile_id"] == "engine"


def test_disabling_provider_switches_active_default_and_hides_models_from_options(tmp_path):
    from deeptutor.services.model_selection.fallbacks import configured_fallbacks
    from deeptutor.services.model_selection.llm import list_llm_options

    _, catalog = fixture(tmp_path)
    catalog = merge_registry_edit(catalog, provider_edit())
    ref = {"connection_id": "account", "binding": "openai"}
    catalog = merge_registry_edit(
        catalog,
        {
            "kind": "model",
            "service": "llm",
            "profile_id": "second",
            "default_id": "m2",
            "models": [{"id": "m2", "model": "gpt-4o", "name": "gpt-4o", "provider_ref": ref}],
        },
    )
    catalog["services"]["llm"]["fallbacks"] = [{"profile_id": "second", "model_id": "m2"}]

    disabled = merge_registry_edit(
        catalog,
        {"kind": "provider", "ref": {"connection_id": "account"}, "fields": {"enabled": False}},
    )
    assert disabled["services"]["llm"]["active_profile_id"] == "llm"
    assert {o["profile_id"] for o in list_llm_options(disabled)["options"]} == {"llm"}
    assert configured_fallbacks(disabled) == []

    reenabled = merge_registry_edit(
        disabled,
        {"kind": "provider", "ref": {"connection_id": "account"}, "fields": {"enabled": True}},
    )
    assert {o["profile_id"] for o in list_llm_options(reenabled)["options"]} == {"llm", "second"}
    assert configured_fallbacks(reenabled) == [{"profile_id": "second", "model_id": "m2"}]


def test_disabling_the_only_provider_stays_disabled_after_normalization(tmp_path):
    from deeptutor.services.model_selection.llm import (
        apply_llm_selection_to_catalog,
        list_llm_options,
    )

    store, catalog = fixture(tmp_path)
    catalog["connections"] = [
        {
            "id": "only",
            "name": "Only provider",
            "provider": "custom",
            "api_key": "secret-key",
            "base_url": "https://only.test/v1",
        }
    ]
    catalog["services"]["llm"] = {
        "active_profile_id": "only-profile",
        "active_model_id": "only-model",
        "profiles": [
            {
                "id": "only-profile",
                "name": "Only provider",
                "binding": "custom",
                "provider_ref": {"connection_id": "only"},
                "api_key": "secret-key",
                "base_url": "https://only.test/v1",
                "models": [{"id": "only-model", "model": "gpt-only", "name": "gpt-only"}],
            }
        ],
    }
    catalog = store.save(catalog)

    disabled = store.save(
        merge_registry_edit(
            catalog,
            {
                "kind": "provider",
                "ref": {"connection_id": "only"},
                "fields": {"enabled": False},
            },
        )
    )

    assert disabled["services"]["llm"]["active_profile_id"] is None
    assert disabled["services"]["llm"]["active_model_id"] is None
    assert list_llm_options(disabled)["options"] == []
    assert disabled["connections"][0]["api_key"] == "secret-key"
    assert disabled["services"]["llm"]["profiles"][0]["models"][0]["id"] == "only-model"
    assert resolve_llm_runtime_config(disabled, service=store).api_key == ""
    with pytest.raises(ValueError, match="disabled"):
        apply_llm_selection_to_catalog(
            disabled, {"profile_id": "only-profile", "model_id": "only-model"}
        )

    reenabled = store.save(
        merge_registry_edit(
            disabled,
            {
                "kind": "provider",
                "ref": {"connection_id": "only"},
                "fields": {"enabled": True},
            },
        )
    )
    assert reenabled["services"]["llm"]["active_profile_id"] == "only-profile"
    assert reenabled["services"]["llm"]["active_model_id"] == "only-model"
    assert resolve_llm_runtime_config(reenabled, service=store).api_key == "secret-key"


def test_removing_a_model_pinned_by_a_task_override_is_rejected(tmp_path):
    _, catalog = fixture(tmp_path)
    catalog = merge_registry_edit(
        catalog,
        {
            "kind": "task_choice",
            "task": {
                "task_kind": "session_title",
                "mode": "reference",
                "selection": {"profile_id": "llm", "model_id": "llm-two"},
            },
        },
    )

    with pytest.raises(ValueError, match="assigned to background tasks"):
        merge_registry_edit(
            catalog,
            {
                "kind": "model",
                "service": "llm",
                "profile_id": "llm",
                "model_id": "llm-two",
                "delete": True,
            },
        )


def test_testing_disabled_provider_rejects_fallback_and_keeps_manual_window(tmp_path, monkeypatch):
    from deeptutor.services.config import test_runner
    from deeptutor.services.config.catalog_windows import persist_diagnostic_window
    from deeptutor.services.config.context_window_detection import ContextWindowDetectionResult
    from deeptutor.services.llm import factory as llm_factory

    store, catalog = fixture(tmp_path)
    catalog["connections"] = [
        {
            "id": "conn-a",
            "name": "Provider A",
            "provider": "custom",
            "api_key": "key-a",
            "base_url": "https://a.example.test/v1",
            "enabled": False,
        },
        {
            "id": "conn-b",
            "name": "Provider B",
            "provider": "custom",
            "api_key": "key-b",
            "base_url": "https://b.example.test/v1",
            "enabled": True,
        },
    ]
    catalog["services"]["llm"] = {
        "active_profile_id": "p-b",
        "active_model_id": "m-b",
        "profiles": [
            {
                "id": "p-a",
                "name": "Provider A",
                "binding": "custom",
                "connection_id": "conn-a",
                "provider_ref": {"connection_id": "conn-a", "binding": "custom"},
                "api_key": "key-a",
                "base_url": "https://a.example.test/v1",
                "models": [
                    {
                        "id": "m-a",
                        "name": "Model A",
                        "model": "model-a",
                        "context_window": "64000",
                        "context_window_source": "manual",
                    }
                ],
            },
            {
                "id": "p-b",
                "name": "Provider B",
                "binding": "custom",
                "connection_id": "conn-b",
                "provider_ref": {"connection_id": "conn-b", "binding": "custom"},
                "api_key": "key-b",
                "base_url": "https://b.example.test/v1",
                "models": [{"id": "m-b", "name": "Model B", "model": "model-b"}],
            },
        ],
    }
    saved_before = store.save(catalog)

    called_targets: list[tuple[str, str | None]] = []

    async def fake_complete(llm_config, **kwargs):
        called_targets.append((llm_config.model, llm_config.base_url))
        return "OK"

    async def fake_detect(llm_config, **kwargs):
        return ContextWindowDetectionResult(16384, "metadata", "provider", "2026-01-01T00:00:00Z")

    monkeypatch.setattr(test_runner, "get_model_catalog_service", lambda: store)
    monkeypatch.setattr(llm_factory, "complete_with_config", fake_complete)
    monkeypatch.setattr(test_runner, "detect_context_window", fake_detect)

    # 1. A raw snapshot pointing active_profile_id at disabled A must fail clearly
    #    without calling B or overwriting A's saved manual 64,000 context window.
    raw_disabled = deepcopy(saved_before)
    raw_disabled["services"]["llm"]["active_profile_id"] = "p-a"
    raw_disabled["services"]["llm"]["active_model_id"] = "m-a"
    runner = test_runner.ConfigTestRunner()
    failed_run = test_runner.TestRun(id="disabled-raw", service="llm", persist_results=False)
    runner._run_sync(failed_run, raw_disabled)

    assert failed_run.status == "failed"
    assert "disabled" in failed_run.events[-1]["message"].lower()
    assert called_targets == []
    assert store.load() == saved_before

    # 2. An isolated read-only diagnostic snapshot (as sent by the UI Test button)
    #    tests only the targeted provider and leaves saved settings unchanged for
    #    both disabled and enabled providers.
    isolated_a = deepcopy(saved_before)
    isolated_a["connections"] = [{**saved_before["connections"][0], "enabled": True}]
    isolated_a["services"]["llm"] = {
        "active_profile_id": "__diag_profile_a",
        "active_model_id": "__diag_model_a",
        "profiles": [
            {
                "id": "__diag_profile_a",
                "read_only": True,
                "enabled": True,
                "name": "Provider A",
                "binding": "custom",
                "connection_id": "conn-a",
                "provider_ref": {"connection_id": "conn-a", "binding": "custom"},
                "api_key": "key-a",
                "base_url": "https://a.example.test/v1",
                "models": [{"id": "__diag_model_a", "name": "Model A", "model": "model-a"}],
            }
        ],
    }
    ok_run = test_runner.TestRun(id="isolated-a", service="llm", persist_results=False)
    runner._run_sync(ok_run, isolated_a)

    assert ok_run.status == "completed"
    assert called_targets == [("model-a", "https://a.example.test/v1")]
    assert "context_window_saved" not in ok_run.events[-1]
    assert store.load() == saved_before

    # 3. Direct metadata persistence never overwrites an explicit manual window.
    enabled_manual = deepcopy(saved_before)
    enabled_manual["connections"][0]["enabled"] = True
    enabled_manual["services"]["llm"]["active_profile_id"] = "p-a"
    enabled_manual["services"]["llm"]["active_model_id"] = "m-a"
    saved_enabled_manual = store.save(enabled_manual)
    assert not persist_diagnostic_window(
        store,
        saved_enabled_manual,
        ContextWindowDetectionResult(16384, "metadata", "provider", "2026-01-01T00:00:00Z"),
    )
    assert store.load()["services"]["llm"]["profiles"][0]["models"][0]["context_window"] == "64000"


def test_model_override_on_disabled_profile_runs_selected_model_without_switching(tmp_path):
    from deeptutor.services.model_selection.llm import (
        apply_llm_selection_to_catalog,
        list_llm_options,
    )

    store, catalog = fixture(tmp_path)
    catalog["connections"] = [
        {
            "id": "conn-a",
            "name": "Disabled A",
            "provider": "custom",
            "api_key": "key-a",
            "base_url": "https://a.example.test/v1",
            "enabled": False,
        },
        {
            "id": "conn-b",
            "name": "Enabled B",
            "provider": "custom",
            "api_key": "key-b",
            "base_url": "https://b.example.test/v1",
            "enabled": True,
        },
    ]
    catalog["services"]["llm"] = {
        "active_profile_id": "p2",
        "active_model_id": "m2",
        "profiles": [
            {
                "id": "p1",
                "name": "Disabled A",
                "binding": "custom",
                "provider_ref": {"connection_id": "conn-a", "binding": "custom"},
                "api_key": "key-a",
                "base_url": "https://a.example.test/v1",
                "models": [
                    {"id": "m0", "name": "On Disabled A", "model": "model-a"},
                    {
                        "id": "m1",
                        "name": "Overridden To B",
                        "model": "model-b-override",
                        "provider_ref": {"connection_id": "conn-b", "binding": "custom"},
                    },
                ],
            },
            {
                "id": "p2",
                "name": "Enabled B",
                "binding": "custom",
                "provider_ref": {"connection_id": "conn-b", "binding": "custom"},
                "api_key": "key-b",
                "base_url": "https://b.example.test/v1",
                "models": [{"id": "m2", "name": "Default On B", "model": "model-b-default"}],
            },
        ],
    }
    catalog = store.save(catalog)

    options = list_llm_options(catalog)["options"]
    assert [(opt["profile_id"], opt["model_id"]) for opt in options] == [
        ("p1", "m1"),
        ("p2", "m2"),
    ]

    resolved = resolve_llm_runtime_config(
        catalog,
        service=store,
        llm_selection={"profile_id": "p1", "model_id": "m1"},
    )
    assert resolved.model == "model-b-override"
    assert resolved.api_key == "key-b"
    assert resolved.base_url == "https://b.example.test/v1"

    with pytest.raises(ValueError, match="disabled"):
        apply_llm_selection_to_catalog(catalog, {"profile_id": "p1", "model_id": "m0"})
    with pytest.raises(ValueError, match="disabled"):
        resolve_llm_runtime_config(
            catalog,
            service=store,
            llm_selection={"profile_id": "p1", "model_id": "m0"},
        )
