"""Runtime helpers for request-scoped model selection."""

from __future__ import annotations

from contextvars import Token
from copy import copy
from typing import Any

from deeptutor.services.config.provider_runtime import ResolvedLLMConfig, resolve_llm_runtime_config
from deeptutor.services.llm import config as llm_config_module
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.context_window import resolve_chat_window

from .llm import LLMSelection, chat_request_limits, composer_reasoning


def llm_config_from_resolved(resolved: ResolvedLLMConfig) -> LLMConfig:
    """Convert provider-runtime output into the LLM service config shape."""
    global_window, _ = chat_request_limits()
    window, source = resolve_chat_window(
        model=resolved.model,
        global_window=global_window,
        context_window=resolved.context_window,
        source=getattr(resolved, "context_window_source", None),
        binding=getattr(resolved, "binding", None),
        base_url=str(getattr(resolved, "base_url", "") or "") or None,
    )
    return LLMConfig(
        model=resolved.model,
        api_key=resolved.api_key,
        base_url=resolved.base_url,
        effective_url=resolved.effective_url,
        binding=resolved.binding,
        provider_name=resolved.provider_name,
        provider_mode=resolved.provider_mode,
        api_version=resolved.api_version,
        extra_headers=resolved.extra_headers,
        wire_api=resolved.wire_api,
        api_format=resolved.api_format,
        reasoning_effort=resolved.reasoning_effort,
        context_window=window,
        context_window_source=source,
    )


def resolve_llm_config_for_selection(
    selection: Any, *, conversation_reasoning: bool = False
) -> LLMConfig:
    """Resolve a selection without installing it in the worker context."""
    selected = LLMSelection.from_payload(selection) if conversation_reasoning else None
    if selected and selected.reasoning_effort:
        return llm_config_from_resolved(
            resolve_llm_runtime_config(llm_selection=selected, conversation_reasoning=True)
        )
    config = (
        llm_config_module.get_llm_config()
        if selection is None
        else llm_config_from_resolved(resolve_llm_runtime_config(llm_selection=selection))
    )
    if conversation_reasoning and composer_reasoning.get():
        config = copy(config)
        config.reasoning_effort = ""
    return config


def activate_llm_selection(selection: Any) -> tuple[LLMConfig, Token[LLMConfig | None]]:
    """Resolve and install a scoped LLM config for the current async context."""
    config = resolve_llm_config_for_selection(selection)
    token = llm_config_module.set_scoped_llm_config(config)
    return config, token


def reset_llm_selection(token: Token[LLMConfig | None] | None) -> None:
    if token is not None:
        llm_config_module.reset_scoped_llm_config(token)


__all__ = [
    "activate_llm_selection",
    "llm_config_from_resolved",
    "reset_llm_selection",
    "resolve_llm_config_for_selection",
]
