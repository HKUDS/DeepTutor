"""Regression tests for installing the task ``LLMConfig`` while a task agent runs."""

from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest

from deeptutor.agents import base_agent
from deeptutor.agents.math_animator.agents.code_generator_agent import CodeGeneratorAgent
from deeptutor.services.config import model_catalog
from deeptutor.services.config.model_catalog import ModelCatalogService
from deeptutor.services.llm import config as llm_config_module
from deeptutor.services.llm import factory
from deeptutor.services.model_selection.task_agent import task_model_agent


def _catalog() -> dict:
    main = {
        "id": "prof-main",
        "name": "Main model",
        "binding": "openai",
        "api_key": "sk-main",
        "base_url": "https://main.example/v1",
        "api_format": "openai_chat",
        "extra_headers": {"X-Main-Header": "main-only"},
        "models": [{"id": "mod-main", "model": "gpt-4o"}],
    }
    task = {
        "id": "prof-task",
        "name": "Task model",
        "binding": "openai",
        "api_key": "sk-task",
        "base_url": "https://task.example/v1",
        "api_format": "openai_responses",
        "extra_headers": {"X-Gateway-Auth": "gateway-secret"},
        "models": [{"id": "mod-task", "model": "fast-resp-model"}],
    }
    return {
        "version": 1,
        "services": {
            "llm": {
                "active_profile_id": "prof-main",
                "active_model_id": "mod-main",
                "profiles": [main],
            },
            "task": {
                "mode": "profiles",
                "active_profile_id": "prof-task",
                "active_model_id": "mod-task",
                "profiles": [task],
            },
        },
    }


def _install_catalog(tmp_path, monkeypatch) -> ModelCatalogService:
    store = ModelCatalogService(path=tmp_path / "model_catalog.json")
    store.save(_catalog())
    monkeypatch.setattr(model_catalog, "get_model_catalog_service", lambda: store)
    return store


def _main_config() -> llm_config_module.LLMConfig:
    return llm_config_module.LLMConfig(
        model="gpt-4o",
        api_key="sk-main",
        base_url="https://main.example/v1",
        binding="openai",
        provider_name="openai",
        api_format="openai_chat",
        wire_api="chat_completions",
        extra_headers={"X-Main-Header": "main-only"},
    )


class _FakeStreamProvider:
    async def chat_stream_with_retry(self, *, on_content_delta, **kwargs):
        for part in ("o", "k"):
            await on_content_delta(part)
        return SimpleNamespace(finish_reason="stop", content="", reasoning_content=None, usage={})


@pytest.mark.asyncio
async def test_task_model_agent_forwards_task_wire_api_and_headers(tmp_path, monkeypatch) -> None:
    _install_catalog(tmp_path, monkeypatch)
    monkeypatch.setattr(factory, "chain_configured", lambda: False)
    monkeypatch.setattr(
        base_agent, "get_agent_params", lambda module_name: {"temperature": 0.2, "max_tokens": 4096}
    )
    monkeypatch.setattr(
        base_agent,
        "get_prompt_manager",
        lambda: SimpleNamespace(load_prompts=lambda **kwargs: {}),
    )

    captured: list = []

    def _acquire(config):
        captured.append(config)
        return contextlib.nullcontext(_FakeStreamProvider())

    monkeypatch.setattr(factory, "acquire_runtime_provider", _acquire)

    main_config = _main_config()
    token = llm_config_module.set_scoped_llm_config(main_config)
    try:
        agent = task_model_agent(lambda **kw: CodeGeneratorAgent(language="en", **kw))
        assert agent is not None
        stream = agent.stream_llm(user_prompt="x", system_prompt="s")
        assert llm_config_module.get_llm_config() is main_config
        chunks = []
        async for chunk in stream:
            chunks.append(chunk)
            assert llm_config_module.get_llm_config() is main_config
        assert chunks == ["o", "k"]
        assert llm_config_module.get_llm_config() is main_config
    finally:
        llm_config_module.reset_scoped_llm_config(token)

    assert len(captured) == 1
    config = captured[0]
    assert config.model == "fast-resp-model"
    assert (config.api_format, config.wire_api) == ("openai_responses", "responses")
    assert config.extra_headers == {"X-Gateway-Auth": "gateway-secret"}
    assert "X-Main-Header" not in config.extra_headers


class _CallAgent:
    def __init__(self, *, api_key, base_url, api_version) -> None:
        self.api_key, self.base_url, self.api_version = api_key, base_url, api_version
        self.model, self.binding = "", "openai"

    async def call_llm(self, *, user_prompt, system_prompt):
        config = llm_config_module.get_llm_config()
        return config.model, config.api_format, config.wire_api, config.extra_headers


@pytest.mark.asyncio
async def test_task_model_agent_installs_task_config_for_call_llm(tmp_path, monkeypatch) -> None:
    _install_catalog(tmp_path, monkeypatch)
    main_config = _main_config()
    token = llm_config_module.set_scoped_llm_config(main_config)
    try:
        agent = task_model_agent(_CallAgent)
        assert agent is not None
        assert await agent.call_llm(user_prompt="x", system_prompt="s") == (
            "fast-resp-model",
            "openai_responses",
            "responses",
            {"X-Gateway-Auth": "gateway-secret"},
        )
        assert llm_config_module.get_llm_config() is main_config
    finally:
        llm_config_module.reset_scoped_llm_config(token)


@pytest.mark.asyncio
async def test_task_model_agent_isolates_constructor_from_azure_main_config(
    tmp_path, monkeypatch
) -> None:
    store = ModelCatalogService(path=tmp_path / "model_catalog.json")
    store.save(_catalog())
    monkeypatch.setattr(model_catalog, "get_model_catalog_service", lambda: store)
    monkeypatch.setattr(factory, "chain_configured", lambda: False)
    monkeypatch.setattr(
        base_agent, "get_agent_params", lambda module_name: {"temperature": 0.2, "max_tokens": 4096}
    )
    monkeypatch.setattr(
        base_agent,
        "get_prompt_manager",
        lambda: SimpleNamespace(load_prompts=lambda **kwargs: {}),
    )

    captured: list = []
    monkeypatch.setattr(
        factory,
        "acquire_runtime_provider",
        lambda cfg: (captured.append(cfg), contextlib.nullcontext(_FakeStreamProvider()))[1],
    )

    azure_main = llm_config_module.LLMConfig(
        model="gpt-4o",
        api_key="sk-azure-main",
        base_url="https://main.openai.azure.com",
        api_version="2024-02-01",
        binding="azure",
        provider_name="azure",
        context_window=8192,
    )
    token = llm_config_module.set_scoped_llm_config(azure_main)
    try:
        agent = task_model_agent(lambda **kw: CodeGeneratorAgent(language="en", **kw))
        assert agent is not None
        assert agent.api_version is None
        assert agent.context_window != azure_main.context_window
        chunks = [chunk async for chunk in agent.stream_llm(user_prompt="x", system_prompt="s")]
        assert chunks == ["o", "k"]
    finally:
        llm_config_module.reset_scoped_llm_config(token)

    assert len(captured) == 1
    assert (captured[0].api_format, captured[0].wire_api) == ("openai_responses", "responses")
    assert captured[0].extra_headers == {"X-Gateway-Auth": "gateway-secret"}
