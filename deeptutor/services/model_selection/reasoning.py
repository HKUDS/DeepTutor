"""Reasoning choices accepted by the existing catalog-selection call path.

Managed catalog declarations take precedence over family defaults. Keep the
family defaults aligned with web/lib/reasoning-effort.ts; LightRAG consumes the
returned choices for both validation and its selectors.
"""

from __future__ import annotations

from typing import Any

from deeptutor.services.llm.reasoning_params import (
    MINIMAX_ADAPTIVE_EFFORT_MODELS,
    MINIMAX_ADAPTIVE_EFFORTS,
    build_openai_compatible_reasoning_kwargs,
    documented_reasoning_efforts,
    is_forced_thinking_model,
)
from deeptutor.services.provider_registry import find_by_name


def supported_reasoning_efforts(
    binding: str, model: str, *, metadata: dict[str, Any] | None = None
) -> list[str]:
    """Return supported reasoning choices, preferring managed catalog metadata."""
    metadata = metadata or {}
    declared = metadata.get("codex_supported_reasoning_levels")
    capabilities = metadata.get("capabilities") or {}
    provider = binding.lower().replace("-", "_")
    provider = {
        "azure": "azure_openai",
        "azureopenai": "azure_openai",
        "google": "gemini",
        "google_genai": "gemini",
        "claude": "anthropic",
        "openai_compatible": "custom",
        "anthropic_compatible": "custom_anthropic",
    }.get(provider, provider)
    spec = find_by_name(provider)
    if spec and spec.name in {"minimax", "minimax_anthropic"}:
        if model.lower() in MINIMAX_ADAPTIVE_EFFORT_MODELS:
            return [
                level
                for level in MINIMAX_ADAPTIVE_EFFORTS
                if not isinstance(declared, list) or level in declared
            ]
        if model.lower() == "minimax-m3":
            return ["none", "adaptive"]
    wire_choices = None
    if spec is None or spec.backend in {"openai_compat", "azure_openai"}:
        # Use the actual wire mapper, including custom model-family inference.
        # Its binary controls express off as minimal and on as high; it cannot
        # preserve none or distinct low/medium choices on these paths.
        mapped = build_openai_compatible_reasoning_kwargs(
            spec=spec, binding=provider, model=model, reasoning_effort="minimal"
        )
        # OpenRouter carries GLM effort levels inside extra_body.
        if provider == "openrouter" and is_forced_thinking_model(model):
            wire_choices = ["low", "high", "max"]
        elif mapped.get("extra_body"):
            wire_choices = ["minimal", "high"]
    if isinstance(declared, list):
        ordered = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "adaptive")
        return [
            level
            for level in ordered
            if level in declared and (wire_choices is None or level in wire_choices)
        ]
    if capabilities.get("reasoning") is False:
        return []
    documented = documented_reasoning_efforts(provider, model)
    if documented is not None:
        return list(documented)
    if wire_choices is not None:
        return wire_choices
    name = model.lower()
    levels: list[str] = []
    if provider == "gemini" or "gemini" in name:
        if "gemini-3.8" in name:
            # Accepts "none" but rejects "minimal" (#2702).
            levels = ["none", "low", "medium", "high"]
        elif "gemini-3" in name or "gemini-2.5-pro" in name:
            levels = ["minimal", "low", "medium", "high"]
        elif "gemini-2.5" in name:
            levels = ["none", "low", "medium", "high"]
        else:
            levels = ["low", "medium", "high"]
    elif provider in {"anthropic", "custom_anthropic"} or "claude" in name:
        if any(
            part in name
            for part in (
                "opus-4-7",
                "opus-4-8",
                "opus-5",
                "sonnet-5",
                "haiku-5",
                "fable-5",
                "mythos-5",
            )
        ):
            levels = ["none", "adaptive"]
        elif any(
            part in name
            for part in (
                "claude-3-7",
                "claude-4",
                "claude-sonnet-4",
                "claude-opus-4",
                "claude-haiku-4",
            )
        ):
            levels = ["none", "low", "medium", "high"]
    elif provider in {
        "openai",
        "azure_openai",
        "openai_codex",
        "github_copilot",
        "custom",
        "zhipu",
    } and is_forced_thinking_model(name):
        levels = ["low", "high", "max"]
    elif provider == "custom":
        levels = ["none", "low", "medium", "high"]
    elif provider in {
        "deepseek",
        "volcengine",
        "volcengine_coding_plan",
        "byteplus",
        "byteplus_coding_plan",
        "dashscope",
        "minimax",
    }:
        if provider == "minimax" or any(
            part in name
            for part in (
                "deepseek-reasoner",
                "deepseek-v4-pro",
                "qwen3",
                "qwen-3",
                "qwq",
                "qwen-plus",
            )
        ):
            levels = ["minimal", "high"]
    elif provider in {"openai", "azure_openai", "openai_codex", "github_copilot"}:
        if "gpt-5.6-sol" in name:
            levels = ["none", "low", "medium", "high", "xhigh", "max"]
        elif "gpt-5" in name or "codex" in name:
            levels = ["minimal", "low", "medium", "high", "xhigh"]
        elif any(part in name for part in ("o1", "o3", "o4")):
            levels = ["low", "medium", "high"]
    if not levels and capabilities.get("reasoning") is True:
        levels = ["none", "low", "medium", "high"]
    return levels
