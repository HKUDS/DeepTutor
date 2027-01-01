"""Regression tests for GraphRAG completion credential/endpoint rotation."""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel
import pytest
import yaml

from deeptutor.services.model_selection import LLMSelection
from deeptutor.services.rag.pipelines.graphrag import completion_adapter, engine
from deeptutor.services.rag.pipelines.graphrag import config as gr_config


class _FakeModelConfig(BaseModel):
    type: str = "litellm"
    model_provider: str = "openai"
    model: str
    api_base: str | None = None
    api_key: str | None = None
    api_version: str | None = None
    auth_method: str = "api_key"
    azure_deployment_name: str | None = None
    deeptutor_llm_selection: dict | None = None
    call_args: dict[str, Any] | None = None


class _FakeConfig(BaseModel):
    completion_models: dict[str, _FakeModelConfig]
    embedding_models: dict[str, _FakeModelConfig]


@pytest.fixture
def fake_graphrag_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Load real settings.yaml files without requiring the optional graphrag extra."""

    def _load_config(root_dir: Path) -> _FakeConfig:
        data = yaml.safe_load(
            (Path(root_dir) / gr_config.SETTINGS_FILENAME).read_text(encoding="utf-8")
        )
        return _FakeConfig(
            completion_models={
                name: _FakeModelConfig(**entry) for name, entry in data["completion_models"].items()
            },
            embedding_models={
                name: _FakeModelConfig(**entry) for name, entry in data["embedding_models"].items()
            },
        )

    monkeypatch.setitem(sys.modules, "graphrag", SimpleNamespace(__path__=[]))
    monkeypatch.setitem(sys.modules, "graphrag.config", SimpleNamespace(__path__=[]))
    monkeypatch.setitem(
        sys.modules,
        "graphrag.config.load_config",
        SimpleNamespace(load_config=_load_config),
    )
    monkeypatch.setattr(completion_adapter, "register_completion_adapter", lambda: None)
    monkeypatch.setattr(
        "deeptutor.services.config.get_model_catalog_service",
        lambda: SimpleNamespace(load=lambda: {"services": {"llm": {"profiles": []}}}),
    )
    monkeypatch.setattr(
        "deeptutor.services.embedding.config.scoped_embedding_config",
        lambda: SimpleNamespace(
            model="text-embedding-3-small",
            effective_url="https://emb.test/v1/embeddings",
            base_url=None,
            api_key="sk-emb-NEW-rotated",
            dim=1536,
            binding="openai",
            send_dimensions=None,
            extra_headers=None,
        ),
    )

    gr_config.write_settings(
        tmp_path,
        llm_cfg=SimpleNamespace(
            model="deepseek-chat",
            effective_url="https://completion.test/v1",
            base_url=None,
            api_key="sk-OLD-rotated-key",
            api_version=None,
            extra_headers={"X-Old": "1"},
            binding="deepseek",
            api_format="auto",
            reasoning_effort=None,
            catalog_selection=LLMSelection("profile-a", "catalog-model-a"),
        ),
        embedding_cfg=SimpleNamespace(
            model="text-embedding-3-small",
            effective_url="https://emb.test/v1/embeddings",
            base_url=None,
            api_key="sk-emb-old",
            dim=1536,
            binding="openai",
            send_dimensions=None,
            extra_headers=None,
        ),
    )
    return tmp_path


def _live_llm(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "model": "deepseek-chat",
        "effective_url": "https://completion.test/v1",
        "base_url": None,
        "api_key": "sk-NEW-rotated-key",
        "api_version": None,
        "extra_headers": {"X-New": "2"},
        "binding": "deepseek",
        "api_format": "auto",
        "reasoning_effort": None,
        "catalog_selection": LLMSelection("profile-a", "catalog-model-a"),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_load_config_refreshes_completion_credentials_without_changing_model(
    monkeypatch: pytest.MonkeyPatch, fake_graphrag_config: Path
) -> None:
    import deeptutor.services.config as runtime_config

    def resolve(*, llm_selection: LLMSelection) -> SimpleNamespace:
        assert llm_selection == LLMSelection("profile-a", "catalog-model-a")
        return _live_llm(api_version="2026-01-01")

    monkeypatch.setattr(runtime_config, "resolve_llm_runtime_config", resolve)
    settings_path = fake_graphrag_config / gr_config.SETTINGS_FILENAME
    before = settings_path.read_bytes()

    loaded = engine._load_config(fake_graphrag_config)
    completion = loaded.completion_models[gr_config.COMPLETION_MODEL_ID]
    embedding = loaded.embedding_models[gr_config.EMBEDDING_MODEL_ID]

    assert completion.api_key == "sk-NEW-rotated-key"
    assert completion.api_base == "https://completion.test/v1"
    assert completion.api_version == "2026-01-01"
    assert completion.call_args == {"extra_headers": {"X-New": "2"}}
    # The pinned model identity and transport stay untouched so queries do not
    # silently switch models or treat the stored index as stale.
    assert completion.model == "deepseek-chat"
    assert completion.model_provider == "deepseek"
    assert completion.type == "deeptutor_litellm"
    assert embedding.api_key == "sk-emb-NEW-rotated"
    assert settings_path.read_bytes() == before


def test_load_config_refreshes_rotated_endpoint_credentials_and_headers(
    monkeypatch: pytest.MonkeyPatch, fake_graphrag_config: Path
) -> None:
    import deeptutor.services.config as runtime_config

    settings_path = fake_graphrag_config / gr_config.SETTINGS_FILENAME
    before = settings_path.read_bytes()
    monkeypatch.setattr(
        runtime_config,
        "resolve_llm_runtime_config",
        lambda **kw: _live_llm(
            effective_url="https://completion.test/v1/new",
            api_key="sk-NEW-rotated-key",
            extra_headers={"X-New": "2"},
        ),
    )

    completion = engine._load_config(fake_graphrag_config).completion_models[
        gr_config.COMPLETION_MODEL_ID
    ]

    assert completion.api_key == "sk-NEW-rotated-key"
    assert completion.api_base == "https://completion.test/v1/new"
    assert completion.call_args == {"extra_headers": {"X-New": "2"}}
    assert completion.model == "deepseek-chat"
    assert completion.model_provider == "deepseek"
    assert completion.type == "deeptutor_litellm"
    assert settings_path.read_bytes() == before


@pytest.mark.parametrize(
    "overrides",
    [
        {"model": "deepseek-chat-v3"},
        {"binding": "openai"},
        {"catalog_selection": LLMSelection("profile-b", "catalog-model-a")},
        {"catalog_selection": None},
        {"api_key": ""},
    ],
)
def test_load_config_keeps_snapshot_when_live_identity_or_route_is_not_proven(
    monkeypatch: pytest.MonkeyPatch, fake_graphrag_config: Path, overrides: dict
) -> None:
    import deeptutor.services.config as runtime_config

    settings_path = fake_graphrag_config / gr_config.SETTINGS_FILENAME
    before = settings_path.read_bytes()
    monkeypatch.setattr(
        runtime_config,
        "resolve_llm_runtime_config",
        lambda **kw: _live_llm(**overrides),
    )

    loaded = engine._load_config(fake_graphrag_config)
    completion = loaded.completion_models[gr_config.COMPLETION_MODEL_ID]

    assert completion.api_key == "sk-OLD-rotated-key"
    assert completion.api_base == "https://completion.test/v1"
    assert completion.call_args == {"extra_headers": {"X-Old": "1"}}
    assert completion.model == "deepseek-chat"
    assert settings_path.read_bytes() == before


@pytest.mark.parametrize(
    "overrides",
    [
        {gr_config.COMPLETION_SELECTION_FIELD: None},
        {gr_config.COMPLETION_SELECTION_FIELD: {"profile_id": "profile-a"}},
        {"call_args": {"api_base": "https://override.test/v1"}},
        {"call_args": {"base_url": "https://override.test/v1"}},
        {"auth_method": "azure_managed_identity"},
    ],
)
def test_load_config_does_not_resolve_unbound_or_custom_routes(
    monkeypatch: pytest.MonkeyPatch, fake_graphrag_config: Path, overrides: dict
) -> None:
    import deeptutor.services.config as runtime_config

    settings_path = fake_graphrag_config / gr_config.SETTINGS_FILENAME
    data = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
    data["completion_models"][gr_config.COMPLETION_MODEL_ID].update(overrides)
    settings_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    before = settings_path.read_bytes()

    def resolve(**kw: Any) -> SimpleNamespace:
        pytest.fail("untrusted snapshot must not resolve live credentials")

    monkeypatch.setattr(runtime_config, "resolve_llm_runtime_config", resolve)

    loaded = engine._load_config(fake_graphrag_config)
    completion = loaded.completion_models[gr_config.COMPLETION_MODEL_ID]

    assert completion.api_key == "sk-OLD-rotated-key"
    assert completion.api_base == "https://completion.test/v1"
    assert completion.call_args == overrides.get("call_args", {"extra_headers": {"X-Old": "1"}})
    assert settings_path.read_bytes() == before


def test_load_config_clears_rotated_extra_headers_and_preserves_other_call_args(
    monkeypatch: pytest.MonkeyPatch, fake_graphrag_config: Path
) -> None:
    import deeptutor.services.config as runtime_config

    settings_path = fake_graphrag_config / gr_config.SETTINGS_FILENAME
    data = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
    data["completion_models"][gr_config.COMPLETION_MODEL_ID]["call_args"] = {
        "extra_headers": {"X-Old": "1"},
        "reasoning_effort": "medium",
    }
    settings_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(
        runtime_config,
        "resolve_llm_runtime_config",
        lambda *a, **kw: _live_llm(extra_headers={}),
    )

    loaded = engine._load_config(fake_graphrag_config)
    completion = loaded.completion_models[gr_config.COMPLETION_MODEL_ID]

    assert completion.call_args == {"reasoning_effort": "medium"}
    assert completion.api_key == "sk-NEW-rotated-key"


def test_load_config_keeps_persisted_credentials_when_catalog_unavailable(
    monkeypatch: pytest.MonkeyPatch, fake_graphrag_config: Path
) -> None:
    import deeptutor.services.config as runtime_config

    def _unavailable(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("catalog unavailable")

    monkeypatch.setattr(runtime_config, "resolve_llm_runtime_config", _unavailable)

    loaded = engine._load_config(fake_graphrag_config)
    completion = loaded.completion_models[gr_config.COMPLETION_MODEL_ID]

    assert completion.api_key == "sk-OLD-rotated-key"
    assert completion.api_base == "https://completion.test/v1"
    assert completion.call_args == {"extra_headers": {"X-Old": "1"}}


def test_catalog_rotation_uses_pinned_profile_after_active_switch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pytest.importorskip("graphrag")
    import deeptutor.services.config as runtime_config
    from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config

    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")

    def profile(name: str) -> dict:
        return {
            "id": name,
            "binding": "anthropic",
            "base_url": f"https://{name}.test/v1",
            "api_key": f"test-{name}-old",
            "extra_headers": {"X-Test": f"old-{name}"},
            "models": [{"id": "catalog-model", "model": "claude-compatible-model"}],
        }

    original, alternate = profile("first"), profile("second")
    llm_bucket = {
        "active_profile_id": "first",
        "active_model_id": "catalog-model",
        "profiles": [original, alternate],
    }
    catalog = {"services": {"llm": llm_bucket}}

    def resolve(**kwargs: Any):
        return resolve_llm_runtime_config(catalog=catalog, **kwargs)

    monkeypatch.setattr(runtime_config, "resolve_llm_runtime_config", resolve)
    monkeypatch.setattr("deeptutor.services.embedding.config.scoped_embedding_config", lambda: None)
    settings_path = gr_config.write_settings(
        tmp_path,
        embedding_cfg=SimpleNamespace(
            model="embedding-model",
            dim=3072,
            binding="openai",
            effective_url="https://emb.test/v1/embeddings",
            api_key="test-embedding",
        ),
    )
    before = settings_path.read_bytes()

    original.update(api_key="test-first-new", extra_headers={"X-Test": "new-first"})
    llm_bucket["active_profile_id"] = "second"
    completion = engine._load_config(tmp_path).get_completion_model_config(
        gr_config.COMPLETION_MODEL_ID
    )
    assert completion.api_key == "test-first-new"
    assert completion.api_base == "https://first.test/v1"
    assert completion.call_args == {"extra_headers": {"X-Test": "new-first"}}
    assert settings_path.read_bytes() == before

    # The generic runtime resolver can fall back to the other profile's key.
    # That mixed result cannot prove ownership, even if the URL stays the same.
    original["api_key"] = ""
    completion = engine._load_config(tmp_path).get_completion_model_config(
        gr_config.COMPLETION_MODEL_ID
    )
    assert completion.api_key == "test-first-old"
    assert completion.api_base == "https://first.test/v1"
    assert completion.call_args == {"extra_headers": {"X-Test": "old-first"}}


def test_legacy_snapshot_refreshes_only_on_a_unique_catalog_match(
    monkeypatch: pytest.MonkeyPatch, fake_graphrag_config: Path
) -> None:
    import deeptutor.services.config as runtime_config

    settings_path = fake_graphrag_config / gr_config.SETTINGS_FILENAME
    data = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
    data["completion_models"][gr_config.COMPLETION_MODEL_ID].pop(
        gr_config.COMPLETION_SELECTION_FIELD, None
    )
    settings_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    before = settings_path.read_bytes()

    def entry(profile_id: str, api_key: str) -> dict[str, Any]:
        return {
            "id": profile_id,
            "binding": "deepseek",
            "base_url": "https://completion.test/v1/new",
            "api_key": api_key,
            "extra_headers": {"X-New": "2"},
            "models": [{"id": "catalog-model-a", "model": "deepseek-chat"}],
        }

    catalog: dict[str, Any] = {
        "services": {
            "llm": {
                "active_profile_id": "profile-a",
                "active_model_id": "catalog-model-a",
                "profiles": [entry("profile-a", "sk-NEW-rotated-key")],
            }
        }
    }
    monkeypatch.setattr(
        runtime_config,
        "get_model_catalog_service",
        lambda: SimpleNamespace(load=lambda: catalog),
    )

    def resolve(**kw: Any) -> SimpleNamespace:
        selection = kw["llm_selection"]
        return _live_llm(
            catalog_selection=selection,
            effective_url="https://completion.test/v1/new",
            api_key=f"sk-{selection.profile_id}",
            extra_headers={"X-New": "2"},
        )

    monkeypatch.setattr(runtime_config, "resolve_llm_runtime_config", resolve)

    completion = engine._load_config(fake_graphrag_config).completion_models[
        gr_config.COMPLETION_MODEL_ID
    ]

    assert completion.api_key == "sk-profile-a"
    assert completion.api_base == "https://completion.test/v1/new"
    assert completion.call_args == {"extra_headers": {"X-New": "2"}}
    assert completion.model == "deepseek-chat"
    assert completion.model_provider == "deepseek"
    assert completion.type == "deeptutor_litellm"
    assert settings_path.read_bytes() == before

    # Two profiles expose the same model name and the catalog entry no longer
    # resolves to the persisted URL: the snapshot cannot prove which entry it
    # belonged to, so it stays on persisted values.
    catalog["services"]["llm"]["profiles"].append(entry("profile-b", "sk-OTHER"))
    catalog["services"]["llm"]["profiles"][0]["base_url"] = "https://moved.test/v1"
    catalog["services"]["llm"]["profiles"][1]["base_url"] = "https://moved.test/v1"
    completion = engine._load_config(fake_graphrag_config).completion_models[
        gr_config.COMPLETION_MODEL_ID
    ]

    assert completion.api_key == "sk-OLD-rotated-key"
    assert completion.api_base == "https://completion.test/v1"
    assert completion.call_args == {"extra_headers": {"X-Old": "1"}}
