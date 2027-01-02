"""Helpers for reasoning about model context-window budgets."""

from __future__ import annotations

import re
from typing import Any

from deeptutor.services.config.context_settings import (
    MAX_EFFECTIVE_CONTEXT_WINDOW,
    coerce_positive_int,
    configured_model_window,
    configured_window_source,
)

DEFAULT_CONTEXT_WINDOW_FALLBACK = 16_384
LARGE_CONTEXT_MODEL_DEFAULT = 65_536
KNOWN_LARGE_CONTEXT_MARKERS = (
    "gpt-4.1",
    "gpt-4o",
    "gpt-5",
    "o1",
    "o3",
    "o4",
    "claude",
    "gemini",
    "qwen",
    "deepseek",
    "moonshot",
    "kimi",
    # Moonshot's coding endpoint advertises the K3 family as bare ``k3``,
    # ``k3-256k`` and ``k3.1-pro``. Neither "kimi" nor "moonshot" appears in
    # those ids, so an un-annotated catalog entry fell back to 16_384 and the
    # history planner built a 5_734-token plan for a 256k-token model.
    "k3",
    # xAI: grok-3/4+ all ship >=128k windows; without this, an un-annotated
    # model entry falls back to 16_384 and the agentic loop snips every tool
    # result (see context_window_guard in agents/loop/pipeline.py).
    "grok",
    # SenseNova / Agnes (this deployment's chat models) ship >=128k windows.
    # Without these markers the resolver falls back to
    # DEFAULT_CONTEXT_WINDOW_FALLBACK (16_384), and the agentic loop's
    # context-window guard replaces every tool result with the snipped marker —
    # the model loses all tool output, stops calling workspace_present, and
    # generated files never reach the chat.
    "sensenova",
    "agnes",
)


