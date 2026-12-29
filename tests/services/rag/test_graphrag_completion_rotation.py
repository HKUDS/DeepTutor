"""Regression tests for GraphRAG completion credential/endpoint rotation."""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel
import pytest
import yaml

from deeptutor.services.rag.pipelines.graphrag import completion_adapter, engine
from deeptutor.services.rag.pipelines.graphrag import config as gr_config


class _FakeModelConfig(BaseModel):
    type: str = "litellm"
    model_provider: str = "openai"
    model: str
    api_base: str | None = None
    api_key: str | None = None
    api_version: str | None = None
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
            effective_url="https://api.deepseek.com",
            base_url=None,
            api_key="sk-OLD-rotated-key",
            api_version=None,
            extra_headers={"X-Old": "1"},
            binding="deepseek",
            api_format="auto",
            reasoning_effort=None,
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
        "model": "deepseek-chat-v3",
        "effective_url": "https://api.deepseek.com/v1/new",
        "base_url": None,
        "api_key": "sk-NEW-rotated-key",
        "api_version": None,
        "extra_headers": {"X-New": "2"},
        "binding": "deepseek",
        "api_format": "auto",
        "reasoning_effort": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_load_config_refreshes_completion_credentials_without_changing_model(
    monkeypatch: pytest.MonkeyPatch, fake_graphrag_config: Path
) -> None:
    import deeptutor.services.config as runtime_config

    monkeypatch.setattr(runtime_config, "resolve_llm_runtime_config", lambda *a, **kw: _live_llm())
    settings_path = fake_graphrag_config / gr_config.SETTINGS_FILENAME
    before = settings_path.read_bytes()

    loaded = engine._load_config(fake_graphrag_config)
    completion = loaded.completion_models[gr_config.COMPLETION_MODEL_ID]
    embedding = loaded.embedding_models[gr_config.EMBEDDING_MODEL_ID]

    assert completion.api_key == "sk-NEW-rotated-key"
    assert completion.api_base == "https://api.deepseek.com/v1/new"
    assert completion.call_args == {"extra_headers": {"X-New": "2"}}
    # The pinned model identity and transport stay untouched so queries do not
    # silently switch models or treat the stored index as stale.
    assert completion.model == "deepseek-chat"
    assert completion.model_provider == "deepseek"
    assert completion.type == "deeptutor_litellm"
    assert embedding.api_key == "sk-emb-NEW-rotated"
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
    assert completion.api_base == "https://api.deepseek.com"
    assert completion.call_args == {"extra_headers": {"X-Old": "1"}}
