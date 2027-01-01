"""Failover candidates must re-evaluate vision support before receiving images."""

from __future__ import annotations

import contextlib
from dataclasses import replace
from typing import Any

import pytest

from deeptutor.services.llm import factory, failover
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.multimodal import has_image_parts
from deeptutor.services.llm.provider_core.base import LLMProvider, LLMResponse
from tests.services.llm.test_failover_services_path import (
    _SWITCHABLE_ERROR_TEXTS,
    _bound_config,
    _CapturingProvider,
    _install_custom_chain,
    _run_factory,
)


@pytest.fixture(autouse=True)
def _reset_registry():
    failover.REGISTRY.reset()
    yield
    failover.REGISTRY.reset()


class _RealRetryProvider(LLMProvider):
    """Subclasses the real retry machinery so Stage-2 image fallback is live."""

    def __init__(self, model: str, *, vision_ok: bool = True, fail_primary: bool = False) -> None:
        super().__init__(api_key="k", api_base="https://example.invalid/v1")
        self.default_model = model
        self.vision_ok = vision_ok
        self.fail_primary = fail_primary
        self.seen_calls: list[dict[str, Any]] = []

    def get_default_model(self) -> str:
        return self.default_model

    async def chat(
        self,
        messages,
        tools=None,
        model=None,
        max_tokens=None,
        temperature=None,
        reasoning_effort=None,
        tool_choice=None,
        **kwargs,
    ) -> LLMResponse:
        self.seen_calls.append({"messages": [dict(m) for m in messages], "model": model})
        if self.fail_primary:
            return LLMResponse(
                content="Error calling LLM: HTTP 429 Too Many Requests",
                finish_reason="error",
            )
        if has_image_parts(messages) and not self.vision_ok:
            return LLMResponse(
                content="Error calling LLM: Error code: 400 - model does not support image input",
                finish_reason="error",
            )
        return LLMResponse(content=f"ok-from-{self.default_model}", finish_reason="stop")

    async def chat_stream(
        self,
        messages,
        tools=None,
        model=None,
        max_tokens=None,
        temperature=None,
        reasoning_effort=None,
        tool_choice=None,
        on_content_delta=None,
        on_reasoning_delta=None,
        **kwargs,
    ) -> LLMResponse:
        response = await self.chat(
            messages,
            tools=tools,
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            tool_choice=tool_choice,
            **kwargs,
        )
        if response.finish_reason != "error" and on_content_delta:
            await on_content_delta(response.content)
        return response


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_complete_and_stream_degrade_images_only_for_non_vision_backup(
    monkeypatch, streaming: bool
) -> None:
    """The original repro: gpt-4o -> deepseek-chat with an attached image."""
    primary_cfg = LLMConfig(
        model="gpt-4o",
        api_key="k",
        base_url="https://p/v1",
        binding="openai",
        provider_name="openai",
    )
    backup_cfg = LLMConfig(
        model="deepseek-chat",
        api_key="k2",
        base_url="https://api.deepseek.com/v1",
        binding="deepseek",
        provider_name="deepseek",
    )
    candidates = [
        failover.Candidate("primary", "gpt-4o", primary_cfg),
        failover.Candidate("backup", "deepseek-chat", backup_cfg),
    ]
    p_prov = _RealRetryProvider("gpt-4o", vision_ok=True, fail_primary=True)
    b_prov = _RealRetryProvider("deepseek-chat", vision_ok=False)

    monkeypatch.setattr(factory, "chain_configured", lambda: True)
    monkeypatch.setattr(
        factory, "chain_from_config", lambda config, owner_id="anonymous": candidates
    )
    monkeypatch.setattr(
        factory,
        "acquire_runtime_provider",
        lambda cfg: contextlib.nullcontext(p_prov if cfg.model == "gpt-4o" else b_prov),
    )

    answer = await _run_factory(
        streaming,
        model="gpt-4o",
        api_key="k",
        base_url="https://p/v1",
        binding="openai",
        image_data="aGVsbG8=",
        max_retries=0,
        retry_delay=0.001,
        stream_coalesce_seconds=0,
    )

    assert answer == "ok-from-deepseek-chat"
    assert len(p_prov.seen_calls) == 1
    assert len(b_prov.seen_calls) == 1
    assert has_image_parts(p_prov.seen_calls[0]["messages"]) is True
    assert has_image_parts(b_prov.seen_calls[0]["messages"]) is False
    assert b_prov.seen_calls[0]["messages"][1]["content"][1]["text"] == "[image omitted]"


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_text_only_backup_receives_stripped_messages_and_flag(
    monkeypatch, streaming: bool
) -> None:
    primary = _bound_config("openai", "gpt-4o")
    backup = _bound_config("deepseek", "deepseek-chat")
    providers = {
        (primary.binding, primary.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
        (backup.binding, backup.model): _CapturingProvider(error=None),
    }
    _install_custom_chain(monkeypatch, [primary, backup], providers)

    result = await _run_factory(streaming, image_data="aGVsbG8=", max_retries=0)

    assert result == "ok"
    gpt_kwargs = providers[("openai", "gpt-4o")].seen_kwargs[0]
    ds_kwargs = providers[("deepseek", "deepseek-chat")].seen_kwargs[0]
    assert gpt_kwargs["allow_image_fallback"] is False
    assert has_image_parts(gpt_kwargs["messages"]) is True
    assert ds_kwargs["allow_image_fallback"] is True
    assert has_image_parts(ds_kwargs["messages"]) is False
    assert ds_kwargs["messages"][1]["content"] == [
        {"type": "text", "text": "ping"},
        {"type": "text", "text": "[image omitted]"},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_vision_backup_after_text_backup_still_gets_images(
    monkeypatch, streaming: bool
) -> None:
    first = _bound_config("openai", "gpt-4o")
    text_only = _bound_config("deepseek", "deepseek-chat")
    vision_backup = _bound_config("openai", "gpt-4o-mini")
    providers = {
        (first.binding, first.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
        (text_only.binding, text_only.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[1]),
        (vision_backup.binding, vision_backup.model): _CapturingProvider(error=None),
    }
    _install_custom_chain(monkeypatch, [first, text_only, vision_backup], providers)

    assert await _run_factory(streaming, image_data="aGVsbG8=", max_retries=0) == "ok"
    assert has_image_parts(providers[(first.binding, first.model)].seen_kwargs[0]["messages"])
    assert not has_image_parts(
        providers[(text_only.binding, text_only.model)].seen_kwargs[0]["messages"]
    )
    assert has_image_parts(
        providers[(vision_backup.binding, vision_backup.model)].seen_kwargs[0]["messages"]
    )
    assert (
        providers[(vision_backup.binding, vision_backup.model)].seen_kwargs[0]["messages"][1][
            "content"
        ][1]["type"]
        == "image_url"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_explicit_image_fallback_false_is_not_overridden_on_backup(
    monkeypatch, streaming: bool
) -> None:
    primary = _bound_config("openai", "gpt-4o")
    backup = _bound_config("deepseek", "deepseek-chat")
    providers = {
        (primary.binding, primary.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
        (backup.binding, backup.model): _CapturingProvider(error=None),
    }
    _install_custom_chain(monkeypatch, [primary, backup], providers)

    assert (
        await _run_factory(
            streaming, image_data="aGVsbG8=", allow_image_fallback=False, max_retries=0
        )
        == "ok"
    )
    ds_kwargs = providers[("deepseek", "deepseek-chat")].seen_kwargs[0]
    assert ds_kwargs["allow_image_fallback"] is False
    assert has_image_parts(ds_kwargs["messages"]) is True


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_non_vision_primary_keeps_its_stage2_fallback_and_vision_backup_gets_images(
    monkeypatch, streaming: bool
) -> None:
    primary = _bound_config("deepseek", "deepseek-chat")
    backup = _bound_config("openai", "gpt-4o")
    providers = {
        (primary.binding, primary.model): _CapturingProvider(error=_SWITCHABLE_ERROR_TEXTS[0]),
        (backup.binding, backup.model): _CapturingProvider(error=None),
    }
    candidates = _install_custom_chain(monkeypatch, [primary, backup], providers)
    # Replace the chain so the primary keeps its own config (and thus its own
    # capability binding) rather than the patched get_llm_config copy.
    monkeypatch.setattr(
        factory,
        "chain_from_config",
        lambda config, owner_id="anonymous": [replace(candidates[0], config=config), candidates[1]],
    )

    assert await _run_factory(streaming, image_data="aGVsbG8=", max_retries=0) == "ok"
    assert providers[("deepseek", "deepseek-chat")].seen_kwargs[0]["allow_image_fallback"] is True
    assert has_image_parts(providers[("openai", "gpt-4o")].seen_kwargs[0]["messages"]) is True
    assert providers[("openai", "gpt-4o")].seen_kwargs[0]["allow_image_fallback"] is False