# Context capacities only; never output/input token limits. Snapshot of
# https://models.dev/api.json (2026-09-17), original provider entries.
# Provider metadata remains authoritative for deployment-specific limits.
KNOWN_CONTEXT_WINDOWS: dict[str, int] = {
    "claude-fable-5": 1000000,
    "claude-fable-5-1": 1000000,
    "claude-fable-5-2": 1000000,
    "claude-haiku-4-5": 200000,
    "claude-haiku-4-5-20251001": 200000,
    "claude-haiku-5-5": 1000000,
    "claude-opus-4-5": 200000,
    "claude-opus-4-5-20251101": 200000,
    "claude-opus-4-6": 1000000,
    "claude-opus-4-7": 1000000,
    "claude-opus-4-8": 1000000,
    "claude-opus-5": 1000000,
    "claude-opus-5-5": 1000000,
    "claude-opus-5-6": 1000000,
    "claude-sonnet-4-5": 1000000,
    "claude-sonnet-4-5-20250929": 1000000,
    "claude-sonnet-4-6": 1000000,
    "claude-sonnet-5": 1000000,
    "claude-sonnet-5-5": 1000000,
    "claude-sonnet-5-6": 1000000,
    "deepseek-chat": 128000,
    "deepseek-flash": 1000000,
    "deepseek-reasoner": 128000,
    "deepseek-v4": 1000000,
    "deepseek-v4-flash": 1000000,
    "deepseek-v4-flash-vision-exp": 1000000,
    "deepseek-v4-pro": 1000000,
    "deepseek-v4.1-flash": 1000000,
    # https://docs.volcengine.com/docs/ark/model-list
    "doubao-seed-2-0-mini-260428": 256000,
    "doubao-seed-2-1-lite-260915": 1024000,
    "doubao-seed-2-2-turbo-261215": 1024000,
    # https://cloud.baidu.com/doc/qianfan/s/rmh4stp0j
    "ernie-5.1": 128000,
    # SenseNova / Agnes: measured 177_906 prompt tokens accepted, 300_000
    # rejected ("inference request is invalid"). 128k is the safe ceiling.
    "sensenova-6.8-flash-lite": 131072,
    "agnes-3.0-flash": 131072,
    "agnes-3.0-pro": 131072,
    "gemini-2.5-computer-use-preview-10-2025": 131072,
    "gemini-2.5-flash": 1048576,
    "gemini-2.5-flash-lite": 1048576,
    "gemini-2.5-pro": 1048576,
    "gemini-3-flash-preview": 1048576,
    "gemini-3.1-flash-lite": 1048576,
    "gemini-3.1-flash-lite-preview": 1048576,
    "gemini-3.1-pro-preview": 1048576,
    "gemini-3.1-pro-preview-customtools": 1048576,
    "gemini-3.5-flash": 1048576,
    "gemini-3.5-flash-lite": 1048576,
    "gemini-3.6-flash": 1048576,
    "gemini-3.7-flash": 1048576,
    "gemini-3.8-flash": 1048576,
    "gemini-4-carbon": 1048576,
    "gemini-flash-latest": 1048576,
    "gemini-flash-lite-latest": 1048576,
    "gemini-helium": 1048576,
    "gemma-4-26b-a4b-it": 262144,
    "gemma-4-31b-it": 262144,
    "glm-4.5": 131072,
    "glm-4.5-air": 131072,
    "glm-4.5-flash": 131072,
    "glm-4.5v": 64000,
    "glm-4.6": 204800,
    "glm-4.6v": 128000,
    "glm-4.7": 204800,
    "glm-4.7-flash": 200000,
    "glm-4.7-flashx": 200000,
    "glm-5": 204800,
    "glm-5.1": 200000,
    "glm-5.2": 1000000,
    "glm-5.3": 1000000,
    "glm-5.3-flash": 1000000,
    "glm-5.4": 1000000,
    "glm-5v-turbo": 200000,
    "gpt-3.5-turbo": 16385,
    "gpt-4": 8192,
    "gpt-4-turbo": 128000,
    "gpt-4.1": 1047576,
    "gpt-4.1-mini": 1047576,
    "gpt-4.1-nano": 1047576,
    "gpt-4o": 128000,
    "gpt-4o-2024-05-13": 128000,
    "gpt-4o-2024-08-06": 128000,
    "gpt-4o-2024-11-20": 128000,
    "gpt-4o-mini": 128000,
    "gpt-5": 400000,
    "gpt-5-mini": 400000,
    "gpt-5-nano": 400000,
    "gpt-5-pro": 400000,
    "gpt-5.1": 400000,
    "gpt-5.2": 400000,
    "gpt-5.2-chat-latest": 128000,
    "gpt-5.2-pro": 400000,
    "gpt-5.3-chat-latest": 128000,
    "gpt-5.3-codex": 400000,
    "gpt-5.3-codex-spark": 128000,
    "gpt-5.4": 1050000,
    "gpt-5.4-mini": 400000,
    "gpt-5.4-nano": 400000,
    "gpt-5.4-pro": 1050000,
    "gpt-5.5": 1050000,
    "gpt-5.5-pro": 1050000,
    "gpt-5.6": 1050000,
    "gpt-5.6-luna": 1050000,
    "gpt-5.6-sol": 1050000,
    "gpt-5.6-terra": 1050000,
    "gpt-6-astra": 1050000,
    "gpt-6-luna": 1050000,
    "gpt-6-sol": 1050000,
    "gpt-6.1-sol": 1050000,
    "gpt-6.2-astra": 1050000,
    "gpt-6.2-sol": 1050000,
    "gpt-6.3-astra": 1050000,
    "gpt-6.1-terra": 1050000,
    "kimi-k2.6": 262144,
    "kimi-k2.7-code": 262144,
    "kimi-k2.7-code-highspeed": 262144,
    "kimi-k3": 1048576,
    "kimi-k3.1-pro": 1048576,
    "kimi-k3.1-pro-highspeed": 1048576,
    "kimi-k3.2-flash": 1048576,
    # Moonshot Kimi K3 family, read from the provider's own ``GET /v1/models``
    # (``context_length`` / ``limit.context``; kimi.com coding endpoint,
    # 2026-11-27). These are the ids that endpoint actually advertises: a bare
    # ``k3`` name previously resolved to the 16_384 fallback.
    "k3": 1048576,
    "k3-256k": 262144,
    "k3.1-pro": 1048576,
    "k3.1-pro-highspeed": 1048576,
    "kimi-for-coding": 1048576,
    "kimi-for-coding-highspeed": 262144,
    "minimax-m2": 204800,
    "minimax-m2.1": 204800,
    "minimax-m2.5": 204800,
    "minimax-m2.5-highspeed": 204800,
    "minimax-m2.7": 204800,
    "minimax-m2.7-highspeed": 204800,
    "minimax-m3": 1000000,
    # https://platform.minimax.io/docs/api-reference/text-openai-api (2026-10-20)
    "minimax-m3.1-flash": 1000000,
    # https://platform.minimax.io/docs/api-reference/text-openai-api
    "minimax-m4": 1000000,
    "minimax-m4-highspeed": 1000000,
    # OpenRouter /api/v1/models (2026-10-20), not direct API capacities.
    "minimax/minimax-m3.1-flash:free": 1000000,
    "minimax/minimax-m3": 1048576,
    "o1": 200000,
    "o1-pro": 200000,
    "o3": 200000,
    "o3-mini": 200000,
    "o3-pro": 200000,
    "o4-mini": 200000,
    # https://help.aliyun.com/zh/model-studio/models
    "qwen3.5-9b": 262144,
    "qwen3.7-plus": 1000000,
    "qwen3.8-flash": 1000000,
    "qwen4-max": 1000000,
    "text-embedding-3-large": 8191,
    "text-embedding-3-small": 8191,
    "text-embedding-ada-002": 8192,
}


def known_context_window(
    model: str, *, binding: str | None = None, base_url: str | None = None
) -> int | None:
    name = (model or "").strip().lower()
    if not name:
        return None
    # Provider namespaces are allowed; quantization tags are NOT model aliases.
    names = [name, name.rsplit("/", 1)[-1]]
    for candidate in names:
        if candidate in KNOWN_CONTEXT_WINDOWS:
            return KNOWN_CONTEXT_WINDOWS[candidate]
        dated = re.sub(r"-\d{4}-?\d{2}-?\d{2}$", "", candidate)
        if dated in KNOWN_CONTEXT_WINDOWS:
            return KNOWN_CONTEXT_WINDOWS[dated]
    from deeptutor.services.llm.models_dev_catalog import lookup_catalog_context_window

    return lookup_catalog_context_window(model, binding=binding, base_url=base_url)


def resolve_window_source(
    *,
    model: str,
    context_window: Any = None,
    source: str | None = None,
    binding: str | None = None,
    base_url: str | None = None,
) -> str:
    """Report provenance without treating a guessed budget as measured capacity."""
    configured = configured_window_source(context_window, source)
    if configured != "default":
        return configured
    known = known_context_window(model, binding=binding, base_url=base_url)
    return "known_model" if known is not None else "default"


def resolve_chat_window(
    *,
    model: str,
    global_window: int,
    context_window: Any = None,
    source: str | None = None,
    binding: str | None = None,
    base_url: str | None = None,
) -> tuple[int, str]:
    """Use the shared agent budget unless the deployment has a smaller limit.

    Opaque deployment IDs and family-name guesses do not constrain the budget.
    Legacy user overrides remain readable to old clients but must not silently
    cap the agent budget. Only a measured deployment or exact known ID can.
    """
    explicit = coerce_positive_int(context_window) if source == "metadata" else None
    known = known_context_window(model, binding=binding, base_url=base_url)
    ceiling = min(global_window, MAX_EFFECTIVE_CONTEXT_WINDOW)
    if explicit and explicit < ceiling and (not known or explicit <= known):
        return explicit, "metadata"
    if known and known < ceiling:
        return known, "known_model"
    return ceiling, "global"


def looks_like_large_context_model(model: str) -> bool:
    """Return True when a model family is typically backed by a large window."""
    normalized = (model or "").strip().lower()
    if any(marker in normalized for marker in KNOWN_LARGE_CONTEXT_MARKERS):
        return True
    family = normalized.rsplit("/", 1)[-1]
    return family == "gpt-6" or family.startswith(("gpt-6-", "gpt-6."))


def default_context_window_for_model(
    *,
    model: str,
    max_tokens: Any = None,
    binding: str | None = None,
    base_url: str | None = None,
) -> int:
    """Return the fallback window used when no explicit model metadata exists."""
    known = known_context_window(model, binding=binding, base_url=base_url)
    if known is not None:
        return known
    # Output limits cannot tell us the input + output context capacity.
    return (
        LARGE_CONTEXT_MODEL_DEFAULT
        if looks_like_large_context_model(model)
        else DEFAULT_CONTEXT_WINDOW_FALLBACK
    )


def resolve_effective_context_window(
    *,
    context_window: Any = None,
    model: str,
    max_tokens: Any = None,
    binding: str | None = None,
    base_url: str | None = None,
) -> int:
    """Resolve the bounded history-planning window for the current model."""
    configured = coerce_positive_int(context_window)
    if configured is not None:
        return min(configured, MAX_EFFECTIVE_CONTEXT_WINDOW)
    return min(
        default_context_window_for_model(
            model=model, max_tokens=max_tokens, binding=binding, base_url=base_url
        ),
        MAX_EFFECTIVE_CONTEXT_WINDOW,
    )


__all__ = [
    "DEFAULT_CONTEXT_WINDOW_FALLBACK",
    "MAX_EFFECTIVE_CONTEXT_WINDOW",
    "LARGE_CONTEXT_MODEL_DEFAULT",
    "KNOWN_LARGE_CONTEXT_MARKERS",
    "coerce_positive_int",
    "configured_model_window",
    "resolve_chat_window",
    "known_context_window",
    "resolve_window_source",
    "default_context_window_for_model",
    "looks_like_large_context_model",
    "resolve_effective_context_window",
]
